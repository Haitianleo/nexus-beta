"""Convierte el manifiesto de Ludusavi en la lista compacta que lleva NEXUS.

Herramienta de desarrollo: NO va en el instalador. Necesita PyYAML (pip install pyyaml).

  python tools/import_ludusavi.py --manifest manifest.yaml
  python tools/import_ludusavi.py --download          (lo baja de GitHub a una carpeta temporal)

El manifiesto (https://github.com/mtkennerly/ludusavi-manifest, licencia MIT, datos de PCGamingWiki)
dice, por juego, dónde guarda sus ajustes («config») y sus partidas («save»). NEXUS se queda solo con
lo que vale en Windows:

  c  rutas de AJUSTES (etiqueta «config» y nada más): otra capa del detector.
  v  rutas de PARTIDAS (etiqueta «save», sola o junto a «config»): NEXUS no las toca nunca.
  r  claves del registro de ajustes.

Lo que no lleva etiqueta no se importa: no se sabe qué es. Salida:
windows-agent/nexus_agent/modules/game_config/ludusavi_manifest.json.gz
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
import tempfile
import urllib.request
from datetime import date
from pathlib import Path

URL = "https://raw.githubusercontent.com/mtkennerly/ludusavi-manifest/master/data/manifest.yaml"
SOURCE = "https://github.com/mtkennerly/ludusavi-manifest"
OUT = (Path(__file__).resolve().parent.parent / "windows-agent" / "nexus_agent" / "modules" / "game_config"
       / "ludusavi_manifest.json.gz")
NOT_WINDOWS = ("<xdg", "<home>/Library/", "<home>/.", "<root>", "<winDir>", "<winPublic>", "<winProgramData>")


def on_windows(path: str, detail: dict | None) -> bool:
    """¿Vale esta ruta en Windows? Lo dice su «when»; si no dice sistema, se decide por la propia ruta."""
    if any(path.startswith(prefix) or prefix in path for prefix in NOT_WINDOWS):
        return False
    systems = {cond.get("os") for cond in (detail or {}).get("when") or [] if cond.get("os")}
    return not systems or "windows" in systems


def compact(manifest: dict) -> list[dict]:
    games = []
    for name, game in manifest.items():
        game = game or {}
        config, saves, registry = [], [], []
        for path, detail in (game.get("files") or {}).items():
            tags = set((detail or {}).get("tags") or [])
            if not tags or not on_windows(path, detail):
                continue
            (config if tags == {"config"} else saves).append(path)
        for key, detail in (game.get("registry") or {}).items():
            if set((detail or {}).get("tags") or []) == {"config"}:
                registry.append(key)
        if not (config or saves or registry):
            continue
        row = {"n": str(name)}
        steam = (game.get("steam") or {}).get("id")
        gog = (game.get("gog") or {}).get("id")
        if steam:
            row["s"] = int(steam)
        if gog:
            row["g"] = int(gog)
        if config:
            row["c"] = sorted(config)
        if saves:
            row["v"] = sorted(saves)
        if registry:
            row["r"] = sorted(registry)
        games.append(row)
    return sorted(games, key=lambda row: row["n"])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--manifest", help="manifest.yaml ya descargado")
    parser.add_argument("--download", action="store_true", help=f"lo baja de {URL}")
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args()
    try:
        import yaml
    except ImportError:
        print("Falta PyYAML: pip install pyyaml", file=sys.stderr)
        return 2
    if args.download:
        folder = Path(tempfile.mkdtemp(prefix="ludusavi-"))
        source = folder / "manifest.yaml"
        urllib.request.urlretrieve(URL, source)
    elif args.manifest:
        source = Path(args.manifest)
    else:
        parser.error("hace falta --manifest o --download")
    loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
    with open(source, encoding="utf-8") as handle:
        manifest = yaml.load(handle, Loader=loader)
    games = compact(manifest)
    data = {"source": SOURCE, "license": "MIT, Copyright (c) 2020 Matthew T. Kennerly (mtkennerly)",
            "imported": date.today().isoformat(), "games": games}
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    out = Path(args.out)
    with open(out, "wb") as handle, gzip.GzipFile(fileobj=handle, mode="wb", mtime=0, filename="") as packed:
        packed.write(raw)
    with_config = sum(1 for g in games if g.get("c"))
    print(f"{len(manifest)} juegos en el manifiesto; {len(games)} con algo para Windows; {with_config} con ruta de "
          f"ajustes; {out.name}: {out.stat().st_size} bytes ({len(raw)} sin comprimir)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
