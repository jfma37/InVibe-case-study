"""Logica di business: import pratica, calcolo rate, import bonifici e imputazione.

Flusso: JSON -> import_practice (quote e rate) -> CSV -> import_payments
(match causale + imputazione a cascata) -> practice_summary (dati per la UI).

REGOLA CRITICA: mai float per i soldi. Tutto è Decimal arrotondato al centesimo
con ROUND_HALF_UP.
"""
import csv
import io
import json
import re
import sqlite3
import unicodedata
from datetime import date
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

try:  # import come pacchetto (pytest, streamlit con src nel path)
    from . import db
except ImportError:  # esecuzione "streamlit run src/app.py"
    import db

# Passo di arrotondamento: due decimali (centesimo).
CENT = Decimal("0.01")
ZERO = Decimal("0.00")


class ValidationError(ValueError):
    """File di input non valido: il messaggio è già pulito e mostrabile all'utente."""


CSV_COLUMNS = ("id_movimento", "data", "iban_virtuale", "importo", "causale")


def _is_iso_date(value) -> bool:
    try:
        date.fromisoformat(str(value))
        return True
    except ValueError:
        return False


def _positive_amount(value, where: str) -> Decimal:
    """Importo > 0 oppure ValidationError (con indicazione di dove)."""
    try:
        amount = money(value)
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError(f"{where}: importo non numerico ({value!r})") from None
    if amount <= ZERO:
        raise ValidationError(f"{where}: l'importo deve essere maggiore di zero")
    return amount


def validate_practice(data) -> None:
    """Validazione preventiva del JSON prenotazione, PRIMA di toccare il DB.

    Controlla campi obbligatori, importi > 0, date ISO, numeri rata e somma
    percentuali == 100. Solleva ValidationError con messaggio leggibile.
    """
    def need(obj, keys, where):
        if not isinstance(obj, dict):
            raise ValidationError(f"{where}: struttura non valida (atteso un oggetto)")
        for k in keys:
            if obj.get(k) in (None, "", []):
                raise ValidationError(f"{where}: campo obbligatorio mancante '{k}'")

    need(data, ("practice_id", "virtual_iban", "destination", "turn", "installments", "participants"), "Pratica")
    need(data["turn"], ("start_date", "end_date"), "Turno")
    for k in ("start_date", "end_date"):
        if not _is_iso_date(data["turn"][k]):
            raise ValidationError(f"Turno: data non valida '{k}' (atteso AAAA-MM-GG)")
    if not isinstance(data["installments"], list) or not isinstance(data["participants"], list):
        raise ValidationError("'installments' e 'participants' devono essere liste")
    numbers, total_pct = set(), Decimal(0)
    for i in data["installments"]:
        need(i, ("number", "percent", "due_date"), "Rata")
        if not _is_iso_date(i["due_date"]):
            raise ValidationError(f"Rata {i['number']}: scadenza non valida (atteso AAAA-MM-GG)")
        if i["number"] in numbers:
            raise ValidationError(f"Rata {i['number']}: numero duplicato")
        numbers.add(i["number"])
        try:
            pct = Decimal(str(i["percent"]))
        except InvalidOperation:
            raise ValidationError(f"Rata {i['number']}: percentuale non numerica") from None
        if pct <= 0:
            raise ValidationError(f"Rata {i['number']}: la percentuale deve essere maggiore di zero")
        total_pct += pct
    if total_pct != 100:
        raise ValidationError(f"Le percentuali delle rate sommano a {total_pct}, devono sommare a 100")
    ids = set()
    for p in data["participants"]:
        need(p, ("participant_id", "first_name", "last_name", "services"), "Partecipante")
        if p["participant_id"] in ids:
            raise ValidationError(f"Partecipante {p['participant_id']}: ID duplicato")
        ids.add(p["participant_id"])
        codes = set()
        for sv in p["services"]:
            need(sv, ("code", "name", "amount_eur"), f"Servizio di {p['participant_id']}")
            if sv["code"] in codes:
                raise ValidationError(f"Partecipante {p['participant_id']}: servizio '{sv['code']}' duplicato")
            codes.add(sv["code"])
            _positive_amount(sv["amount_eur"], f"Servizio {sv['code']} di {p['participant_id']}")


