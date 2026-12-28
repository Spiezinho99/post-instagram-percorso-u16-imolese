#!/usr/bin/env python3
"""Banco di paper trading. Non contiene alcun collegamento a broker: soldi finti, solo acquisti, senza leva.

Solo libreria standard. `python3 trading/desk.py --help` elenca i comandi.
"""
import argparse
import datetime as dt
import json
import math
import os
import pathlib
import sys
import urllib.parse
import urllib.request

import limiti as L

QUI = pathlib.Path(__file__).resolve().parent
DIARIO = pathlib.Path(os.environ.get("DESK_DIARIO", QUI / "diario"))
UNIVERSO = json.loads((QUI / "universo.json").read_text(encoding="utf-8"))
RICERCA = ("macro", "settori", "notizie", "prezzi")
GIORNI_MAX_PREZZI_VECCHI = 6
RIFERIMENTO = "SWDA.MI"  # le sue sedute fanno da calendario
VALIDITA = 3  # sedute per cui un ordine in attesa resta valido


class Errore(Exception):
    pass


def oggi():
    return dt.date.today().isoformat()


def cartella():
    p = DIARIO / oggi()
    p.mkdir(parents=True, exist_ok=True)
    return p


def leggi(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def scrivi(p, dati):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(dati, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(p)


# ---------- prezzi ----------

def scarica(ticker):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}"
           "?range=10y&interval=1d")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    if res["meta"].get("currency") != "EUR":
        raise Errore(f"{ticker}: valuta {res['meta'].get('currency')}, il conto è in euro")
    q, fuso = res["indicators"]["quote"][0], res["meta"].get("gmtoffset", 0)
    barre = {}
    for i, t in enumerate(res["timestamp"]):
        ohlc = [q[k][i] for k in ("open", "high", "low", "close")]
        if None in ohlc or min(ohlc) <= 0:
            continue
        g = dt.datetime.fromtimestamp(t + fuso, dt.timezone.utc).date().isoformat()
        barre[g] = [g] + ohlc
    return [barre[g] for g in sorted(barre)]


def barre(ticker):
    """Barre giornaliere [data, apertura, massimo, minimo, chiusura], solo sedute concluse."""
    if ticker not in UNIVERSO:
        raise Errore(f"{ticker} non è in trading/universo.json")
    p = DIARIO / "prezzi" / f"{ticker}.json"
    c = leggi(p, {})
    if c.get("scaricato") != oggi():
        try:
            c = {"scaricato": oggi(), "barre": scarica(ticker)}
        except Errore:
            raise
        except Exception as e:
            raise Errore(f"{ticker}: prezzi non disponibili ({e}). Senza prezzi veri non si propone nulla.")
        scrivi(p, c)
    b = [x for x in c["barre"] if x[0] < oggi()]
    if not b or (dt.date.today() - dt.date.fromisoformat(b[-1][0])).days > GIORNI_MAX_PREZZI_VECCHI:
        raise Errore(f"{ticker}: prezzi assenti o troppo vecchi")
    return b


# ---------- indicatori e regole ----------

def sma(b, n, i):
    return sum(x[4] for x in b[i - n + 1:i + 1]) / n


def atr(b, i, n=14):
    return sum(max(b[j][2] - b[j][3], abs(b[j][2] - b[j - 1][4]), abs(b[j][3] - b[j - 1][4]))
               for j in range(i - n + 1, i + 1)) / n


def rsi(b, i, n=3):
    d = [b[j][4] - b[j - 1][4] for j in range(i - n + 1, i + 1)]
    su, giu = sum(x for x in d if x > 0), -sum(x for x in d if x < 0)
    return 50.0 if su + giu == 0 else 100 * su / (su + giu)


def rottura(b, i):
    """Prezzo sopra la media a 200, entro 1 ATR dal massimo a 20 sedute: compra sul massimo."""
    m = max(x[2] for x in b[i - 19:i + 1])
    return m if b[i][4] > sma(b, 200, i) and m - b[i][4] <= atr(b, i) else None


def ritracciamento(b, i):
    """Prezzo sopra la media a 200 e RSI(3) sotto 20: compra all'ultima chiusura."""
    return b[i][4] if b[i][4] > sma(b, 200, i) and rsi(b, i) < 20 else None


