#!/usr/bin/env python3
"""Bygger batches.json til k.kaffesyndikatet.dk fra Artisans ristelogs (Henrik, 11-12-2026).

  gen_batches.py            # skriv ../batches.json
  gen_batches.py --push     # skriv og git push hvis noget er ændret

Kun offentlig data: kaffe, oprindelse, ristegrad, ristedato, råvarelot, ristekurve (BT) og nøgletal.
Ingen vægte, ingen kunder, ingen noter.
"""
import ast, json, os, re, subprocess, sys

GD = os.path.expanduser("~/Library/CloudStorage/GoogleDrive-jesper@kaffesyndikatet.dk")
ALOG_DIR = os.path.join(GD, "Mit drev", "Ristninger - TOPER (iMac)")  # Linux-iMac'en rister fra 12-2026
CONF = os.path.join(GD, "Mit drev", "Etiketter til print (risteriet)", "etiketter.json")
SITE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UD = os.path.join(SITE, "batches.json")
MIN_BATCH = 1
import datetime
# Poser står højst 2-3 måneder. Kun ristninger fra de sidste 180 dage kommer på siden.
GRAENSE = (datetime.date.today() - datetime.timedelta(days=180)).isoformat()
ADVARSLER = []

RISTEGRAD = [["medium-lys", "MEDIUM-LYS"], ["me-lys", "MEDIUM-LYS"], ["me lys", "MEDIUM-LYS"], ["medium-mørk", "MEDIUM-MØRK"], ["me-mø", "MEDIUM-MØRK"], ["me mø", "MEDIUM-MØRK"], ["me mør", "MEDIUM-MØRK"],
             ["med mørk", "MEDIUM-MØRK"], ["mørk", "MØRK"], ["mø", "MØRK"], ["medium", "MEDIUM"], ["med", "MEDIUM"],
             ["me", "MEDIUM"], ["lys", "LYS"]]
SLUG = {"MEDIUM-MØRK": "medium-moerk", "MØRK": "moerk", "MEDIUM": "medium", "MEDIUM-LYS": "medium-lys", "LYS": "lys"}
VARSEL_OK = {"96"}  # Medium-lys er ikke fast vare og varsles kun, når Jesper siger ja (30-12-2026: #96).
INTET_VARSEL = set()  # HKS-numre uden ristevarsel, fx {"97"}. Jesper 30-12-2026: #97 må gerne varsles.
INTET_VARSEL_DATO = {"2027-01-04"}  # Ristedage uden ristevarsel. Jesper 01-01-2027: 4/1 er Lyngbygaards kaffe.
AGTRON_FRA = "2026-12-29"  # Camilla 30-12-2026: siden følger etiketten, som bruger Agtron. Ældre ristninger er trykt efter filnavnet.


def agtron_grad(conf, d):
    t = conf.get("agtron_ristegrad") or {}
    v = next((float(d.get(f) or 0) for f in ("ground_color", "whole_color") if float(d.get(f) or 0) > 0), 0)
    if not v or not t.get("graenser") or (d.get("roastisodate") or "") < AGTRON_FRA:
        return None
    return next((g for m, g in sorted(t["graenser"], key=lambda x: x[0]) if v <= m), t.get("over"))


def ristegrad(navn, noter):
    m = re.search(r"RISTEGRAD:\s*([^\n,]+)", noter or "", re.I)
    if m:
        return m.group(1).strip().upper()
    t = " " + re.sub(r"[_#]", " ", navn.lower()) + " "
    for a, b in RISTEGRAD:
        if re.search(r"(?<![a-zæøå])" + re.escape(a) + r"(?![a-zæøå])", t):
            return b
    return None


def kaffe(conf, tekst):
    t = " " + tekst.lower().replace("_", " ") + " "
    for k, v in conf["kaffer"].items():
        if any(m in t for m in v["match"]):
            return k
    return None


