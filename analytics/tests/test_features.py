import numpy as np
import pytest
from conftest import Builder, micros

from network_analytics import features
from network_analytics.dataset import INDICATORS, MINUTE, load_metrics
from network_analytics.errors import AnalyticsError
from network_analytics.features import build_features, fit_reference, previous_stats, trailing_mean

PRB = INDICATORS.index("prb_utilization")
HANDOVER = INDICATORS.index("handover_success_rate")


def train_rows(metrics):
    return metrics.select(metrics.time < metrics.manifest.boundary(0.6))


def single_cell(tmp_path, change=None, **options):
    builder = Builder(cells=1, **options)
    if change:
        change(builder)
    return load_metrics(builder.save(tmp_path))


def test_window_uses_time_and_not_row_count(tmp_path):
    def change(builder):
        builder.values["CELL-001"][:, PRB] = np.arange(builder.steps)
        builder.missing = {("CELL-001", 4), ("CELL-001", 5), ("CELL-001", 6)}

    metrics = single_cell(tmp_path, change, interval=10, days=2)
    smooth = trailing_mean(metrics, metrics.values, 30 * MINUTE)[:, PRB]
    # Minutos 0, 10, 20, 30, [40, 50, 60 ausentes], 70, 80. Janela (t - 30, t]: no maximo 3 medicoes.
    assert smooth[:6].tolist() == [0, 0.5, 1, 2, 7, 7.5]


def test_outage_never_enters_a_window(tmp_path):
    def change(builder):
        builder.values["CELL-001"][:, PRB] = np.arange(builder.steps)
        builder.add_event("CELL-001", "outage", 3, 5)

    metrics = single_cell(tmp_path, change, interval=10, days=2)
    metrics = metrics.select(~metrics.is_outage)
    smooth = trailing_mean(metrics, metrics.values, 30 * MINUTE)[:, PRB]
    # A medicao 5 so alcanca a propria; as medicoes 3 e 4 sumiram, e a 2 ficou exatamente 30 minutos atras.
    assert smooth[:5].tolist() == [0, 0.5, 1, 5, 5.5]


def test_windows_do_not_cross_cells(tmp_path):
    builder = Builder(cells=2, days=2)
    builder.values["CELL-001"][:, PRB] = 1000
    metrics = load_metrics(builder.save(tmp_path))
    first = np.flatnonzero(metrics.cell == 1)[0]
    assert trailing_mean(metrics, metrics.values, 30 * MINUTE)[first, PRB] == metrics.values[first, PRB]
    assert np.isnan(previous_stats(metrics, 1440 * MINUTE, 1)[0][first]).all()


def test_previous_stats_match_numpy_and_exclude_the_current_row(tmp_path):
    metrics = single_cell(tmp_path, lambda b: b.missing.add(("CELL-001", 50)), days=3)
    mean, deviation = previous_stats(metrics, 1440 * MINUTE, 12)
    assert np.isnan(mean[11]).all()
    for row in (12, 60, 150, len(metrics) - 1):
        now = metrics.time[row]
        window = (metrics.time >= now - 1440 * MINUTE) & (metrics.time < now)
        np.testing.assert_allclose(mean[row], metrics.values[window].mean(axis=0))
        np.testing.assert_allclose(deviation[row], metrics.values[window].std(axis=0), rtol=1e-6)


def test_reference_is_the_median_of_cell_hour_and_day_type(tmp_path):
    builder = Builder(cells=2, days=20)
    metrics = load_metrics(builder.save(tmp_path))
    reference = fit_reference(metrics)
    for cell, group in ((0, 9), (1, 24 + 9)):
        sample = metrics.values[(metrics.cell == cell) & (metrics.hour_group == group)]
        assert len(sample) >= 12
        median = np.median(sample, axis=0)
        np.testing.assert_allclose(reference.median[cell, group], median)
        mad = 1.4826 * np.median(np.abs(sample - median), axis=0)
        np.testing.assert_allclose(reference.scale[cell, group], np.maximum(mad, features.MIN_SCALE))


