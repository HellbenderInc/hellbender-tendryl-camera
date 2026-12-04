# Local API

The dashboard is built on a small JSON API, served by the counter on port 8080
(`web.port`). You can use it too, for example to pull counts into another system on
the same network. For pushing counts elsewhere, [MQTT](mqtt.md) is usually simpler.

**There is no login.** Run it only on a network you trust, or set
`web.config_read_only: true` so the API can't change settings or delete data.

## Reading

| Endpoint | Returns |
|---|---|
| `GET /api/state` | Live counts, people (boxes, feet, IDs), regions, tripwires, fps, CPU, MQTT and config status. Refreshed about five times a second. |
| `GET /api/today` | Per series, since local midnight: peak (and when), average, and people seen |
| `GET /api/chart?series=total&range=24h` | History as chart bars (`range` is `1h`, `24h`, `7d` or `today`; optional `bucket` in seconds), plus the range's peak, when it happened, and people seen |
| `GET /api/history?range=24h` | Raw history rows, one per interval per series (also `?since=&until=` in Unix time) |
| `GET /api/history.csv?range=24h` | The same as CSV |
| `GET /api/config` | The config file's text, format, whether it's valid, and its regions and tripwires |
| `GET /api/config/file` | Download the config file |
| `GET /api/live.mjpg` | The live video stream, if `web.live_video` is on (at most 3 viewers at once) |
| `GET /healthz` | `200` while frames are flowing, `503` otherwise |

**Series** are the named counts everything is reported in: `total` (people in view),
`outside` (in view but in no region), `region:<name>`, and `tripwire:<name>:in` /
`tripwire:<name>:out` (crossings since midnight). Modules you add report
their own.

## Changing

These are what the Config page uses. Each takes a JSON body and must be sent with
`Content-Type: application/json`, which also stops other websites from calling them
through a viewer's browser.

| Endpoint | Body | Does |
|---|---|---|
| `POST /api/config/validate` | `{"text": "..."}` | Checks config text; changes nothing |
| `POST /api/config/shapes` | `{"text": "...", "regions": [...], "tripwires": [...]}` | Returns the text with its regions and tripwires replaced; saves nothing |
| `POST /api/config` | `{"text": "..."}` | Validates, then saves the file; the counter reloads it |
| `POST /api/history/clear` | `{}` | Deletes all stored history |

All but `validate` are refused when `web.config_read_only` is on.

## Example

```bash
curl -s http://<camera-ip>:8080/api/state | python3 -m json.tool | head -20
curl -s "http://<camera-ip>:8080/api/history.csv?range=7d" -o history.csv
```
