"""Tassi di riferimento delle banche centrali (fonte: BIS, dataset WS_CBPOL; API pubblica senza chiave)."""
import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pandas as pd
import requests

BASE = "https://stats.bis.org/api/v2/data/dataflow/BIS/WS_CBPOL/1.0/"
# valuta -> codice area BIS (XM = area euro)
AREE = {"USD": "US", "EUR": "XM", "JPY": "JP", "GBP": "GB", "CHF": "CH", "CAD": "CA", "AUD": "AU",
        "NZD": "NZ", "NOK": "NO", "SEK": "SE", "DKK": "DK", "PLN": "PL", "CZK": "CZ", "HUF": "HU",
        "MXN": "MX", "TRY": "TR", "ZAR": "ZA", "RUB": "RU", "HKD": "HK"}
ETA_MAX_GIORNI = 150     # un dato piu' vecchio di cosi' non viene mostrato


def indirizzo(freq, area, oggi):
    inizio = (oggi - dt.timedelta(days=90)).isoformat() if freq == "D" else (oggi - dt.timedelta(days=400)).strftime("%Y-%m")
    return f"{BASE}{freq}.{area}?startPeriod={inizio}&format=sdmx-json"


def ultimo_valore(risposta):
    """(valore, periodo) dell'ultima osservazione in una risposta SDMX-JSON (versioni 1.0 e 2.0)."""
    corpo = risposta.get("data", risposta)
    serie = corpo["dataSets"][0]["series"]
    struttura = (corpo.get("structures") or [None])[0] or corpo["structure"]
    dims = struttura["dimensions"]["observation"]
    tempo = next((d for d in dims if d.get("id") == "TIME_PERIOD"), dims[0])
    periodi = [v["id"] for v in tempo["values"]]
    migliore = None
    for s in serie.values():
        for chiave, oss in s["observations"].items():
            if oss and oss[0] is not None and (migliore is None or int(chiave) > migliore[0]):
                migliore = (int(chiave), float(oss[0]))
    if migliore is None:
        raise ValueError("nessuna osservazione nella risposta della BIS")
    return migliore[1], periodi[migliore[0]]


def _data_da_periodo(periodo):
    try:
        return pd.Period(periodo).end_time.date() if len(periodo) <= 7 else dt.date.fromisoformat(periodo[:10])
    except Exception:
        return None


def scarica_tasso(valuta, oggi=None):
    oggi = oggi or dt.date.today()
    area, errore = AREE[valuta], None
    for freq in ("D", "M"):          # prima il dato giornaliero, in alternativa il mensile
        try:
            r = requests.get(indirizzo(freq, area, oggi), timeout=25,
                             headers={"Accept": "application/json", "User-Agent": "Mozilla/5.0 (scanner-forex)"})
            r.raise_for_status()
            valore, periodo = ultimo_valore(r.json())
            data = _data_da_periodo(periodo)
            if data is None or (oggi - data).days > ETA_MAX_GIORNI:
                raise ValueError(f"dato troppo vecchio ({periodo})")
            return {"tasso": valore, "data": periodo, "freq": freq}
        except Exception as e:
            errore = e
    raise errore


def carica_tassi(oggi=None):
    """{valuta: {tasso, data, freq}} per le valute disponibili. Solleva un'eccezione se non ne arriva nessuna."""
    def uno(v):
        try:
            return v, scarica_tasso(v, oggi)
        except Exception as e:
            return v, e
    with ThreadPoolExecutor(max_workers=6) as ex:
        risultati = list(ex.map(uno, AREE))
    tassi = {v: r for v, r in risultati if isinstance(r, dict)}
    if not tassi:
        errori = {str(r)[:60] for _, r in risultati}
        raise ValueError("nessun tasso disponibile: " + "; ".join(sorted(errori))[:150])
    return tassi


def _pct(v):
    return f"{v:.2f}".replace(".", ",") + "%"


def riga_tassi(coppia, tassi):
    """Una riga per la coppia: tassi delle due valute e differenziale (il carry di chi e' long sulla coppia)."""
    base, quotata = coppia[:3], coppia[3:]
    tb, tq = tassi.get(base), tassi.get(quotata)
    if tb is None and tq is None:
        return None
    testo = (f"🏦 {base} {_pct(tb['tasso']) if tb else 'n/d'} · {quotata} {_pct(tq['tasso']) if tq else 'n/d'}")
    if tb and tq:
        d = tb["tasso"] - tq["tasso"]
        verso = "carry a favore del long" if d > 0.005 else "carry a favore dello short" if d < -0.005 else "carry nullo"
        numero = f"{d:+.2f}".replace(".", ",").replace("-", "−")
        testo += f" · differenziale {base}−{quotata}: {numero} pp ({verso})"
    return testo


def tabella_tassi(tassi):
    righe = [{"Valuta": v, "Tasso": t["tasso"], "Dato": t["data"], "Frequenza": "giornaliera" if t["freq"] == "D" else "mensile"}
             for v, t in tassi.items()]
    return pd.DataFrame(righe).sort_values("Tasso", ascending=False).reset_index(drop=True)