def media(b, i):
    """Prezzo > media 20 > media 50 > media 200: compra se torna sulla media a 20."""
    m = sma(b, 20, i)
    return m if b[i][4] > m > sma(b, 50, i) > sma(b, 200, i) else None


REGOLE = {"rottura": rottura, "ritracciamento": ritracciamento, "media": media}


def livelli(b, i, regola, k):
    """Ingresso, stop e obiettivo; l'obiettivo è sempre a 2 volte la distanza dello stop."""
    e = REGOLE[regola](b, i)
    if e is None:
        return None
    e = round(e, 3)
    s = round(e - k * atr(b, i), 3)
    if not 0 < s < e:
        return None
    return {"ingresso": e, "stop": s,
            "obiettivo": round(e + L.RAPPORTO_RISCHIO_RENDIMENTO * (e - s), 3)}


def applica_barra(o, x):
    """Fa avanzare un ordine di una seduta. Nei casi dubbi sceglie sempre l'esito peggiore."""
    _, ap, mx, mn, _ = x
    if o["stato"] == "attesa":
        if mn <= o["ingresso"] <= mx:
            o["stato"] = "aperta"
            if mn <= o["stop"]:
                o.update(stato="chiusa", uscita=o["stop"], esito="stop")
        else:
            o["attese"] = o.get("attese", 0) + 1
            if o["attese"] >= VALIDITA:
                o.update(stato="scaduta", esito="mai eseguito")
    elif ap <= o["stop"] or ap >= o["obiettivo"]:
        o.update(stato="chiusa", uscita=ap, esito="stop" if ap <= o["stop"] else "obiettivo")
    elif mn <= o["stop"]:
        o.update(stato="chiusa", uscita=o["stop"], esito="stop")
    elif mx >= o["obiettivo"]:
        o.update(stato="chiusa", uscita=o["obiettivo"], esito="obiettivo")


def costo_unita(ingresso, uscita):
    return L.COSTO_PER_LATO * (ingresso + uscita)


def rischio_unita(o):
    return o["ingresso"] - o["stop"] + costo_unita(o["ingresso"], o["stop"])


def riassumi(r):
    if not r:
        return {"operazioni": 0}
    tot = picco = dd = 0.0
    for x in r:
        tot += x
        picco = max(picco, tot)
        dd = max(dd, picco - tot)
    return {"operazioni": len(r), "vinte_pct": round(100 * sum(x > 0 for x in r) / len(r), 1),
            "media_R": round(tot / len(r), 3), "calo_max_R": round(dd, 1)}


def prova_storica(b, regola, k):
    """Stesse regole del paper trading, un'operazione alla volta. R = rischio iniziale, costi compresi."""
    ris, o = [], None
    for i in range(200, len(b)):
        if o:
            applica_barra(o, b[i])
            if o["stato"] == "chiusa":
                guad = o["uscita"] - o["ingresso"] - costo_unita(o["ingresso"], o["uscita"])
                ris.append((i, guad / rischio_unita(o)))
            if o["stato"] in ("chiusa", "scaduta"):
                o = None
        if o is None:
            liv = livelli(b, i, regola, k)
            o = dict(liv, stato="attesa") if liv else None
    taglio = 200 + (len(b) - 200) * 0.7
    return {"dal": b[0][0], "al": b[-1][0], "tutto": riassumi([r for _, r in ris]),
            "primo_70pct": riassumi([r for i, r in ris if i < taglio]),
            "ultimo_30pct": riassumi([r for i, r in ris if i >= taglio])}


# ---------- portafoglio ----------

def portafoglio():
    return leggi(DIARIO / "portafoglio.json",
                 {"cassa": L.CAPITALE_INIZIALE, "ordini": [], "chiusi": [], "capitale": {}})


def salva(pf):
    scrivi(DIARIO / "portafoglio.json", pf)


def capitale(pf, prezzi):
    return pf["cassa"] + sum(o["quantita"] * prezzi[o["ticker"]]
                             for o in pf["ordini"] if o["stato"] == "aperta")


