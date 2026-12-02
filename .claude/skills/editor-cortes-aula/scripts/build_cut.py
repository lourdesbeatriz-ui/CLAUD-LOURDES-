#!/usr/bin/env python3
"""Monta um corte no padrão CPL a partir de uma especificação JSON (fonte, trechos, correções e destaques).

Fluxo: corrige palavras → realinha tempos por sílaba (align.py) → tighten (sem cortar palavras) →
facecenter → destaques ancorados em índices de palavra → legendas ASS. O render é feito depois:
  python3 render.py <dir>/v2_<nome>.final.edl.json --subs <dir>/v2_<nome>.ass -o saida.mp4

Uso:
  python3 build_cut.py spec.json [nome ...]

spec.json:
{
  "dir": "/caminho/da/pasta",                # onde estão fonte e transcrição; saídas vão para cá
  "cuts": {
    "nome": {
      "src": "video.mp4", "tr": "transcricao.json", "title": "...", "zoom": 1.0,
      "fix": {"12": "palavra"},                # índice → texto ("" = sem legenda para essa palavra)
      "segs": [[ini, fim, "hook"], [ini, fim, null]],
      "drop": [[ini, fim]],                    # opcional: trechos a remover (gagueira)
      "emph": [[i0, i1, "linha 1", "linha 2"]],# destaques: da palavra i0 até i1
      "fc": ["--min-face", "12"],              # argumentos extras do facecenter
      "style": {}                              # opcional: sobrescreve o estilo
    }
  }
}
Padrão (pedidos da usuária): cor original, sem efeitos sonoros, destaque menor, legenda com halo.
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from align import realign  # noqa: E402

BASE = {"layout": "crop", "video_preset": "nenhum", "audio_preset": "limpo", "rnn_mix": 0.8,
        "lowpass_hz": 13000, "sfx_auto": False, "sharpen": 0.6,
        "style": {"preset": "cpl", "caption_y": 1520, "emph_y": 1450, "emph_size": 80, "emph2_size": 128,
                  "halo_alpha": 0x30, "halo": 5},
        "tighten": {"max_pause": 0.5, "pad": 0.2, "remove_fillers": True}}


def run(cwd, *a):
    r = subprocess.run(a, cwd=cwd, capture_output=True, text=True)
    if r.returncode:
        print(r.stdout[-2000:], r.stderr[-2000:])
        raise SystemExit(f"falhou: {a[:3]}")
    return r.stdout


def build(d, key, c):
    tr = json.load(open(os.path.join(d, c["tr"])))
    for i, s in c.get("fix", {}).items():
        tr["words"][int(i)]["word"] = s
    realign(tr, os.path.join(d, c["src"]))
    trp = os.path.join(d, f"tr_{key}_v2.json")
    json.dump(tr, open(trp, "w"), ensure_ascii=False, indent=1)
    style = dict(BASE["style"], **c.get("style", {}))
    edl = dict(BASE, style=style, source=c["src"], title=c.get("title", key), base_zoom=c.get("zoom", 1.0),
               max_zoom=max(1.5, c.get("zoom", 1.0)), drop_words=c.get("drop", []),
               segments=[dict(start=a, end=b, **({"role": r} if r else {})) for a, b, r in c["segs"]])
    ep = os.path.join(d, f"v2_{key}.edl.json")
    fp = os.path.join(d, f"v2_{key}.final.edl.json")
    json.dump(edl, open(ep, "w"), ensure_ascii=False, indent=1)
    out = run(d, "python3", f"{HERE}/tighten.py", ep, trp, "-o", fp)
    print(key, [ln for ln in out.splitlines() if ln.startswith(("Total", "ALERTA"))])
    run(d, "python3", f"{HERE}/facecenter.py", fp, *c.get("fc", []))
    e = json.load(open(fp))
    W = tr["words"]
    T, o = {}, 0.0
    for sg in e["segments"]:
        for p in sg["parts"]:
            for i in p["words"]:
                T.setdefault(i, (o + W[i]["start"] - p["start"], o + W[i]["end"] - p["start"]))
            o += p["end"] - p["start"]
    em = []
    for i0, i1, l1, l2 in c.get("emph", []):
        if i0 not in T or i1 not in T:
            print("  destaque fora do corte:", l1)
            continue
        em.append({"start": round(max(0.0, T[i0][0] - 0.05), 2), "end": round(T[i1][1] + 0.12, 2),
                   "line1": l1, "line2": l2})
    em.sort(key=lambda x: x["start"])
    for x, y in zip(em, em[1:]):
        x["end"] = min(x["end"], round(y["start"] - 0.05, 2))
    e["emphasis"] = em
    json.dump(e, open(fp, "w"), ensure_ascii=False, indent=1)
    run(d, "python3", f"{HERE}/captions.py", fp, trp, "-o", os.path.join(d, f"v2_{key}.ass"))
    print(f"  duração {o:.1f}s, {len(em)} destaques")


def main():
    spec = json.load(open(sys.argv[1]))
    d = spec["dir"]
    for key in sys.argv[2:] or spec["cuts"]:
        build(d, key, spec["cuts"][key])


if __name__ == "__main__":
    main()
