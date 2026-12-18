-- Schema SQLite del prototipo InVibe.
-- Gli importi sono salvati come TEXT (stringa decimale, es. '350.00') e letti
-- con decimal.Decimal: SQLite non ha un tipo DECIMAL e REAL (float) introdurrebbe
-- errori di arrotondamento sui soldi.
-- In SQLite le chiavi esterne sono disattivate di default: vanno abilitate per ogni connessione
-- (lo ripete anche db.connect). Senza, i vincoli REFERENCES sarebbero solo decorativi.
PRAGMA foreign_keys = ON;

-- Utenti: prevista a schema per il futuro (login/ruoli), non usata nella demo.
CREATE TABLE IF NOT EXISTS utenti (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    email         TEXT NOT NULL UNIQUE,   -- UNIQUE: un solo account per indirizzo
    nome          TEXT,
    ruolo         TEXT NOT NULL DEFAULT 'operatore'  -- es. operatore / admin
);

CREATE TABLE IF NOT EXISTS pratiche (
    practice_id   TEXT PRIMARY KEY,       -- es. CASE-1001, chiave naturale della pratica
    virtual_iban  TEXT NOT NULL UNIQUE,   -- UNIQUE: un solo IBAN per pratica e viceversa; da qui si risale alla pratica dal bonifico
    destination   TEXT NOT NULL,
    start_date    TEXT NOT NULL,          -- ISO yyyy-mm-dd
    end_date      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS partecipanti (
    participant_id TEXT PRIMARY KEY,
    practice_id    TEXT NOT NULL REFERENCES pratiche(practice_id),  -- FK: ogni partecipante appartiene a una pratica
    first_name     TEXT NOT NULL,
    last_name      TEXT NOT NULL
);

-- Servizi acquistati dal singolo partecipante; la quota individuale è la somma di amount_eur.
CREATE TABLE IF NOT EXISTS servizi (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT NOT NULL REFERENCES partecipanti(participant_id),
    code           TEXT NOT NULL,
    name           TEXT NOT NULL,
    amount_eur     TEXT NOT NULL,
    UNIQUE (participant_id, code)         -- lo stesso servizio non può comparire due volte per la stessa persona
);

-- Tre rate per partecipante. Il residuo NON è salvato: si calcola come amount_due - amount_paid
-- (evita incoerenze tra colonne ridondanti).
CREATE TABLE IF NOT EXISTS rate (
    id             INTEGER PRIMARY KEY AUTOINCREMENT,
    participant_id TEXT NOT NULL REFERENCES partecipanti(participant_id),
    number         INTEGER NOT NULL,
    due_date       TEXT NOT NULL,
    amount_due     TEXT NOT NULL,
    amount_paid    TEXT NOT NULL DEFAULT '0.00',  -- incassato imputato a questa rata
    UNIQUE (participant_id, number)                -- una sola rata n. 1/2/3 per partecipante
);

-- Un movimento bancario attribuito a un partecipante. Può coprire più rate (imputazione a cascata).
CREATE TABLE IF NOT EXISTS pagamenti (
    id_movimento   TEXT PRIMARY KEY,      -- PK = idempotenza dell'import del CSV
    practice_id    TEXT NOT NULL REFERENCES pratiche(practice_id),
    participant_id TEXT NOT NULL REFERENCES partecipanti(participant_id),
    data_movimento TEXT NOT NULL,
    iban_virtuale  TEXT NOT NULL,
    importo        TEXT NOT NULL,
    causale        TEXT NOT NULL,
    non_imputato   TEXT NOT NULL DEFAULT '0.00'  -- eccedenza oltre il totale delle rate
);

-- Indici: velocizzano i JOIN/lookup sulle chiavi esterne e il riconoscimento
-- della pratica dall'IBAN virtuale (virtual_iban e' gia' UNIQUE, ma l'indice
-- esplicito rende l'intento chiaro).
CREATE INDEX IF NOT EXISTS idx_pratiche_virtual_iban ON pratiche(virtual_iban);
CREATE INDEX IF NOT EXISTS idx_partecipanti_practice ON partecipanti(practice_id);
CREATE INDEX IF NOT EXISTS idx_servizi_participant   ON servizi(participant_id);
CREATE INDEX IF NOT EXISTS idx_rate_participant      ON rate(participant_id);
CREATE INDEX IF NOT EXISTS idx_pagamenti_practice    ON pagamenti(practice_id);
CREATE INDEX IF NOT EXISTS idx_pagamenti_participant ON pagamenti(participant_id);