def ultimi(pf):
    return {o["ticker"]: barre(o["ticker"])[-1][4] for o in pf["ordini"]}


def aggiorna(pf):
    """Applica in ordine di data tutte le sedute concluse non ancora viste."""
    storia = {o["ticker"]: barre(o["ticker"]) for o in pf["ordini"]}
    chiusure = {o["ticker"]: o["ingresso"] for o in pf["ordini"]}
    calendario = [x[0] for x in barre(RIFERIMENTO)]
    ultima = max(pf["capitale"], default=calendario[-2])
    nuove = {g for g in calendario if g > ultima}  # si registra il capitale anche senza posizioni
    for g in sorted(nuove | {x[0] for b in storia.values() for x in b}):
        toccati = g in nuove
        for o in list(pf["ordini"]):
            x = next((x for x in storia[o["ticker"]] if x[0] == g), None)
            if x is None:
                continue
            chiusure[o["ticker"]] = x[4]
            if g < o["dal"] or g <= o.get("visto", ""):
                continue
            toccati, prima = True, o["stato"]
            o["visto"] = g
            applica_barra(o, x)
            q = o["quantita"]
            if prima == "attesa" and o["stato"] in ("aperta", "chiusa"):
                pf["cassa"] -= q * o["ingresso"] * (1 + L.COSTO_PER_LATO)
                o["entrata_il"] = g
            if o["stato"] in ("chiusa", "scaduta"):
                archivia(pf, o, g)
        if toccati:
            pf["capitale"][g] = round(capitale(pf, chiusure), 2)
    return pf


def archivia(pf, o, giorno):
    if o["stato"] == "chiusa":
        q = o["quantita"]
        pf["cassa"] += q * o["uscita"] * (1 - L.COSTO_PER_LATO)
        o["guadagno"] = round(q * (o["uscita"] - o["ingresso"] - costo_unita(o["ingresso"], o["uscita"])), 2)
    o["uscita_il"] = giorno
    pf["ordini"].remove(o)
    pf["chiusi"].append(o)


def perdita_ultima_seduta(pf):
    s = [L.CAPITALE_INIZIALE] + [pf["capitale"][g] for g in sorted(pf["capitale"])]
    return max(0.0, 1 - s[-1] / s[-2]) if len(s) > 1 else 0.0


def rischio_residuo(o, prezzi):
    """Quanto si perde da adesso se scatta lo stop."""
    if o["stato"] == "attesa":
        return o["quantita"] * rischio_unita(o)
    p = prezzi[o["ticker"]]
    return o["quantita"] * max(0.0, p - o["stop"] + L.COSTO_PER_LATO * o["stop"])


def cassa_libera(pf):
    return pf["cassa"] - sum(o["quantita"] * o["ingresso"] * (1 + L.COSTO_PER_LATO)
                             for o in pf["ordini"] if o["stato"] == "attesa")


def violazioni(p, pf, prezzi):
    """Tutti i limiti fissi. Lista vuota = nessun limite violato."""
    v = []
    cap = capitale(pf, prezzi)
    if cap <= 0:
        return ["capitale esaurito"]
    if not p.get("test") or not p.get("quantita"):
        return ["proposta incompleta: manca il test sul passato o la dimensione"]
    if not (0 < p["stop"] < p["ingresso"] < p["obiettivo"]):
        return ["prezzi incoerenti"]
    rr = (p["obiettivo"] - p["ingresso"]) / (p["ingresso"] - p["stop"])
    if not math.isclose(rr, L.RAPPORTO_RISCHIO_RENDIMENTO, rel_tol=0.005):
        v.append(f"rapporto rischio/rendimento 1:{rr:.2f}, richiesto 1:{L.RAPPORTO_RISCHIO_RENDIMENTO:g}")
    r = p["quantita"] * rischio_unita(p)
    if r / cap > L.RISCHIO_MAX_PER_OPERAZIONE + 1e-9:
        v.append(f"rischio {r / cap:.2%}, massimo {L.RISCHIO_MAX_PER_OPERAZIONE:.0%}")
    if len(pf["ordini"]) + 1 > L.MAX_POSIZIONI:
        v.append(f"sarebbero {len(pf['ordini']) + 1} posizioni, massimo {L.MAX_POSIZIONI}")
    if any(o["ticker"] == p["ticker"] for o in pf["ordini"]):
        v.append(f"{p['ticker']} è già in portafoglio")
    persa = perdita_ultima_seduta(pf)
    if persa >= L.PERDITA_MAX_GIORNO:
        v.append(f"ultima seduta chiusa a -{persa:.1%}: oggi non si apre nulla")
    tot = (sum(rischio_residuo(o, prezzi) for o in pf["ordini"]) + r) / cap
    if tot > L.PERDITA_MAX_GIORNO + 1e-9:
        v.append(f"se scattassero tutti gli stop oggi si perderebbe il {tot:.1%}, "
                 f"massimo {L.PERDITA_MAX_GIORNO:.0%}")
    if p["quantita"] * p["ingresso"] * (1 + L.COSTO_PER_LATO) > cassa_libera(pf) + 1e-6:
        v.append("cassa insufficiente (niente leva)")
    return v


