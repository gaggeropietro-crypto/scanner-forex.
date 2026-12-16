"""Verifica sullo storico del segnale di ripartenza.
Per ogni segnale (sulla candela chiusa) si entra all'apertura della candela successiva e si guarda cosa
succede: obiettivo = +mult x ATR a favore, stop = mult x ATR contro, entro `orizzonte` candele.
Se nella stessa candela si toccano entrambi si conta la perdita (ipotesi prudente).
Si usano solo i giorni in cui il trend giornaliero (della sera prima) e' nella direzione voluta, come
succede nell'uso reale, e livelli giornalieri calcolati fino a ieri: nessuna informazione dal futuro."""
import numpy as np
import pandas as pd

import analisi as sc
import intraday as it

FASCE = [("Asia 00-07", 0, 7), ("Londra 07-13", 7, 13), ("Londra/NY 13-17", 13, 17),
         ("NY 17-21", 17, 21), ("Notte 21-24", 21, 24)]               # ore UTC
SERIE = [("casuale", "Casuale (ogni 8 candele)"),
         ("classico_2", "Classico · giallo o più"), ("classico_3", "Classico · solo verde"),
         ("avanzato_2", "Avanzato · giallo o più"), ("avanzato_3", "Avanzato · solo verde")]


def esito(ind, i, direzione, orizzonte, mult):
    """(esito, R) del segnale alla candela i: ingresso all'apertura della successiva. None se non valutabile."""
    n = len(ind["c"])
    if i + 1 + orizzonte > n:
        return None                                   # la finestra di osservazione uscirebbe dai dati
    a = float(ind["atr"][i])
    if not a > 0:
        return None
    su = direzione == "su"
    entra = float(ind["o"][i + 1]); passo = mult * a
    tp, sl = (entra + passo, entra - passo) if su else (entra - passo, entra + passo)
    for j in range(i + 1, i + 1 + orizzonte):
        hi, lo = ind["h"][j], ind["l"][j]
        sl_hit = lo <= sl if su else hi >= sl
        tp_hit = hi >= tp if su else lo <= tp
        if sl_hit:
            return ("perdita", -1.0)                  # anche se nella stessa candela si tocca l'obiettivo
        if tp_hit:
            return ("vittoria", 1.0)
    r = (float(ind["c"][i + orizzonte]) - entra) / passo * (1 if su else -1)
    return ("scaduto", float(np.clip(r, -1, 1)))


def verifica_coppia(df, d, direzione, tf="15m", orizzonte=24, mult=1.0, cooldown=8, modi=("classico", "avanzato")):
    """Eventi di una coppia: {serie: [(esito, R, ora_utc)]} e numero di giorni valutati."""
    ind = it.prepara(df)
    n = len(df)
    giorni = it._giorni(df.index)
    giorni_d = it._giorni(d.index)
    stato_d = sc.serie_stato(d["Close"]).to_numpy(dtype=object)
    voluto = "UP" if direzione == "su" else "DOWN"
    idx = pd.DatetimeIndex(df.index)
    ore = (idx.tz_convert("UTC") if idx.tz is not None else idx).hour.to_numpy()
    date_uniche = pd.DatetimeIndex(giorni.unique())
    pos = giorni_d.searchsorted(date_uniche, side="left") - 1          # ultima giornata daily precedente
    trend_ok = {dt: bool(p >= 0 and stato_d[p] == voluto) for dt, p in zip(date_uniche, pos)}
    ctx_cache = {}
    nomi = ["casuale"] + [f"{m}_{s}" for m in modi for s in (2, 3)]
    eventi = {nm: [] for nm in nomi}
    ultimo = {nm: -10 ** 9 for nm in nomi}
    prec = {m: 0 for m in modi}
    giorni_valutati = set()

    def registra(nome, i):
        e = esito(ind, i, direzione, orizzonte, mult)
        if e is not None:
            eventi[nome].append((e[0], e[1], int(ore[i])))
            ultimo[nome] = i

    for i in range(60, n - 1):
        data = giorni[i]
        if not trend_ok[data]:
            prec = {m: 0 for m in modi}
            continue
        giorni_valutati.add(data)
        if i - ultimo["casuale"] >= cooldown:
            registra("casuale", i)
        if data not in ctx_cache:
            ctx_cache[data] = it.contesto(d, prima_del=data)
        for m in modi:
            sig = it.valuta(ind, i, direzione, m, ctx_cache[data])
            lvl = sig["punti"] if sig else 0
            for soglia in (2, 3):
                nome = f"{m}_{soglia}"
                if lvl >= soglia and prec[m] < soglia and i - ultimo[nome] >= cooldown:
                    registra(nome, i)
            prec[m] = lvl
    return {"eventi": eventi, "giorni": len(giorni_valutati)}


def _statistiche(ev):
    n = len(ev)
    v = sum(1 for e in ev if e[0] == "vittoria"); p = sum(1 for e in ev if e[0] == "perdita")
    decisi = v + p
    succ = v / decisi if decisi else np.nan
    marg = 1.96 * np.sqrt(succ * (1 - succ) / decisi) if decisi else np.nan
    return {"n": n, "v": v, "p": p, "decisi": decisi, "succ": succ, "marg": marg,
            "r": float(np.mean([e[1] for e in ev])) if n else np.nan, "scaduti": (n - decisi) / n if n else np.nan}


def aggrega(risultati):
    """Tabella riassuntiva da una lista di risultati di `verifica_coppia`."""
    giorni = sum(r["giorni"] for r in risultati)
    righe = []
    for nome, etichetta in SERIE:
        ev = [e for r in risultati for e in r["eventi"].get(nome, [])]
        if nome != "casuale" and not any(nome in r["eventi"] for r in risultati):
            continue
        s = _statistiche(ev)
        righe.append({"Segnale": etichetta, "Eventi": s["n"], "Al giorno": s["n"] / giorni if giorni else np.nan,
                      "Successo %": s["succ"] * 100, "± %": s["marg"] * 100, "R medio": s["r"],
                      "Scaduti %": s["scaduti"] * 100 if s["n"] else np.nan, "_s": s})
    return pd.DataFrame(righe)


def giudizio(tabella, minimo=30):
    """Una frase per riga, confrontando il successo con quello casuale (z-test a due code, soglia ~95%)."""
    base = tabella.iloc[0]["_s"]
    out = []
    for _, r in tabella.iterrows():
        s = r["_s"]
        if r["Segnale"].startswith("Casuale"):
            out.append("riferimento")
        elif s["decisi"] < minimo:
            out.append(f"campione troppo piccolo (< {minimo} eventi): nessuna conclusione")
        else:
            p1, p2 = s["succ"], base["succ"]
            se = np.sqrt(p1 * (1 - p1) / s["decisi"] + p2 * (1 - p2) / max(base["decisi"], 1))
            z = (p1 - p2) / se if se > 0 else 0.0
            out.append("migliore del caso" if z > 1.96 else "peggiore del caso" if z < -1.96 else "indistinguibile dal caso")
    return out


def per_fascia(risultati, nome="avanzato_2"):
    """Successo del segnale per fascia oraria (UTC)."""
    righe = []
    for etichetta, a, b in FASCE:
        ev = [e for r in risultati for e in r["eventi"].get(nome, []) if a <= e[2] < b]
        s = _statistiche(ev)
        righe.append({"Fascia (UTC)": etichetta, "Eventi": s["n"], "Successo %": s["succ"] * 100, "R medio": s["r"]})
    return pd.DataFrame(righe)
