# Modbus

The connection to the inverter. This section is required, the service does not start without it.

```yaml
modbus:
  host: 192.168.1.100             # IP address of your SolarEdge inverter

  # Optional, defaults shown
  # port: 1502
  # unit: 1                       # Modbus device address
  # timeout: 1                    # Connection timeout in seconds
  # retain: false               # Keep the last inverter, meter and battery payload on the broker

  # Device detection. Set a slot to false when nothing is installed there.
  # meter: [true, false, false]   # meter0, meter1, meter2
  # battery: [true, true]         # battery0, battery1

  # check_grid_status: false      # Requires extra hardware
  # storedge_control_enabled: false  # See the StorEdge Control page

  # Startup device detection retry, never gives up
  # startup_retry_delay: 30       # Initial delay between retries in seconds
  # startup_retry_max_delay: 300  # Delay doubles after each retry, capped here

  # debounce_cycles: 2            # Failed polls before the inverter is reported offline
```

`host` is the only field the service insists on. Everything else has a working default.

`debounce_cycles` sets how many consecutive failed polls it takes before the inverter is
published as offline, so a single dropped Modbus read does not flap the status topic.

`storedge_control_enabled` is covered on its own page,
[StorEdge Control](storedge-control.md).

## Meters and batteries you do not have

`meter` and `battery` are lists, one entry per slot. Set a slot to `false` when nothing is
physically installed there. Leaving an empty slot enabled produces decoding errors on every
startup, described under
[Troubleshooting](../troubleshooting.md#invalid-register-data-on-meter-detection).

## Startup retries

If the inverter is unreachable while devices are being detected, for instance during a brief
Modbus outage, the service retries instead of crashing. The delay starts at
`startup_retry_delay` and doubles after each attempt, capped at `startup_retry_max_delay`. It
never gives up.

## Leader and follower setups

SolarEdge inverters can be cascaded, with one leader and up to ten followers. The leader uses
the settings above; each follower is added to a `follower` list.

You can configure eleven inverters in total. Each one reports:

- its own power flow data,
- its own energy data, if enabled,
- and it contributes to the cumulative energy, power flow and production forecast.

### Cascaded over RS485

When followers sit on an RS485 bus behind the leader, they share the leader's TCP connection.
Only `unit`, the Modbus device address on that bus, is needed:

```yaml
modbus:
  host: 192.168.1.100
  port: 1502

  follower:
    - unit: 2
      meter: [false, false, false]
      battery: [false, false]
    - unit: 3
      meter: [true, false, false]
      battery: [true, false]
```

### Separate network connections

When an inverter has its own IP address, give it a `host`. Each follower with its own `host`
opens a dedicated TCP connection; the others fall back to the leader's.

```yaml
modbus:
  # Leader
  host: 192.168.1.100
  port: 1502

  follower:
    # Cascaded, shares the leader's connection
    - unit: 2
      meter: [false, false, false]
      battery: [false, false]

    # Own IP, port 1502 inherited from the leader
    - unit: 1
      host: 192.168.1.101
      meter: [true, false, false]
      battery: [true, false]

    # Own IP and a custom port
    - unit: 1
      host: 192.168.1.102
      port: 502
      meter: [false, false, false]
      battery: [true, true]
```

A follower without `port` uses the leader's port. A follower without `host` reuses the leader's
host and its connection.

### The plant power flow

With followers configured, every inverter publishes its own power flow under
`powerflow/leader`, `powerflow/follower0` and so on. The whole installation is published under
`powerflow` and `energy/<period>`, the same topics a single inverter uses. It describes the
installation as if it were one inverter, so automations and dashboards work the same with one
inverter or several.

The plant values add up the readings of all units in the same loop:

- `inverter.power` is the sum of the AC power of all inverters. Power that one inverter
  feeds out and another one draws in, for example a leader charging its battery from a
  follower's PV, stays inside the plant and does not appear as production.
- `pv_production` is the sum of the PV power of all inverters on the DC side, including
  the part that goes straight into a battery.
- `grid`, `battery` and `consumer` are calculated from these sums, as for a single
  inverter.

PV power appears at two points, and the AC output of the inverter splits into two shares:

| Field | Home Assistant name | Meaning |
|-------|---------------------|---------|
| `pv_production` | PV production | PV power generated on the DC side, including the share that charges a battery |
| `inverter.production` | Inverter Production | AC output of the inverter |
| `inverter.pv_ac_output` | Inverter PV AC output | Share of the AC output that comes from PV |
| `inverter.battery_ac_output` | Inverter Battery AC output | Share of the AC output that comes from the battery |

`inverter.production` is always `inverter.pv_ac_output` plus `inverter.battery_ac_output`.

Example: the follower delivers 1069 W AC while the leader draws 594 W AC to charge its
battery with 2123 W. The plant reports 1069 − 594 = 475 W AC output, not 1069 W, because
the 594 W never leave the installation. The PV energy behind them shows up in
`pv_production` and in the battery charge instead.

!!! note
    In the per-unit power flows of a cascaded setup, `grid` and `consumer` only see the
    unit's own meters and inverter. The leader does not know what a follower feeds in, and a
    follower without a meter reports no grid power at all. Use the plant power flow for
    house consumption and grid values.
