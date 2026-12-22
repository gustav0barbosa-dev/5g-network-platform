"""Drift dos dados: a distribuicao de um periodo novo contra a do periodo de treino do modelo.

Duas familias de variaveis:
- indicator: o valor medido de cada indicador, sem as medicoes em outage;
- feature: o desvio sazonal suavizado de cada indicador, que e a entrada do detector.

Duas metricas por variavel:
- PSI, nos decis do treino. Mede quanto a massa mudou de faixa. Alerta a partir de 0,2;
- Kolmogorov-Smirnov: a maior distancia entre as distribuicoes acumuladas, contra uma amostra fixa do treino.
  O valor-p sai junto, mas com dezenas de milhares de medicoes qualquer diferenca e "significativa": o alerta
  e pela distancia.

A referencia e calculada uma vez, no treino, e gravada ao lado do artefato (drift-reference.json). So JSON:
abrir o arquivo nao executa nada.
"""

import json
from pathlib import Path

import numpy as np
from scipy.stats import ks_2samp

from network_analytics.dataset import INDICATORS, Metrics, file_hashes, in_range, isoformat, read_manifest
from network_analytics.detectors import SEED
from network_analytics.errors import AnalyticsError
from network_analytics.features import SeasonalReference, build_features

REFERENCE = "drift-reference.json"
FORMAT = 1
BINS = 10
SAMPLE = 2000  # amostra do treino guardada para o KS
CURRENT_SAMPLE = 50_000  # limite do periodo novo, para o KS nao pesar
EPSILON = 1e-4  # fracao minima por faixa no PSI, para faixa vazia nao dar infinito
PSI_THRESHOLD = 0.2
KS_THRESHOLD = 0.15
KINDS = ("indicator", "feature")


def variables(
    metrics: Metrics, reference: SeasonalReference | None, limits: tuple[int, int]
) -> dict[tuple[str, str], np.ndarray]:
    """Os valores de cada variavel no periodo, sem NaN. Sem `reference` (rede fora do treino), so indicadores.

    As features sao calculadas na serie inteira e so depois cortadas: a media movel do inicio do periodo usa
    as medicoes anteriores, como no detector.
    """
    result = {}
    available = metrics.select(~metrics.is_outage)
    inside = in_range(available.time, limits)
    for column, name in enumerate(INDICATORS):
        values = available.values[inside, column]
        result[("indicator", name)] = values[~np.isnan(values)]
    if reference is not None:
        features = build_features(metrics, reference)
        feature_inside = in_range(features.metrics.time, limits)
        for column, name in enumerate(INDICATORS):
            values = features.smooth[feature_inside, column]
            result[("feature", name)] = values[~np.isnan(values)]
    return result


def reference_profile(metrics: Metrics, reference: SeasonalReference, limits: tuple[int, int]) -> dict:
    """Decis, fracao por faixa e uma amostra fixa de cada variavel no periodo de treino."""
    profile = {}
    rng = np.random.default_rng(SEED)
    for (kind, name), values in variables(metrics, reference, limits).items():
        if values.size < BINS:
            continue
        edges = np.unique(np.quantile(values, np.linspace(0, 1, BINS + 1)[1:-1]))
        sample = np.sort(rng.choice(values, min(SAMPLE, values.size), replace=False))
        profile[f"{kind}:{name}"] = {
            "count": int(values.size),
            "edges": _round(edges),
            "shares": _round(_shares(values, edges)),
            "sample": _round(sample),
        }
    return profile


def write_reference(
    folder: Path, metrics: Metrics, reference: SeasonalReference, limits, dataset_sha256: dict
) -> dict:
    content = {
        "format": FORMAT,
        "period": [isoformat(limits[0]), isoformat(limits[1])],
        "simulation_run_id": metrics.manifest.simulation_run_id,
        "dataset_sha256": dataset_sha256,
        "thresholds": {"psi": PSI_THRESHOLD, "ks": KS_THRESHOLD},
        "variables": reference_profile(metrics, reference, limits),
    }
    text = json.dumps(content, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    (folder / REFERENCE).write_text(text + "\n", encoding="utf-8", newline="\n")
    return content


def load_reference(folder: Path) -> dict:
    path = folder / REFERENCE
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        if content["format"] != FORMAT:
            raise AnalyticsError(f"{path}: formato {content['format']}; esta versão lê o {FORMAT}")
        content["variables"], content["period"]
    except FileNotFoundError as exc:
        raise AnalyticsError(
            f"{folder}: falta {REFERENCE}. Gere-o com o comando drift-reference e o dataset do treino"
        ) from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise AnalyticsError(f"{path}: arquivo ilegível ({exc!r})") from exc
    return content


def check_dataset(folder: Path, training: dict) -> None:
    """O dataset informado precisa ser o do treino, arquivo por arquivo."""
    manifest = read_manifest(folder)
    if (
        manifest.simulation_run_id != training["simulation_run_id"]
        or file_hashes(folder, manifest) != training["sha256"]
    ):
        raise AnalyticsError(f"{folder} não é o dataset do treino deste artefato")


def compare(profile: dict, current: dict[tuple[str, str], np.ndarray]) -> list[dict]:
    """PSI e KS de cada variavel presente nos dois lados, em ordem de tipo e nome."""
    rng = np.random.default_rng(SEED)
    results = []
    for kind in KINDS:
        for name in INDICATORS:
            stored, values = profile["variables"].get(f"{kind}:{name}"), current.get((kind, name))
            if stored is None or values is None or values.size < BINS:
                continue
            if values.size > CURRENT_SAMPLE:
                values = rng.choice(values, CURRENT_SAMPLE, replace=False)
            edges, shares = np.array(stored["edges"]), np.array(stored["shares"])
            observed = _shares(values, edges)
            expected, observed = np.maximum(shares, EPSILON), np.maximum(observed, EPSILON)
            psi = float(np.sum((observed - expected) * np.log(observed / expected)))
            test = ks_2samp(np.array(stored["sample"]), values)
            common = {
                "kind": kind,
                "variable": name,
                "reference_count": stored["count"],
                "current_count": int(values.size),
            }
            thresholds = profile.get("thresholds", {"psi": PSI_THRESHOLD, "ks": KS_THRESHOLD})
            results.append(common | _result("psi", psi, None, thresholds["psi"]))
            results.append(
                common | _result("ks", float(test.statistic), float(test.pvalue), thresholds["ks"])
            )
    return results


def _result(metric: str, value: float, p_value: float | None, threshold: float) -> dict:
    value = round(max(value, 0.0), 6)
    return {
        "metric": metric,
        "value": value,
        "p_value": p_value,
        "threshold": threshold,
        "alert": value >= threshold,
    }


def _shares(values: np.ndarray, edges: np.ndarray) -> np.ndarray:
    counts = np.bincount(np.searchsorted(edges, values, side="right"), minlength=edges.size + 1)
    return counts / values.size


def _round(values: np.ndarray) -> list[float]:
    return [float(f"{value:.6g}") for value in values]
