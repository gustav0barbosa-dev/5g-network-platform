import json
import uuid
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from test_operational import trained  # noqa: F401

from network_analytics import live
from network_analytics.dataset import INDICATORS, MINUTE, isoformat, load_metrics
from network_analytics.errors import AnalyticsError
from network_analytics.live import END_OF_STREAM, Router, manifest_from
from network_analytics.operational import analysis_document, load_operational
from network_analytics.streaming import FIELDS, LIMITS, Measurement, parse_event

SCHEMA = Path(__file__).parents[2] / "docs" / "data-dictionary" / "network-metric-event.schema.json"
PARTITIONS = 3
TOLERANCE = 30 * MINUTE  # dois intervalos do dataset de teste


@pytest.fixture(scope="module")
def network(trained):  # noqa: F811
    """Artefato, medicoes e a analise em lote, que e a resposta esperada."""
    folder, _, output = trained
    operational = load_operational(output)
    metrics = load_metrics(folder)
    batch = analysis_document(operational, folder, new_network=False)
    assert len(batch["anomalies"]) > 20
    return operational, metrics, batch


def events(metrics) -> list[tuple[int, Measurement]]:
    """(particao, medicao) em ordem de tempo. Uma particao por celula, e a ultima com duas."""
    manifest, result = metrics.manifest, []
    for row in np.lexsort((metrics.cell, metrics.time)):
        cell = int(metrics.cell[row])
        item = Measurement(
            manifest.simulation_run_id,
            manifest.cells[cell],
            int(metrics.time[row]),
            tuple(metrics.values[row].tolist()),
            float(metrics.availability[row]),
        )
        result.append((min(cell, PARTITIONS - 1), item))
    return result


def encode(item: Measurement) -> bytes:
    values = {
        name: None if np.isnan(value) else value for name, value in zip(INDICATORS, item.values, strict=True)
    }
    if values["active_connections"] is not None:
        values["active_connections"] = round(values["active_connections"])
    return json.dumps(
        {
            "event_id": str(uuid.uuid4()),
            "cell_code": item.cell_code,
            "timestamp": isoformat(item.time),
            "source": "simulator",
            "simulation_run_id": item.run_id,
            **values,
            "availability": item.availability,
        }
    ).encode()


class Feed:
    """Entrega as medicoes ao Router como o Kafka entregaria, guardando os passos emitidos."""

    def __init__(self, operational, manifest):
        self.make = lambda: Router(operational, TOLERANCE, lambda _: manifest)
        self.run_id = manifest.simulation_run_id
        self.router = self.make()
        self.router.partitions = set(range(PARTITIONS))
        self.messages: list[dict] = []

    def send(self, items, size: int = 500, *, caught_up: bool = True) -> None:
        for start in range(0, len(items), size):
            for partition, item in items[start : start + size]:
                # Direto no detector: a codificacao em JSON tem teste proprio.
                self.router._run(self.run_id).add(partition, item)
            self.collect(caught_up)

    def collect(self, caught_up: bool = True) -> None:
        self.messages += [message for _, message in self.router.advance(caught_up=caught_up)]

    def end(self, partitions=range(PARTITIONS)) -> None:
        headers = {"type": END_OF_STREAM, "simulation_run_id": self.run_id.encode()}
        for partition in partitions:
            self.router.add(partition, 0, None, headers)
        self.collect()

    def restart(self, path) -> None:
        self.router.save(path)
        self.router = self.make()
        assert self.router.load(path)
        self.router.partitions = set(range(PARTITIONS))

    def anomalies(self) -> list[dict]:
        """O estado final: a ultima mensagem de cada anomalia."""
        final = {}
        for message in self.messages:
            for item in message["analysis"]["anomalies"]:
                final[item["id"]] = item
        return list(final.values())


