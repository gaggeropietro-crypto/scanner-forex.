import time

import altair as alt
import pandas as pd
import streamlit as st

import analisi as sc
import filtri as fl
import intraday as it
import livelli as lv
import macro as mc
import tassi as tx
import verifica as vf

st.set_page_config(page_title="Scanner Forex", page_icon="📈", layout="wide")
st.title("📈 Scanner Forex")
st.markdown("""
<style>
/* su telefono tiene le colonne sulla stessa riga invece di impilarle */
div[data-testid="stHorizontalBlock"] { flex-wrap: nowrap !important; }
div[data-testid="stHorizontalBlock"] > div { min-width: 0 !important; }
</style>
""", unsafe_allow_html=True)


@st.cache_data(ttl=900, show_spinner=False)
def carica_dati():
    """Scarica tutti i dati (OHLC) una volta ogni 15 minuti."""
    return sc.scarica_tutto(), time.time()


col1, col2 = st.columns([3, 1])
with col2:
    if st.button("🔄 Aggiorna dati", use_container_width=True):
        st.cache_data.clear()
        st.rerun()

with st.spinner("Scarico i dati da Yahoo Finance (può richiedere un minuto)..."):
    dati, ts = carica_dati()
with col1:
    st.caption("Dati aggiornati alle " + time.strftime("%H:%M:%S", time.localtime(ts))
               + " (UTC del server). Cache di 15 minuti.")


@st.cache_data(ttl=300, show_spinner=False)
def carica_intraday(coppia, tf):
    """Candele sotto l'ora della sola coppia mostrata: un download alla scelta, in cache 5 minuti."""
    return it.scarica_intraday(coppia, tf)


@st.cache_resource(ttl=43200, show_spinner=False)
def carica_macro():
    """Dati macro OCSE (mensili): riletti al massimo ogni 12 ore. Se il download fallisce non si memorizza nulla."""
    return mc.carica_macro()


c_macro = st.expander("🌍 Filtro macro (tendenza OCSE)")
with c_macro:
    filtro_attivo = st.checkbox("Filtro attivo", value=True, key="macro_attivo")
    severita = st.slider("Severità: 1 = molto restrittivo, 4 = permissivo", 1, 4, 1, key="macro_sev")
    if st.button("Ricarica dati macro", key="macro_ricarica"):
        carica_macro.clear()
        st.session_state.pop("macro_fallita", None)

macro, errore_macro = None, None
if filtro_attivo:
    fallita = st.session_state.get("macro_fallita")
    if fallita and time.time() - fallita < 600:
        errore_macro = st.session_state.get("macro_errore", "errore")
    else:
        try:
            with st.spinner("Leggo i dati macro dell'OCSE..."):
                macro = carica_macro()
        except Exception as e:
            st.session_state["macro_fallita"] = time.time()
            st.session_state["macro_errore"] = str(e)[:150]
            errore_macro = st.session_state["macro_errore"]
if errore_macro:
    st.warning(f"Filtro macro non attivo: dati OCSE non disponibili ({errore_macro}). "
               "Nuovo tentativo tra qualche minuto.")
with c_macro:
    st.caption("Per ogni valuta: +1 se l'indicatore anticipatore OCSE (CLI) è sopra 100, −1 se è sotto; "
               "+1 se è salito negli ultimi 3 mesi, −1 se è sceso. Punteggio della coppia = valuta base "
               "meno valuta quotata. Le candidate rialziste sono escluse se il punteggio è ≤ −severità, "
               "le ribassiste se è ≥ +severità. Dati mensili, riletti ogni 12 ore. "
               "Le valute senza dati (per esempio RUB, SGD) non vengono filtrate.")
    if macro:
        st.dataframe(mc.tabella_macro(macro), use_container_width=True, hide_index=True)


@st.cache_data(ttl=3600, show_spinner=False)
def carica_storico(coppia, tf):
    """Storico a breve termine (fino a 60 giorni) per la verifica del segnale: in cache un'ora."""
    return it.scarica_intraday(coppia, tf, storico=True)


@st.cache_resource(ttl=43200, show_spinner=False)
def carica_tassi():
    """Tassi delle banche centrali (BIS): riletti al massimo ogni 12 ore. Se il download fallisce non si memorizza nulla."""
    return tx.carica_tassi()


