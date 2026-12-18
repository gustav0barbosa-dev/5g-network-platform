"""Classificacao dos alertas: rules, xgboost e rules_filtered.

Cada abordagem da uma classe entre CLASSES e uma pontuacao de "variacao normal". O corte que transforma essa
pontuacao em descarte e escolhido na validacao: o que descarta mais alertas falsos mantendo pelo menos 95% dos
alertas reais.
"""

from dataclasses import dataclass, field
from itertools import product
from pathlib import Path

import numpy as np
import xgboost

from network_analytics.alerts import CLASSES, NORMAL, REAL_CLASSES, STAGES, VARIABLES
from network_analytics.dataset import INDICATORS
from network_analytics.detectors import SEED
from network_analytics.errors import AnalyticsError

NORMAL_INDEX = CLASSES.index(NORMAL)
KEEP_REAL = 0.95
F1_MARGIN = 0.01
# Do mais simples ao mais complexo.
APPROACHES = ("rules", "rules_filtered", "xgboost")
STRUCTURES = ("per_stage", "single")  # um modelo por momento, ou um so com o momento como variavel

XGB_GRID = tuple(
    {"max_depth": depth, "n_estimators": trees, "learning_rate": rate}
    for depth, trees, rate in product((2, 4, 6), (100, 300), (0.05, 0.2))
)
RULE_STRENGTHS = tuple(np.round(np.arange(0, 5.01, 0.25), 2))
RULE_MINUTES = (0, 5, 10, 15, 20, 30, 45, 60)
PRB_HIGH = 2.0  # desvio sazonal acima do qual a ocupacao e "alta" para a regra de backhaul

_I = {name: position for position, name in enumerate(INDICATORS)}
MINUTES = VARIABLES.index("minutes")


@dataclass(frozen=True)
class Examples:
    """Variaveis e rotulos de um momento. `cells` serve so ao bootstrap; nao e variavel."""

    x: np.ndarray
    y: np.ndarray  # indice em CLASSES
    cells: np.ndarray

    def __len__(self) -> int:
        return len(self.y)


def rule_strengths(x: np.ndarray) -> np.ndarray:
    """Forca de cada tipo, em unidades de desvio sazonal. Linhas x REAL_CLASSES; -inf onde nao se aplica.

    congestion: PRB e conexoes acima do esperado (o menor dos dois).
    interference: SINR e handover abaixo (handover desconhecido: so o SINR).
    backhaul_degradation: latencia acima, sem PRB alto.
    """
    deviation = np.where(np.isnan(x[:, : len(INDICATORS)]), -np.inf, x[:, : len(INDICATORS)])
    low_sinr = -np.where(np.isnan(x[:, _I["sinr"]]), np.inf, x[:, _I["sinr"]])
    low_handover = -x[:, _I["handover_success_rate"]]
    interference = np.where(np.isnan(low_handover), low_sinr, np.minimum(low_sinr, low_handover))
    congestion = np.minimum(deviation[:, _I["prb_utilization"]], deviation[:, _I["active_connections"]])
    prb = x[:, _I["prb_utilization"]]
    backhaul = np.where(np.nan_to_num(prb, nan=0.0) < PRB_HIGH, deviation[:, _I["latency_ms"]], -np.inf)
    return np.column_stack([congestion, interference, backhaul])


def rule_type(x: np.ndarray) -> np.ndarray:
    return np.argmax(rule_strengths(x), axis=1)


def choose_cut(discards: list[np.ndarray], real: np.ndarray) -> int:
    """Posicao do candidato que descarta mais alertas falsos mantendo pelo menos 95% dos reais.

    Os candidatos vem do mais brando ao mais rigoroso; no empate fica o mais brando.
    """
    if not real.any() or real.all():
        raise AnalyticsError("A validação precisa de alertas reais e de alertas falsos para escolher o corte")
    best, best_discard = 0, -1.0
    for position, discarded in enumerate(discards):
        kept = 1 - discarded[real].mean()
        removed = discarded[~real].mean()
        if kept >= KEEP_REAL and removed > best_discard:
            best, best_discard = position, removed
    return best


