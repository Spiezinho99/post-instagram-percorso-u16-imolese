#!/usr/bin/env python3
"""Banco di paper trading intraday. Non contiene alcun collegamento a broker: solo soldi finti.

Solo libreria standard. `python3 trading/desk.py --help` elenca i comandi.
Una barra è [inizio in secondi UTC, apertura, massimo, minimo, chiusura] e dura un'ora.
"""
import argparse
import datetime as dt
import functools
import json
import math
import os
import pathlib
import sys
import urllib.parse
import urllib.request
import zoneinfo

import limiti as L

QUI = pathlib.Path(__file__).resolve().parent
DIARIO = pathlib.Path(os.environ.get("DESK_DIARIO", QUI / "diario"))
UNIVERSO = json.loads((QUI / "universo.json").read_text(encoding="utf-8"))
RICERCA = ("macro", "settori", "notizie", "prezzi")
ROMA = zoneinfo.ZoneInfo("Europe/Rome")
ORA = 3600
STORIA_MIN = 201        # barre necessarie per le medie
ETA_MAX = 3 * ORA       # prezzi più vecchi di così: mercato chiuso o dati guasti
VERSI = {1: "COMPRA", -1: "VENDI"}


class Errore(Exception):
    pass


def adesso():
    """Ora attuale a Roma. DESK_ADESSO=2026-12-28T08:30 serve solo per i collaudi."""
    finto = os.environ.get("DESK_ADESSO")
    return dt.datetime.fromisoformat(finto).replace(tzinfo=ROMA) if finto else dt.datetime.now(ROMA)


@functools.lru_cache(maxsize=None)
def locale(ts):
    d = dt.datetime.fromtimestamp(ts, ROMA)
    return d.date().isoformat(), d.hour


def oggi():
    return adesso().date().isoformat()


def cartella():
    p = DIARIO / oggi()
    p.mkdir(parents=True, exist_ok=True)
    return p


def leggi(p, default):
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def scrivi(p, dati, rientro=1):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(f"{p.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(dati, ensure_ascii=False, indent=rientro), encoding="utf-8")
    tmp.replace(p)


# ---------- prezzi ----------

def scarica(ticker, periodo):
    url = (f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(ticker)}"
           f"?range={periodo}&interval=1h")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q, fuori = res["indicators"]["quote"][0], []
    for i, t in enumerate(res["timestamp"]):
        ohlc = [q[k][i] for k in ("open", "high", "low", "close")]
        if t % ORA == 0 and None not in ohlc and min(ohlc) > 0:
            fuori.append([t] + ohlc)
    return res["meta"]["currency"], fuori


@functools.lru_cache(maxsize=None)
def barre(ticker):
    """Barre orarie concluse. Storia intera una volta al giorno, poi solo gli ultimi giorni."""
    if ticker not in UNIVERSO:
        raise Errore(f"{ticker} non è in trading/universo.json")
    p = DIARIO / "prezzi" / f"{ticker}.json"
    c, reale = leggi(p, {}), dt.datetime.now(ROMA).timestamp()
    giorno = dt.datetime.now(ROMA).date().isoformat()
    try:
        if c.get("giorno") != giorno:
            valuta, b = scarica(ticker, "730d")
            c = {"giorno": giorno, "preso": reale, "valuta": valuta, "barre": b}
            scrivi(p, c, None)
        elif reale - c["preso"] > 300:
            _, b = scarica(ticker, "5d")
            m = {x[0]: x for x in c["barre"] + b}
            c.update(preso=reale, barre=[m[t] for t in sorted(m)])
            scrivi(p, c, None)
    except Exception as e:
        raise Errore(f"{ticker}: prezzi non disponibili ({e}). Senza prezzi veri non si propone nulla.")
    ora = adesso().timestamp()
    b = [x for x in c["barre"] if x[0] + ORA <= ora]
    if len(b) < STORIA_MIN:
        raise Errore(f"{ticker}: storia troppo corta")
    return b


