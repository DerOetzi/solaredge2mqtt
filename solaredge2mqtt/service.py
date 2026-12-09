import asyncio
import platform
import signal
from time import time
from typing import Any, Callable

from aiomqtt import MqttError
from tzlocal import get_localzone_name

from solaredge2mqtt import __version__
from solaredge2mqtt.core.events import EventBus
from solaredge2mqtt.core.exceptions import ConfigurationException
from solaredge2mqtt.core.logging import (
    initialize_logging,
    logger,
)
from solaredge2mqtt.core.mqtt import MQTTClient
from solaredge2mqtt.core.settings import service_settings
from solaredge2mqtt.core.status import ServiceStatusController
from solaredge2mqtt.core.storage import StorageService
from solaredge2mqtt.core.timer import Timer
from solaredge2mqtt.services.energy import EnergyService
from solaredge2mqtt.services.energy.prices import PriceResolver
from solaredge2mqtt.services.energy.receiver import PriceReceiver
from solaredge2mqtt.services.forecast import FORECAST_AVAILABLE, ForecastService
from solaredge2mqtt.services.homeassistant.service import (
    HomeAssistantDiscovery,
)
from solaredge2mqtt.services.monitoring import MonitoringSite
from solaredge2mqtt.services.powerflow import PowerflowService
from solaredge2mqtt.services.weather import WeatherClient

LOCAL_TZ = get_localzone_name()


async def _run_service(config_dir: str = "config") -> None:
    service = Service(config_dir)
    await service.run()


def run(config_dir: str = "config"):
    try:
        asyncio.run(_run_service(config_dir))
    except ConfigurationException as error:
        logger.error(f"Configuration error in {error.component}: {error.message}")
    except asyncio.CancelledError:
        logger.debug("Service cancelled")
    except KeyboardInterrupt:
        logger.info("Service interrupted by user")