# ---------- proposte e voti ----------

def proposte():
    return leggi(cartella() / "proposte.json", {})


def voti():  # un file per voto: i quattro agenti votano in parallelo senza sovrascriversi
    fuori = {}
    for f in cartella().glob("voto-*-P*.json"):
        _, agente, pid = f.stem.split("-")
        fuori.setdefault(pid, {})[agente] = leggi(f, {})
    return fuori


def prendi(pr, pid):
    if pid not in pr:
        raise Errore(f"{pid} non esiste. Proposte di oggi: {', '.join(pr) or 'nessuna'}")
    return pr[pid]


def modificabili():
    if voti():
        raise Errore("il reparto rischio ha già votato: le proposte di oggi non si cambiano più")
    return proposte()


def come_ordine(p, pid):
    campi = ("ticker", "ingresso", "stop", "obiettivo", "quantita", "regola")
    dal = dt.date.today() if dt.datetime.now().hour < 9 else dt.date.today() + dt.timedelta(days=1)
    return {**{k: p[k] for k in campi}, "id": f"{oggi()}-{pid}", "stato": "attesa", "dal": dal.isoformat()}


def calcola_verdetto(pr, vt, pf, prezzi):
    """Basta un NO, un voto mancante o un limite violato: scartata. Le proposte si sommano in ordine."""
    pf = json.loads(json.dumps(pf))
    fuori = {}
    for pid in sorted(pr):
        no = [f"{a}: {vt.get(pid, {}).get(a, {}).get('motivo', 'voto mancante')}"
              for a in L.VOTANTI if vt.get(pid, {}).get(a, {}).get("voto") != "SI"]
        no += [f"codice: {x}" for x in violazioni(pr[pid], pf, prezzi)]
        fuori[pid] = {"esito": "BOCCIATA" if no else "APPROVATA", "motivi_no": no}
        if not no:
            pf["ordini"].append(come_ordine(pr[pid], pid))
    return fuori


# ---------- comandi ----------

def stampa(x):
    print(json.dumps(x, ensure_ascii=False, indent=1))


def cmd_stato(a):
    pf = portafoglio()
    pz = ultimi(pf)
    cap = capitale(pf, pz)
    stampa({"capitale": round(cap, 2), "cassa_libera": round(cassa_libera(pf), 2),
            "posizioni": f"{len(pf['ordini'])}/{L.MAX_POSIZIONI}",
            "perdita_ultima_seduta": f"{perdita_ultima_seduta(pf):.2%}",
            "perdita_se_scattano_tutti_gli_stop": f"{sum(rischio_residuo(o, pz) for o in pf['ordini']) / cap:.2%}",
            "ordini": pf["ordini"], "ultimi_chiusi": pf["chiusi"][-5:]})


def cmd_aggiorna(a):
    salva(aggiorna(portafoglio()))
    cmd_stato(a)


