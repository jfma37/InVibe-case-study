"""Test su dati demo e casi limite. Ogni test usa un DB SQLite temporaneo."""
import sys
from decimal import Decimal as D
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import db  # noqa: E402
import logic  # noqa: E402

DATA = ROOT / "data"
JSON_FILE = DATA / "prenotazione_demo_conforme_word.json"
CSV_FILE = DATA / "movimenti_bancari_demo_conforme_word.csv"


@pytest.fixture
def conn(tmp_path):
    c = db.connect(str(tmp_path / "test.db"))
    yield c
    c.close()


@pytest.fixture
def loaded(conn):
    logic.import_practice_json(conn, JSON_FILE.read_text(encoding="utf-8"))
    logic.import_payments_csv(conn, CSV_FILE.read_text(encoding="utf-8"))
    return logic.practice_summary(conn, "CASE-1001")


def by_name(summary, last_name):
    return next(p for p in summary["participants"] if p["participant"]["last_name"] == last_name)


def rate_values(p, key):
    return [r[key] for r in p["rate"]]


def test_practice_header(loaded):
    assert loaded["practice"]["practice_id"] == "CASE-1001"
    assert loaded["practice"]["virtual_iban"] == "DEMO-IBAN-1001"


def test_mario_rossi(loaded):
    p = by_name(loaded, "Rossi")
    assert p["quota"] == D("450.00")
    assert rate_values(p, "due") == [D("180.00"), D("135.00"), D("135.00")]
    assert p["paid"] == D("150.00") and p["residual"] == D("300.00")
    assert rate_values(p, "paid") == [D("150.00"), D("0.00"), D("0.00")]
    assert rate_values(p, "residual") == [D("30.00"), D("135.00"), D("135.00")]


def test_giulia_bianchi(loaded):
    p = by_name(loaded, "Bianchi")
    assert p["quota"] == D("350.00")
    assert rate_values(p, "due") == [D("140.00"), D("105.00"), D("105.00")]
    assert p["paid"] == D("100.00") and p["residual"] == D("250.00")
    assert rate_values(p, "paid") == [D("100.00"), D("0.00"), D("0.00")]
    assert rate_values(p, "residual") == [D("40.00"), D("105.00"), D("105.00")]


def test_practice_totals(loaded):
    t = loaded["totals"]
    assert t["quota"] == D("800.00")
    assert t["incassato"] == D("250.00") and t["residuo"] == D("550.00")
    assert [t["rate"][n]["due"] for n in (1, 2, 3)] == [D("320.00"), D("240.00"), D("240.00")]
    assert t["rate"][1]["paid"] == D("250.00") and t["rate"][1]["residual"] == D("70.00")
    assert t["rate"][2]["paid"] == D("0.00") and t["rate"][2]["residual"] == D("240.00")
    assert t["rate"][3]["paid"] == D("0.00") and t["rate"][3]["residual"] == D("240.00")
    # i due bonifici risultano attribuiti
    assert [x["id_movimento"] for x in loaded["payments"]] == ["TX-001", "TX-002"]


def test_idempotent_reimport(conn, loaded):
    before = logic.practice_summary(conn, "CASE-1001")["totals"]
    assert logic.import_practice_json(conn, JSON_FILE.read_text(encoding="utf-8")) == "duplicate"
    res = logic.import_payments_csv(conn, CSV_FILE.read_text(encoding="utf-8"))
    assert [r["status"] for r in res] == ["duplicate", "duplicate"]
    after = logic.practice_summary(conn, "CASE-1001")
    assert after["totals"] == before
    assert len(after["payments"]) == 2
    assert conn.execute("SELECT COUNT(*) FROM rate").fetchone()[0] == 6


def test_last_installment_by_difference():
    # 100.01 * 40% = 40.004 -> 40.00 ; 30% = 30.003 -> 30.00 ; ultima = 30.01
    parts = logic.split_installments(D("100.01"), [40, 30, 30])
    assert parts == [D("40.00"), D("30.00"), D("30.01")]
    assert sum(parts) == D("100.01")


