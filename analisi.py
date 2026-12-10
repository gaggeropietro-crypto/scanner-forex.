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
    if "Volume" not in df.columns:
        df["Volume"] = 0.0
    if "Open" not in df.columns:
        df["Open"] = df["Close"]
    df = df[["Open", "High", "Low", "Close", "Volume"]].dropna(subset=["High", "Low", "Close"])
    df["Open"] = df["Open"].fillna(df["Close"])
    df["Volume"] = df["Volume"].fillna(0.0)
    if inversa:
        df = pd.DataFrame({"Open": 1 / df["Open"], "High": 1 / df["Low"], "Low": 1 / df["High"],
                           "Close": 1 / df["Close"], "Volume": df["Volume"]})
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


# ---------------------------------------------------------------------------
# Durata: da quanto tempo una coppia soddisfa le condizioni (in candele orarie)
# ---------------------------------------------------------------------------
def serie_stato(close):
    """Serie con lo stato SMA ad ogni candela: UP / DOWN / MISTO / ND (dati insufficienti)."""
    s50 = close.rolling(50).mean()
    s100 = close.rolling(100).mean()
    s200 = close.rolling(200).mean()
    su = ((s50 > s100) & (s100 > s200)).to_numpy()
    giu = ((s200 > s100) & (s100 > s50)).to_numpy()
    arr = np.where(su, "UP", np.where(giu, "DOWN", "MISTO")).astype(object)
    arr[s200.isna().to_numpy()] = "ND"
    return pd.Series(arr, index=close.index)


def _giorno(idx):
    idx = pd.DatetimeIndex(idx)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def stato_daily_su_orario(d_stato, h_index):
    """Per ogni candela oraria, lo stato giornaliero del giorno corrispondente."""
    mappa = pd.Series(d_stato.to_numpy(dtype=object), index=_giorno(d_stato.index))
    mappa = mappa[~mappa.index.duplicated(keep="last")].sort_index()
    out = mappa.reindex(_giorno(h_index), method="ffill")
    return out.fillna("ND").to_numpy(dtype=object)


def durata(cond, valido):
    """(candele consecutive finali con cond vera, True se copre tutto lo storico disponibile)."""
    cond = np.asarray(cond, dtype=bool)[np.asarray(valido, dtype=bool)]
    n = 0
    for x in cond[::-1]:
        if not x:
            break
        n += 1
    return max(n, 1), bool(len(cond) and n == len(cond))


def testo_durata(n, cap):
    g, o = divmod(int(n), 24)
    testo = f"{g}g {o}h" if g else f"{o}h"
    return ("≥ " if cap else "") + testo


COL_N = "Da (candele H1)"


def _ordina(righe, extra):
    righe.sort(key=lambda r: (-r[COL_N], -abs(r[extra])))


# ---------------------------------------------------------------------------
# Analisi 1: daily vs orario in contrasto
# ---------------------------------------------------------------------------
def scan_trend(dati):
    """Daily rialzista/ribassista vs orario opposto, ordinati dalla coppia in questa
    situazione da piu' tempo. Ritorna (pullback, rimbalzi, errori)."""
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
            if not ((d[0] == "UP" and h[0] == "DOWN") or (d[0] == "DOWN" and h[0] == "UP")):
                continue
            h_st = serie_stato(h1["Close"]).to_numpy(dtype=object)
            d_al = stato_daily_su_orario(serie_stato(d1["Close"]), h1.index)
            n, cap = durata((d_al == d[0]) & (h_st == h[0]),
                            (d_al != "ND") & (h_st != "ND"))
            riga = {"Coppia": c,
                    "Da": testo_durata(n, cap),
                    COL_N: n,
                    "Chiusura H1": round(float(h1["Close"].iloc[-1]), 5),
                    "SMA50 H1": round(h[1], 5),
                    "SMA100 H1": round(h[2], 5),
                    "SMA200 H1": round(h[3], 5),
                    "Dist. 50-200 H1 %": round((h[1] / h[3] - 1) * 100, 2),
                    "Dist. 50-200 D1 %": round((d[1] / d[3] - 1) * 100, 2)}
            (pullback if d[0] == "UP" else rimbalzi).append(riga)
        except Exception:
            errori.append(c)
    _ordina(pullback, "Dist. 50-200 D1 %")
    _ordina(rimbalzi, "Dist. 50-200 D1 %")
    return pullback, rimbalzi, errori


# ---------------------------------------------------------------------------
# Analisi 2: trend daily + ADX e RSI orari
# ---------------------------------------------------------------------------
def scan_adx_rsi(dati, adx_min=25, rsi_periodo=14, adx_periodo=14,
                 rsi_bassa=40, rsi_alta=60, finestra=10):
    """Trend daily + ADX e RSI orari, ordinati dal segnale attivo da piu' tempo.
    Ritorna (lunghi, corti, errori)."""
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
                if not (recente.min() <= rsi_bassa and rsi_now > rsi_bassa):
                    continue
                riga["RSI min recente"] = round(float(recente.min()), 1)
                destino = lunghi
            else:
                if not (recente.max() >= rsi_alta and rsi_now < rsi_alta):
                    continue
                riga["RSI max recente"] = round(float(recente.max()), 1)
                destino = corti

            # durata: da quante candele orarie sono vere TUTTE le condizioni
            d_al = stato_daily_su_orario(serie_stato(d1["Close"]), h1.index)
            rv, av = r.to_numpy(), a.to_numpy()
            with np.errstate(invalid="ignore"):
                if d[0] == "UP":
                    cond = ((d_al == "UP") & (av >= adx_min)
                            & (r.rolling(finestra).min().to_numpy() <= rsi_bassa) & (rv > rsi_bassa))
                else:
                    cond = ((d_al == "DOWN") & (av >= adx_min)
                            & (r.rolling(finestra).max().to_numpy() >= rsi_alta) & (rv < rsi_alta))
            n, cap = durata(cond, (d_al != "ND") & ~np.isnan(rv) & ~np.isnan(av))
            riga = {"Coppia": riga.pop("Coppia"), "Da": testo_durata(n, cap), COL_N: n, **riga}
            destino.append(riga)
        except Exception:
            errori.append(c)
    _ordina(lunghi, "ADX H1")
    _ordina(corti, "ADX H1")
    return lunghi, corti, errori


