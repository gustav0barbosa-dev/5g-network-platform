"""Artefato do treino: model.joblib e metadata.json.

ATENCAO: abrir um arquivo joblib executa codigo contido nele. Carregue somente artefatos gerados por voce.
O SHA-256 do metadata.json detecta arquivo corrompido ou trocado por engano, e nao um artefato malicioso.
"""

import hashlib
import json
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import joblib

from network_analytics import VERSION
from network_analytics.dataset import INDICATORS, MINUTE, Shares, isoformat
from network_analytics.detectors import LOF_SAMPLE, SEED, Detector
from network_analytics.errors import AnalyticsError
from network_analytics.features import MIN_GROUP, MIN_SCALE, SMOOTHING, Z_LIMIT, SeasonalReference
from network_analytics.training import TrainingResult

FORMAT = 1
LIBRARIES = ("numpy", "scipy", "scikit-learn", "joblib")
MODEL, METADATA = "model.joblib", "metadata.json"


@dataclass(frozen=True)
class Artifact:
    reference: SeasonalReference
    detectors: dict[str, Detector]
    metadata: dict

    @property
    def selected(self) -> Detector:
        return self.detectors[self.metadata["selected_detector"]]

    @property
    def shares(self) -> Shares:
        return Shares(**self.metadata["shares"])


def save_artifact(result: TrainingResult, folder: Path) -> dict:
    folder.mkdir(parents=True, exist_ok=True)
    content = {"reference": result.reference, "detectors": result.detectors}
    joblib.dump(content, folder / MODEL, compress=3)
    manifest, shares = result.manifest, result.shares
    metadata = {
        "format": FORMAT,
        "version": VERSION,
        "selected_detector": result.selected,
        "detectors": {
            name: {"threshold": detector.threshold, "parameters": detector.parameters}
            for name, detector in result.detectors.items()
        },
        "trials": result.trials,
        "features": {
            "indicators": list(INDICATORS),
            "smoothing_minutes": SMOOTHING // MINUTE,
            "minimum_group": MIN_GROUP,
            "minimum_scale": dict(zip(INDICATORS, MIN_SCALE.tolist(), strict=True)),
            "z_limit": Z_LIMIT,
        },
        "seed": SEED,
        "lof_sample": LOF_SAMPLE,
        "training": {
            "simulation_run_id": manifest.simulation_run_id,
            "timezone": manifest.timezone,
            "interval_minutes": manifest.interval_minutes,
            "cells": list(result.reference.cells),
            "sha256": result.file_hashes,
        },
        "shares": {"train": shares.train, "validation": shares.validation},
        "periods": {
            split: [isoformat(instant) for instant in shares.range(manifest, split)]
            for split in ("train", "validation")
        },
        "validation": result.validation,
        "libraries": {name: version(name) for name in LIBRARIES},
        "model_sha256": _sha256(folder / MODEL),
    }
    text = json.dumps(metadata, ensure_ascii=False, indent=2)
    (folder / METADATA).write_text(text + "\n", encoding="utf-8", newline="\n")
    return metadata


def load_artifact(folder: Path) -> Artifact:
    """Confere formato, bibliotecas e integridade antes de abrir o modelo."""
    try:
        metadata = json.loads((folder / METADATA).read_text(encoding="utf-8"))
        found, libraries = metadata["format"], metadata["libraries"]
    except FileNotFoundError as exc:
        raise AnalyticsError(f"{folder}: falta {METADATA}. Gere o artefato com o comando train") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AnalyticsError(f"{folder}: {METADATA} ilegível ou em formato inesperado ({exc!r})") from exc
    if found != FORMAT:
        raise AnalyticsError(
            f"{folder}: o artefato usa o formato {found}, e esta versão lê o formato {FORMAT}. Treine de novo"
        )
    different = [
        f"{name} {libraries.get(name)} (instalada: {version(name)})"
        for name in LIBRARIES
        if libraries.get(name) != version(name)
    ]
    if different:
        raise AnalyticsError(
            f"{folder}: artefato gerado com outras versões de bibliotecas: {', '.join(different)}. "
            "Instale requirements.txt ou treine de novo"
        )
    if not (folder / MODEL).is_file():
        raise AnalyticsError(f"{folder}: falta {MODEL}")
    if _sha256(folder / MODEL) != metadata.get("model_sha256"):
        raise AnalyticsError(f"{folder}: {MODEL} não corresponde ao {METADATA}. Treine de novo")
    content = joblib.load(folder / MODEL)
    return Artifact(content["reference"], content["detectors"], metadata)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()