@dataclass
class Approach:
    name: str = ""
    structure: str = "per_stage"
    parameters: dict = field(default_factory=dict)
    cuts: dict = field(default_factory=dict)  # por momento
    validation: dict = field(default_factory=dict)  # F1 macro por momento

    def fit(self, train: dict[str, Examples]) -> "Approach":
        return self

    def type_scores(self, x: np.ndarray, stage: str) -> np.ndarray:
        """Linhas x REAL_CLASSES: maior = tipo mais provavel."""
        raise NotImplementedError

    def discarded(self, x: np.ndarray, stage: str, cut) -> np.ndarray:
        raise NotImplementedError

    def candidates(self, x: np.ndarray, stage: str) -> list:
        raise NotImplementedError

    def calibrate(self, validation: dict[str, Examples]) -> None:
        for stage, examples in validation.items():
            options = self.candidates(examples.x, stage)
            discards = [self.discarded(examples.x, stage, cut) for cut in options]
            self.cuts[stage] = options[choose_cut(discards, examples.y != NORMAL_INDEX)]

    def predict(self, x: np.ndarray, stage: str) -> np.ndarray:
        types = np.argmax(self.type_scores(x, stage), axis=1)
        return np.where(self.discarded(x, stage, self.cuts[stage]), NORMAL_INDEX, types)

    def confidence(self, x: np.ndarray, stage: str, predicted: np.ndarray) -> np.ndarray:
        """Probabilidade da classe escolhida quando ela vem do XGBoost; NaN quando vem da regra."""
        return np.full(len(x), np.nan)

    def source(self, predicted: np.ndarray) -> np.ndarray:
        """'shap' ou 'rules': de onde veio a classe de cada alerta."""
        return np.full(len(predicted), "rules")

    def describe(self) -> dict:
        cuts = {stage: _plain(cut) for stage, cut in self.cuts.items()}
        return {"name": self.name, "structure": self.structure, "parameters": self.parameters, "cuts": cuts}


class RulesApproach(Approach):
    """Sem treino. O corte e o par (forca minima, minutos minimos desde o inicio)."""

    def __init__(self) -> None:
        super().__init__(name="rules", structure="per_stage")

    def type_scores(self, x, stage):
        return rule_strengths(x)

    def candidates(self, x, stage):
        return [(strength, minutes) for strength in RULE_STRENGTHS for minutes in RULE_MINUTES]

    def discarded(self, x, stage, cut):
        strength, minutes = cut
        return (rule_strengths(x).max(axis=1) < strength) | (x[:, MINUTES] < minutes)


class _Boosted(Approach):
    """Base dos que usam XGBoost: um modelo por momento ou um so, com o momento como variavel."""

    binary = False

    def __init__(self, name: str, structure: str, **parameters) -> None:
        super().__init__(name=name, structure=structure, parameters=parameters)
        self.models: dict[str, xgboost.XGBClassifier] = {}

    def _target(self, y: np.ndarray) -> np.ndarray:
        return (y == NORMAL_INDEX).astype(int) if self.binary else y

    def _model(self) -> xgboost.XGBClassifier:
        return xgboost.XGBClassifier(
            **self.parameters, random_state=SEED, n_jobs=1, tree_method="hist", eval_metric="mlogloss"
        )

    def fit(self, train):
        if self.structure == "single":
            x = np.vstack([_with_stage(train[stage].x, stage) for stage in STAGES])
            y = np.concatenate([train[stage].y for stage in STAGES])
            self.models = {"single": self._model().fit(x, self._target(y))}
        else:
            self.models = {
                stage: self._model().fit(train[stage].x, self._target(train[stage].y)) for stage in STAGES
            }
        return self

    def model_for(self, stage: str) -> tuple[xgboost.XGBClassifier, bool]:
        return (self.models["single"], True) if self.structure == "single" else (self.models[stage], False)

    def inputs(self, x: np.ndarray, stage: str) -> np.ndarray:
        return _with_stage(x, stage) if self.structure == "single" else x

    def probabilities(self, x, stage):
        model, _ = self.model_for(stage)
        if not len(x):
            return np.empty((0, 2 if self.binary else len(CLASSES)))
        return model.predict_proba(self.inputs(x, stage))

    def normal_probability(self, x, stage):
        probabilities = self.probabilities(x, stage)
        return probabilities[:, 1] if self.binary else probabilities[:, NORMAL_INDEX]

    def candidates(self, x, stage):
        # Do mais brando (nao descarta nada) ao mais rigoroso.
        return [np.inf, *sorted(set(self.normal_probability(x, stage).tolist()), reverse=True)]

    def discarded(self, x, stage, cut):
        return self.normal_probability(x, stage) >= cut

    def save(self, folder: Path) -> dict[str, str]:
        names = {}
        for key, model in self.models.items():
            names[key] = f"{self.name}-{key}.json"
            model.save_model(folder / names[key])
        return names

    def load(self, folder: Path, names: dict[str, str]) -> None:
        self.models = {}
        for key, name in names.items():
            model = xgboost.XGBClassifier()
            model.load_model(folder / name)
            self.models[key] = model


