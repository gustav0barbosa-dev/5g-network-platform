"""Mede quao dificil e separar os eventos do comportamento normal em um dataset gerado.

Uso, dentro de simulator: python tools/difficulty.py output/mixed

Ferramenta de desenvolvimento do simulador; nao e um detector. A e B escolhem o limiar olhando o gabarito, e
os z-scores usam a mediana do periodo inteiro: os numeros descrevem os dados, e nao um detector real.
"""

import argparse
import json
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pyarrow as pa
import pyarrow.csv
import pyarrow.parquet
from sklearn.ensemble import HistGradientBoostingClassifier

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
    "availability",
)
EVENT_TYPES = ("congestion", "interference", "backhaul_degradation")
WINDOW_MINUTES = 30
TRAIN_SHARE = 0.7
SEVERITY_EDGES = (0, 0.3, 0.4, 0.5, 0.6, 0.7, 1)


@dataclass(frozen=True)
class Grid:
    """Dataset em matrizes celula x instante. Medicao ausente ou em outage fica com NaN e valid = False."""

    values: dict[str, np.ndarray]
    valid: np.ndarray
    label: np.ndarray  # "normal" ou o tipo do evento
    severity: np.ndarray
    hour_group: np.ndarray  # por instante: hora local, mais 24 no fim de semana
    window: int  # medicoes em WINDOW_MINUTES
    outage_rows: int
    missing_rows: int


