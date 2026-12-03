# Monitoring

Reads module-level energy and power values from the SolarEdge monitoring platform. It uses your
normal platform account, not the official API, so no API key is required.

```yaml
monitoring:
  site_id: !secret monitoring_site_id    # Your SolarEdge site ID
  username: "user@example.com"           # SolarEdge platform username
  password: !secret monitoring_password  # Platform password

  # Optional, defaults shown
  # retain: false      # Keep the last module and EV charger payload on the broker
  # debounce_cycles: 2  # Failed polls before monitoring is reported offline
```

All three credentials are needed. With any of them missing the service stays switched off.

The service signs in through the same login page as the web portal. Accounts with
multi-factor authentication enabled cannot sign in this way.

`debounce_cycles` guards against a single failed poll of the SolarEdge site marking the
service offline. The monitoring platform is reached over the internet, so a raised value
is worth having on a shaky connection.

```yaml
# secrets.yml
monitoring_site_id: "12345678"
monitoring_password: "your_monitoring_password"
```

Module data is written to the [storage](storage.md) as the `modules` series, keyed by the
optimizer serial number.

## Module payload

Every 15 minutes each module is published under:

```
monitoring/module/{serialnumber}
```

The payload carries:

| Field | Description |
|---|---|
| `info` | The module itself: `identifier`, `serialnumber`, `name` and `type` |
| `inverter` | The inverter the module is wired to, with the same fields as `info` |
| `string` | The string the module sits in, with the same fields as `info`; `serialnumber` is always `null` |
| `energy` | Energy produced today, in watt hours |
| `power` | Average power per hour today, in watts, keyed by timestamp |
| `power_today` | The same hourly values, keyed by `HH:MM` |

`inverter` and `string` come from the site layout read at startup. They let a consumer compare
a module with its peers on the same string or inverter, which tells a shaded or failing module
from a dull day, without keeping its own table of which optimizer belongs where.

## EV charger monitoring and control

EV chargers registered in the same monitoring account are discovered automatically at startup.
Nothing beyond the credentials above is needed.

Status is polled on every base `interval` and published under:

```
monitoring/evcharger/{reporter_id}
```

The payload carries:

| Field | Description |
|---|---|
| `charge_level` | Current charge level, 0 to 100 percent |
| `charger_status` | Status string, for example `CHARGING` or `IDLE` |
| `connected` | Whether a vehicle is plugged in |
| `session_energy` | Energy delivered in the current session, in watt hours |
| `rated_power` | Rated charging power, in watts |

### Setting the charge level

Publish to:

```
monitoring/evcharger/{reporter_id}/charge_level
```

with:

```json
{"level": 100}
```

`level` must be `0` for off or `100` for on. Intermediate values are not currently possible. The
service translates this into a MANUAL mode command sent to the monitoring API.

### Home Assistant entities

With [auto discovery](home-assistant.md) enabled, each charger gets:

- a **number** entity for charge level control,
- a **sensor** for the charger status,
- a **binary sensor** for whether a vehicle is plugged in,
- and **sensors** for session energy and rated power.
