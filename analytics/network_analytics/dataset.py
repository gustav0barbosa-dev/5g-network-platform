"""Leitura das pastas geradas pelo simulador e divisao temporal.

As metricas e o gabarito tem funcoes separadas de proposito: quem chama load_answer_key usa rotulos. Do
manifesto so saem os campos de Manifest; a secao de eventos e disturbances.json nunca sao consultados.
"""

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from functools import cached_property
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.compute
import pyarrow.csv
import pyarrow.parquet

from network_analytics.errors import AnalyticsError

# Indicadores usados nas features. availability fica de fora: ela serve a regra de outage.
INDICATORS = (
    "rsrp",
    "sinr",
    "throughput_dl",
    "throughput_ul",
    "latency_ms",
    "packet_loss",
    "prb_utilization",
    "active_connections",
    "handover_success_rate",
)
COLUMNS = ("cell_code", "timestamp", *INDICATORS, "availability")
OUTAGE = "outage"
EVENT_TYPES = ("congestion", "interference", "backhaul_degradation", OUTAGE)
MINUTE = 60_000_000  # microssegundos
DAY = 1440 * MINUTE


@dataclass(frozen=True)
class Manifest:
    simulation_run_id: str
    timezone: str
    interval_minutes: int
    start: int  # microssegundos desde 1970, em UTC
    end: int
    cells: tuple[str, ...]
    files: tuple[str, ...]
    total_rows: int
    region: str = ""  # o simulador grava uma regiao para todas as celulas

    def boundary(self, share: float) -> int:
        """Instante em que termina a fracao inicial `share` do periodo."""
        return self.start + round((self.end - self.start) * share)


@dataclass(frozen=True)
class Metrics:
    """Medicoes ordenadas por celula e instante. Medicao ausente nao tem linha; indicador nulo e NaN."""

    manifest: Manifest
    cell: np.ndarray  # posicao em manifest.cells
    time: np.ndarray  # microssegundos desde 1970, em UTC
    values: np.ndarray  # linhas x INDICATORS
    availability: np.ndarray

    def __len__(self) -> int:
        return self.time.size

    def select(self, rows: np.ndarray) -> "Metrics":
        return replace(
            self,
            cell=self.cell[rows],
            time=self.time[rows],
            values=self.values[rows],
            availability=self.availability[rows],
        )

    @property
    def is_outage(self) -> np.ndarray:
        return self.availability == 0

    def cell_slices(self) -> list[tuple[int, slice]]:
        limits = np.searchsorted(self.cell, np.arange(len(self.manifest.cells) + 1))
        return [(i, slice(a, b)) for i, (a, b) in enumerate(zip(limits, limits[1:], strict=False)) if b > a]

    @cached_property
    def hour_group(self) -> np.ndarray:
        """Hora local (0 a 23), mais 24 no fim de semana."""
        zone = ZoneInfo(self.manifest.timezone)
        instants, position = np.unique(self.time, return_inverse=True)
        local = [datetime.fromtimestamp(int(instant) / 1e6, zone) for instant in instants]
        groups = np.array([moment.hour + 24 * (moment.weekday() >= 5) for moment in local], dtype=int)
        return groups[position]


@dataclass(frozen=True)
class Event:
    """Degradacao em [start, end)."""

    cell: int
    event_type: str
    severity: float
    start: int
    end: int

    @property
    def minutes(self) -> float:
        return (self.end - self.start) / MINUTE


@dataclass(frozen=True)
class Shares:
    """Fracoes do periodo. O que sobra depois de treino e validacao e o teste."""

    train: float = 0.6
    validation: float = 0.2

    def __post_init__(self) -> None:
        if not (self.train > 0 and self.validation > 0 and self.train + self.validation < 1):
            raise AnalyticsError("As frações de treino e validação devem ser positivas e somar menos de 1")

    @property
    def before_test(self) -> float:
        return round(self.train + self.validation, 12)

    def range(self, manifest: Manifest, split: str) -> tuple[int, int]:
        train_end, validation_end = manifest.boundary(self.train), manifest.boundary(self.before_test)
        return {
            "train": (manifest.start, train_end),
            "validation": (train_end, validation_end),
            "test": (validation_end, manifest.end),
            "after_train": (train_end, manifest.end),
        }[split]


def load_metrics(folder: Path, *, until_share: float | None = None) -> Metrics:
    """Com until_share, as medicoes posteriores sao conferidas e descartadas: nao chegam a quem chamou."""
    manifest = read_manifest(folder)
    table = pa.concat_tables([_read_file(folder / name) for name in manifest.files])
    if table.num_rows != manifest.total_rows:
        raise AnalyticsError(
            f"{folder}: os arquivos têm {table.num_rows} linhas, e o manifesto informa {manifest.total_rows}"
        )
    position = pa.compute.index_in(table["cell_code"], pa.array(manifest.cells))
    if position.null_count:
        raise AnalyticsError(f"{folder}: há medições de células que não estão no manifesto")
    cell = position.to_numpy().astype(np.int64)
    time = table["timestamp"].cast(pa.int64()).to_numpy()
    order = np.lexsort((time, cell))
    cell, time = cell[order], time[order]
    repeated = np.flatnonzero((np.diff(cell) == 0) & (np.diff(time) == 0))
    if repeated.size:
        row = repeated[0]
        raise AnalyticsError(
            f"{folder}: {repeated.size} medições repetidas; a primeira é {manifest.cells[cell[row]]} "
            f"em {isoformat(time[row])}"
        )
    metrics = Metrics(
        manifest=manifest,
        cell=cell,
        time=time,
        values=np.column_stack([_numbers(table, name)[order] for name in INDICATORS]),
        availability=_numbers(table, "availability")[order],
    )
    if np.isnan(metrics.availability).any():
        raise AnalyticsError(f"{folder}: há medições sem availability")
    if until_share is not None:
        metrics = metrics.select(metrics.time < manifest.boundary(until_share))
    return metrics


