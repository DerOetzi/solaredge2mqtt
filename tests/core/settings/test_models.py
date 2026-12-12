"""Tests for core settings models module."""

import tempfile
from pathlib import Path

import pytest

from solaredge2mqtt.core.exceptions import ConfigurationException
from solaredge2mqtt.core.logging.models import LoggingLevelEnum
from solaredge2mqtt.core.settings.loader import ConfigurationLoader
from solaredge2mqtt.core.settings.models import LocationSettings
from solaredge2mqtt.services.weather.settings import WeatherProvider


class TestLocationSettings:
    """Tests for LocationSettings class."""

    def test_location_settings_creation(self):
        """Test LocationSettings creation with valid data."""
        location = LocationSettings(latitude=52.520008, longitude=13.404954)

        assert location.latitude == pytest.approx(52.520008)
        assert location.longitude == pytest.approx(13.404954)

    def test_location_settings_validation(self):
        """Test LocationSettings validation."""
        try:
            LocationSettings(
                latitude="invalid",  # pyright: ignore[reportArgumentType]
                longitude=13.404954,
            )
            raise AssertionError("Expected validation error for invalid latitude")
        except (ValueError, TypeError):
            pass

    def test_latitude_value_raises_when_not_configured(self):
        """latitude_value raises when latitude is missing."""
        location = LocationSettings(latitude=None, longitude=13.4)

        with pytest.raises(ConfigurationException):
            _ = location.latitude_value

    def test_longitude_value_raises_when_not_configured(self):
        """longitude_value raises when longitude is missing."""
        location = LocationSettings(latitude=52.5, longitude=None)

        with pytest.raises(ConfigurationException):
            _ = location.longitude_value


class TestServiceSettings:
    """Tests for ServiceSettings class."""

    def test_service_settings_loads_from_yaml(self):
        """Test ServiceSettings loads configuration from YAML files."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create configuration file
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "interval: 10\n"
                "logging_level: DEBUG\n"
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "  port: 1502\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "  port: 1883\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.interval == 10
            assert settings.logging_level == LoggingLevelEnum.DEBUG
            assert settings.modbus.host == "192.168.1.100"  # noqa: S1313
            assert settings.modbus.port == 1502
            assert settings.mqtt.broker == "mqtt.example.com"
            assert settings.mqtt.port == 1883

    def test_service_settings_with_override_data(self):
        """Test ServiceSettings with override data for testing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create minimal configuration file
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n  host: 192.168.1.100\nmqtt:\n  broker: mqtt.example.com\n"
            )

            # Override interval for testing
            settings = ConfigurationLoader.load_configuration(
                tmpdir, override_data={"interval": 15}
            )

            assert settings.interval == 15
            assert settings.modbus.host == "192.168.1.100"  # noqa: S1313
            assert settings.mqtt.broker == "mqtt.example.com"

    def test_is_location_configured_true(self):
        """Test is_location_configured returns True when location is set."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"  # noqa: S1313
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "location:\n"
                "  latitude: 52.520008\n"
                "  longitude: 13.404954\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.location.is_configured is True
            assert settings.location.latitude == pytest.approx(52.520008)
            assert settings.location.longitude == pytest.approx(13.404954)

    def test_is_location_configured_false(self):
        """Test is_location_configured returns False when location is not set."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n  host: 192.168.1.100\nmqtt:\n  broker: mqtt.example.com\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.location.is_configured is False
            assert settings.location.latitude is None
            assert settings.location.longitude is None

    def test_storage_settings_from_configuration(self):
        """Storage settings are read from the configuration file."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            secrets_file = Path(tmpdir) / "secrets.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "storage:\n"
                "  enable: true\n"
                "  filename: history.db\n"
                "  retention_raw: 12\n"
            )
            secrets_file.write_text("mqtt_password: test_password\n")

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.storage.is_configured is True
            assert settings.storage.filename == "history.db"
            assert settings.storage.retention_raw == 12

    def test_storage_defaults_without_configuration(self):
        """Storage is enabled with defaults when the section is missing."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n  host: 192.168.1.100\nmqtt:\n  broker: mqtt.example.com\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.storage.is_configured is True
            assert settings.storage.filename == "solaredge2mqtt.db"
            assert settings.storage.retention_months == 0
            assert settings.storage.retention_raw == 25

    def test_is_weather_configured_requires_location(self):
        """Test is_weather_configured returns False when location is not set."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            secrets_file = Path(tmpdir) / "secrets.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "weather:\n"
                "  api_key: !secret weather_api_key\n"
            )
            secrets_file.write_text("weather_api_key: test_key\n")

            settings = ConfigurationLoader.load_configuration(tmpdir)

            # Weather configured but location not, returns False
            assert settings.is_weather_enabled is False
            assert settings.location.is_configured is False

    def test_location_enables_open_meteo_weather(self):
        """Without weather section the location alone enables Open-Meteo."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "location:\n"
                "  latitude: 52.520008\n"
                "  longitude: 13.404954\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.is_weather_enabled is True
            assert settings.weather.provider == WeatherProvider.OPENMETEO

    def test_openweathermap_without_api_key_fails_loading(self):
        """No silent fallback to Open-Meteo for a missing api key."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "config_version: 2\n"
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "weather:\n"
                "  provider: openweathermap\n"
            )

            with pytest.raises(ConfigurationException) as exc_info:
                ConfigurationLoader.load_configuration(tmpdir)

            assert exc_info.value.component == "weather"

    @pytest.mark.usefixtures("default_cache_dir")
    def test_is_forecast_configured_requires_location_and_weather(self):
        """Test is_forecast_configured requires both location and weather."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "forecast:\n"
                "  enable: true\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            # Forecast enabled but missing location and weather
            assert settings.is_forecast_enabled is False

    def test_default_values(self):
        """Test ServiceSettings has correct default values."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            config_file.write_text(
                "modbus:\n  host: 192.168.1.100\nmqtt:\n  broker: mqtt.example.com\n"
            )

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.interval == 5
            assert settings.logging_level == LoggingLevelEnum.INFO
            assert settings.powerflow is not None
            assert settings.energy is not None
            assert settings.prices is not None

    @pytest.mark.usefixtures("default_cache_dir")
    def test_is_forecast_enabled_true_when_weather_and_location_configured(self):
        """Forecast is enabled when weather and location are configured."""
        with tempfile.TemporaryDirectory() as tmpdir:
            config_file = Path(tmpdir) / "configuration.yml"
            secrets_file = Path(tmpdir) / "secrets.yml"
            config_file.write_text(
                "modbus:\n"
                "  host: 192.168.1.100\n"
                "mqtt:\n"
                "  broker: mqtt.example.com\n"
                "location:\n"
                "  latitude: 52.520008\n"
                "  longitude: 13.404954\n"
                "weather:\n"
                "  api_key: !secret weather_api_key\n"
                "forecast:\n"
                "  enable: true\n"
            )
            secrets_file.write_text("weather_api_key: test_key\n")

            settings = ConfigurationLoader.load_configuration(tmpdir)

            assert settings.is_weather_enabled is True
            assert settings.is_forecast_enabled is True