def ultimo(ticker):
    return barre(ticker)[-1][4]


def fresco(ticker):
    b = barre(ticker)
    if adesso().timestamp() - (b[-1][0] + ORA) > ETA_MAX:
        d, h = locale(b[-1][0])
        raise Errore(f"{ticker}: ultimo prezzo del {d} ore {h}, mercato chiuso o dati fermi")
    return b


def valuta(ticker):
    return ticker[3:6] if ticker.endswith("=X") else ("USX" if ticker in ("ZC=F", "ZW=F", "ZS=F") else "USD")


def cambio(ticker):
    """Quanti euro vale un'unità della valuta in cui è quotato lo strumento."""
    v = valuta(ticker)
    if v == "EUR":
        return 1.0
    if v in ("USD", "USX"):
        return 1 / ultimo("EURUSD=X") / (100 if v == "USX" else 1)
    if v in ("JPY", "GBP"):
        return 1 / ultimo(f"EUR{v}=X")
    return 1 / ultimo("EURUSD=X") / ultimo(f"USD{v}=X")


# ---------- indicatori e regole ----------

def sma(b, n, i):
    return sum(x[4] for x in b[i - n + 1:i + 1]) / n


def atr(b, i, n=24):
    return sum(max(b[j][2] - b[j][3], abs(b[j][2] - b[j - 1][4]), abs(b[j][3] - b[j - 1][4]))
               for j in range(i - n + 1, i + 1)) / n


def rottura(b, i):
    """Uscita dai prezzi della notte: sopra la media a 200 ore compra sul massimo di oggi, sotto vende sul minimo."""
    g, j = locale(b[i][0])[0], i
    while j > 0 and locale(b[j - 1][0])[0] == g:
        j -= 1
    notte, m = b[j:i + 1], sma(b, 200, i)
    if len(notte) < 5:
        return None
    return (1, max(x[2] for x in notte)) if b[i][4] > m else (-1, min(x[3] for x in notte))


def ritracciamento(b, i):
    """Tendenza (medie a 50 e 200 ore concordi): aspetta il ritorno del prezzo sulla media a 20 ore."""
    c, m20, m50, m200 = b[i][4], sma(b, 20, i), sma(b, 50, i), sma(b, 200, i)
    if c > m20 and m50 > m200 and c > m200:
        return 1, m20
    if c < m20 and m50 < m200 and c < m200:
        return -1, m20
    return None


def eccesso(b, i):
    """Prezzo oltre 2 deviazioni standard dalla media a 20 ore: opera in senso contrario all'ultimo prezzo."""
    m = sma(b, 20, i)
    dev = math.sqrt(sum((x[4] - m) ** 2 for x in b[i - 19:i + 1]) / 20)
    c = b[i][4]
    return (-1, c) if c > m + 2 * dev else (1, c) if c < m - 2 * dev else None


REGOLE = {"rottura": rottura, "ritracciamento": ritracciamento, "eccesso": eccesso}


def livelli(b, i, regola, k, dec):
    """Verso, ingresso, stop e obiettivo; l'obiettivo è sempre a 2 volte la distanza dello stop."""
    s = REGOLE[regola](b, i)
    if s is None:
        return None
    verso, e = s[0], round(s[1], dec)
    dist = round(k * atr(b, i), dec)
    if not 0 < dist < e / 4:
        return None
    return {"verso": verso, "ingresso": e, "stop": round(e - verso * dist, dec),
            "obiettivo": round(e + verso * L.RAPPORTO_RISCHIO_RENDIMENTO * dist, dec)}


