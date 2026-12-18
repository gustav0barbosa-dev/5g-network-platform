import json

import numpy as np
import pyarrow as pa
import pyarrow.parquet
import pytest
from conftest import Builder, micros

from network_analytics.dataset import Shares, in_range, label_rows, load_answer_key, load_metrics
from network_analytics.errors import AnalyticsError


def edit_manifest(folder, **changes) -> None:
    path = folder / "manifest.json"
    path.write_text(json.dumps({**json.loads(path.read_text("utf-8")), **changes}), encoding="utf-8")


def edit_table(folder, change) -> None:
    path = folder / "metrics-0001.parquet"
    pa.parquet.write_table(change(pa.parquet.read_table(path)), path)


def test_rows_are_ordered_and_missing_ones_stay_missing(builder, tmp_path):
    builder.missing = {("CELL-001", 5), ("CELL-002", 0)}
    edit = builder.save(tmp_path)
    edit_table(edit, lambda table: table.take(np.random.default_rng(0).permutation(table.num_rows)))
    metrics = load_metrics(tmp_path)
    assert len(metrics) == 3 * builder.steps - 2
    for cell, rows in metrics.cell_slices():
        code = metrics.manifest.cells[cell]
        expected = [micros(s) for s in range(builder.steps) if (code, s) not in builder.missing]
        assert metrics.time[rows].tolist() == expected


def test_csv_and_parquet_are_equal(builder, tmp_path):
    a = load_metrics(builder.save(tmp_path / "a"))
    b = load_metrics(builder.save(tmp_path / "b", file_format="csv"))
    for name in ("cell", "time", "values", "availability"):
        np.testing.assert_array_equal(getattr(a, name), getattr(b, name))


def test_local_hour_and_weekend_at_the_utc_day_boundary(tmp_path):
    builder = Builder(cells=1, days=8, interval=60)
    metrics = load_metrics(builder.save(tmp_path))
    # 0h UTC de sabado, 10/1, ainda e sexta, 21h, em Sao Paulo; o sabado comeca as 3h UTC.
    saturday_utc = 5 * 24 - 3
    assert metrics.hour_group[saturday_utc : saturday_utc + 4].tolist() == [21, 22, 23, 24]
    # O domingo termina as 3h UTC de segunda.
    monday = 7 * 24
    assert metrics.hour_group[monday - 1 : monday + 1].tolist() == [47, 0]


def test_split_is_temporal_and_covers_everything(builder, tmp_path):
    metrics = load_metrics(builder.save(tmp_path))
    parts = [
        in_range(metrics.time, Shares().range(metrics.manifest, n)) for n in ("train", "validation", "test")
    ]
    assert np.sum(parts, axis=0).tolist() == [1] * len(metrics)
    assert [int(part.sum()) for part in parts] == [3 * 576, 3 * 192, 3 * 192]
    assert metrics.time[parts[0]].max() < metrics.time[parts[1]].min()
    assert metrics.time[parts[1]].max() < metrics.time[parts[2]].min()


@pytest.mark.parametrize("shares", [(0, 0.2), (0.8, 0.2), (0.6, -0.1)])
def test_invalid_shares(shares):
    with pytest.raises(AnalyticsError, match="frações"):
        Shares(*shares)


def test_until_share_discards_the_rest(builder, tmp_path):
    builder.add_event("CELL-001", "congestion", 760, 780)  # cruza a fronteira do teste, em 768
    metrics = load_metrics(builder.save(tmp_path), until_share=0.8)
    assert metrics.time.max() == micros(767)
    events = load_answer_key(tmp_path, metrics.manifest, until_share=0.8)
    assert max(event.start for event in events) < micros(768)
    assert max(event.end for event in events) == micros(768)


def test_labels(builder, tmp_path):
    builder.events.clear()
    builder.add_event("CELL-002", "congestion", 10, 14)
    builder.missing = {("CELL-002", 11)}
    metrics = load_metrics(builder.save(tmp_path))
    labels = label_rows(metrics, load_answer_key(tmp_path, metrics.manifest))
    assert {
        (int(c), int(t)) for c, t in zip(metrics.cell[labels == 0], metrics.time[labels == 0], strict=True)
    } == {(1, micros(step)) for step in (10, 12, 13)}


@pytest.mark.parametrize(
    ("damage", "message"),
    [
        (lambda f: (f / "manifest.json").unlink(), "falta manifest.json"),
        (lambda f: (f / "manifest.json").write_text("{", "utf-8"), "manifest.json"),
        (lambda f: edit_manifest(f, cells=[]), "sem células"),
        (lambda f: edit_manifest(f, started_at="2026-01-05T00:00:00"), "sem fuso"),
        (lambda f: edit_manifest(f, total_rows=1), "o manifesto informa 1"),
        (lambda f: edit_manifest(f, cells=[{"cell_code": "CELL-001"}]), "não estão no manifesto"),
        (lambda f: (f / "metrics-0002.parquet").unlink(), "metrics-0002.parquet"),
        (lambda f: (f / "metrics-0001.parquet").write_bytes(b"x"), "ilegível"),
        (lambda f: edit_table(f, lambda t: t.drop_columns("sinr")), "colunas ausentes: sinr"),
        (lambda f: edit_table(f, lambda t: pa.concat_tables([t.slice(1), t.slice(1, 1)])), "repetidas"),
        (
            lambda f: edit_table(f, lambda t: t.set_column(2, "rsrp", pa.array(["x"] * t.num_rows))),
            "tipo inesperado",
        ),
    ],
)
def test_input_errors(builder, tmp_path, damage, message):
    damage(builder.save(tmp_path))
    with pytest.raises(AnalyticsError, match=message):
        load_metrics(tmp_path)


@pytest.mark.parametrize(
    ("content", "message"),
    [(None, "falta events.json"), ("[{}]", "formato inesperado"), ("{", "não foi possível ler")],
)
def test_answer_key_errors(builder, tmp_path, content, message):
    manifest = load_metrics(builder.save(tmp_path)).manifest
    (tmp_path / "events.json").unlink()
    if content:
        (tmp_path / "events.json").write_text(content, encoding="utf-8")
    with pytest.raises(AnalyticsError, match=message):
        load_answer_key(tmp_path, manifest)
