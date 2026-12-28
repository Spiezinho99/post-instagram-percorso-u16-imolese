# Società di trading simulata, intraday

12 agenti più un capo su forex, metalli, energia e agricole. Solo analisi e soldi finti (10.000 € di partenza): il codice non contiene alcun collegamento a un broker. Non è consulenza finanziaria.

## La prima volta

1. Servono Claude Code e Python 3.9 o più recente (`python3 --version`). Nessuna libreria, plugin o chiave. Su Windows serve anche `pip install tzdata`, e il comando deve chiamarsi `python3`.
2. Scarica il progetto sul computer e apri Claude Code nella **cartella principale**, non in `trading/`.
3. Accetta la richiesta di fiducia sulla cartella: senza, i permessi del progetto non valgono.
4. Collauda: `python3 trading/test_desk.py`. Deve finire con `OK`.

## Ogni giorno, da lunedì a venerdì (ora di Roma)

1. **Verso le 8:30** scrivi `/mattina`.
2. Leggi la pagina del capo e la tabella del verdetto. Se i numeri sono diversi, vale la tabella.
3. Se vuoi simulare un'operazione approvata, scrivi `/decidi P1` e conferma. Se non vuoi, non fare nulla.
4. **Durante il giorno** scrivi `/controllo` per vedere come va. Per uscire prima: `/decidi chiudi EURUSD=X`.
5. **Dopo le 21** scrivi `/controllo` per il risultato della giornata.

Orari fissi: l'ordine vale dalla prossima ora intera, decade alle 18 se non eseguito, e alle 21 si chiude tutto. Dopo le 17 non si apre nulla. Il computer può restare spento: al comando successivo il codice ricostruisce le ore passate.
Se la riunione si interrompe, riscrivi `/mattina`: riprende dal passo mancante. La riunione è una al giorno.

## Chi fa cosa

| Reparto | Agenti | Produce |
|---|---|---|
| Ricerca | macro, settori, notizie, prezzi | `1-ricerca.md` |
| Strategie | idee, regole, test, dimensione | `2-idee.md`, `proposte.json` (al massimo 3) |
| Rischio | limiti, esposizione, scenario, veto | un voto ciascuno, `3-verdetto.md` |
| Capo | capo | `4-pagina.md` |

Tutto finisce in `trading/diario/AAAA-MM-GG/`. Il portafoglio è `trading/diario/portafoglio.json`.

## Limiti (in `limiti.py`)

- Rischio massimo 4% del capitale per operazione, costi compresi.
- Massimo 6 posizioni, contando gli ordini in attesa.
- Perdita massima del giorno 25%: una nuova operazione è bocciata se, sommando le perdite di oggi e tutti gli stop, si supererebbe il limite.
- Obiettivo sempre a 2 volte la distanza dello stop (1:2, prima dei costi). La chiusura delle 21 può fermare un'operazione a metà strada.
- Servono 4 SI. Un NO, un voto mancante o un limite violato scarta la proposta, e il conteggio lo fa il codice.
- Aggiunto da noi: il margine impegnato non supera la metà del capitale.

Uno stop non garantisce il prezzo: se il mercato salta oltre, la perdita supera il previsto. La simulazione conta il salto solo quando appare all'apertura di un'ora.

## Quanto valgono le regole

Tre regole: rottura, ritracciamento, eccesso. Prova del 28 dicembre 2026 su 18 strumenti, circa 2 anni di dati orari, segnale delle 8, costi compresi, stop a 2 ATR:

| Regola | Operazioni | Risultato medio per ogni euro rischiato |
|---|---|---|
| rottura | 7.928 | -0,08 € |
| ritracciamento | 3.968 | -0,06 € |
| eccesso | 703 | -0,15 € |

**In media perdono tutte e tre.** Su alcuni strumenti il risultato è positivo, ma scegliendo fra decine di combinazioni qualcuna esce positiva anche per caso. L'agente dei test scarta quelle negative, quindi molti giorni finiranno con zero proposte. Serve a imparare e a misurare, non a guadagnare.

## Come funziona la simulazione

- Prezzi orari di Yahoo Finance, a volte in ritardo di alcuni minuti. Se nella stessa ora si toccano stop e obiettivo, vale lo stop.
- Metalli e materie prime usano il prezzo dei future, ma con quantità piccole a piacere, come nei CFD. Un future vero è molto più grande.
- Costi e leva in `universo.json` sono stime nostre, da confrontare con quelli di un broker reale.
- Il cambio in euro resta quello del momento della proposta.

## Cosa può fare ogni agente

`guardia.py` controlla ogni comando e ogni scrittura degli agenti. Il capo può scrivere solo la sua pagina. Nessun agente può aprire operazioni; `/decidi` chiede sempre conferma a te. Protegge dagli errori degli agenti, non da chi modifica i file a mano.
