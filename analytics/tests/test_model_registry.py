"""Registro do artefato na API e troca da versao ativa no detector continuo, sem reiniciar."""

import hashlib
import json
import logging
import shutil
from dataclasses import replace

import httpx
import numpy as np
import pytest
from test_operational import trained  # noqa: F401
from test_streaming import PARTITIONS, TOLERANCE, Feed, events, network  # noqa: F401

from network_analytics import cli, live
from network_analytics.artifact import METADATA
from network_analytics.errors import AnalyticsError
from network_analytics.live import STATE_FORMAT, ActiveModel, Artifacts, Router
from network_analytics.operational import (
    dataset_sha256,
    load_operational,
    model_version,
    registration_document,
)

API = "http://api/api/v1"


@pytest.fixture(scope="module")
def two_artifacts(trained, tmp_path_factory):  # noqa: F811
    """O artefato do treino e uma copia com outro SHA-256: mesmo modelo, outra versao para o registro."""
    _, _, output = trained
    root = tmp_path_factory.mktemp("artifacts")
    first, second = root / "v1", root / "v2"
    shutil.copytree(output, first)
    shutil.copytree(output, second)
    metadata = json.loads((second / METADATA).read_text(encoding="utf-8"))
    (second / METADATA).write_text(json.dumps(metadata, indent=1), encoding="utf-8")
    shutil.copytree(output / "detector", root / "so-deteccao")  # nao e operacional: ignorado
    return root, load_operational(first), load_operational(second)


class Registry:
    """A API do registro, com a versao ativa que o teste escolhe."""

    def __init__(self, active: dict | None = None) -> None:
        self.active, self.requests = active, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append((request.method, request.url.path, request.content))
        if request.url.path.endswith("/model-versions/active"):
            if self.active is None:
                return httpx.Response(404, json={"error": {"message": "nenhuma", "details": []}})
            return httpx.Response(200, json=self.active)
        if request.url.path.endswith("/promote"):
            return httpx.Response(200, json={"events": [{"details": {"replaced": "anterior"}}]})
        if request.url.path.endswith("/model-versions"):
            return httpx.Response(201, json={"id": "nova"})
        return httpx.Response(500)

    def client(self) -> httpx.Client:
        return httpx.Client(base_url=API, transport=httpx.MockTransport(self))


def test_registration_links_dataset_validation_and_policy(trained):  # noqa: F811
    folder, _, output = trained
    operational = load_operational(output)
    document = registration_document(operational)
    assert {key: document[key] for key in model_version(operational)} == model_version(operational)
    listing = "".join(
        f"{digest}  {name}\n" for name, digest in sorted(operational.metadata["training"]["sha256"].items())
    )
    assert document["training_dataset_sha256"] == hashlib.sha256(listing.encode()).hexdigest()
    assert document["training_simulation_run_id"] == operational.metadata["training"]["simulation_run_id"]
    assert document["risk_policy_version"] == "risk-v1"
    validation = document["validation"]
    assert validation["detector"]["name"] == operational.detector.selected.name
    assert 0 <= validation["detector"]["f1"] <= 1
    assert validation["classifier"]["macro_f1"].keys() == {"confirmation", "final"}
    assert validation["periods"]["train"][1] == validation["periods"]["validation"][0]
    json.dumps(document, allow_nan=False)  # o backend recusa NaN


def test_dataset_hash_ignores_order_and_sees_any_change():
    hashes = {"b.parquet": "2" * 64, "a.parquet": "1" * 64}
    assert dataset_sha256(hashes) == dataset_sha256(dict(reversed(hashes.items())))
    assert dataset_sha256(hashes) != dataset_sha256(hashes | {"a.parquet": "3" * 64})


def test_registration_refuses_artifact_of_another_risk_policy(two_artifacts):
    _, operational, _ = two_artifacts
    metadata = json.loads(json.dumps(operational.metadata))
    metadata["risk_policy"]["version"] = "risk-v0"
    with pytest.raises(AnalyticsError, match="política de risco risk-v0"):
        registration_document(replace(operational, metadata=metadata))


