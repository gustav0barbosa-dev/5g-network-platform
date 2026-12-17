import numpy as np
import pytest

from network_analytics.alerts import CLASSES, STAGES, VARIABLES
from network_analytics.classifier import (
    NORMAL_INDEX,
    Examples,
    FilteredApproach,
    RulesApproach,
    XgboostApproach,
    choose_cut,
    macro_f1,
    margins,
    per_class_f1,
    rule_type,
    shap_values,
    train_approaches,
)
from network_analytics.dataset import INDICATORS

COLUMN = {name: position for position, name in enumerate(INDICATORS)}
SMALL_GRID = ({"max_depth": 2, "n_estimators": 20, "learning_rate": 0.3},)


def alert(deviations: dict, minutes=30.0, score=3.0, detections=4):
    row = np.zeros(len(VARIABLES))
    for name, value in deviations.items():
        row[COLUMN[name]] = value
    row[-3:] = (score, detections, minutes)
    return row


def synthetic(seed: int, size: int = 60) -> dict[str, Examples]:
    rng = np.random.default_rng(seed)
    kinds = [
        ({"prb_utilization": 4, "active_connections": 4}, 0),
        ({"sinr": -4, "handover_success_rate": -3}, 1),
        ({"latency_ms": 5}, 2),
        ({"packet_loss": 3}, NORMAL_INDEX),
    ]
    rows, labels = [], []
    for number in range(size):
        deviations, target = kinds[number % 4]
        noisy = {name: value + rng.normal(0, 0.5) for name, value in deviations.items()}
        rows.append(alert(noisy, minutes=10 + 20 * (target != NORMAL_INDEX) + rng.normal(0, 2)))
        labels.append(target)
    data = Examples(np.array(rows), np.array(labels), np.arange(size) % 6)
    return dict.fromkeys(STAGES, data)


def test_rule_types():
    x = np.array(
        [
            alert({"prb_utilization": 3, "active_connections": 2}),
            alert({"sinr": -3, "handover_success_rate": -2}),
            alert({"latency_ms": 4, "prb_utilization": 1}),
            alert({"latency_ms": 4, "prb_utilization": 3, "active_connections": 1}),
        ]
    )
    x[1, COLUMN["handover_success_rate"]] = np.nan  # handover desconhecido: vale o SINR
    assert rule_type(x).tolist() == [0, 1, 2, 0]


def test_cut_keeps_at_least_95_percent_of_real_alerts():
    real = np.array([True] * 20 + [False] * 10)
    candidates = [
        np.zeros(30, dtype=bool),
        np.r_[np.zeros(19, dtype=bool), [True], np.ones(5, dtype=bool), np.zeros(5, dtype=bool)],  # 95%: vale
        np.r_[np.zeros(18, dtype=bool), [True, True], np.ones(10, dtype=bool)],  # 90%: nao vale
    ]
    assert choose_cut(candidates, real) == 1


@pytest.mark.parametrize("create", [RulesApproach, lambda: XgboostApproach(**SMALL_GRID[0])])
def test_chosen_cut_respects_the_rule_in_validation(create):
    validation = synthetic(1)
    approach = create().fit(synthetic(0))
    approach.calibrate(validation)
    for stage in STAGES:
        predicted = approach.predict(validation[stage].x, stage)
        real = validation[stage].y != NORMAL_INDEX
        assert (predicted[real] != NORMAL_INDEX).mean() >= 0.95


@pytest.mark.parametrize("structure", ["per_stage", "single"])
@pytest.mark.parametrize("create", [XgboostApproach, FilteredApproach])
def test_shap_values_add_up_to_the_model_output(create, structure):
    approach = create(structure, **SMALL_GRID[0]).fit(synthetic(0))
    approach.calibrate(synthetic(1))
    x = synthetic(2)["final"].x
    predicted = approach.predict(x, "final")
    contributions = shap_values(approach, x, "final", predicted)
    output = margins(approach, x, "final")
    if approach.binary:
        np.testing.assert_allclose(contributions.sum(axis=1), output, rtol=1e-4, atol=1e-4)
    else:
        np.testing.assert_allclose(
            contributions.sum(axis=1), output[np.arange(len(x)), predicted], rtol=1e-4, atol=1e-4
        )


def test_selection_and_reproducibility():
    first = train_approaches(synthetic(0), synthetic(1), SMALL_GRID)
    second = train_approaches(synthetic(0), synthetic(1), SMALL_GRID)
    assert first.trials == second.trials
    assert first.selected == second.selected
    assert len([t for t in first.trials if t["name"] == "xgboost"]) == 2  # duas estruturas
    x = synthetic(2)["final"].x
    for name, approach in first.approaches.items():
        np.testing.assert_array_equal(
            approach.predict(x, "final"), second.approaches[name].predict(x, "final"), err_msg=name
        )


def test_saved_model_gives_the_same_probabilities(tmp_path):
    approach = XgboostApproach("single", **SMALL_GRID[0]).fit(synthetic(0))
    names = approach.save(tmp_path)
    loaded = XgboostApproach("single", **SMALL_GRID[0])
    loaded.load(tmp_path, names)
    x = synthetic(2)["confirmation"].x
    np.testing.assert_array_equal(approach.probabilities(x, "final"), loaded.probabilities(x, "final"))
    assert (tmp_path / names["single"]).read_text(encoding="utf-8").startswith("{")


def test_macro_f1_by_hand():
    y = np.array([0, 0, 1, 3])
    predicted = np.array([0, 1, 1, 3])
    # congestion 2/3, interference 2/3, backhaul 0 (ausente), normal 1.
    assert per_class_f1(y, predicted) == pytest.approx([2 / 3, 2 / 3, 0, 1])
    assert macro_f1(y, predicted) == pytest.approx((2 / 3 + 2 / 3 + 1) / len(CLASSES))
