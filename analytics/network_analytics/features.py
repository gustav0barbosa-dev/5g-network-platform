"""Features sem vazamento: a referencia vem do treino, e as janelas so olham para tras."""

import warnings
from dataclasses import dataclass

import numpy as np

from network_analytics.dataset import INDICATORS, MINUTE, Metrics
from network_analytics.errors import AnalyticsError

SMOOTHING = 30 * MINUTE
MIN_GROUP = 12
# Menor desvio tratado como uma unidade de ruido, na unidade de cada indicador. Evita que um grupo quase
# constante transforme qualquer oscilacao em um z-score enorme.
MIN_SCALE = np.array([0.5, 0.5, 10, 1.5, 0.5, 0.01, 1, 5, 0.3])
# Alem disso, mais desvio nao traz informacao nova, e um pico isolado dominaria a media de 30 minutos.
Z_LIMIT = 10.0
MAD_TO_STD = 1.4826


@dataclass(frozen=True)
class SeasonalReference:
    """Mediana e escala por celula e hora local, separando dias uteis e fim de semana."""

    cells: tuple[str, ...]
    median: np.ndarray  # celula x 48 grupos x indicador
    scale: np.ndarray

    def lookup(self, metrics: Metrics) -> tuple[np.ndarray, np.ndarray]:
        """Mediana e escala esperadas para cada medicao."""
        known = {code: position for position, code in enumerate(self.cells)}
        present = np.unique(metrics.cell)
        codes = [metrics.manifest.cells[cell] for cell in present]
        if missing := [code for code in codes if code not in known]:
            raise AnalyticsError(
                f"Células sem referência sazonal: {', '.join(missing)}. "
                "Se os dados são de outra rede, use --new-network"
            )
        position = np.full(len(metrics.manifest.cells), -1)
        position[present] = [known[code] for code in codes]
        rows = position[metrics.cell], metrics.hour_group
        return self.median[rows], self.scale[rows]


def fit_reference(metrics: Metrics) -> SeasonalReference:
    """Recebe somente medicoes do periodo de referencia. Nao usa rotulos."""
    metrics = metrics.select(~metrics.is_outage)
    shape = (len(metrics.manifest.cells), 48, len(INDICATORS))
    median, scale = np.full(shape, np.nan), np.full(shape, np.nan)
    with_data = []
    for cell, rows in metrics.cell_slices():
        with_data.append(cell)
        values, groups = metrics.values[rows], metrics.hour_group[rows]
        whole = _robust(values, minimum=1)
        by_hour = [_robust(values[groups % 24 == hour]) for hour in range(24)]
        for group in range(48):
            center, spread = _robust(values[groups == group])
            for fallback in (by_hour[group % 24], whole):
                unknown = np.isnan(center)
                center = np.where(unknown, fallback[0], center)
                spread = np.where(unknown, fallback[1], spread)
            median[cell, group], scale[cell, group] = center, np.maximum(spread, MIN_SCALE)
    if not with_data:
        raise AnalyticsError("Não há medições no período de referência")
    cells = tuple(metrics.manifest.cells[cell] for cell in with_data)
    return SeasonalReference(cells, median[with_data], scale[with_data])


