import json
import re
import uuid

import httpx
import pytest
from conftest import build

from network_simulator import dataset as dataset_module
from network_simulator.cli import main
from network_simulator.dataset import write_dataset
from network_simulator.errors import SimulatorError
from network_simulator.publisher import load_dataset, publish

BASE_URL = "http://api.test/api/v1"


class FakeApi:
    """Reproduz o que o publish usa da API; o comportamento real e coberto pelo job docker da CI."""

    def __init__(self, cells: tuple[str, ...] = ()) -> None:
        self.cells = [{"cell_code": code, "max_capacity": 1} for code in cells]
        self.regions: list[dict] = []
        self.simulations: dict[str, dict] = {}
        self.files: list[str] = []
        self.calls: list[str] = []
        self.fail_on: dict[str, httpx.Response | Exception] = {}
        self.rejected = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api/v1")
        call = f"{request.method} {path}"
        self.calls.append(call)
        if failure := self.fail_on.get(call):
            if isinstance(failure, Exception):
                raise failure
            return failure
        if call == "GET /cells":
            offset, limit = (int(request.url.params[name]) for name in ("offset", "limit"))
            return httpx.Response(200, json=self.cells[offset : offset + limit])
        if call == "GET /regions":
            return httpx.Response(200, json=self.regions)
        if request.method == "GET" and path.endswith("/rejections"):
            reason = {"row_number": 3, "field": "rsrp", "code": "validation_error", "message": "muito alto"}
            return httpx.Response(200, json=[reason] * int(request.url.params["limit"]))
        if call == "POST /ingestions":
            return self._ingest(request.read())
        body = json.loads(request.read())
        if call == "POST /regions":
            self.regions.append({**body, "id": str(uuid.uuid4())})
            return httpx.Response(201, json=self.regions[-1])
        if call == "POST /cells":
            self.cells.append(body)
            return httpx.Response(201, json=body)
        assert call == "POST /simulations"
        status = 200 if body["id"] in self.simulations else 201
        self.simulations[body["id"]] = body
        return httpx.Response(status, json=body)

    def _ingest(self, content: bytes) -> httpx.Response:
        name = re.search(rb'filename="([^"]+)"', content)[1].decode()
        known = name in self.files
        self.files.append(name)
        counts = {"accepted": 0 if known else 10, "duplicated": 10 if known else 0, "rejected": self.rejected}
        return httpx.Response(201, json={"id": str(uuid.uuid4()), **counts})

    @property
    def writes(self) -> list[str]:
        return [call for call in self.calls if call.startswith("POST")]


@pytest.fixture
def stored(raw, tmp_path, monkeypatch):
    """Dataset gravado em dois arquivos, com um evento."""
    monkeypatch.setattr(dataset_module, "MAX_ROWS_PER_FILE", 600)
    event = {
        "cell_code": "CELL-001",
        "event_type": "outage",
        "severity": 0.5,
        "started_at": "2026-01-05T12:00:00Z",
        "ended_at": "2026-01-05T13:00:00Z",
    }
    write_dataset(build(raw, events={"explicit": [event]}), tmp_path / "dataset")
    return load_dataset(tmp_path / "dataset")


def send(stored, api: FakeApi, **options) -> tuple[dict, list[str]]:
    lines: list[str] = []
    with httpx.Client(base_url=BASE_URL, transport=httpx.MockTransport(api)) as client:
        return publish(stored, client, report=lines.append, **options), lines


def test_sends_cells_then_simulation_then_files(stored):
    api = FakeApi()
    totals, lines = send(stored, api, create_cells=True)
    assert api.writes == [
        "POST /regions",
        "POST /cells",
        "POST /cells",
        "POST /simulations",
        "POST /ingestions",
        "POST /ingestions",
    ]
    assert api.files == ["metrics-0001.parquet", "metrics-0002.parquet"]
    assert totals == {"accepted": 20, "duplicated": 0, "rejected": 0}
    assert "metrics-0001.parquet: accepted=10, duplicated=0, rejected=0" in lines
    assert lines[-1] == "Total: accepted=20, duplicated=0, rejected=0"