def validate_payment_columns(fieldnames) -> None:
    """Il CSV deve avere tutte le colonne attese (intestazione)."""
    missing = [c for c in CSV_COLUMNS if c not in (fieldnames or [])]
    if missing:
        raise ValidationError("CSV non valido: colonne mancanti " + ", ".join(missing))


def money(value: str | Decimal | int) -> Decimal:
    """Converte in Decimal (da str, mai da float) e arrotonda al centesimo ROUND_HALF_UP."""
    if isinstance(value, float):
        raise TypeError("Importi monetari: vietato float, usare str o Decimal")
    return Decimal(str(value).strip().replace(",", ".")).quantize(CENT, rounding=ROUND_HALF_UP)


def fmt(value: Decimal) -> str:
    """Importo in formato italiano per la UI: '1.234,50 €' (virgola decimale, punto migliaia)."""
    s = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"{s} €"


def fmt_date(iso: str) -> str:
    """'2027-07-12' -> '12/07/2027' (solo visualizzazione: nel DB resta ISO)."""
    y, m, d = iso.split("-")
    return f"{d}/{m}/{y}"


def installment_status(due: Decimal, paid: Decimal) -> str:
    """Stato di una rata: Saldata (residuo 0), Parziale (qualcosa incassato), Da pagare."""
    if due - paid == ZERO:
        return "Saldata"
    return "Parziale" if paid > ZERO else "Da pagare"


def summarize_results(results: list[dict]) -> dict:
    """Conta gli esiti dell'import bonifici per stato (imported/duplicate/unmatched/invalid)."""
    counts = {"imported": 0, "duplicate": 0, "unmatched": 0, "invalid": 0}
    for r in results:
        counts[r["status"]] += 1
    return counts


# ---------- A2: creazione pratica ----------

def split_installments(total: Decimal, percents: list[int | str | Decimal]) -> list[Decimal]:
    """Divide `total` secondo le percentuali.

    Esempio: 450.00 con 40/30/30 -> 180.00, 135.00 e 135.00 (= 450 - 180 - 135).

    Tutte le rate tranne l'ultima sono arrotondate al centesimo; l'ultima è la
    differenza (totale - somme precedenti), così la somma delle rate == quota.
    """
    amounts = []
    # Le prime n-1 rate: totale * percentuale / 100, arrotondato al centesimo (ROUND_HALF_UP).
    # Percentuali convertite via str per non passare da float.
    for p in percents[:-1]:
        amounts.append((total * Decimal(str(p)) / Decimal(100)).quantize(CENT, rounding=ROUND_HALF_UP))
    # Ultima rata per differenza: assorbe l'eventuale arrotondamento, quindi sum(rate) == total.
    amounts.append(total - sum(amounts, ZERO))
    return amounts


def import_practice(conn: sqlite3.Connection, data: dict) -> str:
    """Salva pratica, partecipanti, servizi e rate. Idempotente per practice_id.

    Ritorna 'imported' oppure 'duplicate' (in tal caso il DB non viene toccato,
    quindi i saldi già registrati restano invariati).
    Solleva ValidationError se i dati non sono validi (nessuna scrittura).
    """
    validate_practice(data)  # prima di qualsiasi scrittura
    # Idempotenza: se la pratica esiste già non si tocca nulla (saldi già registrati inclusi).
    if db.practice_exists(conn, data["practice_id"]):
        return "duplicate"
    # Si ordinano per numero: l'ordine delle rate nel JSON non è garantito.
    installments = sorted(data["installments"], key=lambda i: i["number"])
    percents = [i["percent"] for i in installments]
    with conn:  # transazione unica: o tutto o niente
        t = data["turn"]
        db.insert_practice(conn, data["practice_id"], data["virtual_iban"],
                           data["destination"], t["start_date"], t["end_date"])
        for p in data["participants"]:
            db.insert_participant(conn, p["participant_id"], data["practice_id"],
                                  p["first_name"], p["last_name"])
            services = [(sv["code"], sv["name"], money(sv["amount_eur"])) for sv in p["services"]]
            db.insert_services(conn, p["participant_id"], services)
            total = sum((a for _, _, a in services), ZERO)  # quota = somma dei servizi
            # Abbina ogni rata del JSON (scadenza) all'importo calcolato nello stesso ordine.
            rate = [(i["number"], i["due_date"], amount)
                    for i, amount in zip(installments, split_installments(total, percents))]
            db.insert_installments(conn, p["participant_id"], rate)
    return "imported"


