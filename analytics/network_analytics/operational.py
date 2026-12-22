"""Artefato operacional (detector + classificador + politica de risco) e a analise de um dataset.

O artefato e autossuficiente: copia o artefato de deteccao para detector/ e registra o SHA-256 dele.
Os modelos do classificador ficam no formato JSON nativo do XGBoost, que nao executa codigo ao abrir; o
detector continua em joblib, que executa: so carregue artefatos gerados por voce.
"""

import hashlib
import json
import shutil
import uuid
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np
from scipy.stats import spearmanr

from network_analytics import VERSION
from network_analytics.alerts import CLASSES, NORMAL
from network_analytics.artifact import LIBRARIES as DETECTOR_LIBRARIES
from network_analytics.artifact import METADATA, MODEL, Artifact, load_artifact
from network_analytics.classification import Collected, collect, development_examples
from network_analytics.classifier import (
    Approach,
    FilteredApproach,
    RulesApproach,
    Selection,
    XgboostApproach,
    shap_values,
    train_approaches,
)
from network_analytics.dataset import (
    INDICATORS,
    OUTAGE,
    Event,
    Manifest,
    Metrics,
    file_hashes,
    isoformat,
    load_metrics,
    read_manifest,
)
from network_analytics.drift import write_reference
from network_analytics.errors import AnalyticsError
from network_analytics.explain import detection_factors, outage_summary, rule_factors, shap_factors, summary
from network_analytics.risk import POLICY, assess

FORMAT = 1
LIBRARIES = (*DETECTOR_LIBRARIES, "xgboost")
DETECTOR = "detector"
MODEL_NAME = "network-intelligence-operational"
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "network-intelligence/analytics")


@dataclass(frozen=True)
class Operational:
    detector: Artifact
    approaches: dict[str, Approach]
    selected: str
    metadata: dict
    sha256: str  # do metadata.json, que registra o SHA-256 de todos os outros arquivos

    @property
    def approach(self) -> Approach:
        return self.approaches[self.selected]


def train_classifier(detector_folder: Path, dataset: Path, output: Path, grid=None) -> dict:
    """Treino nos alertas do treino do dataset do detector e escolhas na validacao. O teste nao e lido."""
    detector = load_artifact(detector_folder)
    if detector.metadata["training"]["simulation_run_id"] != _run_id(dataset):
        raise AnalyticsError("train-classifier exige o mesmo dataset usado no treino do detector")
    shares = detector.shares
    data = development_examples(detector, dataset, shares)
    selection = train_approaches(data["train"], data["validation"], **({"grid": grid} if grid else {}))
    _save(output, detector_folder, detector, selection, data, dataset)
    write_drift_reference(output, detector, dataset)
    return json.loads((output / METADATA).read_text(encoding="utf-8"))


def write_drift_reference(output: Path, detector: Artifact, dataset: Path) -> dict:
    """A distribuicao do periodo de treino, para o relatorio de drift. Fora do metadata.json: nao muda o
    SHA-256 do artefato e pode ser gerada depois, com o comando drift-reference."""
    metrics = load_metrics(dataset)
    limits = detector.shares.range(metrics.manifest, "train")
    hashes = file_hashes(dataset, metrics.manifest)
    return write_reference(output, metrics, detector.reference, limits, hashes)


def _save(
    output: Path, detector_folder: Path, detector: Artifact, selection: Selection, data, dataset
) -> None:
    output.mkdir(parents=True, exist_ok=True)
    (output / DETECTOR).mkdir(exist_ok=True)
    for name in (MODEL, METADATA):
        shutil.copyfile(detector_folder / name, output / DETECTOR / name)
    approaches = {}
    for name, approach in selection.approaches.items():
        files = approach.save(output) if hasattr(approach, "save") else {}
        approaches[name] = approach.describe() | {
            "files": {key: {"name": file, "sha256": _sha256(output / file)} for key, file in files.items()},
            "validation_macro_f1": approach.validation,
        }
    counts = {
        split: {stage: np.bincount(item.y, minlength=len(CLASSES)).tolist() for stage, item in stages.items()}
        for split, stages in data.items()
    }
    metadata = {
        "format": FORMAT,
        "version": VERSION,
        "name": MODEL_NAME,
        "detector": {
            "name": detector.selected.name,
            "sha256": _sha256(output / DETECTOR / MODEL),
            "metadata_sha256": _sha256(output / DETECTOR / METADATA),
        },
        "selected_approach": selection.selected,
        "approaches": approaches,
        "trials": selection.trials,
        "classes": list(CLASSES),
        "examples": {"classes": list(CLASSES), "counts": counts},
        "risk_policy": POLICY,
        "training": {
            "simulation_run_id": detector.metadata["training"]["simulation_run_id"],
            "sha256": file_hashes(dataset, _manifest(dataset)),
        },
        "shares": detector.metadata["shares"],
        "libraries": {name: version(name) for name in LIBRARIES},
    }
    text = json.dumps(metadata, ensure_ascii=False, indent=2)
    (output / METADATA).write_text(text + "\n", encoding="utf-8", newline="\n")


