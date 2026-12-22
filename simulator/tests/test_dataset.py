import json
import os
import subprocess
import sys
from pathlib import Path

import pyarrow as pa
import pyarrow.compute
import pyarrow.csv
import pyarrow.parquet
import pytest
import yaml
from conftest import DISTURBANCES, INDICATORS, build, table

from network_simulator import GENERATOR_VERSION, dataset
from network_simulator.cli import main
from network_simulator.config import load_config
from network_simulator.dataset import Dataset, write_dataset
from network_simulator.errors import SimulatorError

ROOT = Path(__file__).parents[1]
EVENTS = {
    "random": [
        {
            "event_type": event_type,
            "count_per_cell": 1,
            "severity": {"min": 0.3, "max": 0.7},
            "duration_minutes": {"min": 30, "max": 120},
        }
        for event_type in ("congestion", "interference", "outage", "backhaul_degradation")
    ]
}

KNOWN_CHANGES = {"events": EVENTS, "disturbances": DISTURBANCES}


@pytest.fixture
def config_file(raw, tmp_path) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump({**raw, **KNOWN_CHANGES}), encoding="utf-8")
    return path


def contents(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_two_processes_generate_identical_files(config_file, tmp_path):
    for number in ("1", "2"):
        # hash() de textos muda com PYTHONHASHSEED: nenhum valor pode depender dele.
        subprocess.run(
            [sys.executable, "-m", "network_simulator", "generate"]
            + ["--config", str(config_file), "--output", str(tmp_path / number)],
            cwd=ROOT,
            env={**os.environ, "PYTHONHASHSEED": number},
            check=True,
            capture_output=True,
        )
    first = contents(tmp_path / "1")
    assert set(first) == {
        "manifest.json",
        "events.json",
        "disturbances.json",
        "metrics-0001.parquet",
    }
    assert first == contents(tmp_path / "2")


def test_another_seed_changes_data_and_ids(raw):
    one, other = build(raw, events=EVENTS), build(raw, events=EVENTS, seed=8)
    assert one.run_id != other.run_id
    assert one.answer_key() != other.answer_key()
    a, b = table(one), table(other)
    for name in ("event_id", "rsrp", "throughput_dl", "latency_ms"):
        assert a[name] != b[name]


def test_run_id_depends_on_content_and_version(raw, monkeypatch):
    run_id = build(raw).run_id
    assert build(raw, start="2026-01-05T03:00:00Z", events={}).run_id == run_id  # mesma coisa, outra escrita
    assert build(raw, scenario="outro").run_id != run_id
    monkeypatch.setattr(dataset, "GENERATOR_VERSION", "0.0.0")
    assert build(raw).run_id != run_id


def test_known_values(raw):
    """Se falhar, os dados gerados mudaram: aumente GENERATOR_VERSION e atualize os valores."""
    generated = build(raw, **KNOWN_CHANGES)
    metrics = table(generated).to_pylist()
    assert GENERATOR_VERSION == "2.0.0"
    assert str(generated.run_id) == "c4dc6acf-8582-5eee-b221-7fadaff70eb6"
    assert metrics[0]["event_id"] == "f7ae1eb2-af92-5382-bc89-34c97db92dae"
    assert generated.answer_key()[0] == {
        "id": "4c774ccb-5c3a-5d8a-a4f3-7fa590d4de78",
        "cell_code": "CELL-001",
        "event_type": "congestion",
        "severity": 0.6189,
        "started_at": "2026-01-05T09:20:00Z",
        "ended_at": "2026-01-05T10:10:00Z",
    }
    # Media da serie inteira, com tolerancia para diferencas de arredondamento entre processadores.
    means = [pa.compute.mean(table(generated)[name]).as_py() for name in INDICATORS]
    assert means == pytest.approx(
        [-87.9337, 16.3857, 356.7097, 69.6868, 14.4013, 0.1011, 43.1241, 124.9254, 98.5559, 97.1164],
        abs=0.001,
    )


def test_ids_are_unique(raw):
    generated = build(raw, events=EVENTS)
    assert len(table(generated)["event_id"].unique()) == generated.total_rows
    key = generated.answer_key()
    assert len({event["id"] for event in key}) == len(key) == 8


def test_manifest_and_answer_key(raw, tmp_path):
    generated = build(raw, events=EVENTS)
    write_dataset(generated, tmp_path)
    manifest = json.loads((tmp_path / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["simulation_run_id"] == str(generated.run_id)
    assert manifest["generator_version"] == GENERATOR_VERSION
    assert manifest["started_at"] == "2026-01-05T03:00:00Z"
    assert manifest["finished_at"] == "2026-01-07T03:00:00Z"
    assert manifest["total_rows"] == 2 * 576 == sum(item["rows"] for item in manifest["files"])
    assert [cell["cell_code"] for cell in manifest["cells"]] == ["CELL-001", "CELL-002"]
    # A configuracao do manifesto basta para gerar o mesmo dataset de novo.
    assert build(manifest["config"]).run_id == generated.run_id

    key = json.loads((tmp_path / "events.json").read_text(encoding="utf-8"))
    assert key == generated.answer_key()
    metrics = pa.parquet.read_table(tmp_path / "metrics-0001.parquet").to_pylist()
    down = [row for row in metrics if row["availability"] == 0]
    outages = [event for event in key if event["event_type"] == "outage"]
    assert len(outages) == 2
    for row in down:
        instant = row["timestamp"].isoformat().replace("+00:00", "Z")
        assert any(
            event["cell_code"] == row["cell_code"] and event["started_at"] <= instant < event["ended_at"]
            for event in outages
        )


def test_files_are_split_and_keep_every_row(raw, tmp_path, monkeypatch):
    assert dataset.MAX_ROWS_PER_FILE == 50_000
    monkeypatch.setattr(dataset, "MAX_ROWS_PER_FILE", 500)
    generated = build(raw)
    write_dataset(generated, tmp_path)
    paths = sorted(tmp_path.glob("metrics-*.parquet"))
    assert [path.name for path in paths] == [f"metrics-000{number}.parquet" for number in (1, 2, 3)]
    parts = [pa.parquet.read_table(path) for path in paths]
    assert [part.num_rows for part in parts] == [500, 500, 152]
    assert pa.concat_tables(parts).equals(table(generated))


def test_csv_and_parquet_are_equivalent(raw, tmp_path):
    generated = build(raw, events=EVENTS)
    write_dataset(generated, tmp_path / "csv", file_format="csv")
    write_dataset(generated, tmp_path / "parquet")
    expected = pa.parquet.read_table(tmp_path / "parquet" / "metrics-0001.parquet")
    read = pa.csv.read_csv(
        tmp_path / "csv" / "metrics-0001.csv",
        convert_options=pa.csv.ConvertOptions(column_types=expected.schema, strings_can_be_null=False),
    )
    assert read.equals(expected)
    line = (tmp_path / "csv" / "metrics-0001.csv").read_text(encoding="utf-8").splitlines()[1]
    assert ",2026-01-05T03:00:00Z,simulator," in line
    for name in ("manifest.json", "events.json"):
        csv, parquet = (
            json.loads((tmp_path / kind / name).read_text("utf-8")) for kind in ("csv", "parquet")
        )
        if name == "manifest.json":
            csv.pop("files"), parquet.pop("files")
        assert csv == parquet


def test_existing_folder_needs_force(raw, tmp_path):
    write_dataset(build(raw), tmp_path, file_format="csv")
    (tmp_path / "anotacoes.txt").write_text("meu", encoding="utf-8")
    (tmp_path / "metrics-final.csv").write_text("meu", encoding="utf-8")
    before = contents(tmp_path)
    with pytest.raises(SimulatorError, match="--force"):
        write_dataset(build(raw, seed=8), tmp_path)
    assert contents(tmp_path) == before

    write_dataset(build(raw, seed=8), tmp_path, force=True)
    assert set(contents(tmp_path)) == {
        "anotacoes.txt",
        "metrics-final.csv",
        "manifest.json",
        "events.json",
        "disturbances.json",
        "metrics-0001.parquet",
    }


def test_invalid_config_with_force_keeps_the_previous_dataset(raw, config_file, tmp_path, capsys):
    output = tmp_path / "output"
    command = ["generate", "--config", str(config_file), "--output", str(output), "--force"]
    assert main(command) == 0
    before = contents(output)
    config_file.write_text(yaml.safe_dump({**raw, "seed": -1}), encoding="utf-8")
    assert main(command) == 1
    assert "seed" in capsys.readouterr().err
    assert contents(output) == before


def test_output_that_is_a_file(raw, config_file, capsys):
    assert main(["generate", "--config", str(config_file), "--output", str(config_file), "--force"]) == 1
    assert "não é uma pasta" in capsys.readouterr().err


@pytest.mark.parametrize("path", sorted((ROOT / "configs").glob("*.yaml")), ids=lambda path: path.stem)
def test_shipped_configurations_are_valid(path):
    generated = Dataset(load_config(path))
    assert generated.config.scenario == path.stem
    assert generated.config.disturbances.model_dump(mode="json") == DISTURBANCES
    types = {event["event_type"] for event in generated.answer_key()}
    expected = {
        "normal": set(),
        "backhaul": {"backhaul_degradation"},
        "mixed": {"congestion", "interference", "outage", "backhaul_degradation"},
        "development": {"congestion", "interference", "outage", "backhaul_degradation"},
        "holdout": {"congestion", "interference", "outage", "backhaul_degradation"},
        "replica": {"congestion", "interference", "outage", "backhaul_degradation"},
        "acceptance": {"congestion", "interference", "outage", "backhaul_degradation"},
        "drift-control": {"congestion", "interference", "outage", "backhaul_degradation"},
        "drift": {"congestion", "interference", "outage", "backhaul_degradation"},
    }
    assert types == expected.get(path.stem, {path.stem})


def test_holdout_has_nothing_in_common_with_mixed():
    mixed, holdout = (
        Dataset(load_config(ROOT / "configs" / f"{name}.yaml")) for name in ("mixed", "holdout")
    )
    assert mixed.config.seed != holdout.config.seed
    assert mixed.config.end <= holdout.config.start

    def ranges(generated: Dataset, name: str) -> list[tuple[float, float]]:
        return [(getattr(spec, name).min, getattr(spec, name).max) for spec in generated.config.events.random]

    for name in ("severity", "duration_minutes"):
        for low, high in ranges(mixed, name):
            assert all(
                high < other_low or other_high < low for other_low, other_high in ranges(holdout, name)
            )

    # O mesmo, nos eventos de fato sorteados.
    drawn = [[event for events in d.events.values() for event in events] for d in (mixed, holdout)]
    for value in (lambda event: event.severity, lambda event: event.steps):
        low, high = min(map(value, drawn[0])), max(map(value, drawn[0]))
        assert not any(low <= value(event) <= high for event in drawn[1])


@pytest.mark.parametrize("name", ["mixed", "holdout"])
def test_contract_limits_do_not_shape_the_data(name):
    ranges = {
        "rsrp": (-156, -31),
        "sinr": (-23, 40),
        "throughput_dl": (0, 20_000),
        "throughput_ul": (0, 10_000),
        "latency_ms": (0, 10_000),
        "packet_loss": (0, 100),
        "prb_utilization": (0, 100),
        "handover_success_rate": (0, 100),
    }
    metrics = table(Dataset(load_config(ROOT / "configs" / f"{name}.yaml")))
    for indicator, (low, high) in ranges.items():
        values = metrics[indicator].drop_null().to_numpy()
        assert low <= values.min() and values.max() <= high
        assert ((values == low) | (values == high)).mean() < 0.001