def varsel_felter(conf, d, navn):
    noter = d.get("roastingnotes") or ""
    m = re.search(r"ETIKETTER:\s*([^\n]+)", noter, re.I)
    privat = (not m) or bool(re.search(r"(^|[\s,;])std\b", m.group(1), re.I))
    w = d.get("weight") or [0, 0, "Kg"]
    kb, kn = kaffe(conf, d.get("beans") or ""), kaffe(conf, navn)
    return {"privat": privat, "vejet": bool(float(w[1] or 0)),
            "start": f"{d.get('roastisodate')}T{d.get('roasttime') or '00:00:00'}",
            "konflikt": bool(kb and kn and kb != kn), "noegle": kb or kn}


def kurve(d):
    tx, bt = d.get("timex") or [], d.get("temp2") or []
    ti = d.get("timeindex") or [0] * 8
    if not tx or not bt:
        return None
    start = ti[0] if ti[0] < len(tx) else 0
    slut = ti[6] if len(ti) > 6 and ti[6] else len(tx) - 1
    t0 = tx[start]
    pts, sidst = [], -99
    for i in range(start, min(slut + 1, len(tx), len(bt))):
        t = tx[i] - t0
        if t - sidst >= 10 and bt[i] and bt[i] > 0:
            pts.append([round(t), round(bt[i], 1)])
            sidst = t
    return pts


def main():
    conf = json.load(open(CONF))
    ud = {}
    for f in sorted(os.listdir(ALOG_DIR)):
        if not f.endswith(".alog"):
            continue
        try:
            d = ast.literal_eval(open(os.path.join(ALOG_DIR, f), encoding="utf-8").read())
        except Exception:
            continue
        nr = d.get("roastbatchnr")
        if not nr or int(nr) < MIN_BATCH:
            continue
        navn = os.path.splitext(f)[0]
        k = kaffe(conf, (d.get("beans") or "") + " " + navn)
        if not k:
            continue
        rg = agtron_grad(conf, d) or ristegrad(navn, d.get("roastingnotes"))
        K = conf["kaffer"][k]
        c = d.get("computed") or {}
        ristet = d.get("roastisodate") or ""
        if ristet < GRAENSE:
            continue
        noegle = str(int(nr))
        if noegle in ud:
            # Artisans tæller er nulstillet før. Samme nummer to gange inden for 180 dage gør koderne tvetydige.
            ADVARSLER.append(f"HKS#{noegle} findes to gange: {ud[noegle]['ristet']} og {ristet}. Den nyeste bruges.")
            if ud[noegle]["ristet"] > ristet:
                continue
        ud[noegle] = {
            "batch": f"HKS#{int(nr)}",
            "kaffe": K["navn"], "oprindelse": K["oprindelse"], "process": K.get("process", ""),
            "ristegrad": rg or "", "profil": f"{k}-{SLUG.get(rg, 'medium')}",
            "ristet": ristet, "lot": K.get("lot", ""),
            "tid_s": c.get("DROP_time"), "foerste_knaek_s": c.get("FCs_time"), "drop_bt": c.get("DROP_BT"),
            "kurve_bt": kurve(d),
            # Ristevarsel (Jesper 14-12): Listmonk-serveren læser disse felter og sender varslet selv.
            "varsel": varsel_felter(conf, d, navn),
        }
        if (rg == "MEDIUM-LYS" and noegle not in VARSEL_OK) or noegle in INTET_VARSEL or ristet in INTET_VARSEL_DATO:
            ud[noegle]["varsel"]["privat"] = False  # Camilla 30-12-2026: findes ikke som vare i webshoppen, så intet ristevarsel
    for a in ADVARSLER:
        print("ADVARSEL:", a, file=sys.stderr)
    ny = json.dumps(ud, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    gammel = open(UD).read() if os.path.exists(UD) else ""
    if ny != gammel:
        open(UD, "w").write(ny)
        print(f"batches.json opdateret: {len(ud)} batches")
        if "--push" in sys.argv:
            subprocess.run(["git", "add", "batches.json"], cwd=SITE, check=True)
            subprocess.run(["git", "commit", "-q", "-m", "Batchdata opdateret"], cwd=SITE, check=True)
            subprocess.run(["git", "push", "-q"], cwd=SITE, check=True)
    else:
        print(f"uændret: {len(ud)} batches")


if __name__ == "__main__":
    main()