tassi, errore_tassi = None, None
fallita_t = st.session_state.get("tassi_fallita")
if fallita_t and time.time() - fallita_t < 600:
    errore_tassi = st.session_state.get("tassi_errore", "errore")
else:
    try:
        with st.spinner("Leggo i tassi delle banche centrali..."):
            tassi = carica_tassi()
    except Exception as e:
        st.session_state["tassi_fallita"] = time.time()
        st.session_state["tassi_errore"] = str(e)[:150]
        errore_tassi = st.session_state["tassi_errore"]


def macro_filtra(righe, direzione):
    if not macro:
        return righe, []
    return mc.filtra(righe, direzione, macro, severita)


def escluse_box(escluse):
    if escluse:
        with st.expander(f"Escluse dal filtro macro ({len(escluse)})"):
            st.dataframe(pd.DataFrame(escluse), use_container_width=True, hide_index=True)


def tabella(titolo, righe):
    st.subheader(f"{titolo} ({len(righe)})")
    if not righe:
        st.info("Nessuna coppia soddisfa le condizioni.")
        return
    st.dataframe(pd.DataFrame(righe), use_container_width=True, hide_index=True)


def errori_box(errori):
    if errori:
        with st.expander(f"Dati non disponibili per {len(errori)} coppie"):
            st.write(", ".join(sorted(set(errori))))


def _senza_tz(indice, nome="Data"):
    idx = pd.DatetimeIndex(indice)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    idx.name = nome
    return idx


def serie_candele(df, n):
    """Ultime n candele (Open, High, Low, Close) con la data come colonna."""
    out = df[["Open", "High", "Low", "Close"]].iloc[-n:].copy()
    out.index = _senza_tz(out.index)
    return out.reset_index()


def serie_medie(df, n):
    """SMA 50/100/200 (calcolate su tutto lo storico), ultime n candele, formato lungo."""
    close = df["Close"]
    out = pd.DataFrame({"SMA50": close.rolling(50).mean(),
                        "SMA100": close.rolling(100).mean(),
                        "SMA200": close.rolling(200).mean()}).iloc[-n:]
    out.index = _senza_tz(out.index)
    return out.reset_index().melt("Data", var_name="Serie", value_name="Valore").dropna()


COLORI_SMA = {"SMA50": "#d62728", "SMA100": "#f2c200", "SMA200": "#2ca02c"}
# supporti/resistenze: giornalieri blu, mensili viola (tratteggio diverso da quello delle SMA)
STILE_SR = {"D1": {"colore": "#1f77b4", "dash": [3, 3], "spessore": 1.5},
            "MN": {"colore": "#9467bd", "dash": [8, 3], "spessore": 2.2}}