def test_round_half_up():
    assert logic.money("0.125") == D("0.13")
    assert logic.money("2.675") == D("2.68")  # con float darebbe 2.67
    with pytest.raises(TypeError):
        logic.money(1.5)


def test_overpayment_spills_over_then_excess(conn, loaded):
    # Giulia: rata1 resta 40.00 -> pagando 200.00 salda rata1 (40) e rata2 (105), 55 su rata3
    rows = [{"id_movimento": "TX-9", "data": "2026-12-01", "iban_virtuale": "DEMO-IBAN-1001",
             "importo": "200.00", "causale": "case-1001 GIULIA bianchi"}]
    assert logic.import_payments(conn, rows)[0]["status"] == "imported"
    p = by_name(logic.practice_summary(conn, "CASE-1001"), "Bianchi")
    assert rate_values(p, "paid") == [D("140.00"), D("105.00"), D("55.00")]
    # ulteriore bonifico oltre il totale: 50 residui su rata3, 100 non imputati
    rows = [{"id_movimento": "TX-10", "data": "2026-12-02", "iban_virtuale": "DEMO-IBAN-1001",
             "importo": "150.00", "causale": "CASE-1001 Giulia Bianchi"}]
    res = logic.import_payments(conn, rows)[0]
    assert "100,00" in res["detail"]  # formato italiano
    p = by_name(logic.practice_summary(conn, "CASE-1001"), "Bianchi")
    assert p["residual"] == D("0.00")
    assert conn.execute("SELECT non_imputato FROM pagamenti WHERE id_movimento='TX-10'").fetchone()[0] == "100.00"


@pytest.mark.parametrize("iban,causale", [
    ("DEMO-IBAN-9999", "CASE-1001 Mario Rossi"),   # IBAN sconosciuto
    ("DEMO-IBAN-1001", "CASE-1001 Luca Verdi"),    # partecipante sconosciuto
    ("DEMO-IBAN-1001", "Mario Rossi"),             # manca il practice_id
    ("DEMO-IBAN-1001", "CASE-1001 Rossi"),         # manca il nome
])
def test_unmatched_not_registered(conn, loaded, iban, causale):
    rows = [{"id_movimento": "TX-X", "data": "2026-12-01", "iban_virtuale": iban,
             "importo": "10.00", "causale": causale}]
    assert logic.import_payments(conn, rows)[0]["status"] == "unmatched"
    assert not db.payment_exists(conn, "TX-X")
    assert logic.practice_summary(conn, "CASE-1001")["totals"]["incassato"] == D("250.00")


def test_invalid_amount(conn, loaded):
    rows = [{"id_movimento": "TX-Y", "data": "2026-12-01", "iban_virtuale": "DEMO-IBAN-1001",
             "importo": "abc", "causale": "CASE-1001 Mario Rossi"}]
    assert logic.import_payments(conn, rows)[0]["status"] == "invalid"


def test_overpayment_rata1_to_rata2(conn, loaded):
    # Mario: rata1 ha 30.00 residui. Un bonifico da 100.00 salda la rata1 (30.00)
    # e i 70.00 restanti passano alla rata2.
    rows = [{"id_movimento": "TX-11", "data": "2026-12-03", "iban_virtuale": "DEMO-IBAN-1001",
             "importo": "100.00", "causale": "CASE-1001 Mario Rossi"}]
    assert logic.import_payments(conn, rows)[0]["status"] == "imported"
    p = by_name(logic.practice_summary(conn, "CASE-1001"), "Rossi")
    assert rate_values(p, "paid") == [D("180.00"), D("70.00"), D("0.00")]
    assert rate_values(p, "residual") == [D("0.00"), D("65.00"), D("135.00")]
    assert p["paid"] == D("250.00") and p["residual"] == D("200.00")


