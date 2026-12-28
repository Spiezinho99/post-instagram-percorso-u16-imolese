---
name: decidi
description: Il titolare registra la propria decisione, per esempio /decidi P1 oppure /decidi chiudi EURUSD=X.
disable-model-invocation: true
---

Il titolare ha deciso: $ARGUMENTS

- `P1`, `P2`, `P3`: esegui `python3 trading/desk.py apri P1` per ognuna indicata, una alla volta.
- `chiudi TICKER`: esegui `python3 trading/desk.py chiudi TICKER`.
- Vuoto o ambiguo: chiedi, non scegliere tu.

Comparirà una richiesta di conferma: è voluta. Se il comando rifiuta, riporta il motivo e fermati, senza cercare un'altra strada. Alla fine esegui `python3 trading/desk.py stato` e riassumi in due righe. È tutto simulato: nessun ordine arriva a un broker.