def costruisci_grafico(candele, medie, sfondo, titolo="", altezza=170, livelli=None, solo_prezzi=False,
                       sr=None):
    """livelli: {"SMA50": valore, "SMA100": valore, "SMA200": valore} = SMA giornaliere,
    disegnate come linee orizzontali tratteggiate. solo_prezzi: la scala segue solo le candele
    e le linee fuori scala vengono nascoste."""
    larghezza = max(1.5, min(10, 400 / max(len(candele), 1)))
    x = alt.X("Data:T", title=None, axis=alt.Axis(labelFontSize=10, tickCount=5))
    if solo_prezzi:
        basso, alto = float(candele["Low"].min()), float(candele["High"].max())
        margine = (alto - basso) * 0.08 or alto * 0.001
        scala = alt.Scale(domain=[basso - margine, alto + margine], zero=False)
    else:
        scala = alt.Scale(zero=False)
    asse_y = alt.Axis(labelFontSize=10, tickCount=4)
    tip = ["Data:T", alt.Tooltip("Open:Q", format=".5f"), alt.Tooltip("High:Q", format=".5f"),
           alt.Tooltip("Low:Q", format=".5f"), alt.Tooltip("Close:Q", format=".5f")]
    base = alt.Chart(candele).encode(x=x, tooltip=tip)
    stoppino = base.mark_rule(color="#333333", clip=solo_prezzi).encode(
        y=alt.Y("Low:Q", scale=scala, title=None, axis=asse_y), y2="High:Q")
    # candela rialzista = corpo verde chiaro, ribassista = corpo rosso chiaro (contorno scuro per entrambe)
    corpo = base.mark_bar(size=larghezza, stroke="#333333", strokeWidth=0.6, clip=solo_prezzi).encode(
        y=alt.Y("Open:Q", scale=scala, title=None, axis=asse_y), y2="Close:Q",
        fill=alt.condition("datum.Open <= datum.Close", alt.value("#66bb6a"), alt.value("#ef5350")))
    colori = alt.Scale(domain=["SMA50", "SMA100", "SMA200"], range=list(COLORI_SMA.values()))
    linee = alt.Chart(medie).mark_line(clip=solo_prezzi).encode(
        x=x, y=alt.Y("Valore:Q", scale=scala, title=None, axis=asse_y),
        color=alt.Color("Serie:N", scale=colori, legend=None))
    strati = [stoppino, corpo, linee]
    for nome, valore in (livelli or {}).items():
        dl = pd.DataFrame({"Livello": [f"{nome} giornaliera"], "Valore": [float(valore)]})
        strati.append(alt.Chart(dl).mark_rule(color=COLORI_SMA[nome], strokeDash=[6, 4],
                                              strokeWidth=1.5, clip=solo_prezzi).encode(
            y=alt.Y("Valore:Q", scale=scala, title=None, axis=asse_y),
            tooltip=["Livello:N", alt.Tooltip("Valore:Q", format=".5f")]))
    for x in (sr or []):    # supporti e resistenze: [{nome, valore, tocchi, colore, dash, spessore}]
        dl = pd.DataFrame({"Livello": [x["nome"]], "Valore": [float(x["valore"])], "Tocchi": [int(x["tocchi"])]})
        strati.append(alt.Chart(dl).mark_rule(color=x["colore"], strokeDash=x["dash"],
                                              strokeWidth=x["spessore"], clip=solo_prezzi).encode(
            y=alt.Y("Valore:Q", scale=scala, title=None, axis=asse_y),
            tooltip=["Livello:N", alt.Tooltip("Valore:Q", format=".5f"), "Tocchi:Q"]))
    return alt.layer(*strati).properties(
        height=altezza, background=sfondo,
        title=alt.TitleParams(text=titolo, fontSize=13, anchor="start"))


def grafico(df, n, titolo, sfondo, altezza=170, livelli=None, solo_prezzi=False, sr=None):
    if df.empty or len(df) < 20:
        st.info(f"{titolo}: dati non disponibili.")
        return
    if "Open" not in df.columns:
        st.warning("Per le candele serve la versione aggiornata di analisi.py: caricala su GitHub, "
                   "poi premi \"Aggiorna dati\" (o riavvia l'app).")
        return
    try:
        st.altair_chart(costruisci_grafico(serie_candele(df, n), serie_medie(df, n), sfondo,
                                           titolo, altezza, livelli, solo_prezzi, sr),
                        use_container_width=True)
    except Exception as e:
        st.error(f"Impossibile disegnare il grafico: {e}")


def riepilogo(v):
    righe = []
    for nome, df in (("Giornaliero (D1)", v["d"]), ("Orario (H1)", v["h"])):
        st_sma = sc.stato_sma(df["Close"]) if not df.empty else None
        if st_sma is None:
            righe.append({"Timeframe": nome, "Stato": "dati insufficienti"})
            continue
        ultimo = float(df["Close"].iloc[-1])
        righe.append({"Timeframe": nome, "Stato": st_sma[0], "Chiusura": round(ultimo, 5),
                      "SMA50": round(st_sma[1], 5), "SMA100": round(st_sma[2], 5),
                      "SMA200": round(st_sma[3], 5),
                      "Dist. da SMA200 %": round((ultimo / st_sma[3] - 1) * 100, 2)})
    return pd.DataFrame(righe)


def _sposta(chiave, passo, opzioni):
    k = f"sel_{chiave}"
    corrente = st.session_state.get(k)
    pos = opzioni.index(corrente) if corrente in opzioni else 0
    st.session_state[k] = opzioni[(pos + passo) % len(opzioni)]


def url_tradingview(coppia):
    """Grafico orario della coppia su TradingView. Sull'iPhone il link si apre nell'app TradingView se iOS la
    associa ai link di tradingview.com, altrimenti nel browser (non verificabile da qui)."""
    return f"https://www.tradingview.com/chart/?symbol=FX_IDC%3A{coppia}&interval=60"


