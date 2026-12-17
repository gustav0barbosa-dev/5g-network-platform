import numpy as np
import pytest
from conftest import Builder, micros

from network_analytics.dataset import INDICATORS, label_rows, load_answer_key, load_metrics
from network_analytics.detectors import (
    FOREST_GRID,
    IsolationForestDetector,
    LofDetector,
    RawIsolationForestDetector,
    RollingZScoreDetector,
    SeasonalDeviationDetector,
    ThresholdDetector,
    best_threshold,
    mean_known,
)
from network_analytics.errors import AnalyticsError
from network_analytics.features import build_features, fit_reference

SMALL_FOREST = {"n_estimators": 20, "max_samples": 256, "max_features": 1.0}
ALL = [
    ThresholdDetector,
    RollingZScoreDetector,
    SeasonalDeviationDetector,
    lambda: IsolationForestDetector(**SMALL_FOREST),
    lambda: RawIsolationForestDetector(**SMALL_FOREST),
    lambda: LofDetector(n_neighbors=20),
]
NAMES = ["threshold", "rolling", "seasonal", "forest", "forest_raw", "lof"]


def prepare(metrics):
    reference = fit_reference(metrics.select(metrics.time < metrics.manifest.boundary(0.6)))
    return build_features(metrics, reference), reference


def split_rows(data):
    manifest, time = data.metrics.manifest, data.metrics.time
    train = time < manifest.boundary(0.6)
    return train, ~train & (time < manifest.boundary(0.8))


def subset(data, rows):
    return type(data)(data.metrics.select(rows), data.smooth[rows], data.expected[rows])


@pytest.mark.parametrize(
    ("scores", "positive", "threshold", "f1"),
    [
        ([1, 2, 3, 4], [0, 0, 1, 1], 3, 1.0),
        ([4, 3, 2, 1], [1, 0, 1, 0], 2, 0.8),  # 2 acertos, 1 falso, 0 perdido
        ([5, 5, 1], [1, 0, 0], 5, 2 / 3),  # empate: as duas entram juntas
        ([np.nan, 3, 1], [1, 1, 0], 3, 2 / 3),  # o positivo sem pontuacao conta como perdido
        ([np.nan, np.nan], [1, 0], np.inf, 0.0),
    ],
)
def test_best_threshold(scores, positive, threshold, f1):
    result = best_threshold(np.array(scores, dtype=float), np.array(positive, dtype=bool))
    assert result == (threshold, pytest.approx(f1))


def test_threshold_needs_events_in_validation():
    with pytest.raises(AnalyticsError, match="validação"):
        best_threshold(np.array([1.0]), np.array([False]))


def test_threshold_finds_indicator_and_direction(tmp_path):
    builder = Builder(cells=2)
    builder.add_event("CELL-001", "interference", 600, 640)  # sinr cai
    folder = builder.save(tmp_path)
    metrics = load_metrics(folder)
    data, _ = prepare(metrics)
    _, validation = split_rows(data)
    positive = label_rows(data.metrics, load_answer_key(folder, metrics.manifest))[validation] >= 0
    detector = ThresholdDetector()
    f1 = detector.calibrate(data, validation, positive)
    assert detector.parameters["indicator"] in ("sinr", "handover_success_rate")
    assert detector.parameters["direction"] == "below"
    assert f1 > 0.9
    found = detector.detect(detector.score(data))
    values = data.metrics.values[:, INDICATORS.index(detector.parameters["indicator"])]
    np.testing.assert_array_equal(found, values <= detector.parameters["value"])


def test_rolling_zscore_ignores_the_current_measurement(tmp_path):
    builder = Builder(cells=1, days=3)
    metrics = load_metrics(builder.save(tmp_path / "a"))
    before = RollingZScoreDetector().score(prepare(metrics)[0])
    assert np.isnan(before[:12]).all()
    assert np.isfinite(before[12:]).all()
    # Com o desvio padrao das 24 horas anteriores, um salto unico tem z alto: ele nao entra na propria conta.
    builder.values["CELL-001"][200, 6] += 1000
    after = RollingZScoreDetector().score(prepare(load_metrics(builder.save(tmp_path / "b")))[0])
    np.testing.assert_array_equal(before[:200], after[:200])
    assert after[200] > before[200] + 0.4  # z limitado a 10, dividido por 9 indicadores e 2 medicoes


def test_seasonal_deviation_skips_unknown_indicators():
    values = np.array([[1.0, np.nan, 3.0], [np.nan, np.nan, np.nan]])
    result = mean_known(values)
    assert result[0] == 2
    assert np.isnan(result[1])


def test_unknown_deviation_is_zero_only_for_the_model(tmp_path):
    builder = Builder(cells=1)
    builder.values["CELL-001"][:, 8] = np.nan
    data, _ = prepare(load_metrics(builder.save(tmp_path)))
    assert np.isnan(data.smooth[:, 8]).all()
    assert (IsolationForestDetector(**SMALL_FOREST).inputs(data)[:, 8] == 0).all()
    raw = RawIsolationForestDetector(**SMALL_FOREST).fit(data)
    assert np.isfinite(raw.score(data)).all()


def test_grid_has_at_most_twelve_combinations():
    assert len(FOREST_GRID) == 12


@pytest.mark.parametrize("create", ALL, ids=NAMES)
def test_same_data_gives_the_same_scores(create, builder, tmp_path):
    data, _ = prepare(load_metrics(builder.save(tmp_path)))
    train, _ = split_rows(data)
    first, second = (create().fit(subset(data, train)).score(data) for _ in range(2))
    np.testing.assert_array_equal(first, second)


@pytest.mark.parametrize("create", ALL, ids=NAMES)
def test_cutting_the_dataset_changes_no_earlier_score(create, builder, tmp_path):
    metrics = load_metrics(builder.save(tmp_path))
    data, reference = prepare(metrics)
    detector = create().fit(subset(data, split_rows(data)[0]))
    complete = detector.score(data)
    for step in (620, 800):
        limit = micros(step)
        cut = build_features(metrics.select(metrics.time <= limit), reference)
        np.testing.assert_array_equal(detector.score(cut), complete[data.metrics.time <= limit])


@pytest.mark.parametrize("create", ALL[1:], ids=NAMES[1:])
def test_events_score_higher_than_normal_operation(create, builder, tmp_path):
    folder = builder.save(tmp_path)
    metrics = load_metrics(folder)
    data, _ = prepare(metrics)
    detector = create().fit(subset(data, split_rows(data)[0]))
    scores = detector.score(data)
    positive = label_rows(data.metrics, load_answer_key(folder, metrics.manifest)) >= 0
    assert np.nanmedian(scores[positive]) > np.nanmedian(scores[~positive])


@pytest.mark.parametrize("create", ALL, ids=NAMES)
def test_scoring_some_rows_equals_scoring_everything(create, builder, tmp_path, monkeypatch):
    monkeypatch.setattr("network_analytics.detectors.LOF_BLOCK", 70)
    data, _ = prepare(load_metrics(builder.save(tmp_path)))
    train, validation = split_rows(data)
    detector = create().fit(subset(data, train))
    np.testing.assert_array_equal(detector.score(data, validation), detector.score(data)[validation])
