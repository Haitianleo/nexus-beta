"""Local Windows OCR for a menu image explicitly picked in the desktop UI."""
from __future__ import annotations

import io
import json
import os
import re
import subprocess
from pathlib import Path

# Fixed program. The image is the only stdin payload. No filename or OCR text becomes code.
_WINDOWS = Path(__file__).with_suffix(".ps1")


def words(path: Path, language="es"):
    from PIL import Image, ImageOps
    if path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError
    buffer = io.BytesIO()
    with Image.open(path, formats=("PNG", "JPEG", "BMP")) as image:
        if image.width * image.height > 36_000_000:
            raise ValueError
        image.thumbnail((2400, 1800))
        gray = ImageOps.grayscale(image)
        if gray.resize((1, 1)).getpixel((0, 0)) < 120:
            gray = ImageOps.invert(gray)
        ImageOps.autocontrast(gray).convert("RGBA").save(buffer, format="PNG")
    executable = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    run = subprocess.run([str(executable), "-NoProfile", "-NonInteractive", "-File", str(_WINDOWS)],
                         input=buffer.getvalue(), capture_output=True, timeout=20, check=True,
                         creationflags=subprocess.CREATE_NO_WINDOW,
                         env={**os.environ, "NEXUS_MENU_LANGUAGE": "es-MX" if language == "es" else "en-US"})
    return json.loads(run.stdout.decode("utf-8-sig"))[:1800]


def rows(tokens):
    """Join separately recognized columns by baseline, keeping uncertain rows editable."""
    lines = []
    for word in sorted(tokens, key=lambda t: t["y"] + t["h"] / 2):
        mid = word["y"] + word["h"] / 2
        if not lines or abs(lines[-1][0] - mid) > .52 * max(lines[-1][1], word["h"]):
            lines.append((mid, word["h"], []))
        lines[-1][2].append(word)
    result = []
    for _, height, line in lines:
        line.sort(key=lambda t: t["x"])
        if len(line) < 2:
            continue
        gaps = [b["x"] - a["x"] - a["w"] for a, b in zip(line, line[1:])]
        split = gaps.index(max(gaps)) + 1
        text = " ".join(w["text"] for w in line)
        if max(gaps) >= height * 1.05:
            label, value = (" ".join(w["text"] for w in part) for part in (line[:split], line[split:]))
        elif ":" in text:
            label, _, value = text.partition(":")
        elif re.search(r"(?i)\s(off|on|low|medium|high|ultra|epic|baj[ao]|medi[ao]|alt[ao]|\d+%?)$", text):
            label, _, value = text.rpartition(" ")
        else:
            continue
        label = label.strip(" ·:<>|‹›»«")
        value = value.strip(" ·:<>|‹›»«")
        if 2 <= len(label) <= 80 and re.search(r"[^\W\d_]", label) and 0 < len(value) <= 48:
            result.append({"name": label, "value": value})
    return result[:64]
