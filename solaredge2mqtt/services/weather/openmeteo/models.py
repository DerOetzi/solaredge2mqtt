from __future__ import annotations

from datetime import datetime
from typing import ClassVar

from pydantic import Field

from solaredge2mqtt.core.models import Solaredge2MQTTBaseModel
from solaredge2mqtt.services.weather.result import (
    CanonicalWeatherAdapter,
    WeatherResult,
    WeatherSnapshot,
)
from solaredge2mqtt.services.weather.settings import WeatherProvider

OpenMeteoValue = float | int | None


class OpenMeteoForecast(Solaredge2MQTTBaseModel, CanonicalWeatherAdapter):
    PROVIDER_NAME: ClassVar[str] = WeatherProvider.OPENMETEO.value

    FORECAST_HOURS: ClassVar[int] = 48

    SECONDS_PER_HOUR: ClassVar[int] = 3600

    CANONICAL_FIELDS: ClassVar[dict[str, str]] = {
        "cloud_cover": "cloud_cover",
        "temperature_2m": "temperature",
        "apparent_temperature": "apparent_temperature",
        "dew_point_2m": "dew_point",
        "relative_humidity_2m": "relative_humidity",
        "pressure_msl": "surface_pressure",
        "precipitation": "precipitation",
        "precipitation_probability": "precipitation_probability",
        "uv_index": "uv_index",
        "visibility": "visibility",
        "wind_speed_10m": "wind_speed",
        "wind_gusts_10m": "wind_gust",
        "wind_direction_10m": "wind_direction",
        "weather_code": "condition_code",
        "shortwave_radiation": "ghi",
        "direct_normal_irradiance": "dni",
        "diffuse_radiation": "dhi",
    }

    PRECEDING_HOUR_FIELDS: ClassVar[frozenset[str]] = frozenset(
        {
            "precipitation",
            "shortwave_radiation",
            "direct_normal_irradiance",
            "diffuse_radiation",
        }
    )

    FRACTION_FIELDS: ClassVar[frozenset[str]] = frozenset({"precipitation_probability"})

    INTEGER_FIELDS: ClassVar[frozenset[str]] = frozenset({"weather_code"})

    current: dict[str, OpenMeteoValue] = Field(default_factory=dict)
    hourly: dict[str, list[OpenMeteoValue]] = Field(default_factory=dict)

    @classmethod
    def request_params(
        cls, latitude: float, longitude: float
    ) -> dict[str, str | int | float]:
        fields = ",".join(cls.CANONICAL_FIELDS)
        return {
            "latitude": latitude,
            "longitude": longitude,
            "current": fields,
            "hourly": fields,
            "forecast_hours": cls.FORECAST_HOURS + 1,
            "timeformat": "unixtime",
            "wind_speed_unit": "ms",
        }

    def to_result(self) -> WeatherResult:
        return WeatherResult(
            weather_provider=self.PROVIDER_NAME,
            current=self._current_snapshot(),
            hourly=self._hourly_snapshots(),
        )

    def _current_snapshot(self) -> WeatherSnapshot:
        values = dict(self.current)
        interval = values.get("interval")
        precipitation = values.get("precipitation")
        if interval and precipitation is not None:
            values["precipitation"] = precipitation * self.SECONDS_PER_HOUR / interval

        return self._snapshot(self._time_of(values.get("time")), values)

    def _hourly_snapshots(self) -> list[WeatherSnapshot]:
        times = self.hourly.get("time", [])
        snapshots = []

        for index in range(len(times) - 1):
            values = {
                field: self._hourly_value(field, index)
                for field in self.CANONICAL_FIELDS
            }
            snapshots.append(self._snapshot(self._time_of(times[index]), values))

        return snapshots

    def _hourly_value(self, field: str, index: int) -> OpenMeteoValue:
        series = self.hourly.get(field)
        if series is None:
            return None

        if field in self.PRECEDING_HOUR_FIELDS:
            index += 1

        return series[index] if index < len(series) else None

    def _snapshot(
        self, time: datetime, values: dict[str, OpenMeteoValue]
    ) -> WeatherSnapshot:
        return WeatherSnapshot.model_validate(
            {"time": time, **self.to_canonical(values)}
        )

    @classmethod
    def convert_value(cls, field: str, value: OpenMeteoValue) -> OpenMeteoValue:
        if value is None:
            return None

        if field in cls.FRACTION_FIELDS:
            return value / 100

        if field in cls.INTEGER_FIELDS:
            return int(value)

        return value

    @staticmethod
    def _time_of(timestamp: OpenMeteoValue) -> datetime:
        if timestamp is None:
            raise ValueError("Open-Meteo answer without time")

        return (
            datetime.fromtimestamp(int(timestamp))
            .astimezone()
            .replace(minute=0, second=0, microsecond=0)
        )
