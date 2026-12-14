"""Controllo periodico (GitHub Actions, ogni 15 minuti).
Invia solo quattro tipi di avviso ntfy:
  1) nuovo grafico: una coppia entra nelle schede "Grafici rialzisti" / "Grafici ribassisti";
  2) grafico rimosso: una coppia ne esce;
  3) semaforo giallo: il segnale a breve termine di una coppia dei grafici sale a 2/3;
  4) semaforo verde: sale a 3/3.
L'elenco dei grafici e' quello evidenziato (con la stella) nell'app, con i parametri predefiniti."""
import json
import os
import sys
import time

import requests

import analisi as sc
import intraday as it
import macro as mc

TOPIC = os.environ.get("NTFY_TOPIC", "").strip()
STATO = os.environ.get("STATO_FILE") or "state.json"

# Parametri delle analisi (valori predefiniti uguali a quelli dell'app)
ADX_MIN = float(os.environ.get("ADX_MIN") or 25)
RSI_BASSA = float(os.environ.get("RSI_BASSA") or 40)
RSI_ALTA = float(os.environ.get("RSI_ALTA") or 60)
FINESTRA_RSI = int(os.environ.get("FINESTRA_RSI") or 10)
VOL_FIN_REC = int(os.environ.get("VOL_FIN_REC") or 24)
VOL_FIN_RIF = int(os.environ.get("VOL_FIN_RIF") or 120)
VOL_CALO = float(os.environ.get("VOL_CALO") or 20)         # calo minimo volumi, %
VOL_AUMENTO = float(os.environ.get("VOL_AUMENTO") or 20)   # aumento minimo volumi, %
SEVERITA_MACRO = int(os.environ.get("MACRO_SEVERITA") or 1)   # filtro macro: 1 = molto restrittivo, 0 = spento
ASSENZE = int(os.environ.get("GRAFICI_ASSENZE") or 2)      # controlli di fila senza la coppia prima di avvisare la rimozione
DATI_MINIMI = 0.8                                          # quota minima di coppie con dati per fidarsi del controllo
NOME_DIR = {"su": "rialzisti", "giu": "ribassisti"}
TF_SEGNALE = os.environ.get("TF_SEGNALE") or "15m"          # time frame del semaforo (1m, 5m, 15m, 30m)
if TF_SEGNALE not in it.PERIODI:
    TF_SEGNALE = "15m"
PAUSA_SEMAFORO = float(os.environ.get("SEMAFORO_PAUSA_ORE") or 2) * 3600   # stesso colore non ripetuto prima di tanto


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


def liste_per_coppia(pb, rb, lu, co, vu, vd):
    """{'su': {coppia: [schede]}, 'giu': {coppia: [schede]}} = le coppie evidenziate nei grafici."""
    out = {"su": {}, "giu": {}}
    for direzione, righe, scheda in (("su", pb, "Daily vs Orario"), ("su", lu, "ADX + RSI"), ("su", vu, "Volumi"),
                                     ("giu", rb, "Daily vs Orario"), ("giu", co, "ADX + RSI"), ("giu", vd, "Volumi")):
        for r in righe:
            out[direzione].setdefault(r["Coppia"], []).append(scheda)
    return out


def aggiorna_grafici(presenti, prec, altrove=frozenset(), max_assenze=ASSENZE):
    """presenti: coppie nei grafici ora; prec: {coppia: controlli consecutivi di assenza};
    altrove: coppie ora presenti nell'altra direzione (la loro uscita da questa e' immediata).
    Ritorna (nuove, rimosse, nuovo_stato). Una coppia e' 'nuova' appena compare; e' 'rimossa' solo
    dopo max_assenze controlli di fila senza di lei, cosi' un'uscita momentanea non genera due avvisi."""
    nuove = sorted(c for c in presenti if c not in prec)
    stato = {c: 0 for c in presenti}
    rimosse = []
    for c, assenze in prec.items():
        if c in presenti:
            continue
        if c in altrove or assenze + 1 >= max_assenze:
            rimosse.append(c)
        else:
            stato[c] = assenze + 1
    return nuove, sorted(rimosse), stato


