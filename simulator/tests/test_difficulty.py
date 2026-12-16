import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
from conftest import DISTURBANCES, build
from test_events import TYPES, random

from network_simulator.config import load_config
from network_simulator.dataset import Dataset, write_dataset

ROOT = Path(__file__).parents[1]
sys.path.insert(0, str(ROOT / "tools"))

import difficulty  # noqa: E402


@pytest.fixture
def folder(raw, tmp_path) -> Path:
    events = {"random": [random(event_type, count=4) for event_type in TYPES]}
    settings = {**DISTURBANCES, "missing": {"fraction": 0.05}}
    write_dataset(build(raw, duration_days=10, events=events, disturbances=settings), tmp_path)
    return tmp_path


def test_best_f1_matches_brute_force():
    rng = np.random.default_rng(0)
    score = np.round(rng.normal(size=300), 1)  # arredondado, para haver empates
    score[:20] = np.nan
    positive = rng.random(300) < 0.2

    def f1(threshold: float) -> float:
        detected = score >= threshold
        return 2 * (detected & positive).sum() / (detected.sum() + positive.sum())

    best, threshold = difficulty.best_f1(score, positive)
    assert best == pytest.approx(max(f1(value) for value in score[20:]))
    assert f1(threshold) == pytest.approx(best)


def test_trailing_mean_never_uses_the_future():
    values = np.array([[1.0, np.nan, 3.0, 5.0, np.nan, np.nan, np.nan]])
    expected = [1, 1, 2, 4, 4, 5, np.nan]
    np.testing.assert_allclose(difficulty._trailing_mean(values, 3)[0], expected)
    changed = values.copy()
    changed[0, 4:] = 100
    np.testing.assert_allclose(difficulty._trailing_mean(changed, 3)[0, :4], expected[:4])


def test_robust_z_compares_each_value_with_its_cell_and_hour():
    values = np.array([[1.0, 2, 3, 10, 20, 30], [7, 7, 7, 1, 1, np.nan]])
    groups = np.array([0, 0, 0, 1, 1, 1])
    z = difficulty._robust_z(values, groups)
    np.testing.assert_allclose(z[0], np.array([-1, 0, 1, -1, 0, 1]) / 1.4826)
    np.testing.assert_allclose(z[1], [0, 0, 0, 0, 0, np.nan])


def test_missing_rows_and_outage_are_left_out(folder, raw):
    grid = difficulty.load_grid(folder)
    assert grid.missing_rows > 0
    assert grid.outage_rows > 0
    assert grid.valid.sum() + grid.missing_rows + grid.outage_rows == 2 * 10 * 288
    assert "outage" not in grid.label[grid.valid]
    assert not np.isnan(grid.values["rsrp"][grid.valid]).any()


def test_report(folder, capsys):
    results = difficulty.report(folder)
    output = capsys.readouterr().out
    assert all(0 < value <= 1 for value in results.values())
    assert "em outage" in output
    for event_type in difficulty.EVENT_TYPES:
        assert output.count(event_type) >= 3


def test_dataset_without_events_has_a_clear_message(raw, tmp_path):
    write_dataset(build(raw), tmp_path)
    result = subprocess.run(
        [sys.executable, str(ROOT / "tools" / "difficulty.py"), str(tmp_path)],
        capture_output=True,
        text=True,
    )
    assert result.returncode == 1
    assert result.stderr.startswith("Erro: ")
    assert "Traceback" not in result.stderr


def test_mixed_stays_within_the_calibration_targets(tmp_path):
    """Metas da calibracao: se falhar, o ajuste e no simulador, e nao nas metas nem nas definicoes."""
    write_dataset(Dataset(load_config(ROOT / "configs" / "mixed.yaml")), tmp_path)
    results = difficulty.report(tmp_path)
    assert 0.40 <= results["A"] <= 0.60
    assert max(results[f"A {event_type}"] for event_type in difficulty.EVENT_TYPES) <= 0.65
    assert results["B"] >= results["A"] + 0.08
    assert 0.75 <= results["C"] <= 0.92


def test_package_does_not_depend_on_the_tool():
    for path in (ROOT / "network_simulator").glob("*.py"):
        content = path.read_text(encoding="utf-8")
        assert "sklearn" not in content
        assert "difficulty" not in content
    assert "scikit-learn" not in (ROOT / "requirements.txt").read_text(encoding="utf-8")