def _robust(values: np.ndarray, minimum: int = MIN_GROUP) -> tuple[np.ndarray, np.ndarray]:
    """Mediana e MAD por indicador; NaN onde ha menos de `minimum` medicoes conhecidas."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # indicador todo nulo: o resultado ja e NaN
        median = np.nanmedian(values, axis=0) if len(values) else np.full(values.shape[1], np.nan)
        mad = np.nanmedian(np.abs(values - median), axis=0) if len(values) else median
    few = (~np.isnan(values)).sum(axis=0) < minimum
    return np.where(few, np.nan, median), np.where(few, np.nan, MAD_TO_STD * mad)


@dataclass(frozen=True)
class FeatureSet:
    """Medicoes disponiveis (sem outage) e suas features. Desvio desconhecido e NaN."""

    metrics: Metrics
    smooth: np.ndarray  # z-score sazonal medio dos ultimos 30 minutos
    expected: np.ndarray  # mediana sazonal, para explicar a deteccao


@dataclass(frozen=True)
class Carry:
    """Somas e contagens por celula das medicoes ja descartadas, para as janelas continuarem de onde pararam.

    As medias saem de somas acumuladas desde o inicio da celula. Retomar a soma, em vez de recomeca-la, da o
    mesmo resultado da serie inteira ate o ultimo bit.
    """

    total: np.ndarray  # celula x indicador
    count: np.ndarray

    @classmethod
    def empty(cls, cells: int) -> "Carry":
        return cls(np.zeros((cells, len(INDICATORS))), np.zeros((cells, len(INDICATORS))))


def build_features(metrics: Metrics, reference: SeasonalReference, carry: Carry | None = None) -> FeatureSet:
    metrics = metrics.select(~metrics.is_outage)
    z, median = seasonal_deviation(metrics, reference)
    return FeatureSet(metrics, trailing_mean(metrics, z, SMOOTHING, carry), median)


def seasonal_deviation(metrics: Metrics, reference: SeasonalReference) -> tuple[np.ndarray, np.ndarray]:
    """z-score sazonal limitado, e a mediana esperada."""
    median, scale = reference.lookup(metrics)
    return np.clip((metrics.values - median) / scale, -Z_LIMIT, Z_LIMIT), median


def advance_carry(carry: Carry, dropped: Metrics, reference: SeasonalReference) -> Carry:
    """Soma ao carry as medicoes mais antigas de cada celula, que deixam de ser guardadas."""
    total, count = carry.total.copy(), carry.count.copy()
    dropped = dropped.select(~dropped.is_outage)
    if len(dropped):
        z, _ = seasonal_deviation(dropped, reference)
        for cell, rows in dropped.cell_slices():
            sums, counts = _cumulative(z[rows], total[cell], count[cell])
            total[cell], count[cell] = sums[-1], counts[-1]
    return Carry(total, count)


def trailing_mean(metrics: Metrics, values: np.ndarray, width: int, carry: Carry | None = None) -> np.ndarray:
    """Media dos valores conhecidos em (t - width, t], na mesma celula. Janela de tempo, e nao de linhas."""
    result = np.full(values.shape, np.nan)
    for cell, rows in metrics.cell_slices():
        time, block = metrics.time[rows], values[rows]
        first = np.searchsorted(time, time - width, side="right")
        start = (carry.total[cell], carry.count[cell]) if carry else (0, 0)
        result[rows] = _window_mean(block, first, np.arange(1, time.size + 1), *start)[0]
    return result


def previous_stats(metrics: Metrics, width: int, minimum: int) -> tuple[np.ndarray, np.ndarray]:
    """Media e desvio padrao em [t - width, t), sem a medicao atual; NaN com menos de `minimum` valores."""
    mean, deviation = np.full(metrics.values.shape, np.nan), np.full(metrics.values.shape, np.nan)
    for _, rows in metrics.cell_slices():
        time, block = metrics.time[rows], metrics.values[rows]
        first, last = np.searchsorted(time, time - width, side="left"), np.arange(time.size)
        # Centrar reduz o erro de arredondamento das somas; o centro e fixo para nao depender do futuro.
        centered = block - _CENTER
        average, count = _window_mean(centered, first, last)
        square, _ = _window_mean(centered**2, first, last)
        enough = count >= minimum
        mean[rows] = np.where(enough, average + _CENTER, np.nan)
        deviation[rows] = np.where(enough, np.sqrt(np.maximum(0, square - average**2)), np.nan)
    return mean, deviation


_CENTER = np.array([-90, 18, 500, 75, 13, 0, 40, 160, 98])


def _cumulative(block: np.ndarray, total=0, count=0) -> tuple[np.ndarray, np.ndarray]:
    """Somas e contagens dos valores conhecidos antes de cada linha, a partir de `total` e `count`."""
    known = ~np.isnan(block)
    shape = (block.shape[0] + 1, *block.shape[1:])
    sums, counts = np.empty(shape), np.empty(shape)
    sums[0], counts[0] = total, count
    sums[1:], counts[1:] = np.where(known, block, 0), known
    return np.cumsum(sums, axis=0), np.cumsum(counts, axis=0)


def _window_mean(
    block: np.ndarray, first: np.ndarray, last: np.ndarray, start_total=0, start_count=0
) -> tuple[np.ndarray, np.ndarray]:
    """Media dos valores conhecidos nas linhas [first, last). Somas acumuladas a partir do inicio da celula:
    o resultado de uma linha nao depende das linhas seguintes nem de outras celulas."""
    total, count = _cumulative(block, start_total, start_count)
    number = count[last] - count[first]
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(number > 0, (total[last] - total[first]) / number, np.nan), number
