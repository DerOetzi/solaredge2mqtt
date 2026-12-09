from __future__ import annotations

from typing import TYPE_CHECKING

from solaredge2mqtt.core.events import EventBus
from solaredge2mqtt.core.exceptions import ConfigurationException, InvalidDataException
from solaredge2mqtt.core.mqtt.events import MQTTPublishEvent
from solaredge2mqtt.core.timer.events import Interval10MinTriggerEvent
from solaredge2mqtt.services.weather.events import (
    WeatherOfflineEvent,
    WeatherOnlineEvent,
    WeatherUpdateEvent,
)
from solaredge2mqtt.services.weather.openmeteo import OpenMeteoProvider
from solaredge2mqtt.services.weather.openweathermap import OpenWeatherMapProvider
from solaredge2mqtt.services.weather.provider import WeatherProviderClient
from solaredge2mqtt.services.weather.result import WeatherResult
from solaredge2mqtt.services.weather.settings import WeatherProvider

if TYPE_CHECKING:
    from solaredge2mqtt.core.settings import ServiceSettings

PROVIDERS: dict[WeatherProvider, type[WeatherProviderClient]] = {
    WeatherProvider.OPENMETEO: OpenMeteoProvider,
    WeatherProvider.OPENWEATHERMAP: OpenWeatherMapProvider,
}


class WeatherClient:
    def __init__(self, settings: ServiceSettings) -> None:
        self.settings = settings.weather
        self.provider = PROVIDERS[self.settings.provider](
            settings.location, settings.weather
        )

        EventBus.register(self)

    @EventBus.subscribe(Interval10MinTriggerEvent)
    async def loop(self, event: Interval10MinTriggerEvent | None) -> None:
        try:
            weather = await self.get_weather()
            await EventBus.emit(WeatherOnlineEvent(self.settings.debounce_cycles))
            await EventBus.emit(WeatherUpdateEvent(weather))
            await EventBus.emit(
                MQTTPublishEvent(
                    "weather/current", weather.current, self.settings.retain
                )
            )
        except (ConfigurationException, InvalidDataException):
            await EventBus.emit(WeatherOfflineEvent())
            raise

    async def get_weather(self) -> WeatherResult:
        return await self.provider.get_weather()

    async def close(self) -> None:
        await self.provider.close()