def load_operational(folder: Path) -> Operational:
    """Confere formato, bibliotecas e SHA-256 de todos os arquivos antes de abrir qualquer modelo."""
    try:
        metadata = json.loads((folder / METADATA).read_text(encoding="utf-8"))
        found, libraries = metadata["format"], metadata["libraries"]
        name = metadata["name"]
    except FileNotFoundError as exc:
        raise AnalyticsError(f"{folder}: falta {METADATA}. Gere o artefato com train-classifier") from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AnalyticsError(f"{folder}: {METADATA} ilegível ou em formato inesperado ({exc!r})") from exc
    if name != MODEL_NAME or found != FORMAT:
        raise AnalyticsError(f"{folder}: não é um artefato operacional no formato {FORMAT}. Treine de novo")
    different = [
        f"{item} {libraries.get(item)} (instalada: {version(item)})"
        for item in LIBRARIES
        if libraries.get(item) != version(item)
    ]
    if different:
        raise AnalyticsError(
            f"{folder}: artefato gerado com outras versões de bibliotecas: {', '.join(different)}. "
            "Instale requirements.txt ou treine de novo"
        )
    expected = {DETECTOR + "/" + MODEL: metadata["detector"]["sha256"]}
    expected[DETECTOR + "/" + METADATA] = metadata["detector"]["metadata_sha256"]
    for item in metadata["approaches"].values():
        expected |= {file["name"]: file["sha256"] for file in item["files"].values()}
    for path, digest in expected.items():
        if not (folder / path).is_file() or _sha256(folder / path) != digest:
            raise AnalyticsError(f"{folder}: {path} ausente ou diferente do registrado. Treine de novo")
    detector = load_artifact(folder / DETECTOR)
    approaches = {name: _restore(folder, item) for name, item in metadata["approaches"].items()}
    return Operational(
        detector, approaches, metadata["selected_approach"], metadata, _sha256(folder / METADATA)
    )


def _restore(folder: Path, item: dict) -> Approach:
    if item["name"] == "rules":
        approach = RulesApproach()
        approach.cuts = {stage: tuple(cut) for stage, cut in item["cuts"].items()}
    else:
        create = XgboostApproach if item["name"] == "xgboost" else FilteredApproach
        approach = create(item["structure"], **item["parameters"])
        approach.cuts = {stage: np.inf if cut is None else cut for stage, cut in item["cuts"].items()}
        approach.load(folder, {key: file["name"] for key, file in item["files"].items()})
    approach.validation = item["validation_macro_f1"]
    return approach


def analyze_period(
    operational: Operational,
    metrics: Metrics,
    limits,
    *,
    new_network: bool,
    events: list[Event] | None = None,
) -> tuple[Collected, list]:
    """Alertas com classe, risco e explicacoes nos dois momentos. O gabarito, se vier, so rotula."""
    collected = collect(operational.detector, metrics, limits, new_network=new_network, events=events)
    cases = [record.case for record in collected.records]
    results = []
    for record in collected.records:
        stages = {
            stage: assess_stage(operational, collected, record, stage, cases) for stage in record.case.moments
        }
        results.append((record, stages))
    return collected, results