def varianti_tradingview(coppia):
    """Collegamenti da provare per aprire la coppia direttamente nell'app TradingView dell'iPhone.
    Nessuno e' documentato da TradingView: servono a scoprire quale funziona sul tuo telefono."""
    sim = f"FX_IDC%3A{coppia}"
    return [("1 · Link web del grafico (come il pulsante)", f"https://www.tradingview.com/chart/?symbol={sim}&interval=60"),
            ("2 · Link web senza «www»", f"https://tradingview.com/chart/?symbol={sim}&interval=60"),
            ("3 · Pagina del simbolo", f"https://www.tradingview.com/symbols/{coppia}/?exchange=FX_IDC"),
            ("4 · Schema dell'app (tradingview://), tentativo", f"tradingview://chart?symbol={sim}&interval=60")]


def livelli_visibili(v, n_h):
    """Quante delle 3 SMA giornaliere cadono nel campo dei prezzi del grafico orario (stessa scala
    del grafico con 'solo prezzi'). None se i dati non bastano."""
    h, d = v["h"], v["d"]
    if h.empty or d.empty or "High" not in h.columns:
        return None
    s_d = sc.stato_sma(d["Close"])
    if s_d is None:
        return None
    finestra = h.iloc[-n_h:]
    basso, alto = float(finestra["Low"].min()), float(finestra["High"].max())
    margine = (alto - basso) * 0.08 or alto * 0.001
    return sum(basso - margine <= x <= alto + margine for x in s_d[1:4])


