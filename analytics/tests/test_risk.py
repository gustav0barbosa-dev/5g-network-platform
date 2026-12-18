import json
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest

from network_analytics.alerts import AlertCase, build_cases, score_period
from network_analytics.dataset import INDICATORS, MINUTE, Shares, load_metrics
from network_analytics.evaluation import ALERT_GAP
from network_analytics.risk import COMPONENTS, POLICY, _spread, assess, risk_score, severity, unfavorable

EXAMPLES = Path(__file__).parents[2] / "docs" / "ml" / "risk_policy_examples.json"


def test_shared_examples():
    content = json.loads(EXAMPLES.read_text(encoding="utf-8"))
    assert content["policy_version"] == POLICY["version"]
    for example in content["examples"]:
        score = risk_score(example["components"], outage=example["rule"] == "outage")
        assert score == pytest.approx(example["score"], abs=content["tolerance"]), example["name"]
        assert severity(example["score"]) == example["severity"], example["name"]


def test_score_by_hand():
    components = {
        "deviation": 0.4,
        "affected_indicators": 0,
        "persistence": 0.5,
        "user_impact": 1,
        "spread": 0,
    }
    assert risk_score(components) == pytest.approx(100 * (0.35 * 0.4 + 0.2 * 0.5 + 0.2))
    # Sem spread: os outros pesos somam 0,9 e passam a valer o todo.
    assert risk_score(components | {"spread": None}) == pytest.approx(100 * 0.44 / 0.9, abs=0.01)
    assert risk_score(dict.fromkeys(COMPONENTS, 0.0), outage=True) == 50


@pytest.mark.parametrize(
    ("score", "band"),
    [
        (0, "LOW"),
        (24.99, "LOW"),
        (25, "MEDIUM"),
        (49.99, "MEDIUM"),
        (50, "HIGH"),
        (74.99, "HIGH"),
        (75, "CRITICAL"),
        (100, "CRITICAL"),
    ],
)
def test_band_limits(score, band):
    assert severity(score) == band


@pytest.mark.parametrize("name", COMPONENTS)
def test_score_never_decreases_when_a_component_increases(name):
    rng = np.random.default_rng(0)
    for _ in range(200):
        components = {key: float(rng.random()) for key in COMPONENTS}
        if rng.random() < 0.3:
            components["spread"] = None
        if components[name] is None:
            continue
        higher = components | {name: min(1.0, components[name] + float(rng.random()) * 0.5)}
        for outage in (False, True):
            assert risk_score(higher, outage=outage) >= risk_score(components, outage=outage)


def test_favorable_deviation_counts_zero():
    deviation = np.zeros((1, len(INDICATORS)))
    deviation[0, INDICATORS.index("active_connections")] = -8  # carga abaixo do esperado
    deviation[0, INDICATORS.index("sinr")] = 6  # sinal melhor que o esperado
    deviation[0, INDICATORS.index("latency_ms")] = 4  # pior
    result = unfavorable(deviation)[0]
    assert result.sum() == 4 and result[INDICATORS.index("latency_ms")] == 4


@pytest.fixture(scope="module")
def scored(trained_artifact):
    artifact, folder = trained_artifact
    metrics = load_metrics(folder)
    scored = score_period(
        artifact, metrics, Shares().range(metrics.manifest, "after_train"), new_network=False
    )
    return scored, build_cases(scored)


def test_components_by_hand(scored):
    scored, cases = scored
    case = next(item for item in cases if not item.is_outage and "final" in item.moments)
    result = assess(scored, case, "final", cases)
    rows = case.moments["final"].rows
    bad = unfavorable(scored.data.smooth[rows])
    assert result.components["deviation"] == pytest.approx(np.nanmean(bad) / 10, abs=1e-4)
    by_indicator = np.nanmean(bad, axis=0)
    assert result.components["affected_indicators"] == pytest.approx((by_indicator >= 3).sum() / 9, abs=1e-4)
    minutes = (case.closes - case.start) / MINUTE
    assert result.components["persistence"] == pytest.approx(min(1, minutes / 240), abs=1e-4)
    connections = scored.reference.median[case.cell, :, INDICATORS.index("active_connections")]
    group = scored.data.metrics.hour_group[rows[-1]]
    assert result.components["user_impact"] == pytest.approx(connections[group] / connections.max(), abs=1e-4)
    assert result.score == risk_score(result.components)


def test_spread_counts_other_cells_with_open_alerts(scored):
    scored, cases = scored
    target = next(item for item in cases if not item.is_outage)
    instant = target.moments["confirmation"].time

    def other(cell, confirmed, closes):
        return AlertCase(cell, "lof", confirmed - 5 * MINUTE, confirmed, closes, closes, np.arange(2), {})

    others = [
        other(target.cell, instant, instant + ALERT_GAP),  # mesma celula: nao conta
        other((target.cell + 1) % 4, instant, instant + ALERT_GAP),  # confirmado agora: conta
        other((target.cell + 2) % 4, instant + MINUTE, instant + ALERT_GAP),  # ainda nao confirmado
        other((target.cell + 3) % 4, instant - ALERT_GAP, instant),  # ja encerrado
    ]
    result = assess(scored, target, "confirmation", [target, *others])
    assert result.components["spread"] == pytest.approx(1 / 3, abs=1e-4)


def test_outage_alerts_have_full_deviation_and_a_floor(scored):
    scored, cases = scored
    outage = next(item for item in cases if item.is_outage)
    result = assess(scored, outage, "confirmation", cases)
    assert result.components["deviation"] == result.components["affected_indicators"] == 1
    assert result.score >= 50 and result.severity in ("HIGH", "CRITICAL")


def test_single_cell_has_no_spread(scored):
    scored, cases = scored
    manifest = replace(scored.metrics.manifest, cells=scored.metrics.manifest.cells[:1])
    lonely = replace(scored, metrics=replace(scored.metrics, manifest=manifest))
    target = next(item for item in cases if not item.is_outage)
    assert _spread(lonely, target, target.confirmed, cases) is None
    components = dict.fromkeys(COMPONENTS, 0.5) | {"spread": None}
    assert risk_score(components) == 50