class Service:
    def __init__(self, config_dir: str = "config"):
        self.settings = service_settings(config_dir)
        initialize_logging(self.settings.logging_level)
        logger.debug(self.settings)

        self.timer = Timer(self.settings.interval)

        self.status_controller = ServiceStatusController()

        self.mqtt: MQTTClient | None = None

        self.cancel_request = asyncio.Event()
        self.loops: set[asyncio.Task] = set()
        self._run_task: asyncio.Task | None = None

        self.prices = PriceResolver(self.settings.prices)

        self.storage: StorageService | None = (
            StorageService(self.settings.storage, self.prices, config_dir)
            if self.settings.storage.is_configured
            else None
        )

        if self.settings.prices.is_configured and self.storage is None:
            logger.warning(
                "Prices are configured but storage is not enabled. "
                "Money values will not be calculated."
            )

        self.price_receiver: PriceReceiver | None = (
            PriceReceiver(self.storage)
            if self.storage and self.settings.prices.mqtt.enable
            else None
        )

        self.energy: EnergyService | None = (
            EnergyService(self.settings.energy, self.storage) if self.storage else None
        )

        self.powerflow = PowerflowService(self.settings, self.storage)

        self.monitoring: MonitoringSite | None = (
            MonitoringSite(
                self.settings.monitoring,
                self.storage,
            )
            if self.settings.monitoring.is_configured
            else None
        )

        self.weather: WeatherClient | None = (
            WeatherClient(self.settings) if self.settings.is_weather_enabled else None
        )

        self.forecast: ForecastService | None = None
        if FORECAST_AVAILABLE:
            self.forecast = (
                ForecastService(
                    self.settings.forecast,
                    self.settings.location,
                    self.storage,
                )
                if self.storage and self.settings.is_forecast_enabled
                else None
            )
        elif self.settings.is_forecast_enabled:
            logger.warning("Forecast service not available, please refer to README")

        self.homeassistant: HomeAssistantDiscovery | None = (
            HomeAssistantDiscovery(self.settings)
            if self.settings.homeassistant.enable
            else None
        )

    async def run(self) -> None:
        loop = asyncio.get_running_loop()
        self._run_task = asyncio.current_task()
        self._register_signal_handlers(loop)
        try:
            await self.main_loop()
        finally:
            await self.shutdown()

    def _register_signal_handlers(self, loop: asyncio.AbstractEventLoop) -> None:
        for signum in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(signum, self.cancel)

    def cancel(self):
        logger.info("Stopping SolarEdge2MQTT service...")

        if self.cancel_request.is_set():
            return

        self.cancel_request.set()

        if self._run_task is not None:
            self._run_task.cancel()

        for task in self.loops:
            task.cancel()

    async def main_loop(self):
        logger.info("Starting SolarEdge2MQTT service...")
        logger.info("Version: {version}", version=__version__)
        logger.info(
            f"Operationg system: {platform.platform()} "
            f"({platform.system()}/{platform.machine()})"
        )
        logger.debug(self.settings)
        logger.info("Timezone: {timezone}", timezone=LOCAL_TZ)

        if self.storage:
            await self.storage.async_init()

        while not self.cancel_request.is_set():
            try:
                self.mqtt = MQTTClient(self.settings.mqtt)

                async with self.mqtt:
                    await self.status_controller.online()

                    if self.storage:
                        await self.storage.set_online()

                    if self.homeassistant:
                        await self.homeassistant.async_init()

                    await self.powerflow.async_init()

                    if self.monitoring:
                        await self.monitoring.async_init()

                    if self.price_receiver:
                        await self.price_receiver.async_init()

                    self._start_mqtt_listener()
                    self.schedule_loop(1, self.timer.loop)

                    await asyncio.gather(*self.loops)
            except MqttError:
                if self.cancel_request.is_set():
                    break
                logger.error("MQTT error, reconnecting in 5 seconds...")
            except asyncio.CancelledError:
                logger.debug("Loops cancelled")
                raise
            finally:
                await self.finalize()

            if self.cancel_request.is_set():
                break

            await asyncio.sleep(5)

    async def _stop_loops(self) -> None:
        if not self.loops:
            return

        tasks = list(self.loops)
        for task in tasks:
            task.cancel()

        await asyncio.gather(*tasks, return_exceptions=True)
        self.loops.clear()

    async def finalize(self):
        await self._stop_loops()

        if self.mqtt is not None:
            try:
                await self.status_controller.offline()
            except MqttError:
                logger.warning("Unable to publish offline status during cleanup")
            finally:
                self.mqtt = None

        await EventBus.cancel_tasks()

    async def shutdown(self) -> None:
        await self.finalize()
        await self.close()

    def _start_mqtt_listener(self):
        if self.mqtt is None:
            raise RuntimeError("MQTT client is not initialized")

        task = asyncio.create_task(self.mqtt.listen())
        self.loops.add(task)
        task.add_done_callback(self.loops.discard)

        task = asyncio.create_task(self.mqtt.process_queue())
        self.loops.add(task)
        task.add_done_callback(self.loops.discard)

    def schedule_loop(
        self,
        interval_in_seconds: int,
        handles: Callable | list[Callable],
        delay_start: int = 0,
        args: list[Any] | None = None,
    ):
        loop = asyncio.create_task(
            self.run_loop(interval_in_seconds, handles, delay_start, args)
        )
        self.loops.add(loop)
        loop.add_done_callback(self.loops.discard)

    async def run_loop(
        self,
        interval_in_seconds: int,
        handles: Callable | list[Callable],
        delay_start: int = 0,
        args: list[Any] | None = None,
    ):
        if not isinstance(handles, list):
            handles = [handles]

        await asyncio.sleep(delay_start)

        while not self.cancel_request.is_set():
            execution_time = 0
            start_time = time()
            for handle in handles:
                await handle(*args or [])
            execution_time = time() - start_time

            if execution_time < interval_in_seconds:
                await asyncio.sleep(interval_in_seconds - execution_time)
            else:
                await asyncio.sleep(interval_in_seconds)

    async def close(self):
        try:
            await asyncio.wait_for(
                asyncio.gather(
                    *[
                        service.close()
                        for service in [
                            self.storage,
                            self.powerflow,
                            self.monitoring,
                            self.weather,
                        ]
                        if service
                    ]
                ),
                timeout=5,
            )
        except asyncio.TimeoutError:
            logger.warning("Timeout while closing tasks, proceeding with shutdown.")
