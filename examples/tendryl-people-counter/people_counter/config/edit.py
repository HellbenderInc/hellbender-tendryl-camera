"""Rewrite the regions and tripwires in a config file's text, for the dashboard's editor.

The config file is meant to be read and edited by people, so the editor changes
as little of it as possible. In YAML only the top-level ``regions:`` and ``tripwires:``
blocks are replaced: comments and formatting elsewhere in the file are kept, while
comments *inside* those blocks are lost. JSON has no comments, so it is simply
re-serialised.

The result is plain text for the editor. Nothing is saved until the user presses
Save, which validates it like any other edit.
"""

from __future__ import annotations

import json
import re
from typing import Any

import yaml

_TOP_LEVEL_LINE = re.compile(r"^[^\s#]")  # a new top-level key (or `---`/`...`)


class RegionEditError(ValueError):
    """The regions could not be written into this text."""


def clean_regions(raw: Any) -> list[dict[str, Any]]:
    """Check the shape of regions sent by the dashboard and normalise the numbers.

    Region *content* (names used twice, points outside the frame…) is left to the
    normal config validation, so the editor reports it the same way as hand edits.
    """
    if not isinstance(raw, list):
        raise RegionEditError("regions must be a list")
    out = []
    for i, r in enumerate(raw):
        if not isinstance(r, dict):
            raise RegionEditError(f"region {i + 1} must be an object")
        name = r.get("name")
        if not isinstance(name, str):
            raise RegionEditError(f"region {i + 1} needs a name")
        polygon = r.get("polygon")
        if not isinstance(polygon, list) or not all(
            isinstance(p, list)
            and len(p) == 2
            and all(isinstance(v, int | float) and not isinstance(v, bool) for v in p)
            for p in polygon
        ):
            raise RegionEditError(f"region '{name}': polygon must be a list of [x, y] points")
        dwell = r.get("min_dwell_s", 0) or 0
        if not isinstance(dwell, int | float) or isinstance(dwell, bool):
            raise RegionEditError(f"region '{name}': min_dwell_s must be a number")
        region: dict[str, Any] = {
            "name": name.strip(),
            "polygon": [[round(x), round(y)] for x, y in polygon],
        }
        if dwell:
            region["min_dwell_s"] = int(dwell) if float(dwell).is_integer() else float(dwell)
        out.append(region)
    return out


def _yaml_scalar(value: str) -> str:
    """A string as YAML, quoted only when it has to be."""
    dumped = yaml.safe_dump(value, default_flow_style=True, allow_unicode=True, width=1_000)
    return dumped.removesuffix("\n").removesuffix("\n...").strip()


def regions_yaml(regions: list[dict[str, Any]]) -> list[str]:
    if not regions:
        return ["regions: []"]
    lines = ["regions:"]
    for i, r in enumerate(regions):
        if i:
            lines.append("")
        points = ", ".join(f"[{x}, {y}]" for x, y in r["polygon"])
        lines.append(f"  - name: {_yaml_scalar(r['name'])}")
        lines.append(f"    polygon: [{points}]")
        if "min_dwell_s" in r:
            lines.append(f"    min_dwell_s: {r['min_dwell_s']}")
    return lines


def clean_tripwires(raw: Any) -> list[dict[str, Any]]:
    """Check the shape of tripwires sent by the dashboard; content is validated later."""
    if not isinstance(raw, list):
        raise RegionEditError("tripwires must be a list")
    out = []
    for i, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("name"), str):
            raise RegionEditError(f"tripwire {i + 1} needs a name")
        points = item.get("points")
        if (
            not isinstance(points, list)
            or len(points) != 2
            or not all(
                isinstance(p, list)
                and len(p) == 2
                and all(isinstance(v, int | float) and not isinstance(v, bool) for v in p)
                for p in points
            )
        ):
            raise RegionEditError(f"tripwire '{item['name']}': points must be two [x, y] points")
        out.append(
            {"name": item["name"].strip(), "points": [[round(x), round(y)] for x, y in points]}
        )
    return out


