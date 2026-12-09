from __future__ import annotations

from typing import Any, ClassVar

from solaredge2mqtt.services.weather.openweathermap.models import (
    OpenWeatherMapOneCall,
)
from solaredge2mqtt.services.weather.provider import WeatherProviderClient
from solaredge2mqtt.services.weather.result import WeatherResult


class OpenWeatherMapProvider(WeatherProviderClient):
    PROVIDER_LABEL: ClassVar[str] = "OpenWeatherMap"

    URL: ClassVar[str] = "https://api.openweathermap.org/data/3.0/onecall"

    STATUS_MESSAGES: ClassVar[dict[int, str]] = {
        401: "Invalid OpenWeatherMap API key or no subscription to OneCall-API"
    }

    def request_params(self) -> dict[str, str | int | float]:
        return {
            "lat": self.location.latitude_value,
            "lon": self.location.longitude_value,
            "exclude": "minutely,daily,alerts",
            "units": "metric",
            "lang": self.settings.language,
            "appid": self.settings.api_key_secret,
        }

    def translate(self, answer: dict[str, Any]) -> WeatherResult:
        return OpenWeatherMapOneCall.model_validate(answer).to_result()
