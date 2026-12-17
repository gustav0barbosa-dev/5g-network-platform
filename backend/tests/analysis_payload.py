"""analysis.json valido para os testes, com score calculado pela politica."""

import uuid
from datetime import UTC, datetime, timedelta

from app.modules.analyses import risk_policy

START = datetime(2026, 1, 5, tzinfo=UTC)
SHA = "a" * 64


def iso(moment: datetime) -> str:
    return moment.isoformat().replace("+00:00", "Z")


def assessment(stage, when, classification, components, *, outage=False, confidence=0.9):
    score = round(risk_policy.risk_score("risk-v1", components, outage=outage), 2)
    return {
        "stage": stage,
        "assessed_at": iso(when),
        "classification": classification,
        "confidence": None if outage else confidence,
        "score": score,
        "severity": risk_policy.severity("risk-v1", score).value,
        "components": components,
    }


def components(level: float, spread: float | None = 0.0) -> dict:
    """Componentes iguais; level 0,5 da score 50 sem spread nulo."""
    return {
        "deviation": level,
        "affected_indicators": level,
        "persistence": level,
        "user_impact": level,
        "spread": spread if spread is None else level,
    }


def anomaly(cell_code, start_minutes, end_minutes, confirmation, final=None, *, rule="lof", level=0.5):
    """confirmation e final: a classe de cada avaliacao; level controla o score."""
    started = START + timedelta(minutes=start_minutes)
    ended = START + timedelta(minutes=end_minutes)
    confirmed = started + timedelta(minutes=5)
    outage = rule == "outage"
    assessments = [assessment("confirmation", confirmed, confirmation, components(level), outage=outage)]
    if final:
        closes = ended + timedelta(minutes=10)
        assessments.append(assessment("final", closes, final, components(level), outage=outage))
    return {
        "id": str(uuid.uuid4()),
        "cell_code": cell_code,
        "rule": rule,
        "started_at": iso(started),
        "confirmed_at": iso(confirmed),
        "ended_at": iso(ended),
        "max_score": None if outage else 3.5,
        "assessments": assessments,
        "explanations": [
            {
                "method": "seasonal_deviation",
                "stage": "confirmation",
                "factors": [
                    {"indicator": "latency_ms", "deviation": 6.1, "observed": 25.9, "expected": 11.7}
                ],
                "summary": "Latência 25,9 ms, contra 11,7 ms esperados para a célula neste horário.",
            }
        ],
    }


def analysis(simulation_id: str, anomalies: list[dict], **changes) -> dict:
    return {
        "format": 1,
        "id": str(uuid.uuid4()),
        "model_version": {
            "name": "network-intelligence-operational",
            "version": "1.0.0",
            "artifact_sha256": SHA,
            "details": {"detector": "lof", "classifier": "xgboost"},
        },
        "simulation_run_id": simulation_id,
        "risk_policy_version": "risk-v1",
        "new_network": False,
        "started_at": iso(START),
        "ended_at": iso(START + timedelta(days=1)),
        "anomalies": anomalies,
        **changes,
    }


def simulation(cell_codes: list[str]) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "scenario": "teste",
        "parameters": {},
        "started_at": iso(START),
        "finished_at": iso(START + timedelta(days=1)),
        "events": [],
    }