def scheda_grafici(chiave, rialzista, evidenziate, sfondo):
    stato = "UP" if rialzista else "DOWN"
    nome = "rialzista" if rialzista else "ribassista"
    # ordine a schermo: selettore, grafici, dettagli (le impostazioni sono lette prima, in basso)
    c_sel = st.container()
    c_graf = st.container()
    c_det = st.expander("⚙️ Dettagli e impostazioni")

    with c_det:
        st.write(f"Grafici a candele, **orario** e **giornaliero**, delle coppie con trend daily {nome} "
                 "evidenziate nelle altre schede. Medie mobili: 50 rossa, 100 gialla, 200 verde. Nel grafico orario le linee tratteggiate sono le medie del timeframe giornaliero.")
        altre = st.checkbox(f"Includi anche le altre coppie con trend daily {nome}", key=f"altre_{chiave}")
        n_d = st.slider("Giorni visibili (daily)", 60, 400, 60, key=f"nd_{chiave}")
        n_h = st.slider("Candele visibili (orario)", 48, 800, 80, key=f"nh_{chiave}")
        altezza = st.slider("Altezza di ogni grafico (px)", 120, 400, 300, key=f"alt_{chiave}")
        solo_prezzi = st.checkbox("Scala sui soli prezzi orari (nasconde le SMA giornaliere fuori scala)",
                                  value=True, key=f"solo_{chiave}")
        mostra_sr = st.checkbox("Mostra supporti e resistenze (giornalieri e mensili) nel grafico orario",
                                value=True, key=f"sr_{chiave}")
        min_sma = st.slider("Mostra solo le coppie con almeno N medie giornaliere nel campo dei prezzi "
                            "orari (0 = tutte)", 0, 3, 0, key=f"minsma_{chiave}")
        mostra_ist = st.checkbox("Mostra il segnale di ripartenza a breve termine (sotto l'ora)",
                                 value=True, key=f"ist_{chiave}")
        tf_ist = st.selectbox("Time frame del segnale", list(it.PERIODI), index=2, key=f"tf_{chiave}",
                              format_func=lambda t: it.ETICHETTE[t])
        modo_segnale = st.selectbox("Modo del segnale", list(it.MODI), key=f"modo_{chiave}",
                                    format_func=lambda m: it.MODI[m])
        mult_ver = st.slider("Verifica storica: obiettivo e stop (in ATR)", 0.5, 3.0, 1.0, 0.5, key=f"mult_{chiave}")
        orizz_ver = st.slider("Verifica storica: candele di osservazione", 8, 96, 24, key=f"orz_{chiave}")
        filtro_prezzo = st.checkbox("Filtro sul prezzo: mostra solo le rialziste vicine ai minimi e le ribassiste vicine "
                                    "ai massimi degli ultimi 3 giorni", value=True, key=f"fp_{chiave}")
        modo_prezzo = st.selectbox("Misura del filtro sul prezzo", list(fl.MODI), key=f"mp_{chiave}",
                                   format_func=lambda m: fl.MODI[m])
        soglia_prezzo = st.slider("Soglia del filtro sul prezzo (%): con 'range' = quota del range (20 = 20% più basso/alto)",
                                  0.1, 50.0, 20.0, 0.1, key=f"sp_{chiave}")

    opzioni = list(evidenziate)
    if altre:
        for c in sc.DA_ANALIZZARE:
            d = dati[c]["d"]
            s_sma = sc.stato_sma(d["Close"]) if not d.empty else None
            if c not in evidenziate and s_sma is not None and s_sma[0] == stato:
                opzioni.append(c)
    nascoste = []
    if min_sma > 0:
        visibili = [c for c in opzioni if (livelli_visibili(dati[c], n_h) or 0) >= min_sma]
        nascoste = [c for c in opzioni if c not in visibili]
        opzioni = visibili
    direzione_f = "su" if rialzista else "giu"
    valori_prezzo = {c: fl.misura(dati[c]["h"], modo_prezzo) for c in opzioni}
    nascoste_prezzo = []
    if filtro_prezzo:
        nascoste_prezzo = [c for c in opzioni if not fl.passa(valori_prezzo[c], direzione_f, soglia_prezzo, modo_prezzo)]
        opzioni = [c for c in opzioni if c not in nascoste_prezzo]
        # prima le evidenziate (⭐), e in ciascun gruppo la coppia piu' vicina al minimo/massimo dei 3 giorni
        opzioni.sort(key=lambda c: (c not in evidenziate,
                                    fl.scarto(valori_prezzo[c], direzione_f, soglia_prezzo, modo_prezzo)))
        with c_det:
            st.write(f"**Filtro sul prezzo** · richiesto: {fl.testo_requisito(direzione_f, soglia_prezzo, modo_prezzo)} "
                     f"· mostrate {len(valori_prezzo) - len(nascoste_prezzo)} su {len(valori_prezzo)}")
            if valori_prezzo:
                st.dataframe(pd.DataFrame([{"Coppia": c, "Prezzo rispetto agli ultimi 3 giorni": fl.testo_valore(v, modo_prezzo),
                                            "Mostrata": "✅" if c not in nascoste_prezzo else "—"}
                                           for c, v in sorted(valori_prezzo.items(), key=lambda x: (x[1] is None, x[1]))]),
                             use_container_width=True, hide_index=True)
    if not opzioni:
        with c_sel:
            testo = f"Nessuna coppia {nome} da mostrare in questo momento."
            if filtro_prezzo and nascoste_prezzo:
                testo += (f" Filtro sul prezzo ({fl.testo_requisito(direzione_f, soglia_prezzo, modo_prezzo)}): "
                          f"{len(nascoste_prezzo)} coppie nascoste.")
                vicina = fl.piu_vicina(valori_prezzo, direzione_f, soglia_prezzo, modo_prezzo)
                if vicina:
                    testo += f" La più vicina è {vicina[0]} ({fl.testo_valore(vicina[1], modo_prezzo)})."
            if nascoste:
                testo += f" {len(nascoste)} nascoste per medie giornaliere fuori scala."
            st.info(testo + " Puoi cambiare soglia e criteri in \"Dettagli e impostazioni\".")
        return

    k = f"sel_{chiave}"
    if st.session_state.get(k) not in opzioni:
        st.session_state[k] = opzioni[0]
    with c_sel:
        c_prec, c_scelta, c_succ = st.columns([1, 3, 1])
        c_prec.button("◀", key=f"prec_{chiave}", on_click=_sposta, args=(chiave, -1, opzioni),
                      use_container_width=True)
        c_succ.button("▶", key=f"succ_{chiave}", on_click=_sposta, args=(chiave, 1, opzioni),
                      use_container_width=True)
        scelta = c_scelta.selectbox("Coppia", opzioni, key=k, label_visibility="collapsed",
                                    format_func=lambda c: ("⭐ " if c in evidenziate else "") + c)

    v = dati[scelta]
    sr_righe = []
    if mostra_sr and not v["h"].empty and not v["d"].empty:
        sr_righe = lv.livelli_sr(v["d"], float(v["h"]["Close"].iloc[-1]))
    sr = [dict(nome=f"{x['tipo']} {x['tf']}", valore=x["livello"], tocchi=x["tocchi"], **STILE_SR[x["tf"]])
          for x in sr_righe]
    df_ist, ist, sint, ris_ver = pd.DataFrame(), None, None, None
    if mostra_ist:
        df_ist = carica_intraday(scelta, tf_ist)
        ist = it.segnale(df_ist, "su" if rialzista else "giu", modo_segnale, it.contesto(v["d"]), tf_ist)
        # verifica automatica sullo storico (60 giorni) delle coppie evidenziate + quella mostrata; in cache un'ora
        universo = sorted(set(sorted(evidenziate)[:vf.MAX_COPPIE]) | {scelta})
        with st.spinner("Calcolo l'affidabilità storica del segnale..."):
            ris_ver = vf.verifica_universo(universo, dati, "su" if rialzista else "giu", tf_ist, orizz_ver, mult_ver)
        if ris_ver["risultati"]:
            tab_ver = vf.aggrega(ris_ver["risultati"])
            sint = vf.sintesi(tab_ver, ris_ver["risultati"])
    with c_sel:
        r1, r2 = st.columns([3, 2])
        if mostra_ist:
            r1.caption(it.riassunto(ist, tf_ist, rialzista))
        r2.link_button("📈 TradingView ↗", url_tradingview(scelta), use_container_width=True)
        if mostra_ist and ist is not None:
            st.caption(vf.riga_affidabilita(sint, modo_segnale, ist["punti"]))
        if tassi:
            riga_t = tx.riga_tassi(scelta, tassi)
            if riga_t:
                st.caption(riga_t)
        elif errore_tassi:
            st.caption("🏦 Tassi delle banche centrali non disponibili al momento.")
        with st.expander("🧪 Prova ad aprire la coppia nell'app TradingView"):
            st.caption("Tocca i collegamenti uno alla volta da Safari (non dall'icona sulla schermata Home) e guarda se si "
                       "apre l'app. Dimmi qual è il primo che funziona. Suggerimento: tenendo premuto un link web, se iOS "
                       "mostra «Apri in TradingView», il link è riconosciuto dall'app.")
            for etichetta_t, url_t in varianti_tradingview(scelta):
                st.link_button(etichetta_t, url_t)
    with c_graf:
        sma_d = sc.stato_sma(v["d"]["Close"]) if not v["d"].empty else None
        livelli = ({"SMA50": sma_d[1], "SMA100": sma_d[2], "SMA200": sma_d[3]}
                   if sma_d is not None else None)
        grafico(v["h"], n_h, f"{scelta} · orario", sfondo, altezza, livelli, solo_prezzi, sr)
        grafico(v["d"], n_d, f"{scelta} · giornaliero", sfondo, altezza)
        st.caption("🟥 SMA 50 · 🟨 SMA 100 · 🟩 SMA 200. Linee continue: medie del grafico; tratteggiate "
                   "(solo nell'orario): medie giornaliere, supporti/resistenze giornalieri (blu) e mensili (viola).")
        if mostra_ist:
            verso = "al rialzo" if rialzista else "al ribasso"
            st.write(f"**⚡ Segnale a {it.ETICHETTE[tf_ist]}: ripartenza {verso}**")
            if ist is None:
                st.info("Dati a breve termine non disponibili per questa coppia in questo momento.")
            else:
                st.dataframe(it.tabella_condizioni(ist), use_container_width=True, hide_index=True)
                grafico(df_ist, it.CANDELE_GRAFICO[tf_ist], f"{scelta} · {tf_ist}", sfondo, altezza)
                st.line_chart(it.serie_rsi(df_ist, it.CANDELE_GRAFICO[tf_ist]), height=130)
                if modo_segnale == "avanzato":
                    st.caption("Cinque condizioni nella direzione del trend giornaliero: prezzo su un livello chiave "
                               "(supporto/resistenza o media giornaliera), divergenza dell'RSI, rottura di struttura, "
                               "candela di conferma (hammer/engulfing) e MACD in inversione. Verde = almeno 4 su 5 "
                               "con il livello; giallo = 3 su 5.")
                else:
                    st.caption("Tre condizioni nella direzione del trend giornaliero: RSI(14) rientrato dalla zona "
                               "estrema, istogramma MACD in inversione, rottura dell'ultimo massimo/minimo recente.")
                st.caption("Calcolato sulle sole candele chiuse. Non è una previsione: è un segnale che può dare "
                           "falsi allarmi. Per misurarne l'efficacia usa la verifica sullo storico qui sotto.")
        if mostra_ist and ris_ver is not None:
            with st.expander("📊 Dettaglio della verifica sullo storico (automatica)"):
                if not ris_ver["risultati"]:
                    st.info("Storico non disponibile per le coppie scelte.")
                else:
                    st.caption("Calcolata da sola sugli ultimi 60 giorni e aggiornata ogni ora. Per ogni segnale (a "
                               "candela chiusa) si entra all'apertura della candela successiva: vittoria se il prezzo "
                               "fa +N ATR a favore prima di −N ATR contro, entro il numero di candele scelto nelle "
                               "impostazioni. Se nella stessa candela si toccano entrambi conta la perdita. Si usano "
                               "solo i giorni in cui il trend giornaliero era nella direzione voluta. Il confronto è "
                               "con ingressi a caso nella stessa direzione.")
                    st.write(f"**{len(ris_ver['risultati'])} coppie** · {it.ETICHETTE[tf_ist]} · obiettivo/stop "
                             f"{mult_ver} ATR · {orizz_ver} candele")
                    st.dataframe(tab_ver.drop(columns=["_s", "_k"]).assign(Giudizio=vf.giudizio(tab_ver)).round(2),
                                 use_container_width=True, hide_index=True)
                    if ris_ver["saltate"]:
                        st.caption("Saltate per dati insufficienti: " + ", ".join(ris_ver["saltate"]))
                    st.caption("Successo = vittorie su (vittorie + perdite); ± è il margine di errore al 95%. Una "
                               "differenza dal caso conta solo con almeno 30 eventi. Dati Yahoo indicativi: i "
                               "risultati passati non garantiscono quelli futuri.")
                    st.write("**Segnale avanzato (giallo o più) per fascia oraria**")
                    st.dataframe(vf.per_fascia(ris_ver["risultati"]).round(2), use_container_width=True, hide_index=True)
    with c_det:
        st.dataframe(riepilogo(v), use_container_width=True, hide_index=True)
        if tassi:
            st.caption("Tassi di riferimento delle banche centrali (fonte BIS, aggiornamento settimanale). "
                       "Il differenziale è la differenza tra il tasso della valuta base e quello della quotata: "
                       "positivo = carry a favore di chi compra la coppia. Lo swap che applica il tuo broker è "
                       "diverso: dipende anche dalle sue condizioni.")
            st.dataframe(tx.tabella_tassi(tassi), use_container_width=True, hide_index=True)
        if nascoste:
            st.caption("Nascoste perché le medie giornaliere sono fuori scala: " + ", ".join(nascoste))
        if sr_righe:
            st.caption("Supporti e resistenze principali (anche quelli fuori dal grafico):")
            st.dataframe(pd.DataFrame(sr_righe).rename(columns={
                "tf": "Timeframe", "tipo": "Tipo", "livello": "Livello", "tocchi": "Tocchi",
                "dist_pct": "Distanza %"}), use_container_width=True, hide_index=True)


