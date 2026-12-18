import json
from functools import partial

import numpy as np
import pyarrow.parquet as pq
import pytest
from conftest import Builder

from network_analytics import artifact, cli, training
from network_analytics.dataset import MINUTE, load_metrics
from network_analytics.features import build_features

quick_train = partial(
    training.train,
    forest_grid=({"n_estimators": 10, "max_samples": 256, "max_features": 1.0},),
    lof_grid=({"n_neighbors": 20},),
)


@pytest.fixture(autouse=True)
def small_grids(monkeypatch):
    monkeypatch.setattr(cli, "train", quick_train)


def run(*arguments):
    return cli.main([str(argument) for argument in arguments])


def trained(builder, tmp_path, name="a", **options):
    folder = builder.save(tmp_path / f"dataset-{name}", **options)
    output = tmp_path / f"artifact-{name}"
    assert run("train", "--dataset", folder, "--output", output) == 0
    return folder, output


def save_other_network(tmp_path):
    other = Builder(seed=7)
    codes = {code: code.replace("CELL", "NEW") for code in other.codes}
    other.codes = list(codes.values())
    other.values = {codes[code]: values for code, values in other.values.items()}
    other.availability = {codes[code]: values for code, values in other.availability.items()}
    folder = other.add_typical_events().save(tmp_path / "other")
    path = folder / "manifest.json"
    path.write_text(path.read_text().replace("-000000000001", "-000000000002"))
    return folder


def test_train_evaluate_and_detect(builder, tmp_path, capsys):
    folder, output = trained(builder, tmp_path)
    metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
    assert f"Detector escolhido: {metadata['selected_detector']}" in capsys.readouterr().out
    assert metadata["training"]["simulation_run_id"].endswith("1")
    assert len(metadata["training"]["sha256"]) == 2

    report = tmp_path / "report.json"
    arguments = ("--artifact", output, "--dataset", folder)
    assert run("evaluate", *arguments, "--split", "test", "--report", report) == 0
    assert "Outage (regra availability = 0): 1/1 eventos" in capsys.readouterr().out
    assert json.loads(report.read_text(encoding="utf-8"))["split"] == "test"

    (folder / "events.json").unlink()
    assert run("detect", *arguments, "--output", tmp_path / "out") == 0
    scores = pq.read_table(tmp_path / "out" / "scores.parquet")
    assert scores.num_rows == len(load_metrics(folder))
    assert scores["outage"].to_numpy().sum() == 32
    assert scores["score"].null_count >= 32


def test_alerts_explain_the_event(builder, tmp_path):
    folder, output = trained(builder, tmp_path)
    run("detect", "--artifact", output, "--dataset", folder, "--output", tmp_path / "out")
    alerts = json.loads((tmp_path / "out" / "alerts.json").read_text(encoding="utf-8"))
    congestion = builder.events[-4]
    assert congestion["event_type"] == "congestion"
    found = [
        alert
        for alert in alerts
        if alert["cell_code"] == congestion["cell_code"]
        and alert["started_at"] < congestion["ended_at"]
        and congestion["started_at"] < alert["ended_at"]
    ]
    assert found
    explanation = found[0]["explanation"]
    assert len(explanation) == 3
    assert {item["indicator"] for item in explanation[:2]} == {"prb_utilization", "active_connections"}
    assert all(item["observed"] > item["expected"] and item["deviation"] > 0 for item in explanation[:2])
    assert sum(alert["rule"] == "outage" for alert in alerts) == 4


def test_new_network_uses_its_own_reference_and_scores_only_after_it(builder, tmp_path, capsys):
    _, output = trained(builder, tmp_path)
    folder = save_other_network(tmp_path)
    arguments = ("--artifact", output, "--dataset", folder)
    assert run("evaluate", *arguments, "--new-network") == 0
    assert "after_train" in capsys.readouterr().out
    assert run("detect", *arguments, "--output", tmp_path / "out", "--new-network") == 0
    scores = pq.read_table(tmp_path / "out" / "scores.parquet")
    manifest = load_metrics(folder).manifest
    assert scores["timestamp"].cast("int64").to_numpy().min() == manifest.boundary(0.6)
    assert scores.num_rows == 3 * round(0.4 * (manifest.end - manifest.start) / (15 * MINUTE))

    capsys.readouterr()
    assert run("detect", *arguments, "--output", tmp_path / "out") == 1
    assert "--new-network" in capsys.readouterr().err
    assert run("evaluate", *arguments, "--split", "test") == 1
    assert "exige o dataset do treino" in capsys.readouterr().err


