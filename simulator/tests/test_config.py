import pytest

from network_simulator.config import load_config, parse_config
from network_simulator.errors import SimulatorError


def test_start_is_normalized_to_utc(raw):
    config = parse_config(raw)
    assert config.start.isoformat() == "2026-01-05T03:00:00+00:00"
    assert config.end.isoformat() == "2026-01-07T03:00:00+00:00"
    assert config.steps == 2 * 288


def test_default_timezone(raw):
    del raw["timezone"]
    assert parse_config(raw).timezone == "America/Sao_Paulo"


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("campo_desconhecido", 1),
        ("start", "2026-01-05T00:00:00"),
        ("start", 20260105),
        ("start", "20260105"),
        ("start", "2026-01-05T00:00:30Z"),
        ("start", "0001-01-01T00:00:00+03:00"),
        ("duration_days", 0),
        ("interval_minutes", 0),
        ("interval_minutes", 7),
        ("timezone", "America/Cidade_Inexistente"),
        ("timezone", ""),
        ("timezone", "../etc"),
        ("seed", -1),
        ("cells", {"count": 0, "prefix": "CELL"}),
        ("cells", {"count": 1, "prefix": "celula"}),
        ("cells", {"count": 1, "prefix": "CELL", "extra": 1}),
        ("region", {"name": "Teste"}),
    ],
)
def test_invalid_values(raw, field, value):
    raw[field] = value
    with pytest.raises(SimulatorError, match=field):
        parse_config(raw)


@pytest.mark.parametrize(
    "content", ["", "- lista", "a: [", "start: 2026-13-45", "!!python/object/apply:os.getcwd []"]
)
def test_invalid_file(tmp_path, content):
    path = tmp_path / "config.yaml"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(SimulatorError, match="config.yaml"):
        load_config(path)


def test_missing_file(tmp_path):
    with pytest.raises(SimulatorError, match="nada.yaml"):
        load_config(tmp_path / "nada.yaml")


def test_yaml_dates(tmp_path):
    # O YAML converte datas sozinho; sem fuso, elas continuam sendo rejeitadas.
    path = tmp_path / "config.yaml"
    text = (
        "scenario: a\nseed: 1\nduration_days: 1\ninterval_minutes: 5\n"
        "region: {name: a, state: SP}\ncells: {count: 1, prefix: CELL}\nstart: "
    )
    path.write_text(text + "2026-01-05T00:00:00-03:00", encoding="utf-8")
    assert load_config(path).start.hour == 3
    for naive in ("2026-01-05T00:00:00", "2026-01-05", "20260105"):
        path.write_text(text + naive, encoding="utf-8")
        with pytest.raises(SimulatorError, match="start"):
            load_config(path)