NOTA_ORDINE = ("Ordinate per durata: in alto la coppia che soddisfa le condizioni da più tempo "
               "(candele orarie, circa 24 al giorno; \"≥\" = almeno quanto lo storico disponibile).")

tab1, tab2, tab3, tab4, tab5, tab6 = st.tabs(
    ["Daily vs Orario", "ADX + RSI", "Volumi", "ADX + Volumi", "Grafici rialzisti", "Grafici ribassisti"])

with tab1:
    st.write("Trend **daily** (SMA 50/100/200) in contrasto con il trend **orario**.")
    st.caption(NOTA_ORDINE)
    pb, rb, err = sc.scan_trend(dati)
    pb, esc_a = macro_filtra(pb, "rialzista")
    rb, esc_b = macro_filtra(rb, "ribassista")
    tabella("Daily rialzista / orario ribassista (possibile pullback)", pb)
    tabella("Daily ribassista / orario rialzista (possibile rimbalzo)", rb)
    escluse_box(esc_a + esc_b)
    errori_box(err)

with tab2:
    st.write("Trend **daily** + forza del trend (ADX) e rientro dell'RSI sull'orario.")
    st.caption(NOTA_ORDINE)
    with st.expander("⚙️ Parametri", expanded=False):
        adx_min = st.slider("ADX minimo (orario)", 5, 50, 25)
        rsi_bassa = st.slider("RSI soglia bassa (pullback rialzista)", 10, 50, 40)
        rsi_alta = st.slider("RSI soglia alta (rimbalzo ribassista)", 50, 90, 60)
        finestra = st.slider("Candele orarie da guardare indietro", 3, 50, 10)
        c1, c2 = st.columns(2)
        rsi_per = c1.number_input("Periodo RSI", 2, 50, 14)
        adx_per = c2.number_input("Periodo ADX", 2, 50, 14)
    lu, co, err = sc.scan_adx_rsi(dati, adx_min, int(rsi_per), int(adx_per),
                                  rsi_bassa, rsi_alta, finestra)
    lu, esc_a = macro_filtra(lu, "rialzista")
    co, esc_b = macro_filtra(co, "ribassista")
    tabella("Candidati rialzisti (daily UP + ADX alto + RSI rientrato dal basso)", lu)
    tabella("Candidati ribassisti (daily DOWN + ADX alto + RSI rientrato dall'alto)", co)
    escluse_box(esc_a + esc_b)
    errori_box(err)

