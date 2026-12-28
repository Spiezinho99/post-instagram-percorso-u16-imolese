#!/usr/bin/env python3
"""Hook PreToolUse: decide cosa può fare ogni agente. In caso di errore blocca."""
import json
import os
import pathlib
import re
import shlex
import sys

QUI = pathlib.Path(__file__).resolve().parent
COMANDI = {
    "ricerca-prezzi": {"prezzi", "stato"},
    "strategie-idee": {"prezzi", "stato"},
    "strategie-regole": {"prezzi", "proponi", "ritira"},
    "strategie-test": {"test", "ritira"},
    "strategie-dimensione": {"stato", "dimensiona", "ritira"},
    "rischio-limiti": {"stato", "controlla", "vota"},
    "rischio-esposizione": {"stato", "esposizione", "vota"},
    "rischio-scenario": {"stato", "scenario", "vota"},
    "rischio-veto": {"stato", "vota"},
}
FILE = {
    "ricerca-macro": "ricerca-macro.md", "ricerca-settori": "ricerca-settori.md",
    "ricerca-notizie": "ricerca-notizie.md", "ricerca-prezzi": "ricerca-prezzi.md",
    "strategie-idee": "2-idee.md", "capo": "4-pagina.md",
}
AGENTI = set(COMANDI) | set(FILE)


def comando(testo):
    """Argomenti dopo 'python3 trading/desk.py', o None se non è un comando singolo e pulito."""
    if re.search(r"[`$\n\\]", testo):
        return None
    try:
        lx = shlex.shlex(testo, posix=True, punctuation_chars=True)
        lx.whitespace_split = True
        lx.commenters = ""
        t = list(lx)
    except ValueError:
        return None
    if any(x and set(x) <= set("();<>|&") for x in t) or t[:2] != ["python3", "trading/desk.py"]:
        return None
    return t[2:]


def decidi(d):
    """Restituisce (decisione, motivo); decisione None = regole normali."""
    chi, strumento, i = d.get("agent_type"), d.get("tool_name", ""), d.get("tool_input", {})
    if strumento == "Bash":
        testo = i.get("command", "")
        if chi in AGENTI:
            arg = comando(testo)
            if not arg or arg[0] not in COMANDI.get(chi, set()):
                return "deny", f"{chi} può usare solo: python3 trading/desk.py {sorted(COMANDI.get(chi, []))}"
            if arg[0] == "vota" and arg[1:2] != [chi.removeprefix("rischio-")]:
                return "deny", "ogni agente del rischio vota solo a nome proprio"
            return None, ""
        if "desk.py" in testo:
            if re.search(r"desk\.py[\"']?\s+(vota|proponi|dimensiona)\b", testo):
                return "deny", "votano e propongono solo gli agenti dei reparti"
            if re.search(r"desk\.py[\"']?\s+(apri|chiudi)\b", testo):
                if d.get("agent_id"):
                    return "deny", "nessun agente può aprire o chiudere operazioni"
                return "ask", "Ordine SIMULATO: la decisione è del titolare."
        if re.search(r"portafoglio\.json|voto-|verdetto\.json|proposte\.json|limiti\.py", testo) and \
                re.search(r">|\b(rm|mv|cp|sed|tee|python3?|perl)\b", testo):
            return "ask", "Il comando tocca i registri o i limiti del rischio."
        return None, ""
    if strumento in ("Write", "Edit", "NotebookEdit"):
        p = pathlib.Path(d.get("cwd") or ".", i.get("file_path") or i.get("notebook_path") or "")
        p = pathlib.Path(os.path.realpath(p))
        if chi in AGENTI:
            ok = p.name == FILE.get(chi) and p.parent.parent == QUI / "diario"
            return (None, "") if ok else ("deny", f"{chi} può scrivere solo {FILE.get(chi, 'nulla')}")
        if QUI / "diario" in p.parents and p.suffix == ".json":
            return "deny", "i registri li scrive solo desk.py"
        if p in (QUI / "limiti.py", QUI / "guardia.py", QUI / "desk.py"):
            return "ask", "Modifica alle regole del rischio: serve il titolare."
    return None, ""


if __name__ == "__main__":
    try:
        esito, motivo = decidi(json.load(sys.stdin))
    except Exception as e:
        print(f"guardia: {e}", file=sys.stderr)
        sys.exit(2)
    if esito:
        print(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
              "permissionDecision": esito, "permissionDecisionReason": motivo}}))
