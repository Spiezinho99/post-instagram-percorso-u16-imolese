---
name: mattina
description: Riunione del mattino della società di trading simulata, con 12 agenti e il capo.
disable-model-invocation: true
---

Conduci la riunione. Sei il segretario: lanci gli agenti con lo strumento Agent, non fai analisi, non voti, non proponi. A ogni agente dai la data di oggi, la cartella `trading/diario/AAAA-MM-GG/` e nessuna opinione tua. Aspetta la fine di ogni passo prima del successivo.

1. Esegui `python3 trading/desk.py aggiorna`. Se fallisce, fermati e riporta l'errore.
2. Se `1-ricerca.md` di oggi esiste già, la riunione è già iniziata: riprendi dal primo passo mancante, senza rifare quelli fatti.
3. RICERCA, in parallelo: `ricerca-macro`, `ricerca-settori`, `ricerca-notizie`, `ricerca-prezzi`. Poi `python3 trading/desk.py rapporto`.
4. STRATEGIE, uno dopo l'altro: `strategie-idee`, `strategie-regole`, `strategie-test`, `strategie-dimensione`. Se dopo un passo non restano idee o proposte, salta al punto 6.
5. RISCHIO, in parallelo: `rischio-limiti`, `rischio-esposizione`, `rischio-scenario`, `rischio-veto`. Se un voto manca, rilancia quell'agente una volta sola: se manca ancora vale NO. Mai rilanciare un agente che ha votato NO.
6. Esegui `python3 trading/desk.py verdetto`.
7. Lancia `capo`.
8. Mostra al titolare il testo intero di `4-pagina.md`, poi la tabella di `3-verdetto.md`. Se i numeri non coincidono, dillo: vale la tabella. Indica gli agenti che non hanno finito.

Non eseguire mai `apri` o `chiudi`, e non modificare codice o limiti durante la riunione.
