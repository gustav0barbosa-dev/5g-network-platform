"""Risco operacional: politica explicita, nao um modelo.

Pesos, divisores e faixas sao decisao de projeto e ficam so aqui. O backend tem uma copia da mesma politica,
porque os dois projetos nao compartilham codigo; docs/ml/risk_policy_examples.json e testado pelos dois lados.
"""

from dataclasses import dataclass

import numpy as np

from network_analytics.alerts import AlertCase, Scored
from network_analytics.dataset import INDICATORS, MINUTE

POLICY = {
    "version": "risk-v1",
    "weights": {
        "deviation": 0.35,
        "affected_indicators": 0.15,
        "persistence": 0.20,
        "user_impact": 0.20,
        "spread": 0.10,
    },
    "deviation_divisor": 10.0,  # z-score sazonal limitado a 10
    "affected_minimum_deviation": 3.0,
    "persistence_minutes": 240.0,
    "outage_minimum_score": 50.0,
    # Limite inferior de cada faixa, da mais alta para a mais baixa.
    "bands": [["CRITICAL", 75.0], ["HIGH", 50.0], ["MEDIUM", 25.0], ["LOW", 0.0]],
}
COMPONENTS = tuple(POLICY["weights"])
# +1: desfavoravel acima do esperado; -1: desfavoravel abaixo.
UNFAVORABLE = np.array(
    [
        {"latency_ms": 1, "packet_loss": 1, "prb_utilization": 1, "active_connections": 1}.get(name, -1)
        for name in INDICATORS
    ]
)
CONNECTIONS = INDICATORS.index("active_connections")


def risk_score(components: dict[str, float | None], *, outage: bool = False) -> float:
    """0 a 100. Componente nulo sai da conta e os pesos restantes sao redistribuidos na proporcao."""
    weights = POLICY["weights"]
    known = {name: value for name, value in components.items() if value is not None}
    total = sum(weights[name] for name in known)
    score = 100 * sum(weights[name] * value for name, value in known.items()) / total
    if outage:
        score = max(score, POLICY["outage_minimum_score"])
    return round(score, 2)


def severity(score: float) -> str:
    return next(name for name, lower in POLICY["bands"] if score >= lower)


@dataclass(frozen=True)
class Assessment:
    stage: str
    time: int
    components: dict[str, float | None]
    score: float
    severity: str


def unfavorable(deviation: np.ndarray) -> np.ndarray:
    """Parte desfavoravel do desvio, em modulo. Desvio favoravel conta zero; desconhecido fica NaN."""
    return np.maximum(deviation * UNFAVORABLE, 0)


def assess(scored: Scored, case: AlertCase, stage: str, cases: list[AlertCase]) -> Assessment:
    """Risco de um alerta em um momento, com dados somente ate aquele instante."""
    moment = case.moments[stage]
    if case.is_outage:
        deviation = affected = 1.0
        groups = scored.metrics.hour_group[moment.rows]
    else:
        bad = unfavorable(scored.data.smooth[moment.rows])
        known = ~np.isnan(bad)
        deviation = float(np.where(known, bad, 0).sum() / known.sum()) if known.any() else 0.0
        per_indicator = np.divide(
            np.where(known, bad, 0).sum(axis=0),
            known.sum(axis=0),
            out=np.zeros(bad.shape[1]),
            where=known.any(axis=0),
        )
        affected = float((per_indicator >= POLICY["affected_minimum_deviation"]).sum() / len(INDICATORS))
        deviation = min(1.0, deviation / POLICY["deviation_divisor"])
        groups = scored.data.metrics.hour_group[moment.rows]
    components = {
        "deviation": round(deviation, 4),
        "affected_indicators": round(affected, 4),
        "persistence": round(
            min(1.0, (moment.time - case.start) / MINUTE / POLICY["persistence_minutes"]), 4
        ),
        "user_impact": round(_user_impact(scored, case.cell, int(groups[-1])), 4),
        "spread": _spread(scored, case, moment.time, cases),
    }
    score = risk_score(components, outage=case.is_outage)
    return Assessment(stage, moment.time, components, score, severity(score))


def _user_impact(scored: Scored, cell: int, group: int) -> float:
    """Conexoes esperadas para a celula e a hora, sobre a maior conexao esperada dela na semana."""
    reference = scored.reference
    position = reference.cells.index(scored.metrics.manifest.cells[cell])
    expected = reference.median[position, :, CONNECTIONS]
    peak = np.nanmax(expected)
    return float(np.clip(expected[group] / peak, 0, 1)) if peak > 0 else 0.0


def _spread(scored: Scored, case: AlertCase, instant: int, cases: list[AlertCase]) -> float | None:
    """Outras celulas da mesma regiao com alerta ja confirmado e ainda aberto, sobre o total de outras."""
    others = len(scored.metrics.manifest.cells) - 1  # o simulador grava uma unica regiao por dataset
    if others == 0:
        return None
    busy = {other.cell for other in cases if other.cell != case.cell and other.open_at(instant)}
    return round(len(busy) / others, 4)
