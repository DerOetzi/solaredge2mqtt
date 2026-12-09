"""Tests for the Open-Meteo adapter."""

from datetime import datetime

import pytest

from solaredge2mqtt.services.weather.openmeteo.models import OpenMeteoForecast

HOUR_0 = 1796824800
HOUR_1 = HOUR_0 + 3600
HOUR_2 = HOUR_1 + 3600


def full_hourly() -> dict:
    """An hourly block with every requested variable over three steps."""
    hourly: dict = {"time": [HOUR_0, HOUR_1, HOUR_2]}
    for field in OpenMeteoForecast.CANONICAL_FIELDS:
        hourly[field] = [10.0, 20.0, 30.0]
    hourly["weather_code"] = [3, 61, 95]
    hourly["precipitation_probability"] = [50, 80, 100]
    return hourly


def forecast(hourly: dict) -> OpenMeteoForecast:
    """A forecast answer with a minimal current block."""
    return OpenMeteoForecast(current={"time": HOUR_0}, hourly=hourly)


class TestRequestParams:
    """Tests for the request the adapter sends."""

    def test_requests_every_canonical_variable(self):
        """Current and hourly ask for the same variables."""
        params = OpenMeteoForecast.request_params(52.52, 13.405)

        fields = ",".join(OpenMeteoForecast.CANONICAL_FIELDS)
        assert params["current"] == fields
        assert params["hourly"] == fields
        assert params["latitude"] == pytest.approx(52.52)
        assert params["longitude"] == pytest.approx(13.405)

    def test_requests_one_extra_hour_for_the_shift(self):
        """The preceding hour shift costs one step at the end."""
        params = OpenMeteoForecast.request_params(52.52, 13.405)

        assert params["forecast_hours"] == OpenMeteoForecast.FORECAST_HOURS + 1

    def test_requests_units_matching_the_stored_history(self):
        """Wind in m/s and unix timestamps."""
        params = OpenMeteoForecast.request_params(52.52, 13.405)

        assert params["wind_speed_unit"] == "ms"
        assert params["timeformat"] == "unixtime"


class TestHourly:
    """Tests for the hourly translation."""

    def test_drops_the_last_step(self):
        """The extra hour only feeds the shifted variables."""
        result = forecast(hourly=full_hourly()).to_result()

        assert len(result.hourly) == 2
        assert result.hourly[0].time == datetime.fromtimestamp(HOUR_0).astimezone()
        assert result.hourly[1].time == datetime.fromtimestamp(HOUR_1).astimezone()

    def test_shifts_preceding_hour_variables(self):
        """Radiation and precipitation of an hour are read from the next step."""
        snapshot = forecast(hourly=full_hourly()).to_result().hourly[0]

        assert snapshot.ghi == pytest.approx(20.0)
        assert snapshot.dni == pytest.approx(20.0)
        assert snapshot.dhi == pytest.approx(20.0)
        assert snapshot.precipitation == pytest.approx(20.0)

    def test_keeps_instant_variables_in_place(self):
        """Temperature and clouds describe the step itself."""
        snapshot = forecast(hourly=full_hourly()).to_result().hourly[0]

        assert snapshot.temperature == pytest.approx(10.0)
        assert snapshot.cloud_cover == pytest.approx(10.0)
        assert snapshot.wind_direction == pytest.approx(10.0)
        assert snapshot.surface_pressure == pytest.approx(10.0)

    def test_converts_probability_to_a_fraction(self):
        """The stored history holds precipitation probability as 0..1."""
        snapshot = forecast(hourly=full_hourly()).to_result().hourly[0]

        assert snapshot.precipitation_probability == pytest.approx(0.5)

    def test_condition_code_is_wmo_already(self):
        """Open-Meteo reports WMO codes, nothing to translate."""
        snapshot = forecast(hourly=full_hourly()).to_result().hourly[1]

        assert snapshot.condition_code == 61
        assert isinstance(snapshot.condition_code, int)

    def test_stamps_the_provider(self):
        """Every row names its provider for pvlearn."""
        result = forecast(hourly=full_hourly()).to_result()

        assert result.weather_provider == "openmeteo"
        assert all(row.weather_provider == "openmeteo" for row in result.hourly)

    def test_missing_variable_stays_unset(self):
        """A model without visibility yields a smaller feature set."""
        hourly = full_hourly()
        del hourly["visibility"]
        hourly["uv_index"] = [None, None, None]

        snapshot = forecast(hourly=hourly).to_result().hourly[0]

        assert snapshot.visibility is None
        assert snapshot.uv_index is None
        assert "visibility" not in snapshot.model_dump_canonical()

    def test_short_series_leaves_the_shifted_value_unset(self):
        """A series shorter than the time axis does not raise."""
        hourly = {"time": [HOUR_0, HOUR_1], "shortwave_radiation": [5.0]}

        snapshot = forecast(hourly=hourly).to_result().hourly[0]

        assert snapshot.ghi is None

    def test_empty_hourly(self):
        """No hourly block yields no hourly snapshots."""
        result = OpenMeteoForecast(current={"time": HOUR_0}).to_result()

        assert result.hourly == []


class TestCurrent:
    """Tests for the current snapshot."""

    def test_rounds_time_to_the_hour(self):
        """The current snapshot is bucketed like the hourly ones."""
        current = {"time": HOUR_0 + 900, "interval": 900, "temperature_2m": 4.0}

        snapshot = OpenMeteoForecast(current=current).to_result().current

        assert snapshot.time == datetime.fromtimestamp(HOUR_0).astimezone()
        assert snapshot.temperature == pytest.approx(4.0)

    def test_scales_precipitation_to_an_hourly_rate(self):
        """Current precipitation covers the interval, the schema means per hour."""
        current = {"time": HOUR_0, "interval": 900, "precipitation": 0.1}

        snapshot = OpenMeteoForecast(current=current).to_result().current

        assert snapshot.precipitation == pytest.approx(0.4)

    def test_keeps_precipitation_without_interval(self):
        """Without an interval there is nothing to scale by."""
        current = {"time": HOUR_0, "precipitation": 0.1}

        snapshot = OpenMeteoForecast(current=current).to_result().current

        assert snapshot.precipitation == pytest.approx(0.1)

    def test_does_not_shift_current_radiation(self):
        """Current radiation is a mean over its own interval."""
        current = {"time": HOUR_0, "interval": 900, "shortwave_radiation": 120.0}

        snapshot = OpenMeteoForecast(current=current).to_result().current

        assert snapshot.ghi == pytest.approx(120.0)

    def test_missing_time_raises(self):
        """An answer without time cannot be placed."""
        with pytest.raises(ValueError):
            OpenMeteoForecast(current={"temperature_2m": 4.0}).to_result()
