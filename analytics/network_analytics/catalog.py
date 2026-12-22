"""Os artefatos operacionais disponiveis em pastas locais, encontrados pelo SHA-256 do metadata.json."""

import hashlib
import json
from collections.abc import Sequence
from pathlib import Path

from network_analytics.artifact import METADATA
from network_analytics.operational import MODEL_NAME, Operational, load_operational


class Artifacts:
    """Os artefatos operacionais que o detector pode abrir, pelo SHA-256 do metadata.json de cada um.

    Procura em cada pasta dada e nas subpastas dela. Uma pasta copiada com o processo rodando e encontrada na
    proxima procura. Os artefatos abertos ficam na memoria: uma simulacao em andamento pode precisar do dela.
    """

    def __init__(
        self, initial: Operational | None, folders: Sequence[Path] = (), initial_folder: Path | None = None
    ) -> None:
        self._loaded = {initial.sha256: initial} if initial else {}
        self._folders = list(folders)
        self._paths: dict[str, Path] = {initial.sha256: initial_folder} if initial and initial_folder else {}

    def __call__(self, sha256: str) -> Operational | None:
        """None se nenhuma pasta tem o artefato. AnalyticsError se ele existe e nao abre."""
        if operational := self._loaded.get(sha256):
            return operational
        path = self._paths.get(sha256) or self._scan().get(sha256)
        if path is None:
            return None
        operational = load_operational(path)
        if operational.sha256 != sha256:  # trocado entre a procura e a abertura
            self._paths.pop(sha256, None)
            return None
        self._loaded[sha256] = operational
        return operational

    def folder(self, sha256: str) -> Path | None:
        """A pasta do artefato, para arquivos que ficam ao lado dele, como a referencia de drift."""
        return self._paths.get(sha256) or self._scan().get(sha256)

    def _scan(self) -> dict[str, Path]:
        for root in self._folders:
            folders = (
                [root, *sorted(item for item in root.iterdir() if item.is_dir())] if root.is_dir() else []
            )
            for folder in folders:
                try:
                    content = (folder / METADATA).read_bytes()
                    if json.loads(content).get("name") != MODEL_NAME:
                        continue  # artefato so de deteccao, ou outro arquivo
                except (OSError, ValueError, AttributeError):
                    continue
                self._paths[hashlib.sha256(content).hexdigest()] = folder
        return self._paths
