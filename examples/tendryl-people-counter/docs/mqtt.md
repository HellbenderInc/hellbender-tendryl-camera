# MQTT topics and payloads

Enable MQTT under `outputs.mqtt` in the config file. The counter connects in the
background and reconnects automatically, so counting never waits on the broker.

## Topics

`<prefix>` is `outputs.mqtt.topic_prefix` (default `tendryl/people-counter`) and
`<device>` is `outputs.mqtt.device_id` (default: the camera's hostname).

| Topic | Retained | Payload | When |
|---|---|---|---|
| `<prefix>/<device>/counts` | yes | JSON, below | every `interval_s` (default 5 s) |
| `<prefix>/<device>/status` | yes | `online` or `offline` | on connect; `offline` on clean shutdown or as the broker's last-will if the camera drops off |

Subscribe to every camera at once with `tendryl/people-counter/+/counts`.

## `counts` payload

```json
{
  "schema": 1,
  "device": "hb-tendryl",
  "timestamp": "2026-12-01T14:05:00+00:00",
  "total": 7,
  "outside": 2,
  "regions": {
    "Queue A": 3,
    "Entrance": 2
  },
  "tripwires": {
    "Front door": {"in": 132, "out": 127}
  },
  "other": {}
}
```

| Field | Type | Meaning |
|---|---|---|
| `schema` | integer | Payload version. Incremented only on breaking changes. |
| `device` | string | The `<device>` topic segment. |
| `timestamp` | string | ISO 8601, UTC, when the counts were taken. |
| `total` | integer | People in view. |
| `outside` | integer or `null` | People in view but in no region; `null` when no regions are configured. |
| `regions` | object | Region name → people counted in it. Regions with `min_dwell_s` count only people who have stayed that long. A person in overlapping regions counts in each. |
| `tripwires` | object | Tripwire name → `{"in": n, "out": n}`, crossings since local midnight. Empty when no tripwires are configured. |
| `other` | object | Series from any other analytics modules you enable, name → value (empty with the built-in modules). |

### JSON Schema

```json
{
  "$schema": "https://json-schema.org/draft/2020-12/schema",
  "title": "Tendryl People Counter counts",
  "type": "object",
  "required": ["schema", "device", "timestamp", "total", "outside", "regions"],
  "properties": {
    "schema": {"const": 1},
    "device": {"type": "string"},
    "timestamp": {"type": "string", "format": "date-time"},
    "total": {"type": "integer", "minimum": 0},
    "outside": {"type": ["integer", "null"], "minimum": 0},
    "regions": {
      "type": "object",
      "additionalProperties": {"type": "integer", "minimum": 0}
    },
    "tripwires": {
      "type": "object",
      "additionalProperties": {
        "type": "object",
        "required": ["in", "out"],
        "properties": {
          "in": {"type": "integer", "minimum": 0},
          "out": {"type": "integer", "minimum": 0}
        }
      }
    },
    "other": {
      "type": "object",
      "additionalProperties": {"type": "integer"}
    }
  }
}
```

## TLS

Set `outputs.mqtt.tls.enabled: true`, `port: 8883`, and `ca_file` to the broker's
CA certificate. Add `certfile` and `keyfile` if the broker requires client
certificates. Relative paths are relative to the config file.

## Try it

```bash
mosquitto_sub -h <broker> -t 'tendryl/people-counter/#' -v
```

## Connecting step by step

1. **Run a broker** somewhere on the camera's network, if you don't have one. Mosquitto
   is the usual choice: `sudo apt install mosquitto mosquitto-clients` on any Linux
   machine (or `brew install mosquitto` on a Mac). For a first test, allow anonymous
   connections from the LAN by adding `listener 1883` and `allow_anonymous true` to its
   config.
2. **Point the counter at it** in `config.yaml`:

   ```yaml
   outputs:
     mqtt:
       enabled: true
       host: 192.168.1.10   # the broker's address
   ```

   Save; the counter reloads and connects within a few seconds.
3. **Check** with `mosquitto_sub` (above) or `.venv/bin/python -m people_counter status`,
   which shows whether MQTT is connected. If it isn't, `journalctl -u people-counter`
   logs why (refused, wrong password, TLS error).
4. **Use the counts**: Home Assistant, Node-RED, Grafana (via Telegraf or an MQTT data
   source) and most building-management systems can subscribe to the `counts` topic
   and read the JSON fields directly.

Before using it in production, turn off anonymous access on the broker, set
`username` and `password`, and enable TLS.
