"""Accesso a SQLite: connessione, creazione tabelle e query di lettura/scrittura.

Nessuna logica di business qui (quella sta in logic.py). Gli importi passano
da/verso il DB come stringhe decimali e sono convertiti in Decimal in lettura.
"""
import os
import sqlite3
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = ROOT / "schema.sql"
# Percorso del DB: sovrascrivibile con la variabile d'ambiente INVIBE_DB (usata nei test).
DEFAULT_DB = os.environ.get("INVIBE_DB", str(ROOT / "invibe.db"))


def connect(path: str = DEFAULT_DB) -> sqlite3.Connection:
    """Apre il DB (file persistente), attiva le FK e crea le tabelle se mancano."""
    conn = sqlite3.connect(path)
    # Row permette di leggere le colonne per nome (riga["amount_due"]) invece che per posizione.
    conn.row_factory = sqlite3.Row
    # Le FK in SQLite valgono solo per la connessione corrente: vanno riattivate a ogni apertura.
    conn.execute("PRAGMA foreign_keys = ON")   # FK attive (SQLite le ignora di default)
    conn.execute("PRAGMA journal_mode = WAL")  # lettori e scrittore non si bloccano a vicenda
    # Lo schema usa CREATE TABLE IF NOT EXISTS, quindi eseguirlo a ogni avvio è idempotente
    # e non cancella i dati esistenti (persistenza dopo refresh/riavvio).
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    return conn


# ---------- Scrittura ----------
# Nessuna funzione fa commit: la transazione (`with conn:`) è gestita da logic.py,
# così pratica+partecipanti+servizi+rate vengono salvati tutti insieme o per niente.
# Le query sono parametrizzate (?) per evitare SQL injection.

def insert_practice(conn, practice_id, virtual_iban, destination, start_date, end_date):
    conn.execute(
        "INSERT INTO pratiche VALUES (?,?,?,?,?)",
        (practice_id, virtual_iban, destination, start_date, end_date),
    )


def insert_participant(conn, participant_id, practice_id, first_name, last_name):
    conn.execute(
        "INSERT INTO partecipanti VALUES (?,?,?,?)",
        (participant_id, practice_id, first_name, last_name),
    )


def insert_services(conn, participant_id: str, services: list[tuple[str, str, Decimal]]):
    """Inserimento multiplo (executemany). `services`: lista di (code, name, importo).

    L'importo Decimal viene salvato come stringa ('350.00'), mai come float.
    """
    conn.executemany(
        "INSERT INTO servizi (participant_id, code, name, amount_eur) VALUES (?,?,?,?)",
        [(participant_id, code, name, str(amount)) for code, name, amount in services],
    )


def insert_installments(conn, participant_id: str, rate: list[tuple[int, str, Decimal]]):
    """Inserimento multiplo (executemany). `rate`: lista di (numero, scadenza ISO, importo)."""
    conn.executemany(
        "INSERT INTO rate (participant_id, number, due_date, amount_due) VALUES (?,?,?,?)",
        [(participant_id, number, due, str(amount)) for number, due, amount in rate],
    )


def update_installment_paid(conn, installment_id, amount_paid: Decimal):
    """Imposta il nuovo totale incassato di una rata (valore assoluto, non incremento)."""
    conn.execute("UPDATE rate SET amount_paid=? WHERE id=?", (str(amount_paid), installment_id))


def insert_payment(conn, id_movimento, practice_id, participant_id, data_movimento,
                   iban_virtuale, importo: Decimal, causale, non_imputato: Decimal):
    """Registra il movimento; la PK id_movimento impedisce di inserirlo due volte."""
    conn.execute(
        "INSERT INTO pagamenti VALUES (?,?,?,?,?,?,?,?)",
        (id_movimento, practice_id, participant_id, data_movimento,
         iban_virtuale, str(importo), causale, str(non_imputato)),
    )


def reset_all(conn):
    """Svuota i dati (demo/test). Ordine: prima le tabelle figlie, per rispettare le FK."""
    with conn:
        for table in ("pagamenti", "rate", "servizi", "partecipanti", "pratiche"):
            conn.execute(f"DELETE FROM {table}")


# ---------- Lettura ----------
# Le righe restituite contengono importi come stringhe: chi le usa li converte in Decimal.

def practice_exists(conn, practice_id) -> bool:
    return conn.execute("SELECT 1 FROM pratiche WHERE practice_id=?", (practice_id,)).fetchone() is not None


def payment_exists(conn, id_movimento) -> bool:
    return conn.execute("SELECT 1 FROM pagamenti WHERE id_movimento=?", (id_movimento,)).fetchone() is not None


def list_practices(conn):
    return conn.execute("SELECT * FROM pratiche ORDER BY practice_id").fetchall()


def get_practice(conn, practice_id):
    return conn.execute("SELECT * FROM pratiche WHERE practice_id=?", (practice_id,)).fetchone()


def get_practice_by_iban(conn, iban):
    return conn.execute("SELECT * FROM pratiche WHERE virtual_iban=?", (iban,)).fetchone()


def get_participants(conn, practice_id):
    return conn.execute(
        "SELECT * FROM partecipanti WHERE practice_id=? ORDER BY participant_id", (practice_id,)
    ).fetchall()


def get_services(conn, participant_id):
    return conn.execute(
        "SELECT * FROM servizi WHERE participant_id=? ORDER BY id", (participant_id,)
    ).fetchall()


def get_installments(conn, participant_id):
    """Rate ordinate per numero (= ordine di scadenza), base dell'imputazione."""
    return conn.execute(
        "SELECT * FROM rate WHERE participant_id=? ORDER BY number", (participant_id,)
    ).fetchall()


def get_payments(conn, practice_id):
    return conn.execute(
        "SELECT * FROM pagamenti WHERE practice_id=? ORDER BY data_movimento, id_movimento",
        (practice_id,),
    ).fetchall()
