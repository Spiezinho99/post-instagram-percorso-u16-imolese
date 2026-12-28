import contextlib
import datetime as dt
import io
import json
import math
import os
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


def ordine(t="ENI.MI", e=100.0, s=95.0, q=10, stato="attesa"):
    return {"ticker": t, "ingresso": e, "stop": s, "obiettivo": e + 2 * (e - s), "quantita": q,
            "stato": stato, "dal": "2020-01-01", "test": {"x": 1}, "regola": "media", "nome": t}


def pf(*o, cassa=10_000.0):
    return {"cassa": cassa, "ordini": list(o), "chiusi": [], "capitale": {}}


def b(ap, mx, mn, ch, g="2020-01-02"):
    return [g, ap, mx, mn, ch]


SI = {a: {"voto": "SI", "motivo": "ok"} for a in L.VOTANTI}


class Limiti(unittest.TestCase):
    def test_valori_del_titolare(self):
        self.assertEqual((L.RISCHIO_MAX_PER_OPERAZIONE, L.MAX_POSIZIONI, L.PERDITA_MAX_GIORNO,
                          L.RAPPORTO_RISCHIO_RENDIMENTO, L.MAX_PROPOSTE), (0.04, 6, 0.25, 2.0, 3))

    def test_proposta_buona(self):
        self.assertEqual(desk.violazioni(ordine(), pf(), {}), [])

    def test_rischio_oltre_4(self):
        self.assertTrue(any("massimo 4%" in x for x in desk.violazioni(ordine(q=80), pf(), {})))

    def test_rapporto(self):
        for ob in (109.0, 111.0):
            self.assertTrue(any("rapporto" in x for x in desk.violazioni(dict(ordine(), obiettivo=ob), pf(), {})))

    def test_sette_posizioni(self):
        altri = [ordine(t, q=1) for t in list(desk.UNIVERSO)[:7] if t != "ENI.MI"][:6]
        self.assertEqual(desk.violazioni(ordine(q=1), pf(*altri[:5]), {}), [])
        self.assertTrue(any("7 posizioni" in x for x in desk.violazioni(ordine(q=1), pf(*altri), {})))

    def test_perdita_giorno(self):
        p = pf()
        p["capitale"] = {"2020-01-01": 10_000, "2020-01-02": 7_500}
        self.assertTrue(any("ultima seduta" in x for x in desk.violazioni(ordine(), p, {})))
        # titolo in forte guadagno: da qui allo stop la perdita di giornata supererebbe il 25%
        p = pf(ordine("SAP.DE", 100, 60, 100, "aperta"), cassa=2_000)
        self.assertTrue(any("tutti gli stop" in x for x in desk.violazioni(ordine(q=1), p, {"SAP.DE": 100.0})))

    def test_niente_leva(self):
        self.assertTrue(any("leva" in x for x in desk.violazioni(ordine(s=99.5, q=150), pf(), {})))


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
        self.assertEqual(desk.calcola_verdetto({"P1": ordine(q=80)}, {"P1": SI}, pf(), {})["P1"]["esito"], "BOCCIATA")

    def test_le_proposte_si_sommano(self):
        cinque = [ordine(t, q=1) for t in list(desk.UNIVERSO)[:5]]
        r = desk.calcola_verdetto({"P1": ordine("SAP.DE", q=1), "P2": ordine("MC.PA", q=1)},
                                  {"P1": SI, "P2": SI}, pf(*cinque), {})
        self.assertEqual([r[k]["esito"] for k in ("P1", "P2")], ["APPROVATA", "BOCCIATA"])


class Barre(unittest.TestCase):
    def esito(self, stato, x):
        o = ordine(stato=stato)
        desk.applica_barra(o, x)
        return o["stato"], o.get("uscita")

    def test_casi(self):
        for stato, x, atteso in [
            ("attesa", b(102, 103, 101, 102), ("attesa", None)),
            ("attesa", b(102, 103, 99, 102), ("aperta", None)),
            ("attesa", b(102, 103, 94, 102), ("chiusa", 95)),
            ("aperta", b(100, 111, 94, 100), ("chiusa", 95)),   # stop e obiettivo insieme: vale lo stop
            ("aperta", b(90, 92, 89, 91), ("chiusa", 90)),      # apre sotto lo stop: perdita vera
            ("aperta", b(100, 111, 99, 108), ("chiusa", 110)),
        ]:
            self.assertEqual(self.esito(stato, x), atteso)