def aggiorna_semafori(punti_ora, prec, in_elenco, ora, pausa=PAUSA_SEMAFORO):
    """punti_ora: {coppia: (direzione, punti)} per le coppie dei grafici con dati; prec: stato precedente
    {coppia: {dir, punti, ts: {"2": t, "3": t}}}; in_elenco: coppie ancora nei grafici.
    Avvisa solo le SALITE: verde quando i punti passano a 3, giallo quando passano a 2 (da 0 o 1).
    Lo stesso colore per la stessa coppia non si ripete prima di `pausa` secondi (il segnale e' calcolato
    anche sulla candela in corso e puo' oscillare). Ritorna (verdi, gialli, nuovo_stato)."""
    verdi, gialli, nuovo = [], [], {}
    for c, (d, p) in punti_ora.items():
        v = prec.get(c)
        if v is None or v.get("dir") != d:
            v = {"dir": d, "punti": 0, "ts": {}}       # coppia nuova nei grafici o cambiata di direzione
        ts, prima = dict(v.get("ts", {})), v.get("punti", 0)
        if p >= 3 and prima < 3 and ora - ts.get("3", 0) >= pausa:
            verdi.append(c); ts["3"] = ora
        elif p == 2 and prima < 2 and ora - ts.get("2", 0) >= pausa:
            gialli.append(c); ts["2"] = ora
        nuovo[c] = {"dir": d, "punti": p, "ts": ts}
    for c, v in prec.items():                          # download fallito ma coppia ancora nei grafici
        if c not in nuovo and c in in_elenco:
            nuovo[c] = v
    return sorted(verdi), sorted(gialli), nuovo


def riga_semaforo(c, d, sig):
    sigle = ["RSI", "MACD", "rottura"]
    cond = " · ".join(f"{n} {'✓' if ok else '✗'}" for n, (_, ok, _det) in zip(sigle, sig["condizioni"]))
    verso = "al rialzo" if d == "su" else "al ribasso"
    return f"{c} ({NOME_DIR[d]}): {sig['punti']}/{sig['totale']} {it.SEMAFORO[sig['punti']][1]} {verso} [{cond}]"


def invia(titolo, testo, tag="chart_with_upwards_trend", priorita="high"):
    if not TOPIC:
        print("NTFY_TOPIC non impostato: notifica non inviata.\n", titolo, testo)
        return
    r = requests.post(f"https://ntfy.sh/{TOPIC}", data=testo.encode("utf-8"),
                      headers={"Title": titolo, "Priority": priorita, "Tags": tag}, timeout=20)
    r.raise_for_status()


def carica_stato():
    try:
        return json.load(open(STATO))
    except Exception:
        return {}


def salva_stato(stato):
    for chiave_vecchia in ("attive", "incrocio"):      # avvisi precedenti, non piu' usati
        stato.pop(chiave_vecchia, None)
    json.dump(stato, open(STATO, "w"))


