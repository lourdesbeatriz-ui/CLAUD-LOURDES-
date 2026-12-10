#!/usr/bin/env python3
"""Editor "estilo modelo" (Reels Dr. Plínio): falante em close + legenda palavra a palavra
(sans bold maiúscula / kicker espaçado / serifa itálica azul) + telas gráficas animadas.

Uso (na pasta do projeto): python3 reel.py spec.json [--preview T1,T2,...]
  - Enquadramento: a usuária quer o ORIGINAL da gravação (frame.zooms = [1.0], push = 0). Nada de close.
  - "cards": legenda com as palavras exatas da fala (o script confere com a transcrição).
    Prefixos: S: sans bold maiúscula · K: kicker pequeno espaçado · E: serifa itálica azul · B: grande azul.
  - "fix"/"merge"/"gfx"/"looks" usam índices ORIGINAIS da transcrição; "holds" usa índices após o merge.
  - "gfx": notif, phone, doc, list, chart, gauge, minis, stats, calendar, bars, card, cta.
  - Ver exemplo_*.json.
"""
import json
import math
import os
import re
import subprocess
import sys
import unicodedata

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL = os.path.dirname(HERE)
sys.path.insert(0, SKILL + "/scripts")
from align import realign  # noqa: E402

W, H, FPS = 1080, 1920, 25
FD = os.path.join(HERE, "fonts", "PlusJakartaSans.ttf")
SERIF_IT = SKILL + "/assets/fonts/InstrumentSerif-Italic.ttf"

NAVY0 = (12, 22, 44)
NAVY1 = (4, 8, 18)
BLUE = (122, 162, 240)
BLUE_D = (70, 110, 200)
WHITE = (255, 255, 255)
GREY = (150, 160, 180)
AMBER = (232, 176, 74)
RED = (229, 72, 77)
GREEN = (88, 196, 140)

_fc = {}


def font(kind, size):
    k = (kind, size)
    if k not in _fc:
        if kind == "serif":
            f = ImageFont.truetype(SERIF_IT, size)
        else:
            f = ImageFont.truetype(FD, size)
            f.set_variation_by_name(kind)
        _fc[k] = f
    return _fc[k]


def ease(x):
    x = min(1.0, max(0.0, x))
    return 1 - (1 - x) ** 3


def ease_io(x):
    x = min(1.0, max(0.0, x))
    return x * x * (3 - 2 * x)


def norm(w):
    w = unicodedata.normalize("NFKD", w.lower())
    w = "".join(c for c in w if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9%]", "", w)


def sh(*a, **k):
    r = subprocess.run(a, capture_output=True, text=True, **k)
    if r.returncode:
        print(r.stderr[-3000:])
        raise SystemExit(f"falhou: {a[:4]}")
    return r


# ----------------------------------------------------------------------------- tempo / cortes

def silences(src, db=-38, d=0.12):
    r = subprocess.run(["ffmpeg", "-hide_banner", "-i", src, "-af", f"silencedetect=noise={db}dB:d={d}",
                        "-f", "null", "-"], capture_output=True, text=True)
    s = [float(x) for x in re.findall(r"silence_start: ([0-9.]+)", r.stderr)]
    e = [float(x) for x in re.findall(r"silence_end: ([0-9.]+)", r.stderr)]
    return list(zip(s, e))


def q(t):
    return round(round(t * FPS) / FPS, 4)


def plan_parts(spec, words, dur):
    sil = silences(spec["src"])
    first = min(w["start"] for w in words)
    lead = 0.0
    for s0, s1 in sil:
        if s0 <= 0.01:
            lead = s1
    start = max(0.0, lead - 0.06)
    end = min(dur, spec.get("end", dur))
    cut_min = spec.get("cut_min", 0.24)
    keep_l, keep_r = spec.get("keep_l", 0.11), spec.get("keep_r", 0.07)
    holds = spec.get("holds", {})  # índice (novo) da palavra -> pausa (s) a manter depois dela
    rem = []
    for s0, s1 in sil:
        if s0 <= 0.01 or s1 >= end - 0.02 or s1 - s0 < cut_min:
            continue
        a, b = s0 + keep_l, s1 - keep_r
        for k, v in holds.items():
            wi = int(k)
            if s0 - 0.25 <= words[wi]["end"] <= s1 + 0.1:
                b = min(b, a + max(0.0, (s1 - s0) - v))
                a = min(a, b)
        if b - a > 0.05:
            rem.append((a, b))
    parts, cur = [], start
    for a, b in rem:
        parts.append([q(cur), q(a)])
        cur = b
    parts.append([q(cur), q(end)])
    parts = [p for p in parts if p[1] - p[0] >= 0.2]
    return parts, first


def tmap(parts):
    offs, o = [], 0.0
    for a, b in parts:
        offs.append(o)
        o += b - a

    def f(t):
        for (a, b), off in zip(parts, offs):
            if t < a:
                return off
            if t <= b:
                return off + t - a
        return o
    return f, o, offs


# ----------------------------------------------------------------------------- legendas

class Card:
    pass


def parse_cards(spec, words, mp):
    stream = [(i, w) for i, w in enumerate(words) if norm(w["word"])]
    pos = 0
    cards = []
    for c in spec["cards"]:
        card = Card()
        card.lines = []
        for ln in c.split(" / "):
            st, txt = (ln.split(":", 1) if re.match(r"^[SKEB]:", ln) else ("S", ln))
            toks = txt.split()
            items = []
            for tk in toks:
                if pos >= len(stream):
                    raise SystemExit(f"legenda além da transcrição: {c}")
                i, w = stream[pos]
                if norm(tk) != norm(w["word"]):
                    raise SystemExit(f"legenda diverge da fala: '{tk}' vs '{w['word']}' (#{i}) no cartão '{c}'")
                items.append((tk, i))
                pos += 1
            card.lines.append((st, items))
        idx = [i for _, it in card.lines for _, i in it]
        card.t0 = mp(words[idx[0]]["start"])
        card.t1 = mp(words[idx[-1]]["end"])
        card.wt = {i: mp(words[i]["start"]) for i in idx}
        cards.append(card)
    if pos != len(stream):
        rest = " ".join(w["word"] for _, w in stream[pos:pos + 8])
        raise SystemExit(f"faltam palavras na legenda a partir de: {rest}")
    for a, b in zip(cards, cards[1:]):
        a.end = b.t0 - 0.02 if b.t0 - a.t1 < 0.7 else a.t1 + 0.35
    cards[-1].end = cards[-1].t1 + 0.6
    for c in cards:
        c.start = c.t0 - 0.04
    return cards


