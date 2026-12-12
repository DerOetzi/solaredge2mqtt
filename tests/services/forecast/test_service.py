"""Tests for ForecastService with mocked ML dependencies."""

from datetime import datetime, timedelta, timezone
from datetime import datetime as dt_class
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pandas import DataFrame
from pvlearn.exceptions import (
    InsufficientDataError,
    ModelNotTrainedError,
    SchemaMismatchError,
)

from solaredge2mqtt.core.exceptions import InvalidDataException
from solaredge2mqtt.core.settings.models import LocationSettings
from solaredge2mqtt.services.forecast.service import (
    ENERGY_FIELD,
    FREQUENT_TRAINING_INTERVAL_HOURS,
    LOCAL_TZ,
    MODEL_DIRECTORY,
    POWER_FIELD,
    THROTTLE_TRAINING_ROWS,
    THROTTLED_TRAINING_INTERVAL_HOURS,
    WH_PER_KWH,
    Forecaster,
    ForecastService,
)
from solaredge2mqtt.services.forecast.settings import ForecastSettings
from solaredge2mqtt.services.weather.events import WeatherUpdateEvent
from solaredge2mqtt.services.weather.openweathermap.models import (
    OpenWeatherMapCondition,
    OpenWeatherMapForecastData,
)
from solaredge2mqtt.services.weather.result import WeatherSnapshot

pytestmark = pytest.mark.usefixtures("default_cache_dir")


@pytest.fixture(autouse=True)
def mock_memory():
    """Mock joblib Memory to avoid file system operations."""
    with patch("pvlearn.forecaster.Memory") as mock:
        # Make Memory return None (disabled) instead of a MagicMock
        mock.return_value = None
        yield mock


@pytest.fixture(autouse=True)
def no_persisted_model():
    """Keep the tests off the real cache directory of the running user.

    Every service starts as if nothing had been persisted; the tests that
    cover persistence patch these two again themselves.
    """
    with (
        patch.object(
            Forecaster, "load", side_effect=ModelNotTrainedError("nothing persisted")
        ),
        patch.object(Forecaster, "save"),
    ):
        yield


class MockLocationSettings(LocationSettings):
    """Mock LocationSettings for testing."""

    def __init__(self, latitude=52.52, longitude=13.405):
        super().__init__(latitude=latitude, longitude=longitude)


def make_snapshot(hour=12, year=2024, month=6, day=15) -> WeatherSnapshot:
    """A canonical snapshot, translated the way the weather adapter does it."""
    if hour > 23:
        day += 1
        hour -= 24

    return OpenWeatherMapForecastData(
        dt=datetime(year, month, day, hour, tzinfo=timezone.utc),
        temp=25.0,
        humidity=50,
        clouds=20,
        pressure=1013,
        wind_speed=5.0,
        wind_deg=180,
        uvi=5.0,
        pop=0.1,
        weather=[
            OpenWeatherMapCondition(
                id=800, main="Clear", description="clear sky", icon="01d"
            )
        ],
    ).to_snapshot()


def snapshot_at_local_hour(hour: int) -> WeatherSnapshot:
    """Build a snapshot whose local hour is `hour`, whatever LOCAL_TZ is.

    The service buckets snapshots by local hour, so passing a UTC hour only
    works where the two happen to coincide.
    """
    utc = datetime(2024, 6, 15, hour, tzinfo=LOCAL_TZ).astimezone(timezone.utc)
    return make_snapshot(hour=utc.hour, year=utc.year, month=utc.month, day=utc.day)


class MockWeatherData:
    """Mock weather data wrapper."""

    def __init__(self, hourly=None):
        if hourly is None:
            hourly = [make_snapshot(hour=i) for i in range(48)]
        self.hourly = hourly


def _mock_records(storage, records):
    """Stub both storage read paths with the same list of records."""
    storage.query_pivot = AsyncMock(return_value=records)
    storage.query_days = AsyncMock(return_value=records)


