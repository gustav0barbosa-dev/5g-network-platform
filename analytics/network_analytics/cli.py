import argparse
import json
import os
import signal
import sys
import threading
from pathlib import Path

import httpx

from network_analytics import VERSION, telemetry
from network_analytics.artifact import load_artifact, save_artifact
from network_analytics.auth import ApiAuth
from network_analytics.classification import evaluate_approaches
from network_analytics.classifier import Selection
from network_analytics.dataset import MINUTE, Shares, isoformat, load_answer_key, load_metrics
from network_analytics.detection import detect, network_reference
from network_analytics.errors import AnalyticsError
from network_analytics.evaluation import evaluate
from network_analytics.features import build_features
from network_analytics.operational import (
    analysis_document,
    analyze_period,
    load_operational,
    reference_document,
    registration_document,
    risk_check,
    train_classifier,
    write_analysis,
    write_drift_reference,
)
from network_analytics.publisher import (
    load_analysis,
    promote_model,
    publish,
    publish_reference,
    register_model,
)
from network_analytics.report import (
    format_alert,
    format_classification,
    format_classifier_trials,
    format_evaluation,
    format_trials,
)
from network_analytics.training import train


def main(arguments: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")  # terminal sem UTF-8 nao derruba o comando
    options = _parser().parse_args(arguments)
    try:
        options.run(options)
    except (AnalyticsError, OSError) as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="network_analytics", description="Detecção de anomalias nos datasets do simulador."
    )
    parser.add_argument("--version", action="version", version=VERSION)
    commands = parser.add_subparsers(required=True, metavar="comando")

    command = commands.add_parser("train", help="ajusta no treino e escolhe na validação")
    command.add_argument("--dataset", type=Path, required=True, help="pasta gerada pelo simulador")
    command.add_argument("--output", type=Path, required=True, help="pasta do artefato")
    command.add_argument("--train-share", type=float, default=Shares.train, help="padrão: %(default)s")
    command.add_argument(
        "--validation-share", type=float, default=Shares.validation, help="padrão: %(default)s"
    )
    command.set_defaults(run=_train)

    command = commands.add_parser("evaluate", help="mede todos os detectores do artefato com o gabarito")
    _artifact_and_dataset(command)
    target = command.add_mutually_exclusive_group(required=True)
    target.add_argument("--split", choices=("validation", "test"), help="partição do dataset de treino")
    target.add_argument("--new-network", action="store_true", help="outra rede: avalia depois da referência")
    command.add_argument("--report", type=Path, help="grava também o resultado completo em JSON")
    command.set_defaults(run=_evaluate)

    command = commands.add_parser("detect", help="grava pontuações e alertas; não usa o gabarito")
    _artifact_and_dataset(command)
    command.add_argument("--output", type=Path, required=True, help="pasta de scores.parquet e alerts.json")
    command.add_argument(
        "--new-network",
        action="store_true",
        help="células fora do treino: calcula a referência no início dos dados e pontua o restante",
    )
    command.add_argument("--show", type=int, default=3, help="alertas exibidos (padrão: %(default)s)")
    command.set_defaults(run=_detect)

    command = commands.add_parser("train-classifier", help="treina a classificação dos alertas na validação")
    _artifact_and_dataset(command)
    command.add_argument("--output", type=Path, required=True, help="pasta do artefato operacional")
    command.set_defaults(run=_train_classifier)

    command = commands.add_parser("evaluate-classifier", help="mede classificação e risco com o gabarito")
    _artifact_and_dataset(command)
    target = command.add_mutually_exclusive_group(required=True)
    target.add_argument("--split", choices=("validation", "test"), help="partição do dataset de treino")
    target.add_argument("--new-network", action="store_true", help="outra rede: avalia depois da referência")
    command.add_argument("--report", type=Path, help="grava também o resultado completo em JSON")
    command.set_defaults(run=_evaluate_classifier)

    command = commands.add_parser("analyze", help="grava analysis.json: alertas, classe, risco e explicações")
    _artifact_and_dataset(command)
    command.add_argument("--output", type=Path, required=True, help="pasta de analysis.json")
    command.add_argument("--new-network", action="store_true", help="células fora do treino")
    command.set_defaults(run=_analyze)

    command = commands.add_parser("publish", help="envia analysis.json para a API")
    command.add_argument("folder", type=Path, help="pasta gerada por analyze")
    command.add_argument("--api-url", required=True, help="ex.: http://127.0.0.1:8001/api/v1")
    command.add_argument("--timeout", type=float, default=60, help="segundos (padrão: %(default)s)")
    command.add_argument(
        "--artifact", type=Path, help="o de analyze: envia também a faixa esperada, para os gráficos"
    )
    command.set_defaults(run=_publish)

    command = commands.add_parser(
        "register", help="registra o artefato na API como versão candidata; com --promote, a torna ativa"
    )
    command.add_argument("--artifact", type=Path, required=True, help="pasta gerada por train-classifier")
    command.add_argument("--api-url", required=True, help="ex.: http://127.0.0.1:8001/api/v1")
    command.add_argument("--promote", action="store_true", help="promove a versão a ativa depois do registro")
    command.add_argument("--note", help="motivo da promoção, gravado no histórico")
    command.add_argument("--timeout", type=float, default=60, help="segundos (padrão: %(default)s)")
    command.set_defaults(run=_register)

    command = commands.add_parser(
        "drift-reference",
        help="grava ao lado do artefato a distribuição do treino, usada no relatório de drift",
    )
    command.add_argument("--artifact", type=Path, required=True, help="pasta gerada por train-classifier")
    command.add_argument("--dataset", type=Path, required=True, help="o dataset do treino do artefato")
    command.set_defaults(run=_drift_reference)

    command = commands.add_parser(
        "monitor", help="avalia as análises concluídas contra o gabarito e mede o drift; roda até ser parado"
    )
    command.add_argument("--api-url", required=True, help="ex.: http://127.0.0.1:8001/api/v1")
    command.add_argument(
        "--artifacts",
        type=Path,
        action="append",
        default=[],
        help="pasta com artefatos (ela e as subpastas), para o drift; pode repetir",
    )
    command.add_argument(
        "--interval", type=float, default=60, help="segundos entre rodadas (padrão: %(default)s)"
    )
    command.add_argument("--once", action="store_true", help="uma rodada só")
    command.add_argument("--timeout", type=float, default=60, help="da API, segundos (padrão: %(default)s)")
    command.set_defaults(run=_monitor)

    command = commands.add_parser("stream", help="detecção contínua a partir do Kafka; roda até ser parado")
    command.add_argument(
        "--artifact",
        type=Path,
        required=True,
        help="pasta gerada por train-classifier, usada enquanto não houver versão ativa disponível",
    )
    command.add_argument(
        "--artifacts",
        type=Path,
        action="append",
        default=[],
        help="pasta com outros artefatos (ela e as subpastas), onde a versão ativa é procurada; pode repetir",
    )
    command.add_argument(
        "--model-check-seconds",
        type=float,
        default=30,
        help="intervalo da consulta à versão ativa; 0 desliga a troca (padrão: %(default)s)",
    )
    command.add_argument("--api-url", required=True, help="de onde vêm período e células da simulação")
    command.add_argument("--state", type=Path, required=True, help="pasta do estado, usada ao reiniciar")
    command.add_argument(
        "--metrics-port",
        type=int,
        default=0,
        help="porta do /metrics no formato Prometheus; 0 desliga (padrão: %(default)s)",
    )
    command.add_argument(
        "--bootstrap-servers", default=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:29092")
    )
    command.add_argument("--metrics-topic", default="network-metrics", help="padrão: %(default)s")
    command.add_argument("--results-topic", default="analysis-results", help="padrão: %(default)s")
    command.add_argument("--group", default="network-intelligence-detector", help="padrão: %(default)s")
    command.add_argument(
        "--tolerance-minutes",
        type=int,
        default=10,
        help="atraso aceito, em minutos dos dados (padrão: %(default)s)",
    )
    command.add_argument("--timeout", type=float, default=30, help="da API, segundos (padrão: %(default)s)")
    command.set_defaults(run=_stream)
    return parser


