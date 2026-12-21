"""Exporta o contrato de métricas (JSON Schema) e o da API (OpenAPI), de onde saem os tipos do frontend.

Uso (com o ambiente do backend ativo): python scripts/export_contracts.py
"""

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.main import app  # noqa: E402
from app.modules.metrics.contracts import NetworkMetricEvent  # noqa: E402

METRICS = ROOT / "docs" / "data-dictionary" / "network-metric-event.schema.json"
API = ROOT / "docs" / "api" / "openapi.json"


def contracts() -> dict[Path, str]:
    content = {METRICS: NetworkMetricEvent.model_json_schema(), API: app.openapi()}
    return {path: json.dumps(schema, indent=2, ensure_ascii=False) + "\n" for path, schema in content.items()}


def main() -> None:
    for path, text in contracts().items():
        path.write_text(text, encoding="utf-8", newline="\n")
        print(f"Contrato exportado para {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
