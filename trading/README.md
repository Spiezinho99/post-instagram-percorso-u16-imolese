# Società di trading simulata

12 agenti più un capo. Solo analisi e soldi finti (10.000 € di partenza): il codice non contiene alcun collegamento a un broker. Non è consulenza finanziaria.

## La prima volta

1. Servono Claude Code e Python 3.9 o più recente (`python3 --version`). Nessuna libreria, plugin o chiave.
2. Scarica il progetto sul computer e apri Claude Code nella **cartella principale**, non in `trading/`.
3. Accetta la richiesta di fiducia sulla cartella: senza, i permessi del progetto non valgono.
4. Collauda: `python3 trading/test_desk.py`. Deve finire con `OK`.

## Ogni mattina, prima delle 9

1. Apri Claude Code nella cartella e scrivi `/mattina`.
2. Leggi la pagina del capo e la tabella del verdetto. Se i numeri sono diversi, vale la tabella.
3. Se vuoi simulare un'operazione approvata, scrivi `/decidi P1` e conferma. Se non vuoi, non fare nulla: le proposte scadono a fine giornata.
4. Per uscire prima da una posizione: `/decidi chiudi ENI.MI`.

Dopo le 9 l'ordine simulato vale dalla seduta seguente. Resta valido 3 sedute, poi scade.
Se la riunione si interrompe, riscrivi `/mattina`: riprende dal passo mancante.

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
- Perdita massima del giorno 25%, controllata in due modi: dopo una seduta chiusa a -25% non si apre nulla, e una nuova operazione è bocciata se, scattando tutti gli stop, si perderebbe oltre il 25%.
- Obiettivo sempre a 2 volte la distanza dello stop (1:2, prima dei costi).
- Servono 4 SI. Un NO, un voto mancante o un limite violato scarta la proposta, e il conteggio lo fa il codice.

Uno stop non garantisce il prezzo: se il mercato apre molto più in basso, la perdita supera il previsto. La simulazione ne tiene conto.

## Cosa può fare ogni agente

`guardia.py` controlla ogni comando e ogni scrittura degli agenti. Il capo può scrivere solo la sua pagina. Nessun agente può aprire operazioni; `/decidi` chiede sempre conferma a te. Protegge dagli errori degli agenti, non da chi modifica i file a mano.

## Scelte di partenza

Solo acquisti, senza leva, 20 titoli in euro (`universo.json`), prezzi giornalieri di Yahoo Finance, costi 0,1% per lato. Tre regole: rottura, ritracciamento, media. Il test usa le stesse regole su 10 anni, ma sui titoli di oggi: i risultati passati sono un po' ottimisti. I dividendi non sono conteggiati.