def test_third_installment_by_difference_on_practice(conn):
    # 100.01: 40% = 40.004 -> 40.00 ; 30% = 30.003 -> 30.00 ; terza per differenza = 30.01
    # (30% arrotondato darebbe 30.00 e la somma delle rate sarebbe 100.00, 0.01 sotto la quota)
    data = {"practice_id": "T-1", "virtual_iban": "IBAN-T1", "destination": "X",
            "turn": {"start_date": "2027-01-01", "end_date": "2027-01-08"},
            "installments": [{"number": 1, "percent": 40, "due_date": "2026-12-01"},
                             {"number": 2, "percent": 30, "due_date": "2027-01-01"},
                             {"number": 3, "percent": 30, "due_date": "2027-02-01"}],
            "participants": [{"participant_id": "Q-1", "first_name": "A", "last_name": "B",
                              "services": [{"code": "S", "name": "S", "amount_eur": "100.01"}]}]}
    assert logic.import_practice(conn, data) == "imported"
    p = logic.practice_summary(conn, "T-1")["participants"][0]
    assert rate_values(p, "due") == [D("40.00"), D("30.00"), D("30.01")]
    assert sum(rate_values(p, "due")) == D("100.01")


def test_formats_and_status():
    assert logic.fmt(D("150")) == "150,00 €"
    assert logic.fmt(D("1234.5")) == "1.234,50 €"
    assert logic.fmt_date("2027-07-12") == "12/07/2027"
    assert logic.installment_status(D("10.00"), D("10.00")) == "Saldata"
    assert logic.installment_status(D("10.00"), D("4.00")) == "Parziale"
    assert logic.installment_status(D("10.00"), D("0.00")) == "Da pagare"


def test_reset_all(conn, loaded):
    db.reset_all(conn)
    assert db.list_practices(conn) == []
    assert conn.execute("SELECT COUNT(*) FROM pagamenti").fetchone()[0] == 0


def _demo_data():
    import json
    return json.loads(JSON_FILE.read_text(encoding="utf-8"))


def test_reject_percent_sum_not_100(conn):
    data = _demo_data()
    data["installments"][2]["percent"] = 20  # 40+30+20 = 90
    with pytest.raises(logic.ValidationError, match="sommano a 90"):
        logic.import_practice(conn, data)
    assert db.list_practices(conn) == []  # nessuna scrittura


@pytest.mark.parametrize("mutate,msg", [
    (lambda d: d.pop("virtual_iban"), "virtual_iban"),
    (lambda d: d["participants"][0]["services"][0].update(amount_eur="0.00"), "maggiore di zero"),
    (lambda d: d["participants"][0]["services"][0].update(amount_eur="abc"), "non numerico"),
    (lambda d: d["turn"].update(start_date="12/07/2027"), "data non valida"),
])
def test_reject_invalid_json_fields(conn, mutate, msg):
    data = _demo_data()
    mutate(data)
    with pytest.raises(logic.ValidationError, match=msg):
        logic.import_practice(conn, data)
    assert db.list_practices(conn) == []


def test_reject_broken_json_and_csv(conn):
    with pytest.raises(logic.ValidationError):
        logic.import_practice_json(conn, "{non json")
    with pytest.raises(logic.ValidationError, match="colonne mancanti"):
        logic.import_payments_csv(conn, "id_movimento,data\nTX-1,2026-11-20\n")


def test_csv_row_validation(conn, loaded):
    rows = [
        {"id_movimento": "TX-A", "data": "2026-12-01", "iban_virtuale": "DEMO-IBAN-1001",
         "importo": "-5.00", "causale": "CASE-1001 Mario Rossi"},
        {"id_movimento": "TX-B", "data": "boh", "iban_virtuale": "DEMO-IBAN-1001",
         "importo": "5.00", "causale": "CASE-1001 Mario Rossi"},
        {"id_movimento": "", "data": "2026-12-01", "iban_virtuale": "DEMO-IBAN-1001",
         "importo": "5.00", "causale": "CASE-1001 Mario Rossi"},
    ]
    assert [r["status"] for r in logic.import_payments(conn, rows)] == ["invalid"] * 3
