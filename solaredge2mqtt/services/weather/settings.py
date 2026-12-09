from typing import Any

from pydantic import BaseModel, Field, SecretStr, model_validator

from solaredge2mqtt.core.exceptions import ConfigurationException
from solaredge2mqtt.core.logging import logger
from solaredge2mqtt.core.models import EnumModel


class WeatherProvider(EnumModel):
    OPENMETEO = "openmeteo"
    OPENWEATHERMAP = "openweathermap"


class WeatherSettings(BaseModel):
    provider: WeatherProvider = Field(default=WeatherProvider.OPENMETEO)
    api_key: SecretStr | None = Field(default=None)
    language: str = Field(default="en")
    retain: bool = Field(default=False)
    debounce_cycles: int = Field(default=2)

    @model_validator(mode="after")
    def check_api_key(self) -> "WeatherSettings":
        if self.provider == WeatherProvider.OPENWEATHERMAP and not self.has_api_key:
            raise ConfigurationException(
                "weather",
                "Weather provider openweathermap requires an api_key. "
                "Set weather.api_key or switch to provider openmeteo.",
            )

        return self

    @property
    def has_api_key(self) -> bool:
        return self.api_key is not None and bool(self.api_key.get_secret_value())

    @property
    def api_key_secret(self) -> str:
        if self.api_key is None:
            raise ConfigurationException("weather", "Weather service has no api key.")

        return self.api_key.get_secret_value()


def keep_openweathermap(config_data: dict[str, Any], config_file: str = "") -> bool:
    weather = config_data.get("weather")

    if not isinstance(weather, dict) or "provider" in weather:
        return False

    if weather.get("api_key") is None:
        return False

    weather["provider"] = WeatherProvider.OPENWEATHERMAP.value

    logger.warning(
        "Open-Meteo is the new default weather provider. The configured "
        "OpenWeatherMap api_key is kept by setting weather.provider to "
        f"{WeatherProvider.OPENWEATHERMAP.value}. Remove both to switch to Open-Meteo."
    )

    return True