def _artifact_and_dataset(command: argparse.ArgumentParser) -> None:
    command.add_argument(
        "--artifact", type=Path, required=True, help="pasta gerada por train; só abra artefatos seus"
    )
    command.add_argument("--dataset", type=Path, required=True, help="pasta gerada pelo simulador")


def _train(options: argparse.Namespace) -> None:
    result = train(options.dataset, Shares(options.train_share, options.validation_share))
    metadata = save_artifact(result, options.output)
    print(f"Dataset {metadata['training']['simulation_run_id']}")
    for split, (start, end) in metadata["periods"].items():
        print(f"  {split}: {start} a {end}")
    print("\nCombinações comparadas na validação\n" + format_trials(result.trials))
    print("\nValidação\n" + format_evaluation(result.validation, result.selected))
    chosen = metadata["detectors"][result.selected]
    parameters = ", ".join(f"{key}={value}" for key, value in chosen["parameters"].items())
    print(f"\nDetector escolhido: {result.selected}, limiar {chosen['threshold']:.4f}", end="")
    print(f" ({parameters})" if parameters else "")
    print(f"Artefato em {options.output}")


def _evaluate(options: argparse.Namespace) -> None:
    artifact = load_artifact(options.artifact)
    metrics = load_metrics(options.dataset)
    manifest = metrics.manifest
    same = manifest.simulation_run_id == artifact.metadata["training"]["simulation_run_id"]
    if options.split and not same:
        raise AnalyticsError(
            f"--split {options.split} exige o dataset do treino. Para outra rede, use --new-network"
        )
    if options.new_network and same:
        raise AnalyticsError("Este é o dataset do treino: use --split validation ou --split test")
    split = options.split or "after_train"
    limits = artifact.shares.range(manifest, split)
    data = build_features(metrics, network_reference(metrics, artifact, options.new_network))
    events = load_answer_key(options.dataset, manifest)
    result = evaluate(metrics, data, events, artifact.detectors, limits)
    selected = artifact.metadata["selected_detector"]
    if options.report:
        content = {
            "simulation_run_id": manifest.simulation_run_id,
            "split": split,
            "period": [isoformat(limit) for limit in limits],
            "selected_detector": selected,
            **result,
        }
        options.report.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(content, ensure_ascii=False, indent=2)
        options.report.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"Dataset {manifest.simulation_run_id}")
    print(f"  {split}: {isoformat(limits[0])} a {isoformat(limits[1])}")
    print(format_evaluation(result, selected))


