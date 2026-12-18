"""Exporta o contrato de métricas como JSON Schema, para o simulador e o analytics.

Uso (com o ambiente do backend ativo): python scripts/export_contracts.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.modules.metrics.contracts import NetworkMetricEvent  # noqa: E402

TARGET = ROOT / "docs" / "data-dictionary" / "network-metric-event.schema.json"


def main() -> None:
    schema = json.dumps(NetworkMetricEvent.model_json_schema(), indent=2, ensure_ascii=False)
    TARGET.write_text(schema + "\n", encoding="utf-8", newline="\n")
    print(f"Contrato exportado para {TARGET.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