def test_register_command_registers_and_promotes(two_artifacts, monkeypatch, capsys):
    root, operational, _ = two_artifacts
    registry = Registry()
    monkeypatch.setattr(cli, "_client", lambda _: registry.client())
    arguments = ["register", "--artifact", str(root / "v1"), "--api-url", API]
    assert cli.main([*arguments, "--promote", "--note", "melhor F1"]) == 0
    (_, path, body), (_, promote, note) = registry.requests
    assert path == "/api/v1/model-versions" and json.loads(body)["artifact_sha256"] == operational.sha256
    assert promote == "/api/v1/model-versions/nova/promote" and json.loads(note) == {"note": "melhor F1"}
    assert "Promovida a ativa, no lugar de anterior" in capsys.readouterr().out
    assert cli.main([*arguments, "--note", "sem promover"]) == 1


def test_artifacts_are_found_by_sha256(two_artifacts, tmp_path):
    root, first, second = two_artifacts
    artifacts = Artifacts(first, [root, tmp_path / "nao-existe"])
    assert artifacts(first.sha256) is first
    assert artifacts(second.sha256).sha256 == second.sha256
    assert artifacts("f" * 64) is None
    # Uma pasta copiada com o processo rodando aparece na procura seguinte.
    late = tmp_path / "late"
    shutil.copytree(root / "v2", late)
    (late / METADATA).write_text(json.dumps(second.metadata, indent=3), encoding="utf-8")
    sha = hashlib.sha256((late / METADATA).read_bytes()).hexdigest()
    assert Artifacts(first, [tmp_path])(sha).sha256 == sha


def run_ids(metrics, count: int):
    """Manifestos da mesma rede com ids diferentes: cada um e uma simulacao nova."""
    return [
        replace(metrics.manifest, simulation_run_id=f"00000000-0000-0000-0000-00000000000{n}")
        for n in range(count)
    ]


def test_new_model_applies_only_to_simulations_that_start_after_the_swap(network, two_artifacts, tmp_path):  # noqa: F811
    _, metrics, _ = network
    _, first, second = two_artifacts
    before, after = run_ids(metrics, 2)
    started = []
    manifests = {item.simulation_run_id: item for item in (before, after)}
    artifacts = Artifacts(first, [two_artifacts[0]])
    router = Router(
        first,
        TOLERANCE,
        manifests.get,
        lambda m, o: started.append((m.simulation_run_id, o.sha256)),
        artifacts,
    )
    router.partitions = set(range(PARTITIONS))
    items = events(metrics)[:200]
    for partition, item in items[:100]:
        router._run(before.simulation_run_id).add(partition, item)
    router.use(second)
    for partition, item in items[100:]:
        router._run(before.simulation_run_id).add(partition, item)
        router._run(after.simulation_run_id).add(partition, item)
    assert started == [(before.simulation_run_id, first.sha256), (after.simulation_run_id, second.sha256)]
    assert router.runs[before.simulation_run_id].header["model_version"]["artifact_sha256"] == first.sha256
    assert router.runs[after.simulation_run_id].header["model_version"]["artifact_sha256"] == second.sha256

    # Reiniciar devolve a cada simulacao o artefato dela, qualquer que seja o atual.
    path = tmp_path / "state.npz"
    router.save(path)
    restored = Router(first, TOLERANCE, manifests.get, artifacts=artifacts)
    assert restored.load(path)
    assert {run_id: run.operational.sha256 for run_id, run in restored.runs.items()} == {
        before.simulation_run_id: first.sha256,
        after.simulation_run_id: second.sha256,
    }
    # Sem o artefato de uma simulacao em andamento, o estado e descartado e o topico relido.
    alone = Router(first, TOLERANCE, manifests.get)
    assert not alone.load(path) and not alone.runs and not alone.offsets


def test_state_of_the_previous_format_is_still_read(network, tmp_path):  # noqa: F811
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    feed.send(events(metrics)[:100])
    path = tmp_path / "state.npz"
    feed.router.save(path)
    with np.load(path) as file:
        content = {name: file[name] for name in file.files}
    meta = json.loads(str(content["meta"]))
    assert meta["format"] == STATE_FORMAT
    meta["format"] = 1
    for run in meta["runs"]:
        del run["artifact_sha256"]
    content["meta"] = np.array(json.dumps(meta))
    with path.open("wb") as file:
        np.savez(file, **content)
    restored = feed.make()
    assert restored.load(path) and set(restored.runs) == {metrics.manifest.simulation_run_id}


