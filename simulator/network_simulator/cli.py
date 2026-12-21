import argparse
import os
import sys
from datetime import datetime
from pathlib import Path

import httpx

from network_simulator.auth import ApiAuth
from network_simulator.config import load_config
from network_simulator.dataset import FORMATS, MANIFEST, Dataset, write_dataset
from network_simulator.errors import SimulatorError
from network_simulator.publisher import StoredDataset, load_dataset, publish, register
from network_simulator.streaming import (
    SPEEDS,
    TOPIC,
    Chaos,
    Transmission,
    inject,
    load_injection,
    make_producer,
    stored_config,
    stream,
)


def main(argv: list[str] | None = None) -> int:
    # Saida redirecionada no Windows pode nao aceitar todos os caracteres; melhor um "?" do que uma falha.
    for output in (sys.stdout, sys.stderr):
        if hasattr(output, "reconfigure"):
            output.reconfigure(errors="replace")
    args = _parser().parse_args(argv)
    try:
        args.run(args)
    except SimulatorError as exc:
        print(f"Erro: {exc}", file=sys.stderr)
        return 1
    except OSError as exc:
        print(f"Erro de arquivo: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Interrompido. Rodar o mesmo comando de novo é seguro", file=sys.stderr)
        return 130
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="network_simulator", description="Gera datasets 5G sintéticos com gabarito"
    )
    commands = parser.add_subparsers(required=True)

    generate = commands.add_parser("generate", help="gerar um dataset a partir de uma configuração YAML")
    generate.add_argument("--config", type=Path, required=True)
    generate.add_argument("--output", type=Path, required=True)
    generate.add_argument("--format", choices=FORMATS, default="parquet", help="padrão: parquet")
    generate.add_argument("--force", action="store_true", help="substituir o dataset que já está na pasta")
    generate.set_defaults(run=_generate)

    send = commands.add_parser("publish", help="enviar um dataset gerado para a API")
    send.add_argument("dataset", type=Path, help="pasta criada por generate")
    send.add_argument("--api-url", required=True, help="por exemplo, http://127.0.0.1:8000/api/v1")
    send.add_argument("--create-cells", action="store_true", help="criar a região e as células que faltam")
    send.add_argument("--timeout", type=_positive, default=120, help="segundos por requisição (padrão: 120)")
    send.set_defaults(run=_publish)

    live = commands.add_parser("stream", help="transmitir um dataset gerado pelo Kafka")
    live.add_argument("dataset", type=Path, help="pasta criada por generate")
    live.add_argument("--api-url", required=True, help="onde registrar a simulação e o gabarito")
    live.add_argument("--create-cells", action="store_true", help="criar a região e as células que faltam")
    live.add_argument("--timeout", type=_positive, default=120, help="segundos por requisição (padrão: 120)")
    live.add_argument(
        "--bootstrap-servers", default=os.environ.get("KAFKA_BOOTSTRAP_SERVERS", "127.0.0.1:29092")
    )
    live.add_argument("--topic", default=TOPIC, help="padrão: %(default)s")
    live.add_argument("--speed", type=_speed, default="60x", help="realtime, max ou 60x (padrão)")
    live.add_argument("--start", type=_instant, help="primeira medição, ISO 8601 com fuso")
    live.add_argument("--hours", type=_positive, help="duração em horas simuladas (padrão: até o fim)")
    live.add_argument("--scenario", type=Path, help="YAML com degradações a injetar durante a transmissão")
    live.add_argument("--output", type=Path, help="com --scenario: pasta do dataset resultante")
    chaos = live.add_argument_group("defeitos de entrega, para testar os consumidores")
    chaos.add_argument("--duplicate", type=_fraction, default=0, help="fração dos eventos enviada duas vezes")
    chaos.add_argument("--delay", type=_fraction, default=0, help="fração dos eventos enviada com atraso")
    chaos.add_argument("--delay-minutes", type=int, default=10, help="atraso simulado (padrão: 10)")
    chaos.add_argument(
        "--out-of-order", type=_fraction, default=0, help="fração enviada depois da medição seguinte"
    )
    chaos.add_argument("--chaos-seed", type=int, default=0)
    live.set_defaults(run=_stream)
    return parser


def _speed(value: str) -> float | None:
    if value in SPEEDS:
        return SPEEDS[value]
    return _positive(value.removesuffix("x"))


def _fraction(value: str) -> float:
    number = float(value)
    if not 0 <= number <= 1:
        raise ValueError
    return number


def _instant(value: str) -> datetime:
    instant = datetime.fromisoformat(value)
    if instant.tzinfo is None:
        raise ValueError
    return instant


def _positive(value: str) -> float:
    number = float(value)
    if not 0 < number < float("inf"):
        raise ValueError
    return number


def _generate(args: argparse.Namespace) -> None:
    dataset = Dataset(load_config(args.config))
    write_dataset(dataset, args.output, file_format=args.format, force=args.force)
    print(f"Simulação {dataset.run_id} gravada em {args.output}")
    events = sum(len(planned) for planned in dataset.events.values())
    print(f"{len(dataset.cells)} células, {dataset.total_rows} linhas, {events} eventos")


def _client(args: argparse.Namespace) -> httpx.Client:
    try:
        auth = ApiAuth.from_environment(args.api_url)
        return httpx.Client(base_url=args.api_url, timeout=args.timeout, auth=auth)
    except (httpx.InvalidURL, ValueError) as exc:
        raise SimulatorError(f"Endereço da API inválido: {args.api_url}") from exc


def _publish(args: argparse.Namespace) -> None:
    dataset = load_dataset(args.dataset)
    with _client(args) as client:
        publish(dataset, client, create_cells=args.create_cells)


def _stream(args: argparse.Namespace) -> None:
    dataset = load_dataset(args.dataset)
    if args.scenario:
        dataset = _injected(dataset, args)
    chaos = Chaos(args.duplicate, args.delay, args.delay_minutes, args.out_of_order, args.chaos_seed)
    transmission = Transmission(dataset, start=args.start, hours=args.hours, chaos=chaos)
    producer = make_producer(args.bootstrap_servers)
    with _client(args) as client:
        register(dataset, client, create_cells=args.create_cells)
    stream(transmission, producer, topic=args.topic, speed=args.speed)


def _injected(dataset: StoredDataset, args: argparse.Namespace) -> StoredDataset:
    if not args.output:
        raise SimulatorError("--scenario exige --output: o dataset com a degradação é gravado com o gabarito")
    start = args.start or datetime.fromisoformat(dataset.manifest["started_at"])
    changed = inject(stored_config(dataset), load_injection(args.scenario), start)
    if (args.output / MANIFEST).is_file():
        existing = load_dataset(args.output)
        if existing.manifest["simulation_run_id"] == str(changed.run_id):
            return existing  # repeticao do mesmo comando, por exemplo depois de uma interrupcao
    write_dataset(changed, args.output)
    print(f"Simulação {changed.run_id}, com as degradações do cenário, gravada em {args.output}")
    return load_dataset(args.output)
