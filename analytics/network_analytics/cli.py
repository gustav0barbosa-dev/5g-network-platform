import argparse
import json
import sys
from pathlib import Path

from network_analytics import VERSION
from network_analytics.artifact import load_artifact, save_artifact
from network_analytics.dataset import Shares, isoformat, load_answer_key, load_metrics
from network_analytics.detection import detect, network_reference
from network_analytics.errors import AnalyticsError
from network_analytics.evaluation import evaluate
from network_analytics.features import build_features
from network_analytics.report import format_alert, format_evaluation, format_trials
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
