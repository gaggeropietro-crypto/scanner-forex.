import time

import altair as alt
import pandas as pd
import streamlit as st

import analisi as sc

st.set_page_config(page_title="Scanner Forex", page_icon="📈", layout="wide")
st.title("📈 Scanner Forex")


@st.cache_data(ttl=900, show_spinner=False)
def carica_dati():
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


def serie_grafico(df, n):
    """Prezzo + SMA 50/100/200 (calcolate su tutto lo storico), ultime n candele, formato lungo."""
    close = df["Close"]
    out = pd.DataFrame({"Prezzo": close,
                        "SMA50": close.rolling(50).mean(),
                        "SMA100": close.rolling(100).mean(),
                        "SMA200": close.rolling(200).mean()}).iloc[-n:]
    idx = pd.DatetimeIndex(out.index)
    if idx.tz is not None:
        idx = idx.tz_localize(None)
    out.index = idx
    out.index.name = "Data"
    return out.reset_index().melt("Data", var_name="Serie", value_name="Valore").dropna()


def costruisci_grafico(lungo):
    colori = alt.Scale(domain=["Prezzo", "SMA50", "SMA100", "SMA200"],
                       range=["#444444", "#d62728", "#f2c200", "#2ca02c"])
    return (alt.Chart(lungo).mark_line()
            .encode(x=alt.X("Data:T", title=None),
                    y=alt.Y("Valore:Q", scale=alt.Scale(zero=False), title=None),
                    color=alt.Color("Serie:N", scale=colori,
                                    legend=alt.Legend(orient="bottom", title=None)),
                    tooltip=["Data:T", "Serie:N", alt.Tooltip("Valore:Q", format=".5f")])
            .properties(height=320))


def grafico(df, n, titolo):
    st.subheader(titolo)
    if df.empty or len(df) < 20:
        st.info("Dati non disponibili per questa coppia.")
        return
    st.altair_chart(costruisci_grafico(serie_grafico(df, n)), use_container_width=True)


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


NOTA_ORDINE = ("Ordinate per durata: in alto la coppia che soddisfa le condizioni da più tempo "
               "(candele orarie, circa 24 al giorno; \"≥\" = almeno quanto lo storico disponibile).")

tab1, tab2, tab3, tab4, tab5 = st.tabs(["Daily vs Orario", "ADX + RSI", "Volumi", "ADX + Volumi", "Grafici"])

with tab1:
    st.write("Trend **daily** (SMA 50/100/200) in contrasto con il trend **orario**.")
    st.caption(NOTA_ORDINE)
    pb, rb, err = sc.scan_trend(dati)
    tabella("Daily rialzista / orario ribassista (possibile pullback)", pb)
    tabella("Daily ribassista / orario rialzista (possibile rimbalzo)", rb)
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
    tabella("Candidati rialzisti (daily UP + ADX alto + RSI rientrato dal basso)", lu)
    tabella("Candidati ribassisti (daily DOWN + ADX alto + RSI rientrato dall'alto)", co)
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
    if stima:
        st.warning("Yahoo Finance non fornisce volumi reali per il forex (sono sempre zero). "
                   "Dove manca il volume uso come **stima** l'ampiezza delle candele orarie "
                   "(High−Low): è correlata all'attività di mercato ma non è un volume vero. "
                   "La colonna \"Fonte\" indica cosa è stato usato.")
    tabella("Daily rialzista con volumi orari in calo", vu)
    tabella("Daily ribassista con volumi orari in aumento", vd)
    errori_box(err)

with tab4:
    st.write("Coppie presenti **sia** nell'analisi ADX + RSI **sia** in quella dei Volumi, "
             "con la stessa direzione del trend daily.")
    st.caption("Usa i parametri impostati nelle schede \"ADX + RSI\" e \"Volumi\". "
               "La durata è il tempo in cui valgono entrambe le condizioni. " + NOTA_ORDINE)
    if stima:
        st.warning("Volumi stimati con l'ampiezza delle candele (High−Low), non volumi reali: "
                   "vedi la scheda \"Volumi\".")
    tabella("Rialzisti: daily UP + ADX + RSI + volumi in calo", sc.scan_incrocio(lu, vu))
    tabella("Ribassisti: daily DOWN + ADX + RSI + volumi in aumento", sc.scan_incrocio(co, vd))
    st.caption("Se l'elenco è vuoto, nessuna coppia soddisfa entrambe le analisi in questo momento: "
               "puoi allargare le soglie (ADX minimo, finestra RSI, calo/aumento dei volumi).")

with tab5:
    st.write("Grafico **orario** e **giornaliero** con le medie mobili 50 (rossa), 100 (gialla) e 200 (verde). "
             "Le coppie evidenziate nelle altre schede sono in cima all'elenco, segnate con ⭐.")
    evidenziate = sorted({r["Coppia"] for L in (pb, rb, lu, co, vu, vd) for r in L})
    altre = [c for c in sc.DA_ANALIZZARE if c not in evidenziate]
    scelta = st.selectbox("Coppia", evidenziate + altre,
                          format_func=lambda c: ("⭐ " if c in evidenziate else "") + c)
    c1, c2 = st.columns(2)
    n_d = c1.slider("Giorni visibili (daily)", 60, 400, 250)
    n_h = c2.slider("Candele visibili (orario)", 100, 800, 300)
    v = dati[scelta]
    st.dataframe(riepilogo(v), use_container_width=True, hide_index=True)
    grafico(v["h"], n_h, f"{scelta} · orario")
    grafico(v["d"], n_d, f"{scelta} · giornaliero")

st.caption("Strumento informativo: non è una raccomandazione di investimento. "
           "Dati Yahoo Finance, possibili ritardi o lacune.")
