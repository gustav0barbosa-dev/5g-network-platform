"""Ajuste no treino e escolhas na validacao. Nada da particao de teste chega a este modulo."""

from dataclasses import dataclass
from pathlib import Path

from network_analytics.dataset import (
    Manifest,
    Shares,
    file_hashes,
    in_range,
    load_answer_key,
    load_metrics,
)
from network_analytics.detectors import (
    FOREST_GRID,
    LOF_GRID,
    Detector,
    IsolationForestDetector,
    LofDetector,
    RawIsolationForestDetector,
    RollingZScoreDetector,
    SeasonalDeviationDetector,
    ThresholdDetector,
)
from network_analytics.evaluation import evaluate, evaluation_rows
from network_analytics.features import FeatureSet, SeasonalReference, build_features, fit_reference

# Do mais simples ao mais complexo. isolation_forest_raw existe so para comparacao.
CANDIDATES = ("threshold", "rolling_zscore", "seasonal_deviation", "lof", "isolation_forest")
F1_MARGIN = 0.01


@dataclass(frozen=True)
class TrainingResult:
    manifest: Manifest
    shares: Shares
    reference: SeasonalReference
    detectors: dict[str, Detector]
    selected: str
    trials: list[dict]
    validation: dict
    file_hashes: dict[str, str]


def train(
    folder: Path,
    shares: Shares | None = None,
    forest_grid: tuple[dict, ...] = FOREST_GRID,
    lof_grid: tuple[dict, ...] = LOF_GRID,
) -> TrainingResult:
    shares = shares or Shares()
    metrics = load_metrics(folder, until_share=shares.before_test)
    manifest = metrics.manifest

    train_limits = shares.range(manifest, "train")
    reference = fit_reference(metrics.select(in_range(metrics.time, train_limits)))
    data = build_features(metrics, reference)
    inside = in_range(data.metrics.time, train_limits)
    train_data = FeatureSet(data.metrics.select(inside), data.smooth[inside], data.expected[inside])

    # Daqui em diante os rotulos da validacao so escolhem limiar, hiperparametros e metodo.
    events = load_answer_key(folder, manifest, until_share=shares.before_test)
    limits = shares.range(manifest, "validation")
    rows, labels = evaluation_rows(data, events, limits)
    positive = labels >= 0

    trials = []

    def best(create: type[Detector], grid: tuple[dict, ...]) -> Detector:
        chosen, chosen_f1 = None, -1.0
        for parameters in grid:
            detector = create(**parameters).fit(train_data)
            f1 = detector.calibrate(data, rows, positive)
            trials.append({"detector": create.name, **parameters, "validation_f1": f1})
            if f1 > chosen_f1:
                chosen, chosen_f1 = detector, f1
        return chosen

    simple = [
        best(kind, ({},)) for kind in (ThresholdDetector, RollingZScoreDetector, SeasonalDeviationDetector)
    ]
    forest = best(IsolationForestDetector, forest_grid)
    # O modelo sobre indicadores brutos usa os hiperparametros ja escolhidos: muda so a entrada.
    raw = best(RawIsolationForestDetector, (forest.parameters,))
    lof = best(LofDetector, lof_grid)
    detectors = {detector.name: detector for detector in (*simple, lof, forest, raw)}

    validation = evaluate(metrics, data, events, detectors, limits)
    f1 = {name: result["f1"] for name, result in validation["detectors"].items()}
    return TrainingResult(
        manifest=manifest,
        shares=shares,
        reference=reference,
        detectors=detectors,
        selected=select(f1),
        trials=trials,
        validation=validation,
        file_hashes=file_hashes(folder, manifest),
    )


def select(f1: dict[str, float]) -> str:
    """O mais simples entre os que ficam a menos de 0,01 do melhor F1 na validacao."""
    best = max(f1[name] for name in CANDIDATES)
    return next(name for name in CANDIDATES if best - f1[name] < F1_MARGIN or f1[name] == best)