def comparable(anomalies: list[dict]) -> list[dict]:
    """Tudo, menos o id, que depende do id da analise."""
    items = [{key: value for key, value in item.items() if key != "id"} for item in anomalies]
    return sorted(items, key=lambda item: (item["cell_code"], item["rule"], item["started_at"]))


@pytest.mark.parametrize("size", [4, 37, 2000, 100_000])
def test_same_result_as_batch_for_any_chunk_size(network, size):
    operational, metrics, batch = network
    feed = Feed(operational, metrics.manifest)
    feed.send(events(metrics), size)
    feed.end()
    assert comparable(feed.anomalies()) == comparable(batch["anomalies"])
    assert feed.messages[-1]["type"] == "completed"
    header = {k: v for k, v in batch.items() if k not in ("id", "anomalies")}
    assert {k: v for k, v in feed.messages[-1]["analysis"].items() if k not in ("id", "anomalies")} == header


def test_messages_do_not_depend_on_the_chunk_size(network):
    """Reler o topico depois de uma queda refaz as mesmas mensagens, e nao so o mesmo resultado final."""
    operational, metrics, _ = network
    results = []
    for size in (4, 100_000):
        feed = Feed(operational, metrics.manifest)
        feed.send(events(metrics), size)
        feed.end()
        results.append(feed.messages)
    assert results[0] == results[1]


def test_steps_come_in_order_and_as_soon_as_possible(network):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    previous = 0
    for instant in np.unique(metrics.time):
        before = len(feed.messages)
        feed.send(events(metrics.select(metrics.time == instant)))
        for message in feed.messages[before:]:
            (item,) = message["analysis"]["anomalies"]
            assessed = item["assessments"][-1]["assessed_at"]
            moment = np.datetime64(assessed.removesuffix("Z"), "us").astype(int)
            assert moment >= previous
            # Com 30 minutos de tolerancia e medicoes a cada 15, o proximo instante ja libera a avaliacao.
            assert instant - moment <= TOLERANCE + 15 * MINUTE
            previous = moment
    assert previous


def test_restarts_change_nothing(network, tmp_path):
    operational, metrics, batch = network
    items = events(metrics)
    whole = Feed(operational, metrics.manifest)
    whole.send(items, 50)
    whole.end()
    feed = Feed(operational, metrics.manifest)
    rng = np.random.default_rng(5)
    cuts = [0, *np.sort(rng.choice(len(items), 25, replace=False)), len(items)]
    for start, end in zip(cuts, cuts[1:], strict=False):
        feed.send(items[start:end], 50)
        feed.restart(tmp_path / "state" / "state.npz")
    feed.end()
    assert feed.messages == whole.messages
    assert comparable(feed.anomalies()) == comparable(batch["anomalies"])


def test_crash_after_sending_repeats_identical_messages(network, tmp_path):
    """Queda entre publicar e gravar o estado: volta ao estado antigo e refaz o trecho."""
    operational, metrics, _ = network
    items, path = events(metrics), tmp_path / "state.npz"
    feed = Feed(operational, metrics.manifest)
    feed.send(items[:3000], 50)
    feed.router.save(path)
    saved = len(feed.messages)
    feed.send(items[3000:5000], 50)
    lost = feed.messages[saved:]
    assert lost
    feed.router = feed.make()
    feed.router.load(path)
    feed.router.partitions = set(range(PARTITIONS))
    feed.messages = []
    feed.send(items[3000:5000], 170)
    assert feed.messages == lost