def tripwires_yaml(tripwires: list[dict[str, Any]]) -> list[str]:
    if not tripwires:
        return ["tripwires: []"]
    out = ["tripwires:"]
    for i, tripwire in enumerate(tripwires):
        if i:
            out.append("")
        (x1, y1), (x2, y2) = tripwire["points"]
        out.append(f"  - name: {_yaml_scalar(tripwire['name'])}")
        out.append(f"    points: [[{x1}, {y1}], [{x2}, {y2}]]")
    return out


def _block_span(lines: list[str], key: str) -> tuple[int, int] | None:
    """Line range [start, end) of the top-level ``key:`` block, if there is one."""
    pattern = re.compile(rf"""^["']?{re.escape(key)}["']?\s*:""")
    start = next((i for i, line in enumerate(lines) if pattern.match(line)), None)
    if start is None:
        return None
    end = start + 1
    while end < len(lines) and not _TOP_LEVEL_LINE.match(lines[end]):
        end += 1
    # Blank lines and full-line comments just before the next key belong to that key
    # (e.g. a section heading), so leave them where they are.
    while end - 1 > start and (not lines[end - 1].strip() or lines[end - 1].startswith("#")):
        end -= 1
    return start, end


def _replace_block(text: str, key: str, block: list[str], after: str | None) -> str:
    """Replace the top-level ``key:`` block in YAML text, or add it (after the
    ``after:`` block if there is one, else at the end)."""
    lines = text.split("\n")
    span = _block_span(lines, key)
    if span is None:
        try:
            data = yaml.safe_load(text) if text.strip() else None
        except yaml.YAMLError:
            data = None
        if isinstance(data, dict) and key in data:
            # Present, but not as a plain top-level block (e.g. a one-line flow mapping).
            raise RegionEditError(
                f"couldn't find a top-level '{key}:' line to replace; edit the {key} by hand"
            )
        anchor = _block_span(lines, after) if after else None
        if anchor is not None:
            end = anchor[1]
            return "\n".join(lines[:end] + [""] + block + lines[end:])
        body = text.rstrip("\n")
        return (body + "\n\n" if body else "") + "\n".join(block) + "\n"
    start, end = span
    return "\n".join(lines[:start] + block + lines[end:])


def replace_shapes(text: str, *, regions: Any = None, tripwires: Any = None, is_json: bool) -> str:
    """Return ``text`` with its regions and/or tripwires replaced (None = leave as is).

    A file that still uses ``lines:`` (the old name for tripwires) has that block
    replaced by ``tripwires:``.
    """
    regions = None if regions is None else clean_regions(regions)
    tripwires = None if tripwires is None else clean_tripwires(tripwires)
    if is_json:
        try:
            data = json.loads(text) if text.strip() else {}
        except json.JSONDecodeError as exc:
            raise RegionEditError(f"fix the JSON first (line {exc.lineno}: {exc.msg})") from None
        if not isinstance(data, dict):
            raise RegionEditError("the config file must be a JSON object")
        if regions is not None:
            data["regions"] = regions
        if tripwires is not None:
            data.pop("lines", None)
            data["tripwires"] = tripwires
        return json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    if regions is not None:
        text = _replace_block(text, "regions", regions_yaml(regions), None)
    if tripwires is not None:
        lines = text.split("\n")
        old = _block_span(lines, "lines")
        if old is not None and _block_span(lines, "tripwires") is None:
            start, end = old  # rename the old block in place
            text = "\n".join(lines[:start] + tripwires_yaml(tripwires) + lines[end:])
        elif tripwires or _block_span(lines, "tripwires") is not None:
            # (An empty list stays out of files that never had tripwires.)
            text = _replace_block(text, "tripwires", tripwires_yaml(tripwires), "regions")
    return text


def replace_regions(text: str, regions: Any, *, is_json: bool) -> str:
    """Return ``text`` with its regions replaced by ``regions``."""
    return replace_shapes(text, regions=clean_regions(regions), is_json=is_json)
