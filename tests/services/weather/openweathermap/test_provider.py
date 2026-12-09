"""Tests for the OpenWeatherMap provider client."""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientResponseError, RequestInfo
from pydantic import SecretStr

from solaredge2mqtt.core.exceptions import InvalidDataException
from solaredge2mqtt.core.settings.models import LocationSettings
from solaredge2mqtt.services.weather.openweathermap import OpenWeatherMapProvider
from solaredge2mqtt.services.weather.settings import WeatherProvider, WeatherSettings


def http_error(status: int) -> ClientResponseError:
    """An aiohttp error with the given status."""
    return ClientResponseError(
        request_info=MagicMock(spec=RequestInfo), history=(), status=status
    )


@pytest.fixture
def provider():
    """An OpenWeatherMap provider for Berlin."""
    return OpenWeatherMapProvider(
        LocationSettings(latitude=52.52, longitude=13.405),
        WeatherSettings(
            provider=WeatherProvider.OPENWEATHERMAP,
            api_key=SecretStr("test_api_key"),
            language="de",
        ),
    )


@pytest.fixture
def onecall_answer():
    """A One Call answer with a current block."""
    return {
        "lat": 52.52,
        "lon": 13.405,
        "timezone": "Europe/Berlin",
        "timezone_offset": 3600,
        "current": {
            "dt": 1609459200,
            "sunrise": 1609488000,
            "sunset": 1609520400,
            "temp": 5.5,
            "feels_like": 2.3,
            "pressure": 1013,
            "humidity": 80,
            "dew_point": 2.5,
            "uvi": 0.5,
            "clouds": 75,
            "visibility": 10000,
            "wind_speed": 5.5,
            "wind_deg": 220,
            "weather": [
                {
                    "id": 803,
                    "main": "Clouds",
                    "description": "broken clouds",
                    "icon": "04d",
                }
            ],
        },
        "hourly": [],
    }


class TestOpenWeatherMapProvider:
    """Tests for requesting and translating One Call answers."""

    def test_request_params(self, provider):
        """The request carries location, language and api key."""
        params = provider.request_params()

        assert params["lat"] == pytest.approx(52.52)
        assert params["lon"] == pytest.approx(13.405)
        assert params["lang"] == "de"
        assert params["appid"] == "test_api_key"
        assert params["units"] == "metric"

    @pytest.mark.asyncio
    async def test_get_weather(self, provider, onecall_answer):
        """The One Call answer is translated canonically."""
        provider._get = AsyncMock(return_value=onecall_answer)

        result = await provider.get_weather()

        assert provider._get.call_args.args[0] == OpenWeatherMapProvider.URL
        assert result.weather_provider == "openweathermap"
        assert result.current.temperature == pytest.approx(5.5)
        assert result.current.cloud_cover == pytest.approx(75.0)
        assert result.current.condition_code == 3

    @pytest.mark.asyncio
    async def test_no_answer(self, provider):
        """A connection problem yields no answer."""
        provider._get = AsyncMock(return_value=None)

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert exc_info.value.message == (
            "Unable to read weather data from OpenWeatherMap"
        )

    @pytest.mark.asyncio
    async def test_invalid_api_key(self, provider):
        """401 names the api key or the subscription."""
        provider._get = AsyncMock(side_effect=http_error(401))

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert "Invalid OpenWeatherMap API key" in exc_info.value.message

    @pytest.mark.asyncio
    async def test_other_http_error(self, provider):
        """Other statuses are named in the message."""
        provider._get = AsyncMock(side_effect=http_error(500))

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert exc_info.value.message == (
            "Unable to read weather data from OpenWeatherMap (HTTP 500)"
        )

    @pytest.mark.asyncio
    async def test_timeout(self, provider):
        """A timeout becomes invalid data."""
        provider._get = AsyncMock(side_effect=asyncio.TimeoutError())

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert exc_info.value.message == (
            "Unable to read weather data from OpenWeatherMap (timeout)"
        )

    @pytest.mark.asyncio
    async def test_invalid_answer(self, provider):
        """An answer that does not validate becomes invalid data."""
        provider._get = AsyncMock(return_value={"current": {}})

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert "Invalid weather data from OpenWeatherMap" in exc_info.value.message