class XgboostApproach(_Boosted):
    """Multiclasse: o tipo e o descarte vem do modelo."""

    def __init__(self, structure: str = "per_stage", **parameters) -> None:
        super().__init__("xgboost", structure, **parameters)

    def type_scores(self, x, stage):
        return self.probabilities(x, stage)[:, : len(REAL_CLASSES)]

    def confidence(self, x, stage, predicted):
        probabilities = self.probabilities(x, stage)
        return probabilities[np.arange(len(x)), predicted] if len(x) else np.empty(0)

    def source(self, predicted):
        return np.full(len(predicted), "shap")


class FilteredApproach(_Boosted):
    """O XGBoost decide so entre alerta real e variacao normal; o tipo vem da regra."""

    binary = True

    def __init__(self, structure: str = "per_stage", **parameters) -> None:
        super().__init__("rules_filtered", structure, **parameters)

    def type_scores(self, x, stage):
        return rule_strengths(x)

    def confidence(self, x, stage, predicted):
        normal = self.normal_probability(x, stage)
        return np.where(predicted == NORMAL_INDEX, normal, np.nan)

    def source(self, predicted):
        return np.where(predicted == NORMAL_INDEX, "shap", "rules")


def shap_values(approach: _Boosted, x: np.ndarray, stage: str, predicted: np.ndarray) -> np.ndarray:
    """Valores SHAP exatos (pred_contribs) para a classe escolhida, na margem do modelo.

    Linhas x (variaveis + valor base). A soma da linha e a margem da classe; com o momento como variavel, a
    coluna do momento entra na soma, e e descartada so na explicacao.
    """
    model, _ = approach.model_for(stage)
    matrix = xgboost.DMatrix(approach.inputs(x, stage), missing=np.nan)
    contributions = model.get_booster().predict(matrix, pred_contribs=True)
    if approach.binary:
        # Uma unica margem, a de "variacao normal".
        return contributions
    return contributions[np.arange(len(x)), predicted]


def margins(approach: _Boosted, x: np.ndarray, stage: str) -> np.ndarray:
    model, _ = approach.model_for(stage)
    matrix = xgboost.DMatrix(approach.inputs(x, stage), missing=np.nan)
    return model.get_booster().predict(matrix, output_margin=True)


def _with_stage(x: np.ndarray, stage: str) -> np.ndarray:
    return np.column_stack([x, np.full(len(x), float(stage == "final"))])


def _plain(value):
    if isinstance(value, tuple):
        return [float(item) for item in value]
    return float(value) if np.isfinite(value) else None


def macro_f1(y: np.ndarray, predicted: np.ndarray) -> float:
    return float(np.mean(per_class_f1(y, predicted)))


def per_class_f1(y: np.ndarray, predicted: np.ndarray) -> list[float]:
    scores = []
    for index in range(len(CLASSES)):
        hits = np.sum((y == index) & (predicted == index))
        total = np.sum(y == index) + np.sum(predicted == index)
        scores.append(2 * hits / total if total else 0.0)
    return scores


@dataclass(frozen=True)
class Selection:
    approaches: dict[str, Approach]
    selected: str
    trials: list[dict]
    validation: dict[str, dict[str, float]]  # abordagem -> momento -> F1 macro


def train_approaches(
    train: dict[str, Examples], validation: dict[str, Examples], grid: tuple[dict, ...] = XGB_GRID
) -> Selection:
    """Ajuste no treino; cortes, hiperparametros, estrutura e abordagem pela validacao."""
    trials = []

    def score(approach: Approach) -> float:
        approach.calibrate(validation)
        values = {
            stage: macro_f1(validation[stage].y, approach.predict(validation[stage].x, stage))
            for stage in STAGES
        }
        approach.validation = values
        trials.append({**approach.describe(), "validation_macro_f1": values})
        return float(np.mean(list(values.values())))

    chosen: dict[str, Approach] = {}
    results: dict[str, float] = {}
    rules = RulesApproach()
    results["rules"] = score(rules)
    chosen["rules"] = rules
    for create in (FilteredApproach, XgboostApproach):
        best, best_value = None, -1.0
        for structure, parameters in product(STRUCTURES, grid):
            approach = create(structure, **parameters).fit(train)
            value = score(approach)
            if value > best_value:
                best, best_value = approach, value
        chosen[best.name], results[best.name] = best, best_value
    top = max(results.values())
    selected = next(name for name in APPROACHES if top - results[name] < F1_MARGIN or results[name] == top)
    return Selection(chosen, selected, trials, {name: a.validation for name, a in chosen.items()})