class TestForecastServiceInit:
    """Tests for ForecastService initialization."""

    def test_forecast_service_init(self):
        """Test ForecastService initialization."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        assert service.settings == settings
        assert service.location == location
        assert service.storage == storage
        assert service.last_weather_forecast is None
        assert service.last_hour_forecast is None

    def test_forecast_service_creates_single_forecaster(self):
        """Test ForecastService creates one forecaster for the energy target."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        assert isinstance(service.forecaster, Forecaster)
        assert service.forecaster.config.interval_minutes == 60

    def test_forecast_service_subscribes_events(self, mock_event_bus):
        """Test ForecastService registers event handlers."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        mock_event_bus.register.assert_called_once_with(service)


class TestForecastServiceBattery:
    """Tests for ForecastService battery tracking and charge need calculation."""

    def make_service(self, **settings_kwargs) -> ForecastService:
        settings = ForecastSettings(enable=True, **settings_kwargs)
        location = MockLocationSettings()
        storage = MagicMock()
        return ForecastService(settings, location, storage)

    def make_battery(
        self,
        rated_energy: float,
        state_of_charge: float,
        maximum_charge_power: float = 5000.0,
    ) -> MagicMock:
        battery = MagicMock()
        battery.rated_energy = rated_energy
        battery.state_of_charge = state_of_charge
        battery.maximum_charge_power = maximum_charge_power
        return battery

    @pytest.mark.asyncio
    async def test_battery_update_sums_capacity_and_stored_energy(self):
        """battery_update should sum capacity/stored energy across units."""
        from solaredge2mqtt.services.modbus.events import ModbusUnitsReadEvent

        service = self.make_service()

        unit_leader = MagicMock()
        unit_leader.batteries = {
            # 9200 Wh capacity at 50% SOC -> 4600 Wh stored
            "battery0": self.make_battery(rated_energy=9200, state_of_charge=50.0)
        }
        unit_follower = MagicMock()
        unit_follower.batteries = {
            # 4600 Wh capacity at 25% SOC -> 1150 Wh stored
            "battery0": self.make_battery(rated_energy=4600, state_of_charge=25.0)
        }

        event = ModbusUnitsReadEvent(
            {"leader": unit_leader, "follower1": unit_follower}
        )
        await service.battery_update(event)

        assert service.last_battery_capacity_wh == 13800
        assert service.last_battery_stored_energy_wh == pytest.approx(5750)
        assert service.last_battery_max_charge_power_w == 10000

    @pytest.mark.asyncio
    async def test_battery_update_resets_when_no_battery_present(self):
        """battery_update should reset stored values when no battery is found."""
        from solaredge2mqtt.services.modbus.events import ModbusUnitsReadEvent

        service = self.make_service()
        service.last_battery_capacity_wh = 9200
        service.last_battery_stored_energy_wh = 4000

        unit = MagicMock()
        unit.batteries = {}

        event = ModbusUnitsReadEvent({"leader": unit})
        await service.battery_update(event)

        assert service.last_battery_capacity_wh is None
        assert service.last_battery_stored_energy_wh is None
        assert service.last_battery_max_charge_power_w is None

    def test_battery_charge_needed_wh_none_without_battery(self):
        """battery_charge_needed_wh should be None without known battery capacity."""
        service = self.make_service()

        assert service.battery_charge_needed_wh() is None

    def test_battery_charge_needed_wh_computes_deficit(self):
        """battery_charge_needed_wh applies target SOC and charge efficiency."""
        service = self.make_service(
            battery_target_soc=98.0, battery_charge_efficiency=0.92
        )
        service.last_battery_capacity_wh = 9200
        service.last_battery_stored_energy_wh = 4600

        target_energy_wh = 9200 * 98.0 / 100
        expected = (target_energy_wh - 4600) / 0.92

        assert service.battery_charge_needed_wh() == pytest.approx(expected)

    def test_battery_charge_slot_cap_wh_none_without_power(self):
        """No cap is applied when the battery reports no charge power."""
        service = self.make_service()

        assert service.battery_charge_slot_cap_wh() is None

        service.last_battery_max_charge_power_w = 0.0

        assert service.battery_charge_slot_cap_wh() is None

    def test_battery_charge_slot_cap_wh_scales_to_the_pv_side(self):
        """The cap is raised by the charge efficiency to match the need."""
        service = self.make_service(battery_charge_efficiency=0.92)
        service.last_battery_max_charge_power_w = 5000.0

        assert service.battery_charge_slot_cap_wh() == pytest.approx(5000 / 0.92)

    def test_battery_charge_needed_wh_zero_when_target_already_met(self):
        """battery_charge_needed_wh returns 0 if battery is already at/above target."""
        service = self.make_service(battery_target_soc=50.0)
        service.last_battery_capacity_wh = 9200
        service.last_battery_stored_energy_wh = 9000

        assert service.battery_charge_needed_wh() == 0.0


class TestForecastServiceWeatherUpdate:
    """Tests for ForecastService weather_update method."""

    @pytest.mark.asyncio
    async def test_weather_update_stores_forecast(self):
        """Test weather_update stores the weather forecast."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        weather_data = MockWeatherData()
        event = MagicMock(spec=WeatherUpdateEvent)
        event.weather = weather_data

        await service.weather_update(event)

        assert service.last_weather_forecast == weather_data.hourly

    @pytest.mark.asyncio
    async def test_weather_update_initializes_last_hour_forecast(self):
        """Test weather_update initializes last_hour_forecast dict."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        weather_data = MockWeatherData()
        event = MagicMock(spec=WeatherUpdateEvent)
        event.weather = weather_data

        await service.weather_update(event)

        assert service.last_hour_forecast is not None
        assert isinstance(service.last_hour_forecast, dict)

    @pytest.mark.asyncio
    async def test_weather_update_stores_current_hour(self):
        """Test weather_update stores current hour's forecast."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        # Use the current UTC datetime to construct forecast data so the
        # local-hour conversion inside the service matches what we expect.
        now_utc = dt_class.now(timezone.utc)
        now_local = now_utc.astimezone(LOCAL_TZ)
        current_hour = now_local.hour
        hourly_data = [
            make_snapshot(
                hour=now_utc.hour,
                year=now_utc.year,
                month=now_utc.month,
                day=now_utc.day,
            )
        ]
        weather_data = MockWeatherData(hourly=hourly_data)
        event = MagicMock(spec=WeatherUpdateEvent)
        event.weather = weather_data

        await service.weather_update(event)

        assert service.last_hour_forecast is not None
        assert current_hour in service.last_hour_forecast
        assert service.last_hour_forecast[current_hour] == hourly_data[0]

    @pytest.mark.asyncio
    async def test_weather_update_cleans_old_hours(self):
        """Test weather_update removes old hour forecasts."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)

        # Pre-populate with old hours
        service.last_hour_forecast = {
            0: MagicMock(),
            5: MagicMock(),
            10: MagicMock(),
        }

        # Update with current hour 12
        hourly_data = [make_snapshot(hour=12)]
        weather_data = MockWeatherData(hourly=hourly_data)
        event = MagicMock(spec=WeatherUpdateEvent)
        event.weather = weather_data

        with patch("solaredge2mqtt.services.forecast.service.datetime") as mock_dt:
            mock_now = MagicMock()
            mock_now.hour = 12
            mock_dt.now.return_value = mock_now
            mock_now.astimezone.return_value = mock_now
            mock_now.__sub__ = lambda self, x: MagicMock(spec=["hour"], hour=11)

            await service.weather_update(event)

        # Old hours (0, 5, 10) should be removed, only 12 and 11 kept
        assert 0 not in service.last_hour_forecast
        assert 5 not in service.last_hour_forecast
        assert 10 not in service.last_hour_forecast

    @pytest.mark.asyncio
    async def test_weather_update_writes_last_hour_training_data(self):
        """weather_update should trigger training write for previous hour."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()

        service = ForecastService(settings, location, storage)
        service.write_new_training_data = AsyncMock()

        hourly_data = [snapshot_at_local_hour(11)]
        weather_data = MockWeatherData(hourly=hourly_data)
        event = MagicMock(spec=WeatherUpdateEvent)
        event.weather = weather_data

        with patch("solaredge2mqtt.services.forecast.service.datetime") as mock_dt:
            mock_now = MagicMock()
            mock_now.hour = 12
            mock_last_hour = MagicMock()
            mock_last_hour.hour = 11

            mock_dt.now.return_value = mock_now
            mock_now.astimezone.return_value = mock_now
            mock_now.__sub__.return_value = mock_last_hour

            await service.weather_update(event)

        service.write_new_training_data.assert_awaited_once_with(hourly_data[0])


