"""In-memory TTL cache with a lock."""

import threading
import time
from collections.abc import Callable, Hashable
from typing import Any


class CacheTTL:
    """Keeps values by key for a number of seconds."""

    def __init__(self, segundos: float):
        self._segundos = segundos
        self._guardado: dict[Hashable, tuple[float, Any]] = {}
        self.lock = threading.Lock()

    def obtener(self, clave: Hashable = None) -> Any | None:
        """Current value of a key, or None if missing or expired."""
        with self.lock:
            return self._vigente(clave)

    def guardar(self, valor: Any, clave: Hashable = None) -> None:
        with self.lock:
            self._guardado[clave] = (time.monotonic(), valor)

    def invalidar(self, clave: Hashable = None) -> None:
        """Discards the value of a key."""
        with self.lock:
            self._guardado.pop(clave, None)

    def obtener_o_calcular(self, calcular: Callable[[], Any], clave: Hashable = None) -> Any:
        """Returns the cached value or computes and stores it under the lock."""
        with self.lock:
            valor = self._vigente(clave)
            if valor is None:
                valor = calcular()
                self._guardado[clave] = (time.monotonic(), valor)
            return valor

    def _vigente(self, clave: Hashable) -> Any | None:
        guardado = self._guardado.get(clave)
        if guardado is not None and time.monotonic() - guardado[0] < self._segundos:
            return guardado[1]
        return None
