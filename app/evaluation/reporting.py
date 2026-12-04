"""Writes evaluation results as JSON (full detail) and CSV (one row per case)."""

from __future__ import annotations

import csv
import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any


def _flat_row(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (";".join(map(str, v)) if isinstance(v, list) else v) for k, v in row.items()}


def write_csv(path: Path, rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    fields: list[str] = []
    for r in rows:
        for k in r:
            if k not in fields:
                fields.append(k)
    with path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for r in rows:
            writer.writerow(_flat_row(r))


def write_results(out_dir: Path, payload: dict[str, Any], *, stem: str | None = None) -> dict[str, Path]:
    """Write ``<stem>.json`` and ``<stem>.csv``; also refresh ``evaluation_results.{json,csv}``."""
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    stem = stem or f"eval_{payload.get('label', 'run')}_{stamp}"

    rows: list[dict[str, Any]] = []
    for cfg in payload.get("rag", []):
        rows += [{"suite": "rag", "config": cfg["label"], **r} for r in cfg["cases"]]
    if payload.get("agents"):
        rows += [{"suite": "agent", "config": "agents", **r} for r in payload["agents"]["cases"]]

    paths = {"json": out_dir / f"{stem}.json", "csv": out_dir / f"{stem}.csv"}
    text = json.dumps(payload, indent=2, default=str)
    paths["json"].write_text(text, encoding="utf-8")
    write_csv(paths["csv"], rows)
    (out_dir / "evaluation_results.json").write_text(text, encoding="utf-8")
    write_csv(out_dir / "evaluation_results.csv", rows)
    return paths