def entry(operational) -> dict:
    return {"version": "1.1.0", "artifact_sha256": operational.sha256}


def test_active_model_is_followed_without_restart(two_artifacts, monkeypatch, caplog):
    root, first, second = two_artifacts
    clock = [0.0]
    monkeypatch.setattr(live.time, "monotonic", lambda: clock[0])
    registry = Registry()
    router = Router(first, TOLERANCE, lambda _: None)
    model = ActiveModel(router, Artifacts(first, [root]), registry.client(), 30)

    model.check()  # nenhuma versao ativa: segue o artefato de partida
    assert router.operational is first and len(registry.requests) == 1
    registry.active = entry(second)
    model.check()  # antes do intervalo: nem consulta
    assert len(registry.requests) == 1
    clock[0] += 30
    with caplog.at_level(logging.INFO, logger="network_analytics.stream"):
        model.check()
    assert router.operational.sha256 == second.sha256
    assert "Modelo trocado" in caplog.text

    # Versao ativa que nao esta nas pastas: avisa uma vez e segue com a atual.
    registry.active = entry(replace(first, sha256="e" * 64))
    caplog.clear()
    for _ in range(3):
        clock[0] += 30
        with caplog.at_level(logging.ERROR, logger="network_analytics.stream"):
            model.check()
    assert router.operational.sha256 == second.sha256
    assert caplog.text.count("não usada") == 1


def test_active_model_with_the_api_down_keeps_the_current(two_artifacts, caplog):
    root, first, _ = two_artifacts
    router = Router(first, TOLERANCE, lambda _: None)
    down = httpx.Client(base_url="http://127.0.0.1:9/api/v1", timeout=2)
    with caplog.at_level(logging.WARNING, logger="network_analytics.stream"):
        ActiveModel(router, Artifacts(first, [root]), down, 30).check()
    assert router.operational is first and "não consultada" in caplog.text
    ActiveModel(router, Artifacts(first, [root]), down, 0).check()  # desligado: nem tenta


def test_inference_latency_is_measured_per_artifact_and_sent_in_windows(network, two_artifacts, caplog):  # noqa: F811
    _, metrics, _ = network
    _, first, second = two_artifacts
    before, after = run_ids(metrics, 2)
    manifests = {item.simulation_run_id: item for item in (before, after)}
    router = Router(first, TOLERANCE, manifests.get, artifacts=Artifacts(first, [two_artifacts[0]]))
    router.partitions = set(range(PARTITIONS))
    items = events(metrics)
    for partition, item in items[:400]:
        router._run(before.simulation_run_id).add(partition, item)
    router.use(second)
    for partition, item in items[:400]:
        router._run(after.simulation_run_id).add(partition, item)
    router.advance(caught_up=True)
    assert {operational.sha256 for operational, _, _ in router.timings} == {first.sha256, second.sha256}
    assert all(seconds >= 0 and measurements > 0 for _, seconds, measurements in router.timings)

    sent = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(201 if len(sent) == 1 else 503, json={})

    with httpx.Client(base_url=API, transport=httpx.MockTransport(handler)) as client:
        stats = live.InferenceStats(client, seconds=3600)
        stats.add(router.timings)
        stats.flush()
        assert sent == []  # a janela ainda nao fechou
        with caplog.at_level(logging.WARNING, logger="network_analytics.live"):
            stats.flush(force=True)
        assert "não enviada" in caplog.text  # a segunda falhou; o detector segue
        stats.flush(force=True)
    assert len(sent) == 2
    by_sha = {document["model_version"]["artifact_sha256"]: document for document in sent}
    assert set(by_sha) == {first.sha256, second.sha256}
    for operational in (first, second):
        document = by_sha[operational.sha256]
        mine = [(s, m) for o, s, m in router.timings if o.sha256 == operational.sha256]
        assert document["model_version"] == model_version(operational)
        assert document["inferences"] == len(mine)
        assert document["measurements"] == sum(m for _, m in mine)
        assert document["max_seconds"] >= document["p95_seconds"] > 0
        assert document["total_seconds"] == pytest.approx(sum(s for s, _ in mine))
        assert document["window_start"] < document["window_end"]