with tab3:
    st.write("Trend **daily** con **volumi orari**: daily rialzista con volumi in calo, "
             "daily ribassista con volumi in aumento.")
    st.caption("Si confronta la media delle candele orarie più recenti con quella del periodo "
               "precedente. " + NOTA_ORDINE)
    with st.expander("⚙️ Parametri", expanded=False):
        c1, c2 = st.columns(2)
        fin_rec = c1.number_input("Candele recenti (24 = 1 giorno)", 6, 120, 24, step=6)
        fin_rif = c2.number_input("Candele di confronto precedenti (120 = 5 giorni)", 24, 480, 120, step=24)
        calo = st.slider("Calo minimo dei volumi (%)", 5, 70, 20)
        aumento = st.slider("Aumento minimo dei volumi (%)", 5, 200, 20)
    vu, vd, err, stima = sc.scan_volumi(dati, int(fin_rec), int(fin_rif), calo, aumento)
    vu, esc_a = macro_filtra(vu, "rialzista")
    vd, esc_b = macro_filtra(vd, "ribassista")
    if stima:
        st.warning("Yahoo Finance non fornisce volumi reali per il forex (sono sempre zero). "
                   "Dove manca il volume uso come **stima** l'ampiezza delle candele orarie "
                   "(High−Low): è correlata all'attività di mercato ma non è un volume vero. "
                   "La colonna \"Fonte\" indica cosa è stato usato.")
    tabella("Daily rialzista con volumi orari in calo", vu)
    tabella("Daily ribassista con volumi orari in aumento", vd)
    escluse_box(esc_a + esc_b)
    errori_box(err)

