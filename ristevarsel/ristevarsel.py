#!/usr/bin/env python3
"""Ristevarsel på Listmonk-serveren (Jesper 14-12-2026: helt automatisk efter hver ristning).

Kilde: https://k.kaffesyndikatet.dk/batches.json, som etiketflowet på Mac'en opdaterer ved hver ny
ristning. Tekster og links: ristevarsel-config.json samme sted. Kører hvert 5. minut (systemd-timer).
Hændelsen er et nyt HKS-nr. Et HKS-nr sendes aldrig to gange (/var/lib/ristevarsel/state.json).

  ristevarsel.py vis     viser mailen, sender intet
  ristevarsel.py test    sender mailen som test til test_adresse
  ristevarsel.py koer    timeren
Nøgle: /etc/ristevarsel.env med LISTMONK_USER og LISTMONK_TOKEN (API-bruger med kampagnerettigheder).
"""
import datetime, html, json, os, sys, urllib.request

FEED = "https://k.kaffesyndikatet.dk/batches.json"
CONF_URL = "https://k.kaffesyndikatet.dk/ristevarsel-config.json"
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


def kandidater(c, feed, st):
    graense = (datetime.date.today() - datetime.timedelta(days=c.get("maks_alder_dage", 3))).isoformat()
    klar, holdt = [], []
    for nr, b in feed.items():
        v = b.get("varsel")
        if not v or int(nr) < c["start_batch"] or nr in st["sendt"] or b.get("ristet", "") < graense:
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
    blokke = []
    for b in bs:
        navn = c["visningsnavn"].get(b["kaffe"], b["kaffe"].capitalize())
        smag = opslag(c["smag"], b["kaffe"], b["rg"], "")
        ag = c["afgasning_dage"].get(b["rg"]) or c["afgasning_dage"]["MEDIUM"]
        f_d, e_d = b["ristet"] + datetime.timedelta(days=ag["filter"]), b["ristet"] + datetime.timedelta(days=ag["espresso"])
        url = html.escape(opslag(c["links"], b["kaffe"], b["rg"]))
        kort = c["kort_navn"].get(b["kaffe"], "") + (" lys" if b["rg"] == "LYS" else "")
        po = c.get("poser") or {}
        pose = "" if not po or b["kaffe"] in po.get("undtag", []) else po["klar"] if b["nr"] <= po.get("klar_til_hks", 0) else po["ny"]
        blokke.append(
            f'<p><strong>{html.escape(navn)}, {b["rg"].lower()}</strong> (HKS#{b["nr"]})<br>'
            + (f"{html.escape(smag)}<br>" if smag else "")
            + (f"{html.escape(pose)}<br>" if pose else "")
            + f"Klar til filter fra {dato_kort(f_d)}, til espresso fra {dato_kort(e_d)}.<br>"
            + f'<a href="{url}">Bestil {html.escape(kort)}{", 500 g" if pose else ""}</a></p>')
    fragt = c["fragt"] if datetime.date.today().isoformat() <= c.get("fragt_til", "9999") else ""
    datoer = " og ".join(dato_lang(d) for d in dage)
    krop = ("<p>Hej {{ .Subscriber.FirstName }}</p>"
            f"<p>{html.escape(c['intro'].format(dato=datoer))}</p>" + "".join(blokke)
            + f"<p>{html.escape(c['levering'])}</p>" + (f"<p>{html.escape(fragt)}</p>" if fragt else "")
            + f"<p>{c['hilsen']}</p><p><small><em>{html.escape(c['privat'])}</em></small></p>")
    return emne, krop


def sendetid(c, nu):
    h, m = map(int, c["send_fra"].split(":")); th, tm = map(int, c["send_til"].split(":"))
    fra = nu.replace(hour=h, minute=m, second=0, microsecond=0)
    til = nu.replace(hour=th, minute=tm, second=0, microsecond=0)
    if fra <= nu <= til:
        return None
    return fra if nu < fra else fra + datetime.timedelta(days=1)


def kampagne(c, emne, krop, ved=None):
    d = dict(name=f"Ristevarsel: {emne}", subject=emne, lists=[c["liste_id"]], content_type="html", body=krop,
             template_id=c["template_id"], type="regular", messenger="email", tags=["ristevarsel", "auto"])
    if ved:
        d["send_at"] = ved.astimezone().isoformat()
    return api("POST", "/api/campaigns", d)["data"]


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
        emne, krop = mail(c, sorted({(b["kaffe"], b["rg"]): b for b in bs}.values(), key=lambda x: x["nr"]))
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
    koer((sys.argv[1:] or ["vis"])[0])
