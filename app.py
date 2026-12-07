import time

import pandas as pd
import streamlit as st

import scanner as sc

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


def tabella(titolo, righe, ordina, per_abs=False):
    st.subheader(f"{titolo} ({len(righe)})")
    if not righe:
        st.info("Nessuna coppia soddisfa le condizioni.")
        return
    df = pd.DataFrame(righe)
    key = (lambda s: s.abs()) if per_abs else None
    df = df.sort_values(ordina, key=key, ascending=False).reset_index(drop=True)
    st.dataframe(df, use_container_width=True, hide_index=True)


def errori_box(errori):
    if errori:
        with st.expander(f"Dati non disponibili per {len(errori)} coppie"):
            st.write(", ".join(sorted(set(errori))))


tab1, tab2 = st.tabs(["Daily vs Orario", "ADX + RSI"])

with tab1:
    st.write("Trend **daily** (SMA 50/100/200) in contrasto con il trend **orario**.")
    pb, rb, err = sc.scan_trend(dati)
    tabella("Daily rialzista / orario ribassista (possibile pullback)", pb,
            "Dist. 50-200 D1 %", per_abs=True)
    tabella("Daily ribassista / orario rialzista (possibile rimbalzo)", rb,
            "Dist. 50-200 D1 %", per_abs=True)
    errori_box(err)

with tab2:
    st.write("Trend **daily** + forza del trend (ADX) e rientro dell'RSI sull'orario.")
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
    tabella("Candidati rialzisti (daily UP + ADX alto + RSI rientrato dal basso)",
            lu, "ADX H1")
    tabella("Candidati ribassisti (daily DOWN + ADX alto + RSI rientrato dall'alto)",
            co, "ADX H1")
    errori_box(err)

st.caption("Strumento informativo: non è una raccomandazione di investimento. "
           "Dati Yahoo Finance, possibili ritardi o lacune.")