def test_new_network_flag_is_refused_for_the_training_dataset(builder, tmp_path, capsys):
    folder, output = trained(builder, tmp_path)
    assert run("evaluate", "--artifact", output, "--dataset", folder, "--new-network") == 1
    assert "dataset do treino" in capsys.readouterr().err


def test_test_labels_change_nothing_that_train_writes(builder, tmp_path, capsys):
    folder, first = trained(builder, tmp_path)
    shown = capsys.readouterr().out
    path = folder / "events.json"
    path.write_text(json.dumps(json.loads(path.read_text())[:-4]), encoding="utf-8")
    second = tmp_path / "second"
    assert run("train", "--dataset", folder, "--output", second) == 0
    for name in (artifact.MODEL, artifact.METADATA):
        assert (first / name).read_bytes() == (second / name).read_bytes()
    assert capsys.readouterr().out.replace(str(second), str(first)) == shown


def test_reloaded_artifact_gives_the_same_scores(builder, tmp_path):
    folder = builder.save(tmp_path / "dataset")
    result = quick_train(folder)
    artifact.save_artifact(result, tmp_path / "artifact")
    loaded = artifact.load_artifact(tmp_path / "artifact")
    metrics = load_metrics(folder)
    original, reloaded = (build_features(metrics, item.reference) for item in (result, loaded))
    for name, detector in result.detectors.items():
        np.testing.assert_array_equal(detector.score(original), loaded.detectors[name].score(reloaded))
        assert detector.threshold == loaded.detectors[name].threshold


def test_csv_and_parquet_give_the_same_result(builder, tmp_path):
    results = []
    for file_format in ("parquet", "csv"):
        folder, output = trained(builder, tmp_path, file_format, file_format=file_format)
        out = tmp_path / f"out-{file_format}"
        run("detect", "--artifact", output, "--dataset", folder, "--output", out)
        metadata = json.loads((output / "metadata.json").read_text(encoding="utf-8"))
        del metadata["training"]["sha256"]  # unica diferenca esperada: os arquivos de entrada
        results.append((metadata, (out / "alerts.json").read_bytes(), pq.read_table(out / "scores.parquet")))
    assert results[0] == results[1]


def test_incompatible_artifacts_have_clear_errors(builder, tmp_path, capsys):
    folder, output = trained(builder, tmp_path)
    original = json.loads((output / "metadata.json").read_text(encoding="utf-8"))

    def error_with(metadata):
        capsys.readouterr()
        (output / "metadata.json").write_text(json.dumps(metadata), encoding="utf-8")
        assert run("detect", "--artifact", output, "--dataset", folder, "--output", tmp_path / "out") == 1
        return capsys.readouterr().err

    libraries = original["libraries"] | {"scikit-learn": "0.1"}
    assert "scikit-learn 0.1 (instalada:" in error_with(original | {"libraries": libraries})
    assert "formato 99" in error_with(original | {"format": 99})
    assert "formato inesperado" in error_with({})
    (output / "model.joblib").write_bytes(b"outro")
    assert "não corresponde" in error_with(original)


@pytest.mark.parametrize("command", ["train", "evaluate", "detect"])
def test_missing_inputs_have_clear_errors(command, tmp_path, capsys):
    arguments = [command, "--dataset", tmp_path / "nada"]
    if command != "train":
        arguments += ["--artifact", tmp_path / "nada"]
    arguments += ["--split", "test"] if command == "evaluate" else ["--output", tmp_path / "out"]
    assert run(*arguments) == 1
    message = capsys.readouterr().err
    assert message.startswith("Erro: ")
    assert "Traceback" not in message


def test_invalid_shares_and_missing_events_have_clear_errors(builder, tmp_path, capsys):
    folder = builder.save(tmp_path / "dataset")
    arguments = ("train", "--dataset", folder, "--output", tmp_path / "out")
    assert run(*arguments, "--train-share", "0.9") == 1
    assert "somar menos de 1" in capsys.readouterr().err
    (folder / "events.json").write_text("[]")
    assert run(*arguments) == 1
    assert "evento na validação" in capsys.readouterr().err
    assert not (tmp_path / "out").exists()
