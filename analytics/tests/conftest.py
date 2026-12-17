"""Datasets pequenos no formato do simulador, com resposta conhecida."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.csv
import pyarrow.parquet
import pytest

from network_analytics.dataset import INDICATORS

START = datetime(2026, 1, 5, 3, tzinfo=UTC)  # segunda-feira, 0h em Sao Paulo
TYPICAL = (-90, 18, 500, 75, 13, 0.1, 40, 160, 98.5)
NOISE = (1.5, 1.0, 30, 4, 0.8, 0.02, 4, 15, 0.4)


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


class Builder:
    """Dataset em memoria: os testes alteram o que quiserem e gravam com save."""

    def __init__(self, cells: int = 3, days: int = 10, interval: int = 15, seed: int = 0) -> None:
        self.codes = [f"CELL-{number:03d}" for number in range(1, cells + 1)]
        self.interval, self.days = interval, days
        self.steps = days * 1440 // interval
        self.times = [START + timedelta(minutes=interval * step) for step in range(self.steps)]
        rng = np.random.default_rng(seed)
        daily = np.sin(2 * np.pi * np.arange(self.steps) * interval / 1440)
        self.values = {
            code: np.array(TYPICAL) + np.array(NOISE) * (rng.normal(size=(self.steps, 9)) + daily[:, None])
            for code in self.codes
        }
        self.availability = {code: np.full(self.steps, 100.0) for code in self.codes}
        self.missing: set[tuple[str, int]] = set()
        self.events: list[dict] = []

    def add_event(self, code: str, kind: str, start: int, end: int, severity: float = 0.5) -> None:
        rows = slice(start, end)
        if kind == "outage":
            self.values[code][rows] = np.nan
            self.availability[code][rows] = 0
        elif kind == "congestion":
            self.values[code][rows, 6:8] += np.array([40, 200])
        elif kind == "interference":
            self.values[code][rows, 1] -= 12
            self.values[code][rows, 8] -= 6
        else:
            self.values[code][rows, 4] += 15
        self.events.append(
            {
                "id": str(len(self.events)),
                "cell_code": code,
                "event_type": kind,
                "severity": severity,
                "started_at": iso(self.times[start]),
                "ended_at": iso(self.times[start] + timedelta(minutes=self.interval * (end - start))),
            }
        )

    def add_typical_events(self) -> "Builder":
        """Um evento de cada tipo em cada particao de 60/20/20, distribuidos entre as celulas."""
        kinds = ("congestion", "interference", "backhaul_degradation", "outage")
        for base in (0.1, 0.35, 0.62, 0.82):
            for number, kind in enumerate(kinds):
                start = int(self.steps * (base + 0.04 * number))
                self.add_event(self.codes[number % len(self.codes)], kind, start, start + 8)
        return self

    def table(self) -> pa.Table:
        kept = [(c, s) for c in self.codes for s in range(self.steps) if (c, s) not in self.missing]
        values = np.array([self.values[code][step] for code, step in kept])
        columns = {
            "cell_code": pa.array([code for code, _ in kept]),
            "timestamp": pa.array([self.times[step] for _, step in kept], pa.timestamp("us", tz="UTC")),
            **{name: pa.array(values[:, i], from_pandas=True) for i, name in enumerate(INDICATORS)},
            "availability": pa.array([self.availability[code][step] for code, step in kept]),
        }
        return pa.table(columns)

    def save(self, folder: Path, *, file_format: str = "parquet") -> Path:
        folder.mkdir(parents=True, exist_ok=True)
        table = self.table()
        half = table.num_rows // 2
        files = []
        for number, part in enumerate((table.slice(0, half), table.slice(half)), start=1):
            name = f"metrics-{number:04d}.{file_format}"
            files.append({"name": name, "rows": part.num_rows})
            if file_format == "csv":
                text = pa.compute.strftime(
                    part["timestamp"].cast(pa.timestamp("s", tz="UTC")), "%Y-%m-%dT%H:%M:%SZ"
                )
                pa.csv.write_csv(part.set_column(1, "timestamp", text), folder / name)
            else:
                pa.parquet.write_table(part, folder / name)
        manifest = {
            "simulation_run_id": "00000000-0000-0000-0000-000000000001",
            "config": {"timezone": "America/Sao_Paulo", "interval_minutes": self.interval},
            "started_at": iso(START),
            "finished_at": iso(START + timedelta(days=self.days)),
            "cells": [{"cell_code": code} for code in self.codes],
            "files": files,
            "total_rows": table.num_rows,
        }
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "events.json").write_text(json.dumps(self.events), encoding="utf-8")
        return folder


@pytest.fixture
def builder() -> Builder:
    return Builder().add_typical_events()


def micros(step: int, interval: int = 15) -> int:
    return round((START + timedelta(minutes=interval * step)).timestamp() * 1e6)


@pytest.fixture(scope="session")
def trained_artifact(tmp_path_factory):
    """Artefato de deteccao treinado em um dataset pequeno, com grades reduzidas."""
    from network_analytics.artifact import load_artifact, save_artifact
    from network_analytics.training import train

    folder = (
        Builder(cells=4, days=14, interval=15).add_typical_events().save(tmp_path_factory.mktemp("dataset"))
    )
    result = train(
        folder,
        forest_grid=({"n_estimators": 10, "max_samples": 256, "max_features": 1.0},),
        lof_grid=({"n_neighbors": 20},),
    )
    output = tmp_path_factory.mktemp("artifact")
    save_artifact(result, output)
    return load_artifact(output), folder