class Giornata(unittest.TestCase):
    """Percorso completo su prezzi generati, solo per il collaudo."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        vecchio = desk.DIARIO
        desk.DIARIO = pathlib.Path(self.tmp.name)
        self.addCleanup(setattr, desk, "DIARIO", vecchio)
        rnd = random.Random(1)
        self.barre = []
        c = 50.0
        for i in range(700):
            g = (dt.date.today() - dt.timedelta(days=700 - i)).isoformat()
            ap = c
            c = ap * (1.001 + rnd.gauss(0, 0.01))
            self.barre.append([g, ap, max(ap, c) * 1.004, min(ap, c) * 0.996, c])
        vb = desk.barre
        desk.barre = lambda t: self.barre
        self.addCleanup(setattr, desk, "barre", vb)
        self.err = io.StringIO()

    def cmd(self, *a):
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(self.err):
            return desk.main(list(a))

    def prepara(self):
        i = len(self.barre) - 1
        while not desk.media(self.barre, i):
            i -= 1
        self.barre = self.barre[:i + 1]
        self.assertEqual(self.cmd("proponi", "P1", "ENI.MI", "media", "--perche", "prova"), 0)
        self.assertEqual(self.cmd("test", "P1"), 0)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "1"), 0)

    def test_intero(self):
        self.prepara()
        self.assertEqual(self.cmd("proponi", "P4", "SAP.DE", "media", "--perche", "x"), 1)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "4.1"), 1)
        self.assertEqual(self.cmd("apri", "P1"), 1)  # senza verdetto non si apre
        for a in L.VOTANTI:
            self.assertEqual(self.cmd("vota", a, "P1", "SI", "--motivo", "ok"), 0)
        self.assertEqual(self.cmd("dimensiona", "P1", "--rischio", "4"), 1)  # bloccata dopo il voto
        self.cmd("verdetto")
        self.assertEqual(self.cmd("apri", "P1"), 0)
        self.assertEqual(self.cmd("apri", "P1"), 1)  # non due volte
        p = desk.portafoglio()
        o = p["ordini"][0]
        q, e, s = o["quantita"], o["ingresso"], o["stop"]
        o["dal"] = "2000-01-01"
        o["visto"] = self.barre[-1][0]
        self.barre += [["9998-01-01", e, e, e, e], ["9998-01-02", s, s, s, s]]
        desk.aggiorna(p)
        self.assertEqual((len(p["ordini"]), p["chiusi"][0]["esito"]), (0, "stop"))
        self.assertTrue(math.isclose(p["cassa"], 10_000 - q * desk.rischio_unita(o), abs_tol=0.01))
        self.assertLessEqual(q * desk.rischio_unita(o), 100.0)

    def test_la_perdita_vecchia_non_blocca_per_sempre(self):
        p = pf(cassa=7_000.0)
        p["capitale"] = {self.barre[-5][0]: 10_000, self.barre[-4][0]: 7_000}
        self.assertGreater(desk.perdita_ultima_seduta(p), 0.25)
        desk.aggiorna(p)
        self.assertEqual(desk.perdita_ultima_seduta(p), 0.0)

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
        for coda in ("; ls", " && ls", " | sh", " $(ls)", " > x", "\nls"):
            self.assertEqual(self.d("ricerca-prezzi", "Bash", command="python3 trading/desk.py prezzi" + coda), "deny")

    def test_file(self):
        f = lambda n: str(QUI / "diario" / "2026-01-01" / n)
        self.assertIsNone(self.d("capo", "Write", file_path=f("4-pagina.md")))
        self.assertEqual(self.d("capo", "Write", file_path=f("verdetto.json")), "deny")
        self.assertEqual(self.d("capo", "Write", file_path=str(QUI / "limiti.py")), "deny")
        self.assertEqual(self.d(None, "Write", file_path=str(QUI / "diario" / "portafoglio.json")), "deny")
        self.assertIsNone(self.d(None, "Write", file_path=str(QUI.parent / "piano-editoriale.md")))


if __name__ == "__main__":
    unittest.main()
