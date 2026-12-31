"""Escáneres de los lanzadores que no son Steam ni Epic (esos dos están en library.py).

Todos cumplen el mismo contrato: `launcher` (identificador corto), `games() -> list[Game]`,
`cover(app_id) -> Path | None` y `where() -> (detectado, ruta)` para el diagnóstico. Solo leen lo
que el lanzador deja en este PC; nunca descifran nada ni consultan servicios en línea. Lo que
lee el registro lo hace con el lector que recibe (ver registry.py), para poder probarlo.

Los datos de cada lanzador (claves, archivos y cómo se abre un juego) salen de las fuentes
citadas en docs/ARCHITECTURE.md (§8.4). Lo que no se ha podido comprobar con el lanzador
real está marcado «Sin verificar» en docs/CHECKLIST.md.
"""

from .amazon import AmazonScanner
from .battlenet import BattleNetScanner
from .ea import EaScanner
from .gog import GogScanner
from .manual import ManualError, ManualScanner
from .riot import RiotScanner
from .steam_shortcuts import SteamShortcutsScanner, parse_binary_vdf
from .ubisoft import UbisoftScanner
from .xbox import XboxScanner

__all__ = ["AmazonScanner", "BattleNetScanner", "EaScanner", "GogScanner", "ManualError", "ManualScanner", "RiotScanner",
           "SteamShortcutsScanner", "UbisoftScanner", "XboxScanner", "parse_binary_vdf"]
