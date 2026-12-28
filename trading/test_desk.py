import contextlib
import datetime as dt
import functools
import io
import pathlib
import random
import sys
import tempfile
import unittest

QUI = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(QUI))
import desk  # noqa: E402
import guardia  # noqa: E402
import limiti as L  # noqa: E402

GIORNO = "2026-03-10"


def ts(ora, giorno=GIORNO):
    return int(dt.datetime.fromisoformat(f"{giorno}T{ora:02}:00").replace(tzinfo=desk.ROMA).timestamp())


def ordine(t="CL=F", e=100.0, dist=5.0, q=10, stato="attesa", verso=1):
    return {"ticker": t, "ingresso": e, "stop": e - verso * dist, "obiettivo": e + verso * 2 * dist, "quantita": q,
            "stato": stato, "verso": verso, "test": {"x": 1}, "regola": "rottura", "nome": t, "giorno": GIORNO,
            "costo": 0.0002, "leva": 10, "cambio": 1.0, "visto": 0}


def pf(*o, saldo=10_000.0):
    return {"saldo": saldo, "ordini": list(o), "chiusi": []}


SI = {a: {"voto": "SI", "motivo": "ok"} for a in L.VOTANTI}


class Limiti(unittest.TestCase):
    def ha(self, testo, p, conto, prezzi=None):
        v = desk.violazioni(p, conto, prezzi or {})
        self.assertTrue(any(testo in x for x in v), v)

    def test_valori_del_titolare(self):
        self.assertEqual((L.RISCHIO_MAX_PER_OPERAZIONE, L.MAX_POSIZIONI, L.PERDITA_MAX_GIORNO,
                          L.RAPPORTO_RISCHIO_RENDIMENTO, L.MAX_PROPOSTE), (0.04, 6, 0.25, 2.0, 3))

    def test_proposta_buona(self):
        for v in (1, -1):
            self.assertEqual(desk.violazioni(ordine(verso=v), pf(), {}), [])

    def test_rischio_oltre_4(self):
        self.assertEqual(desk.violazioni(ordine(q=79), pf(), {}), [])
        self.ha("massimo 4%", ordine(q=80), pf())  # 4% esatto più i costi: oltre

    def test_rapporto(self):
        for ob in (109.0, 111.0):
            self.ha("rapporto", dict(ordine(), obiettivo=ob), pf())

    def test_sette_posizioni(self):
        altri = [ordine(t, q=1) for t in list(desk.UNIVERSO)[:6]]
        self.assertEqual(desk.violazioni(ordine(q=1), pf(*altri[:5]), {}), [])
        self.ha("7 posizioni", ordine(q=1), pf(*altri))

    def test_perdita_giorno(self):
        c = pf(saldo=7_500)
        c["chiusi"] = [{"guadagno": -2_500, "uscita_ts": desk.adesso().timestamp()}]
        self.ha("non si apre più nulla", ordine(q=1), c)
        c["chiusi"][0]["uscita_ts"] -= 3 * 86400  # persa giorni fa: oggi si riparte
        self.assertEqual(desk.violazioni(ordine(q=1), c, {}), [])
        # già -22% oggi: un altro rischio del 4% porterebbe oltre il 25%
        c = pf(saldo=7_800)
        c["chiusi"] = [{"guadagno": -2_200, "uscita_ts": desk.adesso().timestamp()}]
        self.ha("tutti gli stop", ordine(q=61), c)

    def test_margine(self):
        self.ha("margine", ordine(dist=0.1, q=600), pf())


class Verdetto(unittest.TestCase):
    def test_basta_un_no_o_un_voto_mancante(self):
        pr = {"P1": ordine()}
        self.assertEqual(desk.calcola_verdetto(pr, {"P1": SI}, pf(), {})["P1"]["esito"], "APPROVATA")
        for a in L.VOTANTI:
            no = {**SI, a: {"voto": "NO", "motivo": "x"}}
            manca = {k: v for k, v in SI.items() if k != a}
            for v in (no, manca):
                self.assertEqual(desk.calcola_verdetto(pr, {"P1": v}, pf(), {})["P1"]["esito"], "BOCCIATA")

    def test_quattro_si_non_superano_un_limite(self):
        self.assertEqual(desk.calcola_verdetto({"P1": ordine(q=90)}, {"P1": SI}, pf(), {})["P1"]["esito"], "BOCCIATA")

    def test_le_proposte_si_sommano(self):
        cinque = [ordine(t, q=1) for t in list(desk.UNIVERSO)[:5]]
        r = desk.calcola_verdetto({"P1": ordine("CL=F", q=1), "P2": ordine("NG=F", q=1)},
                                  {"P1": SI, "P2": SI}, pf(*cinque), {})
        self.assertEqual([r[k]["esito"] for k in ("P1", "P2")], ["APPROVATA", "BOCCIATA"])


