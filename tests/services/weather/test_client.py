"""Tests for the WeatherClient provider switch."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import SecretStr

from solaredge2mqtt.core.exceptions import InvalidDataException
from solaredge2mqtt.core.mqtt.events import MQTTPublishEvent
from solaredge2mqtt.core.settings.models import LocationSettings
from solaredge2mqtt.core.timer.events import Interval10MinTriggerEvent
from solaredge2mqtt.services.weather import WeatherClient
from solaredge2mqtt.services.weather.events import (
    WeatherOfflineEvent,
    WeatherOnlineEvent,
    WeatherUpdateEvent,
)
from solaredge2mqtt.services.weather.openmeteo import OpenMeteoProvider
from solaredge2mqtt.services.weather.openweathermap import OpenWeatherMapProvider
from solaredge2mqtt.services.weather.settings import WeatherProvider, WeatherSettings


def service_settings(weather: WeatherSettings) -> MagicMock:
    """Service settings with a location and the given weather settings."""
    settings = MagicMock()
    settings.location = LocationSettings(latitude=52.52, longitude=13.405)
    settings.weather = weather
    return settings


@pytest.fixture
def client(mock_event_bus):
    """A weather client on the default provider with a mocked provider call."""
    weather_client = WeatherClient(service_settings(WeatherSettings(retain=True)))
    weather_client.provider = MagicMock()
    weather_client.provider.get_weather = AsyncMock()
    weather_client.provider.close = AsyncMock()
    return weather_client


class TestProviderSwitch:
    """Tests for choosing the provider client."""

    def test_default_is_openmeteo(self, mock_event_bus):
        """Without provider setting Open-Meteo is used."""
        client = WeatherClient(service_settings(WeatherSettings()))

        assert isinstance(client.provider, OpenMeteoProvider)
        mock_event_bus.register.assert_called_once_with(client)

    def test_openweathermap(self, mock_event_bus):
        """provider: openweathermap selects the One Call client."""
        weather = WeatherSettings(
            provider=WeatherProvider.OPENWEATHERMAP, api_key=SecretStr("test_api_key")
        )

        client = WeatherClient(service_settings(weather))

        assert isinstance(client.provider, OpenWeatherMapProvider)
        assert client.provider.settings is weather

    @pytest.mark.asyncio
    async def test_get_weather_delegates(self, client):
        """The switch hands out what the provider delivers."""
        result = await client.get_weather()

        assert result is client.provider.get_weather.return_value

    @pytest.mark.asyncio
    async def test_close_delegates(self, client):
        """Closing the switch closes the provider session."""
        await client.close()

        client.provider.close.assert_awaited_once()


class TestWeatherClientLoop:
    """Tests for the periodic weather update."""

    @pytest.mark.asyncio
    async def test_loop_success(self, client, mock_event_bus):
        """Online state, update event and MQTT publish in that order."""
        await client.loop(Interval10MinTriggerEvent())

        events = [call.args[0] for call in mock_event_bus.emit.call_args_list]
        assert len(events) == 3
        assert isinstance(events[0], WeatherOnlineEvent)
        assert isinstance(events[1], WeatherUpdateEvent)
        assert isinstance(events[2], MQTTPublishEvent)
        assert events[2].topic == "weather/current"
        assert events[2].retain is True

    @pytest.mark.asyncio
    async def test_loop_sets_offline_state_on_weather_error(
        self, client, mock_event_bus
    ):
        """Known errors mark the weather API offline and propagate."""
        client.provider.get_weather.side_effect = InvalidDataException("boom")

        with pytest.raises(InvalidDataException):
            await client.loop(Interval10MinTriggerEvent())

        events = [call.args[0] for call in mock_event_bus.emit.call_args_list]
        assert any(isinstance(event, WeatherOfflineEvent) for event in events)
