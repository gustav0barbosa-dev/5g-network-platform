"""Perturbacoes normais: oscilacoes curtas, aumentos de trafego e medicoes perdidas.

Nao sao anomalias e nao entram no gabarito. Cada uma tem fluxo aleatorio proprio por celula e nao consulta os
eventos: a mesma seed produz as mesmas perturbacoes, haja ou nao degradacoes.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from enum import StrEnum

import numpy as np

from network_simulator.config import DisturbanceConfig, SimulationConfig
from network_simulator.events import Event
from network_simulator.streams import stream


class DisturbanceType(StrEnum):
    LOSS_SPIKE = "loss_spike"
    LATENCY_SPIKE = "latency_spike"
    SINR_DIP = "sinr_dip"
    TRAFFIC_SURGE = "traffic_surge"


@dataclass(frozen=True)
class Disturbance:
    """Perturbacao nas medicoes [start, end), contadas a partir do inicio do periodo."""

    kind: DisturbanceType
    magnitude: float
    start: int
    end: int


@dataclass(frozen=True)
class CellDisturbances:
    items: tuple[Disturbance, ...]
    missing: np.ndarray  # por medicao: True se a linha nao deve existir no arquivo

    def effect(self, kind: DisturbanceType) -> np.ndarray:
        """Magnitude por medicao. Onde duas do mesmo tipo se cruzam vale a maior, e nao a soma."""
        result = np.zeros(self.missing.size)
        for item in self.items:
            if item.kind is kind:
                window = slice(item.start, item.end)
                result[window] = np.maximum(result[window], item.magnitude)
        return result


def plan_disturbances(
    config: SimulationConfig, cell_code: str, events: Iterable[Event] = ()
) -> CellDisturbances:
    settings = config.disturbances
    items: list[Disturbance] = []
    for kind in DisturbanceType:
        if settings and (spec := getattr(settings, kind)):
            items += _draw(config, cell_code, kind, spec)
    items.sort(key=lambda item: (item.start, item.kind))

    missing = np.zeros(config.steps, dtype=bool)
    if settings and settings.missing:
        draw = stream(config.seed, cell_code, "disturbance:missing").random(config.steps)
        missing = draw < settings.missing.fraction
        # Unica concessao aos eventos, e restrita a janela deles: um evento sem nenhuma medicao estaria no
        # gabarito sem existir nos dados.
        for event in events:
            if missing[event.start : event.end].all():
                missing[event.start + int(np.argmax(draw[event.start : event.end]))] = False
    return CellDisturbances(tuple(items), missing)


def _draw(
    config: SimulationConfig, cell_code: str, kind: DisturbanceType, spec: DisturbanceConfig
) -> list[Disturbance]:
    rng = stream(config.seed, cell_code, f"disturbance:{kind}")
    interval, steps = config.interval_minutes, config.steps
    shortest = max(1, -(-spec.duration_minutes.min // interval))
    longest = max(shortest, spec.duration_minutes.max // interval)
    # Um sorteio por medicao, e nao o total do periodo: os inicios ficam independentes entre si.
    starts = np.flatnonzero(rng.random(steps) < spec.per_day * interval / 1440)
    durations = rng.integers(shortest, longest + 1, size=steps)
    magnitudes = np.round(rng.uniform(spec.magnitude.min, spec.magnitude.max, size=steps), 4)
    return [
        Disturbance(kind, float(magnitudes[start]), int(start), min(int(start + durations[start]), steps))
        for start in starts
    ]
