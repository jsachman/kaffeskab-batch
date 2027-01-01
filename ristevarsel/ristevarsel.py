#!/usr/bin/env python3
"""Ristevarsel på Listmonk-serveren (Jesper 14-12-2026: helt automatisk efter hver ristning).

Kilde: https://k.kaffesyndikatet.dk/batches.json, som etiketflowet på Mac'en opdaterer ved hver ny
ristning. Tekster og links: ristevarsel-config.json samme sted. Kører hvert 5. minut (systemd-timer).
Hændelsen er et nyt HKS-nr. Et HKS-nr sendes aldrig to gange (/var/lib/ristevarsel/state.json).

  ristevarsel.py vis     viser mailen, sender intet
  ristevarsel.py test    sender mailen som test til test_adresse
  ristevarsel.py koer    timeren
  ristevarsel.py opdater giver planlagte, endnu ikke sendte varsler det nyeste udseende
Nøgle: /etc/ristevarsel.env med LISTMONK_USER og LISTMONK_TOKEN (API-bruger med kampagnerettigheder).
"""
import datetime, html, json, os, sys, urllib.request

FEED = "https://k.kaffesyndikatet.dk/batches.json"
CONF_URL = "https://k.kaffesyndikatet.dk/ristevarsel-config.json"
LAYOUT_URL = "https://k.kaffesyndikatet.dk/ristevarsel/layout.html"
API = "http://127.0.0.1:9000"
VAR = "/var/lib/ristevarsel"
STATE = os.path.join(VAR, "state.json")
NTFY = "https://ntfy.sh/kaffesyndikat-priser-1d9997eaa7"
UGEDAG = ["mandag", "tirsdag", "onsdag", "torsdag", "fredag", "lørdag", "søndag"]
MDR = ["januar", "februar", "marts", "april", "maj", "juni", "juli", "august", "september", "oktober", "november", "december"]


def hent(url, cache):
    p = os.path.join(VAR, cache)
    try:
        with urllib.request.urlopen(url + "?t=" + str(int(datetime.datetime.now().timestamp())), timeout=20) as r:
            data = json.loads(r.read())
        json.dump(data, open(p, "w"), ensure_ascii=False)
        return data
    except Exception:
        return json.load(open(p))  # sidste kendte version


def layout():
    """Mailens udseende (01-01-2027). Hentes udefra, så den kan rettes uden adgang til serveren."""
    p = os.path.join(VAR, "layout.html")
    try:
        with urllib.request.urlopen(LAYOUT_URL + "?t=" + str(int(datetime.datetime.now().timestamp())), timeout=20) as r:
            t = r.read().decode("utf-8")
        if t.count("<!--##") != 3 or "UnsubscribeURL" not in t:
            raise ValueError("ufuldstændigt layout")
        open(p, "w", encoding="utf-8").write(t)
    except Exception:
        t = open(p, encoding="utf-8").read()  # sidste kendte version
    d = {"RAMME": t.split("<!--##")[0]}
    for del_ in t.split("<!--##")[1:]:
        navn, ind = del_.split("##-->", 1); d[navn] = ind.strip()
    return d


def fyld(tekst, **v):
    for k, x in v.items():
        tekst = tekst.replace(f"[[{k}]]", str(x))
    return tekst


def env():
    e = {}
    for l in open("/etc/ristevarsel.env"):
        if "=" in l and not l.startswith("#"):
            k, v = l.strip().split("=", 1); e[k] = v.strip().strip('"')
    return e


def api(metode, sti, data=None):
    e = env()
    req = urllib.request.Request(API + sti, method=metode, data=json.dumps(data).encode() if data is not None else None,
                                 headers={"Content-Type": "application/json",
                                          "Authorization": f"token {e['LISTMONK_USER']}:{e['LISTMONK_TOKEN']}"})
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read() or b"{}")


def ntfy(t):
    try:
        urllib.request.urlopen(urllib.request.Request(NTFY, data=t.encode(), headers={"Title": "Ristevarsel"}), timeout=10)
    except Exception:
        pass


def tilstand():
    return json.load(open(STATE)) if os.path.exists(STATE) else {"sendt": {}, "holdt": {}, "log": []}


def gem(st):
    json.dump(st, open(STATE, "w"), ensure_ascii=False, indent=1)


def log(st, t):
    l = f"{datetime.datetime.now():%Y-%m-%d %H:%M} {t}"; print(l)
    st["log"] = (st.get("log", []) + [l])[-300:]


def dato_lang(d):
    return f"{UGEDAG[d.weekday()]} den {d.day}. {MDR[d.month - 1]}"


def dato_kort(d):
    return f"{UGEDAG[d.weekday()]} {d.day}/{d.month}"


