"""Segnale di ripartenza a breve termine (sotto l'ora), nella direzione del trend giornaliero."""
import numpy as np
import pandas as pd

import analisi as sc

# time frame disponibili su Yahoo e quanto storico scaricare (limiti: 1m max 7 giorni, gli altri 60)
PERIODI = {"1m": "5d", "5m": "10d", "15m": "30d", "30m": "60d"}
ETICHETTE = {"1m": "1 minuto", "5m": "5 minuti", "15m": "15 minuti", "30m": "30 minuti"}
CANDELE_GRAFICO = {"1m": 120, "5m": 120, "15m": 96, "30m": 96}
SEMAFORO = {0: ("⚪", "nessun segnale"), 1: ("🟠", "segnale debole"),
            2: ("🟡", "ripartenza in formazione"), 3: ("🟢", "ripartenza in corso")}


def scarica_intraday(coppia, tf):
    """Candele (Open, High, Low, Close) al time frame richiesto; DataFrame vuoto se non disponibili."""
    try:
        return sc.scarica(coppia, PERIODI[tf], tf)
    except Exception:
        return pd.DataFrame()


def macd_hist(close, veloce=12, lenta=26, segnale=9):
    macd = close.ewm(span=veloce, adjust=False).mean() - close.ewm(span=lenta, adjust=False).mean()
    return macd - macd.ewm(span=segnale, adjust=False).mean()


def segnale_ripartenza(df, direzione, rsi_soglia=30, finestra_rsi=12, barre_rottura=8):
    """direzione 'su' (trend giornaliero rialzista: si cerca la ripartenza al rialzo) o 'giu'.
    Tre condizioni: 1) RSI(14) rientrato dalla zona estrema; 2) istogramma MACD in inversione
    nella direzione del trend; 3) chiusura oltre il massimo (minimo) delle ultime `barre_rottura` candele.
    Ritorna {condizioni: [(nome, soddisfatta, dettaglio)], punti, totale} oppure None se i dati non bastano."""
    if df is None or df.empty or len(df) < 60:
        return None
    close = df["Close"]
    su = direzione == "su"
    r = sc.rsi(close, 14)
    ora = float(r.iloc[-1])
    if su:
        estremo = float(r.iloc[-finestra_rsi:].min())
        c1 = estremo <= rsi_soglia and ora > rsi_soglia
        d1 = f"RSI {ora:.0f}; minimo recente {estremo:.0f} (soglia ipervenduto {rsi_soglia})"
    else:
        soglia = 100 - rsi_soglia
        estremo = float(r.iloc[-finestra_rsi:].max())
        c1 = estremo >= soglia and ora < soglia
        d1 = f"RSI {ora:.0f}; massimo recente {estremo:.0f} (soglia ipercomprato {soglia})"
    h = macd_hist(close)
    h1, h2, h3 = float(h.iloc[-1]), float(h.iloc[-2]), float(h.iloc[-3])
    c2 = (h1 > h2 > h3) if su else (h1 < h2 < h3)
    d2 = f"istogramma {h3:.5f} → {h2:.5f} → {h1:.5f}"
    precedenti = df.iloc[-1 - barre_rottura:-1]
    ultimo = float(close.iloc[-1])
    if su:
        livello = float(precedenti["High"].max())
        c3 = ultimo > livello
        d3 = f"chiusura {ultimo:.5f} contro massimo delle ultime {barre_rottura} candele {livello:.5f}"
    else:
        livello = float(precedenti["Low"].min())
        c3 = ultimo < livello
        d3 = f"chiusura {ultimo:.5f} contro minimo delle ultime {barre_rottura} candele {livello:.5f}"
    condizioni = [("RSI rientrato dalla zona estrema", bool(c1), d1),
                  ("MACD in inversione", bool(c2), d2),
                  (f"Rottura dell'ultimo {'massimo' if su else 'minimo'}", bool(c3), d3)]
    return {"condizioni": condizioni, "punti": sum(c[1] for c in condizioni), "totale": 3}


def riassunto(ist, tf, rialzista):
    verso = "al rialzo" if rialzista else "al ribasso"
    if ist is None:
        return f"⚡ {tf}: dati non disponibili"
    emoji, testo = SEMAFORO[ist["punti"]]
    return f"⚡ {tf} {emoji} {ist['punti']}/{ist['totale']} · {testo} {verso}"


def tabella_condizioni(ist):
    return pd.DataFrame([{"Condizione": n, "Soddisfatta": "✅" if ok else "❌", "Dettaglio": d}
                         for n, ok, d in ist["condizioni"]])


def serie_rsi(df, n):
    """Ultime n candele di RSI(14), con indice senza fuso orario (per il grafico)."""
    r = sc.rsi(df["Close"], 14).iloc[-n:].to_frame("RSI")
    idx = pd.DatetimeIndex(r.index)
    r.index = idx.tz_localize(None) if idx.tz is not None else idx
    return r
