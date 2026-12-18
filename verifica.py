"""Verifica sullo storico del segnale di ripartenza.
Per ogni segnale (sulla candela chiusa) si entra all'apertura della candela successiva e si guarda cosa
succede: obiettivo = +mult x ATR a favore, stop = mult x ATR contro, entro `orizzonte` candele.
Se nella stessa candela si toccano entrambi si conta la perdita (ipotesi prudente).
Si usano solo i giorni in cui il trend giornaliero (della sera prima) e' nella direzione voluta, come
succede nell'uso reale, e livelli giornalieri calcolati fino a ieri: nessuna informazione dal futuro."""
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pandas as pd

import analisi as sc
import intraday as it

_LOCK = threading.Lock()
_STORICO = {}        # (coppia, tf) -> (istante, DataFrame) : storico scaricato, valido TTL secondi
_RISULTATI = {}      # (coppia, direzione, tf, mult, orizzonte) -> (istante, risultato)
TTL = 3600
MAX_COPPIE = 15      # coppie al massimo nella verifica automatica (oltre, le prime in ordine alfabetico)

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
        righe.append({"_k": nome, "Segnale": etichetta, "Eventi": s["n"], "Al giorno": s["n"] / giorni if giorni else np.nan,
                      "Successo %": s["succ"] * 100, "± %": s["marg"] * 100, "R medio": s["r"],
                      "Scaduti %": s["scaduti"] * 100 if s["n"] else np.nan, "_s": s})
    return pd.DataFrame(righe)


def confronto(s, base, minimo=30):
    """'piccolo' (meno di `minimo` casi decisi), 'meglio', 'peggio' o 'uguale' rispetto al caso (z-test, ~95%)."""
    if not s or s["decisi"] < minimo or s["succ"] is None or np.isnan(s["succ"]):
        return "piccolo"
    p1, p2 = s["succ"], base["succ"]
    se = np.sqrt(p1 * (1 - p1) / s["decisi"] + p2 * (1 - p2) / max(base["decisi"], 1))
    z = (p1 - p2) / se if se > 0 else 0.0
    return "meglio" if z > 1.96 else "peggio" if z < -1.96 else "uguale"


PAROLE = {"piccolo": "campione troppo piccolo", "meglio": "migliore del caso",
          "peggio": "peggiore del caso", "uguale": "indistinguibile dal caso"}
EMOJI = {"piccolo": "⚪", "meglio": "✅", "peggio": "❌", "uguale": "⚠️"}


def giudizio(tabella, minimo=30):
    """Una frase per riga, confrontando il successo con quello casuale."""
    base = tabella.iloc[0]["_s"]
    out = []
    for _, r in tabella.iterrows():
        if r["Segnale"].startswith("Casuale"):
            out.append("riferimento")
        else:
            c = confronto(r["_s"], base, minimo)
            out.append(f"campione troppo piccolo (< {minimo} eventi): nessuna conclusione" if c == "piccolo" else PAROLE[c])
    return out


def sintesi(tabella, risultati):
    """Riassunto serializzabile (JSON) della verifica: serve per la riga di affidabilita' e per gli avvisi."""
    def num(x):
        return None if x is None or (isinstance(x, float) and np.isnan(x)) else float(x)
    serie = {r["_k"]: {"n": int(r["_s"]["n"]), "decisi": int(r["_s"]["decisi"]),
                       "succ": num(r["_s"]["succ"]), "marg": num(r["_s"]["marg"])} for _, r in tabella.iterrows()}
    return {"coppie": len(risultati), "serie": serie}


def riga_affidabilita(sint, modo, punti, minimo=30):
    """Una riga leggibile: quanto ha funzionato storicamente il segnale al livello del semaforo attuale."""
    if not sint or "casuale" not in sint.get("serie", {}):
        return "📊 Storico del segnale non disponibile al momento."
    serie = sint["serie"]; base = serie["casuale"]
    candidati = ([(f"{modo}_3", "verde")] if punti >= 3 else []) + [(f"{modo}_2", "giallo o più")]
    scelto = next(((serie[k], nome) for k, nome in candidati if k in serie and serie[k]["decisi"] >= minimo), None)
    if scelto is None:
        k, nome = candidati[-1]
        scelto = (serie.get(k), nome)
    s, nome = scelto
    if not s or s["succ"] is None:
        return f"📊 Storico: nessun segnale {nome} negli ultimi 60 giorni ({sint['coppie']} coppie)."
    quando = nome if punti >= 2 else f"{nome} (ora nessun segnale)"
    verdetto = confronto(s, base, minimo)
    marg = f" (±{s['marg'] * 100:.0f})" if s["marg"] is not None else ""
    return (f"📊 Ultimi 60 giorni, {sint['coppie']} coppie · {quando}: {s['succ'] * 100:.0f}% di successo{marg} "
            f"su {s['decisi']} segnali, a caso {base['succ'] * 100:.0f}% → {EMOJI[verdetto]} {PAROLE[verdetto]}")


def per_fascia(risultati, nome="avanzato_2"):
    """Successo del segnale per fascia oraria (UTC)."""
    righe = []
    for etichetta, a, b in FASCE:
        ev = [e for r in risultati for e in r["eventi"].get(nome, []) if a <= e[2] < b]
        s = _statistiche(ev)
        righe.append({"Fascia (UTC)": etichetta, "Eventi": s["n"], "Successo %": s["succ"] * 100, "R medio": s["r"]})
    return pd.DataFrame(righe)


def svuota_cache():
    with _LOCK:
        _STORICO.clear(); _RISULTATI.clear()


def _storico_in_cache(coppia, tf, ora):
    with _LOCK:
        v = _STORICO.get((coppia, tf))
    return v[1] if v and ora - v[0] < TTL else None


def verifica_universo(coppie, dati, direzione, tf="15m", orizzonte=24, mult=1.0, ora=None):
    """Verifica su piu' coppie (stessa direzione): scarica lo storico in parallelo, ricalcola solo quel che
    manca e riusa per un'ora il resto. Ritorna {"risultati": [...], "saltate": [...]}."""
    ora = time.time() if ora is None else ora
    risultati, da_fare, saltate = [], [], []
    for c in list(coppie)[:MAX_COPPIE + 1]:
        with _LOCK:
            r = _RISULTATI.get((c, direzione, tf, mult, orizzonte))
        if r and ora - r[0] < TTL:
            risultati.append(r[1])
        else:
            da_fare.append(c)
    mancanti = [c for c in da_fare if _storico_in_cache(c, tf, ora) is None]
    if mancanti:
        with ThreadPoolExecutor(max_workers=4) as ex:
            scaricati = list(ex.map(lambda c: (c, it.scarica_intraday(c, tf, storico=True)), mancanti))
        for c, df in scaricati:
            if df.empty:                                   # secondo tentativo, uno alla volta
                df = it.scarica_intraday(c, tf, storico=True)
            if not df.empty:
                with _LOCK:
                    _STORICO[(c, tf)] = (ora, df)
    for c in da_fare:
        df = _storico_in_cache(c, tf, ora)
        d = dati[c]["d"] if c in dati else None
        if df is not None:
            df = it.solo_chiuse(df, tf)
        if df is None or len(df) < 300 or d is None or d.empty:
            saltate.append(c)
            continue
        r = verifica_coppia(df, d, direzione, tf, orizzonte, mult)
        with _LOCK:
            _RISULTATI[(c, direzione, tf, mult, orizzonte)] = (ora, r)
        risultati.append(r)
    return {"risultati": risultati, "saltate": saltate}
