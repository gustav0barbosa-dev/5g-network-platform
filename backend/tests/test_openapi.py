import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[2] / "scripts"))

from export_contracts import contracts


def test_exported_contracts_are_up_to_date():
    """Os tipos do frontend saem destes arquivos. Se falhar: python scripts/export_contracts.py"""
    for path, text in contracts().items():
        assert path.read_text(encoding="utf-8") == text, path.name