def import_practice_json(conn: sqlite3.Connection, content: str | bytes) -> str:
    """Come import_practice ma da testo JSON; JSON illeggibile -> ValidationError."""
    try:
        data = json.loads(content)
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise ValidationError("JSON non valido: il file non è leggibile come JSON") from None
    return import_practice(conn, data)


# ---------- A3: bonifici ----------

def _norm(text: str) -> str:
    """Minuscolo, senza accenti/punteggiatura, spazi singoli: matching robusto.

    Es.: "CASE-1001  Mario  Rossi" -> "case 1001 mario rossi".
    """
    # NFKD separa lettere e accenti; encode("ascii","ignore") scarta gli accenti (è -> e).
    text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode()
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", text.lower())).strip()


def match_participant(conn: sqlite3.Connection, practice_id: str, causale: str) -> sqlite3.Row | None:
    """Trova il partecipante dalla causale.

    La causale deve contenere practice_id, nome e cognome (case-insensitive, in
    qualsiasi ordine). Se zero o più di un partecipante combacia -> None
    (meglio non imputare che imputare alla persona sbagliata).
    """
    # Spazi ai bordi: il confronto è per parola intera (evita che "Rossi" combaci dentro "Rossini").
    text = f" {_norm(causale)} "
    if f" {_norm(practice_id)} " not in text:
        return None
    # Il partecipante deve avere sia nome sia cognome nella causale.
    found = [
        p for p in db.get_participants(conn, practice_id)
        if f" {_norm(p['first_name'])} " in text and f" {_norm(p['last_name'])} " in text
    ]
    # Esattamente un candidato, altrimenti None (omonimi/ambiguità -> non si indovina).
    return found[0] if len(found) == 1 else None


def allocate_payment(conn: sqlite3.Connection, participant_id: str, amount: Decimal) -> Decimal:
    """Imputa `amount` alle rate in ordine di scadenza; ritorna l'eccedenza non imputata.

    A cascata: si salda prima la rata 1; quel che avanza passa alla 2, poi alla 3.
    """
    remaining = amount  # quota del bonifico ancora da distribuire
    for r in db.get_installments(conn, participant_id):
        if remaining <= ZERO:
            break
        due_left = Decimal(r["amount_due"]) - Decimal(r["amount_paid"])  # residuo della rata
        take = min(due_left, remaining)  # non si paga più del residuo della rata
        if take > ZERO:
            db.update_installment_paid(conn, r["id"], Decimal(r["amount_paid"]) + take)
            remaining -= take
    return remaining


def import_payments(conn: sqlite3.Connection, rows) -> list[dict]:
    """Importa righe CSV (dict). Ritorna un esito per ogni movimento.

    Stati: 'imported', 'duplicate' (id_movimento già presente, ignorato),
    'unmatched' (pratica/partecipante non riconosciuti, non registrato),
    'invalid' (importo/data non validi).
    """
    results = []
    # Transazione unica sull'intero file: se qualcosa va storto (eccezione) non
    # resta nessun movimento a meta'. Le righe scartate (unmatched/invalid) non sono errori.
    with conn:
        _import_rows(conn, rows, results)
    return results