def read_manifest(folder: Path) -> Manifest:
    content = _read_json(folder, "manifest.json")
    try:
        manifest = Manifest(
            simulation_run_id=str(content["simulation_run_id"]),
            timezone=str(content["config"]["timezone"]),
            interval_minutes=int(content["config"]["interval_minutes"]),
            start=_parse_instant(content["started_at"]),
            end=_parse_instant(content["finished_at"]),
            cells=tuple(sorted(str(cell["cell_code"]) for cell in content["cells"])),
            files=tuple(str(item["name"]) for item in content["files"]),
            total_rows=int(content["total_rows"]),
            region=_region_name(content.get("region")),
        )
        ZoneInfo(manifest.timezone)
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise AnalyticsError(f"{folder}: manifest.json em formato inesperado ({exc!r})") from exc
    if not manifest.files or not manifest.cells or manifest.end <= manifest.start:
        raise AnalyticsError(f"{folder}: manifest.json sem arquivos, sem células ou com período vazio")
    if missing := [name for name in manifest.files if not (folder / name).is_file()]:
        raise AnalyticsError(f"{folder}: arquivos ausentes: {', '.join(missing)}")
    return manifest


def load_answer_key(folder: Path, manifest: Manifest, *, until_share: float | None = None) -> list[Event]:
    """Gabarito. Usado somente para escolher limiar e metodo na validacao e para avaliar.

    Com until_share, eventos posteriores somem e o que cruza a fronteira termina nela.
    """
    content = _read_json(folder, "events.json")
    codes = {code: position for position, code in enumerate(manifest.cells)}
    limit = manifest.end if until_share is None else manifest.boundary(until_share)
    events = []
    try:
        for item in content:
            start, end = _parse_instant(item["started_at"]), _parse_instant(item["ended_at"])
            if item["event_type"] not in EVENT_TYPES:
                raise ValueError(f"tipo desconhecido: {item['event_type']}")
            if end <= start:
                raise ValueError("evento com duração nula ou negativa")
            if start < limit:
                cell = codes[item["cell_code"]]
                events.append(
                    Event(cell, item["event_type"], float(item["severity"]), start, min(end, limit))
                )
    except (KeyError, TypeError, ValueError) as exc:
        raise AnalyticsError(f"{folder}: events.json em formato inesperado ({exc!r})") from exc
    return sorted(events, key=lambda event: (event.cell, event.start))


def label_rows(metrics: Metrics, events: list[Event]) -> np.ndarray:
    """Posicao do evento a que cada medicao pertence, ou -1."""
    labels = np.full(len(metrics), -1)
    slices = dict(metrics.cell_slices())
    for position, event in enumerate(events):
        if event.cell in slices:
            rows = slices[event.cell]
            first, last = np.searchsorted(metrics.time[rows], [event.start, event.end])
            labels[rows.start + first : rows.start + last] = position
    return labels


def in_range(time: np.ndarray, limits: tuple[int, int]) -> np.ndarray:
    return (time >= limits[0]) & (time < limits[1])


def isoformat(instant: int) -> str:
    return datetime.fromtimestamp(int(instant) / 1e6, UTC).isoformat().replace("+00:00", "Z")


def file_hashes(folder: Path, manifest: Manifest) -> dict[str, str]:
    return {name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in manifest.files}


def _region_name(region) -> str:
    return f"{region['name']}/{region['state']}" if isinstance(region, dict) and "name" in region else ""


def _parse_instant(text: str) -> int:
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        raise ValueError(f"data sem fuso: {text}")
    return round(moment.timestamp() * 1e6)


def _read_json(folder: Path, name: str):
    try:
        return json.loads((folder / name).read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise AnalyticsError(f"{folder}: falta {name}. A pasta foi gerada pelo simulador?") from exc
    except (OSError, ValueError) as exc:
        raise AnalyticsError(f"{folder}: não foi possível ler {name}: {exc}") from exc


def _read_file(path: Path) -> pa.Table:
    timestamp = pa.timestamp("us", tz="UTC")
    types = {"cell_code": pa.string(), "timestamp": timestamp}
    types |= {name: pa.float64() for name in (*INDICATORS, "availability")}
    try:
        if path.suffix == ".csv":
            options = pa.csv.ConvertOptions(column_types=types)
            table = pa.csv.read_csv(path, convert_options=options)
        else:
            table = pa.parquet.ParquetFile(path).read()
        if missing := [name for name in COLUMNS if name not in table.column_names]:
            raise AnalyticsError(f"{path}: colunas ausentes: {', '.join(missing)}")
        if getattr(table.schema.field("timestamp").type, "tz", None) is None:
            raise AnalyticsError(f"{path}: timestamp sem fuso")
        table = table.select(COLUMNS).cast(pa.schema(list(types.items())))
    except (pa.ArrowException, OSError, ValueError) as exc:
        raise AnalyticsError(f"{path}: arquivo ilegível ou com tipo inesperado: {exc}") from exc
    if table["cell_code"].null_count or table["timestamp"].null_count:
        raise AnalyticsError(f"{path}: há medições sem cell_code ou timestamp")
    return table


def _numbers(table: pa.Table, name: str) -> np.ndarray:
    return table[name].to_numpy(zero_copy_only=False).astype(float)
