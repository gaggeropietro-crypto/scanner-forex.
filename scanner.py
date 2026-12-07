"""Logica degli scanner (nessuna dipendenza da Streamlit)."""
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd
import yfinance as yf

COPPIE = """EURCHF USDJPY USDCAD GBPUSD AUDCAD AUDJPY EURNZD GBPCAD GBPCHF GBPNZD
EURZAR EURSEK CHFDKK DKKJPY EURDKK EURHKD EURMXN EURNOK EURPLN EURSGD EURTRY
GBPNOK NOKJPY NOKSEK USDCZK USDDKK USDHKD USDMXN USDNOK USDTRY GBPAUD CADCHF
USDCHF CHFNOK CHFSEK NZDUSD NZDJPY NZDCHF EURHUF GBPJPY USDGBP GBPSEK EURUSD
AUDUSD EURJPY CADJPY CHFJPY EURAUD EURCAD EURCZK RUBCHF PLNCHF USDSEK""".split()
COPPIE = list(dict.fromkeys(COPPIE))
ESCLUSE = {"USDHKD", "EURHKD"}  # valute ancorate: segnale poco significativo
DA_ANALIZZARE = [c for c in COPPIE if c not in ESCLUSE]


def scarica(coppia, periodo, intervallo):
    """Scarica High/Low/Close. USDGBP viene ricavata invertendo GBPUSD."""
    inversa = coppia == "USDGBP"
    simbolo = "GBPUSD=X" if inversa else f"{coppia}=X"
    df = yf.download(simbolo, period=periodo, interval=intervallo,
                     progress=False, auto_adjust=False)
    if df.empty:
        return pd.DataFrame()
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df[["High", "Low", "Close"]].dropna()
    if inversa:
        df = pd.DataFrame({"High": 1 / df["Low"], "Low": 1 / df["High"],
                           "Close": 1 / df["Close"]})
    return df


def _scarica_sicuro(coppia, periodo, intervallo):
    try:
        return scarica(coppia, periodo, intervallo)
    except Exception:
        return pd.DataFrame()


def _coppia(c):
    return c, _scarica_sicuro(c, "2y", "1d"), _scarica_sicuro(c, "60d", "1h")


def scarica_tutto(coppie=DA_ANALIZZARE, workers=5):
    """Scarica daily (2 anni) e orario (60 giorni) per tutte le coppie, in parallelo.
    I download falliti (es. 'database is locked') vengono ripetuti uno alla volta."""
    with ThreadPoolExecutor(max_workers=workers) as ex:
        risultati = list(ex.map(_coppia, coppie))
    dati = {c: {"d": d, "h": h} for c, d, h in risultati}
    for c in coppie:
        if dati[c]["d"].empty:
            dati[c]["d"] = _scarica_sicuro(c, "2y", "1d")
        if dati[c]["h"].empty:
            dati[c]["h"] = _scarica_sicuro(c, "60d", "1h")
    return dati


def stato_sma(close):
    """(stato, sma50, sma100, sma200) con stato UP / DOWN / MISTO, oppure None."""
    if len(close) < 200:
        return None
    s50 = float(close.rolling(50).mean().iloc[-1])
    s100 = float(close.rolling(100).mean().iloc[-1])
    s200 = float(close.rolling(200).mean().iloc[-1])
    if s50 > s100 > s200:
        return "UP", s50, s100, s200
    if s200 > s100 > s50:
        return "DOWN", s50, s100, s200
    return "MISTO", s50, s100, s200


def rsi(close, n=14):
    delta = close.diff()
    guadagni = delta.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    perdite = (-delta.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    rs = guadagni / perdite.replace(0, np.nan)
    return 100 - 100 / (1 + rs)


def adx(df, n=14):
    h, l, c = df["High"], df["Low"], df["Close"]
    su, giu = h.diff(), -l.diff()
    plus_dm = np.where((su > giu) & (su > 0), su, 0.0)
    minus_dm = np.where((giu > su) & (giu > 0), giu, 0.0)
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    atr = tr.ewm(alpha=1 / n, adjust=False).mean()
    plus_di = 100 * pd.Series(plus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr
    minus_di = 100 * pd.Series(minus_dm, index=df.index).ewm(alpha=1 / n, adjust=False).mean() / atr
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.ewm(alpha=1 / n, adjust=False).mean()


def scan_trend(dati):
    """Daily rialzista/ribassista vs orario opposto. Ritorna (pullback, rimbalzi, errori)."""
    pullback, rimbalzi, errori = [], [], []
    for c, v in dati.items():
        try:
            d1, h1 = v["d"], v["h"]
            d = stato_sma(d1["Close"]) if not d1.empty else None
            if d is None:
                errori.append(c)
                continue
            if d[0] == "MISTO":
                continue
            h = stato_sma(h1["Close"]) if not h1.empty else None
            if h is None:
                errori.append(c)
                continue
            riga = {"Coppia": c,
                    "Chiusura H1": round(float(h1["Close"].iloc[-1]), 5),
                    "SMA50 H1": round(h[1], 5),
                    "SMA100 H1": round(h[2], 5),
                    "SMA200 H1": round(h[3], 5),
                    "Dist. 50-200 H1 %": round((h[1] / h[3] - 1) * 100, 2),
                    "Dist. 50-200 D1 %": round((d[1] / d[3] - 1) * 100, 2)}
            if d[0] == "UP" and h[0] == "DOWN":
                pullback.append(riga)
            elif d[0] == "DOWN" and h[0] == "UP":
                rimbalzi.append(riga)
        except Exception:
            errori.append(c)
    return pullback, rimbalzi, errori


def scan_adx_rsi(dati, adx_min=25, rsi_periodo=14, adx_periodo=14,
                 rsi_bassa=40, rsi_alta=60, finestra=10):
    """Trend daily + ADX e RSI orari. Ritorna (lunghi, corti, errori)."""
    lunghi, corti, errori = [], [], []
    for c, v in dati.items():
        try:
            d1, h1 = v["d"], v["h"]
            d = stato_sma(d1["Close"]) if not d1.empty else None
            if d is None:
                errori.append(c)
                continue
            if d[0] == "MISTO":
                continue
            if len(h1) < 100:
                errori.append(c)
                continue
            r = rsi(h1["Close"], rsi_periodo)
            a = adx(h1, adx_periodo)
            rsi_now, adx_now = float(r.iloc[-1]), float(a.iloc[-1])
            if adx_now < adx_min:
                continue
            recente = r.iloc[-finestra:]
            riga = {"Coppia": c,
                    "Chiusura H1": round(float(h1["Close"].iloc[-1]), 5),
                    "RSI H1": round(rsi_now, 1),
                    "ADX H1": round(adx_now, 1),
                    "Dist. 50-200 D1 %": round((d[1] / d[3] - 1) * 100, 2)}
            if d[0] == "UP":
                if recente.min() <= rsi_bassa and rsi_now > rsi_bassa:
                    riga["RSI min recente"] = round(float(recente.min()), 1)
                    lunghi.append(riga)
            else:
                if recente.max() >= rsi_alta and rsi_now < rsi_alta:
                    riga["RSI max recente"] = round(float(recente.max()), 1)
                    corti.append(riga)
        except Exception:
            errori.append(c)
    return lunghi, corti, errori
