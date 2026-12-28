"""Limiti del reparto rischio. Li cambia solo il titolare, a mano."""

RISCHIO_MAX_PER_OPERAZIONE = 0.04   # 4% del capitale, costi compresi
MAX_POSIZIONI = 6                   # aperte + ordini in attesa
PERDITA_MAX_GIORNO = 0.25           # 25% del capitale
RAPPORTO_RISCHIO_RENDIMENTO = 2.0   # obiettivo = 2 volte la distanza dello stop
MAX_PROPOSTE = 3
VOTANTI = ("limiti", "esposizione", "scenario", "veto")  # serve il SI di tutti

# Ipotesi del conto simulato
CAPITALE_INIZIALE = 10_000.0        # euro finti
COSTO_PER_LATO = 0.001              # 0,1% fra commissioni e slippage