def opslag(tabel, kaffe, rg, std=None):
    return tabel.get(f"{kaffe}|{rg}") or tabel.get(f"{kaffe}|*") or tabel.get("*", std)


def kandidater(c, feed, st, kun=None):
    graense = (datetime.date.today() - datetime.timedelta(days=c.get("maks_alder_dage", 3))).isoformat()
    klar, holdt = [], []
    for nr, b in feed.items():
        v = b.get("varsel")
        if kun is not None:
            if nr not in kun or not v:
                continue
        elif not v or int(nr) < c["start_batch"] or nr in st["sendt"] or b.get("ristet", "") < graense:
            continue
        if not v.get("privat") or nr in c.get("udelad", {}):
            continue
        if not v.get("vejet"):
            holdt.append((nr, "Weight out mangler i Artisan")); continue
        a = c.get("afklaret", {}).get(nr)
        kaffe = a["noegle"] if a else v.get("noegle")
        rg = a["ristegrad"] if a else (b.get("ristegrad") or "")
        if v.get("konflikt") and not a:
            holdt.append((nr, "Beans og filnavn siger hver sin kaffe. Skriv den rigtige under 'afklaret' i ristevarsel-config.json")); continue
        if not kaffe or not rg:
            holdt.append((nr, "kaffe eller ristegrad ukendt")); continue
        klar.append(dict(nr=int(nr), kaffe=kaffe, rg=rg, ristet=datetime.date.fromisoformat(b["ristet"]),
                         start=datetime.datetime.fromisoformat(v["start"])))
    return klar, holdt


def mail(c, bs):
    dage = sorted({b["ristet"] for b in bs})
    navne = []
    for b in bs:
        n = c["kort_navn"].get(b["kaffe"], b["kaffe"].capitalize()) + (" lys" if b["rg"] == "LYS" else "")
        if n not in navne:
            navne.append(n)
    liste = navne[0] if len(navne) == 1 else ", ".join(navne[:-1]) + " og " + navne[-1]
    emne = f"Nyristet {dato_kort(dage[-1])}: {liste}" if len(dage) == 1 else f"Nyristet: {liste}"
    L, e = layout(), html.escape
    blokke = []
    for b in bs:
        navn = c["visningsnavn"].get(b["kaffe"], b["kaffe"].capitalize())
        land, _, gaard = navn.partition(", ")
        ag = c["afgasning_dage"].get(b["rg"]) or c["afgasning_dage"]["MEDIUM"]
        f_d, e_d = b["ristet"] + datetime.timedelta(days=ag["filter"]), b["ristet"] + datetime.timedelta(days=ag["espresso"])
        kort = c["kort_navn"].get(b["kaffe"], "") + (" lys" if b["rg"] == "LYS" else "")
        po = c.get("poser") or {}
        pose = "" if not po or b["kaffe"] in po.get("undtag", []) else po["klar"] if b["nr"] <= po.get("klar_til_hks", 0) else po["ny"]
        blokke.append(fyld(L["KAFFE"], ristegrad=e(b["rg"].capitalize()), nr=b["nr"], land=e(land), gaard=e(gaard),
                           smag=e(opslag(c["smag"], b["kaffe"], b["rg"], "") or ""), pose=fyld(L["POSE"], t=e(pose)) if pose else "",
                           filter=dato_kort(f_d), espresso=dato_kort(e_d), url=e(opslag(c["links"], b["kaffe"], b["rg"])),
                           knap=e(f"Bestil {kort}" + (", 500 g" if pose else ""))))
    fragt = c["fragt"] if datetime.date.today().isoformat() <= c.get("fragt_til", "9999") else ""
    datoer = " og ".join(dato_lang(d) for d in dage)
    krop = fyld(L["RAMME"], forhaandstekst=e(liste + ". " + c["levering"]), intro=e(c["intro"].format(dato=datoer)), kaffer="\n".join(blokke),
                levering=e(c["levering"]), fragt=fyld(L["FRAGT"], t=e(fragt)) if fragt else "", hilsen=c["hilsen"], privat=e(c["privat"]))
    return emne, krop


def sendetid(c, nu):
    h, m = map(int, c["send_fra"].split(":")); th, tm = map(int, c["send_til"].split(":"))
    fra = nu.replace(hour=h, minute=m, second=0, microsecond=0)
    til = nu.replace(hour=th, minute=tm, second=0, microsecond=0)
    if fra <= nu <= til:
        return None
    return fra if nu < fra else fra + datetime.timedelta(days=1)


def skabelon(c):
    """Den tomme skabelon. Hele udseendet ligger i layout.html."""
    for t in api("GET", "/api/templates?no_body=true")["data"]:
        if t["name"] == "Ristevarsel, tom":
            return t["id"]
    return c["template_id"]


