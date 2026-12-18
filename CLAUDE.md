# CLAUDE.md - istruzioni per modifiche live

Prototipo InVibe (case study): import prenotazione JSON, rate 40/30/30, import bonifici CSV, consultazione Streamlit.

## Comandi
- `pip install -r requirements.txt`
- `pytest` (deve restare 100% verde)
- `streamlit run src/app.py`

## Mappa del codice
- `schema.sql`: tabelle SQLite (importi come TEXT decimale).
- `src/db.py`: solo accesso al DB (nessuna logica). DB file `invibe.db` (env `INVIBE_DB` per cambiarlo).
- `src/logic.py`: `import_practice`, `split_installments` (rate), `match_participant` + `allocate_payment` + `import_payments` (bonifici), `practice_summary` (dati UI).
- `src/app.py`: UI Streamlit, nessun calcolo.
- `tests/test_logic.py`: valori attesi esatti sui dati in `data/`.

## Regole
- Mai `float` per i soldi: `Decimal` + `ROUND_HALF_UP` al centesimo (`logic.money`).
- Ultima rata = quota - rate precedenti (mai calcolata con la percentuale).
- Import idempotenti: `practice_id` e `id_movimento` già presenti vengono ignorati.
- Imputazione bonifici: rate in ordine di numero/scadenza; eccedenza oltre l'ultima rata in `pagamenti.non_imputato`.
- Bonifici non riconoscibili (IBAN/causale) non vengono registrati: esito `unmatched`.
- Ogni modifica a logica/schema: aggiornare o aggiungere un test e rilanciare `pytest`.
- Commenti in italiano nei file per spiegare il codice; cambiamenti minimi e mirati.

## Commenti e risparmio token
- Commenti in italiano, concisi, solo nei punti chiave (perche', non cosa); docstring brevi su ogni funzione pubblica.
- Non rileggere file gia' visti e non rieseguire l'intera suite se nulla e' cambiato; dopo un fallimento rilancia solo i test falliti.
- Output e spiegazioni brevi: solo quello che serve alla richiesta.
- Formati UI: importi `1.234,50 €`, date `GG/MM/AAAA` (solo a video; nel DB importi testo decimale e date ISO). Stato rata: Saldata / Parziale / Da pagare.
- Import JSON/CSV in transazione atomica (`with conn:`); `db.reset_all` svuota i dati (pulsante "Reset demo").