def applica_barra(o, x):
    """Fa avanzare un ordine di un'ora. Nei casi dubbi sceglie sempre l'esito peggiore."""
    ts, ap, mx, mn, ch = x
    g, h = locale(ts)
    v = o["verso"]
    if v < 0:  # le vendite sono acquisti allo specchio
        ap, mx, mn, ch = -ap, -mn, -mx, -ch
    e, s, t = v * o["ingresso"], v * o["stop"], v * o["obiettivo"]

    def chiudi(p, esito):
        o.update(stato="chiusa", uscita=v * p, esito=esito, uscita_ts=ts)

    if o["stato"] == "attesa":
        if g != o["giorno"] or h >= L.SCADENZA_ATTESA:
            o.update(stato="scaduta", esito="mai eseguito", uscita_ts=ts)
            return
        if not mn <= e <= mx:
            return
        o.update(stato="aperta", entrata_ts=ts)
        if mn <= s:
            chiudi(s, "stop")
        return
    if g != o["giorno"]:
        chiudi(ap, "fine giornata")
    elif ap <= s or ap >= t:
        chiudi(ap, "stop" if ap <= s else "obiettivo")
    elif mn <= s:
        chiudi(s, "stop")
    elif mx >= t:
        chiudi(t, "obiettivo")
    elif h + 1 >= L.CHIUSURA:
        chiudi(ch, "fine giornata")


def costo_unita(o, uscita):
    return o["costo"] * (o["ingresso"] + uscita)


def rischio_unita(o):
    return abs(o["ingresso"] - o["stop"]) + costo_unita(o, o["stop"])


def guadagno_unita(o, uscita):
    return o["verso"] * (uscita - o["ingresso"]) - costo_unita(o, uscita)


def riassumi(r):
    if not r:
        return {"operazioni": 0}
    tot = picco = dd = 0.0
    for x, _ in r:
        tot += x
        picco = max(picco, tot)
        dd = max(dd, picco - tot)
    return {"operazioni": len(r), "vinte_pct": round(100 * sum(x > 0 for x, _ in r) / len(r), 1),
            "media_R": round(tot / len(r), 3), "calo_max_R": round(dd, 1),
            "esiti": {e: sum(y == e for _, y in r) for e in ("obiettivo", "stop", "fine giornata")}}


def prova_storica(b, regola, k, ora_segnale, strumento):
    """Ripete ogni giorno la stessa decisione alla stessa ora. R = rischio iniziale, costi compresi."""
    ris = []
    for i in range(STORIA_MIN, len(b) - 1):
        g, h = locale(b[i][0])
        if h != ora_segnale:
            continue
        liv = livelli(b, i, regola, k, strumento["decimali"])
        if not liv:
            continue
        o = dict(liv, stato="attesa", giorno=g, costo=strumento["costo"])
        for x in b[i + 1:i + 60]:
            applica_barra(o, x)
            if o["stato"] in ("chiusa", "scaduta"):
                break
        if o["stato"] == "chiusa":
            ris.append((i, (guadagno_unita(o, o["uscita"]) / rischio_unita(o), o["esito"])))
    taglio = STORIA_MIN + (len(b) - STORIA_MIN) * 0.7
    return {"dal": locale(b[0][0])[0], "al": locale(b[-1][0])[0], "tutto": riassumi([r for _, r in ris]),
            "primo_70pct": riassumi([r for i, r in ris if i < taglio]),
            "ultimo_30pct": riassumi([r for i, r in ris if i >= taglio])}


# ---------- portafoglio ----------

def portafoglio():
    return leggi(DIARIO / "portafoglio.json", {"saldo": L.CAPITALE_INIZIALE, "ordini": [], "chiusi": []})


def salva(pf):
    scrivi(DIARIO / "portafoglio.json", pf)


def prezzi_di(pf):
    return {o["ticker"]: ultimo(o["ticker"]) for o in pf["ordini"]}


def capitale(pf, prezzi):
    return pf["saldo"] + sum(o["quantita"] * o["cambio"] * guadagno_unita(o, prezzi[o["ticker"]])
                             for o in pf["ordini"] if o["stato"] == "aperta")