def test_request_bodies(stored):
    api = FakeApi()
    send(stored, api, create_cells=True)
    assert set(api.cells[0]) == {
        "cell_code",
        "region_id",
        "technology",
        "band",
        "status",
        "latitude",
        "longitude",
        "max_capacity",
    }
    [simulation] = api.simulations.values()
    assert set(simulation) == {"id", "scenario", "parameters", "started_at", "finished_at", "events"}
    assert simulation["parameters"]["config"]["seed"] == 7
    assert simulation["started_at"] == "2026-01-05T03:00:00Z"
    assert set(simulation["events"][0]) == {
        "id",
        "cell_code",
        "event_type",
        "severity",
        "started_at",
        "ended_at",
    }


def test_missing_cells_without_the_option_send_nothing(stored):
    api = FakeApi(cells=("CELL-001",))
    with pytest.raises(SimulatorError, match="CELL-002") as error:
        send(stored, api)
    assert "CELL-001" not in str(error.value)
    assert api.writes == []


def test_only_missing_cells_are_created(stored):
    api = FakeApi(cells=("CELL-001",))
    api.regions.append({"id": "existente", "name": "Teste", "state": "SP"})
    send(stored, api, create_cells=True)
    assert api.writes[:2] == ["POST /cells", "POST /simulations"]
    assert api.cells[0] == {"cell_code": "CELL-001", "max_capacity": 1}
    assert (api.cells[1]["cell_code"], api.cells[1]["region_id"]) == ("CELL-002", "existente")


def test_existing_cells_beyond_the_first_page_are_found(stored):
    api = FakeApi(cells=(*(f"A-{number}" for number in range(700)), "CELL-001", "CELL-002"))
    send(stored, api)
    assert api.calls[:2] == ["GET /cells", "GET /cells"]
    assert "POST /cells" not in api.calls


def test_publishing_twice_does_not_duplicate(stored):
    api = FakeApi()
    send(stored, api, create_cells=True)
    totals, lines = send(stored, api)
    assert totals == {"accepted": 0, "duplicated": 20, "rejected": 0}
    assert any("já estava registrada" in line for line in lines)


def test_interrupted_upload_is_completed_by_running_again(stored):
    api = FakeApi()
    original = api._ingest

    def interrupted(content: bytes) -> httpx.Response:
        if api.files:
            raise httpx.ReadError("conexão perdida")
        return original(content)

    api._ingest = interrupted
    with pytest.raises(SimulatorError, match="conexão perdida"):
        send(stored, api, create_cells=True)
    api._ingest = original
    totals, _ = send(stored, api, create_cells=True)
    assert totals == {"accepted": 10, "duplicated": 10, "rejected": 0}


def test_rejected_rows_are_an_error_with_reasons(stored):
    api = FakeApi()
    api.rejected = 4
    with pytest.raises(SimulatorError, match="4 linhas rejeitadas") as error:
        send(stored, api, create_cells=True)
    assert "linha 3, rsrp: muito alto" in str(error.value)


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        (httpx.ConnectError("recusada"), "Não foi possível acessar a API"),
        (httpx.ReadTimeout("tempo"), "não respondeu a tempo"),
        (httpx.Response(500, text="<html>"), "500"),
        (httpx.Response(200, text="<html>"), "Resposta inesperada"),
        (httpx.Response(200, json={"detail": "outro serviço"}), "inesperad"),
        (httpx.Response(404, json={"error": {"message": "Not Found", "details": []}}), "Not Found"),
        (
            httpx.Response(
                422,
                json={"error": {"message": "Inválido", "details": [{"field": "body.x", "message": "ruim"}]}},
            ),
            "Inválido; body.x: ruim",
        ),
    ],
)
def test_api_failures_have_a_clear_message(stored, failure, message):
    api = FakeApi()
    api.fail_on["GET /cells"] = failure
    with pytest.raises(SimulatorError, match=message):
        send(stored, api)


@pytest.mark.parametrize("name", ["manifest.json", "events.json", "metrics-0002.parquet"])
def test_incomplete_dataset_is_not_published(stored, tmp_path, name):
    (tmp_path / "dataset" / name).unlink()
    with pytest.raises(SimulatorError, match=name.replace(".", r"\.")):
        load_dataset(tmp_path / "dataset")


@pytest.mark.parametrize("url", ["http://127.0.0.1:1/api/v1", "nada", "http://[", "ftp://x"])
def test_command_fails_without_stack_trace(stored, tmp_path, capsys, url):
    command = ["publish", str(tmp_path / "dataset"), "--api-url", url, "--timeout", "2"]
    assert main(command) == 1
    error = capsys.readouterr().err
    assert error.startswith("Erro: ")
    assert "Traceback" not in error
