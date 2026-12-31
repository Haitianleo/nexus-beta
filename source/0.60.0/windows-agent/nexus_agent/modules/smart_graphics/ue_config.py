"""Lectura y edición de GameUserSettings.ini de Unreal Engine.

Es el archivo de usuario en el que el propio juego guarda sus opciones gráficas
(clase UGameUserSettings, documentada por Epic). Se edita línea a línea para
conservar intacto todo lo demás: claves repetidas, comentarios, orden,
codificación y saltos de línea.
"""

from __future__ import annotations

import os
from pathlib import Path

SCALABILITY = "ScalabilityGroups"
# Dónde está el archivo lo decide el detector de configuraciones (game_config/detector.py).


class UEConfig:
    def __init__(self, raw: bytes) -> None:
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            self.encoding = "utf-16"
        elif raw.startswith(b"\xef\xbb\xbf"):
            self.encoding = "utf-8-sig"
        else:
            self.encoding = "utf-8"
        text = raw.decode(self.encoding)
        self.newline = "\r\n" if "\r\n" in text else "\n"
        self.lines = text.split(self.newline)

    @classmethod
    def load(cls, path: Path) -> "UEConfig":
        return cls(Path(path).read_bytes())

    def dumps(self) -> bytes:
        return self.newline.join(self.lines).encode(self.encoding)

    def save(self, path: Path) -> None:
        path = Path(path)
        tmp = path.with_name(path.name + ".nexus-tmp")
        tmp.write_bytes(self.dumps())
        os.replace(tmp, path)  # sustitución atómica: nunca queda un archivo a medias

    # ---- secciones

    def _section_range(self, section: str) -> tuple[int, int] | None:
        """(primera línea tras la cabecera, línea siguiente a la última) de la sección."""
        header = f"[{section}]"
        start = next((i for i, line in enumerate(self.lines) if line.strip() == header), None)
        if start is None:
            return None
        end = next(
            (i for i in range(start + 1, len(self.lines))
             if self.lines[i].strip().startswith("[")),
            len(self.lines),
        )
        return start + 1, end

    def sections(self) -> list[str]:
        return [
            line.strip()[1:-1] for line in self.lines
            if line.strip().startswith("[") and line.strip().endswith("]")
        ]

    def settings_section(self) -> str | None:
        """Sección de UGameUserSettings (cada juego puede usar su propia subclase)."""
        for section in self.sections():
            if self.get(section, "ResolutionSizeX") is not None:
                return section
        return None

    # ---- claves

    def _find(self, section: str, key: str) -> int | None:
        bounds = self._section_range(section)
        if bounds is None:
            return None
        for i in range(*bounds):
            name, sep, _ = self.lines[i].partition("=")
            if sep and name.strip() == key:
                return i
        return None

    def get(self, section: str, key: str) -> str | None:
        index = self._find(section, key)
        return None if index is None else self.lines[index].partition("=")[2].strip()

    def set(self, section: str, key: str, value: str) -> None:
        index = self._find(section, key)
        if index is not None:
            self.lines[index] = f"{key}={value}"
            return
        bounds = self._section_range(section)
        if bounds is None:
            raise KeyError(f"El archivo no tiene la sección [{section}]")
        insert_at = bounds[1]
        while insert_at > bounds[0] and not self.lines[insert_at - 1].strip():
            insert_at -= 1  # antes de las líneas en blanco que cierran la sección
        self.lines.insert(insert_at, f"{key}={value}")
