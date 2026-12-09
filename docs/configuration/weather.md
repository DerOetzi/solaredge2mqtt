# Weather

Pulls live weather data for your [location](index.md#location). On its own it publishes a
weather topic; its real purpose is feeding the [forecast](forecast.md) model.

The weather service starts as soon as the location is set. Without a `weather` section it uses
[Open-Meteo](https://open-meteo.com/), which needs no account and no API key.

```yaml
location:
  latitude: 52.520008
  longitude: 13.404954

# Optional, defaults shown
# weather:
#   provider: openmeteo   # openmeteo or openweathermap
#   retain: false         # Keep the last weather snapshot on the broker
#   debounce_cycles: 2    # Failed calls before the weather API is reported offline
```

`debounce_cycles` keeps a single failed API call from marking the weather service offline.

## Providers

| Provider | API key | Solar irradiance | Notes |
|---|---|---|---|
| `openmeteo` (default) | No | Yes | Free for non-commercial use |
| `openweathermap` | Yes | No | Needs a One Call API subscription |

### Open-Meteo

Open-Meteo is the default. Next to temperature, clouds and precipitation it delivers solar
irradiance: global horizontal (`ghi`), direct normal (`dni`) and diffuse horizontal (`dhi`).
OpenWeatherMap provides none of the three, and they describe the light on your panels better
than anything else.

The free API is meant for non-commercial use and allows 10,000 calls a day. The service calls it
every 10 minutes, which is 144 calls a day. See the
[Open-Meteo terms](https://open-meteo.com/en/terms) for details.

`api_key` and `language` have no effect with Open-Meteo.

### OpenWeatherMap

```yaml
weather:
  provider: openweathermap
  api_key: !secret weather_api_key  # Required for openweathermap

  # Optional, defaults shown
  # language: en                    # Language for the weather description
```

```yaml
# secrets.yml
weather_api_key: "your_openweathermap_api_key"
```

With `provider: openweathermap` and no `api_key`, the service refuses to start with a
configuration error. It does not fall back to Open-Meteo.

You need an OpenWeatherMap account, an API key, and a
[subscription](https://home.openweathermap.org/subscriptions) to the One Call API. The free tier
covers the request volume this service produces. See
[openweathermap.org](https://openweathermap.org/) for details.

!!! note "Upgrading from 3.x"

    Before 4.0, OpenWeatherMap was the only provider. On the first start, a configuration with a
    `weather.api_key` and no `provider` is rewritten to `provider: openweathermap`, so it keeps
    working as before. To switch to Open-Meteo, remove `provider` and `api_key`.

## Switching providers

You do not need to retrain or delete anything. Every stored hour records the provider that
delivered it. The forecast model treats the provider as a feature of the row, so the history
from the old provider stays useful. Hours from OpenWeatherMap have no irradiance values; the
model handles missing values. The model learns more from irradiance as Open-Meteo hours build up.

## The published payload

`weather/current` publishes the snapshot under the field names the forecast model uses, not the
provider's own:

`temperature`, `cloud_cover`, `relative_humidity`, `surface_pressure`, `wind_direction`, the WMO
`condition_code`, and the `weather_provider` that delivered it. With Open-Meteo, the payload also
carries `ghi`, `dni` and `dhi` in W/m².

`surface_pressure` is the pressure reduced to sea level for both providers.
`precipitation_probability` is a fraction between 0 and 1.

!!! warning "Renamed fields"

    Automations reading the older `temp`, `clouds` or `weather_id` fields need adjusting. Home
    Assistant discovery does not cover this topic, so nothing renames itself for you.

The reasoning is in
[decision 0008](../decisions/0008-the-weather-service-speaks-canonically.md) and
[decision 0012](../decisions/0012-open-meteo-is-the-default-weather-provider.md). The field
mapping is in [decision 0002](../decisions/0002-canonical-weather-schema.md).
