"""Fluxos aleatorios independentes: mexer em uma celula ou finalidade nao altera os sorteios das outras."""

import hashlib
import math

import numpy as np


def stream(seed: int, cell_code: str, purpose: str) -> np.random.Generator:
    # SHA-256, e nao hash(): o hash() de textos muda a cada execucao do Python.
    digest = hashlib.sha256(f"{seed}|{cell_code}|{purpose}".encode()).digest()
    return np.random.Generator(np.random.PCG64(int.from_bytes(digest)))


def ar1(rng: np.random.Generator, size: int, interval_minutes: int, memory_minutes: float) -> np.ndarray:
    """Ruido AR(1) com media 0 e variancia 1, cuja correlacao cai a 1/e apos memory_minutes.

    x[t] = phi * x[t-1] + e[t] equivale a somar os choques passados com peso phi^k. Somar ate o peso ficar
    desprezivel permite calcular tudo com uma convolucao, sem laco, e ja comecando no regime estacionario.
    """
    phi = math.exp(-interval_minutes / memory_minutes)
    length = max(1, math.ceil(math.log(1e-4) / math.log(phi)))
    weights = phi ** np.arange(length)
    weights /= np.sqrt(np.sum(weights**2))
    shocks = rng.standard_normal(size + length - 1)
    return np.convolve(shocks, weights, mode="valid")