def cmd_prezzi(a):
    print("ticker     ultima seduta  chiusura    1g%    5g%   20g%  su media200  ATR%  regole attive oggi")
    falliti = []
    for t, (nome, settore) in UNIVERSO.items():
        try:
            b = barre(t)
            if len(b) < 201:
                raise Errore(f"{t}: storia troppo corta")
        except Errore as e:
            falliti.append(str(e))
            continue
        i, c = len(b) - 1, b[-1][4]
        var = [100 * (c / b[i - n][4] - 1) for n in (1, 5, 20)]
        att = [r for r in REGOLE if REGOLE[r](b, i) is not None]
        print(f"{t:10} {b[i][0]:13} {c:9.3f} {var[0]:6.1f} {var[1]:6.1f} {var[2]:6.1f} "
              f"{100 * (c / sma(b, 200, i) - 1):11.1f}% {100 * atr(b, i) / c:5.1f}  "
              f"{', '.join(att) or '-'}   [{nome}, {settore}]")
    for f in falliti:
        print("MANCANTE", f)
    if len(falliti) == len(UNIVERSO):
        raise Errore("nessun prezzo disponibile: oggi non si propone nulla")


def cmd_rapporto(a):
    c = cartella()
    manca = [n for n in RICERCA if not (c / f"ricerca-{n}.md").exists()]
    if manca:
        raise Errore(f"manca la ricerca di: {', '.join(manca)}")
    (c / "1-ricerca.md").write_text("\n\n".join(
        [f"# Rapporto di ricerca {oggi()}"] +
        [(c / f"ricerca-{n}.md").read_text(encoding="utf-8").strip() for n in RICERCA]) + "\n", encoding="utf-8")
    print(c / "1-ricerca.md")


def cmd_proponi(a):
    pr = modificabili()
    if a.id not in [f"P{n}" for n in range(1, L.MAX_PROPOSTE + 1)]:
        raise Errore(f"al massimo {L.MAX_PROPOSTE} proposte: usa da P1 a P{L.MAX_PROPOSTE}")
    if any(p["ticker"] == a.ticker for k, p in pr.items() if k != a.id):
        raise Errore(f"{a.ticker} è già in un'altra proposta di oggi")
    b = barre(a.ticker)
    liv = livelli(b, len(b) - 1, a.regola, a.atr) if len(b) > 200 else None
    if not liv:
        raise Errore(f"regola '{a.regola}' non attiva oggi su {a.ticker}")
    pr[a.id] = {"ticker": a.ticker, "nome": UNIVERSO[a.ticker][0], "regola": a.regola,
                "regola_testo": REGOLE[a.regola].__doc__, "stop_in_ATR": a.atr, **liv,
                "valida_sedute": VALIDITA, "perche": a.perche, "prezzo_al": b[-1][0]}
    scrivi(cartella() / "proposte.json", pr)
    stampa(pr[a.id])


def cmd_test(a):
    pr = modificabili()
    p = prendi(pr, a.id)
    p["test"] = prova_storica(barre(p["ticker"]), p["regola"], p["stop_in_ATR"])
    scrivi(cartella() / "proposte.json", pr)
    stampa(p["test"])
    print("Pareggio: media_R = 0 (circa 33% di operazioni vinte più i costi).")


def cmd_dimensiona(a):
    pr = modificabili()
    p = prendi(pr, a.id)
    if not 0 < a.rischio <= 100 * L.RISCHIO_MAX_PER_OPERAZIONE:
        raise Errore(f"rischio fra 0 e {L.RISCHIO_MAX_PER_OPERAZIONE:.0%}")
    pf = portafoglio()
    cap = capitale(pf, ultimi(pf))
    altre = sum(x["quantita"] * x["ingresso"] * (1 + L.COSTO_PER_LATO)
                for k, x in pr.items() if k != a.id and x.get("quantita"))
    libera = max(0.0, cassa_libera(pf) - altre)
    q = min(math.floor(cap * a.rischio / 100 / rischio_unita(p)),
            math.floor(libera / (p["ingresso"] * (1 + L.COSTO_PER_LATO))))
    if q < 1:
        raise Errore("non basta il capitale nemmeno per una quota")
    r = q * rischio_unita(p)
    p.update(quantita=q, investito=round(q * p["ingresso"], 2), rischio_euro=round(r, 2),
             rischio_pct=round(100 * r / cap, 2),
             guadagno_obiettivo_euro=round(q * (p["obiettivo"] - p["ingresso"]
                                                - costo_unita(p["ingresso"], p["obiettivo"])), 2))
    scrivi(cartella() / "proposte.json", pr)
    stampa(p)


