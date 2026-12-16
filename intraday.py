"""Segnale di ripartenza a breve termine (sotto l'ora), nella direzione del trend giornaliero.
Due modi: "classico" (RSI, MACD, rottura) e "avanzato" (livello chiave, divergenza RSI, rottura di
struttura, candela di conferma, MACD). La stessa funzione `valuta` serve per il segnale dal vivo e per la
verifica sullo storico, cosi' i due coincidono."""
import numpy as np
import pandas as pd

import analisi as sc
import livelli as lv

# time frame disponibili su Yahoo e quanto storico scaricare (limiti: 1m max 7 giorni, gli altri 60)
PERIODI = {"1m": "5d", "5m": "10d", "15m": "30d", "30m": "60d"}
STORICO = {"1m": "7d", "5m": "60d", "15m": "60d", "30m": "60d"}      # per la verifica sullo storico
ETICHETTE = {"1m": "1 minuto", "5m": "5 minuti", "15m": "15 minuti", "30m": "30 minuti"}
MINUTI = {"1m": 1, "5m": 5, "15m": 15, "30m": 30}
CANDELE_GRAFICO = {"1m": 120, "5m": 120, "15m": 96, "30m": 96}
SEMAFORO = {0: ("⚪", "nessun segnale"), 1: ("🟠", "segnale debole"),
            2: ("🟡", "ripartenza in formazione"), 3: ("🟢", "ripartenza in corso")}
MODI = {"avanzato": "Avanzato (livello, divergenza, struttura)", "classico": "Classico (RSI, MACD, rottura)"}
PARAMETRI = dict(rsi_soglia=30, finestra_rsi=12, barre_rottura=8,          # modo classico
                 finestra_estremo=16, vicinanza_atr=0.3, finestra_div_recente=12, finestra_div_prima=28,
                 delta_rsi=2.0, barre_struttura=5, soglia_giallo=3, soglia_verde=4)   # modo avanzato
SIGLE = [("RSI rientrato", "RSI"), ("MACD", "MACD"), ("Rottura dell'ultimo", "rottura"),
         ("Prezzo su un livello", "livello"), ("Divergenza", "diverg."), ("Rottura di struttura", "struttura"),
         ("Candela", "candela")]


def sigla(nome):
    return next((s for p, s in SIGLE if nome.startswith(p)), nome.split()[0])


def scarica_intraday(coppia, tf, storico=False):
    """Candele (Open, High, Low, Close) al time frame richiesto; DataFrame vuoto se non disponibili."""
    try:
        return sc.scarica(coppia, (STORICO if storico else PERIODI)[tf], tf)
    except Exception:
        return pd.DataFrame()


def macd_hist(close, veloce=12, lenta=26, segnale=9):
    macd = close.ewm(span=veloce, adjust=False).mean() - close.ewm(span=lenta, adjust=False).mean()
    return macd - macd.ewm(span=segnale, adjust=False).mean()


def atr_serie(h, l, c, n=14):
    h, l, c = (np.asarray(x, dtype=float) for x in (h, l, c))
    prec = np.r_[c[0], c[:-1]]
    tr = np.maximum(h - l, np.maximum(np.abs(h - prec), np.abs(l - prec)))
    return pd.Series(tr).ewm(alpha=1 / n, adjust=False).mean().to_numpy()


def _giorni(indice):
    idx = pd.DatetimeIndex(indice)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    return idx.normalize()


def solo_chiuse(df, tf, ora=None):
    """Toglie l'ultima candela se e' ancora in corso (cosi' il segnale non oscilla)."""
    if df is None or df.empty:
        return df
    ora = pd.Timestamp.now(tz="UTC") if ora is None else pd.Timestamp(ora)
    ultimo = df.index[-1]
    ora = ora.tz_convert(ultimo.tzinfo) if (ultimo.tzinfo is not None and ora.tzinfo is not None) else (
        ora.tz_localize(None) if ora.tzinfo is not None and ultimo.tzinfo is None else ora)
    return df.iloc[:-1] if ultimo + pd.Timedelta(minutes=MINUTI[tf]) > ora else df


def prepara(df):
    c = df["Close"]
    return {"o": df["Open"].to_numpy(float), "h": df["High"].to_numpy(float), "l": df["Low"].to_numpy(float),
            "c": c.to_numpy(float), "rsi": sc.rsi(c, 14).to_numpy(float), "hist": macd_hist(c).to_numpy(float),
            "atr": atr_serie(df["High"], df["Low"], c), "idx": df.index}


