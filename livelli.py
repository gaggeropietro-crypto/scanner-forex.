"""Supporti e resistenze principali, individuati su timeframe giornaliero e mensile."""
import numpy as np
import pandas as pd


def _pivot(df, k):
    """Massimi e minimi locali: un massimo (minimo) e' il punto piu' alto (basso) delle k candele
    precedenti e delle k successive. Ritorna [(livello, data)]."""
    n = 2 * k + 1
    hv, lv = df["High"].to_numpy(dtype=float), df["Low"].to_numpy(dtype=float)
    hm = pd.Series(hv).rolling(n, center=True).max().to_numpy()
    lm = pd.Series(lv).rolling(n, center=True).min().to_numpy()
    idx = df.index
    out = []
    for i in range(len(hv)):
        if not np.isnan(hm[i]) and hv[i] == hm[i]:
            out.append((float(hv[i]), idx[i]))
        if not np.isnan(lm[i]) and lv[i] == lm[i]:
            out.append((float(lv[i]), idx[i]))
    return out


def _raggruppa(pivot, tol):
    """Unisce i livelli vicini (entro tol, in % relativa) in un unico livello con il numero di tocchi."""
    cluster = []
    for liv, dt in sorted(pivot, key=lambda p: p[0]):
        if cluster and abs(liv / np.mean(cluster[-1][0]) - 1) <= tol:
            cluster[-1][0].append(liv)
            cluster[-1][1].append(dt)
        else:
            cluster.append([[liv], [dt]])
    return [{"livello": float(np.mean(c[0])), "tocchi": len(c[0]), "ultimo": max(c[1])} for c in cluster]


def livelli_chiave(df, prezzo, k, tol, minimo_tocchi, per_lato):
    """I `per_lato` livelli piu' vicini sopra il prezzo (resistenze) e sotto (supporti),
    tra quelli toccati almeno `minimo_tocchi` volte."""
    cl = [c for c in _raggruppa(_pivot(df, k), tol) if c["tocchi"] >= minimo_tocchi]
    sopra = sorted((c for c in cl if c["livello"] > prezzo), key=lambda c: c["livello"])[:per_lato]
    sotto = sorted((c for c in cl if c["livello"] <= prezzo), key=lambda c: -c["livello"])[:per_lato]
    return ([(c["livello"], "Resistenza", c["tocchi"]) for c in sopra]
            + [(c["livello"], "Supporto", c["tocchi"]) for c in sotto])


def _tolleranza(df, minimo):
    """Tolleranza adattiva: 0,4 volte l'ampiezza mediana delle candele (in % del prezzo)."""
    ampiezza = ((df["High"] - df["Low"]) / df["Close"]).tail(100).median()
    return max(minimo, 0.4 * float(ampiezza)) if pd.notna(ampiezza) else minimo


def livelli_sr(d, prezzo, per_lato_d=2, per_lato_m=1):
    """Supporti/resistenze principali. d = candele giornaliere (High, Low, Close).
    Giornalieri: 2 sopra e 2 sotto il prezzo, toccati almeno 2 volte.
    Mensili (giornaliero raggruppato per mese): 1 sopra e 1 sotto.
    Ritorna [{tf, tipo, livello, tocchi, dist_pct}]."""
    if d is None or d.empty or len(d) < 60 or not prezzo:
        return []
    out = []

    def aggiungi(tf, trovati):
        for liv, tipo, tocchi in trovati:
            out.append({"tf": tf, "tipo": tipo, "livello": round(liv, 5), "tocchi": tocchi,
                        "dist_pct": round((liv / prezzo - 1) * 100, 2)})

    aggiungi("D1", livelli_chiave(d, prezzo, k=5, tol=_tolleranza(d, 0.001), minimo_tocchi=2, per_lato=per_lato_d))
    m = d.resample("MS").agg({"High": "max", "Low": "min", "Close": "last"}).dropna()
    if len(m) >= 12:
        aggiungi("MN", livelli_chiave(m, prezzo, k=2, tol=_tolleranza(m, 0.004), minimo_tocchi=1, per_lato=per_lato_m))
    return out