class TestForecastServiceWriteTrainingData:
    """Tests for ForecastService write_new_training_data method."""

    @pytest.mark.asyncio
    async def test_write_new_training_data_calls_storage(self):
        """Test write_new_training_data writes to storage."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.query_production_last_hour = AsyncMock(
            return_value={
                "power": 1000.0,
                "energy": 5.0,
            }
        )
        storage.write_point = AsyncMock()

        service = ForecastService(settings, location, storage)

        weather_forecast = make_snapshot(hour=11)

        with patch(
            "solaredge2mqtt.services.forecast.service.datetime"
        ) as mock_datetime:
            mock_now = datetime(2024, 6, 15, 12, 30, tzinfo=timezone.utc)
            mock_datetime.now.return_value = mock_now

            await service.write_new_training_data(weather_forecast)

        storage.query_production_last_hour.assert_awaited_once()
        storage.write_point.assert_called_once()

    @pytest.mark.asyncio
    async def test_write_new_training_data_raises_on_missing_production(self):
        """Test write_new_training_data raises when production data missing."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.query_production_last_hour = AsyncMock(return_value=None)

        service = ForecastService(settings, location, storage)

        weather_forecast = make_snapshot(hour=11)

        with pytest.raises(InvalidDataException) as exc_info:
            await service.write_new_training_data(weather_forecast)

        assert "Missing production data" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_write_new_training_data_triggers_train_at_20min(self):
        """Test write_new_training_data triggers training at minute 20."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.query_production_last_hour = AsyncMock(
            return_value={
                "power": 1000.0,
                "energy": 5.0,
            }
        )
        storage.write_point = AsyncMock()

        service = ForecastService(settings, location, storage)
        service.scheduled_training = AsyncMock()

        weather_forecast = make_snapshot(hour=11)

        with patch(
            "solaredge2mqtt.services.forecast.service.datetime"
        ) as mock_datetime:
            # Minute 25 -> (25 // 10) * 10 = 20
            mock_now = datetime(2024, 6, 15, 12, 25, tzinfo=timezone.utc)
            mock_datetime.now.return_value = mock_now

            await service.write_new_training_data(weather_forecast)

        service.scheduled_training.assert_awaited_once()


class TestForecastServiceForecastLoop:
    """Tests for ForecastService forecast_loop method."""

    @pytest.mark.asyncio
    async def test_forecast_loop_raises_without_weather(self):
        """Test forecast_loop raises when no weather forecast available."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        service = ForecastService(settings, location, storage)

        service.forecaster.model_pipeline = MagicMock()

        with pytest.raises(InvalidDataException) as exc_info:
            await service.forecast_loop(MagicMock())

        assert "Missing weather forecast" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_forecast_loop_triggers_training_if_not_trained(self):
        """Test forecast_loop triggers training when models not trained."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        _mock_records(storage, [])
        storage.write_points = AsyncMock()

        service = ForecastService(settings, location, storage)

        def mock_train_impl():
            """Mock train that sets the forecaster up as trained."""
            mock_pipeline = MagicMock()
            # Return realistic predictions in Wh: [1000, 1200]
            mock_pipeline.predict.return_value = [1000.0, 1200.0]
            service.forecaster.model_pipeline = mock_pipeline
            service.forecaster.training_completed.set()

        service.train = AsyncMock(side_effect=mock_train_impl)

        # Forecaster not trained initially (model_pipeline is None)
        service.last_weather_forecast = [
            make_snapshot(),
            make_snapshot(hour=13),
        ]

        # forecast_loop should call train and then proceed
        await service.forecast_loop(MagicMock())

        service.train.assert_called_once()

    @pytest.mark.asyncio
    async def test_train_raises_without_training_data(self):
        """Training an empty frame would leave an unusable model behind."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        _mock_records(storage, [])

        service = ForecastService(settings, location, storage)
        service.training = MagicMock()

        with pytest.raises(InvalidDataException):
            await service.train()

        service.training.assert_not_called()

    @pytest.mark.asyncio
    async def test_predict_wraps_pvlearn_errors(self):
        """pvlearn errors should surface as InvalidDataException."""
        from pvlearn.exceptions import ModelNotTrainedError

        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        service = ForecastService(settings, location, storage)
        service.last_weather_forecast = [make_snapshot()]

        service.forecaster = MagicMock()
        service.forecaster.is_trained = True
        service.forecaster.predict = AsyncMock(
            side_effect=ModelNotTrainedError("no model")
        )

        with pytest.raises(InvalidDataException):
            await service.predict()