with tab4:
    st.write("Coppie presenti **sia** nell'analisi ADX + RSI **sia** in quella dei Volumi, "
             "con la stessa direzione del trend daily.")
    st.caption("Usa i parametri impostati nelle schede \"ADX + RSI\" e \"Volumi\" e il filtro macro. "
               "La durata è il tempo in cui valgono entrambe le condizioni. " + NOTA_ORDINE)
    if stima:
        st.warning("Volumi stimati con l'ampiezza delle candele (High−Low), non volumi reali: "
                   "vedi la scheda \"Volumi\".")
    tabella("Rialzisti: daily UP + ADX + RSI + volumi in calo", sc.scan_incrocio(lu, vu))
    tabella("Ribassisti: daily DOWN + ADX + RSI + volumi in aumento", sc.scan_incrocio(co, vd))
    st.caption("Se l'elenco è vuoto, nessuna coppia soddisfa entrambe le analisi in questo momento: "
               "puoi allargare le soglie (ADX minimo, finestra RSI, calo/aumento dei volumi).")

evid_su = sorted({r["Coppia"] for L in (pb, lu, vu) for r in L})
evid_giu = sorted({r["Coppia"] for L in (rb, co, vd) for r in L})

with tab5:
    scheda_grafici("su", True, evid_su, "#e9f6e9")

with tab6:
    scheda_grafici("giu", False, evid_giu, "#fbe9e9")

st.caption("Strumento informativo: non è una raccomandazione di investimento. "
           "Dati Yahoo Finance, possibili ritardi o lacune.")