def cmd_ritira(a):
    pr = modificabili()
    prendi(pr, a.id)
    del pr[a.id]
    scrivi(cartella() / "proposte.json", pr)
    print(f"{a.id} ritirata")


def cmd_controlla(a):
    pf = portafoglio()
    pz = ultimi(pf)
    stampa({k: violazioni(p, pf, pz) or "nessun limite violato" for k, p in proposte().items()})


def rendimenti(t, n=120):
    b = barre(t)[-n - 1:]
    return {b[i][0]: b[i][4] / b[i - 1][4] - 1 for i in range(1, len(b))}


def correlazione(x, y):
    g = sorted(set(x) & set(y))
    if len(g) < 30:
        return None
    mx, my = sum(x[k] for k in g) / len(g), sum(y[k] for k in g) / len(g)
    den = math.sqrt(sum((x[k] - mx) ** 2 for k in g) * sum((y[k] - my) ** 2 for k in g))
    return round(sum((x[k] - mx) * (y[k] - my) for k in g) / den, 2) if den else None


def tutti():
    return portafoglio()["ordini"] + [p for p in proposte().values() if p.get("quantita")]


def cmd_esposizione(a):
    pf = portafoglio()
    pz = ultimi(pf)
    cap = capitale(pf, pz)
    sett = {}
    for o in tutti():
        s = UNIVERSO[o["ticker"]][1]
        sett[s] = sett.get(s, 0) + 100 * o["quantita"] * pz.get(o["ticker"], o["ingresso"]) / cap
    r = {o["ticker"]: rendimenti(o["ticker"]) for o in tutti()}
    ts = list(r)
    stampa({"peso_pct_per_settore": {k: round(v, 1) for k, v in sett.items()},
            "correlazioni_120_sedute": {f"{x} / {y}": correlazione(r[x], r[y])
                                        for n, x in enumerate(ts) for y in ts[n + 1:]}})


def cmd_scenario(a):
    pf = portafoglio()
    pz = ultimi(pf)
    cap = capitale(pf, pz)
    stop = doppio = peggiore = 0.0
    righe = {}
    for o in tutti():
        q, p = o["quantita"], pz.get(o["ticker"], o["ingresso"])
        if o.get("stato") != "aperta":
            p = o["ingresso"]
        b = barre(o["ticker"])
        giu = min(b[i][4] / b[i - 1][4] - 1 for i in range(1, len(b)))
        s = q * max(0.0, p - o["stop"])
        stop, doppio, peggiore = stop + s, doppio + 2 * s, peggiore - q * p * giu
        righe[o["ticker"]] = f"peggior giorno in 10 anni {giu:.1%}"
    stampa({"tutti_gli_stop": f"-{stop / cap:.1%}", "salto_oltre_gli_stop_del_doppio": f"-{doppio / cap:.1%}",
            "peggior_giorno_storico_di_tutti_insieme": f"-{peggiore / cap:.1%}",
            "limite_giorno": f"-{L.PERDITA_MAX_GIORNO:.0%}", "titoli": righe})


def cmd_vota(a):
    p = prendi(proposte(), a.id)
    if not p.get("quantita") or not p.get("test"):
        raise Errore("proposta incompleta: non si vota prima di test e dimensione")
    vt = voti()
    if vt.get(a.id, {}).get(a.agente, {}).get("voto") == "NO":
        raise Errore("un NO è definitivo")
    scrivi(cartella() / f"voto-{a.agente}-{a.id}.json", {"voto": a.voto, "motivo": a.motivo})
    print(f"{a.id} {a.agente}: {a.voto}")


