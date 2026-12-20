"""Controllo periodico (GitHub Actions). Avvisi ntfy:
  1) nuovo grafico: una coppia entra nelle schede "Grafici rialzisti" / "Grafici ribassisti";
  2) grafico rimosso: una coppia ne esce;
  3) semaforo giallo: il segnale a breve termine di una coppia dei grafici sale a 2/3;
  4) semaforo verde: sale a 3/3.
In piu', rari avvisi tecnici (dati Yahoo o dati macro assenti per ore) e il comando --stato, che invia
un riepilogo della situazione. L'elenco dei grafici e' quello evidenziato (con la stella) nell'app,
con i parametri predefiniti."""
import json
import os
import sys
import time
from time import sleep as dormi

import requests

import analisi as sc
import filtri as fl
import intraday as it
import macro as mc
import verifica as vf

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
SEGNALE_MODO = os.environ.get("SEGNALE_MODO") or "avanzato"  # "avanzato" (livello, divergenza, struttura...) o "classico"
if SEGNALE_MODO not in it.MODI:
    SEGNALE_MODO = "avanzato"
if TF_SEGNALE not in it.PERIODI:
    TF_SEGNALE = "15m"
PAUSA_SEMAFORO = float(os.environ.get("SEMAFORO_PAUSA_ORE") or 2) * 3600   # stesso colore non ripetuto prima di tanto
AVVISI_TECNICI = (os.environ.get("AVVISI_TECNICI") or "1") != "0"
FILTRO_PREZZO = (os.environ.get("PREZZO_FILTRO") or "1") != "0"   # filtro sul prezzo a 3 giorni, come nell'app
SOGLIA_PREZZO = float(os.environ.get("PREZZO_SOGLIA") or 20)
MODO_PREZZO = os.environ.get("PREZZO_MODO") or "range"
if MODO_PREZZO not in fl.MODI:
    MODO_PREZZO = "range"
AFFIDABILITA = (os.environ.get("AFFIDABILITA") or "1") != "0"   # riga di affidabilita' storica negli avvisi dei semafori
ETA_AFFIDABILITA = 24 * 3600
ETA_MAX_CODA = 3 * 3600          # un avviso non consegnato viene ritentato per al massimo 3 ore
TENTATIVI_INVIO = 3
INCOMPLETI_PER_AVVISO = 8        # controlli di fila con dati incompleti (circa 2 ore) prima dell'avviso tecnico
MACRO_ASSENTE_ORE = 6            # ore senza dati macro prima dell'avviso tecnico


def macro_con_cache(stato):
    """Dati macro OCSE: riletti al massimo ogni 12 ore (restano nel file di stato). Se il download
    fallisce usa gli ultimi dati validi (fino a 7 giorni), altrimenti None."""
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
    cond = " · ".join(f"{it.sigla(n)} {'✓' if ok else '✗'}" for n, ok, _det in sig["condizioni"])
    verso = "al rialzo" if d == "su" else "al ribasso"
    return (f"{c} ({NOME_DIR[d]}): {sig.get('n_ok', sig['punti'])}/{sig['totale']} "
            f"{it.SEMAFORO[sig['punti']][1]} {verso} [{cond}]")


# ---------------------------------------------------------------- invio, con ritentativi e coda
def invia(titolo, testo, tag="chart_with_upwards_trend", priorita="high"):
    """Invia una notifica ntfy. Ritenta in caso di errore (anche 429 = troppe richieste). Ritorna True/False,
    non solleva mai eccezioni: un invio fallito non deve fermare il controllo ne' far perdere lo stato."""
    if not TOPIC:
        print("NTFY_TOPIC non impostato: notifica non inviata.\n", titolo, testo)
        return True
    for n in range(TENTATIVI_INVIO):
        try:
            r = requests.post(f"https://ntfy.sh/{TOPIC}", data=testo.encode("utf-8"),
                              headers={"Title": titolo, "Priority": priorita, "Tags": tag}, timeout=20)
            r.raise_for_status()
            return True
        except Exception as e:
            attesa = 3 * (n + 1)
            try:
                attesa = min(30.0, float(e.response.headers["Retry-After"]))
            except Exception:
                pass
            print(f"Invio ntfy non riuscito ({e}); tentativo {n + 1}/{TENTATIVI_INVIO}")
            if n < TENTATIVI_INVIO - 1:
                dormi(attesa)
    return False


