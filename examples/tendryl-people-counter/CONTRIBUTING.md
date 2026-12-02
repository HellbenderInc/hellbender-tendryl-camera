# Contributing

Thanks for helping improve the Tendryl People Counter. This project is meant to be
read, forked and extended, so changes that keep it clear and small are the most
welcome kind.

## Ways to help

- **Report a bug.** Open an issue with what you expected, what happened, the output of
  `.venv/bin/python -m people_counter status`, and the relevant lines of
  `journalctl -u people-counter`. If counts look wrong, attach a detection recording
  (`people_counter run --record scene.jsonl`): it holds boxes only, no images.
- **Fix something or add a feature.** For anything bigger than a small fix, open an
  issue first so we can agree on the approach.
- **Add an analytics module.** See [docs/adding-a-module.md](docs/adding-a-module.md).
  A module is one folder and one config entry.

## Development setup

You don't need a camera: everything after inference runs on recorded detections.

```bash
python3 -m venv .venv
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
```

To watch the dashboard with a sample recording:

```bash
.venv/bin/python -m people_counter run --config samples/checkout.yaml
```

To try a change on a real Tendryl, `scripts/deploy.sh user@camera-ip` copies your
checkout to it and sets it up.

## Before you open a pull request

```bash
.venv/bin/ruff check .
.venv/bin/black --check .
.venv/bin/pytest
```

CI runs the same checks on every pull request that changes this example
(`.github/workflows/people-counter.yml` at the root of this repository).

- **Tests.** Add or update tests for behaviour you change. Counting changes should pass
  `tests/test_samples.py`; if you improve the tracker, say what changed in the
  sample results.
- **Style.** Black and Ruff (line length 100), type hints, and comments that explain
  *why* rather than *what*. Readable beats clever: this is an example people learn from.
- **Dependencies.** Permissive licenses only (MIT, BSD, Apache 2.0). No GPL or AGPL,
  which would restrict forks; note that Ultralytics YOLOv8 and YOLO11 are AGPL. Keep
  new dependencies to a minimum, and remember the camera may have no internet.
- **Privacy.** Never store images or video of people, and never send them anywhere
  except the dashboard's live view (which `web.live_video: false` turns off).
- **Docs.** Update the README or `docs/` when you change a setting, command or API.

## Code of conduct

Everyone taking part is expected to follow the [code of conduct](CODE_OF_CONDUCT.md).

## License

By contributing, you agree that your contributions are licensed under the project's
[Apache License 2.0](LICENSE), as described in section 5 of the license.