def inizio_giornata(pf):
    """Di notte non resta nulla di aperto: il capitale del mattino è il saldo meno i risultati di oggi."""
    return pf["saldo"] - sum(o["guadagno"] for o in pf["chiusi"]
                             if "guadagno" in o and locale(o["uscita_ts"])[0] == oggi())


def rischio_residuo(o, prezzi):
    """Quanto si perde da adesso se scatta lo stop."""
    q = o["quantita"] * o["cambio"]
    if o["stato"] == "attesa":
        return q * rischio_unita(o)
    return q * max(0.0, o["verso"] * (prezzi[o["ticker"]] - o["stop"]))


def controvalore(o):
    return o["quantita"] * o["ingresso"] * o["cambio"]


def margine(o):
    return controvalore(o) / o["leva"]


def archivia(pf, o):
    if o["stato"] == "chiusa":
        o["guadagno"] = round(o["quantita"] * o["cambio"] * guadagno_unita(o, o["uscita"]), 2)
        pf["saldo"] = round(pf["saldo"] + o["guadagno"], 2)
    pf["ordini"].remove(o)
    pf["chiusi"].append(o)


def aggiorna(pf):
    """Applica a ogni ordine le ore concluse non ancora viste."""
    for o in list(pf["ordini"]):
        for x in barre(o["ticker"]):
            if x[0] <= o["visto"]:
                continue
            o["visto"] = x[0]
            applica_barra(o, x)
            if o["stato"] in ("chiusa", "scaduta"):
                archivia(pf, o)
                break
    return pf


def violazioni(p, pf, prezzi):
    """Tutti i limiti fissi. Lista vuota = nessun limite violato."""
    cap, inizio = capitale(pf, prezzi), inizio_giornata(pf)
    if cap <= 0 or inizio <= 0:
        return ["capitale esaurito"]
    if not p.get("test") or not p.get("quantita"):
        return ["proposta incompleta: manca il test sul passato o la dimensione"]
    v, verso = [], p["verso"]
    dist, premio = verso * (p["ingresso"] - p["stop"]), verso * (p["obiettivo"] - p["ingresso"])
    if dist <= 0 or premio <= 0:
        return ["prezzi incoerenti"]
    if not math.isclose(premio / dist, L.RAPPORTO_RISCHIO_RENDIMENTO, rel_tol=0.005):
        v.append(f"rapporto rischio/rendimento 1:{premio / dist:.2f}, "
                 f"richiesto 1:{L.RAPPORTO_RISCHIO_RENDIMENTO:g}")
    r = p["quantita"] * p["cambio"] * rischio_unita(p)
    if r / cap > L.RISCHIO_MAX_PER_OPERAZIONE + 1e-9:
        v.append(f"rischio {r / cap:.2%}, massimo {L.RISCHIO_MAX_PER_OPERAZIONE:.0%}")
    if len(pf["ordini"]) + 1 > L.MAX_POSIZIONI:
        v.append(f"sarebbero {len(pf['ordini']) + 1} posizioni, massimo {L.MAX_POSIZIONI}")
    if any(o["ticker"] == p["ticker"] for o in pf["ordini"]):
        v.append(f"{p['ticker']} è già in portafoglio")
    persa = 1 - cap / inizio
    if persa >= L.PERDITA_MAX_GIORNO:
        v.append(f"oggi il conto è a -{persa:.1%}: non si apre più nulla")
    tot = (inizio - cap + sum(rischio_residuo(o, prezzi) for o in pf["ordini"]) + r) / inizio
    if tot > L.PERDITA_MAX_GIORNO + 1e-9:
        v.append(f"se scattassero tutti gli stop la giornata chiuderebbe a -{tot:.1%}, "
                 f"massimo -{L.PERDITA_MAX_GIORNO:.0%}")
    m = (sum(margine(o) for o in pf["ordini"]) + margine(p)) / cap
    if m > L.MARGINE_MAX + 1e-9:
        v.append(f"margine impegnato {m:.0%}, massimo {L.MARGINE_MAX:.0%}")
    return v