def assess_stage(operational: Operational, collected: Collected, record, stage: str, cases) -> dict:
    case, scored = record.case, collected.scored
    risk = assess(scored, case, stage, cases)
    moment = case.moments[stage]
    if case.is_outage:
        text = outage_summary(case, moment.rows.size)
        explanations = [
            {
                "method": "rules",
                "stage": stage,
                "factors": [{"rule": "availability = 0", "measurements": int(moment.rows.size)}],
                "summary": text,
            }
        ]
        return {"classification": OUTAGE, "confidence": None, "risk": risk, "explanations": explanations}
    approach = operational.approach
    x = record.x[stage][None]
    predicted = approach.predict(x, stage)
    classification = CLASSES[int(predicted[0])]
    confidence = float(approach.confidence(x, stage, predicted)[0])
    source = str(approach.source(predicted)[0])
    detection = detection_factors(scored, moment.rows)
    if source == "shap":
        contributions = shap_values(approach, x, stage, predicted)[0]
        factors = shap_factors(contributions, x[0])
    else:
        factors = rule_factors(x[0], classification, approach.cuts[stage])
    explanations = [
        {
            "method": "seasonal_deviation",
            "stage": stage,
            "factors": detection,
            "summary": summary(detection, None),
        },
        {"method": source, "stage": stage, "factors": factors, "summary": summary(detection, classification)},
    ]
    return {
        "classification": classification,
        "confidence": None if np.isnan(confidence) else round(confidence, 4),
        "risk": risk,
        "explanations": explanations,
    }


def analysis_document(
    operational: Operational, folder: Path, *, new_network: bool, metrics: Metrics | None = None
) -> dict:
    """O conteudo de analysis.json. IDs deterministicos: a analise depende do artefato e do dataset."""
    metrics = metrics if metrics is not None else load_metrics(folder)
    manifest = metrics.manifest
    shares = operational.detector.shares
    if new_network:
        limits = shares.range(manifest, "after_train")
    else:
        limits = (manifest.start, manifest.end)
    _, results = analyze_period(operational, metrics, limits, new_network=new_network)
    hashes = sorted(file_hashes(folder, manifest).values())
    analysis_id = uuid.uuid5(NAMESPACE, "|".join([operational.sha256, *hashes, str(new_network)]))
    return {
        **analysis_header(operational, manifest, str(analysis_id), limits, new_network=new_network),
        "anomalies": [anomaly_entry(str(analysis_id), manifest, *result) for result in results],
    }


def model_version(operational: Operational) -> dict:
    return {
        "name": MODEL_NAME,
        "version": VERSION,
        "artifact_sha256": operational.sha256,
        "details": {
            "detector": operational.detector.selected.name,
            "detector_sha256": operational.metadata["detector"]["sha256"],
            "classifier": operational.selected,
            "cuts": operational.metadata["approaches"][operational.selected]["cuts"],
        },
    }


DETECTOR_METRICS = (
    "threshold",
    "precision",
    "recall",
    "f1",
    "average_precision",
    "event_recall",
    "median_delay_minutes",
    "alerts",
    "false_alerts",
    "false_alerts_per_cell_day",
)


def registration_document(operational: Operational) -> dict:
    """O que `register` envia: a identidade do artefato, o dataset de treino e as metricas da validacao.

    Tudo vem do metadata.json, gravado no treino: registrar nao rele o dataset nem refaz a validacao.
    """
    trained = operational.metadata["risk_policy"]["version"]
    if trained != POLICY["version"]:
        raise AnalyticsError(
            f"Artefato gerado com a política de risco {trained}, e este código aplica {POLICY['version']}. "
            "Treine de novo"
        )
    detector = operational.detector.metadata
    selected = detector["selected_detector"]
    metrics = detector["validation"]["detectors"][selected]
    approach = operational.metadata["approaches"][operational.selected]
    training = operational.metadata["training"]
    return {
        **model_version(operational),
        "training_dataset_sha256": dataset_sha256(training["sha256"]),
        "training_simulation_run_id": training["simulation_run_id"],
        "validation": {
            # O treino e a validacao: o que o modelo ja viu da simulacao do treino.
            "periods": {split: detector["periods"][split] for split in ("train", "validation")},
            "detector": {"name": selected}
            | {k: _plain(metrics[k]) for k in DETECTOR_METRICS if k in metrics},
            "classifier": {"name": operational.selected, "macro_f1": approach["validation_macro_f1"]},
        },
        "risk_policy_version": trained,
    }


def dataset_sha256(hashes: dict[str, str]) -> str:
    """SHA-256 do dataset inteiro: o da lista 'hash  arquivo' ordenada pelo nome, como a do sha256sum."""
    listing = "".join(f"{digest}  {name}\n" for name, digest in sorted(hashes.items()))
    return hashlib.sha256(listing.encode()).hexdigest()


