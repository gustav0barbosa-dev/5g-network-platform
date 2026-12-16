"""Planeja quais degradacoes cada celula sofre, sem sobreposicao."""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime

import numpy as np

from network_simulator.config import EventType, RandomEvents, SimulationConfig
from network_simulator.errors import SimulatorError
from network_simulator.streams import stream

MAX_EVENTS = 10_000  # limite da API por simulacao


@dataclass(frozen=True)
class Event:
    """Degradacao nas medicoes [start, end), contadas a partir do inicio do periodo."""

    cell_code: str
    event_type: EventType
    severity: float
    start: int
    end: int

    @property
    def steps(self) -> int:
        return self.end - self.start


def plan_events(config: SimulationConfig) -> dict[str, list[Event]]:
    codes = config.cells.codes
    total = len(config.events.explicit) + len(codes) * sum(
        spec.count_per_cell for spec in config.events.random
    )
    if total > MAX_EVENTS:
        raise SimulatorError(f"A configuração gera {total} eventos; o máximo é {MAX_EVENTS}")

    # Os sorteados vem primeiro e ignoram os explicitos: se desviassem deles, acrescentar um evento explicito
    # mudaria de lugar os sorteados, alterando valores fora da janela do evento novo.
    plan = {code: _draw_events(config, code) for code in codes}
    for event in _explicit_events(config):
        for other in plan[event.cell_code]:
            if event.start < other.end and other.start < event.end:
                raise SimulatorError(
                    f"Eventos sobrepostos na célula {event.cell_code}: "
                    f"{_describe(config, event)} e {_describe(config, other)}"
                )
        plan[event.cell_code].append(event)
    return {code: sorted(events, key=lambda event: event.start) for code, events in plan.items()}


def _explicit_events(config: SimulationConfig) -> Iterable[Event]:
    for item in config.events.explicit:
        name = f"{item.event_type} em {item.cell_code}"
        if item.cell_code not in config.cells.codes:
            raise SimulatorError(f"Evento {name}: a célula não existe nesta configuração")
        start, end = (_to_step(config, value, name) for value in (item.started_at, item.ended_at))
        if start < 0 or end > config.steps:
            raise SimulatorError(f"Evento {name}: fora do período simulado")
        yield Event(item.cell_code, item.event_type, item.severity, start, end)


def _to_step(config: SimulationConfig, instant: datetime, name: str) -> int:
    step, remainder = divmod(instant - config.start, config.interval)
    if remainder:
        raise SimulatorError(
            f"Evento {name}: {instant.isoformat()} não está alinhado às medições, "
            f"feitas a cada {config.interval_minutes} min a partir de {config.start.isoformat()}"
        )
    return step


def _draw_events(config: SimulationConfig, cell_code: str) -> list[Event]:
    events: list[Event] = []
    free = np.ones(config.steps, dtype=bool)
    for position, spec in enumerate(config.events.random):
        shortest, longest = _duration_in_steps(config, spec)
        for number in range(spec.count_per_cell):
            # Um fluxo por evento: acrescentar um ao fim da lista nao muda os que ja existiam.
            rng = stream(config.seed, cell_code, f"event:{position}:{number}")
            steps = int(rng.integers(shortest, longest + 1))
            severity = float(
                np.clip(
                    round(rng.uniform(spec.severity.min, spec.severity.max), 4),
                    spec.severity.min,
                    spec.severity.max,
                )
            )
            starts = _free_starts(free, steps)
            if not starts.size:
                minutes = steps * config.interval_minutes
                raise SimulatorError(
                    f"Não há espaço para {spec.event_type} de {minutes} min na célula {cell_code}. "
                    "Reduza a quantidade ou a duração dos eventos, ou aumente duration_days"
                )
            start = int(rng.choice(starts))
            free[start : start + steps] = False
            events.append(Event(cell_code, spec.event_type, severity, start, start + steps))
    return events


def _duration_in_steps(config: SimulationConfig, spec: RandomEvents) -> tuple[int, int]:
    interval = config.interval_minutes
    shortest, longest = -(-spec.duration_minutes.min // interval), spec.duration_minutes.max // interval
    if shortest > longest:
        raise SimulatorError(
            f"{spec.event_type}: nenhuma duração entre {spec.duration_minutes.min} e "
            f"{spec.duration_minutes.max} min é múltipla do intervalo de {interval} min"
        )
    return shortest, longest


def _free_starts(free: np.ndarray, steps: int) -> np.ndarray:
    """Posicoes em que cabem `steps` medicoes livres seguidas."""
    if steps > free.size:
        return np.array([], dtype=int)
    count = np.concatenate([[0], np.cumsum(free)])
    return np.flatnonzero(count[steps:] - count[:-steps] == steps)


def _describe(config: SimulationConfig, event: Event) -> str:
    start, end = (config.start + step * config.interval for step in (event.start, event.end))
    return f"{event.event_type} ({start:%Y-%m-%dT%H:%MZ} a {end:%Y-%m-%dT%H:%MZ})"