# ---------------------------------------------------------------------------
# Analisi 3: volumi orari
# ---------------------------------------------------------------------------
def attivita(df):
    """'Volume' per candela. Se Yahoo non fornisce volumi (sempre il caso nel forex spot)
    usa come stima il range High-Low della candela."""
    if "Volume" in df.columns and float(df["Volume"].fillna(0).sum()) > 0:
        return df["Volume"].astype(float), "Volume"
    return (df["High"] - df["Low"]).astype(float), "Range H-L (stima)"


def scan_volumi(dati, fin_recente=24, fin_riferimento=120, calo_min_pct=20, aumento_min_pct=20):
    """Daily UP -> volumi orari in calo; daily DOWN -> volumi orari in aumento.
    Confronta la media delle ultime `fin_recente` candele con quella delle `fin_riferimento`
    candele precedenti. Ritorna (daily_up_volumi_minori, daily_down_volumi_crescenti,
    errori, stima_usata)."""
    su, giu, errori = [], [], []
    stima = False
    soglia_calo = 1 - calo_min_pct / 100
    soglia_aum = 1 + aumento_min_pct / 100
    for c, v in dati.items():
        try:
            d1, h1 = v["d"], v["h"]
            d = stato_sma(d1["Close"]) if not d1.empty else None
            if d is None:
                errori.append(c)
                continue
            if d[0] == "MISTO":
                continue
            if len(h1) < fin_recente + fin_riferimento + 5:
                errori.append(c)
                continue
            att, fonte = attivita(h1)
            if fonte != "Volume":
                stima = True
            rec = att.rolling(fin_recente).mean()
            rif = att.rolling(fin_riferimento).mean().shift(fin_recente)
            R = (rec / rif.replace(0, np.nan)).to_numpy()
            if np.isnan(R[-1]):
                errori.append(c)
                continue
            if d[0] == "UP" and R[-1] <= soglia_calo:
                destino = su
            elif d[0] == "DOWN" and R[-1] >= soglia_aum:
                destino = giu
            else:
                continue
            d_al = stato_daily_su_orario(serie_stato(d1["Close"]), h1.index)
            with np.errstate(invalid="ignore"):
                cond = ((d_al == "UP") & (R <= soglia_calo)) if d[0] == "UP" \
                    else ((d_al == "DOWN") & (R >= soglia_aum))
            n, cap = durata(cond, (d_al != "ND") & ~np.isnan(R))
            destino.append({"Coppia": c,
                            "Da": testo_durata(n, cap),
                            COL_N: n,
                            "Chiusura H1": round(float(h1["Close"].iloc[-1]), 5),
                            "Var. volumi %": round((float(R[-1]) - 1) * 100, 1),
                            "Fonte": fonte,
                            "Dist. 50-200 D1 %": round((d[1] / d[3] - 1) * 100, 2)})
        except Exception:
            errori.append(c)
    _ordina(su, "Var. volumi %")
    _ordina(giu, "Var. volumi %")
    return su, giu, errori, stima


# ---------------------------------------------------------------------------
# Analisi 4: coppie presenti sia in ADX+RSI sia nei Volumi
# ---------------------------------------------------------------------------
def scan_incrocio(adx_righe, vol_righe):
    """Coppie presenti in entrambe le liste (passare lunghi+volumi 'daily UP' oppure
    corti+volumi 'daily DOWN'). Il tempo e' quello in cui valgono entrambe le condizioni
    (il minimo delle due durate); ordinate dalla piu' longeva."""
    vol = {r["Coppia"]: r for r in vol_righe}
    out = []
    for a in adx_righe:
        v = vol.get(a["Coppia"])
        if v is None:
            continue
        na, nv = a[COL_N], v[COL_N]
        capa, capv = a["Da"].startswith("≥"), v["Da"].startswith("≥")
        cap = capa if na < nv else capv if nv < na else (capa or capv)
        n = min(na, nv)
        out.append({"Coppia": a["Coppia"],
                    "Da": testo_durata(n, cap),
                    COL_N: n,
                    "Chiusura H1": a["Chiusura H1"],
                    "RSI H1": a["RSI H1"],
                    "ADX H1": a["ADX H1"],
                    "Var. volumi %": v["Var. volumi %"],
                    "Fonte volumi": v["Fonte"],
                    "Dist. 50-200 D1 %": a["Dist. 50-200 D1 %"],
                    "Da (ADX+RSI)": a["Da"],
                    "Da (volumi)": v["Da"]})
    out.sort(key=lambda r: (-r[COL_N], -r["ADX H1"]))
    return out
