"""Tests for the Open-Meteo provider client."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from aiohttp import ClientResponseError, RequestInfo

from solaredge2mqtt.core.exceptions import InvalidDataException
from solaredge2mqtt.core.settings.models import LocationSettings
from solaredge2mqtt.services.weather.openmeteo import OpenMeteoProvider
from solaredge2mqtt.services.weather.openmeteo.models import OpenMeteoForecast
from solaredge2mqtt.services.weather.settings import WeatherSettings


@pytest.fixture
def provider():
    """An Open-Meteo provider for Berlin."""
    return OpenMeteoProvider(
        LocationSettings(latitude=52.52, longitude=13.405), WeatherSettings()
    )


@pytest.fixture
def forecast_answer():
    """A short Open-Meteo forecast answer."""
    return {
        "latitude": 52.52,
        "longitude": 13.42,
        "current": {
            "time": 1796827500,
            "interval": 900,
            "temperature_2m": 4.0,
            "cloud_cover": 100,
            "weather_code": 61,
        },
        "hourly": {
            "time": [1796824800, 1796828400, 1796832000],
            "temperature_2m": [4.0, 4.0, 4.8],
            "shortwave_radiation": [15.5, 2.5, 0.0],
        },
    }


class TestOpenMeteoProvider:
    """Tests for requesting and translating Open-Meteo answers."""

    def test_request_params(self, provider):
        """The request carries the location and no api key."""
        params = provider.request_params()

        assert params == OpenMeteoForecast.request_params(52.52, 13.405)
        assert "appid" not in params

    @pytest.mark.asyncio
    async def test_get_weather(self, provider, forecast_answer):
        """The answer is translated canonically."""
        provider._get = AsyncMock(return_value=forecast_answer)

        result = await provider.get_weather()

        assert provider._get.call_args.args[0] == OpenMeteoProvider.URL
        assert result.weather_provider == "openmeteo"
        assert result.current.condition_code == 61
        assert len(result.hourly) == 2
        assert result.hourly[0].ghi == pytest.approx(2.5)

    @pytest.mark.asyncio
    async def test_http_error(self, provider):
        """HTTP errors name the provider and the status."""
        provider._get = AsyncMock(
            side_effect=ClientResponseError(
                request_info=MagicMock(spec=RequestInfo), history=(), status=400
            )
        )

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert exc_info.value.message == (
            "Unable to read weather data from Open-Meteo (HTTP 400)"
        )

    @pytest.mark.asyncio
    async def test_invalid_answer(self, provider):
        """An answer without time becomes invalid data."""
        provider._get = AsyncMock(return_value={"current": {"temperature_2m": 4.0}})

        with pytest.raises(InvalidDataException) as exc_info:
            await provider.get_weather()

        assert "Invalid weather data from Open-Meteo" in exc_info.value.message
