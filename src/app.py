"""Interfaccia Streamlit minimale: import file, consultazione pratica.

Struttura (Streamlit rieseguisce lo script dall'alto a ogni interazione):
  1. barra laterale: import dati demo / upload JSON e CSV;
  2. messaggio con l'esito dell'ultima importazione (tenuto in session_state);
  3. consultazione: scelta pratica, totali, partecipanti (servizi e rate), movimenti.
Nessun calcolo qui: tutto arriva da logic.practice_summary.

Avvio: streamlit run src/app.py
"""
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))  # per `import db, logic`
import db  # noqa: E402
import logic  # noqa: E402
from logic import fmt  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

st.set_page_config(page_title="InVibe - Gestionale pratiche", layout="wide")
st.title("InVibe - Gestione pagamenti di gruppo")
# Ad ogni rerun si riapre il DB: i dati persistono su file, non in memoria.
conn = db.connect()  # DB persistente invibe.db


def show_payment_results(results):
    """Mostra l'esito di ogni movimento importato."""
    st.dataframe(pd.DataFrame(results), hide_index=True, width="stretch")


# ---------- Import ----------
# I pulsanti salvano l'esito in st.session_state perché alla pagina successiva
# (rerun) le variabili locali sparirebbero e il messaggio non si vedrebbe.
with st.sidebar:
    st.header("Importazione")
    if st.button("Carica dati demo da data/"):
        st.session_state["demo_msg"] = (
            logic.import_practice_json(conn, (DATA_DIR / "prenotazione_demo_conforme_word.json").read_bytes()),
            logic.import_payments_csv(conn, (DATA_DIR / "movimenti_bancari_demo_conforme_word.csv").read_bytes()),
        )
    json_file = st.file_uploader("Prenotazione (JSON)", type="json")
    if json_file and st.button("Importa pratica"):
        st.session_state["demo_msg"] = (logic.import_practice_json(conn, json_file.getvalue()), None)
    csv_file = st.file_uploader("Movimenti bancari (CSV)", type="csv")
    if csv_file and st.button("Importa bonifici"):
        st.session_state["demo_msg"] = (None, logic.import_payments_csv(conn, csv_file.getvalue()))

# Esito: (stato pratica, esiti bonifici); None dove l'operazione non è stata eseguita.
msg = st.session_state.get("demo_msg")
if msg:
    pratica_status, pay_results = msg
    if pratica_status == "imported":
        st.success("Pratica importata.")
    elif pratica_status == "duplicate":
        st.info("Pratica già presente: nessuna modifica.")
    if pay_results is not None:
        st.subheader("Esito importazione bonifici")
        show_payment_results(pay_results)

# ---------- Consultazione ----------
# Se il DB è vuoto st.stop() interrompe lo script: il resto della pagina non viene disegnato.
practices = db.list_practices(conn)
if not practices:
    st.warning("Nessuna pratica. Usa la barra laterale per importare i dati.")
    st.stop()

practice_id = st.selectbox("Pratica", [p["practice_id"] for p in practices])
s = logic.practice_summary(conn, practice_id)
p, t = s["practice"], s["totals"]

st.header(f"Pratica {p['practice_id']}")
c1, c2, c3, c4 = st.columns(4)
c1.metric("IBAN virtuale", p["virtual_iban"])
c2.metric("Destinazione", p["destination"])
c3.metric("Turno dal", p["start_date"])
c4.metric("Turno al", p["end_date"])

st.subheader("Totali pratica")
c1, c2, c3 = st.columns(3)
c1.metric("Quota totale", fmt(t["quota"]))
c2.metric("Incassato", fmt(t["incassato"]))
c3.metric("Residuo", fmt(t["residuo"]))
st.dataframe(pd.DataFrame([
    {"Rata": n, "Dovuto": fmt(a["due"]), "Incassato": fmt(a["paid"]), "Residuo": fmt(a["residual"])}
    for n, a in sorted(t["rate"].items())
]), hide_index=True, width="stretch")

# Un expander per partecipante: servizi, quota, incassato/residuo e le sue tre rate.
st.subheader("Partecipanti")
for part in s["participants"]:
    pp = part["participant"]
    with st.expander(f"{pp['first_name']} {pp['last_name']} ({pp['participant_id']}) - quota {fmt(part['quota'])}", expanded=True):
        st.dataframe(pd.DataFrame([
            {"Codice": x["code"], "Servizio": x["name"], "Importo": fmt(logic.money(x["amount_eur"]))}
            for x in part["services"]
        ]), hide_index=True, width="stretch")
        c1, c2, c3 = st.columns(3)
        c1.metric("Quota individuale", fmt(part["quota"]))
        c2.metric("Incassato", fmt(part["paid"]))
        c3.metric("Residuo", fmt(part["residual"]))
        st.dataframe(pd.DataFrame([
            {"Rata": r["number"], "Scadenza": r["due_date"], "Dovuto": fmt(r["due"]),
             "Incassato": fmt(r["paid"]), "Residuo": fmt(r["residual"])}
            for r in part["rate"]
        ]), hide_index=True, width="stretch")

st.subheader("Movimenti bancari attribuiti")
st.dataframe(pd.DataFrame([
    {"ID": m["id_movimento"], "Data": m["data_movimento"], "IBAN": m["iban_virtuale"],
     "Importo": fmt(logic.money(m["importo"])), "Causale": m["causale"],
     "Partecipante": m["participant_id"], "Non imputato": fmt(logic.money(m["non_imputato"]))}
    for m in s["payments"]
]), hide_index=True, width="stretch")
