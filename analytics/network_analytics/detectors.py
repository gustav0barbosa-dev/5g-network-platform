"""Detectores com a mesma interface: fit no treino, score, calibrate na validacao e detect.

Quanto maior a pontuacao, mais anomala a medicao. NaN significa "sem informacao" e nunca e detectado.
Nenhum detector recebe medicoes em outage: elas tem regra propria, availability = 0.
"""

from itertools import product

import numpy as np
from sklearn.ensemble import IsolationForest
from sklearn.neighbors import LocalOutlierFactor

from network_analytics.dataset import DAY, INDICATORS
from network_analytics.errors import AnalyticsError
from network_analytics.features import (
    MIN_GROUP,
    MIN_SCALE,
    SMOOTHING,
    Z_LIMIT,
    FeatureSet,
    previous_stats,
    trailing_mean,
)

SEED = 20260105
# O que importa no LOF e a fracao de vizinhos na amostra: 750 em 5.000 equivale a 3.000 em 20.000, com uma
# fracao da memoria (o modelo guarda amostra x vizinhos).
LOF_SAMPLE = 5_000
LOF_BLOCK = 5_000

FOREST_GRID = tuple(
    {"n_estimators": trees, "max_samples": samples, "max_features": share}
    for trees, samples, share in product((100, 300), (256, 1024, 4096), (0.5, 1.0))
)
LOF_GRID = tuple({"n_neighbors": number} for number in (5, 25, 75, 250, 750))
EVERY_ROW = slice(None)


def best_threshold(scores: np.ndarray, positive: np.ndarray) -> tuple[float, float]:
    """Limiar de maior F1 para a regra score >= limiar, e o F1. No empate, fica o limiar mais alto."""
    if not positive.any():
        raise AnalyticsError("Não há medições em evento na validação: não é possível escolher limiares")
    known = ~np.isnan(scores)
    if not known.any():
        return np.inf, 0.0
    order = np.argsort(-scores[known], kind="stable")
    ranked, hits = scores[known][order], np.cumsum(positive[known][order])
    # So e possivel cortar depois da ultima medicao com a mesma pontuacao.
    cuts = np.flatnonzero(np.append(ranked[1:] != ranked[:-1], True))
    f1 = 2 * hits[cuts] / (cuts + 1 + positive.sum())
    best = int(np.argmax(f1))
    return float(ranked[cuts[best]]), float(f1[best])


class Detector:
    name: str
    threshold: float = np.inf

    @property
    def parameters(self) -> dict:
        return {}

    def fit(self, train: FeatureSet) -> "Detector":
        """Sem rotulos."""
        return self

    def score(self, data: FeatureSet, rows: np.ndarray | slice = EVERY_ROW) -> np.ndarray:
        """Pontua as linhas `rows`. `data` deve trazer tambem o historico de que as janelas precisam."""
        raise NotImplementedError

    def calibrate(self, data: FeatureSet, rows: np.ndarray, positive: np.ndarray) -> float:
        """Escolhe o limiar pelo F1 nas linhas `rows` de `data`. `positive` corresponde a essas linhas."""
        self.threshold, f1 = best_threshold(self.score(data, rows), positive)
        return f1

    def detect(self, scores: np.ndarray) -> np.ndarray:
        return scores >= self.threshold  # NaN >= x e falso


class ThresholdDetector(Detector):
    """Um indicador, um sentido e um valor, iguais para todas as celulas e horarios."""

    name = "threshold"
    indicator: int = 0
    sign: int = 1

    @property
    def parameters(self) -> dict:
        return {
            "indicator": INDICATORS[self.indicator],
            "direction": "above" if self.sign > 0 else "below",
            "value": self.sign * self.threshold,
        }

    def score(self, data: FeatureSet, rows: np.ndarray | slice = EVERY_ROW) -> np.ndarray:
        return self.sign * data.metrics.values[rows, self.indicator]

    def calibrate(self, data: FeatureSet, rows: np.ndarray, positive: np.ndarray) -> float:
        values = data.metrics.values[rows]
        options = []
        for indicator, sign in product(range(len(INDICATORS)), (1, -1)):
            threshold, f1 = best_threshold(sign * values[:, indicator], positive)
            options.append((f1, indicator, sign, threshold))
        f1, self.indicator, self.sign, self.threshold = max(options, key=lambda option: option[0])
        return f1