def contesto(d, prima_del=None):
    """Livelli chiave (SMA 50/100/200 giornaliere e supporti/resistenze) e ATR giornaliero, calcolati usando
    SOLO i giorni precedenti a `prima_del` (di base: oggi), cosi' non c'e' mai un'informazione dal futuro."""
    if d is None or d.empty:
        return None
    giorni = _giorni(d.index)
    limite = (pd.Timestamp.now(tz="Europe/London").tz_localize(None).normalize() if prima_del is None
              else pd.Timestamp(prima_del).tz_localize(None).normalize() if pd.Timestamp(prima_del).tzinfo
              else pd.Timestamp(prima_del).normalize())
    dd = d[giorni < limite]
    if len(dd) < 220:
        return None
    prezzo = float(dd["Close"].iloc[-1])
    atr_d = float(atr_serie(dd["High"], dd["Low"], dd["Close"])[-1])
    livelli = [(float(dd["Close"].rolling(n).mean().iloc[-1]), f"SMA{n} giornaliera") for n in (50, 100, 200)]
    livelli += [(x["livello"], f"{x['tipo'].lower()} {x['tf']}")
                for x in lv.livelli_sr(dd, prezzo, per_lato_d=4, per_lato_m=2)]
    return {"livelli": livelli, "atr_d": atr_d, "prezzo": prezzo}


# ------------------------------------------------------------------ condizioni
def _estremo(ind, i, su, fin):
    inizio = max(0, i - fin + 1)
    if su:
        k = inizio + int(np.argmin(ind["l"][inizio:i + 1])); return k, float(ind["l"][k])
    k = inizio + int(np.argmax(ind["h"][inizio:i + 1])); return k, float(ind["h"][k])


def _c_rsi(ind, i, su, p):
    r = ind["rsi"]; ora = float(r[i]); finestra = r[i - p["finestra_rsi"] + 1:i + 1]
    if su:
        estremo = float(finestra.min()); ok = estremo <= p["rsi_soglia"] and ora > p["rsi_soglia"]
        d = f"RSI {ora:.0f}; minimo recente {estremo:.0f} (soglia ipervenduto {p['rsi_soglia']})"
    else:
        soglia = 100 - p["rsi_soglia"]
        estremo = float(finestra.max()); ok = estremo >= soglia and ora < soglia
        d = f"RSI {ora:.0f}; massimo recente {estremo:.0f} (soglia ipercomprato {soglia})"
    return ("RSI rientrato dalla zona estrema", bool(ok), d)


def _c_macd(ind, i, su):
    h = ind["hist"]; h1, h2, h3 = float(h[i]), float(h[i - 1]), float(h[i - 2])
    ok = (h1 > h2 > h3) if su else (h1 < h2 < h3)
    return ("MACD in inversione", bool(ok), f"istogramma {h3:.5f} → {h2:.5f} → {h1:.5f}")


def _c_rottura(ind, i, su, p):
    b = p["barre_rottura"]; ultimo = float(ind["c"][i])
    if su:
        liv = float(ind["h"][i - b:i].max()); ok = ultimo > liv
        d = f"chiusura {ultimo:.5f} contro massimo delle ultime {b} candele {liv:.5f}"
    else:
        liv = float(ind["l"][i - b:i].min()); ok = ultimo < liv
        d = f"chiusura {ultimo:.5f} contro minimo delle ultime {b} candele {liv:.5f}"
    return (f"Rottura dell'ultimo {'massimo' if su else 'minimo'}", bool(ok), d)


def _c_livello(ind, i, su, ctx, p):
    nome = "Prezzo su un livello chiave"
    if not ctx or not ctx.get("atr_d") or not ctx["atr_d"] > 0:
        return (nome, False, "livelli giornalieri non disponibili")
    _, estremo = _estremo(ind, i, su, p["finestra_estremo"])
    L, etichetta = min(ctx["livelli"], key=lambda x: abs(x[0] - estremo))
    dist = abs(L - estremo) / ctx["atr_d"]
    ok = dist <= p["vicinanza_atr"]
    return (nome, bool(ok), f"{'minimo' if su else 'massimo'} recente {estremo:.5f} a {dist:.2f} ATR giornalieri da {etichetta} {L:.5f}")


def _c_divergenza(ind, i, su, p):
    nome = "Divergenza dell'RSI"
    a, b = p["finestra_div_recente"], p["finestra_div_prima"]
    if i < a + b:
        return (nome, False, "storico insufficiente")
    r = ind["rsi"]
    serie = ind["l"] if su else ind["h"]
    f = np.argmin if su else np.argmax
    i2 = (i - a + 1) + int(f(serie[i - a + 1:i + 1]))
    i1 = (i - a - b + 1) + int(f(serie[i - a - b + 1:i - a + 1]))
    if su:
        ok = serie[i2] < serie[i1] and r[i2] > r[i1] + p["delta_rsi"]
        d = f"minimo {serie[i2]:.5f} sotto {serie[i1]:.5f} ma RSI {r[i2]:.0f} sopra {r[i1]:.0f}"
    else:
        ok = serie[i2] > serie[i1] and r[i2] < r[i1] - p["delta_rsi"]
        d = f"massimo {serie[i2]:.5f} sopra {serie[i1]:.5f} ma RSI {r[i2]:.0f} sotto {r[i1]:.0f}"
    return (nome, bool(ok), d)