def main():
    if "--test" in sys.argv:
        invia("Scanner Forex - test", "Se leggi questo messaggio, le notifiche funzionano.")
        print("Notifica di test inviata.")
        return

    dati = sc.scarica_tutto()
    stato = carica_stato()
    validi = sum(1 for v in dati.values() if not v["d"].empty and not v["h"].empty)
    if validi < DATI_MINIMI * len(dati):
        print(f"Dati incompleti ({validi}/{len(dati)} coppie): controllo saltato, nessun avviso.")
        salva_stato(stato)
        return

    pb, rb, _ = sc.scan_trend(dati)
    lu, co, _ = sc.scan_adx_rsi(dati, ADX_MIN, 14, 14, RSI_BASSA, RSI_ALTA, FINESTRA_RSI)
    vu, vd, _, _ = sc.scan_volumi(dati, VOL_FIN_REC, VOL_FIN_RIF, VOL_CALO, VOL_AUMENTO)

    macro = macro_con_cache(stato)       # stesse regole del filtro macro dell'app
    if macro:
        pb, _ = mc.filtra(pb, "rialzista", macro, SEVERITA_MACRO)
        rb, _ = mc.filtra(rb, "ribassista", macro, SEVERITA_MACRO)
        lu, _ = mc.filtra(lu, "rialzista", macro, SEVERITA_MACRO)
        co, _ = mc.filtra(co, "ribassista", macro, SEVERITA_MACRO)
        vu, _ = mc.filtra(vu, "rialzista", macro, SEVERITA_MACRO)
        vd, _ = mc.filtra(vd, "ribassista", macro, SEVERITA_MACRO)

    liste = liste_per_coppia(pb, rb, lu, co, vu, vd)
    su, giu = set(liste["su"]), set(liste["giu"])
    firma = f"macro={SEVERITA_MACRO if macro else 0}"
    prec = stato.get("grafici")

    baseline = prec is None or stato.get("firma") != firma
    nuove, rimosse = [], []
    if baseline:
        # primo avvio o cambio di impostazioni (es. filtro macro attivato/disattivato): si memorizza
        # la situazione attuale senza inviare avvisi
        stato["grafici"] = {"su": {c: 0 for c in su}, "giu": {c: 0 for c in giu}}
        print("Situazione iniziale memorizzata: nessun avviso.")
    else:
        n_su, r_su, s_su = aggiorna_grafici(su, prec.get("su", {}), giu)
        n_giu, r_giu, s_giu = aggiorna_grafici(giu, prec.get("giu", {}), su)
        stato["grafici"] = {"su": s_su, "giu": s_giu}
        nuove = ([(c, "su") for c in n_su] + [(c, "giu") for c in n_giu])
        rimosse = ([(c, "su") for c in r_su] + [(c, "giu") for c in r_giu])
        if nuove:
            righe = [f"{c} → {NOME_DIR[d]} ({', '.join(liste[d][c])})" for c, d in nuove]
            invia(f"Nuovo grafico: {len(nuove)}", "\n".join(righe), tag="heavy_plus_sign")
        if rimosse:
            righe = [f"{c} ← non più in {NOME_DIR[d]}" for c, d in rimosse]
            invia(f"Grafico rimosso: {len(rimosse)}", "\n".join(righe), tag="heavy_minus_sign")
    stato["firma"] = firma

    # semaforo a breve termine delle coppie nei grafici
    direzioni = {c: "su" for c in su}
    direzioni.update({c: "giu" for c in giu if c not in direzioni})
    sigs = {}
    for c, d in direzioni.items():
        df_ist = it.scarica_intraday(c, TF_SEGNALE)
        if df_ist.empty:
            df_ist = it.scarica_intraday(c, TF_SEGNALE)        # un secondo tentativo
        sig = it.segnale_ripartenza(df_ist, d) if not df_ist.empty else None
        if sig:
            sigs[c] = (d, sig)
    verdi, gialli = [], []
    if baseline or "semaforo" not in stato:
        stato["semaforo"] = {c: {"dir": d, "punti": s["punti"], "ts": {}} for c, (d, s) in sigs.items()}
    else:
        verdi, gialli, stato["semaforo"] = aggiorna_semafori(
            {c: (d, s["punti"]) for c, (d, s) in sigs.items()}, stato["semaforo"], set(direzioni), time.time())
        if verdi:
            invia(f"Semaforo verde: {len(verdi)}", "\n".join(riga_semaforo(c, *sigs[c]) for c in verdi),
                  tag="green_circle")
        if gialli:
            invia(f"Semaforo giallo: {len(gialli)}", "\n".join(riga_semaforo(c, *sigs[c]) for c in gialli),
                  tag="yellow_circle", priorita="default")

    print(f"Filtro macro: {'attivo' if macro else 'non attivo'} | grafici rialzisti: {sorted(su)} | "
          f"ribassisti: {sorted(giu)} | nuovi: {nuove} | rimossi: {rimosse} | "
          f"semafori verdi: {verdi} | gialli: {gialli}")
    salva_stato(stato)


if __name__ == "__main__":
    main()