def _plain(value):
    """NaN (metrica sem valor, como o atraso sem eventos detectados) vira nulo: JSON nao tem NaN."""
    return None if isinstance(value, float) and np.isnan(value) else value


def reference_document(operational: Operational, cells) -> dict | None:
    """Valor esperado por hora local, para a faixa dos graficos. None se nenhuma celula esta na referencia."""
    reference = operational.detector.reference
    known = [position for position, code in enumerate(reference.cells) if code in set(cells)]

    def by_indicator(values: np.ndarray) -> dict[str, list[float | None]]:
        return {
            name: [None if np.isnan(value) else round(float(value), 4) for value in values[:, column]]
            for column, name in enumerate(INDICATORS)
        }

    if not known:
        return None
    return {
        "model_version": model_version(operational),
        "timezone": operational.detector.metadata["training"]["timezone"],
        "cells": [
            {
                "cell_code": reference.cells[position],
                "median": by_indicator(reference.median[position]),
                "scale": by_indicator(reference.scale[position]),
            }
            for position in known
        ],
    }


def analysis_header(
    operational: Operational, manifest: Manifest, analysis_id: str, limits, *, new_network: bool
) -> dict:
    """Tudo da analise, menos as anomalias. Igual para o arquivo e para as mensagens do streaming."""
    return {
        "format": FORMAT,
        "id": analysis_id,
        "model_version": model_version(operational),
        "simulation_run_id": manifest.simulation_run_id,
        "risk_policy_version": POLICY["version"],
        "new_network": new_network,
        "started_at": isoformat(limits[0]),
        "ended_at": isoformat(limits[1]),
    }


def anomaly_entry(analysis_id: str, manifest: Manifest, record, stages: dict[str, dict]) -> dict:
    """Uma anomalia com as avaliacoes de `stages`, como em assess_stage."""
    case = record.case
    cell, start = manifest.cells[case.cell], isoformat(case.start)
    return {
        "id": str(uuid.uuid5(uuid.UUID(analysis_id), f"{cell}|{case.rule}|{start}")),
        "cell_code": cell,
        "rule": case.rule,
        "started_at": start,
        "confirmed_at": isoformat(case.confirmed),
        "ended_at": isoformat(case.end),
        "max_score": collected_scores(record, stages),
        "assessments": [
            {
                "stage": stage,
                "assessed_at": isoformat(result["risk"].time),
                "classification": result["classification"],
                "confidence": result["confidence"],
                "score": result["risk"].score,
                "severity": result["risk"].severity,
                "components": result["risk"].components,
            }
            for stage, result in stages.items()
        ],
        "explanations": [item for result in stages.values() for item in result["explanations"]],
    }


def collected_scores(record, stages) -> float | None:
    if record.case.is_outage:
        return None
    return round(float(record.x["final" if "final" in record.x else "confirmation"][-3]), 4)


def risk_check(collected: Collected, results: list, events: list[Event], limits) -> dict:
    """Verificacao da politica no momento final: Spearman com a severidade, faixas e 20 maiores."""
    final = [(record, stages["final"]["risk"]) for record, stages in results if "final" in stages]
    final = [
        (record, risk) for record, risk in final if not record.case.is_outage and record.label is not None
    ]
    real = [
        (record.event.severity, risk.score)
        for record, risk in final
        if record.label != NORMAL and record.event
    ]
    correlation = float(spearmanr(*zip(*real, strict=True)).statistic) if len(real) > 2 else None
    bands = {}
    for record, risk in final:
        kind = "real" if record.label != NORMAL else "false"
        bands.setdefault(risk.severity, {"real": 0, "false": 0})[kind] += 1
    ranked = sorted(final, key=lambda item: (-item[1].score, item[0].case.start))[:20]
    return {
        "alerts": len(final),
        "spearman_score_severity": correlation,
        "real_alerts_used": len(real),
        "bands": {name: bands.get(name, {"real": 0, "false": 0}) for name, _ in POLICY["bands"]},
        "top20_real": sum(record.label != NORMAL for record, _ in ranked),
    }


def _manifest(dataset: Path):
    return read_manifest(dataset)


def _run_id(dataset: Path) -> str:
    return _manifest(dataset).simulation_run_id


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_analysis(document: dict, output: Path) -> Path:
    output.mkdir(parents=True, exist_ok=True)
    path = output / "analysis.json"
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path
