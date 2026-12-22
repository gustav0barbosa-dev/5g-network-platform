"""Monta o dataset e grava os arquivos. Nada aqui depende da hora ou da maquina da execucao."""

import json
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute
import pyarrow.csv
import pyarrow.parquet

from network_simulator import GENERATOR_VERSION
from network_simulator.config import SimulationConfig
from network_simulator.disturbances import CellDisturbances, plan_disturbances
from network_simulator.errors import SimulatorError
from network_simulator.events import Event, plan_events
from network_simulator.model import CellProfile, Clock, make_profile, simulate

MAX_ROWS_PER_FILE = 50_000
SCHEMA_VERSION = "1.0"
FORMATS = ("parquet", "csv")
MANIFEST, EVENTS, DISTURBANCES = "manifest.json", "events.json", "disturbances.json"
_GENERATED = re.compile(r"manifest\.json|events\.json|disturbances\.json|metrics-\d{4,}\.(parquet|csv)")

# Nunca alterar: mudaria os IDs de todos os datasets.
NAMESPACE = uuid.UUID("d3b0f3a4-2b55-5c0e-8a39-6f0d7f6f2c11")

TIMESTAMP = pa.timestamp("us", tz="UTC")


@dataclass(frozen=True)
class Dataset:
    config: SimulationConfig
    clock: Clock = field(init=False)
    cells: list[CellProfile] = field(init=False)
    events: dict[str, list[Event]] = field(init=False)
    disturbances: dict[str, CellDisturbances] = field(init=False)
    # Injecao ao vivo: os eventos mudam, mas a simulacao, e todos os ids derivados dela, continuam os mesmos.
    identity: uuid.UUID | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "clock", Clock(self.config))
        object.__setattr__(self, "cells", [make_profile(self.config, c) for c in self.config.cells.codes])
        object.__setattr__(self, "events", plan_events(self.config))
        disturbances = {
            code: plan_disturbances(self.config, code, events) for code, events in self.events.items()
        }
        object.__setattr__(self, "disturbances", disturbances)

    @property
    def parameters(self) -> dict[str, Any]:
        config = self.config.model_dump(mode="json")
        if config["traffic_trend"] is None:
            del config[
                "traffic_trend"
            ]  # opcional e posterior: sem ele, os ids das simulacoes antigas nao mudam
        return {"generator_version": GENERATOR_VERSION, "config": config}

    @property
    def run_id(self) -> uuid.UUID:
        if self.identity:
            return self.identity
        content = json.dumps(self.parameters, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        return uuid.uuid5(NAMESPACE, content)

    @property
    def total_rows(self) -> int:
        """Linhas que existem de fato, sem as medicoes ausentes."""
        return sum(int((~cell.missing).sum()) for cell in self.disturbances.values())

    def answer_key(self) -> list[dict[str, Any]]:
        """Gabarito, no formato que a API recebe."""
        rows = []
        for event in (event for events in self.events.values() for event in events):
            started_at = isoformat(self.config.start + event.start * self.config.interval)
            key = f"event|{event.cell_code}|{event.event_type}|{started_at}"
            rows.append(
                {
                    "id": str(uuid.uuid5(self.run_id, key)),
                    "cell_code": event.cell_code,
                    "event_type": event.event_type.value,
                    "severity": event.severity,
                    "started_at": started_at,
                    "ended_at": isoformat(self.config.start + event.end * self.config.interval),
                }
            )
        return sorted(rows, key=lambda row: (row["started_at"], row["cell_code"]))

    def manifest(self, files: list[dict[str, Any]], total_rows: int) -> dict[str, Any]:
        return {
            "simulation_run_id": str(self.run_id),
            "scenario": self.config.scenario,
            **self.parameters,
            "started_at": isoformat(self.config.start),
            "finished_at": isoformat(self.config.end),
            "region": self.config.region.model_dump(include={"name", "state"}),
            "cells": [
                {
                    "cell_code": cell.cell_code,
                    "latitude": cell.latitude,
                    "longitude": cell.longitude,
                    "max_capacity": cell.max_users,
                }
                for cell in self.cells
            ],
            "files": files,
            "total_rows": total_rows,
        }

    def disturbance_log(self) -> list[dict[str, Any]]:
        """Perturbacoes normais, so para diagnostico: nao sao anomalias e nao vao para a API."""
        rows = []
        for code, cell in self.disturbances.items():
            spans = [(item.kind.value, item.magnitude, item.start, item.end) for item in cell.items]
            spans += [("missing", None, int(step), int(step) + 1) for step in np.flatnonzero(cell.missing)]
            for kind, magnitude, start, end in sorted(spans, key=lambda span: (span[2], span[0])):
                rows.append(
                    {
                        "cell_code": code,
                        "disturbance_type": kind,
                        "magnitude": magnitude,
                        "started_at": isoformat(self.config.start + start * self.config.interval),
                        "ended_at": isoformat(self.config.start + end * self.config.interval),
                    }
                )
        return rows

    def metrics(self) -> Iterator[pa.Table]:
        """Uma tabela por celula, somente com as colunas do contrato de metricas."""
        run_id = self.run_id
        all_instants = [f"{instant}Z" for instant in self.clock.timestamps.astype("datetime64[s]")]
        for cell in self.cells:
            disturbances = self.disturbances[cell.cell_code]
            kept = np.flatnonzero(~disturbances.missing)
            series = simulate(self.config, cell, self.clock, self.events[cell.cell_code], disturbances)
            instants = [all_instants[step] for step in kept]
            # O uuid5 exige um SHA-1 por linha; e a unica parte que nao da para vetorizar.
            ids = [str(uuid.uuid5(run_id, f"metric|{cell.cell_code}|{instant}")) for instant in instants]
            columns = {
                "schema_version": _constant(SCHEMA_VERSION, len(ids)),
                "event_id": pa.array(ids),
                "cell_code": _constant(cell.cell_code, len(ids)),
                "timestamp": pa.array(self.clock.timestamps[kept]).cast(TIMESTAMP),
                "source": _constant("simulator", len(ids)),
                "simulation_run_id": _constant(str(run_id), len(ids)),
            }
            for name, complete in series.items():
                values = complete[kept]
                kind = pa.int64() if name == "active_connections" else pa.float64()
                missing = np.isnan(values)
                columns[name] = pa.array(
                    np.where(missing, 0, values).astype(kind.to_pandas_dtype()), mask=missing
                )
            yield pa.table(columns)


def write_dataset(
    dataset: Dataset, output: Path, *, file_format: str = "parquet", force: bool = False
) -> None:
    _prepare_output(output, force)
    files = []
    for number, table in enumerate(_split(dataset.metrics()), start=1):
        name = f"metrics-{number:04d}.{file_format}"
        _write_table(table, output / name)
        files.append({"name": name, "rows": table.num_rows})

    _write_json(output / EVENTS, dataset.answer_key())
    _write_json(output / DISTURBANCES, dataset.disturbance_log())
    # Por ultimo: uma geracao interrompida fica sem manifesto e nao pode ser publicada pela metade.
    _write_json(output / MANIFEST, dataset.manifest(files, dataset.total_rows))


def isoformat(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _constant(value: str, size: int) -> pa.Array:
    return pa.repeat(pa.scalar(value), size)


def _split(tables: Iterator[pa.Table]) -> Iterator[pa.Table]:
    pending, rows = [], 0
    for table in tables:
        pending.append(table)
        rows += table.num_rows
        while rows >= MAX_ROWS_PER_FILE:
            merged = pa.concat_tables(pending)
            yield merged.slice(0, MAX_ROWS_PER_FILE).combine_chunks()
            pending, rows = [merged.slice(MAX_ROWS_PER_FILE)], rows - MAX_ROWS_PER_FILE
    if rows:
        yield pa.concat_tables(pending).combine_chunks()


def _write_table(table: pa.Table, path: Path) -> None:
    if path.suffix == ".parquet":
        pa.parquet.write_table(table, path)
        return
    position = table.column_names.index("timestamp")
    instants = pa.compute.strftime(table["timestamp"].cast(pa.timestamp("s", tz="UTC")), "%Y-%m-%dT%H:%M:%SZ")
    pa.csv.write_csv(
        table.set_column(position, "timestamp", instants),
        path,
        pa.csv.WriteOptions(quoting_style="none"),  # nenhum campo tem virgula, aspas ou quebra de linha
    )


def _write_json(path: Path, content: Any) -> None:
    path.write_text(json.dumps(content, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")


def _prepare_output(output: Path, force: bool) -> None:
    if output.exists() and not output.is_dir():
        raise SimulatorError(f"{output} já existe e não é uma pasta")
    output.mkdir(parents=True, exist_ok=True)
    existing = list(output.iterdir())
    if existing and not force:
        raise SimulatorError(f"A pasta {output} não está vazia. Use --force para substituir o dataset")
    # Somente arquivos com os nomes que o gerador cria; qualquer outro fica onde esta.
    for path in existing:
        if path.is_file() and _GENERATED.fullmatch(path.name):
            path.unlink()