STY = {
    "S": dict(kind="ExtraBold", size=66, upper=True, color=WHITE, track=0, lh=78),
    "K": dict(kind="Bold", size=36, upper=True, color=(232, 236, 245), track=7, lh=50),
    "E": dict(kind="serif", size=128, upper=False, color=BLUE, track=0, lh=118),
    "B": dict(kind="ExtraBold", size=124, upper=True, color=BLUE, track=0, lh=136),
}


def clean(tk, st):
    keep_q = tk.endswith("?")
    t = re.sub(r"[.,;:!?…]+$", "", tk)
    t = t.upper() if STY[st]["upper"] else t.lower()
    if st == "E" and t.lower() in ("selic",):
        t = "Selic"
    return t + ("?" if keep_q else "")


def text_w(f, s, track):
    return f.getlength(s) + track * max(0, len(s) - 1)


def draw_tracked(d, xy, s, f, fill, track):
    x, y = xy
    if not track:
        d.text((x, y), s, font=f, fill=fill)
        return
    for ch in s:
        d.text((x, y), ch, font=f, fill=fill)
        x += f.getlength(ch) + track


_card_cache = {}


def card_layout(card):
    key = id(card)
    if key in _card_cache:
        return _card_cache[key]
    lines = []
    for st, items in card.lines:
        s = STY[st]
        f = font(s["kind"], s["size"])
        toks = [(clean(tk, st), i) for tk, i in items]
        sp = f.getlength(" ") + s["track"]
        widths = [text_w(f, t, s["track"]) for t, _ in toks]
        total = sum(widths) + sp * (len(toks) - 1)
        if total > W - 120 and st in ("E", "B", "S"):
            scale = (W - 120) / total
            f = font(s["kind"], int(s["size"] * scale))
            sp = f.getlength(" ") + s["track"]
            widths = [text_w(f, t, s["track"]) for t, _ in toks]
            total = sum(widths) + sp * (len(toks) - 1)
        lines.append(dict(st=st, f=f, toks=toks, widths=widths, total=total, sp=sp, lh=s["lh"]))
    _card_cache[key] = lines
    return lines


def render_card(img, card, t, cy):
    lines = card_layout(card)
    hs = []
    for i, ln in enumerate(lines):
        h = ln["lh"]
        if i and (ln["st"] == "E" or lines[i - 1]["st"] == "E"):
            h -= 18
        hs.append(h)
    total_h = sum(hs)
    y = cy - total_h / 2
    fade_out = 1.0 - ease((t - (card.end - 0.08)) / 0.08) if t > card.end - 0.08 else 1.0
    layer = Image.new("RGBA", (W, int(total_h) + 160), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    y0 = y
    yy = 60
    any_vis = False
    for ln, h in zip(lines, hs):
        x = (W - ln["total"]) / 2
        s = STY[ln["st"]]
        asc = ln["f"].getmetrics()[0]
        for (tk, i), w in zip(ln["toks"], ln["widths"]):
            ta = card.wt[i]
            a = ease((t - ta + 0.03) / 0.16)
            if a > 0:
                any_vis = True
                dy = (1 - a) * 18
                col = s["color"] + (int(255 * a * fade_out),)
                draw_tracked(d, (x, yy + (h - asc) / 2 + dy - 6), tk, ln["f"], col, s["track"])
            x += w + ln["sp"]
        yy += h
    if not any_vis:
        return
    # sombra suave
    alpha = layer.split()[3]
    top = int(y0 - 60)
    for rad, k in ((22, 0.75), (7, 0.85)):
        shadow = Image.new("RGBA", layer.size, (0, 0, 0, 0))
        shadow.putalpha(alpha.filter(ImageFilter.GaussianBlur(rad)).point(lambda v, k=k: min(255, int(v * k * 1.6))))
        img.alpha_composite(shadow, (0, top + 3))
    img.alpha_composite(layer, (0, top))


# ----------------------------------------------------------------------------- fundo gráfico

_bg = None


def background():
    global _bg
    if _bg is None:
        yy, xx = np.mgrid[0:H, 0:W].astype(np.float32)
        r = np.sqrt(((xx - W * 0.5) / W) ** 2 + ((yy - H * 0.38) / H) ** 2)
        k = np.clip(r / 0.75, 0, 1)[..., None]
        c = np.array(NAVY0)[None, None] * (1 - k) + np.array(NAVY1)[None, None] * k
        # trama de pontos (halftone discreto)
        dots = ((xx % 6 < 2) & (yy % 6 < 2)).astype(np.float32)[..., None] * 6
        rng = np.random.default_rng(3)
        noise = rng.normal(0, 3.0, (H, W, 1))
        c = np.clip(c + dots + noise, 0, 255).astype(np.uint8)
        _bg = Image.fromarray(c, "RGB").convert("RGBA")
    return _bg.copy()


def rrect(d, box, r, fill=None, outline=None, width=1):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)


def ctext(d, cx, y, s, f, fill, track=0):
    draw_tracked(d, (cx - text_w(f, s, track) / 2, y), s, f, fill, track)


def a_(col, a):
    return tuple(col[:3]) + (int(255 * max(0, min(1, a))),)


