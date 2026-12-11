"""Controllo periodico (GitHub Actions, ogni 15 minuti). Invia notifiche ntfy per:
1) coppie estratte dagli scanner che sono vicine alla SMA 200;
2) coppie che entrano nella scheda "ADX + Volumi"."""
import json
import os
import sys
import time

import requests

import analisi as sc
import macro as mc

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
SOGLIA_PCT = float(os.environ.get("SOGLIA_PCT") or 0.2)   # distanza massima dalla SMA200, in %
TIMEFRAME = os.environ.get("SMA_TF") or "h"                # "h" = SMA200 oraria, "d" = giornaliera
STATO = os.environ.get("STATO_FILE") or "state.json"

# Parametri dell'analisi ADX + Volumi (valori predefiniti uguali a quelli dell'app)
ADX_MIN = float(os.environ.get("ADX_MIN") or 25)
RSI_BASSA = float(os.environ.get("RSI_BASSA") or 40)
RSI_ALTA = float(os.environ.get("RSI_ALTA") or 60)
FINESTRA_RSI = int(os.environ.get("FINESTRA_RSI") or 10)
VOL_FIN_REC = int(os.environ.get("VOL_FIN_REC") or 24)
VOL_FIN_RIF = int(os.environ.get("VOL_FIN_RIF") or 120)
VOL_CALO = float(os.environ.get("VOL_CALO") or 20)         # calo minimo volumi, %
VOL_AUMENTO = float(os.environ.get("VOL_AUMENTO") or 20)   # aumento minimo volumi, %
SEVERITA_MACRO = int(os.environ.get("MACRO_SEVERITA") or 2)   # filtro macro: 1 = molto restrittivo, 4 = permissivo, 0 = spento
MAX_ASSENZE = 4   # controlli consecutivi di assenza prima di "riarmare" una coppia (circa 1 ora)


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


def etichette_estratte(pb, rb, lu, co):
    """Coppie presenti in almeno una delle quattro tabelle degli scanner, con l'etichetta."""
    etichette = {}
    for righe, nome in ((pb, "Pullback"), (rb, "Rimbalzo"), (lu, "Rialzista"), (co, "Ribassista")):
        for r in righe:
            etichette.setdefault(r["Coppia"], []).append(nome)
    return etichette


def calcola_nuovi(dist, etichette, attive_prec, soglia):
    """Ritorna (nuovi avvisi SMA200, nuovo insieme di coppie 'gia' avvisate')."""
    vicine = {c for c in etichette if c in dist and abs(dist[c][0]) <= soglia}
    nuovi = sorted(vicine - set(attive_prec))
    # una coppia si "riarma" solo quando si allontana oltre il doppio della soglia
    mantenute = {c for c in attive_prec if c in dist and abs(dist[c][0]) <= soglia * 2}
    return nuovi, sorted(mantenute | vicine)


def aggiorna_incrocio(presenti, stato_prec, max_assenze=MAX_ASSENZE):
    """presenti: coppie attualmente nella scheda ADX + Volumi.
    stato_prec: {coppia: controlli consecutivi di assenza}.
    Una coppia e' 'nuova' se non era nello stato; resta nello stato finche' non manca
    per max_assenze controlli di fila (evita avvisi ripetuti se entra ed esce di continuo)."""
    nuovi = sorted(c for c in presenti if c not in stato_prec)
    stato = {c: 0 for c in presenti}
    for c, assenze in stato_prec.items():
        if c not in presenti and assenze + 1 < max_assenze:
            stato[c] = assenze + 1
    return nuovi, stato


def riga_incrocio(direzione, r):
    stima = " (stima)" if r["Fonte volumi"] != "Volume" else ""
    return (f"{r['Coppia']}: {direzione}, ADX {r['ADX H1']:.0f}, RSI {r['RSI H1']:.0f}, "
            f"volumi {r['Var. volumi %']:+.0f}%{stima}, da {r['Da']}")


def invia(titolo, testo, tag="chart_with_upwards_trend"):
    if not TOPIC:
        print("NTFY_TOPIC non impostato: notifica non inviata.\n", titolo, testo)
        return
    r = requests.post(f"https://ntfy.sh/{TOPIC}", data=testo.encode("utf-8"),
                      headers={"Title": titolo, "Priority": "high", "Tags": tag}, timeout=20)
    r.raise_for_status()


