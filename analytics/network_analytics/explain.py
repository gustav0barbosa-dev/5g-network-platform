"""Explicacoes em dois niveis e uma frase em portugues montada por modelo de texto, sem LLM."""

import numpy as np

from network_analytics.alerts import NORMAL, VARIABLES, AlertCase, Scored
from network_analytics.classifier import MINUTES, rule_strengths
from network_analytics.dataset import INDICATORS, OUTAGE
from network_analytics.risk import UNFAVORABLE

TOP = 3
LABELS = {
    "rsrp": ("RSRP", "dBm"),
    "sinr": ("SINR", "dB"),
    "throughput_dl": ("Throughput de descida", "Mbps"),
    "throughput_ul": ("Throughput de subida", "Mbps"),
    "latency_ms": ("Latência", "ms"),
    "packet_loss": ("Perda de pacotes", "%"),
    "prb_utilization": ("Ocupação de PRB", "%"),
    "active_connections": ("Conexões ativas", ""),
    "handover_success_rate": ("Sucesso de handover", "%"),
}
VARIABLE_LABELS = {
    **{f"deviation_{name}": f"desvio de {label.lower()}" for name, (label, _) in LABELS.items()},
    "max_score": "pontuação máxima do detector",
    "detections": "medições detectadas",
    "minutes": "minutos desde o início",
}
CLASS_TEXT = {
    "congestion": "congestionamento",
    "interference": "interferência",
    "backhaul_degradation": "degradação de backhaul",
    NORMAL: "variação normal, sem padrão de degradação",
    OUTAGE: "queda da célula",
}
# Desvios que sustentam cada tipo na regra.
RULE_INDICATORS = {
    "congestion": ("prb_utilization", "active_connections"),
    "interference": ("sinr", "handover_success_rate"),
    "backhaul_degradation": ("latency_ms", "prb_utilization"),
}
PRB = INDICATORS.index("prb_utilization")


def detection_factors(scored: Scored, rows: np.ndarray) -> list[dict]:
    """Os 3 indicadores de maior desvio sazonal medio, com observado, esperado e o sentido do desvio."""
    data = scored.data
    factors = []
    for position, name in enumerate(INDICATORS):
        observed, deviation = data.metrics.values[rows, position], data.smooth[rows, position]
        known = rows[~np.isnan(observed) & ~np.isnan(deviation)]
        if not known.size:
            continue
        mean = float(data.smooth[known, position].mean())
        factors.append(
            {
                "indicator": name,
                "deviation": round(mean, 2),
                "observed": round(float(data.metrics.values[known, position].mean()), 3),
                "expected": round(float(data.expected[known, position].mean()), 3),
                "unfavorable": bool(mean * UNFAVORABLE[position] > 0),
            }
        )
    return sorted(factors, key=lambda item: -abs(item["deviation"]))[:TOP]


def rule_factors(x: np.ndarray, classification: str, cut) -> list[dict]:
    """Os desvios que satisfizeram a regra; para variacao normal, o motivo do descarte."""
    if classification == NORMAL:
        strength = float(rule_strengths(x[None])[0].max())
        minimum, minutes = cut if isinstance(cut, tuple | list) else (None, None)
        factors = [{"variable": "rule_strength", "value": round(strength, 2), "minimum": minimum}]
        factors.append({"variable": "minutes", "value": round(float(x[MINUTES]), 1), "minimum": minutes})
        return factors
    return [
        {"variable": f"deviation_{name}", "value": _round(x[INDICATORS.index(name)])}
        for name in RULE_INDICATORS[classification]
    ]


def shap_factors(contributions: np.ndarray, x: np.ndarray) -> list[dict]:
    """Os 3 maiores valores SHAP a favor da classe escolhida, sem a coluna do momento."""
    values = contributions[: len(VARIABLES)]
    order = np.argsort(-values, kind="stable")[:TOP]
    return [
        {"variable": VARIABLES[i], "shap": round(float(values[i]), 4), "value": _round(x[i])} for i in order
    ]


def summary(factors: list[dict], classification: str | None) -> str:
    """Ex.: Latência 25,9 ms, contra 11,7 ms esperados para a célula neste horário, com ocupação normal:
    compatível com degradação de backhaul."""
    if not factors:
        return f"Sem indicadores para comparar: {CLASS_TEXT.get(classification, 'alerta')}."
    first = factors[0]
    label, unit = LABELS[first["indicator"]]
    observed, expected = _number(first["observed"]), _number(first["expected"])
    text = f"{label} {observed}{_unit(unit)}, contra {expected}{_unit(unit)} esperados"
    text += " para a célula neste horário"
    if classification == "backhaul_degradation" and not any(
        item["indicator"] == "prb_utilization" and item["deviation"] >= 2 for item in factors
    ):
        text += ", com ocupação normal"
    elif len(factors) > 1:
        second = factors[1]
        label2, unit2 = LABELS[second["indicator"]]
        text += f", e {label2.lower()} {_number(second['observed'])}{_unit(unit2)}"
        text += f" contra {_number(second['expected'])}{_unit(unit2)}"
    if classification is None:
        return text + "."
    return f"{text}: compatível com {CLASS_TEXT[classification]}."


def outage_summary(case: AlertCase, rows: int) -> str:
    return f"Célula sem disponibilidade em {rows} medições seguidas: {CLASS_TEXT[OUTAGE]}."


def _number(value: float) -> str:
    text = f"{value:.1f}" if abs(value) < 1000 else f"{value:.0f}"
    return text.replace(".", ",")


def _unit(unit: str) -> str:
    return "" if not unit else ("%" if unit == "%" else f" {unit}")


def _round(value: float) -> float | None:
    return None if np.isnan(value) else round(float(value), 3)