class TestForecastServicePublishForecast:
    """Tests for ForecastService publish_forecast method."""

    @pytest.mark.asyncio
    async def test_publish_forecast_empty_data(self, mock_event_bus):
        """Test publish_forecast does nothing with empty data."""
        settings = ForecastSettings(enable=True, retain=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        _mock_records(storage, [])

        service = ForecastService(settings, location, storage)

        await service.publish_forecast()

        # No events should be emitted when data is empty
        mock_event_bus.emit.assert_not_called()

    @pytest.mark.asyncio
    async def test_publish_forecast_emits_events(self, mock_event_bus):
        """Test publish_forecast emits MQTT and Forecast events."""
        settings = ForecastSettings(enable=True, retain=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        # Create mock forecast data
        forecast_data = DataFrame(
            {
                "_time": [
                    datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc),
                    datetime(2024, 6, 15, 13, 0, tzinfo=timezone.utc),
                ],
                "power": [1000, 1200],
                "energy": [1.0, 1.2],
            }
        )
        forecast_data["_time"] = forecast_data["_time"].dt.tz_convert(LOCAL_TZ)

        _mock_records(storage, forecast_data.to_dict("records"))

        service = ForecastService(settings, location, storage)

        await service.publish_forecast()

        # Should emit 2 events (MQTTPublishEvent and ForecastEvent)
        assert mock_event_bus.emit.call_count == 2

    @pytest.mark.asyncio
    async def test_publish_forecast_includes_battery_charge_needed_wh(
        self, mock_event_bus
    ):
        """Test publish_forecast forwards the computed battery charge need."""
        settings = ForecastSettings(
            enable=True, battery_target_soc=98.0, battery_charge_efficiency=0.92
        )
        location = MockLocationSettings()
        storage = AsyncMock()

        forecast_data = DataFrame(
            {
                "_time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                "power": [1000],
                "energy": [1.0],
            }
        )
        forecast_data["_time"] = forecast_data["_time"].dt.tz_convert(LOCAL_TZ)
        _mock_records(storage, forecast_data.to_dict("records"))

        service = ForecastService(settings, location, storage)
        service.last_battery_capacity_wh = 9200
        service.last_battery_stored_energy_wh = 4600

        await service.publish_forecast()

        mqtt_event = mock_event_bus.emit.call_args_list[0].args[0]
        expected = (9200 * 98.0 / 100 - 4600) / 0.92
        assert mqtt_event.payload.battery_charge_needed_wh == pytest.approx(expected)

    @pytest.mark.asyncio
    async def test_publish_forecast_raises_on_invalid_time(self):
        """publish_forecast should reject non-datetime time values."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        forecast_data = DataFrame(
            {
                "_time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                "power": [1000.0],
                "energy": [1.0],
            }
        )
        _mock_records(storage, forecast_data.to_dict("records"))

        service = ForecastService(settings, location, storage)
        invalid_frame = forecast_data.copy()
        invalid_frame["time"] = ["invalid"]

        with patch(
            "solaredge2mqtt.services.forecast.service.frame_from_records",
            return_value=invalid_frame,
        ):
            with pytest.raises(InvalidDataException):
                await service.publish_forecast()

    @pytest.mark.asyncio
    async def test_publish_forecast_converts_kwh_back_to_wh(self, mock_event_bus):
        """Stored kWh have to become the Wh the published model speaks."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        forecast_data = DataFrame(
            {
                "_time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                "power": [1500],
                "energy": [1.5],
            }
        )
        forecast_data["_time"] = forecast_data["_time"].dt.tz_convert(LOCAL_TZ)
        _mock_records(storage, forecast_data.to_dict("records"))

        service = ForecastService(settings, location, storage)

        await service.publish_forecast()

        forecast = mock_event_bus.emit.call_args_list[0].args[0].payload
        assert list(forecast.energy_period.values()) == [1.5 * WH_PER_KWH]
        # Deprecated shim, identical values until the field is dropped.
        assert forecast.power_period == forecast.energy_period

    @pytest.mark.asyncio
    async def test_publish_forecast_raises_on_invalid_energy(self):
        """publish_forecast should reject non-numeric energy values."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        forecast_data = DataFrame(
            {
                "_time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                "power": [1000.0],
                "energy": ["invalid"],
            }
        )
        _mock_records(storage, forecast_data.to_dict("records"))

        service = ForecastService(settings, location, storage)
        with pytest.raises(InvalidDataException):
            await service.publish_forecast()


class TestForecastServiceWritePeriods:
    """Tests for ForecastService._write_periods method."""

    @pytest.mark.asyncio
    async def test_write_periods(self):
        """Test _write_periods creates points."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.write_points = AsyncMock()

        service = ForecastService(settings, location, storage)

        periods = DataFrame(
            {
                "time": [
                    datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc),
                    datetime(2024, 6, 15, 13, 0, tzinfo=timezone.utc),
                ],
                ENERGY_FIELD: [1500, 2000],
            }
        )
        periods["time"] = periods["time"].dt.tz_convert(LOCAL_TZ)

        await service._write_periods(periods)

        storage.write_points.assert_called_once()
        call_args = storage.write_points.call_args[0][0]
        assert len(call_args) == 2  # 2 points

    @pytest.mark.asyncio
    async def test_write_periods_converts_wh_to_kwh(self):
        """pvlearn publishes Wh, the measurement has always stored kWh."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.write_points = AsyncMock()

        service = ForecastService(settings, location, storage)

        periods = DataFrame(
            {
                "time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                ENERGY_FIELD: [1500],
            }
        )
        periods["time"] = periods["time"].dt.tz_convert(LOCAL_TZ)

        await service._write_periods(periods)

        point = storage.write_points.call_args[0][0][0]
        assert point.fields[ENERGY_FIELD] == 1.5
        # Deprecated shim: mean power in W equals energy in Wh at 60 minutes.
        # The value stays an integer, the type the field has always carried.
        assert point.fields[POWER_FIELD] == 1500
        assert isinstance(point.fields[POWER_FIELD], int)

    @pytest.mark.asyncio
    async def test_write_periods_raises_on_invalid_time(self):
        """_write_periods should reject non-datetime values."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        service = ForecastService(settings, location, storage)
        periods = DataFrame({"time": ["invalid"], ENERGY_FIELD: [1500]})

        with pytest.raises(InvalidDataException):
            await service._write_periods(periods)

    @pytest.mark.asyncio
    async def test_write_periods_raises_on_invalid_energy(self):
        """_write_periods should reject non-numeric energy values."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        service = ForecastService(settings, location, storage)
        periods = DataFrame(
            {
                "time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                ENERGY_FIELD: ["invalid"],
            }
        )

        with pytest.raises(InvalidDataException):
            await service._write_periods(periods)


class TestForecastServiceTrain:
    """Tests for ForecastService.train method."""

    @pytest.mark.asyncio
    async def test_train_queries_dataframe(self):
        """Test train queries training data from storage."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()

        # Create mock dataframe
        mock_df = DataFrame(
            {
                "_time": [
                    datetime.now(timezone.utc) + timedelta(hours=i) for i in range(100)
                ],
                "energy": [100.0 + i for i in range(100)],
                "power": [1000 + i * 10 for i in range(100)],
                "clouds": [50] * 100,
            }
        )
        mock_df["_time"] = mock_df["_time"].astype("datetime64[ns, UTC]")

        _mock_records(storage, mock_df.to_dict("records"))

        service = ForecastService(settings, location, storage)

        # Mock the training method to avoid actual ML training
        with patch.object(service, "training"):
            await service.train()

        storage.query_pivot.assert_awaited_once()

    def test_training_passes_canonical_frame_to_forecaster(self):
        """training should translate the stored schema before training."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()
        service = ForecastService(settings, location, storage)

        service.forecaster = MagicMock()

        data = DataFrame(
            {
                "_time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                "time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                ENERGY_FIELD: [1500.0],
                POWER_FIELD: [1500.0],
                "cloud_cover": [20],
                "condition_code": [0],
                "weather_provider": ["openweathermap"],
            }
        )
        service.training(data)

        trained_with = service.forecaster.train.call_args[0][0]
        assert list(trained_with.columns) == [
            "time",
            ENERGY_FIELD,
            "cloud_cover",
            "condition_code",
            "weather_provider",
        ]
        assert trained_with["condition_code"].iloc[0] == 0
        assert trained_with["weather_provider"].iloc[0] == "openweathermap"

    def test_training_wraps_pvlearn_errors(self):
        """pvlearn errors should surface as InvalidDataException."""
        from pvlearn.exceptions import InsufficientDataError

        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = MagicMock()
        service = ForecastService(settings, location, storage)

        service.forecaster = MagicMock()
        service.forecaster.train.side_effect = InsufficientDataError("too little")

        with pytest.raises(InvalidDataException):
            service.training(DataFrame({"time": [], ENERGY_FIELD: []}))


class TestForecastServiceTrainingSchedule:
    """Tests for the throttled retraining schedule."""

    @staticmethod
    def _service(settings: ForecastSettings, rows: int = 1) -> ForecastService:
        storage = AsyncMock()
        _mock_records(
            storage,
            [
                {
                    "_time": datetime(2024, 6, 15, tzinfo=timezone.utc)
                    + timedelta(hours=index),
                    ENERGY_FIELD: 1000.0,
                }
                for index in range(rows)
            ],
        )

        return ForecastService(settings, MockLocationSettings(), storage)

    @staticmethod
    def _forecaster_mock(hyperparameters_tuned_at: datetime | None = None) -> MagicMock:
        """A forecaster that carries the tuning timestamp like the real one."""
        forecaster = MagicMock()
        forecaster.hyperparameters_tuned_at = hyperparameters_tuned_at
        return forecaster

    @staticmethod
    def _frame() -> DataFrame:
        return DataFrame(
            {
                "time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                ENERGY_FIELD: [1500.0],
            }
        )

    def test_interval_is_hourly_while_training_data_is_sparse(self):
        """Below the throttle threshold the model is rebuilt every hour."""
        service = self._service(ForecastSettings(enable=True))

        assert (
            service.training_interval_hours(THROTTLE_TRAINING_ROWS - 1)
            == FREQUENT_TRAINING_INTERVAL_HOURS
        )

    def test_interval_is_throttled_with_enough_training_data(self):
        """From the threshold on the model is rebuilt once a day."""
        service = self._service(ForecastSettings(enable=True))

        assert (
            service.training_interval_hours(THROTTLE_TRAINING_ROWS)
            == THROTTLED_TRAINING_INTERVAL_HOURS
        )

    def test_configured_interval_overrides_the_adaptive_one(self):
        """A configured interval wins over the amount of training data."""
        service = self._service(
            ForecastSettings(enable=True, training_interval_hours=6)
        )

        assert service.training_interval_hours(THROTTLE_TRAINING_ROWS) == 6
        assert service.training_interval_hours(1) == 6

    @pytest.mark.asyncio
    async def test_scheduled_training_trains_on_first_run(self):
        """Without a previous run the training always happens."""
        service = self._service(ForecastSettings(enable=True))

        with patch.object(service, "train") as train:
            await service.scheduled_training()

        train.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_scheduled_training_skips_within_the_interval(self):
        """A recent training run suppresses the next hourly one."""
        service = self._service(ForecastSettings(enable=True), rows=1000)
        service.last_training = datetime.now().astimezone() - timedelta(hours=2)

        with patch.object(service, "train") as train:
            await service.scheduled_training()

        train.assert_not_awaited()

    @pytest.mark.asyncio
    async def test_scheduled_training_trains_after_the_interval(self):
        """Once the interval has passed the model is rebuilt again."""
        service = self._service(ForecastSettings(enable=True), rows=1000)
        service.last_training = datetime.now().astimezone() - timedelta(hours=24)

        with patch.object(service, "train") as train:
            await service.scheduled_training()

        train.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_scheduled_training_raises_without_training_data(self):
        """An empty storage is still an error, as it was before."""
        service = self._service(ForecastSettings(enable=True), rows=0)

        with (
            patch.object(service, "train") as train,
            pytest.raises(InvalidDataException),
        ):
            await service.scheduled_training()

        train.assert_not_awaited()

    def test_hyperparametertuning_stays_off_when_disabled(self):
        """Without the setting no training run ever tunes."""
        service = self._service(ForecastSettings(enable=True))

        assert service.hyperparametertuning_due() is False

    def test_hyperparametertuning_due_on_first_run(self):
        """The first training run after a start tunes."""
        service = self._service(
            ForecastSettings(enable=True, hyperparametertuning=True)
        )

        assert service.hyperparametertuning_due() is True

    def test_hyperparametertuning_not_due_within_the_interval(self):
        """A recent search suppresses the next one."""
        service = self._service(
            ForecastSettings(enable=True, hyperparametertuning=True)
        )
        service.forecaster.hyperparameters_tuned_at = (
            datetime.now().astimezone() - timedelta(days=3)
        )

        assert service.hyperparametertuning_due() is False

    def test_hyperparametertuning_due_after_the_interval(self):
        """After the configured days the search runs again."""
        service = self._service(
            ForecastSettings(enable=True, hyperparametertuning=True)
        )
        service.forecaster.hyperparameters_tuned_at = (
            datetime.now().astimezone() - timedelta(days=7)
        )

        assert service.hyperparametertuning_due() is True

    def test_hyperparametertuning_on_every_run_with_zero_interval(self):
        """A zero interval keeps the search on every training run."""
        service = self._service(
            ForecastSettings(
                enable=True,
                hyperparametertuning=True,
                hyperparametertuning_interval_days=0,
            )
        )
        service.forecaster.hyperparameters_tuned_at = datetime.now().astimezone()

        assert service.hyperparametertuning_due() is True

    @pytest.mark.asyncio
    async def test_train_records_the_run_and_asks_for_tuning(self):
        """A successful first run stores its timestamp and tunes."""
        settings = ForecastSettings(enable=True, hyperparametertuning=True)
        storage = AsyncMock()
        service = ForecastService(settings, MockLocationSettings(), storage)
        service.forecaster = self._forecaster_mock()

        await service.train(self._frame())

        assert service.last_training is not None
        assert service.forecaster.train.call_args.kwargs["hyperparametertuning"] is True

    @pytest.mark.asyncio
    async def test_train_skips_tuning_within_the_interval(self):
        """A recent search keeps the next run untuned."""
        settings = ForecastSettings(enable=True, hyperparametertuning=True)
        storage = AsyncMock()
        service = ForecastService(settings, MockLocationSettings(), storage)
        service.forecaster = self._forecaster_mock(
            hyperparameters_tuned_at=datetime.now().astimezone() - timedelta(days=1)
        )

        await service.train(self._frame())

        assert (
            service.forecaster.train.call_args.kwargs["hyperparametertuning"] is False
        )

    @pytest.mark.asyncio
    async def test_failed_training_stays_due(self):
        """A failed run leaves the training due for the next hour."""
        settings = ForecastSettings(enable=True)
        storage = AsyncMock()
        service = ForecastService(settings, MockLocationSettings(), storage)
        service.forecaster = self._forecaster_mock()
        service.forecaster.train.side_effect = InsufficientDataError("too little")

        with pytest.raises(InvalidDataException):
            await service.train(self._frame())

        assert service.last_training is None


class TestForecastServiceModelPersistence:
    """Tests for restoring and persisting the trained model."""

    @staticmethod
    def _settings(cachingdir: Path, **kwargs) -> ForecastSettings:
        return ForecastSettings(enable=True, cachingdir=str(cachingdir), **kwargs)

    def test_restores_the_persisted_model(self, tmp_path):
        """A persisted model is loaded instead of trained again."""
        restored = MagicMock()
        restored.metadata.trained_at = datetime(2026, 8, 6, 3, 20, tzinfo=timezone.utc)

        with patch.object(Forecaster, "load", return_value=restored) as load:
            service = ForecastService(
                self._settings(tmp_path), MockLocationSettings(), MagicMock()
            )

        assert service.forecaster is restored
        assert service.last_training == restored.metadata.trained_at
        assert load.call_args[0][0] == tmp_path / MODEL_DIRECTORY

    def test_restored_model_without_metadata_keeps_the_training_due(self, tmp_path):
        """A model without a sidecar timestamp is trained on the next trigger."""
        restored = MagicMock()
        restored.metadata = None

        with patch.object(Forecaster, "load", return_value=restored):
            service = ForecastService(
                self._settings(tmp_path), MockLocationSettings(), MagicMock()
            )

        assert service.forecaster is restored
        assert service.last_training is None

    def test_starts_fresh_without_a_persisted_model(self, tmp_path):
        """Nothing persisted yet leaves an untrained forecaster behind."""
        with patch.object(
            Forecaster, "load", side_effect=ModelNotTrainedError("nothing")
        ):
            service = ForecastService(
                self._settings(tmp_path), MockLocationSettings(), MagicMock()
            )

        assert isinstance(service.forecaster, Forecaster)
        assert service.forecaster.is_trained is False
        assert service.last_training is None

    def test_starts_fresh_when_the_persisted_model_does_not_match(self, tmp_path):
        """A model of another setup or release is discarded."""
        with patch.object(
            Forecaster, "load", side_effect=SchemaMismatchError("other release")
        ):
            service = ForecastService(
                self._settings(tmp_path), MockLocationSettings(), MagicMock()
            )

        assert isinstance(service.forecaster, Forecaster)
        assert service.last_training is None

    def test_no_persistence_without_a_cache_directory(self):
        """Without a cache directory nothing is loaded or saved."""
        settings = ForecastSettings(enable=True, cachingdir=None)

        with patch.object(Forecaster, "load") as load:
            service = ForecastService(settings, MockLocationSettings(), MagicMock())

        service.forecaster = MagicMock()
        service.save_model()

        load.assert_not_called()
        service.forecaster.save.assert_not_called()
        assert service.model_directory is None

    def test_training_persists_the_model(self, tmp_path):
        """A finished training run writes the model next to the cache."""
        service = ForecastService(
            self._settings(tmp_path), MockLocationSettings(), MagicMock()
        )
        service.forecaster = MagicMock()

        service.training(
            DataFrame(
                {
                    "time": [datetime(2024, 6, 15, 12, 0, tzinfo=timezone.utc)],
                    ENERGY_FIELD: [1500.0],
                }
            )
        )

        service.forecaster.save.assert_called_once_with(tmp_path / MODEL_DIRECTORY)

    def test_a_failed_save_keeps_the_trained_model(self, tmp_path):
        """A model that cannot be written is still used."""
        service = ForecastService(
            self._settings(tmp_path), MockLocationSettings(), MagicMock()
        )
        service.forecaster = MagicMock()
        service.forecaster.save.side_effect = OSError("read-only file system")

        service.save_model()

        service.forecaster.save.assert_called_once()


class TestForecastServiceAddLastHourPvProduction:
    """Tests for ForecastService.add_last_hour_pv_production method."""

    @pytest.mark.asyncio
    async def test_add_last_hour_pv_production(self):
        """Test add_last_hour_pv_production adds production data."""
        settings = ForecastSettings(enable=True)
        location = MockLocationSettings()
        storage = AsyncMock()
        storage.query_production_last_hour = AsyncMock(
            return_value={
                POWER_FIELD: 1234.5,
                ENERGY_FIELD: 1.567,
            }
        )

        service = ForecastService(settings, location, storage)

        training_data = {"temp": 25.0, "clouds": 20}

        result = await service.add_last_hour_pv_production(training_data)

        # Power is rounded using Python's built-in round()
        assert result[POWER_FIELD] == round(1234.5)
        # Energy is rounded to 2 decimal places
        assert result[ENERGY_FIELD] == pytest.approx(1.57)


class TestForecastServicePredictElapsedToday:
    """Tests for ForecastService.predict_elapsed_today method."""

    NOW = dt_class(2026, 8, 6, 11, 24, tzinfo=timezone.utc).astimezone(LOCAL_TZ)
    DAY_START = NOW.replace(hour=0, minute=0, second=0, microsecond=0)

    @staticmethod
    def _service(storage) -> tuple[ForecastService, MagicMock]:
        service = ForecastService(
            ForecastSettings(enable=True), MockLocationSettings(), storage
        )
        forecaster = MagicMock()
        forecaster.is_trained = True
        service.forecaster = forecaster
        return service, forecaster

    @staticmethod
    def _training_frame(hours: list[datetime]) -> DataFrame:
        data = DataFrame(
            {
                "_time": hours,
                ENERGY_FIELD: [1000.0 + index for index in range(len(hours))],
                "clouds": [50.0] * len(hours),
                "weather_id": [800.0] * len(hours),
            }
        )
        data["_time"] = data["_time"].dt.tz_convert("UTC")
        return data

    def _frozen_clock(self):
        clock = patch("solaredge2mqtt.services.forecast.service.datetime")
        mocked = clock.start()
        mocked.now.return_value = self.NOW
        return clock

    @pytest.mark.asyncio
    async def test_predicts_todays_hours_before_the_current_one(self):
        """The weather forecast starts now, so the elapsed hours come from history."""
        hours = [
            self.DAY_START - timedelta(hours=1),
            self.DAY_START,
            self.DAY_START + timedelta(hours=10),
            self.NOW.replace(minute=0, second=0, microsecond=0),
        ]

        storage = AsyncMock()
        _mock_records(storage, self._training_frame(hours).to_dict("records"))

        service, forecaster = self._service(storage)
        forecaster.predict = AsyncMock(return_value=DataFrame())

        clock = self._frozen_clock()
        try:
            await service.predict_elapsed_today()
        finally:
            clock.stop()

        storage.query_pivot.assert_awaited_once()
        predicted_with = forecaster.predict.call_args[0][0]
        assert list(predicted_with["time"]) == hours[1:3]

    @pytest.mark.asyncio
    async def test_trains_when_the_forecaster_is_untrained(self):
        storage = AsyncMock()
        _mock_records(storage, [])

        service, forecaster = self._service(storage)
        forecaster.is_trained = False

        with patch.object(service, "train", new=AsyncMock()) as train:
            await service.predict_elapsed_today()

        train.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_returns_empty_frame_without_history(self):
        storage = AsyncMock()
        _mock_records(storage, [])

        service, _ = self._service(storage)

        assert (await service.predict_elapsed_today()).empty

    @pytest.mark.asyncio
    async def test_returns_empty_frame_when_no_hour_has_elapsed_today(self):
        """Right after midnight there is nothing of today to reconstruct."""
        storage = AsyncMock()
        _mock_records(
            storage,
            self._training_frame([self.DAY_START - timedelta(hours=2)]).to_dict(
                "records"
            ),
        )

        service, forecaster = self._service(storage)

        clock = self._frozen_clock()
        try:
            assert (await service.predict_elapsed_today()).empty
        finally:
            clock.stop()

        forecaster.predict.assert_not_called()

    @pytest.mark.asyncio
    async def test_wraps_pvlearn_errors(self):
        from pvlearn.exceptions import ModelNotTrainedError

        storage = AsyncMock()
        _mock_records(
            storage, self._training_frame([self.DAY_START]).to_dict("records")
        )

        service, forecaster = self._service(storage)
        forecaster.predict = AsyncMock(side_effect=ModelNotTrainedError("no model"))

        clock = self._frozen_clock()
        try:
            with pytest.raises(InvalidDataException):
                await service.predict_elapsed_today()
        finally:
            clock.stop()