def _detect(options: argparse.Namespace) -> None:
    artifact = load_artifact(options.artifact)
    alerts = detect(artifact, options.dataset, options.output, new_network=options.new_network)
    detected = [alert for alert in alerts if alert["max_score"] is not None]
    print(f"{len(detected)} alertas de {artifact.selected.name} e {len(alerts) - len(detected)} de outage")
    print(f"Arquivos em {options.output}: scores.parquet e alerts.json")
    for alert in sorted(detected, key=lambda item: -item["max_score"])[: max(0, options.show)]:
        print("\n" + format_alert(alert))


def _train_classifier(options: argparse.Namespace) -> None:
    metadata = train_classifier(options.artifact, options.dataset, options.output)
    chosen = metadata["approaches"]
    selected = metadata["selected_approach"]
    print("Exemplos (congestion, interference, backhaul_degradation, normal_variation):")
    for split, stages in metadata["examples"]["counts"].items():
        print(f"  {split}: " + "; ".join(f"{stage} {counts}" for stage, counts in stages.items()))
    print("\nCombinações comparadas na validação (F1 macro)")
    print(format_classifier_trials(metadata["trials"], selected, chosen))
    print("\nMelhor configuração de cada abordagem")
    for name, item in chosen.items():
        f1 = item["validation_macro_f1"]
        print(
            f"  {name}: {item['structure']}, {item['parameters'] or '-'}; corte {item['cuts']}; "
            f"F1 macro {f1['confirmation']:.4f} / {f1['final']:.4f}"
        )
    print(f"\nAbordagem escolhida: {selected}")
    print(f"Artefato em {options.output}")


def _evaluate_classifier(options: argparse.Namespace) -> None:
    operational = load_operational(options.artifact)
    metrics = load_metrics(options.dataset)
    manifest = metrics.manifest
    same = manifest.simulation_run_id == operational.metadata["training"]["simulation_run_id"]
    if options.split and not same:
        raise AnalyticsError(
            f"--split {options.split} exige o dataset do treino. Para outra rede, use --new-network"
        )
    if options.new_network and same:
        raise AnalyticsError("Este é o dataset do treino: use --split validation ou --split test")
    split = options.split or "after_train"
    limits = operational.detector.shares.range(manifest, split)
    events = load_answer_key(options.dataset, manifest)
    collected, results = analyze_period(
        operational, metrics, limits, new_network=options.new_network, events=events
    )
    selection = Selection(operational.approaches, operational.selected, [], {})
    result = evaluate_approaches(selection, collected, events, limits)
    risk = risk_check(collected, results, events, limits)
    if options.report:
        content = {"simulation_run_id": manifest.simulation_run_id, "split": split, **result, "risk": risk}
        options.report.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(content, ensure_ascii=False, indent=2)
        options.report.write_text(text + "\n", encoding="utf-8", newline="\n")
    print(f"Dataset {manifest.simulation_run_id}")
    print(f"  {split}: {isoformat(limits[0])} a {isoformat(limits[1])}")
    print(format_classification(result, risk, operational.selected))