# ---------- proposte e voti ----------

def proposte():
    return leggi(cartella() / "proposte.json", {})


def voti():
    """Un file per voto: i quattro agenti votano in parallelo senza sovrascriversi."""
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
    campi = ("ticker", "nome", "verso", "ingresso", "stop", "obiettivo", "quantita", "regola",
             "costo", "leva", "cambio")
    # vale dalla prossima ora intera: 'visto' è l'inizio dell'ora in corso
    return {**{k: p[k] for k in campi}, "id": f"{oggi()}-{pid}", "stato": "attesa", "giorno": oggi(),
            "visto": int(adesso().timestamp()) // ORA * ORA}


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
    pz = prezzi_di(pf)
    cap, inizio = capitale(pf, pz), inizio_giornata(pf)
    stampa({"ora_di_Roma": adesso().strftime("%Y-%m-%d %H:%M"), "capitale": round(cap, 2),
            "risultato_di_oggi": f"{cap / inizio - 1:+.2%}",
            "posizioni": f"{len(pf['ordini'])}/{L.MAX_POSIZIONI}",
            "margine_impegnato": f"{sum(margine(o) for o in pf['ordini']) / cap:.1%}",
            "perdita_ulteriore_se_scattano_tutti_gli_stop":
                f"{sum(rischio_residuo(o, pz) for o in pf['ordini']) / cap:.2%}",
            "ordini": [dict(o, prezzo=pz[o["ticker"]], direzione=VERSI[o["verso"]]) for o in pf["ordini"]],
            "ultimi_chiusi": [{k: o.get(k) for k in ("id", "ticker", "esito", "guadagno")}
                              for o in pf["chiusi"][-6:]]})


def cmd_aggiorna(a):
    salva(aggiorna(portafoglio()))
    cmd_stato(a)


def cmd_prezzi(a):
    print(f"Ora di Roma {adesso():%Y-%m-%d %H:%M}. Barre orarie concluse.")
    falliti = []
    for t, s in UNIVERSO.items():
        try:
            b = fresco(t)
        except Errore as e:
            falliti.append(str(e))
            continue
        i, c = len(b) - 1, b[-1][4]
        att = [f"{r} {VERSI[REGOLE[r](b, i)[0]]}" for r in REGOLE if REGOLE[r](b, i)]
        print(f"{t:9} {s['gruppo']:8} {c:>12.{s['decimali']}f}  24 ore {100 * (c / b[i - 24][4] - 1):+.2f}%  "
              f"120 ore {100 * (c / b[i - 120][4] - 1):+.2f}%  su media200 {100 * (c / sma(b, 200, i) - 1):+.2f}%  "
              f"ATR {100 * atr(b, i) / c:.2f}%  {', '.join(att) or 'nessuna regola attiva'}")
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


def in_orario():
    if adesso().hour >= L.ULTIMO_ORDINE:
        raise Errore(f"dopo le {L.ULTIMO_ORDINE} (ora di Roma) non si aprono operazioni in giornata")


def cmd_proponi(a):
    in_orario()
    pr = modificabili()
    if a.id not in [f"P{n}" for n in range(1, L.MAX_PROPOSTE + 1)]:
        raise Errore(f"al massimo {L.MAX_PROPOSTE} proposte: usa da P1 a P{L.MAX_PROPOSTE}")
    if any(p["ticker"] == a.ticker for k, p in pr.items() if k != a.id):
        raise Errore(f"{a.ticker} è già in un'altra proposta di oggi")
    b = fresco(a.ticker)
    s = UNIVERSO[a.ticker]
    liv = livelli(b, len(b) - 1, a.regola, a.atr, s["decimali"])
    if not liv:
        raise Errore(f"regola '{a.regola}' non attiva adesso su {a.ticker}")
    pr[a.id] = {"ticker": a.ticker, "nome": s["nome"], "gruppo": s["gruppo"], "direzione": VERSI[liv["verso"]],
                "regola": a.regola, "regola_testo": REGOLE[a.regola].__doc__, "stop_in_ATR": a.atr, **liv,
                "valida_fino_alle": L.SCADENZA_ATTESA, "chiusura_forzata_alle": L.CHIUSURA,
                "ora_segnale": locale(b[-1][0])[1], "ultimo_prezzo": b[-1][4],
                "costo": s["costo"], "leva": s["leva"], "cambio": cambio(a.ticker), "perche": a.perche}
    scrivi(cartella() / "proposte.json", pr)
    stampa(pr[a.id])


def cmd_test(a):
    pr = modificabili()
    p = prendi(pr, a.id)
    p["test"] = prova_storica(barre(p["ticker"]), p["regola"], p["stop_in_ATR"], p["ora_segnale"],
                              UNIVERSO[p["ticker"]])
    scrivi(cartella() / "proposte.json", pr)
    stampa(p["test"])
    print("media_R è il guadagno medio per ogni euro rischiato, costi compresi: sotto zero la regola perde.")


def cmd_dimensiona(a):
    pr = modificabili()
    p = prendi(pr, a.id)
    if not 0 < a.rischio <= 100 * L.RISCHIO_MAX_PER_OPERAZIONE:
        raise Errore(f"rischio fra 0 e {L.RISCHIO_MAX_PER_OPERAZIONE:.0%}")
    pf = portafoglio()
    cap = capitale(pf, prezzi_di(pf))
    passo = 1 if p["gruppo"] == "forex" else 0.01
    q = math.floor(cap * a.rischio / 100 / (rischio_unita(p) * p["cambio"]) / passo) * passo
    q = round(q, 2)
    if q <= 0:
        raise Errore("dimensione troppo piccola")
    p["quantita"] = q
    r = q * p["cambio"] * rischio_unita(p)
    p.update(controvalore_euro=round(controvalore(p), 2), margine_euro=round(margine(p), 2),
             rischio_euro=round(r, 2), rischio_pct=round(100 * r / cap, 2),
             guadagno_obiettivo_euro=round(q * p["cambio"] * guadagno_unita(p, p["obiettivo"]), 2))
    scrivi(cartella() / "proposte.json", pr)
    stampa(p)


def cmd_ritira(a):
    pr = modificabili()
    p = prendi(pr, a.id)
    f = cartella() / "ritirate.json"
    scrivi(f, leggi(f, []) + [dict(p, id=a.id, motivo_ritiro=a.motivo)])
    del pr[a.id]
    scrivi(cartella() / "proposte.json", pr)
    print(f"{a.id} ritirata")


def cmd_controlla(a):
    pf = portafoglio()
    pz = prezzi_di(pf)
    stampa({k: violazioni(p, pf, pz) or "nessun limite violato" for k, p in proposte().items()})


def tutti():
    return portafoglio()["ordini"] + [p for p in proposte().values() if p.get("quantita")]


def correlazione(x, y):
    g = sorted(set(x) & set(y))
    if len(g) < 100:
        return None
    mx, my = sum(x[k] for k in g) / len(g), sum(y[k] for k in g) / len(g)
    den = math.sqrt(sum((x[k] - mx) ** 2 for k in g) * sum((y[k] - my) ** 2 for k in g))
    return round(sum((x[k] - mx) * (y[k] - my) for k in g) / den, 2) if den else None


def cmd_esposizione(a):
    pf = portafoglio()
    cap = capitale(pf, prezzi_di(pf))
    gruppi, valute, r = {}, {}, {}
    for o in tutti():
        t, c = o["ticker"], 100 * controvalore(o) / cap
        gruppi[UNIVERSO[t]["gruppo"]] = gruppi.get(UNIVERSO[t]["gruppo"], 0) + c
        if t.endswith("=X"):
            for v, segno in ((t[:3], 1), (t[3:6], -1)):
                valute[v] = valute.get(v, 0) + segno * o["verso"] * c
        b = barre(t)[-721:]
        r[t] = {b[i][0]: o["verso"] * (b[i][4] / b[i - 1][4] - 1) for i in range(1, len(b))}
    ts = list(r)
    stampa({"controvalore_pct_del_capitale_per_gruppo": {k: round(v) for k, v in gruppi.items()},
            "esposizione_netta_pct_per_valuta": {k: round(v) for k, v in valute.items()},
            "correlazioni_720_ore_tenendo_conto_del_verso":
                {f"{x} / {y}": correlazione(r[x], r[y]) for n, x in enumerate(ts) for y in ts[n + 1:]}})


def cmd_scenario(a):
    pf = portafoglio()
    pz = prezzi_di(pf)
    cap = capitale(pf, pz)
    stop = peggiore = 0.0
    righe = {}
    for o in tutti():
        b, v = barre(o["ticker"]), o["verso"]
        ora = min(v * (b[i][4] / b[i - 1][4] - 1) for i in range(1, len(b)))
        stop += rischio_residuo(dict({"stato": "attesa"}, **o), pz)
        peggiore -= controvalore(o) * ora
        righe[o["ticker"]] = f"peggior ora in 2 anni contro la posizione: {ora:.2%}"
    stampa({"tutti_gli_stop": f"-{stop / cap:.1%}", "salto_del_triplo_degli_stop": f"-{3 * stop / cap:.1%}",
            "peggior_ora_storica_di_tutti_insieme": f"-{peggiore / cap:.1%}",
            "limite_giorno": f"-{L.PERDITA_MAX_GIORNO:.0%}", "strumenti": righe})


def cmd_vota(a):
    p = prendi(proposte(), a.id)
    if not p.get("quantita") or not p.get("test"):
        raise Errore("proposta incompleta: non si vota prima di test e dimensione")
    if voti().get(a.id, {}).get(a.agente, {}).get("voto") == "NO":
        raise Errore("un NO è definitivo")
    scrivi(cartella() / f"voto-{a.agente}-{a.id}.json", {"voto": a.voto, "motivo": a.motivo})
    print(f"{a.id} {a.agente}: {a.voto}")


def cmd_verdetto(a):
    pr, pf = proposte(), portafoglio()
    es = calcola_verdetto(pr, voti(), pf, prezzi_di(pf))
    scrivi(cartella() / "verdetto.json", es)
    r = [f"# Verdetto del rischio {oggi()} (calcolato dal codice)", ""]
    if not pr:
        r.append("Nessuna proposta oggi.")
    else:
        r += ["| | Strumento | Direzione | Ingresso | Stop | Obiettivo | Quantità | Rischio | Se va bene | Esito |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for k in sorted(pr):
        p = pr[k]
        r.append(f"| {k} | {p['nome']} ({p['ticker']}) | {p['direzione']} | {p['ingresso']} | {p['stop']} | "
                 f"{p['obiettivo']} | {p.get('quantita', '-')} | {p.get('rischio_euro', '-')} € "
                 f"({p.get('rischio_pct', '-')}%) | +{p.get('guadagno_obiettivo_euro', '-')} € | {es[k]['esito']} |")
    r += [f"\n**{k} bocciata.** " + "; ".join(e["motivi_no"]) for k, e in es.items() if e["motivi_no"]]
    r += [f"\n**{p['nome']} ({p['direzione']}) ritirata dalle strategie prima del voto.** {p['motivo_ritiro']}"
          for p in leggi(cartella() / "ritirate.json", [])]
    testo = "\n".join(r) + "\n"
    (cartella() / "3-verdetto.md").write_text(testo, encoding="utf-8")
    print(testo)


def cmd_apri(a):
    in_orario()
    pr = proposte()
    p = prendi(pr, a.id)
    if leggi(cartella() / "verdetto.json", {}).get(a.id, {}).get("esito") != "APPROVATA":
        raise Errore(f"{a.id} non è approvata dal reparto rischio: non si apre")
    fresco(p["ticker"])
    pf = aggiorna(portafoglio())
    if any(o.get("id") == f"{oggi()}-{a.id}" for o in pf["ordini"] + pf["chiusi"]):
        raise Errore(f"{a.id} è già stata registrata oggi")
    # ricontrolla voti e limiti sul portafoglio di adesso
    e = calcola_verdetto({a.id: p}, voti(), pf, prezzi_di(pf))[a.id]
    if e["motivi_no"]:
        raise Errore("; ".join(e["motivi_no"]))
    pf["ordini"].append(come_ordine(p, a.id))
    salva(pf)
    print(f"Ordine SIMULATO registrato: {p['direzione']} {p['quantita']} {p['ticker']} a {p['ingresso']}, "
          f"stop {p['stop']}, obiettivo {p['obiettivo']}. Vale dalla prossima ora intera.")


def cmd_chiudi(a):
    pf = aggiorna(portafoglio())
    o = next((o for o in pf["ordini"] if o["ticker"] == a.ticker), None)
    if not o:
        salva(pf)
        raise Errore(f"{a.ticker} non è (o non è più) in portafoglio")
    ts = int(adesso().timestamp())
    if o["stato"] == "aperta":
        o.update(stato="chiusa", uscita=ultimo(a.ticker), esito="chiusa a mano", uscita_ts=ts)
    else:
        o.update(stato="annullata", esito="annullata a mano", uscita_ts=ts)
    archivia(pf, o)
    salva(pf)
    print(f"{a.ticker}: {o['esito']}, risultato {o.get('guadagno', 0)} €")


def main(argv=None):
    ap = argparse.ArgumentParser(description="Paper trading intraday: soldi finti, nessun broker.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for n, aiuto in [("aggiorna", "applica le ore concluse al portafoglio"), ("stato", "portafoglio"),
                     ("prezzi", "prezzi e regole attive"), ("rapporto", "unisce le quattro ricerche"),
                     ("controlla", "limiti fissi"), ("esposizione", "gruppi, valute e correlazioni"),
                     ("scenario", "caso peggiore"), ("verdetto", "conta voti e limiti")]:
        sub.add_parser(n, help=aiuto)
    s = sub.add_parser("proponi", help="crea una proposta")
    s.add_argument("id")
    s.add_argument("ticker")
    s.add_argument("regola", choices=REGOLE)
    s.add_argument("--atr", type=float, choices=[1.0, 1.5, 2.0, 2.5, 3.0], default=2.0)
    s.add_argument("--perche", required=True)
    for n, aiuto in [("test", "prova sul passato"), ("apri", "SOLO TITOLARE: ordine simulato")]:
        sub.add_parser(n, help=aiuto).add_argument("id")
    s = sub.add_parser("ritira", help="toglie una proposta e registra il perché")
    s.add_argument("id")
    s.add_argument("--motivo", required=True)
    s = sub.add_parser("dimensiona", help="quanta quantità")
    s.add_argument("id")
    s.add_argument("--rischio", type=float, required=True, help="percento del capitale")
    s = sub.add_parser("vota", help="voto di un agente del rischio")
    s.add_argument("agente", choices=L.VOTANTI)
    s.add_argument("id")
    s.add_argument("voto", choices=["SI", "NO"])
    s.add_argument("--motivo", required=True)
    sub.add_parser("chiudi", help="SOLO TITOLARE: chiude o annulla").add_argument("ticker")
    a = ap.parse_args(argv)
    barre.cache_clear()
    try:
        globals()[f"cmd_{a.cmd}"](a)
    except Errore as e:
        print(f"ERRORE: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
