"""Filtro sul prezzo: il grafico di una coppia si mostra solo se il prezzo attuale e' vicino al minimo (rialziste)
o al massimo (ribassiste) degli ultimi tre giorni (72 candele orarie).
Misura di base 'range': posizione nell'intervallo minimo-massimo dei tre giorni (0% = minimo, 100% = massimo);
con soglia 20 restano le rialziste nel 20% piu' basso e le ribassiste nel 20% piu' alto.
Misura alternativa 'media': distanza percentuale dalla media delle chiusure dei tre giorni."""
ORE = 72
MODI = {"range": "Vicino a minimi/massimi dei 3 giorni (posizione nel range)",
        "media": "Distanza dalla media dei 3 giorni (%)"}


def misura(h, modo="media", ore=ORE):
    """Valore per il prezzo attuale (ultima chiusura oraria): % sopra/sotto la media, oppure % del range."""
    if h is None or h.empty or len(h) < 24:
        return None
    f = h.iloc[-ore:]
    prezzo = float(h["Close"].iloc[-1])
    if modo == "range":
        basso, alto = float(f["Low"].min()), float(f["High"].max())
        return (prezzo - basso) / (alto - basso) * 100 if alto > basso else 50.0
    media = float(f["Close"].mean())
    return (prezzo / media - 1) * 100 if media else None


def scarto(valore, direzione, soglia, modo="media"):
    """Quanto manca per soddisfare il filtro (<= 0 = soddisfatto). None se manca il dato."""
    if valore is None:
        return None
    if modo == "range":
        return valore - soglia if direzione == "su" else (100 - soglia) - valore
    return valore + soglia if direzione == "su" else soglia - valore


def passa(valore, direzione, soglia, modo="media"):
    s = scarto(valore, direzione, soglia, modo)
    return s is not None and s <= 0


def _n(x, dec=1):
    return f"{x:.{dec}f}".replace(".", ",")


def testo_valore(valore, modo="media"):
    if valore is None:
        return "n/d"
    if modo == "range":
        return f"{_n(valore, 0)}% del range"
    return f"{_n(valore, 2).replace('-', '−')}% dalla media"


def testo_requisito(direzione, soglia, modo="media"):
    if modo == "range":
        return (f"prezzo nel {_n(soglia, 0)}% più basso del range a 3 giorni" if direzione == "su"
                else f"prezzo nel {_n(soglia, 0)}% più alto del range a 3 giorni")
    return f"≤ −{_n(soglia)}% dalla media" if direzione == "su" else f"≥ +{_n(soglia)}% dalla media"


def piu_vicina(valori, direzione, soglia, modo="media"):
    """(coppia, valore) tra quelle che NON passano, la piu' vicina a passare; None se nessuna."""
    candidate = [(scarto(v, direzione, soglia, modo), c, v) for c, v in valori.items() if v is not None]
    candidate = [x for x in candidate if x[0] > 0]
    if not candidate:
        return None
    s, c, v = min(candidate)
    return c, v
