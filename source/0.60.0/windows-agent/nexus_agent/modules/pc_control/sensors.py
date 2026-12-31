"""Sensores avanzados (temperatura de CPU, consumo, ventiladores de placa y tarjetas AMD e Intel).

Los lee NEXUS Service, el componente con privilegios de NEXUS, y el agente se
los pide por su canal local. No interviene ninguna aplicación externa. Si el
servicio no está, los valores son None y se explica el motivo.
"""

from __future__ import annotations

import time

from nexus_service.client import ServiceClient, ServiceError, ServiceUnavailable

SERVICE_MISSING = (
    "NEXUS Service no está en marcha: es el componente de NEXUS que lee la "
    "temperatura de la CPU y los ventiladores."
)
NO_SENSOR = "NEXUS Service no obtiene lectura del sensor de temperatura de la CPU."

_EMPTY = {"cpu": {"temperature_c": None, "package_power_watts": None, "temperatures": []},
          "motherboard": {"name": None, "temperatures": [], "fans": []}, "gpus": []}
_cache: tuple[float, dict] = (0.0, {})


def read(client: ServiceClient | None = None, max_age: float = 2.0) -> dict:
    """Lectura de sensores con `available` y, si falta algo, `note` con el motivo."""
    global _cache
    now = time.monotonic()
    if client is None and _cache[1] and now - _cache[0] < max_age:
        return _cache[1]
    try:
        data = (client or ServiceClient()).call("sensors.read")
    except ServiceUnavailable:
        result = {"available": False, "note": SERVICE_MISSING, **_EMPTY}
    except ServiceError as exc:
        result = {"available": False, "note": f"NEXUS Service: {exc}", **_EMPTY}
    else:
        if not data.get("available"):
            result = {"available": False, **_EMPTY,
                      "note": f"NEXUS Service no pudo leer los sensores: {data.get('detail', '')}"}
        else:
            note = "" if data["cpu"]["temperature_c"] is not None else NO_SENSOR
            result = {"available": True, "note": note,
                      "cpu": data["cpu"], "motherboard": data["motherboard"],
                      # un NEXUS Service anterior a la 0.5.4 no manda las tarjetas gráficas
                      "gpus": [g for g in data.get("gpus") or [] if isinstance(g, dict)]}
    if client is None:
        _cache = (now, result)
    return result
