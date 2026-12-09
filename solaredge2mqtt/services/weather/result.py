from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime
from typing import Any, ClassVar

from pydantic import Field, field_serializer

from solaredge2mqtt.core.models import Solaredge2MQTTBaseModel

WeatherData = dict[str, str | float | int | datetime | None]

PROVIDER_FIELD = "weather_provider"


class CanonicalWeatherAdapter:
    PROVIDER_FIELD: ClassVar[str] = PROVIDER_FIELD
    PROVIDER_NAME: ClassVar[str]
    CANONICAL_FIELDS: ClassVar[dict[str, str]]

    @classmethod
    def convert_value(cls, field: str, value: Any) -> Any:
        return value

    @classmethod
    def to_canonical_field(cls, field: str, value: Any) -> tuple[str, Any] | None:
        canonical_name = cls.CANONICAL_FIELDS.get(field)
        if canonical_name is None:
            return None

        return canonical_name, cls.convert_value(field, value)

    @classmethod
    def to_canonical(cls, values: Mapping[str, Any]) -> WeatherData:
        canonical: WeatherData = {cls.PROVIDER_FIELD: cls.PROVIDER_NAME}

        for field, value in values.items():
            translated = cls.to_canonical_field(field, value)
            if translated is None:
                continue

            canonical_name, canonical_value = translated
            canonical[canonical_name] = canonical_value

        return canonical


class WeatherSnapshot(Solaredge2MQTTBaseModel):
    """One interval of weather in pvlearn's canonical schema.

    Every provider adapter translates its own payload onto these names, so
    nothing behind the weather service knows which provider a snapshot came
    from beyond the `weather_provider` field it carries. The fields mirror
    `pvlearn.schema`; a provider that does not deliver one leaves it unset.
    """

    time: datetime
    weather_provider: str

    cloud_cover: float | None = Field(default=None)
    temperature: float | None = Field(default=None)
    apparent_temperature: float | None = Field(default=None)
    dew_point: float | None = Field(default=None)
    relative_humidity: float | None = Field(default=None)
    surface_pressure: float | None = Field(default=None)
    precipitation: float | None = Field(default=None)
    precipitation_probability: float | None = Field(default=None)
    uv_index: float | None = Field(default=None)
    visibility: float | None = Field(default=None)
    wind_speed: float | None = Field(default=None)
    wind_gust: float | None = Field(default=None)
    ghi: float | None = Field(default=None)
    dni: float | None = Field(default=None)
    dhi: float | None = Field(default=None)

    condition_code: int | None = Field(default=None)

    wind_direction: float | None = Field(default=None)

    @field_serializer("time")
    def serialize_time(self, time: datetime, _info) -> str:
        return time.astimezone().isoformat()

    @property
    def localtime(self) -> datetime:
        return self.time.astimezone()

    @property
    def year(self) -> int:
        return self.localtime.year

    @property
    def month(self) -> int:
        return self.localtime.month

    @property
    def day(self) -> int:
        return self.localtime.day

    @property
    def hour(self) -> int:
        return self.localtime.hour

    def model_dump_canonical(self) -> WeatherData:
        """The snapshot as pvlearn consumes it, without the unset features."""
        return self.model_dump(exclude={"timestamp", "time"}, exclude_none=True)


class WeatherResult(Solaredge2MQTTBaseModel):
    """What a weather provider delivers, translated onto the canonical schema."""

    weather_provider: str
    current: WeatherSnapshot
    hourly: list[WeatherSnapshot]