class RollingZScoreDetector(Detector):
    """Desvio em relacao as 24 horas anteriores da propria celula. Nao usa a referencia sazonal."""

    name = "rolling_zscore"

    @property
    def parameters(self) -> dict:
        return {"window_hours": 24, "minimum_history": MIN_GROUP}

    def score(self, data: FeatureSet, rows: np.ndarray | slice = EVERY_ROW) -> np.ndarray:
        mean, deviation = previous_stats(data.metrics, DAY, MIN_GROUP)
        z = (data.metrics.values - mean) / np.maximum(deviation, MIN_SCALE)
        size = mean_known(np.abs(np.clip(z, -Z_LIMIT, Z_LIMIT)))
        return trailing_mean(data.metrics, size[:, None], SMOOTHING)[rows, 0]


class SeasonalDeviationDetector(Detector):
    """Media dos desvios sazonais absolutos. Sem modelo treinado alem da referencia."""

    name = "seasonal_deviation"

    def score(self, data: FeatureSet, rows: np.ndarray | slice = EVERY_ROW) -> np.ndarray:
        return mean_known(np.abs(data.smooth[rows]))


class ModelDetector(Detector):
    """Modelo do scikit-learn cujo score_samples diminui com a anomalia."""

    def __init__(self, **parameters) -> None:
        self._parameters = parameters
        self.model = None

    @property
    def parameters(self) -> dict:
        return dict(self._parameters)

    def inputs(self, data: FeatureSet) -> np.ndarray:
        # O modelo exige numero: desvio desconhecido vale zero, isto e, "como o esperado".
        return np.nan_to_num(data.smooth, nan=0.0)

    def score(self, data: FeatureSet, rows: np.ndarray | slice = EVERY_ROW) -> np.ndarray:
        inputs = self.inputs(data)[rows]
        return self.score_inputs(inputs) if len(inputs) else np.empty(0)

    def score_inputs(self, inputs: np.ndarray) -> np.ndarray:
        return -self.model.score_samples(inputs)


class IsolationForestDetector(ModelDetector):
    name = "isolation_forest"

    def fit(self, train: FeatureSet) -> "Detector":
        inputs = self.inputs(train)
        options = self._parameters | {"max_samples": min(self._parameters["max_samples"], len(inputs))}
        # n_jobs=1: com varias threads a ordem das somas muda, e a pontuacao varia no ultimo digito.
        self.model = IsolationForest(**options, random_state=SEED, n_jobs=1).fit(inputs)
        return self


class RawIsolationForestDetector(IsolationForestDetector):
    """O mesmo modelo sobre os indicadores brutos, para medir o efeito das features."""

    name = "isolation_forest_raw"

    def fit(self, train: FeatureSet) -> "Detector":
        self.fill = np.array([_median(column) for column in train.metrics.values.T])
        return super().fit(train)

    def inputs(self, data: FeatureSet) -> np.ndarray:
        return np.where(np.isnan(data.metrics.values), self.fill, data.metrics.values)


class LofDetector(ModelDetector):
    name = "lof"

    def fit(self, train: FeatureSet) -> "Detector":
        inputs = self.inputs(train)
        if len(inputs) > LOF_SAMPLE:
            chosen = np.random.default_rng(SEED).choice(len(inputs), LOF_SAMPLE, replace=False)
            inputs = inputs[np.sort(chosen)]
        neighbors = min(self._parameters["n_neighbors"], len(inputs) - 1)
        # Aqui as threads nao alteram o resultado: cada medicao e consultada por inteiro em uma delas.
        self.model = LocalOutlierFactor(
            n_neighbors=neighbors, novelty=True, algorithm="kd_tree", n_jobs=-1
        ).fit(inputs)
        return self

    def score_inputs(self, inputs: np.ndarray) -> np.ndarray:
        # Em blocos, porque a consulta ocupa memoria proporcional a linhas x vizinhos.
        blocks = range(0, len(inputs), LOF_BLOCK)
        return np.concatenate(
            [super(LofDetector, self).score_inputs(inputs[i : i + LOF_BLOCK]) for i in blocks]
        )


def mean_known(values: np.ndarray) -> np.ndarray:
    """Media por linha dos valores conhecidos; NaN se todos forem desconhecidos."""
    known = ~np.isnan(values)
    count = known.sum(axis=1)
    total = np.where(known, values, 0).sum(axis=1)
    return np.divide(total, count, out=np.full(len(values), np.nan), where=count > 0)


def _median(column: np.ndarray) -> float:
    known = column[~np.isnan(column)]
    return float(np.median(known)) if known.size else 0.0