def macro_con_cache(stato):
    """Dati macro OCSE: riletti al massimo ogni 12 ore (restano nel file di stato). Se il download
    fallisce usa gli ultimi dati validi (fino a 7 giorni), altrimenti nessun filtro."""
    if SEVERITA_MACRO <= 0:
        return None
    ora = time.time()
    if stato.get("macro") and ora - stato.get("macro_ts", 0) < 12 * 3600:
        return stato["macro"]
    try:
        macro = mc.carica_macro()
        stato["macro"], stato["macro_ts"] = macro, ora
        return macro
    except Exception as e:
        print(f"Filtro macro: dati OCSE non disponibili ({e})")
        if stato.get("macro") and ora - stato.get("macro_ts", 0) < 7 * 86400:
            return stato["macro"]
        return None


def carica_stato():
    try:
        return json.load(open(STATO))
    except Exception:
        return {}


def main():
    if "--test" in sys.argv:
        invia("Scanner Forex - test", "Se leggi questo messaggio, le notifiche funzionano.")
        print("Notifica di test inviata.")
        return

    dati = sc.scarica_tutto()
    dist = distanze(dati)
    pb, rb, _ = sc.scan_trend(dati)
    lu, co, _ = sc.scan_adx_rsi(dati, ADX_MIN, 14, 14, RSI_BASSA, RSI_ALTA, FINESTRA_RSI)
    vu, vd, _, _ = sc.scan_volumi(dati, VOL_FIN_REC, VOL_FIN_RIF, VOL_CALO, VOL_AUMENTO)
    stato = carica_stato()

    # filtro macro: stesse regole dell'app
    macro = macro_con_cache(stato)
    esclusi = []
    if macro:
        pb, e1 = mc.filtra(pb, "rialzista", macro, SEVERITA_MACRO)
        rb, e2 = mc.filtra(rb, "ribassista", macro, SEVERITA_MACRO)
        lu, e3 = mc.filtra(lu, "rialzista", macro, SEVERITA_MACRO)
        co, e4 = mc.filtra(co, "ribassista", macro, SEVERITA_MACRO)
        vu, e5 = mc.filtra(vu, "rialzista", macro, SEVERITA_MACRO)
        vd, e6 = mc.filtra(vd, "ribassista", macro, SEVERITA_MACRO)
        esclusi = sorted({x["Coppia"] for x in e1 + e2 + e3 + e4 + e5 + e6})
    etichette = etichette_estratte(pb, rb, lu, co)

    # 1) vicinanza alla SMA 200
    nuovi, attive = calcola_nuovi(dist, etichette, stato.get("attive", []), SOGLIA_PCT)
    if nuovi:
        tf = "H1" if TIMEFRAME == "h" else "D1"
        righe = [f"{c}: {dist[c][0]:+.2f}% dalla SMA200 {tf} ({', '.join(etichette[c])})" for c in nuovi]
        invia(f"{len(nuovi)} coppia/e vicine alla SMA200", "\n".join(righe))

    # 2) nuove coppie nella scheda "ADX + Volumi"
    inc = ([("rialzista", r) for r in sc.scan_incrocio(lu, vu)]
           + [("ribassista", r) for r in sc.scan_incrocio(co, vd)])
    presenti = {r["Coppia"] for _, r in inc}
    nuovi_inc, stato_inc = aggiorna_incrocio(presenti, stato.get("incrocio", {}))
    if nuovi_inc:
        righe = [riga_incrocio(d, r) for d, r in inc if r["Coppia"] in nuovi_inc]
        invia(f"{len(nuovi_inc)} nuova/e in ADX + Volumi", "\n".join(righe), tag="bar_chart")

    print(f"Filtro macro: {'attivo' if macro else 'non attivo'} | escluse: {esclusi}")
    print(f"Estratte: {len(etichette)} | nuovi avvisi SMA200: {nuovi} | "
          f"ADX+Volumi presenti: {sorted(presenti)} | nuovi: {nuovi_inc}")
    json.dump({"attive": attive, "incrocio": stato_inc,
               "macro": stato.get("macro"), "macro_ts": stato.get("macro_ts", 0)}, open(STATO, "w"))


if __name__ == "__main__":
    main()