def load_grid(folder: Path) -> Grid:
    manifest, events = (json.loads((folder / f"{n}.json").read_text("utf-8")) for n in ("manifest", "events"))
    config = manifest["config"]
    start, end = (datetime.fromisoformat(manifest[name]) for name in ("started_at", "finished_at"))
    interval = timedelta(minutes=config["interval_minutes"])
    steps = (end - start) // interval
    codes = {cell["cell_code"]: row for row, cell in enumerate(manifest["cells"])}
    shape = (len(codes), steps)

    table = pa.concat_tables([_read(folder / item["name"]) for item in manifest["files"]])
    rows = np.array([codes[code] for code in table["cell_code"].to_pylist()])
    instants = table["timestamp"].cast(pa.timestamp("us")).to_numpy()
    columns = (instants - np.datetime64(start.replace(tzinfo=None), "us")) // np.timedelta64(interval)

    present = np.zeros(shape, dtype=bool)
    present[rows, columns] = True
    label = np.full(shape, "normal", dtype=object)
    severity = np.zeros(shape)
    for event in events:
        begin, finish = (
            (datetime.fromisoformat(event[n]) - start) // interval for n in ("started_at", "ended_at")
        )
        label[codes[event["cell_code"]], begin:finish] = event["event_type"]
        severity[codes[event["cell_code"]], begin:finish] = event["severity"]

    valid = present & (label != "outage")
    values = {}
    for name in INDICATORS:
        grid = np.full(shape, np.nan)
        grid[rows, columns] = table[name].to_numpy(zero_copy_only=False).astype(float)
        grid[~valid] = np.nan
        values[name] = grid

    zone = ZoneInfo(config["timezone"])
    local = [(start + step * interval).astimezone(zone) for step in range(steps)]
    return Grid(
        values=values,
        valid=valid,
        label=label,
        severity=severity,
        hour_group=np.array([instant.hour + 24 * (instant.weekday() >= 5) for instant in local]),
        window=max(1, WINDOW_MINUTES // config["interval_minutes"]),
        outage_rows=int((present & (label == "outage")).sum()),
        missing_rows=int((~present).sum()),
    )


def _read(path: Path) -> pa.Table:
    return pa.parquet.read_table(path) if path.suffix == ".parquet" else pa.csv.read_csv(path)


def best_f1(score: np.ndarray, positive: np.ndarray) -> tuple[float, float]:
    """Maior F1 entre todos os limiares da regra `score >= limiar`, e o limiar. NaN nunca e detectado."""
    total = int(positive.sum())
    known = ~np.isnan(score)
    order = np.argsort(-score[known], kind="stable")
    ranked, hits = score[known][order], np.cumsum(positive[known][order])
    if not total or not ranked.size:
        return 0.0, float("nan")
    f1 = 2 * hits / (np.arange(1, ranked.size + 1) + total)
    f1[:-1][ranked[:-1] == ranked[1:]] = 0  # valores iguais ficam sempre do mesmo lado do limiar
    best = int(np.argmax(f1))
    return float(f1[best]), float(ranked[best])


def single_threshold(grid: Grid, event_type: str | None = None) -> tuple[float, str]:
    """A: melhor limiar unico. Por tipo, compara somente as medicoes do tipo com as normais."""
    rows = grid.valid
    if event_type:
        rows = rows & np.isin(grid.label, ["normal", event_type])
    positive = grid.label[rows] != "normal"
    results = []
    for name, values in grid.values.items():
        for sign, symbol in ((1, ">="), (-1, "<=")):
            f1, threshold = best_f1(sign * values[rows], positive)
            results.append((f1, f"{name} {symbol} {sign * threshold:g}"))
    return max(results)


def contextual_features(grid: Grid) -> np.ndarray:
    """z-score robusto por celula, hora local e tipo de dia, com media movel que so olha para tras."""
    return np.stack(
        [_trailing_mean(_robust_z(v, grid.hour_group), grid.window) for v in grid.values.values()]
    )


def _robust_z(values: np.ndarray, groups: np.ndarray) -> np.ndarray:
    result = np.full(values.shape, np.nan)
    for cell in range(values.shape[0]):
        for group in np.unique(groups):
            columns = np.flatnonzero((groups == group) & ~np.isnan(values[cell]))
            if not columns.size:
                continue
            sample = values[cell, columns]
            deviation = sample - np.median(sample)
            spread = 1.4826 * np.median(np.abs(deviation))
            # Indicador praticamente constante no grupo (availability): nao ha escala para medir desvio.
            result[cell, columns] = deviation / spread if spread > 0 else 0
    return result


def _trailing_mean(values: np.ndarray, window: int) -> np.ndarray:
    known = ~np.isnan(values)

    def trailing_sum(array: np.ndarray) -> np.ndarray:
        total = np.cumsum(np.pad(array, ((0, 0), (window, 0))), axis=1, dtype=float)
        return total[:, window:] - total[:, :-window]

    count = trailing_sum(known)
    return np.where(count > 0, trailing_sum(np.where(known, values, 0)) / np.maximum(count, 1), np.nan)


def contextual_deviation(grid: Grid, features: np.ndarray) -> float:
    """B: media dos desvios absolutos."""
    magnitude = np.abs(features[:, grid.valid])
    known = ~np.isnan(magnitude)
    score = np.where(known, magnitude, 0).sum(axis=0) / np.maximum(known.sum(axis=0), 1)
    return best_f1(score, grid.label[grid.valid] != "normal")[0]


def supervised(grid: Grid, features: np.ndarray) -> tuple[float, np.ndarray, np.ndarray]:
    """C: devolve o F1 e, para os 30% finais, quais medicoes foram avaliadas e quais foram detectadas."""
    cut = int(grid.valid.shape[1] * TRAIN_SHARE)
    past = np.arange(grid.valid.shape[1]) < cut
    train, test = grid.valid & past, grid.valid & ~past
    positive = grid.label != "normal"
    model = HistGradientBoostingClassifier(random_state=0)
    model.fit(features[:, train].T, positive[train])
    score = model.predict_proba(features[:, test].T)[:, 1]
    f1, threshold = best_f1(score, positive[test])
    detected = np.zeros(grid.valid.shape, dtype=bool)
    detected[test] = score >= threshold
    return f1, test, detected


def report(folder: Path) -> dict[str, float]:
    grid = load_grid(folder)
    cut = int(grid.valid.shape[1] * TRAIN_SHARE)
    positive = grid.valid & (grid.label != "normal")
    if not positive[:, :cut].any() or not positive[:, cut:].any():
        raise ValueError(
            "são necessários eventos, além de outage, nos primeiros 70% e nos 30% finais do período"
        )
    features = contextual_features(grid)
    rows = int(grid.valid.sum())
    events = int((grid.valid & (grid.label != "normal")).sum())
    print(f"Dataset: {folder}")
    print(f"Avaliadas {rows} medições, {events} em eventos ({events / rows:.1%})")
    print(f"Fora da avaliação: {grid.outage_rows} medições em outage e {grid.missing_rows} ausentes")

    results = {}
    print("\nF1 por medição, com o melhor limiar de cada pontuação")
    results["A"], rule = single_threshold(grid)
    print(f"A. limiar único, geral: {results['A']:.3f}  ({rule})")
    present = [kind for kind in EVENT_TYPES if (grid.valid & (grid.label == kind)).any()]
    for event_type in present:
        results[f"A {event_type}"], rule = single_threshold(grid, event_type)
        print(f"   {event_type}: {results[f'A {event_type}']:.3f}  ({rule})")
    results["B"] = contextual_deviation(grid, features)
    print(f"B. desvio contextual: {results['B']:.3f}  (A {results['B'] - results['A']:+.3f})")
    results["C"], test, detected = supervised(grid, features)
    print(f"C. referência supervisionada, 30% finais: {results['C']:.3f}")

    print("\nRecall de C por tipo e severidade (medições)")
    for event_type in present:
        chosen = test & (grid.label == event_type)
        parts = [_recall("todas", chosen, detected)]
        for low, high in zip(SEVERITY_EDGES, SEVERITY_EDGES[1:], strict=False):
            band = chosen & (grid.severity > low) & (grid.severity <= high)
            if band.any():
                parts.append(_recall(f"{low:g}-{high:g}", band, detected))
        print(f"  {event_type}: {'; '.join(parts)}")

    print("\nMédia de cada indicador")
    print(f"  {'':22}" + "".join(f"{kind:>22}" for kind in ("normal", *present)))
    for name, values in grid.values.items():
        means = [np.nanmean(values[grid.valid & (grid.label == kind)]) for kind in ("normal", *present)]
        print(f"  {name:22}" + "".join(f"{mean:22.2f}" for mean in means))
    return results


def _recall(title: str, chosen: np.ndarray, detected: np.ndarray) -> str:
    return f"{title} {detected[chosen].mean():.2f} (n={int(chosen.sum())})" if chosen.any() else f"{title} -"


def main() -> int:
    parser = argparse.ArgumentParser(description="Mede a dificuldade de um dataset gerado")
    parser.add_argument("dataset", type=Path, help="pasta criada por generate")
    sys.stdout.reconfigure(errors="replace")
    folder = parser.parse_args().dataset
    if not (folder / "manifest.json").is_file():
        print(f"Erro: {folder} não tem um dataset completo", file=sys.stderr)
        return 1
    try:
        report(folder)
    except ValueError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
