"""Envia analysis.json para a API. O id da analise e deterministico: reenviar o mesmo arquivo e seguro."""

import json
from pathlib import Path
from typing import Any

import httpx

from network_analytics.errors import AnalyticsError

ANALYSIS = "analysis.json"
DETAILS_SHOWN = 5


def load_analysis(folder: Path) -> dict[str, Any]:
    path = folder / ANALYSIS
    if not path.is_file():
        raise AnalyticsError(f"{folder}: falta {ANALYSIS}. Gere-o com o comando analyze")
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        content["id"], content["anomalies"]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AnalyticsError(f"{path}: arquivo ilegível ou em formato inesperado ({exc!r})") from exc
    return content


def publish(document: dict[str, Any], client: httpx.Client) -> int:
    """O client precisa ter base_url em /api/v1. Devolve o status: 201 (nova) ou 200 (ja existia)."""
    return _send(client, "POST", "/analyses", document)


def publish_reference(document: dict[str, Any], client: httpx.Client) -> int:
    """A referencia sazonal, de onde o painel tira a faixa esperada. Pode ser repetido."""
    return _send(client, "PUT", "/seasonal-references", document)


def _send(client: httpx.Client, method: str, path: str, document: dict[str, Any]) -> int:
    where = f"{method} {path}"
    try:
        response = client.request(method, path, json=document)
    except httpx.TimeoutException as exc:
        raise AnalyticsError(
            f"A API não respondeu a tempo em {where}. Rode de novo: o reenvio não duplica nada, "
            "se preciso com um --timeout maior"
        ) from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise AnalyticsError(f"Não foi possível acessar a API em {client.base_url}: {exc}") from exc
    if not response.is_success:
        raise AnalyticsError(f"A API respondeu {response.status_code} em {where}: {_error_text(response)}")
    return response.status_code


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        details = [f"{item['field']}: {item['message']}" for item in error["details"][:DETAILS_SHOWN]]
        return "; ".join([error["message"], *details])
    except (ValueError, KeyError, TypeError):
        return response.reason_phrase or "sem detalhes"