def disturbed(items, seed: int, limit: int) -> list:
    """Atrasos de ate `limit`, sem respeitar a ordem, e 10% de repetidos."""
    rng = np.random.default_rng(seed)
    sent = [(item.time + int(rng.integers(0, limit // (15 * MINUTE) + 1)) * 15 * MINUTE) for _, item in items]
    extra = rng.choice(len(items), len(items) // 10, replace=False)
    order = [(when, rng.random(), index) for index, when in enumerate(sent)]
    order += [(sent[index] + 15 * MINUTE, rng.random(), int(index)) for index in extra]
    return [items[index] for *_, index in sorted(order)]


@pytest.mark.parametrize("seed", range(3))
def test_late_repeated_and_out_of_order_give_the_batch_result(network, seed):
    operational, metrics, batch = network
    feed = Feed(operational, metrics.manifest)
    items = events(metrics)
    feed.send(disturbed(items, seed, TOLERANCE), 60)
    counts = feed.router.runs[feed.run_id].counts
    assert counts["accepted"] == len(items)
    assert counts["duplicated"] == len(items) // 10
    assert counts["late"] == 0
    feed.end()
    assert comparable(feed.anomalies()) == comparable(batch["anomalies"])


def test_beyond_the_tolerance_is_counted_and_left_out(network):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    items = events(metrics)
    delayed = items.pop(10)
    feed.send(items[:400])
    feed.send([delayed, delayed])
    counts = feed.router.runs[feed.run_id].counts
    assert (counts["late"], counts["duplicated"], counts["accepted"]) == (1, 1, 400)


def test_lateness_does_not_depend_on_how_partitions_interleave(network):
    """Uma particao lida bem depois das outras, como ao reler o topico, nao perde eventos."""
    operational, metrics, batch = network
    items = disturbed(events(metrics), 1, TOLERANCE)
    feed = Feed(operational, metrics.manifest)
    for partition in (2, 0, 1):
        feed.send([pair for pair in items if pair[0] == partition], caught_up=False)
    feed.end()
    assert comparable(feed.anomalies()) == comparable(batch["anomalies"])


def test_silent_cell_does_not_stop_the_others(network, monkeypatch):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    clock = [1000.0]
    monkeypatch.setattr(live.time, "monotonic", lambda: clock[0])
    items = [pair for pair in events(metrics) if pair[0] != 0]
    feed.send(items)
    assert feed.messages == []
    clock[0] += live.STALL_SECONDS + 1
    feed.collect(caught_up=False)  # topico ainda nao lido ate o fim: a particao pode so estar atrasada
    assert feed.messages == []
    feed.collect()
    clock[0] += live.STALL_SECONDS + 1
    feed.collect()
    assert feed.messages


def test_needs_the_end_mark_of_every_partition(network):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    feed.send(events(metrics))
    feed.end([0, 1])
    assert feed.messages[-1]["type"] == "anomaly"
    feed.end([2])
    assert feed.messages[-1]["type"] == "completed"
    assert not feed.router.runs
    total = len(feed.messages)
    partition, item = events(metrics)[0]
    feed.router.add(partition, 5, encode(item), {})  # retransmissao de uma simulacao concluida
    feed.collect()
    assert len(feed.messages) == total and not feed.router.runs


def test_history_is_bounded(network):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    largest = 0
    items = events(metrics)
    for start in range(0, 6000, 40):
        feed.send(items[start : start + 40])
        largest = max(largest, len(feed.router.runs[feed.run_id]._kept))
    assert largest < 200


def test_json_gives_the_same_measurement(network):
    _, metrics, _ = network
    for _, item in events(metrics)[::997]:
        decoded = parse_event(encode(item))
        assert (decoded.run_id, decoded.cell_code, decoded.time) == (item.run_id, item.cell_code, item.time)
        np.testing.assert_array_equal(
            decoded.values, [*item.values[:7], np.round(item.values[7]), item.values[8]]
        )


def valid(**changes) -> dict:
    content = {
        "event_id": str(uuid.uuid4()),
        "cell_code": "CELL-001",
        "timestamp": "2026-01-05T03:00:00Z",
        "source": "simulator",
        "simulation_run_id": str(uuid.uuid4()),
        **{name: max(0, lower) if upper > 0 else upper for name, (lower, upper) in LIMITS.items()},
        "availability": 100,
        **changes,
    }
    return {name: value for name, value in content.items() if value is not ...}


@pytest.mark.parametrize(
    "changes",
    [
        {"rsrp": -30},
        {"rsrp": None},
        {"availability": ...},
        {"timestamp": "2026-01-05T03:00:00"},
        {"timestamp": 1767582000},
        {"simulation_run_id": None},
        {"source": "outro"},
        {"schema_version": "2.0"},
        {"event_id": "1"},
        {"extra": 1},
        {"active_connections": 1.5},
        {"latency_ms": "alta"},
        {"latency_ms": float("nan")},
    ],
)
def test_events_outside_the_contract(changes):
    assert parse_event(json.dumps(valid()).encode())
    assert parse_event(json.dumps(valid(**changes)).encode()) is None


def test_optional_fields_and_garbage():
    assert parse_event(json.dumps(valid(handover_success_rate=None)).encode())
    assert parse_event(json.dumps(valid(**dict.fromkeys(INDICATORS), availability=0)).encode())
    for content in (None, b"", b"{", b"[]", b"3", b"\xff"):
        assert parse_event(content) is None


def test_limits_match_the_contract():
    schema = json.loads(SCHEMA.read_text(encoding="utf-8"))["properties"]
    found = {}
    for name, rule in schema.items():
        rule = next((r for r in rule.get("anyOf", [rule]) if "maximum" in r), None)
        if rule:
            found[name] = (rule["minimum"], rule["maximum"])
    assert found == LIMITS
    assert set(schema) == FIELDS


def simulation(**changes) -> dict:
    return {
        "id": str(uuid.uuid4()),
        "started_at": "2026-01-05T03:00:00Z",
        "finished_at": "2026-01-06T03:00:00Z",
        "parameters": {
            "config": {
                "timezone": "America/Sao_Paulo",
                "interval_minutes": 5,
                "region": {"name": "Centro", "state": "SP"},
                "cells": {"count": 2, "prefix": "CELL"},
            }
        },
        **changes,
    }


def test_manifest_from_the_api():
    manifest = manifest_from(simulation())
    assert manifest.cells == ("CELL-001", "CELL-002")
    assert (isoformat(manifest.start), isoformat(manifest.end)) == (
        "2026-01-05T03:00:00Z",
        "2026-01-06T03:00:00Z",
    )
    for changes in ({"parameters": {}}, {"finished_at": None}):
        with pytest.raises(AnalyticsError, match="configuração esperada"):
            manifest_from(simulation(**changes))


def test_unknown_cells_and_unknown_simulation_are_ignored(network):
    operational, _, _ = network
    item = valid(cell_code="OUTRA-001")
    router = Router(operational, TOLERANCE, lambda _: None)
    router.add(0, 7, json.dumps(item).encode(), {})
    assert not router.runs and router.offsets == {0: 8}
    config = simulation()
    config["parameters"]["config"]["cells"]["prefix"] = "OUTRA"
    router = Router(operational, TOLERANCE, lambda _: manifest_from(config))
    router.add(0, 7, json.dumps(item).encode(), {})
    assert not router.runs


def test_new_simulation_is_announced_once(network):
    operational, metrics, _ = network
    started = []
    router = Router(operational, TOLERANCE, lambda _: metrics.manifest, lambda *args: started.append(args))
    for partition, item in events(metrics)[:5]:
        router.add(partition, 0, encode(item), {})
    assert started == [(metrics.manifest, operational)]


def test_state_of_another_artifact_is_discarded(network, tmp_path):
    operational, metrics, _ = network
    feed = Feed(operational, metrics.manifest)
    feed.send(events(metrics)[:100])
    path = tmp_path / "state.npz"
    feed.router.save(path)
    other = Router(replace(operational, sha256="0" * 64), TOLERANCE, lambda _: None)
    assert not other.load(path) and not other.offsets
    path.write_bytes(b"quebrado")
    with pytest.raises(AnalyticsError, match="ilegível"):
        feed.make().load(path)