def _import_rows(conn: sqlite3.Connection, rows, results: list[dict]) -> None:
    for row in rows:
        mid = (row.get("id_movimento") or "").strip()
        res = {"id_movimento": mid, "status": "", "detail": ""}
        results.append(res)
        # Validazione riga: id e data obbligatori, importo > 0 (riga scartata, il file prosegue).
        if not mid:
            res.update(status="invalid", detail="id_movimento mancante")
            continue
        if not _is_iso_date((row.get("data") or "").strip()):
            res.update(status="invalid", detail="data non valida (atteso AAAA-MM-GG)")
            continue
        # Idempotenza: un movimento già importato non viene riapplicato (niente doppio incasso).
        if db.payment_exists(conn, mid):
            res["status"] = "duplicate"
            continue
        try:
            importo = _positive_amount(row.get("importo"), "importo")
        except ValidationError as e:  # mancante, non numerico o <= 0
            res.update(status="invalid", detail=str(e))
            continue
        # 1) L'IBAN virtuale individua la pratica; 2) la causale individua il partecipante.
        pratica = db.get_practice_by_iban(conn, (row.get("iban_virtuale") or "").strip())
        if pratica is None:
            res.update(status="unmatched", detail="IBAN virtuale sconosciuto")
            continue
        part = match_participant(conn, pratica["practice_id"], row.get("causale") or "")
        if part is None:
            res.update(status="unmatched", detail="partecipante non riconosciuto dalla causale")
            continue
        # pagamento + aggiornamento rate: stessa transazione del file
        excess = allocate_payment(conn, part["participant_id"], importo)
        db.insert_payment(conn, mid, pratica["practice_id"], part["participant_id"],
                          row["data"].strip(), row["iban_virtuale"].strip(), importo,
                          row["causale"], excess)
        res["status"] = "imported"
        if excess > ZERO:
            res["detail"] = f"eccedenza non imputata: {fmt(excess)}"


def import_payments_csv(conn: sqlite3.Connection, content: str | bytes) -> list[dict]:
    """Importa il CSV dei movimenti; intestazione/codifica errate -> ValidationError."""
    if isinstance(content, bytes):
        try:
            content = content.decode("utf-8-sig")  # utf-8-sig elimina l'eventuale BOM di Excel
        except UnicodeDecodeError:
            raise ValidationError("CSV non valido: codifica non UTF-8") from None
    reader = csv.DictReader(io.StringIO(content))
    validate_payment_columns(reader.fieldnames)  # prima di toccare il DB
    return import_payments(conn, reader)


# ---------- A4: riepiloghi per la UI ----------

def practice_summary(conn: sqlite3.Connection, practice_id: str) -> dict:
    """Costruisce tutti i dati da mostrare: partecipanti, rate, totali di pratica.

    Nulla è salvato: residui e totali sono calcolati qui sommando quote e rate individuali.
    """
    pratica = db.get_practice(conn, practice_id)
    participants = []
    totals = {"quota": ZERO, "incassato": ZERO, "residuo": ZERO, "rate": {}}
    for p in db.get_participants(conn, practice_id):
        services = db.get_services(conn, p["participant_id"])
        rate = []
        for r in db.get_installments(conn, p["participant_id"]):
            due, paid = Decimal(r["amount_due"]), Decimal(r["amount_paid"])
            rate.append({"number": r["number"], "due_date": r["due_date"],
                         "due": due, "paid": paid, "residual": due - paid})
            # Totale di pratica per rata = somma delle rate omonime di tutti i partecipanti.
            agg = totals["rate"].setdefault(r["number"], {"due": ZERO, "paid": ZERO, "residual": ZERO})
            agg["due"] += due
            agg["paid"] += paid
            agg["residual"] += due - paid
        quota = sum((Decimal(s["amount_eur"]) for s in services), ZERO)
        incassato = sum((r["paid"] for r in rate), ZERO)
        participants.append({"participant": p, "services": services, "quota": quota,
                             "paid": incassato, "residual": quota - incassato, "rate": rate})
        totals["quota"] += quota
        totals["incassato"] += incassato
    totals["residuo"] = totals["quota"] - totals["incassato"]
    return {"practice": pratica, "participants": participants, "totals": totals,
            "payments": db.get_payments(conn, practice_id)}
