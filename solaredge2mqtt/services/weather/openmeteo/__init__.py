from __future__ import annotations

from typing import Any, ClassVar

from solaredge2mqtt.services.weather.openmeteo.models import OpenMeteoForecast
from solaredge2mqtt.services.weather.provider import WeatherProviderClient
from solaredge2mqtt.services.weather.result import WeatherResult


class OpenMeteoProvider(WeatherProviderClient):
    PROVIDER_LABEL: ClassVar[str] = "Open-Meteo"

    URL: ClassVar[str] = "https://api.open-meteo.com/v1/forecast"

    def request_params(self) -> dict[str, str | int | float]:
        return OpenMeteoForecast.request_params(
            self.location.latitude_value, self.location.longitude_value
        )

    def translate(self, answer: dict[str, Any]) -> WeatherResult:
        return OpenMeteoForecast.model_validate(answer).to_result()
