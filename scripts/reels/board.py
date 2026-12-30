"""Plansza hooka jako PNG 1080x1920 z alfą: prostokąt z tekstem w 1-2 wyśrodkowanych liniach, wygląd z pola "title" w system.json
design systemu (to samo pole rysuje tytuły na szkicu, vsp_review.title_style): bg, ink, font, weight, size, line, pad_x, pad_y,
radius, top; wymiary w px kadru 1080. Linie rozdziela "|". Pillow."""
import base64, io, math
from PIL import Image, ImageColor, ImageDraw, ImageFont

W, H, S = 1080, 1920, 4   # S: rysunek 4x większy, potem zmniejszony (gładkie krawędzie)
SIDE = 60                 # najmniejszy margines planszy od boku kadru


def font(st):
    if not st.get("font_data"):
        raise SystemExit("Plansza: design system nie ma kroju tytułu (system.json title.font) albo pliku kroju nie ma na dysku")
    f = ImageFont.truetype(io.BytesIO(base64.b64decode(st["font_data"])), round(st["size"] * S))
    try:
        axes = f.get_variation_axes()   # krój zmienny: grubość z "weight"
    except OSError:
        return f
    f.set_variation_by_axes([st["weight"] if st.get("weight") and a.get("name") in (b"Weight", "Weight") else a["default"] for a in axes])
    return f


def draw(text, st, out, top=None):
    """Rysuje planszę, oddaje jej dolną krawędź (ułamek wysokości kadru)."""
    lines = [x.strip() for x in text.split("|")]
    if len(lines) > 2:
        raise SystemExit("Plansza \"%s\": najwyżej dwie linie" % text)
    f = font(st); bg, ink = ImageColor.getrgb(st["bg"])[:3], ImageColor.getrgb(st["ink"])[:3] + (255,)
    bw = round(max(f.getlength(l) / S for l in lines) + 2 * st["pad_x"])
    if bw > W - 2 * SIDE:
        raise SystemExit("Plansza \"%s\" jest za szeroka (%d px): inny podział linii" % (text, bw))
    pitch, bh = st["line"], round(st["line"] * len(lines) + 2 * st["pad_y"])
    x0, y0 = (W - bw) // 2, round(H * (st["top"] if top is None else top))
    im = Image.new("RGBA", (bw * S, bh * S), bg + (0,)); d = ImageDraw.Draw(im)
    d.rounded_rectangle([0, 0, bw * S - 1, bh * S - 1], round(st["radius"] * S), fill=bg + (255,))
    cap = -f.getbbox("H", anchor="ls")[1]   # wysokość wersalika: blok tekstu wyśrodkowany optycznie
    base = (bh * S - (cap + pitch * S * (len(lines) - 1))) / 2 + cap
    for i, l in enumerate(lines):
        d.text((bw * S / 2, base + i * pitch * S), l, font=f, fill=ink, anchor="ms")
    res = Image.new("RGBA", (W, H), bg + (0,)); res.paste(im.resize((bw, bh), Image.LANCZOS), (x0, y0)); res.save(out)
    return (y0 + bh) / H


def exit_cells(png, st, fps):
    """Zejście planszy siatką (title.out {"kind": "cells", "seconds", "cell"}): kwadraty planszy gasną twardo, po kilka co klatkę, falą od
    lewej do prawej, a po zgaszonym przez 3 klatki zostaje sam obrys 1 px w "line". Kolejne klatki RGBA 1080x1920 (bajty)."""
    import random
    o = st["out"]; im = Image.open(png).convert("RGBA"); x0, y0, x1, y1 = im.getbbox(); c = int(o.get("cell", 60)); n = round(float(o.get("seconds", 0.6)) * fps)
    line = ImageColor.getrgb(o.get("line", "#C0E4ED"))[:3] + (255,); rnd = random.Random(7); cells = []
    nx, ny = math.ceil((x1 - x0) / c), math.ceil((y1 - y0) / c); w, h = (x1 - x0) / nx, (y1 - y0) / ny
    for i in range(nx):
        for j in range(ny):
            at = (0.65 * (i + 0.5) / nx + 0.35 * rnd.random()) * max(1, n - 4)
            cells.append((int(at), (round(x0 + i * w), round(y0 + j * h), round(x0 + (i + 1) * w), round(y0 + (j + 1) * h))))
    for k in range(n):
        f = im.copy(); d = ImageDraw.Draw(f)
        for at, b in cells:
            if k >= at:
                f.paste((0, 0, 0, 0), b)
        for at, b in cells:
            if at <= k < at + 3:
                d.rectangle([b[0], b[1], b[2] - 1, b[3] - 1], outline=line)
        yield f.tobytes()


def logo(png, st, out):
    """Logo w górnych rogach, px kadru 1080: jedno (png, st) albo kilka (lista plików, "items"). Rozmiar: w (szerokość) albo h
    (wysokość), miejsce: right (odstęp od prawej) albo left (od lewej), top."""
    res = Image.new("RGBA", (W, H))
    for f, s in zip(png if isinstance(png, list) else [png], st.get("items") or [st]):
        L = Image.open(f).convert("RGBA"); k = s["w"] / L.width if "w" in s else s["h"] / L.height
        L = L.resize((round(L.width * k), round(L.height * k)), Image.LANCZOS)
        res.alpha_composite(L, (s["left"] if "left" in s else W - s["right"] - L.width, s["top"]))
    res.save(out)
