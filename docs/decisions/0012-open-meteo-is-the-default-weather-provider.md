# 0012 — Open-Meteo is the default weather provider

**Status:** Accepted
**Extends:** [ADR 0008](0008-the-weather-service-speaks-canonically.md)
**Context:** OpenWeatherMap was the only weather provider. It needs an account, an API key and a One Call subscription, and it delivers no solar irradiance. The canonical schema reserves `ghi`, `dni` and `dhi`, but OpenWeatherMap never filled them. Open-Meteo needs no key, delivers all three, and reports its condition codes in WMO 4677 already, the code space [ADR 0002](0002-canonical-weather-schema.md) chose for `condition_code`.

## Decision 1: `weather.provider` selects the adapter, Open-Meteo is the default

**Decision:** `WeatherSettings.provider` is `openmeteo` or `openweathermap` and defaults to `openmeteo`. Each provider is a package under `services/weather/` with its answer models and a client derived from `WeatherProviderClient` (`services/weather/provider.py`), which owns the request, the error handling and the translation into a `WeatherResult`. `services/weather/openmeteo/` stamps `openmeteo` onto every row, `services/weather/openweathermap/` holds the former One Call adapter. The answer models of both providers derive from `CanonicalWeatherAdapter` (`services/weather/result.py`). It owns `PROVIDER_FIELD` and the renaming onto the canonical names, while each provider declares its `PROVIDER_NAME` and `CANONICAL_FIELDS` and converts its own values in `convert_value`: WMO codes for OpenWeatherMap, percent to fraction for Open-Meteo. The InfluxDB migration takes `PROVIDER_FIELD` from there and only the field mapping from the OpenWeatherMap model, because the imported history was written by OpenWeatherMap. `WeatherClient` is only the switch: it picks the provider client by the setting, publishes the result, and reports the service online or offline.

**Context:** ADR 0008 moved the translation into the adapter, so a second provider changes nothing behind the weather service. The forecast service, the storage and the published topic keep working on `WeatherSnapshot`.

**Consequence:** The weather service is enabled by the location alone, because there is no API key left to act as a switch. Installations that had a location but no API key start calling Open-Meteo after the upgrade.

## Decision 2: no fallback for OpenWeatherMap without a key

**Decision:** `provider: openweathermap` without `api_key` raises a `ConfigurationException` while the configuration loads. The service does not start.

**Context:** A silent fallback to Open-Meteo would hide a broken secret reference and change the training data without the user noticing.

**Consequence:** The error names the component and the fix, and `run()` now logs the message of a `ConfigurationException` instead of a bare "Configuration error".

## Decision 3: existing OpenWeatherMap configurations stay on OpenWeatherMap

**Decision:** Configuration version 2 sets `provider: openweathermap` in every `weather` section that has an `api_key` and no `provider`. The migration from environment variables applies the same rule.

**Context:** An API key in the configuration is an explicit choice of OpenWeatherMap. Switching such installations without asking would quietly drop the paid subscription and change the training data.

**Consequence:** Like every configuration upgrade, the file is rewritten once, with a backup, and its comments are lost. Users who want Open-Meteo remove `provider` and `api_key`.

## Decision 4: the Open-Meteo values are aligned with the stored history

**Decision:**

- `shortwave_radiation`, `direct_normal_irradiance`, `diffuse_radiation` and `precipitation` are read from the step after a snapshot's timestamp. The adapter requests 49 hours and returns 48.
- `precipitation_probability` is divided by 100.
- `pressure_msl` maps to `surface_pressure`.
- Wind is requested in m/s.
- The current precipitation is scaled from its 15-minute interval to an hourly rate.

**Context:** Open-Meteo reports these four variables for the hour before the timestamp. A training row covers the hour after it, because its energy is the production from the full hour onwards. Without the shift, the model would learn irradiance one hour late. The stored OpenWeatherMap history holds the probability as a fraction, sea level pressure under `surface_pressure`, and wind in m/s. Mixing scales in one feature would make the rows of both providers incomparable.

**Consequence:** Rows of both providers use the same units and the same meaning for each feature. `surface_pressure` holds sea level pressure for both providers, despite its name. Rows from OpenWeatherMap have no irradiance. The gradient boosting model in pvlearn handles missing values natively, so switching providers needs neither a retrain nor a migration.