def invia_o_accoda(stato, titolo, testo, tag="chart_with_upwards_trend", priorita="high"):
    if not invia(titolo, testo, tag, priorita):
        stato.setdefault("coda", []).append({"titolo": titolo, "testo": testo, "tag": tag,
                                             "priorita": priorita, "ts": time.time()})
        print(f"Avviso '{titolo}' non consegnato: messo in coda, riprovo al prossimo controllo.")


def svuota_coda(stato):
    """Ritenta gli avvisi non consegnati nei controlli precedenti (max 3 ore di eta')."""
    ora, rimasti = time.time(), []
    for m in stato.get("coda", []):
        if ora - m["ts"] > ETA_MAX_CODA:
            print(f"Avviso '{m['titolo']}' scartato: non consegnato per piu' di 3 ore.")
        elif invia(m["titolo"], m["testo"] + "\n(consegnato in ritardo)", m["tag"], m["priorita"]):
            print(f"Avviso '{m['titolo']}' consegnato dalla coda.")
        else:
            rimasti.append(m)
    stato["coda"] = rimasti


def avviso_tecnico(stato, chiave, titolo, testo, ora, ogni=24 * 3600):
    """Avviso raro su problemi che bloccano i controlli (non piu' di uno ogni 24 ore per tipo)."""
    if not AVVISI_TECNICI:
        return
    tec = stato.setdefault("tecnici", {})
    if ora - tec.get(chiave, 0) >= ogni:
        invia_o_accoda(stato, titolo, testo, tag="warning", priorita="default")
        tec[chiave] = ora


def sintesi_affidabilita(stato, dati, direzione, coppie, ora):
    """Sintesi della verifica storica (60 giorni) per direzione: ricalcolata al massimo una volta al giorno
    e conservata nello stato. In caso di errore usa l'ultima disponibile, altrimenti None."""
    if not AFFIDABILITA:
        return None
    cache = stato.setdefault("affidabilita", {})
    v = cache.get(direzione)
    if v and ora - v["ts"] < ETA_AFFIDABILITA and v.get("tf") == TF_SEGNALE:
        return v["sint"]
    try:
        ris = vf.verifica_universo(sorted(coppie)[:vf.MAX_COPPIE], dati, direzione, TF_SEGNALE)
        if not ris["risultati"]:
            return v["sint"] if v else None
        sint = vf.sintesi(vf.aggrega(ris["risultati"]), ris["risultati"])
        cache[direzione] = {"ts": ora, "sint": sint, "tf": TF_SEGNALE}
        return sint
    except Exception as e:
        print(f"Affidabilita' storica non calcolata ({e})")
        return v["sint"] if v else None


def righe_affidabilita(stato, dati, direzioni, punti, coppie_per_dir, ora):
    """Una riga per direzione presente nel messaggio: quanto ha funzionato storicamente il segnale."""
    righe = []
    for d in ("su", "giu"):
        if d in direzioni:
            sint = sintesi_affidabilita(stato, dati, d, coppie_per_dir[d], ora)
            if sint:
                righe.append(vf.riga_affidabilita(sint, SEGNALE_MODO, punti).replace(
                    "📊 ", f"📊 {NOME_DIR[d].capitalize()} · ", 1))
    return righe


def carica_stato():
    try:
        return json.load(open(STATO))
    except Exception:
        return {}


def salva_stato(stato):
    for chiave_vecchia in ("attive", "incrocio"):      # avvisi precedenti, non piu' usati
        stato.pop(chiave_vecchia, None)
    json.dump(stato, open(STATO, "w"))


def rapporto(validi, totale, su, giu, sigs, macro, stato, ora):
    righe = [f"Dati: {validi}/{totale} coppie",
             f"Grafici rialzisti ({len(su)}): {', '.join(sorted(su)) or '-'}",
             f"Grafici ribassisti ({len(giu)}): {', '.join(sorted(giu)) or '-'}"]
    sem = [f"{c} {it.SEMAFORO[s['punti']][0]}{s.get('n_ok', s['punti'])}/{s['totale']}"
           for c, (d, s) in sorted(sigs.items())]
    righe.append(f"Semafori {TF_SEGNALE} ({SEGNALE_MODO}): {', '.join(sem) or '-'}")
    if SEVERITA_MACRO <= 0:
        righe.append("Filtro macro: spento")
    else:
        righe.append(f"Filtro macro: attivo (severita' {SEVERITA_MACRO})" if macro else "Filtro macro: NON disponibile")
    if stato.get("ultimo_ts"):
        righe.append(f"Controllo precedente: {(ora - stato['ultimo_ts']) / 60:.0f} minuti fa")
    righe.append("Filtro prezzo 3 giorni: " + (f"attivo (soglia {SOGLIA_PREZZO:g}%, {fl.MODI[MODO_PREZZO].lower()})"
                                                if FILTRO_PREZZO else "spento"))
    righe.append(f"Avvisi in coda: {len(stato.get('coda', []))}")
    return "\n".join(righe)


