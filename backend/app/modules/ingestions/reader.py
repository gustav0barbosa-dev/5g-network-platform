"""Leitura de CSV e Parquet: devolve as linhas em tipos nativos do Python, sem validar os valores."""

import math
from collections.abc import Iterable
from io import BytesIO
from pathlib import PurePath
from typing import Any

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from app.core.errors import InvalidFileError, PayloadTooLargeError
from app.modules.metrics.contracts import NetworkMetricEvent

Row = dict[str, Any]

COLUMNS = frozenset(NetworkMetricEvent.model_fields)
OPTIONAL_COLUMNS = frozenset(
    {"event_id", "source", "schema_version", "simulation_run_id", "handover_success_rate"}
)
REQUIRED_COLUMNS = COLUMNS - OPTIONAL_COLUMNS


def read_rows(filename: str, content: bytes, *, max_rows: int) -> list[Row]:
    extension = PurePath(filename).suffix.lower()
    if extension not in (".csv", ".parquet"):
        raise InvalidFileError("Extensão inválida: envie um arquivo .csv ou .parquet")
    if not content:
        raise InvalidFileError("Arquivo vazio")

    rows = _read_csv(content, max_rows) if extension == ".csv" else _read_parquet(content, max_rows)
    if not rows:
        raise InvalidFileError("Arquivo sem linhas de dados")
    return rows


def _read_csv(content: bytes, max_rows: int) -> list[Row]:
    try:
        frame = pd.read_csv(
            BytesIO(content),
            dtype=str,
            encoding="utf-8-sig",
            keep_default_na=False,  # "NA" e "null" sao textos, e nao valores ausentes
            nrows=max_rows + 1,
        )
    except (ValueError, pd.errors.ParserError) as exc:  # inclui UnicodeDecodeError e EmptyDataError
        raise InvalidFileError("Arquivo CSV vazio, corrompido ou fora da codificação UTF-8") from exc

    # Com campos a mais na primeira linha, o pandas desloca as colunas e usa as excedentes como indice.
    if not isinstance(frame.index, pd.RangeIndex):
        raise InvalidFileError("Arquivo CSV com mais campos do que colunas no cabeçalho")
    _check_columns(frame.columns)
    _check_row_count(len(frame), max_rows)

    rows = frame.astype(object).to_dict("records")
    return [{name: None if value == "" else _to_native(value) for name, value in row.items()} for row in rows]


def _read_parquet(content: bytes, max_rows: int) -> list[Row]:
    try:
        file = pq.ParquetFile(BytesIO(content))
        # Colunas e total de linhas estao nos metadados: verificados antes de carregar os dados.
        _check_columns(file.schema_arrow.names)
        _check_row_count(file.metadata.num_rows, max_rows)
        rows = file.read().to_pylist()
    except (pa.ArrowException, OSError, ValueError, OverflowError) as exc:
        raise InvalidFileError("Arquivo Parquet corrompido ou ilegível") from exc
    return [{name: _to_native(value) for name, value in row.items()} for row in rows]


def _to_native(value: Any) -> Any:
    if value is pd.NaT or (isinstance(value, float) and math.isnan(value)):
        return None
    if isinstance(value, pd.Timestamp):  # precisao de nanossegundos; o banco guarda microssegundos
        return value.to_pydatetime(warn=False)
    return value


def _check_columns(names: Iterable[str]) -> None:
    names = list(names)
    problems = []
    if unknown := sorted(set(names) - COLUMNS):
        problems.append(f"colunas desconhecidas: {', '.join(unknown)}")
    if missing := sorted(REQUIRED_COLUMNS - set(names)):
        problems.append(f"colunas obrigatórias ausentes: {', '.join(missing)}")
    if len(names) != len(set(names)):
        problems.append("colunas repetidas")
    if problems:
        raise InvalidFileError(f"Arquivo com {'; '.join(problems)}")


def _check_row_count(total: int, max_rows: int) -> None:
    if total > max_rows:
        raise PayloadTooLargeError(f"Arquivo acima do limite de {max_rows} linhas")
