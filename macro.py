"""Filtro macro: tendenza economica per valuta dall'indicatore anticipatore composito (CLI) dell'OCSE.
API pubblica e gratuita (nessuna chiave). Dati mensili."""
from io import StringIO

import pandas as pd
import requests

URL_CLI = ("https://sdmx.oecd.org/public/rest/data/OECD.SDD.STES,DSD_STES@DF_CLI/"
           ".M.LI...AA...H?lastNObservations=8&dimensionAtObservation=AllDimensions&format=csvfile")

# valuta -> codice area OCSE (l'euro e' gestito a parte: area euro)
AREE = {"USD": "USA", "EUR": "EA", "JPY": "JPN", "GBP": "GBR", "CHF": "CHE", "CAD": "CAN",
        "AUD": "AUS", "NZD": "NZL", "NOK": "NOR", "SEK": "SWE", "DKK": "DNK", "PLN": "POL",
        "CZK": "CZE", "HUF": "HUN", "MXN": "MEX", "TRY": "TUR", "ZAR": "ZAF"}
MESI_MAX_RITARDO = 4   # dati piu' vecchi di cosi' non vengono usati


def scarica_cli(timeout=40):
    r = requests.get(URL_CLI, timeout=timeout, headers={"User-Agent": "Mozilla/5.0 (scanner-forex)"})
    r.raise_for_status()
    return r.text


def leggi_cli(testo):
    """CSV SDMX dell'OCSE -> {codice_area: serie mensile del CLI}."""
    df = pd.read_csv(StringIO(testo), dtype=str)
    col = {c.strip().upper(): c for c in df.columns}
    for n in ("REF_AREA", "TIME_PERIOD", "OBS_VALUE"):
        if n not in col:
            raise ValueError(f"colonna {n} mancante nella risposta dell'OCSE")
    for nome in ("UNIT_MEASURE", "TRANSFORMATION"):      # tiene solo la serie in "indice"
        if nome in col:
            df = df[df[col[nome]] == "IX"]
    if df.empty:
        raise ValueError("serie CLI in indice non trovata nella risposta dell'OCSE")
    out = {}
    for area, g in df.groupby(col["REF_AREA"]):
        g = g.drop_duplicates(subset=[col["TIME_PERIOD"]], keep="last")
        s = pd.Series(pd.to_numeric(g[col["OBS_VALUE"]], errors="coerce").to_numpy(),
                      index=pd.PeriodIndex(g[col["TIME_PERIOD"]], freq="M")).dropna().sort_index()
        if len(s):
            out[area] = s
    return out


def serie_valuta(valuta, per_area):
    if valuta == "EUR":
        cand = {a: s for a, s in per_area.items() if a.upper().startswith("EA")}
        if not cand:
            return None
        migliore = max(cand, key=lambda k: (cand[k].index[-1], k))   # la piu' aggiornata (EA20 > EA19)
        return cand[migliore]
    return per_area.get(AREE[valuta])


def valuta_macro(serie, oggi=None):
    """Punteggio da -2 a +2: +1 se il CLI e' sopra 100 (-1 se sotto), +1 se e' salito
    negli ultimi 3 mesi (-1 se sceso)."""
    oggi = oggi or pd.Timestamp.now().to_period("M")
    ultimo_periodo = serie.index[-1]
    if (oggi - ultimo_periodo).n > MESI_MAX_RITARDO:
        return None
    ultimo = float(serie.iloc[-1])
    livello = 1 if ultimo > 100 else -1 if ultimo < 100 else 0
    var = float(ultimo - serie.iloc[-4]) if len(serie) >= 4 else 0.0
    direzione = 1 if var > 0.1 else -1 if var < -0.1 else 0
    return {"punti": livello + direzione, "cli": round(ultimo, 2), "var3m": round(var, 2),
            "periodo": str(ultimo_periodo)}


def carica_macro(testo=None, oggi=None):
    """{valuta: {punti, cli, var3m, periodo}}. Solleva un'eccezione se i dati non sono utilizzabili."""
    per_area = leggi_cli(scarica_cli() if testo is None else testo)
    macro = {}
    for v in AREE:
        s = serie_valuta(v, per_area)
        m = valuta_macro(s, oggi) if s is not None else None
        if m:
            macro[v] = m
    if not macro:
        raise ValueError("nessuna valuta con dati macro recenti")
    return macro


def punteggio_coppia(coppia, macro):
    base, quotata = coppia[:3], coppia[3:]
    if base not in macro or quotata not in macro:
        return None          # valuta non coperta: la coppia non viene filtrata
    return macro[base]["punti"] - macro[quotata]["punti"]


def filtra(righe, direzione, macro, severita):
    """direzione: 'rialzista' o 'ribassista'. Esclude le candidate rialziste con macro sfavorevole
    (punteggio coppia <= -severita) e le ribassiste con macro favorevole (>= +severita).
    Ritorna (tenute, escluse)."""
    tenute, escluse = [], []
    for r in righe:
        c = r["Coppia"]
        p = punteggio_coppia(c, macro)
        contro = p is not None and ((direzione == "rialzista" and p <= -severita)
                                    or (direzione == "ribassista" and p >= severita))
        if contro:
            b, q = c[:3], c[3:]
            esito = "macro favorevole alla coppia" if p > 0 else "macro sfavorevole alla coppia"
            escluse.append({"Coppia": c, "Candidata": direzione,
                            "Motivo": f"{b} {macro[b]['punti']:+d} contro {q} {macro[q]['punti']:+d}: "
                                      f"punteggio {p:+d} ({esito})"})
        else:
            tenute.append(r)
    return tenute, escluse


def tabella_macro(macro):
    righe = [{"Valuta": v, "Punteggio": m["punti"], "CLI": m["cli"],
              "Var. 3 mesi": m["var3m"], "Ultimo dato": m["periodo"]} for v, m in macro.items()]
    return pd.DataFrame(righe).sort_values("Punteggio", ascending=False).reset_index(drop=True)