def check_icon(d, cx, cy, r, prog, col=GREEN):
    d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=a_(col, 0.18 + 0.82 * prog), outline=a_(col, 1), width=3)
    if prog > 0.3:
        p = ease((prog - 0.3) / 0.7)
        pts = [(cx - r * 0.45, cy), (cx - r * 0.1, cy + r * 0.35), (cx + r * 0.5, cy - r * 0.35)]
        if p < 0.5:
            e = (pts[0][0] + (pts[1][0] - pts[0][0]) * p * 2, pts[0][1] + (pts[1][1] - pts[0][1]) * p * 2)
            d.line([pts[0], e], fill=WHITE, width=6)
        else:
            q2 = (p - 0.5) * 2
            e = (pts[1][0] + (pts[2][0] - pts[1][0]) * q2, pts[1][1] + (pts[2][1] - pts[1][1]) * q2)
            d.line([pts[0], pts[1], e], fill=WHITE, width=6, joint="curve")


# ----------------------------------------------------------------------------- telas gráficas

def g_notif(img, t, g, T):
    d = ImageDraw.Draw(img)
    # celular
    pw, ph = 560, 1000
    px, py = (W - pw) // 2, 180 + int((1 - ease(t / 0.4)) * 80)
    rrect(d, (px, py, px + pw, py + ph), 70, fill=(16, 22, 36, 255), outline=(70, 80, 100, 255), width=4)
    rrect(d, (px + 18, py + 18, px + pw - 18, py + ph - 18), 56, fill=(22, 30, 50, 255))
    d.rounded_rectangle((W // 2 - 70, py + 34, W // 2 + 70, py + 64), 15, fill=(8, 10, 16, 255))
    ctext(d, W // 2, py + 110, "9:41", font("SemiBold", 84), (235, 240, 250, 255))
    for k, n in enumerate(g["items"]):
        ta = T(n["at"]) - g["t0"]
        p = ease((t - ta) / 0.3)
        if p <= 0:
            continue
        # empilha: o mais novo em cima
        newer = sum(1 for m in g["items"][k + 1:] if t >= T(m["at"]) - g["t0"])
        y = py + 300 + newer * 205 - (1 - p) * 60
        x0, x1 = px - 40, px + pw + 40
        lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dl = ImageDraw.Draw(lay)
        rrect(dl, (x0, y, x1, y + 176), 36, fill=(238, 241, 247, int(250 * p)))
        rrect(dl, (x0 + 28, y + 30, x0 + 70, y + 72), 10, fill=a_(BLUE_D, p))
        dl.text((x0 + 86, y + 32), n["app"], font=font("SemiBold", 32), fill=a_((110, 118, 135), p))
        dl.text((x0 + 30, y + 84), n["title"], font=font("ExtraBold", 52), fill=a_((14, 20, 34), p))
        if n.get("body"):
            dl.text((x0 + 30 + font("ExtraBold", 38).getlength(n["title"]) + 16, y + 86), n["body"],
                    font=font("Medium", 30), fill=a_((90, 98, 115), p))
        img.alpha_composite(lay)


def g_doc(img, t, g, T):
    d = ImageDraw.Draw(img)
    dw, dh = 700, 900
    x0, y0 = (W - dw) // 2, 170 + int((1 - ease(t / 0.45)) * 70)
    ang = 0
    paper = Image.new("RGBA", (dw, dh), (0, 0, 0, 0))
    dp = ImageDraw.Draw(paper)
    rrect(dp, (0, 0, dw, dh), 14, fill=(240, 236, 228, 255))
    tsz = 40
    while tsz > 22 and text_w(font("ExtraBold", tsz), g.get("title", "CONTRATO"), 10) > dw - 80:
        tsz -= 2
    ctext(dp, dw // 2, 56, g.get("title", "CONTRATO"), font("ExtraBold", tsz), (30, 36, 52, 255), 10)
    if g.get("subtitle"):
        ctext(dp, dw // 2, 128, g["subtitle"], font("SemiBold", 26), (120, 110, 96, 255), 4)
    dp.line((dw // 2 - 90, 112, dw // 2 + 90, 112), fill=(150, 140, 125, 255), width=3)
    rng = np.random.default_rng(7)
    y = 190 if g.get("subtitle") else 160
    rows = []
    while y < dh - 80:
        ln = int(rng.integers(380, 600))
        rows.append(y)
        dp.rounded_rectangle((60, y, 60 + ln, y + 14), 7, fill=(190, 184, 172, 255))
        y += 36
    hl = g.get("highlights", [])
    for k, h in enumerate(hl):
        ta = T(h["at"]) - g["t0"]
        p = ease((t - ta) / 0.35)
        if p <= 0:
            continue
        ry = rows[h.get("row", 3 + k * 5)]
        dp.rounded_rectangle((44, ry - 30, 44 + int((dw - 88) * p), ry + 44), 10, fill=(178, 202, 250, 255))
        dp.text((66, ry - 26), h["text"], font=font("ExtraBold", 50), fill=(12, 26, 66, int(255 * p)))
    paper = paper.rotate(ang, resample=Image.BICUBIC, expand=False)
    sh_ = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh_).rounded_rectangle((x0 + 10, y0 + 24, x0 + dw + 10, y0 + dh + 24), 14, fill=(0, 0, 0, 150))
    img.alpha_composite(sh_.filter(ImageFilter.GaussianBlur(18)))
    img.alpha_composite(paper, (x0, y0))
    lens = g.get("lens")
    if lens:
        la, lb = T(lens[0]) - g["t0"], T(lens[1]) - g["t0"]
        if la - 0.2 <= t <= lb + 0.4:
            u = ease_io((t - la) / max(0.3, lb - la))
            p = ease((t - la + 0.2) / 0.3) * (1 - ease((t - lb) / 0.3))
            cx = x0 + 180 + u * 340
            cy = y0 + 330 + math.sin(u * math.pi * 1.6) * 160 + u * 120
            r = 120
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
            dl = ImageDraw.Draw(lay)
            # lente: amplia a área do papel
            box = (int(cx - r / 1.6), int(cy - r / 1.6), int(cx + r / 1.6), int(cy + r / 1.6))
            crop = img.crop(box).resize((2 * r, 2 * r), Image.BICUBIC)
            m = Image.new("L", (2 * r, 2 * r), 0)
            ImageDraw.Draw(m).ellipse((0, 0, 2 * r, 2 * r), fill=int(255 * p))
            lay.paste(crop, (int(cx - r), int(cy - r)), m)
            dl.ellipse((cx - r, cy - r, cx + r, cy + r), outline=a_((30, 34, 44), p), width=14)
            ang2 = math.radians(45)
            hx, hy = cx + r * math.cos(ang2), cy + r * math.sin(ang2)
            dl.line((hx, hy, hx + 150, hy + 150), fill=a_((30, 34, 44), p), width=34)
            img.alpha_composite(lay)


def g_list(img, t, g, T):
    d = ImageDraw.Draw(img)
    p0 = ease(t / 0.35)
    if g.get("kicker"):
        ctext(d, W // 2, 250 - (1 - p0) * 30, g["kicker"], font("SemiBold", 34), a_((200, 210, 230), p0), 8)
        d.line((W // 2 - 60, 320, W // 2 + 60, 320), fill=a_(BLUE, p0), width=3)
    items = g["items"]
    n = len(items)
    rowh = 215
    ytop = 380 + (3 - n) * 60
    for k, it in enumerate(items):
        ta = T(it["at"]) - g["t0"]
        p = ease((t - ta) / 0.35)
        y = ytop + k * rowh
        box = (90, y, W - 90, y + 175)
        if p <= 0:
            rrect(d, box, 30, outline=(60, 72, 100, 160), width=2)
            continue
        lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
        dl = ImageDraw.Draw(lay)
        dx = (1 - p) * 60
        rrect(dl, (box[0] + dx, box[1], box[2] + dx, box[3]), 30, fill=(255, 255, 255, int(20 * p) + 8),
              outline=a_((120, 140, 180), 0.6 * p), width=2)
        icon = it.get("icon", g.get("icon", "check"))
        cx, cy = box[0] + 90 + dx, y + 87
        if icon == "check":
            check_icon(dl, cx, cy, 38, ease((t - ta - 0.1) / 0.4))
        elif icon == "alert":
            col = AMBER
            dl.ellipse((cx - 38, cy - 38, cx + 38, cy + 38), fill=a_(col, 0.2 * p), outline=a_(col, p), width=3)
            dl.text((cx, cy - 2), "!", font=font("ExtraBold", 50), fill=a_(col, p), anchor="mm")
        elif icon == "num":
            dl.ellipse((cx - 38, cy - 38, cx + 38, cy + 38), fill=a_(BLUE_D, p))
            dl.text((cx, cy - 2), str(k + 1), font=font("ExtraBold", 40), fill=a_(WHITE, p), anchor="mm")
        fsz = it.get("size", 54)
        f = font("ExtraBold", fsz)
        tx = box[0] + 160 + dx
        if it.get("sub"):
            dl.text((tx, y + 28), it["sub"].upper(), font=font("SemiBold", 28), fill=a_(BLUE, p))
            dl.text((tx, y + 66), it["text"], font=f, fill=a_(WHITE, p))
        else:
            dl.text((tx, y + 87), it["text"], font=f, fill=a_(WHITE, p), anchor="lm")
        img.alpha_composite(lay)


def _poly_prog(pts, u):
    """parte da polilinha até a fração u do comprimento"""
    L = [0.0]
    for a, b in zip(pts, pts[1:]):
        L.append(L[-1] + math.dist(a, b))
    tgt = L[-1] * u
    out = [pts[0]]
    for k in range(1, len(pts)):
        if L[k] <= tgt:
            out.append(pts[k])
        else:
            r = (tgt - L[k - 1]) / max(1e-6, L[k] - L[k - 1])
            a, b = pts[k - 1], pts[k]
            out.append((a[0] + (b[0] - a[0]) * r, a[1] + (b[1] - a[1]) * r))
            break
    return out


def g_chart(img, t, g, T):
    d = ImageDraw.Draw(img)
    x0, x1, y0, y1 = 130, W - 130, 300, 1000
    p0 = ease(t / 0.35)
    # grade
    for k in range(6):
        yy = y0 + k * (y1 - y0) / 5
        d.line((x0, yy, x1, yy), fill=a_((90, 110, 150), 0.25 * p0), width=2)
    d.line((x0, y1, x1, y1), fill=a_((150, 165, 195), 0.7 * p0), width=3)
    if g.get("kicker"):
        ctext(d, W // 2, 200, g["kicker"], font("SemiBold", 34), a_((200, 210, 230), p0), 8)
    if g.get("ticker"):
        tk = g["ticker"]
        ta, tb = T(tk["from"]) - g["t0"], T(tk["to"]) - g["t0"]
        u = min(1, max(0, (t - ta) / max(0.1, tb - ta)))
        labs = tk["labels"]
        k = min(len(labs) - 1, int(u * len(labs)))
        ctext(d, W // 2, 160, labs[k], font("ExtraBold", 96), a_(WHITE, p0), 6)
        for j in range(len(labs)):
            xx = x0 + (j + 0.5) * (x1 - x0) / len(labs)
            col = BLUE if j <= k else (70, 85, 115)
            d.ellipse((xx - 7, y1 + 30, xx + 7, y1 + 44), fill=a_(col, p0))
    for ln in g["lines"]:
        ta, tb = T(ln["from"]) - g["t0"], T(ln["to"]) - g["t0"]
        u = ease_io((t - ta) / max(0.1, tb - ta))
        if u <= 0:
            continue
        pts = [(x0 + px * (x1 - x0), y1 - py * (y1 - y0)) for px, py in ln["pts"]]
        part = _poly_prog(pts, u)
        col = tuple(ln.get("color", BLUE))
        if ln.get("dash"):
            for a, b in zip(part, part[1:]):
                n = max(1, int(math.dist(a, b) / 26))
                for j in range(n):
                    if j % 2 == 0:
                        pa = (a[0] + (b[0] - a[0]) * j / n, a[1] + (b[1] - a[1]) * j / n)
                        pb = (a[0] + (b[0] - a[0]) * (j + 1) / n, a[1] + (b[1] - a[1]) * (j + 1) / n)
                        d.line((pa, pb), fill=a_(col, 0.8), width=7)
        else:
            if ln.get("fill"):
                poly = part + [(part[-1][0], y1), (part[0][0], y1)]
                lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
                ImageDraw.Draw(lay).polygon(poly, fill=a_(col, 0.10))
                img.alpha_composite(lay)
                d = ImageDraw.Draw(img)
            d.line(part, fill=a_(col, 1), width=10, joint="curve")
        hx, hy = part[-1]
        d.ellipse((hx - 16, hy - 16, hx + 16, hy + 16), fill=a_(col, 1), outline=a_(WHITE, 1), width=5)
        if ln.get("label") and u > 0.05:
            pa = ease((t - T(ln.get("label_at", ln["from"])) + g["t0"]) / 0.3)
            if pa > 0:
                f = font("ExtraBold", 50)
                s = ln["label"]
                tw = f.getlength(s)
                bx = min(max(hx - tw / 2 - 26, 40), W - tw - 92)
                by = hy - 120 if ln.get("label_pos", "up") == "up" else hy + 50
                rrect(d, (bx, by, bx + tw + 52, by + 84), 42, fill=a_(col, pa))
                d.text((bx + 26, by + 42), s, font=f, fill=a_((10, 16, 30), pa), anchor="lm")


def g_gauge(img, t, g, T):
    d = ImageDraw.Draw(img)
    cx, cy, r = W // 2, 620, 300
    p0 = ease(t / 0.4)
    d.ellipse((cx - r, cy - r, cx + r, cy + r), outline=a_((60, 74, 104), p0), width=26)
    u = ease_io(t / 1.6)
    d.arc((cx - r, cy - r, cx + r, cy + r), -90, -90 + 290 * u, fill=a_(BLUE, p0), width=26)
    d.text((cx, cy - 20), "%", font=font("ExtraBold", 300), fill=a_(WHITE, p0), anchor="mm")
    if g.get("kicker"):
        ctext(d, cx, 200, g["kicker"], font("SemiBold", 38), a_((210, 220, 238), p0), 12)


def g_minis(img, t, g, T):
    """painel de mini-gráficos abstratos (cenário econômico)"""
    d = ImageDraw.Draw(img)
    rng = np.random.default_rng(11)
    cells = [(150, 260), (570, 260), (150, 640), (570, 640)]
    for k, (x, y) in enumerate(cells):
        p = ease((t - 0.12 * k) / 0.35)
        if p <= 0:
            continue
        rrect(d, (x, y, x + 360, y + 320), 28, fill=(255, 255, 255, int(16 * p) + 6),
              outline=a_((110, 130, 170), 0.5 * p), width=2)
        ys = np.cumsum(rng.normal(0, 1, 9))
        ys = (ys - ys.min()) / (np.ptp(ys) + 1e-6)
        u = ease_io((t - 0.12 * k) / 1.2)
        pts = [(x + 40 + j * 35, y + 260 - v * 170) for j, v in enumerate(ys)]
        part = _poly_prog(pts, u)
        if len(part) > 1:
            d.line(part, fill=a_(BLUE if k % 2 == 0 else AMBER, p), width=6, joint="curve")


def g_cta(img, t, g, T):
    """botão sobre o falante (não é tela cheia)"""
    p = ease(t / 0.35)
    tap = T(g["tap"]) - g["t0"]
    s = 1.0 - 0.06 * math.sin(min(1, max(0, (t - tap) / 0.25)) * math.pi)
    lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
    dl = ImageDraw.Draw(lay)
    bw, bh = 560 * s, 120 * s
    cx, cy = W / 2, 1600 + (1 - p) * 40
    rrect(dl, (cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2), bh / 2, fill=a_(BLUE, p))
    dl.text((cx, cy), g["text"], font=font("ExtraBold", int(52 * s)), fill=a_((8, 14, 30), p), anchor="mm")
    if t > tap - 0.4:
        u = ease((t - tap + 0.4) / 0.4)
        hx, hy = cx + bw / 2 - 50 + (1 - u) * 120, cy + 30 + (1 - u) * 140
        dl.ellipse((hx - 30, hy - 30, hx + 30, hy + 30), fill=(255, 255, 255, int(200 * p)))
        if t > tap:
            rr = 30 + (t - tap) * 220
            aa = max(0, 1 - (t - tap) / 0.5)
            dl.ellipse((hx - rr, hy - rr, hx + rr, hy + rr), outline=(255, 255, 255, int(180 * aa)), width=4)
    img.alpha_composite(lay)


def g_stats(img, t, g, T):
    """números grandes empilhados (falados no vídeo)"""
    d = ImageDraw.Draw(img)
    p0 = ease(t / 0.35)
    if g.get("kicker"):
        ctext(d, W // 2, 230, g["kicker"], font("SemiBold", 32), a_((200, 210, 230), p0), 7)
        d.line((W // 2 - 60, 296, W // 2 + 60, 296), fill=a_(BLUE, p0), width=3)
    y = 360
    for it in g["items"]:
        p = ease((t - (T(it["at"]) - g["t0"])) / 0.35)
        if p > 0:
            col = tuple(it.get("color", WHITE))
            f = font("ExtraBold", it.get("size", 170))
            s = it["big"]
            # contador para números
            ctext(d, W // 2, y + (1 - p) * 40, s, f, a_(col, p))
            if it.get("small"):
                ctext(d, W // 2, y + it.get("size", 170) + 30, it["small"].upper(), font("Bold", 40), a_((215, 222, 238), p), 5)
        y += it.get("size", 170) + 150


def g_phone(img, t, g, T):
    """celular com tela do app: limite disponível"""
    d = ImageDraw.Draw(img)
    pw, ph = 600, 1040
    px, py = (W - pw) // 2, 120 + int((1 - ease(t / 0.4)) * 80)
    rrect(d, (px, py, px + pw, py + ph), 72, fill=(16, 22, 36, 255), outline=(70, 80, 100, 255), width=4)
    rrect(d, (px + 18, py + 18, px + pw - 18, py + ph - 18), 58, fill=(240, 242, 247, 255))
    d.rounded_rectangle((W // 2 - 70, py + 34, W // 2 + 70, py + 64), 15, fill=(8, 10, 16, 255))
    d.text((px + 60, py + 110), g.get("app", "Cartão de crédito"), font=font("ExtraBold", 40), fill=(20, 26, 40, 255))
    # cartão
    cx0, cy0 = px + 60, py + 190
    rrect(d, (cx0, cy0, px + pw - 60, cy0 + 290), 30, fill=(28, 40, 70, 255))
    rrect(d, (cx0 + 40, cy0 + 60, cx0 + 120, cy0 + 120), 12, fill=(214, 180, 110, 255))
    d.text((cx0 + 40, cy0 + 200), "•••• •••• •••• 4821", font=font("SemiBold", 34), fill=(200, 210, 230, 255))
    d.text((px + 60, py + 540), "Limite disponível", font=font("Medium", 36), fill=(110, 118, 135, 255))
    ta = T(g["at"]) - g["t0"]
    u = ease_io((t - ta) / 0.6)
    a0, a1 = g.get("from_val", ""), g["to_val"]
    val = a0 if u < 0.5 and a0 else a1
    col = (20, 26, 40) if u < 0.5 and a0 else RED
    d.text((px + 60, py + 595), val, font=font("ExtraBold", 92), fill=col + (255,))
    rrect(d, (px + 60, py + 760, px + pw - 60, py + 790), 15, fill=(222, 226, 234, 255))
    fillw = (pw - 120) * (1 - u) * g.get("bar0", 0.7)
    if fillw > 4:
        rrect(d, (px + 60, py + 760, px + 60 + fillw, py + 790), 15, fill=BLUE_D + (255,))


def g_calendar(img, t, g, T):
    d = ImageDraw.Draw(img)
    p0 = ease(t / 0.35)
    if g.get("kicker"):
        ctext(d, W // 2, 190, g["kicker"], font("SemiBold", 32), a_((200, 210, 230), p0), 7)
    x0, y0, cw, chh = 110, 300, 123, 118
    rrect(d, (x0 - 30, y0 - 40, x0 + 7 * cw + 30, y0 + 6 * chh + 60), 34, fill=(240, 236, 228, int(255 * p0)))
    if g.get("title"):
        ctext(d, W // 2, y0 - 10, g["title"], font("ExtraBold", 46), a_((30, 36, 52), p0), 10)
    ndays, first = g.get("days", 31), g.get("first", 0)
    hl = set(g.get("highlight", []))
    xs = g.get("cross")
    nx = 0
    if xs:
        ta, tb = T(xs["from"]) - g["t0"], T(xs["to"]) - g["t0"]
        nx = int(xs["n"] * min(1, max(0, (t - ta) / max(0.1, tb - ta))))
    for dd in range(ndays):
        k = dd + first
        cx = x0 + (k % 7) * cw + cw / 2
        cy = y0 + 90 + (k // 7) * chh
        num = str(dd + 1)
        if dd + 1 in hl:
            ph = ease((t - (T(g["hl_at"]) - g["t0"])) / 0.35)
            d.ellipse((cx - 44, cy - 44, cx + 44, cy + 44), fill=a_(RED, ph))
        d.text((cx, cy), num, font=font("Bold", 40), fill=a_((60, 64, 76), p0), anchor="mm")
        if dd < nx:
            d.line((cx - 34, cy - 34, cx + 34, cy + 34), fill=a_(RED, 0.9), width=7)
            d.line((cx - 34, cy + 34, cx + 34, cy - 34), fill=a_(RED, 0.9), width=7)
    if g.get("big"):
        pb = ease((t - (T(g["big_at"]) - g["t0"])) / 0.35)
        if pb > 0:
            lay = Image.new("RGBA", img.size, (0, 0, 0, 0))
            dl = ImageDraw.Draw(lay)
            rrect(dl, (W // 2 - 230, 520, W // 2 + 230, 860), 40, fill=(10, 18, 36, int(235 * pb)))
            dl.text((W // 2, 650), g["big"], font=font("ExtraBold", 190), fill=a_(WHITE, pb), anchor="mm")
            dl.text((W // 2, 790), g.get("big_small", ""), font=font("serif", 76), fill=a_(BLUE, pb), anchor="mm")
            img.alpha_composite(lay)


def g_bars(img, t, g, T):
    d = ImageDraw.Draw(img)
    p0 = ease(t / 0.35)
    if g.get("kicker"):
        ctext(d, W // 2, 200, g["kicker"], font("SemiBold", 32), a_((200, 210, 230), p0), 7)
    base = 1020
    d.line((120, base, W - 120, base), fill=a_((150, 165, 195), p0), width=3)
    n = len(g["bars"])
    bw = 260
    gap = (W - 240 - n * bw) / (n + 1)
    vmax = max(b["v"] for b in g["bars"])
    for k, b in enumerate(g["bars"]):
        u = ease((t - (T(b["at"]) - g["t0"])) / 0.6)
        if u <= 0:
            continue
        x = 120 + gap + k * (bw + gap)
        h = 620 * b["v"] / vmax * u
        col = tuple(b.get("color", BLUE))
        rrect(d, (x, base - max(h, 12), x + bw, base), 18, fill=a_(col, 1))
        ctext(d, x + bw / 2, base - max(h, 12) - 90, b["label"], font("ExtraBold", 64), a_(WHITE, u))
        if b.get("sub"):
            ctext(d, x + bw / 2, base + 26, b["sub"].upper(), font("Bold", 30), a_((200, 210, 230), u), 4)


def g_card(img, t, g, T):
    """cartão de crédito com etiquetas que entram na fala"""
    d = ImageDraw.Draw(img)
    p0 = ease(t / 0.4)
    cw, chh = 720, 440
    x0, y0 = (W - cw) // 2, 210 + (1 - p0) * 60
    sh_ = Image.new("RGBA", img.size, (0, 0, 0, 0))
    ImageDraw.Draw(sh_).rounded_rectangle((x0 + 10, y0 + 30, x0 + cw + 10, y0 + chh + 30), 40, fill=(0, 0, 0, 170))
    img.alpha_composite(sh_.filter(ImageFilter.GaussianBlur(24)))
    d = ImageDraw.Draw(img)
    rrect(d, (x0, y0, x0 + cw, y0 + chh), 40, fill=(30, 34, 44, 255), outline=(90, 100, 120, 255), width=2)
    rrect(d, (x0 + 60, y0 + 120, x0 + 170, y0 + 200), 16, fill=(214, 180, 110, 255))
    d.text((x0 + 60, y0 + 310), "•••• •••• •••• 4821", font=font("SemiBold", 44), fill=(210, 216, 230, 255))
    d.text((x0 + 60, y0 + 50), "LIMITE", font=font("Bold", 30), fill=(150, 160, 180, 255))
    for k, c in enumerate(g["chips"]):
        p = ease((t - (T(c["at"]) - g["t0"])) / 0.35)
        if p <= 0:
            continue
        f = font("ExtraBold", 52)
        s = c["text"]
        tw = f.getlength(s)
        y = y0 + chh + 80 + k * 130 + (1 - p) * 30
        col = tuple(c.get("color", BLUE))
        rrect(d, (W / 2 - tw / 2 - 36, y, W / 2 + tw / 2 + 36, y + 96), 48, fill=a_(col, p))
        d.text((W / 2, y + 48), s, font=f, fill=a_((10, 16, 30), p), anchor="mm")


GFX = {"notif": g_notif, "doc": g_doc, "list": g_list, "chart": g_chart, "gauge": g_gauge,
       "minis": g_minis, "cta": g_cta, "stats": g_stats, "phone": g_phone,
       "calendar": g_calendar, "bars": g_bars, "card": g_card}


# ----------------------------------------------------------------------------- render

def main():
    spec_path = sys.argv[1]
    spec = json.load(open(spec_path))
    preview = None
    if "--preview" in sys.argv:
        preview = [float(x) for x in sys.argv[sys.argv.index("--preview") + 1].split(",")]
    name = spec["name"]
    work = os.path.join(os.getcwd(), "work_" + name)
    os.makedirs(work, exist_ok=True)
    base = os.getcwd()
    src = os.path.join(base, spec["src"])
    spec["src"] = src

    # transcrição: correções e alinhamento
    trp = os.path.join(work, "tr_aligned.json")
    if not os.path.exists(trp):
        tr = json.load(open(os.path.join(base, spec["tr"])))
        for i, w in enumerate(tr["words"]):
            w["oi"] = i
        for k, v in spec.get("fix", {}).items():  # índices originais
            tr["words"][int(k)]["word"] = v
        for k in sorted((int(x) for x in spec.get("merge", [])), reverse=True):  # junta k+1 em k
            tr["words"][k]["end"] = tr["words"][k + 1]["end"]
            del tr["words"][k + 1]
            for sg in tr["segments"]:
                if sg["w0"] > k:
                    sg["w0"] -= 1
                if sg["w1"] > k:
                    sg["w1"] -= 1
        realign(tr, src)
        json.dump(tr, open(trp, "w"), ensure_ascii=False, indent=1)
    tr = json.load(open(trp))
    words = tr["words"]
    O2N = {}
    for i, w in enumerate(words):
        O2N[w["oi"]] = i
    for o in range(max(O2N) + 1):
        if o not in O2N:
            O2N[o] = O2N[o - 1]
    dur = float(sh("ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src).stdout)

    parts, _ = plan_parts(spec, words, dur)
    mp, total, offs = tmap(parts)
    print(f"{name}: {len(parts)} trechos, {dur:.2f}s -> {total:.2f}s")

    def T(wi, edge="start"):
        if isinstance(wi, str) and wi.endswith("e"):
            return mp(words[O2N[int(wi[:-1])]]["end"])
        return mp(words[O2N[int(wi)]]["start"])

    cards = parse_cards(spec, words, mp)

    # enquadramento por trecho
    fr = spec["frame"]  # {"fx":.5,"fy":.31,"zooms":[a,b]}
    looks = spec.get("looks", [])
    part_cfg = []
    for k, (a, b) in enumerate(parts):
        z = fr["zooms"][k % len(fr["zooms"])]
        cfg = dict(z=z, bw=False, push=fr.get("push", 0.03))
        for lk in looks:
            wa, wb = words[O2N[lk["w"][0]]]["start"], words[O2N[lk["w"][1]]]["end"]
            if a < wb and b > wa:
                cfg.update({k2: v for k2, v in lk.items() if k2 != "w"})
        part_cfg.append(cfg)

    # 1) vídeo do falante (1 arquivo por trecho, enquadrado em 1080x1920)
    iw, ih = 2160, 3840
    seg_files = []
    for k, ((a, b), cfg) in enumerate(zip(parts, part_cfg)):
        z = cfg["z"]
        cw, ch = iw / z, ih / z
        cx = fr["fx"] * iw
        cy = fr["fy"] * ih + (0.5 - fr.get("face_out", 0.34)) * ch
        x = min(max(0, cx - cw / 2), iw - cw)
        y = min(max(0, cy - ch / 2), ih - ch)
        cw, ch, x, y = int(cw) // 2 * 2, int(ch) // 2 * 2, int(x), int(y)
        nfr = int(round((b - a) * FPS))
        out = os.path.join(work, f"p{k:02d}_{z}_{int(cfg['bw'])}_{a}_{b}.mp4")
        seg_files.append((out, nfr))
        if os.path.exists(out):
            continue
        vf = f"crop={cw}:{ch}:{x}:{y},scale={W}:{H}:flags=lanczos"
        if cfg["bw"]:
            vf += ",hue=s=0,eq=contrast=1.12:brightness=-0.02"
        sh("ffmpeg", "-y", "-v", "error", "-ss", f"{a:.4f}", "-i", src, "-frames:v", str(nfr), "-an", "-vf", vf,
           "-c:v", "libx264", "-crf", "12", "-preset", "veryfast", "-pix_fmt", "yuv420p", "-r", str(FPS), out)
    nframes = sum(n for _, n in seg_files)

    # 2) áudio
    aud = os.path.join(work, "audio.wav")
    if not os.path.exists(aud) or preview is None:
        fl, labels = [], []
        for k, (a, b) in enumerate(parts):
            n = int(round((b - a) * FPS))
            d_ = n / FPS
            fl.append(f"[0:a]atrim=start={a:.4f}:duration={d_:.4f},asetpts=PTS-STARTPTS,"
                      f"afade=t=in:d=0.008,afade=t=out:st={d_ - 0.012:.4f}:d=0.012[a{k}]")
            labels.append(f"[a{k}]")
        fl.append("".join(labels) + f"concat=n={len(parts)}:v=0:a=1,highpass=f=70[cat]")
        raw = os.path.join(work, "audio_raw.wav")
        sh("ffmpeg", "-y", "-v", "error", "-i", src, "-filter_complex", ";".join(fl), "-map", "[cat]",
           "-ar", "48000", "-ac", "2", raw)
        r = subprocess.run(["ffmpeg", "-hide_banner", "-i", raw, "-af",
                            "loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json", "-f", "null", "-"],
                           capture_output=True, text=True)
        m = json.loads(r.stderr[r.stderr.rindex("{"):])
        ln = (f"loudnorm=I=-14:TP=-1.5:LRA=9:measured_I={m['input_i']}:measured_TP={m['input_tp']}:"
              f"measured_LRA={m['input_lra']}:measured_thresh={m['input_thresh']}:offset={m['target_offset']}:"
              f"linear=true")
        sh("ffmpeg", "-y", "-v", "error", "-i", raw, "-af", ln + ",alimiter=limit=0.79:level=false", "-ar", "48000", aud)

    # 3) composição quadro a quadro
    gfx = []
    for g in spec.get("gfx", []):
        g = dict(g)
        g["t0"] = T(g["from"]) - g.get("lead", 0.05)
        g["t1"] = T(g["to"]) if not str(g["to"]).endswith("e") else T(g["to"])
        gfx.append(g)

    cap_y = spec.get("caption_y", 1250)

    def compose(base, t):
        img = base.convert("RGBA")
        # push-in suave dentro do trecho
        for g in gfx:
            if g["t0"] <= t < g["t1"] and g["type"] != "cta":
                bg = background()
                GFX[g["type"]](bg, t - g["t0"], g, T)
                # entrada: leve zoom-out
                e = ease((t - g["t0"]) / 0.22)
                if e < 1:
                    s = 1.06 - 0.06 * e
                    bw_, bh_ = int(W * s), int(H * s)
                    bg = bg.resize((bw_, bh_), Image.BILINEAR).crop(((bw_ - W) // 2, (bh_ - H) // 2,
                                                                     (bw_ - W) // 2 + W, (bh_ - H) // 2 + H))
                img = bg
        for g in gfx:
            if g["type"] == "cta" and g["t0"] <= t < g["t1"]:
                g_cta(img, t - g["t0"], g, T)
        for c in cards:
            if c.start <= t < c.end:
                cy = cap_y
                render_card(img, c, t, cy)
        return img.convert("RGB")

    def push(frame, t):
        k = max(i for i, o in enumerate(offs) if o <= t + 1e-6)
        a, b = parts[k]
        u = (t - offs[k]) / max(0.04, b - a)
        s = 1.0 + part_cfg[k]["push"] * u
        if s <= 1.001:
            return frame
        bw_, bh_ = int(W * s) // 2 * 2, int(H * s) // 2 * 2
        im = frame.resize((bw_, bh_), Image.BICUBIC)
        return im.crop(((bw_ - W) // 2, int((bh_ - H) * 0.4), (bw_ - W) // 2 + W, int((bh_ - H) * 0.4) + H))

    listf = os.path.join(work, "list.txt")
    with open(listf, "w") as f:
        for p, _ in seg_files:
            f.write(f"file '{p}'\n")

    if preview:
        dec = subprocess.Popen(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", listf,
                                "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
        want = sorted(int(round(t * FPS)) for t in preview)
        shots = []
        for i in range(nframes):
            buf = dec.stdout.read(W * H * 3)
            if len(buf) < W * H * 3:
                break
            if i in want:
                t = i / FPS
                fr_ = push(Image.frombytes("RGB", (W, H), buf), t)
                shots.append(compose(fr_, t).resize((360, 640)))
            if i > want[-1]:
                break
        dec.kill()
        cols = min(6, len(shots))
        rows = math.ceil(len(shots) / cols)
        sheet = Image.new("RGB", (360 * cols, 640 * rows))
        for j, s in enumerate(shots):
            sheet.paste(s, ((j % cols) * 360, (j // cols) * 640))
        outp = os.path.join(work, "preview.jpg")
        sheet.save(outp, quality=88)
        print("preview:", outp)
        return

    final = os.path.join(base, spec["out"])
    dec = subprocess.Popen(["ffmpeg", "-v", "error", "-f", "concat", "-safe", "0", "-i", listf,
                            "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    enc = subprocess.Popen(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
                            "-r", str(FPS), "-i", "-", "-i", aud, "-map", "0:v", "-map", "1:a",
                            "-c:v", "libx264", "-preset", "slow", "-crf", "17", "-profile:v", "high",
                            "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_primaries", "bt709",
                            "-color_trc", "bt709", "-c:a", "aac", "-b:a", "192k", "-shortest",
                            "-movflags", "+faststart", final], stdin=subprocess.PIPE)
    for i in range(nframes):
        buf = dec.stdout.read(W * H * 3)
        if len(buf) < W * H * 3:
            break
        t = i / FPS
        frame = push(Image.frombytes("RGB", (W, H), buf), t)
        enc.stdin.write(compose(frame, t).tobytes())
        if i % 100 == 0:
            print(f"  quadro {i}/{nframes}", flush=True)
    enc.stdin.close()
    enc.wait()
    dec.wait()
    # relatório de tempos
    json.dump({"parts": parts, "total": total,
               "cards": [[round(c.start, 2), round(c.end, 2), " / ".join(" ".join(t for t, _ in it) for _, it in c.lines)]
                         for c in cards]},
              open(os.path.join(work, "report.json"), "w"), ensure_ascii=False, indent=1)
    print("ok:", final)


if __name__ == "__main__":
    main()