class Barre(unittest.TestCase):
    def test_casi(self):
        for stato, ora, x, atteso in [
            ("attesa", 10, (102, 103, 101, 102), ("attesa", None)),
            ("attesa", 10, (102, 103, 99, 102), ("aperta", None)),
            ("attesa", 10, (102, 103, 94, 102), ("chiusa", 95)),
            ("attesa", 18, (102, 103, 99, 102), ("scaduta", None)),
            ("aperta", 10, (100, 111, 94, 100), ("chiusa", 95)),   # stop e obiettivo insieme: vale lo stop
            ("aperta", 10, (90, 92, 89, 91), ("chiusa", 90)),      # apre oltre lo stop: perdita vera
            ("aperta", 10, (100, 111, 99, 108), ("chiusa", 110)),
            ("aperta", 19, (100, 104, 99, 103), ("aperta", None)),
            ("aperta", 20, (100, 104, 99, 103), ("chiusa", 103)),  # chiusura forzata alle 21
        ]:
            for verso in (1, -1):  # la vendita è lo specchio attorno a 100
                ap, mx, mn, ch = x if verso == 1 else (200 - x[0], 200 - x[2], 200 - x[1], 200 - x[3])
                o = ordine(stato=stato, verso=verso)
                desk.applica_barra(o, [ts(ora), ap, mx, mn, ch])
                u = o.get("uscita")
                self.assertEqual((o["stato"], u if u is None or verso == 1 else 200 - u), atteso)

    def test_mai_oltre_la_notte(self):
        o = ordine(stato="aperta")
        desk.applica_barra(o, [ts(1, "2026-03-11"), 101, 102, 100, 101])
        self.assertEqual((o["stato"], o["esito"]), ("chiusa", "fine giornata"))


