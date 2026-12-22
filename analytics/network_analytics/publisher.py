"""Envia analysis.json e o registro de modelos para a API. Reenviar o mesmo conteudo e seguro."""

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


def register_model(document: dict[str, Any], client: httpx.Client) -> tuple[int, str]:
    """Registra o artefato como candidato. (201, id) se novo; (200, id) se ja estava registrado igual."""
    response = _request(client, "POST", "/model-versions", document)
    return response.status_code, response.json()["id"]


def promote_model(model_id: str, note: str | None, client: httpx.Client) -> dict[str, Any]:
    """Torna a versao ativa. O detector continuo passa a usa-la nas simulacoes que comecarem depois."""
    body = {"note": note} if note else {}
    return _request(client, "POST", f"/model-versions/{model_id}/promote", body).json()


def publish_inference(document: dict[str, Any], client: httpx.Client) -> int:
    """Uma janela de latencia de inferencia do detector. O id e da janela: reenviar nao duplica."""
    return _send(client, "POST", "/inference-stats", document)


def active_model(client: httpx.Client) -> dict[str, Any] | None:
    """A versao ativa, ou None se nenhuma foi promovida."""
    response = _request(client, "GET", "/model-versions/active", None, missing_ok=True)
    return None if response.status_code == 404 else response.json()


def _send(client: httpx.Client, method: str, path: str, document: dict[str, Any]) -> int:
    return _request(client, method, path, document).status_code


def get_json(client: httpx.Client, path: str, *, missing_ok: bool = False, **params: Any) -> Any:
    """Com missing_ok, None em vez de erro quando a API responde 404."""
    response = _request(client, "GET", path, None, params=params, missing_ok=missing_ok)
    return None if response.status_code == 404 else response.json()


def put_json(client: httpx.Client, path: str, document: Any) -> Any:
    return _request(client, "PUT", path, document).json()


def pages(client: httpx.Client, path: str, size: int = 500, **params: Any) -> list[Any]:
    """Todas as paginas de uma listagem com limit e offset."""
    items: list[Any] = []
    while True:
        page = get_json(client, path, **params, limit=size, offset=len(items))
        items += page
        if len(page) < size:
            return items


def _request(
    client: httpx.Client,
    method: str,
    path: str,
    document: Any,
    *,
    missing_ok: bool = False,
    params: dict[str, Any] | None = None,
) -> httpx.Response:
    where = f"{method} {path}"
    try:
        response = client.request(method, path, json=document, params=params)
    except httpx.TimeoutException as exc:
        raise AnalyticsError(
            f"A API não respondeu a tempo em {where}. Rode de novo: o reenvio não duplica nada, "
            "se preciso com um --timeout maior"
        ) from exc
    except (httpx.HTTPError, httpx.InvalidURL) as exc:
        raise AnalyticsError(f"Não foi possível acessar a API em {client.base_url}: {exc}") from exc
    if not response.is_success and not (missing_ok and response.status_code == 404):
        raise AnalyticsError(f"A API respondeu {response.status_code} em {where}: {_error_text(response)}")
    return response


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        details = [f"{item['field']}: {item['message']}" for item in error["details"][:DETAILS_SHOWN]]
        return "; ".join([error["message"], *details])
    except (ValueError, KeyError, TypeError):
        return response.reason_phrase or "sem detalhes"
