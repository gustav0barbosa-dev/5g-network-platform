import numpy as np
import pytest

from network_analytics.alerts import (
    NORMAL,
    VARIABLES,
    AlertCase,
    build_cases,
    label,
    matched_event,
    score_period,
    variables,
)
from network_analytics.dataset import MINUTE, Event, Shares, load_metrics
from network_analytics.evaluation import ALERT_GAP

FIVE = 5 * MINUTE


def case(start, end, cell=0):
    rows = np.arange(2)
    return AlertCase(
        cell, "lof", start * FIVE, (start + 1) * FIVE, end * FIVE, end * FIVE + ALERT_GAP, rows, {}
    )


def event(start, end, kind="congestion", cell=0, severity=0.5):
    return Event(cell, kind, severity, start * FIVE, end * FIVE)


def test_label_is_the_event_with_the_largest_overlap():
    events = [event(0, 12, "interference"), event(12, 40, "congestion")]
    assert label(case(10, 20), events) == "congestion"
    assert matched_event(case(10, 20), events) == events[1]
    assert label(case(10, 13), events) == "interference"


def test_label_without_event_and_with_only_outage():
    assert label(case(10, 20), [event(30, 40), event(10, 20, cell=1)]) == NORMAL
    assert label(case(10, 20), [event(5, 15, "outage")]) is None
    # Outage e um evento real juntos: vale o evento real, mesmo com menos sobreposicao.
    assert label(case(10, 20), [event(5, 19, "outage"), event(19, 25, "interference")]) == "interference"
    assert matched_event(case(10, 20), [event(5, 15, "outage")]) is None


def test_touching_an_event_is_not_overlapping():
    assert label(case(10, 20), [event(20, 30)]) == NORMAL


@pytest.fixture(scope="module")
def scored_dataset(trained_artifact):
    artifact, folder = trained_artifact
    metrics = load_metrics(folder)
    limits = Shares().range(metrics.manifest, "after_train")
    return artifact, metrics, limits


def assessments(artifact, metrics, limits):
    scored = score_period(artifact, metrics, limits, new_network=False)
    return scored, {
        (case.cell, case.rule, case.start): {
            stage: (moment.time, variables(scored, case, stage).tolist())
            for stage, moment in case.moments.items()
            if not case.is_outage
        }
        for case in build_cases(scored)
    }


def test_alerts_have_both_moments_and_known_variables(scored_dataset):
    scored, found = assessments(*scored_dataset)
    cases = [item for item in build_cases(scored) if not item.is_outage]
    assert cases and all(item.moments["confirmation"].rows.size == 2 for item in cases)
    finished = [item for item in cases if "final" in item.moments]
    assert finished
    values = variables(scored, finished[0], "final")
    assert values.shape == (len(VARIABLES),)
    assert values[-2] == finished[0].rows.size
    assert values[-1] == (finished[0].closes - finished[0].start) / MINUTE
    assert any(item.is_outage for item in build_cases(scored))


@pytest.mark.parametrize("stage", ["confirmation", "final"])
def test_cutting_right_after_a_moment_keeps_its_assessment(scored_dataset, stage):
    artifact, metrics, limits = scored_dataset
    _, complete = assessments(artifact, metrics, limits)
    checked = 0
    for key, moments in complete.items():
        if stage not in moments:
            continue
        instant = moments[stage][0]
        # Para final, o corte inclui a medicao do instante de encerramento; antes dele a avaliacao nao existe.
        cut = metrics.select(metrics.time <= instant)
        _, partial = assessments(artifact, cut, limits)
        assert partial[key][stage] == moments[stage]
        if stage == "final":
            shorter = metrics.select(metrics.time < instant)
            assert "final" not in assessments(artifact, shorter, limits)[1].get(key, {})
        checked += 1
        if checked == 3:
            break
    assert checked
