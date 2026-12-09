"""Tests for weather settings module."""

import pytest
from pydantic import SecretStr, ValidationError

from solaredge2mqtt.core.exceptions import ConfigurationException
from solaredge2mqtt.services.weather.settings import (
    WeatherProvider,
    WeatherSettings,
)


class TestWeatherSettings:
    """Tests for WeatherSettings class."""

    def test_weather_settings_defaults(self):
        """Test WeatherSettings default values."""
        settings = WeatherSettings()

        assert settings.api_key is None
        assert settings.language == "en"
        assert settings.retain is False

    def test_weather_settings_custom_values(self):
        """Test WeatherSettings with custom values."""
        settings = WeatherSettings(
            api_key=SecretStr("test_api_key_123"),
            language="de",
            retain=True,
        )

        assert settings.api_key_secret == "test_api_key_123"
        assert settings.language == "de"
        assert settings.retain is True

    def test_default_provider_is_openmeteo(self):
        """Open-Meteo needs no api key and is the default."""
        settings = WeatherSettings()

        assert settings.provider == WeatherProvider.OPENMETEO
        assert settings.has_api_key is False

    def test_openweathermap_with_api_key(self):
        """OpenWeatherMap is accepted with an api key."""
        settings = WeatherSettings(
            provider=WeatherProvider.OPENWEATHERMAP, api_key=SecretStr("test_api_key")
        )

        assert settings.provider == WeatherProvider.OPENWEATHERMAP
        assert settings.has_api_key is True

    def test_openweathermap_without_api_key_raises(self):
        """OpenWeatherMap without api key is a configuration error, no fallback."""
        with pytest.raises(ConfigurationException) as exc_info:
            WeatherSettings(provider=WeatherProvider.OPENWEATHERMAP)

        assert exc_info.value.component == "weather"

    def test_openweathermap_with_empty_api_key_raises(self):
        """An empty api key counts as missing."""
        with pytest.raises(ConfigurationException):
            WeatherSettings(
                provider=WeatherProvider.OPENWEATHERMAP, api_key=SecretStr("")
            )

    def test_unknown_provider_is_rejected(self):
        """Only the supported providers validate."""
        with pytest.raises(ValidationError):
            WeatherSettings(provider="darksky")  # type: ignore[arg-type]

    def test_weather_settings_api_key_is_secret(self):
        """Test that api_key is a SecretStr."""
        settings = WeatherSettings(api_key=SecretStr("my_secret_key"))

        assert isinstance(settings.api_key, SecretStr)
        assert str(settings.api_key) != "my_secret_key"  # Should be masked

    def test_weather_settings_language_options(self):
        """Test various language options."""
        for lang in ["en", "de", "fr", "es", "it"]:
            settings = WeatherSettings(language=lang)
            assert settings.language == lang

    def test_api_key_secret_raises_when_missing(self):
        """api_key_secret should raise when api_key is not set."""
        settings = WeatherSettings()

        with pytest.raises(ConfigurationException):
            _ = settings.api_key_secret
