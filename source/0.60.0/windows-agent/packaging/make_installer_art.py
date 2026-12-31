"""Imágenes del instalador de NEXUS (Inno Setup 6.6+, estilo «modern dark»).

  python packaging/make_installer_art.py --edition beta|dev --out <carpeta>

Escribe wizard-<ancho>.png (imagen lateral de las páginas de bienvenida y final) y
small-<lado>.png (logo superior), progress.bmp (progreso) y remove.bmp (desinstalación). Inno Setup elige
el tamaño apropiado para cada escala de Windows. Fondo oscuro de NEXUS, hexágono con
la N en azul neón (la Dev, en naranja y con la etiqueta DEV). Se generan al compilar: no hay
imágenes guardadas en el repositorio.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

# Tamaños recomendados por Inno Setup 6.6 (100 % … 250 %), ver la ayuda de WizardImageFile.
WIZARD_SIZES = [(202, 386), (269, 515), (336, 643), (403, 772), (430, 824), (498, 953), (534, 1022)]
SMALL_SIZES = [58, 77, 97, 116, 124, 143, 159]
BACKGROUND = (5, 7, 15)
BACKGROUND_2 = (11, 18, 34)
ACCENTS = {"beta": ((0, 229, 255), (26, 115, 255)), "dev": ((255, 179, 71), (255, 106, 26))}
SUPER = 3                         # se dibuja a 3x y se reduce: bordes suaves


def _font(size: int, bold: bool = True):
    for name in (("segoeuib.ttf", "bahnschrift.ttf", "arialbd.ttf") if bold else ("segoeui.ttf", "arial.ttf")):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _gradient(size, a, b, vertical=False) -> Image.Image:
    w, h = size
    strip = Image.new("RGB", (256, 1))
    for x in range(256):
        t = x / 255
        strip.putpixel((x, 0), tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3)))
    image = strip.resize((h, w) if vertical else (w, h))
    return image.rotate(90, expand=True) if vertical else image


def _hexagon(cx, cy, r):
    return [(cx + r * math.sin(math.pi / 3 * k), cy - r * math.cos(math.pi / 3 * k)) for k in range(6)]


def _logo(size: int, edition: str) -> Image.Image:
    """Hexágono con la N, con degradado y un brillo suave, sobre transparente."""
    s = size * SUPER
    a, b = ACCENTS[edition]
    mask = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(mask)
    r, stroke = s * 0.38, max(2, round(s * 0.058))     # margen alrededor: el brillo no se corta
    points = _hexagon(s / 2, s / 2, r)
    d.line(points + points[:2], fill=255, width=stroke, joint="curve")   # cerrado sin muesca
    n = [(s * 0.36, s * 0.665), (s * 0.36, s * 0.335), (s * 0.64, s * 0.665), (s * 0.64, s * 0.335)]
    d.line(n, fill=255, width=round(stroke * 1.25), joint="curve")
    for x, y in (n[0], n[-1]):
        e = stroke * 0.62
        d.ellipse((x - e, y - e, x + e, y + e), fill=255)
    color = _gradient((s, s), a, b)
    glow = Image.new("RGBA", (s, s), a + (0,))
    glow.putalpha(mask.filter(ImageFilter.GaussianBlur(s * 0.035)).point(lambda v: int(v * 0.6)))
    logo = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    logo.alpha_composite(glow)
    shape = color.convert("RGBA")
    shape.putalpha(mask)
    logo.alpha_composite(shape)
    return logo.resize((size, size), Image.LANCZOS)


def package_icon(side: int) -> Image.Image:
    """Ilustración del paquete en coordenadas de 200 unidades."""
    size = side * SUPER
    k = size / 200
    icon = Image.new("RGBA", (size, size))
    draw = ImageDraw.Draw(icon)

    def face(points, color):
        coords = [(round(x*k), round(y*k)) for x, y in points]
        draw.polygon(coords, fill=color)
        draw.line(coords + coords[:1], fill="#6cdcff", width=max(1, round(1.35*k)), joint="curve")

    face([(35, 70), (100, 96), (100, 173), (35, 145)], "#114880")
    face([(100, 96), (165, 70), (165, 145), (100, 173)], "#103667")
    face([(35, 70), (100, 42), (165, 70), (100, 96)], "#082846")
    face([(35, 70), (100, 42), (83, 18), (16, 43)], "#195998")
    face([(100, 42), (165, 70), (184, 42), (118, 18)], "#207dd5")
    face([(35, 70), (100, 96), (77, 123), (10, 96)], "#1e8ded")
    face([(100, 96), (165, 70), (190, 96), (123, 123)], "#1fa1ff")
    glow = icon.filter(ImageFilter.GaussianBlur(round(10*k)))
    glow.alpha_composite(icon)
    return glow.resize((side, side), Image.LANCZOS)


def removal_image(edition: str) -> Image.Image:
    """Papelera con el mismo degradado y resplandor que el diálogo de actualización."""
    side = 384
    mask = Image.new("L", (side, side))
    d = ImageDraw.Draw(mask)
    d.rounded_rectangle((97, 97, 287, 330), radius=36, fill=255)
    d.rounded_rectangle((123, 112, 261, 304), radius=13, fill=0)
    for x in (165, 219):
        d.rounded_rectangle((x-12, 148, x+12, 273), radius=12, fill=255)
    d.rounded_rectangle((136, 51, 248, 110), radius=25, fill=255)
    d.rounded_rectangle((161, 75, 223, 95), radius=6, fill=0)
    d.rounded_rectangle((67, 88, 317, 114), radius=13, fill=255)
    top, bottom = ((131, 234, 255), (19, 144, 250)) if edition == "beta" else ACCENTS[edition]
    image = Image.new("RGB", mask.size, (8, 20, 36))
    image.paste(bottom, mask=mask.filter(ImageFilter.GaussianBlur(24)).point(lambda v: v * .65))
    image.paste(_gradient(mask.size, top, bottom, vertical=True), mask=mask)
    return image


def wizard_image(width: int, height: int, edition: str) -> Image.Image:
    w, h = width * SUPER, height * SUPER
    image = _gradient((w, h), (12, 32, 52), (4, 14, 28), vertical=True).convert("RGBA")
    draw = ImageDraw.Draw(image)
    logo = _logo(round(w * .24), "beta")
    x = round(w*.14)
    y = round(h*.085)
    image.alpha_composite(logo, (x, y))
    draw.text((x + logo.width + w*.025, y + logo.height*.5), "NEXUS", anchor="lm",
              font=_font(round(w*.135)), fill="#f5f8ff")
    box = package_icon(round(w * .93))
    image.alpha_composite(box, ((w-box.width)//2, (h-box.height)//2))
    if edition == "dev":
        draw.text((w/2, h*.848), "DEV", anchor="mm", font=_font(round(w*.08)), fill="#ffb347")
    draw.line((w*.3, h*.91, w*.7, h*.91), fill="#09e4ef", width=SUPER*2)
    return image.resize((width, height), Image.LANCZOS).convert("RGB")


def small_image(side: int, edition: str) -> Image.Image:
    image = Image.new("RGBA", (side, side), (0, 0, 0, 0))
    logo = _logo(round(side * 1.15), edition)
    offset = (side - logo.size[0]) // 2
    image.alpha_composite(logo.crop((-offset, -offset, -offset + side, -offset + side)))
    return image


def progress_image(edition: str) -> Image.Image:
    """Cabecera del progreso. Los textos y los indicadores los dibuja el asistente."""
    scale = 3
    w, h = 596, 156
    cx, cy = w // 2, h // 2
    base = (8, 20, 36)
    bright, edge = ACCENTS[edition]
    image = Image.new("RGB", (w * scale, h * scale), base)
    d = ImageDraw.Draw(image)

    def mix(col, amount):
        return tuple(round(a + (b - a) * amount) for a, b in zip(base, col))

    def box(x, y, r):
        return tuple(round(i * scale) for i in (x - r, y - r, x + r, y + r))

    for i in range(76, 0, -1):
        d.ellipse(box(cx, cy, i), fill=mix(edge, .35 * (1 - (i / 76) ** 2) ** 2))
    # Pistas de placa que convergen en la insignia.
    for sign in (-1, 1):
        for stagger, (y, x1, x2, delta) in enumerate([
            (0, 114, 229, 0), (13, 136, 198, 22), (-13, 96, 162, -25),
            (26, 88, 150, 23), (-26, 134, 216, -24),
            (-7, 172, 258, -16), (7, 195, 251, 19),
        ]):
            start = 77 if stagger < 5 else x1 - 25
            points = [(start, y), (x1, y), (x1 + abs(delta), y + delta), (x2, y + delta)]
            trace = [(scale * (cx + sign*x), scale * (cy + j)) for x,j in points]
            d.line(trace, fill=mix(edge, .43 if stagger < 3 else .23), width=scale)
            node = box(cx+sign*x2, cy+y+delta, 2.15)
            d.ellipse(node, fill=mix(bright, .72 if stagger in (0, 2, 3) else .36))
        for x, y in ((103, 0), (120, 13), (86, -13)):
            d.line([(scale*(cx+sign*i), scale*(cy+y)) for i in (x, x+9)],
                   fill=mix(bright, .85), width=scale)
    for r, amount in ((69, .31), (59, .46), (50, .34)):
        d.ellipse(box(cx, cy, r), outline=mix(edge, amount), width=scale)
    for angle in (12, 192):
        d.arc(box(cx, cy, 59), angle, angle+63, fill=mix(bright, .9), width=scale*2)
        d.arc(box(cx, cy, 69), angle+90, angle+124, fill=mix(edge, .92), width=scale*2)
    for i in range(0, 360, 15):
        d.arc(box(cx, cy, 64), i, i+1, fill=mix(bright, .55), width=scale*2)
    logo = _logo(92 * scale, edition)
    image.paste(logo, ((cx - 46) * scale, (cy - 46) * scale), logo)
    return image


def make(edition: str, out: Path) -> list[Path]:
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for width, height in WIZARD_SIZES:
        path = out / f"wizard-{width}.png"
        wizard_image(width, height, edition).save(path, optimize=True)
        written.append(path)
    for side in SMALL_SIZES:
        path = out / f"small-{side}.png"
        small_image(side, edition).save(path, optimize=True)
        written.append(path)
    return written


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--edition", choices=sorted(ACCENTS), required=True)
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    files = make(args.edition, Path(args.out))
    progress_image(args.edition).save(Path(args.out) / "progress.bmp")
    # Imagen independiente para el formulario que ejecuta el desinstalador.
    removal_image(args.edition).save(Path(args.out) / "remove.bmp")
    print(f"{len(files)} imágenes del instalador ({args.edition}) en {args.out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
