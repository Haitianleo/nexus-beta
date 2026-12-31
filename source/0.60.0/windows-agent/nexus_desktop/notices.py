"""Qué avisos de NEXUS son nuevos desde la última vez que se miró."""

from __future__ import annotations


def new_events(events: list[dict], seen: str | None) -> tuple[list[dict], str]:
    """Devuelve (avisos nuevos, marca nueva). La primera vez no avisa de nada: solo toma la marca.

    Así, al abrir NEXUS no se repiten avisos de partidas antiguas.
    """
    valid = [e for e in events if isinstance(e, dict) and isinstance(e.get("id"), str)
             and isinstance(e.get("title"), str) and isinstance(e.get("text"), str)]
    latest = max((e["id"] for e in valid), default="")
    if seen is None:
        return [], latest
    fresh = sorted((e for e in valid if e["id"] > seen), key=lambda e: e["id"])
    return fresh, max(latest, seen)
