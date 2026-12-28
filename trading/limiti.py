"""Limiti del reparto rischio. Li cambia solo il titolare, a mano."""

RISCHIO_MAX_PER_OPERAZIONE = 0.04   # 4% del capitale, costi compresi
MAX_POSIZIONI = 6                   # aperte + ordini in attesa
PERDITA_MAX_GIORNO = 0.25           # 25% del capitale di inizio giornata
RAPPORTO_RISCHIO_RENDIMENTO = 2.0   # obiettivo = 2 volte la distanza dello stop
MAX_PROPOSTE = 3
VOTANTI = ("limiti", "esposizione", "scenario", "veto")  # serve il SI di tutti

# Orari, sempre di Roma: tutto si apre e si chiude in giornata
ULTIMO_ORDINE = 17                  # dopo le 17 non si registrano nuovi ordini
SCADENZA_ATTESA = 18                # un ordine non eseguito entro le 18 decade
CHIUSURA = 21                       # alle 21 si chiude tutto al prezzo che c'è

# Ipotesi del conto simulato
CAPITALE_INIZIALE = 10_000.0        # euro finti
MARGINE_MAX = 0.50                  # al massimo metà del capitale impegnata come margine
