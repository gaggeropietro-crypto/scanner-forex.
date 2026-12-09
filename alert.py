"""Controllo periodico: avvisa via ntfy quando una coppia estratta dagli scanner
e' vicina alla SMA 200. Pensato per girare su GitHub Actions ogni 15 minuti."""
import json
import os
import sys

import requests

import analisi as sc

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SOGLIA_PCT = float(os.environ.get("SOGLIA_PCT", "0.2"))   # distanza massima dalla SMA200, in %
TIMEFRAME = os.environ.get("SMA_TF", "h")                  # "h" = SMA200 oraria, "d" = giornaliera
STATO = os.environ.get("STATO_FILE", "state.json")


def distanze(dati):
    """{coppia: (distanza % firmata dalla SMA200, ultima chiusura, sma200)}"""
    out = {}
    for c, v in dati.items():
        df = v[TIMEFRAME]
        if len(df) < 200:
            continue
        close = df["Close"]
        sma = float(close.rolling(200).mean().iloc[-1])
        ultimo = float(close.iloc[-1])
        out[c] = ((ultimo / sma - 1) * 100, ultimo, sma)
    return out


def estratte(dati):
    """Coppie presenti in almeno una delle quattro tabelle degli scanner, con l'etichetta."""
    pb, rb, _ = sc.scan_trend(dati)
    lu, co, _ = sc.scan_adx_rsi(dati)
    etichette = {}
    for righe, nome in ((pb, "Pullback"), (rb, "Rimbalzo"), (lu, "Rialzista"), (co, "Ribassista")):
        for r in righe:
            etichette.setdefault(r["Coppia"], []).append(nome)
    return etichette


def calcola_nuovi(dist, etichette, attive_prec, soglia):
    """Ritorna (nuovi avvisi, nuovo insieme di coppie 'gia' avvisate')."""
    vicine = {c for c in etichette if c in dist and abs(dist[c][0]) <= soglia}
    nuovi = sorted(vicine - set(attive_prec))
    # una coppia si "riarma" solo quando si allontana oltre il doppio della soglia
    mantenute = {c for c in attive_prec if c in dist and abs(dist[c][0]) <= soglia * 2}
    return nuovi, sorted(mantenute | vicine)


def invia(titolo, testo):
    if not TOPIC:
        print("NTFY_TOPIC non impostato: notifica non inviata.\n", titolo, testo)
        return
    r = requests.post(f"https://ntfy.sh/{TOPIC}", data=testo.encode("utf-8"),
                      headers={"Title": titolo, "Priority": "high", "Tags": "chart_with_upwards_trend"},
                      timeout=20)
    r.raise_for_status()


def main():
    if "--test" in sys.argv:
        invia("Scanner Forex - test", "Se leggi questo messaggio, le notifiche funzionano.")
        print("Notifica di test inviata.")
        return

    dati = sc.scarica_tutto()
    dist, etichette = distanze(dati), None
    etichette = estratte(dati)

    try:
        prec = json.load(open(STATO)).get("attive", [])
    except Exception:
        prec = []

    nuovi, attive = calcola_nuovi(dist, etichette, prec, SOGLIA_PCT)
    if nuovi:
        tf = "H1" if TIMEFRAME == "h" else "D1"
        righe = [f"{c}: {dist[c][0]:+.2f}% dalla SMA200 {tf} ({', '.join(etichette[c])})" for c in nuovi]
        invia(f"{len(nuovi)} coppia/e vicine alla SMA200", "\n".join(righe))
    print(f"Estratte: {len(etichette)} | vicine alla soglia: {len(nuovi)} | nuovi avvisi: {nuovi}")
    json.dump({"attive": attive}, open(STATO, "w"))


if __name__ == "__main__":
    main()
