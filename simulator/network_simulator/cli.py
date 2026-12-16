import argparse
import sys
from pathlib import Path

import httpx

from network_simulator.config import load_config
from network_simulator.dataset import FORMATS, Dataset, write_dataset
from network_simulator.errors import SimulatorError
from network_simulator.publisher import load_dataset, publish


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
    return parser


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


def _publish(args: argparse.Namespace) -> None:
    dataset = load_dataset(args.dataset)
    try:
        client = httpx.Client(base_url=args.api_url, timeout=args.timeout)
    except (httpx.InvalidURL, ValueError) as exc:
        raise SimulatorError(f"Endereço da API inválido: {args.api_url}") from exc
    with client:
        publish(dataset, client, create_cells=args.create_cells)