def _analyze(options: argparse.Namespace) -> None:
    operational = load_operational(options.artifact)
    document = analysis_document(operational, options.dataset, new_network=options.new_network)
    path = write_analysis(document, options.output)
    anomalies = document["anomalies"]
    print(
        f"Análise {document['id']}: {len(anomalies)} alertas, "
        f"período {document['started_at']} a {document['ended_at']}"
    )
    print(f"Gravada em {path}")


def _client(options: argparse.Namespace) -> httpx.Client:
    auth = ApiAuth.from_environment(options.api_url)
    return httpx.Client(base_url=options.api_url, timeout=options.timeout, auth=auth)


def _publish(options: argparse.Namespace) -> None:
    document = load_analysis(options.folder)
    with _client(options) as client:
        reference = _reference(options, document)
        status = publish(document, client)
        if reference:
            publish_reference(reference, client)
    situation = "registrada" if status == 201 else "já estava registrada, sem alterações"
    print(f"Análise {document['id']} {situation}, com {len(document['anomalies'])} alertas")


def _reference(options: argparse.Namespace, document: dict) -> dict | None:
    if not options.artifact:
        return None
    operational = load_operational(options.artifact)
    if operational.sha256 != document["model_version"]["artifact_sha256"]:
        raise AnalyticsError("--artifact não é o artefato que gerou esta análise")
    if document["new_network"]:
        raise AnalyticsError("Em rede nova a referência não vem do artefato: publique sem --artifact")
    return reference_document(operational, operational.detector.reference.cells)


def _register(options: argparse.Namespace) -> None:
    if options.note and not options.promote:
        raise AnalyticsError("--note é o motivo da promoção: use com --promote")
    operational = load_operational(options.artifact)
    document = registration_document(operational)
    with _client(options) as client:
        status, model_id = register_model(document, client)
        situation = "registrada como candidata" if status == 201 else "já estava registrada, sem alterações"
        print(f"Versão {document['version']} ({operational.sha256[:12]}) {situation}: {model_id}")
        if options.promote:
            promoted = promote_model(model_id, options.note, client)
            replaced = promoted["events"][-1]["details"].get("replaced")
            print(f"Promovida a ativa{f', no lugar de {replaced}' if replaced else ''}")


def _drift_reference(options: argparse.Namespace) -> None:
    from network_analytics.drift import check_dataset

    operational = load_operational(options.artifact)
    check_dataset(options.dataset, operational.metadata["training"])
    content = write_drift_reference(options.artifact, operational.detector, options.dataset)
    start, end = content["period"]
    print(
        f"Referência de drift de {len(content['variables'])} variáveis, de {start} a {end}, "
        f"em {options.artifact}"
    )


def _monitor(options: argparse.Namespace) -> None:
    from network_analytics.catalog import Artifacts
    from network_analytics.monitor import Monitor

    if options.interval <= 0:
        raise AnalyticsError("--interval precisa ser positivo")
    telemetry.configure_logging()
    stopping = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.set())
    with _client(options) as client:
        monitor = Monitor(client, Artifacts(None, options.artifacts), telemetry.Heartbeat(client, "monitor"))
        monitor.run(options.interval, stopping, once=options.once)


def _stream(options: argparse.Namespace) -> None:
    # So aqui: os outros comandos nao precisam do cliente do Kafka.
    from network_analytics.live import Options, run_stream

    if options.tolerance_minutes < 0:
        raise AnalyticsError("--tolerance-minutes não pode ser negativo")
    if options.model_check_seconds < 0:
        raise AnalyticsError("--model-check-seconds não pode ser negativo")
    if not 0 <= options.metrics_port <= 65535:
        raise AnalyticsError("--metrics-port fora do intervalo 0-65535")
    telemetry.configure_logging()
    telemetry.serve_metrics(options.metrics_port)
    stopping = threading.Event()
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.set())
    with _client(options) as client:
        run_stream(
            load_operational(options.artifact),
            client,
            Options(
                servers=options.bootstrap_servers,
                metrics_topic=options.metrics_topic,
                results_topic=options.results_topic,
                group=options.group,
                state=options.state,
                tolerance=options.tolerance_minutes * MINUTE,
                model_seconds=options.model_check_seconds,
            ),
            stopping,
            options.artifacts,
        )