def _c_struttura(ind, i, su, p):
    nome = "Rottura di struttura"
    k, _ = _estremo(ind, i, su, p["finestra_estremo"]); b = p["barre_struttura"]
    if k < b or k >= i:
        return (nome, False, "nessuna rottura possibile (estremo troppo vicino o troppo lontano)")
    ultimo = float(ind["c"][i])
    if su:
        ref = float(ind["h"][k - b:k].max()); ok = ultimo > ref
        d = f"chiusura {ultimo:.5f} oltre il massimo {ref:.5f} che precedeva il minimo"
    else:
        ref = float(ind["l"][k - b:k].min()); ok = ultimo < ref
        d = f"chiusura {ultimo:.5f} sotto il minimo {ref:.5f} che precedeva il massimo"
    return (nome, bool(ok), d)


def _pattern(ind, j, su):
    o, h, l, c = (float(ind[x][j]) for x in ("o", "h", "l", "c")); rng = h - l
    if rng <= 0 or j < 1:
        return None
    po, pc = float(ind["o"][j - 1]), float(ind["c"][j - 1])
    if su:
        if c > o and pc < po and c >= po and o <= pc:
            return "engulfing rialzista"
        if (min(o, c) - l) >= 0.55 * rng and c >= l + 0.6 * rng:
            return "hammer"
    else:
        if c < o and pc > po and c <= po and o >= pc:
            return "engulfing ribassista"
        if (h - max(o, c)) >= 0.55 * rng and c <= h - 0.6 * rng:
            return "shooting star"
    return None


def _c_candela(ind, i, su, p):
    nome = "Candela di conferma"
    k, _ = _estremo(ind, i, su, p["finestra_estremo"])
    for j in (i, i - 1, i - 2):
        nome_p = _pattern(ind, j, su)
        if nome_p and abs(j - k) <= 2:
            return (nome, True, f"{nome_p} {i - j} candele fa, vicino all'estremo")
    return (nome, False, "nessun hammer/engulfing (o shooting star) vicino all'estremo")


def valuta(ind, i, direzione, modo="avanzato", ctx=None, par=None):
    """Segnale alla candela chiusa di indice i. Ritorna {condizioni, punti (semaforo 0-3), n_ok, totale, modo}
    oppure None se lo storico non basta."""
    p = dict(PARAMETRI, **(par or {}))
    if i < 60:
        return None
    su = direzione == "su"
    if modo == "classico":
        cond = [_c_rsi(ind, i, su, p), _c_macd(ind, i, su), _c_rottura(ind, i, su, p)]
        n_ok = sum(c[1] for c in cond)
        return {"condizioni": cond, "punti": n_ok, "n_ok": n_ok, "totale": 3, "modo": modo}
    cond = [_c_livello(ind, i, su, ctx, p), _c_divergenza(ind, i, su, p), _c_struttura(ind, i, su, p),
            _c_candela(ind, i, su, p), _c_macd(ind, i, su)]
    n_ok = sum(c[1] for c in cond)
    if n_ok >= p["soglia_verde"] and cond[0][1]:
        punti = 3                 # verde: almeno 4 condizioni su 5, e il prezzo deve essere su un livello chiave
    elif n_ok >= p["soglia_giallo"]:
        punti = 2
    elif n_ok >= 2:
        punti = 1
    else:
        punti = 0
    return {"condizioni": cond, "punti": punti, "n_ok": n_ok, "totale": 5, "modo": modo}


def segnale(df, direzione, modo="avanzato", ctx=None, tf="15m", ora=None, chiuse=True):
    """Segnale di ripartenza sulle candele (di base solo quelle chiuse)."""
    if df is None or df.empty:
        return None
    if chiuse:
        df = solo_chiuse(df, tf, ora)
    if len(df) < 61:
        return None
    return valuta(prepara(df), len(df) - 1, direzione, modo, ctx)


def segnale_ripartenza(df, direzione, rsi_soglia=30, finestra_rsi=12, barre_rottura=8):
    """Segnale classico sull'ultima candela del DataFrame (compatibile con la versione precedente)."""
    if df is None or df.empty or len(df) < 60:
        return None
    return valuta(prepara(df), len(df) - 1, direzione, "classico",
                  par=dict(rsi_soglia=rsi_soglia, finestra_rsi=finestra_rsi, barre_rottura=barre_rottura))


def riassunto(ist, tf, rialzista):
    verso = "al rialzo" if rialzista else "al ribasso"
    if ist is None:
        return f"⚡ {tf}: dati non disponibili"
    emoji, testo = SEMAFORO[ist["punti"]]
    return f"⚡ {tf} {emoji} {ist.get('n_ok', ist['punti'])}/{ist['totale']} · {testo} {verso}"


def tabella_condizioni(ist):
    return pd.DataFrame([{"Condizione": n, "Soddisfatta": "✅" if ok else "❌", "Dettaglio": d}
                         for n, ok, d in ist["condizioni"]])


def serie_rsi(df, n):
    """Ultime n candele di RSI(14), con indice senza fuso orario (per il grafico)."""
    r = sc.rsi(df["Close"], 14).iloc[-n:].to_frame("RSI")
    idx = pd.DatetimeIndex(r.index)
    r.index = idx.tz_localize(None) if idx.tz is not None else idx
    return r