class Giornata(unittest.TestCase):
    """Percorso completo su prezzi generati, solo per il collaudo."""

    def cambia(self, nome, valore):
        self.addCleanup(setattr, desk, nome, getattr(desk, nome))
        setattr(desk, nome, valore)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cambia("DIARIO", pathlib.Path(tmp.name))
        self.ora = dt.datetime.fromisoformat(f"{GIORNO}T08:30").replace(tzinfo=desk.ROMA)
        self.cambia("adesso", lambda: self.ora)
        rnd, self.dati, c = random.Random(1), [], 80.0
        for i in range(1500):
            ap = c
            c = ap * (1 + rnd.gauss(0, 0.002))
            self.dati.append([ts(8) - (1500 - i) * 3600, ap, max(ap, c) * 1.0005, min(ap, c) * 0.9995, c])
        f = functools.lru_cache(maxsize=None)(
            lambda t: [x for x in self.dati if x[0] + 3600 <= self.ora.timestamp()])
        self.cambia("barre", f)
        self.cambia("cambio", lambda t: 0.9)

    def cmd(self, *a):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            return desk.main(list(a))

    def prepara(self):
        self.assertEqual(self.cmd("proponi", "P1", "CL=F", "rottura", "--perche", "prova"), 0)
        self.assertEqual(self.cmd("test", "P1"), 0)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "1"), 0)

    def test_intero(self):
        self.prepara()
        self.assertEqual(self.cmd("proponi", "P4", "GC=F", "rottura", "--perche", "x"), 1)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "4.1"), 1)
        self.assertEqual(self.cmd("apri", "P1"), 1)  # senza verdetto non si apre
        for a in L.VOTANTI:
            self.assertEqual(self.cmd("vota", a, "P1", "SI", "--motivo", "ok"), 0)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "4"), 1)  # bloccata dopo il voto
        self.cmd("verdetto")
        self.assertEqual(self.cmd("apri", "P1"), 0)
        self.assertEqual(self.cmd("apri", "P1"), 1)  # non due volte
        o = desk.portafoglio()["ordini"][0]
        e, s = o["ingresso"], o["stop"]
        self.dati += [[ts(8), e, e, e, e]]  # ora in corso al momento della decisione: non conta
        self.ora = self.ora.replace(hour=9)
        self.assertEqual(self.cmd("aggiorna"), 0)
        self.assertEqual(desk.portafoglio()["ordini"][0]["stato"], "attesa")
        self.dati += [[ts(9), e, e, e, e], [ts(10), s, s, s, s]]
        self.ora = self.ora.replace(hour=11)
        self.assertEqual(self.cmd("aggiorna"), 0)
        p = desk.portafoglio()
        self.assertEqual((len(p["ordini"]), p["chiusi"][0]["esito"]), (0, "stop"))
        self.assertAlmostEqual(p["saldo"], 9_900, delta=1.0)
        self.assertGreaterEqual(p["saldo"], 9_900)
        self.assertEqual(self.cmd("apri", "P1"), 1)  # nemmeno dopo la chiusura

    def test_orario_e_mercato_chiuso(self):
        self.ora = self.ora.replace(hour=12)  # ultimo prezzo di 4 ore prima
        self.assertEqual(self.cmd("proponi", "P1", "CL=F", "rottura", "--perche", "x"), 1)
        self.ora = self.ora.replace(hour=17)
        self.dati += [[ts(h), 80, 81, 79, 80] for h in range(8, 17)]
        self.assertEqual(self.cmd("proponi", "P1", "CL=F", "rottura", "--perche", "x"), 1)

    def test_una_ritirata_resta_nel_verdetto(self):
        self.prepara()
        self.assertEqual(self.cmd("ritira", "P1", "--motivo", "test negativo"), 0)
        self.cmd("verdetto")
        self.assertIn("test negativo", (desk.cartella() / "3-verdetto.md").read_text(encoding="utf-8"))

    def test_no_definitivo(self):
        self.prepara()
        self.cmd("vota", "veto", "P1", "NO", "--motivo", "x")
        self.assertEqual(self.cmd("vota", "veto", "P1", "SI", "--motivo", "x"), 1)
        for a in L.VOTANTI[:3]:
            self.cmd("vota", a, "P1", "SI", "--motivo", "x")
        self.cmd("verdetto")
        self.assertEqual(self.cmd("apri", "P1"), 1)


class Guardia(unittest.TestCase):
    def d(self, chi, strumento, **i):
        x = {"tool_name": strumento, "tool_input": i, "cwd": str(QUI.parent)}
        if chi:
            x.update(agent_type=chi, agent_id="1")
        return guardia.decidi(x)[0]

    def test_ordini(self):
        c = "python3 trading/desk.py apri P1"
        self.assertEqual(self.d(None, "Bash", command=c), "ask")
        for chi in [*guardia.AGENTI, "general-purpose"]:
            self.assertEqual(self.d(chi, "Bash", command=c), "deny")

    def test_comandi(self):
        v = 'python3 trading/desk.py vota veto P1 NO --motivo "a; b (c)"'
        self.assertIsNone(self.d("rischio-veto", "Bash", command=v))
        self.assertEqual(self.d("rischio-limiti", "Bash", command=v), "deny")
        self.assertEqual(self.d(None, "Bash", command=v), "deny")
        p = 'python3 trading/desk.py proponi P1 EURUSD=X rottura --atr 2.0 --perche "x"'
        self.assertIsNone(self.d("strategie-regole", "Bash", command=p))
        for coda in ("; ls", " && ls", " | sh", " $(ls)", " > x", "\nls"):
            self.assertEqual(self.d("ricerca-prezzi", "Bash", command="python3 trading/desk.py prezzi" + coda), "deny")

    def test_file(self):
        def f(n):
            return str(QUI / "diario" / "2026-01-01" / n)
        self.assertIsNone(self.d("capo", "Write", file_path=f("4-pagina.md")))
        self.assertEqual(self.d("capo", "Write", file_path=f("verdetto.json")), "deny")
        self.assertEqual(self.d("capo", "Write", file_path=str(QUI / "limiti.py")), "deny")
        self.assertEqual(self.d(None, "Write", file_path=str(QUI / "diario" / "portafoglio.json")), "deny")
        self.assertIsNone(self.d(None, "Write", file_path=str(QUI.parent / "piano-editoriale.md")))


if __name__ == "__main__":
    unittest.main()