def test_small_groups_use_a_wider_reference(tmp_path):
    # 8 dias a partir de segunda, uma medicao por hora: 6 dias uteis e 2 de fim de semana por hora.
    metrics = single_cell(tmp_path / "a", days=8, interval=60)
    reference = fit_reference(metrics)
    np.testing.assert_allclose(reference.median[0, 9], np.median(metrics.values, axis=0))

    # 14 dias: 14 medicoes por hora, mas so 10 em dias uteis e 4 no fim de semana.
    metrics = single_cell(tmp_path / "b", days=14, interval=60)
    reference = fit_reference(metrics)
    expected = np.median(metrics.values[metrics.hour_group % 24 == 9], axis=0)
    np.testing.assert_allclose(reference.median[0, 9], expected)
    np.testing.assert_allclose(reference.median[0, 33], expected)


def test_constant_indicator_gives_no_infinity_or_nan(tmp_path):
    def change(builder):
        builder.values["CELL-001"][:, PRB] = 40
        builder.values["CELL-001"][-1, PRB] = 99

    metrics = single_cell(tmp_path, change)
    result = build_features(metrics, fit_reference(train_rows(metrics))).smooth[:, PRB]
    assert np.isfinite(result).all()
    assert result[:-1].max() == 0
    assert 0 < result[-1] <= features.Z_LIMIT


def test_null_handover_is_unknown_and_not_zero(tmp_path):
    def change(builder):
        builder.values["CELL-001"][::2, HANDOVER] = np.nan
        builder.values["CELL-001"][100:110, HANDOVER] = np.nan

    metrics = single_cell(tmp_path, change)
    result = build_features(metrics, fit_reference(train_rows(metrics))).smooth
    assert np.isnan(result[105, HANDOVER])
    assert np.isfinite(result[:, :HANDOVER]).all()
    # Com a medicao anterior conhecida, o desvio dela continua valendo dentro da janela.
    np.testing.assert_allclose(result[52, HANDOVER], result[51, HANDOVER])


def test_indicator_that_is_always_null_stays_unknown(tmp_path):
    def change(builder):
        builder.values["CELL-001"][:, HANDOVER] = np.nan

    metrics = single_cell(tmp_path, change)
    result = build_features(metrics, fit_reference(train_rows(metrics))).smooth
    assert np.isnan(result[:, HANDOVER]).all()
    assert np.isfinite(result[:, :HANDOVER]).all()


def test_cells_without_reference_have_a_clear_error(builder, tmp_path):
    metrics = load_metrics(builder.save(tmp_path))
    reference = fit_reference(metrics.select(metrics.cell < 2))
    with pytest.raises(AnalyticsError, match="CELL-003.*--new-network"):
        build_features(metrics, reference)


def test_outage_rows_are_not_in_the_reference(tmp_path):
    def change(builder):
        builder.add_event("CELL-001", "outage", 100, 120)
        # Valores absurdos que so apareceriam se a medicao em outage fosse usada.
        builder.values["CELL-001"][100:120] = 1e9

    metrics = single_cell(tmp_path, change)
    clean = metrics.select(~metrics.is_outage)
    np.testing.assert_array_equal(fit_reference(metrics).median, fit_reference(clean).median)
    assert len(build_features(metrics, fit_reference(metrics)).metrics) == len(clean)


def test_cutting_the_dataset_changes_no_earlier_feature(builder, tmp_path):
    complete = load_metrics(builder.save(tmp_path))
    reference = fit_reference(train_rows(complete))
    everything = build_features(complete, reference)
    for step in (600, 767, 901):
        cut = build_features(complete.select(complete.time <= micros(step)), reference)
        earlier = everything.metrics.time <= micros(step)
        np.testing.assert_array_equal(cut.smooth, everything.smooth[earlier])
