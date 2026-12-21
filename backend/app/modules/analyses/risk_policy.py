"""Politica de risco operacional, copiada de analytics/network_analytics/risk.py.

Duplicada de proposito: backend e analytics nao compartilham codigo. docs/ml/risk_policy_examples.json e
testado pelos dois lados, e uma versao nova da politica entra aqui com outro nome, sem alterar as antigas.
"""

from collections.abc import Mapping

from app.modules.analyses.models import Severity

POLICIES = {
    "risk-v1": {
        "weights": {
            "deviation": 0.35,
            "affected_indicators": 0.15,
            "persistence": 0.20,
            "user_impact": 0.20,
            "spread": 0.10,
        },
        "outage_minimum_score": 50.0,
        "bands": (
            (Severity.CRITICAL, 75.0),
            (Severity.HIGH, 50.0),
            (Severity.MEDIUM, 25.0),
            (Severity.LOW, 0.0),
        ),
    }
}
TOLERANCE = 0.1
COMPONENTS = tuple(POLICIES["risk-v1"]["weights"])


def contributions(version: str, components: Mapping[str, float | None]) -> dict[str, float]:
    """Pontos de cada componente. A soma e o score, antes do minimo de outage."""
    weights = POLICIES[version]["weights"]
    total = sum(weights[name] for name, value in components.items() if value is not None)
    return {name: round(100 * weights[name] * (value or 0) / total, 2) for name, value in components.items()}


def risk_score(version: str, components: Mapping[str, float | None], *, outage: bool) -> float:
    """0 a 100. Componente nulo sai da conta e os pesos restantes sao redistribuidos na proporcao."""
    policy = POLICIES[version]
    weights = policy["weights"]
    known = {name: value for name, value in components.items() if value is not None}
    total = sum(weights[name] for name in known)
    score = 100 * sum(weights[name] * value for name, value in known.items()) / total
    return max(score, policy["outage_minimum_score"]) if outage else score


def severity(version: str, score: float) -> Severity:
    return next(name for name, lower in POLICIES[version]["bands"] if score >= lower)
