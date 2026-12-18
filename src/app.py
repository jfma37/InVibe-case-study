"""Interfaccia Streamlit minimale: import file, consultazione pratica.

Struttura (Streamlit rieseguisce lo script dall'alto a ogni interazione):
  1. barra laterale: import dati demo / upload JSON e CSV / reset;
  2. banner con l'esito dell'ultima importazione (tenuto in session_state);
  3. consultazione: scelta pratica, totali, partecipanti (servizi e rate), movimenti.
Nessun calcolo qui: tutto arriva da logic.py (importi sempre Decimal).

Avvio: streamlit run src/app.py
"""
import sys
from decimal import Decimal
from pathlib import Path

import pandas as pd
import streamlit as st

sys.path.insert(0, str(Path(__file__).resolve().parent))  # per `import db, logic`
import db  # noqa: E402
import logic  # noqa: E402
from logic import fmt, fmt_date, installment_status  # noqa: E402

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

st.set_page_config(page_title="InVibe - Gestionale Pratiche", layout="wide")
st.title("InVibe - Gestione pagamenti di gruppo")
# Ad ogni rerun si riapre il DB: i dati persistono su file, non in memoria.
conn = db.connect()  # DB persistente invibe.db


STATUS_ICON = {"Saldata": "🟢 Saldata", "Parziale": "🟡 Parziale", "Da pagare": "🔴 Da pagare"}


def status_label(due, paid):
    """Stato rata con indicatore colorato (solo visualizzazione)."""
    return STATUS_ICON[installment_status(due, paid)]


def show_table(rows):
    """Tabella a tutta larghezza senza indice."""
    st.dataframe(pd.DataFrame(rows), hide_index=True, width="stretch")


def show_import_banner(msg):
    """Banner di riepilogo dopo un'importazione: importati / duplicati / non abbinati."""
    pratica_status, pay_results = msg
    if pratica_status == "imported":
        st.success("Pratica importata (1 nuova pratica).")
    elif pratica_status == "duplicate":
        st.info("Pratica già presente: duplicato ignorato, nessuna modifica.")
    if pay_results is not None:
        c = logic.summarize_results(pay_results)
        text = (f"Bonifici: {c['imported']} importati, {c['duplicate']} duplicati ignorati, "
                f"{c['unmatched']} non abbinati, {c['invalid']} non validi.")
        (st.warning if c["unmatched"] or c["invalid"] else st.success)(text)
        if c["unmatched"] or c["invalid"]:  # dettaglio solo se serve intervento manuale
            show_table([r for r in pay_results if r["status"] in ("unmatched", "invalid")])


def run_import(practice_json=None, payments_csv=None):
    """Esegue gli import richiesti e salva esito o errore in session_state.

    Un file non valido (ValidationError) mostra un messaggio pulito e non scrive nulla.
    """
    st.session_state.pop("import_error", None)
    try:
        status = logic.import_practice_json(conn, practice_json) if practice_json is not None else None
        results = logic.import_payments_csv(conn, payments_csv) if payments_csv is not None else None
        st.session_state["import_msg"] = (status, results)
    except logic.ValidationError as e:
        st.session_state.pop("import_msg", None)
        st.session_state["import_error"] = str(e)


# ---------- Import (barra laterale) ----------
# L'esito va in st.session_state: al rerun le variabili locali sparirebbero.
with st.sidebar:
    st.header("Importazione")
    if st.button("Carica dati demo da data/"):
        run_import((DATA_DIR / "prenotazione_demo_conforme_word.json").read_bytes(),
                   (DATA_DIR / "movimenti_bancari_demo_conforme_word.csv").read_bytes())
    st.divider()  # sopra: caricamento rapido demo; sotto: import manuale
    st.caption("Import manuale")
    json_file = st.file_uploader("Prenotazione (JSON)", type="json")
    if json_file and st.button("Importa pratica"):
        run_import(practice_json=json_file.getvalue())
    csv_file = st.file_uploader("Movimenti bancari (CSV)", type="csv")
    if csv_file and st.button("Importa bonifici"):
        run_import(payments_csv=csv_file.getvalue())
    st.divider()
    # In fondo alla sidebar: azzera il DB locale per rifare la demo da zero.
    if st.button("Reset demo (svuota DB)"):
        db.reset_all(conn)
        st.session_state.pop("import_msg", None)
        st.session_state.pop("import_error", None)
        st.rerun()

if st.session_state.get("import_error"):
    st.error("Importazione annullata: " + st.session_state["import_error"])
if st.session_state.get("import_msg"):
    show_import_banner(st.session_state["import_msg"])

# ---------- Consultazione ----------
# Se il DB è vuoto st.stop() interrompe lo script: il resto non viene disegnato.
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
c3.metric("Turno dal", fmt_date(p["start_date"]))
c4.metric("Turno al", fmt_date(p["end_date"]))

st.subheader("Totali pratica")
with st.container(border=True):
    c1, c2, c3 = st.columns(3)
    c1.metric("Quota totale", fmt(t["quota"]))
    c2.metric("Incassato", fmt(t["incassato"]))
    c3.metric("Residuo", fmt(t["residuo"]))
    # Percentuale incassata (Decimal; solo il valore passato a st.progress diventa float, è un dato grafico)
    pct = (t["incassato"] * 100 / t["quota"]) if t["quota"] else Decimal(0)
    st.markdown(f"**Incassato: {pct:.1f}%**".replace(".", ",") + f" ({fmt(t['incassato'])} su {fmt(t['quota'])})")
    st.progress(min(float(pct) / 100, 1.0))
show_table([
    {"Rata": n, "Dovuto": fmt(a["due"]), "Incassato": fmt(a["paid"]), "Residuo": fmt(a["residual"]),
     "Stato": status_label(a["due"], a["paid"])}
    for n, a in sorted(t["rate"].items())
])

# Schede partecipante affiancate su 2 colonne (meno scroll): servizi, quota, incassato/residuo, rate.
st.subheader("Partecipanti")
cols = st.columns(2)
for idx, part in enumerate(s["participants"]):
    pp = part["participant"]
    with cols[idx % 2], st.container(border=True):
        st.markdown(f"**{pp['first_name']} {pp['last_name']}** ({pp['participant_id']})")
        show_table([
            {"Codice": x["code"], "Servizio": x["name"], "Importo": fmt(logic.money(x["amount_eur"]))}
            for x in part["services"]
        ])
        c1, c2, c3 = st.columns(3)
        c1.metric("Quota", fmt(part["quota"]))
        c2.metric("Incassato", fmt(part["paid"]))
        c3.metric("Residuo", fmt(part["residual"]))
        show_table([
            {"Rata": r["number"], "Scadenza": fmt_date(r["due_date"]), "Dovuto": fmt(r["due"]),
             "Incassato": fmt(r["paid"]), "Residuo": fmt(r["residual"]),
             "Stato": status_label(r["due"], r["paid"])}
            for r in part["rate"]
        ])

st.subheader("Movimenti bancari attribuiti")
show_table([
    {"ID": m["id_movimento"], "Data": fmt_date(m["data_movimento"]), "IBAN": m["iban_virtuale"],
     "Importo": fmt(logic.money(m["importo"])), "Causale": m["causale"],
     "Partecipante": m["participant_id"], "Non imputato": fmt(logic.money(m["non_imputato"]))}
    for m in s["payments"]
])
