"""Envia um dataset gerado para a API: celulas, simulacao com o gabarito e, por fim, as metricas.

Todos os passos podem ser repetidos: os IDs sao deterministicos e a API ignora o que ja recebeu. Se o envio
for interrompido, basta rodar de novo.
"""

import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from network_simulator.dataset import EVENTS, MANIFEST
from network_simulator.errors import SimulatorError

PAGE_SIZE = 500
REJECTIONS_SHOWN = 5
COUNTERS = ("accepted", "duplicated", "rejected")


@dataclass(frozen=True)
class StoredDataset:
    manifest: dict[str, Any]
    events: list[dict[str, Any]]
    files: list[Path]


def load_dataset(folder: Path) -> StoredDataset:
    """Le e confere os arquivos antes de qualquer envio."""
    if not (folder / MANIFEST).is_file():
        raise SimulatorError(f"{folder} não tem um dataset completo: falta {MANIFEST}. Gere-o novamente")
    try:
        manifest, events = (
            json.loads((folder / name).read_text(encoding="utf-8")) for name in (MANIFEST, EVENTS)
        )
        files = [folder / item["name"] for item in manifest["files"]]
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise SimulatorError(f"Dataset ilegível em {folder}: {exc}") from exc
    if missing := [path.name for path in files if not path.is_file()]:
        raise SimulatorError(f"Arquivos ausentes em {folder}: {', '.join(missing)}. Gere o dataset novamente")
    return StoredDataset(manifest, events, files)


def publish(
    dataset: StoredDataset,
    client: httpx.Client,
    *,
    create_cells: bool = False,
    report: Callable[[str], None] = print,
) -> dict[str, int]:
    """O client precisa ter base_url apontando para /api/v1. Devolve os totais de linhas."""
    register(dataset, client, create_cells=create_cells, report=report)
    with _expected_format():
        return _send_files(_Api(client), dataset.files, report)


def register(
    dataset: StoredDataset,
    client: httpx.Client,
    *,
    create_cells: bool = False,
    report: Callable[[str], None] = print,
) -> None:
    """Celulas, simulacao e gabarito, sem as metricas. Tambem e o primeiro passo da transmissao."""
    api = _Api(client)
    manifest = dataset.manifest
    with _expected_format():
        _ensure_cells(api, manifest, create_cells, report)
        status, _ = api.request(
            "POST",
            "/simulations",
            json={
                "id": manifest["simulation_run_id"],
                "scenario": manifest["scenario"],
                "parameters": {key: manifest[key] for key in ("generator_version", "config")},
                "started_at": manifest["started_at"],
                "finished_at": manifest["finished_at"],
                "events": dataset.events,
            },
        )
        situation = "registrada" if status == 201 else "já estava registrada"
        report(f"Simulação {manifest['simulation_run_id']} {situation}, com {len(dataset.events)} eventos")


@contextmanager
def _expected_format() -> Iterator[None]:
    try:
        yield
    except (KeyError, TypeError) as exc:
        # JSON valido, mas sem os campos esperados: manifesto de outra versao ou endereco de outro servico.
        raise SimulatorError(
            f"Dados em formato inesperado no manifesto ou na resposta da API: {exc!r}"
        ) from exc


def _ensure_cells(
    api: "_Api", manifest: dict[str, Any], create_cells: bool, report: Callable[[str], None]
) -> None:
    existing = {cell["cell_code"] for cell in api.list_all("/cells")}
    missing = [cell for cell in manifest["cells"] if cell["cell_code"] not in existing]
    if not missing:
        return
    if not create_cells:
        codes = ", ".join(cell["cell_code"] for cell in missing)
        raise SimulatorError(f"Células não cadastradas: {codes}. Cadastre-as ou use --create-cells")

    region = manifest["region"]
    regions = api.request("GET", "/regions")[1]
    found = [item for item in regions if (item["name"], item["state"]) == (region["name"], region["state"])]
    region_id = (found[0] if found else api.request("POST", "/regions", json=region)[1])["id"]
    for cell in missing:
        body = {**cell, "region_id": region_id, "technology": "5G", "band": "n78", "status": "ONLINE"}
        api.request("POST", "/cells", json=body)
    report(f"{len(missing)} células criadas na região {region['name']}/{region['state']}")


def _send_files(api: "_Api", files: list[Path], report: Callable[[str], None]) -> dict[str, int]:
    totals = dict.fromkeys(COUNTERS, 0)
    for path in files:
        with path.open("rb") as file:
            batch = api.request("POST", "/ingestions", files={"file": (path.name, file)})[1]
        for name in COUNTERS:
            totals[name] += batch[name]
        report(f"{path.name}: {_format_counts(batch)}")
        if batch["rejected"]:
            # O problema tende a se repetir nos proximos arquivos: para aqui, com os motivos.
            params = {"limit": REJECTIONS_SHOWN}
            reasons = api.request("GET", f"/ingestions/{batch['id']}/rejections", params=params)[1]
            lines = [
                f"  linha {item['row_number']}, {item['field'] or item['code']}: {item['message']}"
                for item in reasons
            ]
            report(f"Total: {_format_counts(totals)}")
            raise SimulatorError(
                "\n".join(
                    [f"{batch['rejected']} linhas rejeitadas em {path.name}. Primeiros motivos:", *lines]
                )
            )
    report(f"Total: {_format_counts(totals)}")
    return totals


def _format_counts(counts: dict[str, int]) -> str:
    return ", ".join(f"{name}={counts[name]}" for name in COUNTERS)


class _Api:
    """Traduz qualquer falha de rede ou resposta de erro em uma mensagem para quem roda o comando."""

    def __init__(self, client: httpx.Client) -> None:
        self._client = client

    def request(self, method: str, path: str, **options: Any) -> tuple[int, Any]:
        where = f"{method} {path}"
        try:
            response = self._client.request(method, path, **options)
        except httpx.TimeoutException as exc:
            raise SimulatorError(
                f"A API não respondeu a tempo em {where}. Rode de novo para continuar, "
                "se preciso com um --timeout maior"
            ) from exc
        except (httpx.HTTPError, httpx.InvalidURL) as exc:
            raise SimulatorError(f"Não foi possível acessar a API em {self._client.base_url}: {exc}") from exc
        if not response.is_success:
            raise SimulatorError(
                f"A API respondeu {response.status_code} em {where}: {_error_text(response)}"
            )
        try:
            return response.status_code, response.json()
        except ValueError as exc:
            raise SimulatorError(f"Resposta inesperada em {where}: o endereço é mesmo o da API?") from exc

    def list_all(self, path: str) -> list[dict[str, Any]]:
        items: list[dict[str, Any]] = []
        while True:
            page = self.request("GET", path, params={"limit": PAGE_SIZE, "offset": len(items)})[1]
            items += page
            if len(page) < PAGE_SIZE:
                return items


def _error_text(response: httpx.Response) -> str:
    try:
        error = response.json()["error"]
        details = [f"{item['field']}: {item['message']}" for item in error["details"][:REJECTIONS_SHOWN]]
        return "; ".join([error["message"], *details])
    except (ValueError, KeyError, TypeError):
        return response.reason_phrase or "sem detalhes"