def cmd_verdetto(a):
    pr, pf = proposte(), portafoglio()
    es = calcola_verdetto(pr, voti(), pf, ultimi(pf))
    scrivi(cartella() / "verdetto.json", es)
    r = [f"# Verdetto del rischio {oggi()} (calcolato dal codice)", ""]
    if not pr:
        r.append("Nessuna proposta oggi.")
    else:
        r += ["| | Titolo | Ingresso | Stop | Obiettivo | Quote | Investito | Rischio | Se va bene | Esito |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for k in sorted(pr):
        p = pr[k]
        r.append(f"| {k} | {p['nome']} ({p['ticker']}) | {p['ingresso']} | {p['stop']} | {p['obiettivo']} | "
                 f"{p.get('quantita', '-')} | {p.get('investito', '-')} € | {p.get('rischio_euro', '-')} € "
                 f"({p.get('rischio_pct', '-')}%) | +{p.get('guadagno_obiettivo_euro', '-')} € | {es[k]['esito']} |")
    r += [f"\n**{k} bocciata.** " + "; ".join(e["motivi_no"]) for k, e in es.items() if e["motivi_no"]]
    testo = "\n".join(r) + "\n"
    (cartella() / "3-verdetto.md").write_text(testo, encoding="utf-8")
    print(testo)


def cmd_apri(a):
    pr, pf = proposte(), portafoglio()
    p = prendi(pr, a.id)
    if leggi(cartella() / "verdetto.json", {}).get(a.id, {}).get("esito") != "APPROVATA":
        raise Errore(f"{a.id} non è approvata dal reparto rischio: non si apre")
    # ricontrolla voti e limiti sul portafoglio di adesso
    e = calcola_verdetto({a.id: p}, voti(), pf, ultimi(pf))[a.id]
    if e["motivi_no"]:
        raise Errore("; ".join(e["motivi_no"]))
    pf["ordini"].append(come_ordine(p, a.id))
    salva(pf)
    print(f"Ordine SIMULATO registrato: {p['quantita']} {p['ticker']} a {p['ingresso']}, "
          f"stop {p['stop']}, obiettivo {p['obiettivo']}")


def cmd_chiudi(a):
    pf = portafoglio()
    o = next((o for o in pf["ordini"] if o["ticker"] == a.ticker), None)
    if not o:
        raise Errore(f"{a.ticker} non è in portafoglio")
    if o["stato"] == "aperta":
        o.update(stato="chiusa", uscita=barre(a.ticker)[-1][4], esito="chiusa a mano")
    else:
        o.update(stato="annullata", esito="annullata a mano")
    archivia(pf, o, oggi())
    salva(pf)
    print(f"{a.ticker}: {o['esito']}")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Paper trading: soldi finti, nessun broker.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n, aiuto in [("aggiorna", "applica le sedute concluse al portafoglio"), ("stato", "portafoglio"),
                     ("prezzi", "prezzi e regole attive"), ("rapporto", "unisce le quattro ricerche"),
                     ("controlla", "limiti fissi"), ("esposizione", "settori e correlazioni"),
                     ("scenario", "caso peggiore"), ("verdetto", "conta voti e limiti")]:
        sub.add_parser(n, help=aiuto)
    s = sub.add_parser("proponi", help="crea una proposta")
    s.add_argument("id"); s.add_argument("ticker"); s.add_argument("regola", choices=REGOLE)
    s.add_argument("--atr", type=float, choices=[1.0, 1.5, 2.0, 2.5, 3.0], default=2.0)
    s.add_argument("--perche", required=True)
    for n, aiuto in [("test", "prova sul passato"), ("ritira", "toglie una proposta"),
                     ("apri", "SOLO TITOLARE: ordine simulato")]:
        sub.add_parser(n, help=aiuto).add_argument("id")
    s = sub.add_parser("dimensiona", help="quante quote")
    s.add_argument("id"); s.add_argument("--rischio", type=float, required=True, help="percento del capitale")
    s = sub.add_parser("vota", help="voto di un agente del rischio")
    s.add_argument("agente", choices=L.VOTANTI); s.add_argument("id")
    s.add_argument("voto", choices=["SI", "NO"]); s.add_argument("--motivo", required=True)
    sub.add_parser("chiudi", help="SOLO TITOLARE: chiude o annulla").add_argument("ticker")
    a = ap.parse_args(argv)
    try:
        globals()[f"cmd_{a.cmd}"](a)
    except Errore as e:
        print(f"ERRORE: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
