"""Modelo dos indicadores. Formulas, unidades e simplificacoes: simulator/README.md"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from functools import cached_property
from zoneinfo import ZoneInfo

import numpy as np

from network_simulator.config import EventType, SimulationConfig
from network_simulator.disturbances import CellDisturbances, DisturbanceType
from network_simulator.events import Event
from network_simulator.streams import ar1, stream

# Casas decimais gravadas. Arredondar aqui garante que CSV e Parquet tenham os mesmos valores.
DECIMALS = {
    "rsrp": 2,
    "sinr": 2,
    "throughput_dl": 2,
    "throughput_ul": 2,
    "latency_ms": 2,
    "packet_loss": 3,
    "prb_utilization": 2,
    "handover_success_rate": 2,
    "availability": 2,
}

RAMP = 0.25  # fracao do evento gasta na subida, e outra igual na descida
CONGESTION_DEMAND = 0.8
SURGE_LIMIT = 0.72  # um aumento normal de trafego, sozinho, nao leva a celula alem desta demanda
HIGH_LOAD = 0.8  # ocupacao a partir da qual as filas crescem


@dataclass(frozen=True)
class CellProfile:
    cell_code: str
    latitude: float
    longitude: float
    max_users: int
    peak_dl: float  # Mbps por usuario, com sinal otimo e celula vazia
    peak_ul: float
    mean_load: float  # fracao media da capacidade
    peak_shift: float  # horas de adiantamento ou atraso do pico
    rsrp: float
    sinr: float
    base_latency: float
    base_loss: float
    handover_failure: float  # %
    handover_rate: float  # tentativas por usuario e por minuto


def make_profile(config: SimulationConfig, cell_code: str) -> CellProfile:
    rng = stream(config.seed, cell_code, "profile")
    return CellProfile(
        cell_code=cell_code,
        latitude=round(config.region.latitude + rng.uniform(-0.1, 0.1), 6),
        longitude=round(config.region.longitude + rng.uniform(-0.1, 0.1), 6),
        max_users=int(rng.integers(250, 601)),
        peak_dl=rng.uniform(700, 1300),
        peak_ul=rng.uniform(80, 160),
        mean_load=rng.uniform(0.35, 0.55),
        peak_shift=rng.uniform(-1, 1),
        rsrp=rng.uniform(-97, -80),
        sinr=rng.uniform(14, 23),
        base_latency=rng.uniform(8, 14),
        base_loss=rng.uniform(0.03, 0.12),
        handover_failure=rng.uniform(0.8, 2.5),
        handover_rate=rng.uniform(0.001, 0.006),
    )


@dataclass(frozen=True)
class Clock:
    """Instantes de medicao do dataset, iguais para todas as celulas."""

    config: SimulationConfig

    @cached_property
    def timestamps(self) -> np.ndarray:
        start = np.datetime64(self.config.start.replace(tzinfo=None), "us")
        return start + np.arange(self.config.steps) * np.timedelta64(self.config.interval)

    @cached_property
    def week_hour(self) -> np.ndarray:
        """Horas desde segunda-feira, 0h, no horario local."""
        zone = ZoneInfo(self.config.timezone)
        # O deslocamento do fuso muda em multiplos de 15 minutos; nao e preciso consulta-lo a cada medicao.
        quarters = self.config.duration_days * 96 + 1
        offsets = [
            (self.config.start + timedelta(minutes=15 * i)).astimezone(zone).utcoffset().total_seconds()
            for i in range(quarters)
        ]
        minutes = np.arange(self.config.steps) * self.config.interval_minutes
        start = self.config.start
        start_hour = start.weekday() * 24 + start.hour + start.minute / 60
        return (start_hour + minutes / 60 + np.array(offsets)[minutes // 15] / 3600) % 168


def simulate(
    config: SimulationConfig,
    profile: CellProfile,
    clock: Clock,
    events: Iterable[Event] = (),
    disturbances: CellDisturbances | None = None,
) -> dict[str, np.ndarray]:
    """Series dos indicadores de uma celula; NaN representa nulo.

    Os eventos entram como intensidades que valem zero fora da janela deles, e nenhum sorteio depende delas:
    por isso um evento nao altera nada antes nem depois.
    """
    intensity = {event_type: np.zeros(config.steps) for event_type in EventType}
    congestion_envelope = np.zeros(config.steps)
    for event in events:
        window, envelope = slice(event.start, event.end), _envelope(event.steps)
        intensity[event.event_type][window] = event.severity * envelope
        if event.event_type is EventType.CONGESTION:
            congestion_envelope[window] = envelope
    congestion = intensity[EventType.CONGESTION]
    interference = intensity[EventType.INTERFERENCE]
    backhaul = intensity[EventType.BACKHAUL_DEGRADATION]
    outage = intensity[EventType.OUTAGE] > 0

    def noise(purpose: str, memory_minutes: float) -> np.ndarray:
        rng = stream(config.seed, profile.cell_code, f"noise:{purpose}")
        return ar1(rng, config.steps, config.interval_minutes, memory_minutes)

    def disturbance(kind: DisturbanceType) -> np.ndarray:
        return disturbances.effect(kind) if disturbances else np.zeros(config.steps)

    demand = profile.mean_load * _traffic_shape(clock.week_hour, profile.peak_shift)
    demand = demand * np.exp(0.12 * noise("demand", 90))
    if config.traffic_trend:
        demand = demand * (1 + config.traffic_trend.change * np.arange(config.steps) / config.steps)
    demand = demand + np.minimum(
        disturbance(DisturbanceType.TRAFFIC_SURGE), np.maximum(0, SURGE_LIMIT - demand)
    )
    # Ao contrario de um aumento de trafego, o congestionamento sobrecarrega a celula em qualquer horario.
    demand = demand + congestion_envelope * np.maximum(0, CONGESTION_DEMAND - demand) + 0.35 * congestion

    # Tende a 100% sem chegar la: a demanda que excede a capacidade vira fila, e nao ocupacao.
    occupancy = demand / (1 + demand**6) ** (1 / 6)
    overload = np.maximum(0, occupancy - HIGH_LOAD) / (1 - HIGH_LOAD)
    users = np.rint(profile.max_users * demand * np.exp(0.06 * noise("users", 45)))

    fading = 1.5 * noise("rsrp", 240)
    rsrp = profile.rsrp + fading
    sinr = profile.sinr + 0.4 * fading + 1.2 * noise("sinr", 60) - 4 * occupancy**2 - 9 * interference
    sinr = sinr - disturbance(DisturbanceType.SINR_DIP)

    quality = _spectral_efficiency(sinr)
    available = (1 - 0.85 * occupancy**2) * (1 - 0.4 * backhaul)
    throughput_dl = profile.peak_dl * quality * available * np.exp(0.06 * noise("throughput_dl", 30))
    throughput_ul = profile.peak_ul * quality**0.8 * available * np.exp(0.06 * noise("throughput_ul", 30))

    latency = profile.base_latency * (1 + 0.6 * occupancy) + 60 * overload**2 + 26 * backhaul
    latency = latency * np.exp(0.06 * noise("latency", 30)) + disturbance(DisturbanceType.LATENCY_SPIKE)

    loss = profile.base_loss * (1 + occupancy) + 3 * overload**2 + 2.5 / (1 + np.exp((sinr - 3) / 2.5))
    loss = loss + 0.35 * interference + 0.35 * backhaul
    loss = loss * np.exp(0.2 * noise("loss", 30)) + disturbance(DisturbanceType.LOSS_SPIKE)

    failure = (profile.handover_failure + 2 * overload + 7 * interference) * np.exp(
        0.25 * noise("handover", 30)
    )
    # Um sorteio por instante, qualquer que seja a carga: sortear as tentativas com Poisson consumiria uma
    # quantidade variavel de numeros, e uma degradacao alteraria os valores depois dela.
    draw = stream(config.seed, profile.cell_code, "handover-attempts").random(config.steps)
    no_attempts = draw < np.exp(-profile.handover_rate * users * config.interval_minutes)

    series = {
        "rsrp": rsrp,
        "sinr": sinr,
        "throughput_dl": throughput_dl,
        "throughput_ul": throughput_ul,
        "latency_ms": latency,
        "packet_loss": _saturate(loss),
        "prb_utilization": 100 * occupancy,
        "active_connections": users,
        "handover_success_rate": np.where(no_attempts, np.nan, 100 - _saturate(failure)),
        # Quase sempre 100; perdas curtas e pequenas nos extremos do ruido.
        "availability": 100 - 0.5 * np.maximum(0, noise("availability", 20) - 2.2),
    }
    # Fora do ar, a celula nao mede nada: nulo, e nao zero.
    for name, values in series.items():
        series[name] = np.where(outage, 0 if name == "availability" else np.nan, values)
    # Somar 0.0 troca -0.0 por 0.0, que teria outra representacao no CSV.
    return {name: np.round(values, DECIMALS.get(name, 0)) + 0.0 for name, values in series.items()}


def _envelope(steps: int) -> np.ndarray:
    """Subida e descida graduais, sempre acima de zero: toda medicao dentro da janela sofre algum efeito."""
    position = (np.arange(steps) + 0.5) / steps
    return np.minimum(1, np.minimum(position, 1 - position) / RAMP)


def _traffic_shape(week_hour: np.ndarray, peak_shift: float) -> np.ndarray:
    """Trafego relativo a carga media da celula: madrugada baixa, platô comercial e pico a noite."""
    hour = week_hour - peak_shift

    def bump(center: float, width: float) -> np.ndarray:
        distance = (hour - center + 12) % 24 - 12
        return np.exp(-0.5 * (distance / width) ** 2)

    workday = 0.25 + 0.75 * bump(11.5, 3) + 1.35 * bump(19.5, 2.8)
    weekend = 0.28 + 0.6 * bump(14, 3.5) + 0.95 * bump(20.5, 3)
    # Transicao suave em torno da meia-noite de sexta para sabado e de domingo para segunda.
    weekend_weight = np.interp(week_hour, [0, 2, 118, 122, 166, 168], [0.5, 0, 0, 1, 1, 0.5])
    return (1 - weekend_weight) * workday + weekend_weight * weekend


def _spectral_efficiency(sinr_db: np.ndarray) -> np.ndarray:
    """Shannon, relativo a 30 dB."""
    return np.log2(1 + 10 ** (sinr_db / 10)) / np.log2(1 + 10**3)


def _saturate(percent: np.ndarray) -> np.ndarray:
    """Quase identidade para valores pequenos; aproxima-se de 100 sem chegar la."""
    return 100 * (1 - np.exp(-percent / 100))