def kampagne(c, emne, krop, ved=None):
    d = dict(name=f"Ristevarsel: {emne}", subject=emne, lists=[c["liste_id"]], content_type="html", body=krop,
             template_id=skabelon(c), type="regular", messenger="email", tags=["ristevarsel", "auto"])
    if ved:
        d["send_at"] = ved.astimezone().isoformat()
    return api("POST", "/api/campaigns", d)["data"]


def kun_nyeste(bs):
    """Samme kaffe og ristegrad nævnes kun med den nyeste ristning."""
    return sorted({(b["kaffe"], b["rg"]): b for b in sorted(bs, key=lambda x: x["nr"])}.values(), key=lambda x: x["nr"])


def planlagte(st):
    ud = {}
    for nr, k in st["sendt"].items():
        ud.setdefault(k, []).append(nr)
    for k, nrs in ud.items():
        try:
            d = api("GET", f"/api/campaigns/{k}")["data"]
        except Exception:
            continue
        if d["status"] == "scheduled":
            yield d, nrs


def opdater(test=False):
    c = hent(CONF_URL, "config.json"); feed = hent(FEED, "batches.json"); st = tilstand(); n = 0
    for d, nrs in planlagte(st):
        bs, _ = kandidater(c, feed, st, kun=nrs)
        if not bs:
            continue
        emne, krop = mail(c, kun_nyeste(bs)); n += 1
        if test:
            k = kampagne(c, "[TEST] " + emne, krop)
            api("POST", f"/api/campaigns/{k['id']}/test", dict(k, lists=[c["liste_id"]], subscribers=[c["test_adresse"]]))
            api("DELETE", f"/api/campaigns/{k['id']}"); print("test sendt til", c["test_adresse"]); continue
        api("PUT", f"/api/campaigns/{d['id']}", dict(name=d["name"], subject=emne, lists=[c["liste_id"]], content_type="html", body=krop,
            template_id=skabelon(c), type="regular", messenger="email", tags=d.get("tags") or [], from_email=d["from_email"], send_at=d["send_at"]))
        x = api("GET", f"/api/campaigns/{d['id']}")["data"]
        log(st, f"kampagne {d['id']} har fået nyt udseende, status {x['status']}, sendes {x['send_at']}"); gem(st)
    if not n:
        print("ingen planlagte varsler")


def koer(mode="koer"):
    os.makedirs(VAR, exist_ok=True)
    c = hent(CONF_URL, "config.json"); feed = hent(FEED, "batches.json")
    st = tilstand(); nu = datetime.datetime.now()
    if not c.get("aktiv"):
        return
    klar, holdt = kandidater(c, feed, st)
    for nr, grund in holdt:
        if st["holdt"].get(nr) != grund:
            st["holdt"][nr] = grund; log(st, f"HKS#{nr} holdt: {grund}"); ntfy(f"Ristevarsel holdt HKS#{nr}: {grund}")
    # Én mail for alt, der venter (30-12-2026). Samme kaffe og ristegrad nævnes kun med den nyeste ristning.
    for bs in ([sorted(klar, key=lambda x: x["nr"])] if klar else []):
        emne, krop = mail(c, kun_nyeste(bs))
        if mode in ("vis", "test"):
            print(emne); print(krop); print("send:", sendetid(c, nu) or "nu")
            if mode == "test":
                k = kampagne(c, "[TEST] " + emne, krop)
                api("POST", f"/api/campaigns/{k['id']}/test", dict(k, lists=[c["liste_id"]], subscribers=[c["test_adresse"]]))
                api("DELETE", f"/api/campaigns/{k['id']}")
                print("test sendt til", c["test_adresse"])
            continue
        if (nu - max(b["start"] for b in bs)).total_seconds() < c["vent_min"] * 60:
            continue
        try:
            ved = sendetid(c, nu)
            k = kampagne(c, emne, krop, ved)
            for b in bs:
                st["sendt"][str(b["nr"])] = k["id"]
            gem(st)  # før start: hellere en kampagne der ikke startede end en dobbelt mail
            api("PUT", f"/api/campaigns/{k['id']}/status", {"status": "scheduled" if ved else "running"})
            log(st, f"kampagne {k['id']} {'planlagt ' + ved.strftime('%d-%m %H:%M') if ved else 'startet'}: {emne}")
            ntfy(f"Ristevarsel {'planlagt ' + ved.strftime('%d-%m %H:%M') if ved else 'sendt'}: {emne}")
        except Exception as e:
            log(st, f"FEJL {emne}: {e}")
            if st.get("sidste_fejl") != str(e):
                st["sidste_fejl"] = str(e); ntfy(f"Ristevarsel FEJL: {e}")
    gem(st)


if __name__ == "__main__":
    m = (sys.argv[1:] or ["vis"])[0]
    opdater(test=m == "opdater-test") if m.startswith("opdater") else koer(m)