def main():
    if "--test" in sys.argv:
        if invia("Scanner Forex - test", "Se leggi questo messaggio, le notifiche funzionano."):
            print("Notifica di test inviata.")
            return
        print("Invio della notifica di test NON riuscito.")
        sys.exit(1)

    solo_stato = "--stato" in sys.argv
    ora = time.time()
    stato = carica_stato()
    if stato.get("ultimo_ts"):
        print(f"Controllo precedente: {(ora - stato['ultimo_ts']) / 60:.0f} minuti fa")
    if not solo_stato:
        svuota_coda(stato)

    dati = sc.scarica_tutto()
    validi = sum(1 for v in dati.values() if not v["d"].empty and not v["h"].empty)
    if validi < DATI_MINIMI * len(dati):
        print(f"Dati incompleti ({validi}/{len(dati)} coppie): controllo saltato, nessun avviso.")
        if solo_stato:
            invia("Stato scanner", f"Dati Yahoo incompleti ({validi}/{len(dati)} coppie): riprova tra poco.",
                  tag="information_source", priorita="default")
            return
        stato["incompleti"] = stato.get("incompleti", 0) + 1
        if stato["incompleti"] >= INCOMPLETI_PER_AVVISO:
            avviso_tecnico(stato, "dati", "Controlli sospesi: dati incompleti",
                           f"Da circa {stato['incompleti'] * 15 // 60} ore i dati di Yahoo risultano incompleti "
                           f"({validi}/{len(dati)} coppie): finche' non tornano non arrivano avvisi.", ora)
        stato["ultimo_ts"] = ora
        salva_stato(stato)
        return
    stato["incompleti"] = 0

    pb, rb, _ = sc.scan_trend(dati)
    lu, co, _ = sc.scan_adx_rsi(dati, ADX_MIN, 14, 14, RSI_BASSA, RSI_ALTA, FINESTRA_RSI)
    vu, vd, _, _ = sc.scan_volumi(dati, VOL_FIN_REC, VOL_FIN_RIF, VOL_CALO, VOL_AUMENTO)

    macro = macro_con_cache(stato)       # stesse regole del filtro macro dell'app
    if SEVERITA_MACRO > 0 and not macro:
        # senza il filtro le liste sarebbero diverse da quelle di prima: confronto saltato, nessun falso avviso
        print("Filtro macro richiesto ma dati OCSE non disponibili: confronto saltato.")
        if solo_stato:
            invia("Stato scanner", rapporto(validi, len(dati), set(), set(), {}, None, stato, ora),
                  tag="information_source", priorita="default")
            return
        stato.setdefault("macro_assente_ts", ora)
        if ora - stato["macro_assente_ts"] >= MACRO_ASSENTE_ORE * 3600:
            avviso_tecnico(stato, "macro", "Controlli sospesi: dati macro assenti",
                           "I dati macro dell'OCSE non sono raggiungibili da diverse ore: finche' non tornano "
                           "non arrivano avvisi (per riceverli anche senza filtro macro imposta MACRO_SEVERITA=0).", ora)
        stato["ultimo_ts"] = ora
        salva_stato(stato)
        return
    stato.pop("macro_assente_ts", None)
    if macro:
        pb, _ = mc.filtra(pb, "rialzista", macro, SEVERITA_MACRO)
        rb, _ = mc.filtra(rb, "ribassista", macro, SEVERITA_MACRO)
        lu, _ = mc.filtra(lu, "rialzista", macro, SEVERITA_MACRO)
        co, _ = mc.filtra(co, "ribassista", macro, SEVERITA_MACRO)
        vu, _ = mc.filtra(vu, "rialzista", macro, SEVERITA_MACRO)
        vd, _ = mc.filtra(vd, "ribassista", macro, SEVERITA_MACRO)

    liste = liste_per_coppia(pb, rb, lu, co, vu, vd)
    su_scan, giu_scan = set(liste["su"]), set(liste["giu"])      # coppie evidenziate dalle analisi
    su, giu = set(su_scan), set(giu_scan)
    if FILTRO_PREZZO:                                            # solo quelle il cui grafico l'app mostra
        su = {c for c in su if fl.passa(fl.misura(dati[c]["h"], MODO_PREZZO), "su", SOGLIA_PREZZO, MODO_PREZZO)}
        giu = {c for c in giu if fl.passa(fl.misura(dati[c]["h"], MODO_PREZZO), "giu", SOGLIA_PREZZO, MODO_PREZZO)}

    # semaforo a breve termine delle coppie nei grafici
    direzioni = {c: "su" for c in su}
    direzioni.update({c: "giu" for c in giu if c not in direzioni})
    sigs = {}
    for c, d in direzioni.items():
        df_ist = it.scarica_intraday(c, TF_SEGNALE)
        if df_ist.empty:
            df_ist = it.scarica_intraday(c, TF_SEGNALE)        # un secondo tentativo
        sig = (it.segnale(df_ist, d, SEGNALE_MODO, it.contesto(dati[c]["d"]), TF_SEGNALE)
               if not df_ist.empty else None)
        if sig:
            sigs[c] = (d, sig)

    if solo_stato:
        invia("Stato scanner", rapporto(validi, len(dati), su, giu, sigs, macro, stato, ora),
              tag="information_source", priorita="default")
        print("Riepilogo inviato.")
        return

    # cambia solo se cambia l'impostazione (non se i dati macro mancano): in quel caso si riparte senza avvisi
    firma = f"macro={SEVERITA_MACRO};prezzo={SOGLIA_PREZZO:g}:{MODO_PREZZO}" if FILTRO_PREZZO else f"macro={SEVERITA_MACRO};prezzo=0"
    prec = stato.get("grafici")
    baseline = prec is None or stato.get("firma") != firma
    nuove, rimosse = [], []
    if baseline:
        # primo avvio o cambio di impostazioni: si memorizza la situazione attuale senza inviare avvisi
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
            invia_o_accoda(stato, f"Nuovo grafico: {len(nuove)}", "\n".join(righe), tag="heavy_plus_sign")
        if rimosse:
            righe = [f"{c} ← non più in {NOME_DIR[d]}" for c, d in rimosse]
            invia_o_accoda(stato, f"Grafico rimosso: {len(rimosse)}", "\n".join(righe), tag="heavy_minus_sign")
    stato["firma"] = firma

    verdi, gialli = [], []
    if baseline or "semaforo" not in stato:
        stato["semaforo"] = {c: {"dir": d, "punti": s["punti"], "ts": {}} for c, (d, s) in sigs.items()}
    else:
        verdi, gialli, stato["semaforo"] = aggiorna_semafori(
            {c: (d, s["punti"]) for c, (d, s) in sigs.items()}, stato["semaforo"], set(direzioni), ora)
        per_dir = {"su": su_scan, "giu": giu_scan}      # il campione storico usa tutte le coppie evidenziate
        if verdi:
            corpo = [riga_semaforo(c, *sigs[c]) for c in verdi]
            corpo += righe_affidabilita(stato, dati, {sigs[c][0] for c in verdi}, 3, per_dir, ora)
            invia_o_accoda(stato, f"Semaforo verde: {len(verdi)}", "\n".join(corpo), tag="green_circle")
        if gialli:
            corpo = [riga_semaforo(c, *sigs[c]) for c in gialli]
            corpo += righe_affidabilita(stato, dati, {sigs[c][0] for c in gialli}, 2, per_dir, ora)
            invia_o_accoda(stato, f"Semaforo giallo: {len(gialli)}", "\n".join(corpo),
                           tag="yellow_circle", priorita="default")

    print(f"Dati: {validi}/{len(dati)} | filtro macro: {'attivo' if macro else 'spento'} | "
          f"grafici rialzisti: {sorted(su)} | ribassisti: {sorted(giu)} | nuovi: {nuove} | rimossi: {rimosse} | "
          f"semafori verdi: {verdi} | gialli: {gialli} | in coda: {len(stato.get('coda', []))}")
    stato["ultimo_ts"] = ora
    salva_stato(stato)


if __name__ == "__main__":
    main()
