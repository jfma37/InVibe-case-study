# InVibe - Case study tecnico

Mini-gestionale per pratiche di viaggio di gruppo: importa una prenotazione (JSON), calcola quote e rate, importa i bonifici (CSV) e li imputa alle rate di ogni partecipante.

## 1. Avvio rapido e funzionalità

```bash
pip install -r requirements.txt   # Python 3.11+
pytest                            # test automatici
streamlit run src/app.py          # interfaccia web
```

Nell'app: pulsante **"Carica dati demo da data/"** (importa JSON + CSV demo) oppure i due file uploader nella barra laterale. Dopo ogni import un banner riassume importati / duplicati ignorati / non abbinati. Utilità: pulsante **"Reset demo (svuota DB)"** in fondo alla sidebar per azzerare il database locale e rifare la demo da zero. I dati restano salvati in `invibe.db` (SQLite locale, ignorato da git).

**Funzionalità completate**
- Import pratica da JSON (pratica, partecipanti, servizi), quota = somma dei servizi.
- 3 rate (40/30/30): le prime arrotondate al centesimo, l'ultima per differenza, quindi la somma delle rate è sempre uguale alla quota.
- Import bonifici da CSV: pratica da IBAN virtuale, partecipante da `practice_id` + nome e cognome nella causale (case-insensitive, ordine libero, accenti/punteggiatura ignorati); imputazione per scadenza con eccedenza che passa alla rata successiva.
- Idempotenza: reimportare la stessa pratica o gli stessi `id_movimento` non crea duplicati né altera i saldi.
- Consultazione: intestazione e totali pratica con barra di avanzamento dell'incassato, riepilogo per rata con stato (Saldata / Parziale / Da pagare), importi in formato `150,00 €` e date `GG/MM/AAAA`, dettaglio partecipanti (servizi, quota, incassato, residuo, rate), elenco movimenti.
- Importi sempre `decimal.Decimal` con `ROUND_HALF_UP` (mai `float`); nel DB salvati come testo decimale.

**Semplificazioni**: nessun login/RBAC (la tabella `utenti` è solo prevista), nessuna integrazione bancaria live (solo CSV), nessun bonifico cumulativo per più partecipanti.

**Limiti noti**
- Un bonifico con causale non riconosciuta o ambigua non viene registrato (esito `unmatched`): va gestito a mano.
- Un'eccedenza oltre il totale delle rate resta in `pagamenti.non_imputato`, senza rimborso/gestione.
- Nessuna modifica di pratica dopo l'import (servizi, ritiri) e nessun ricalcolo delle rate.
- SQLite su file singolo: pensato per una demo, non per scritture concorrenti.

## 2. Modello dei dati (A1)

Schema in `schema.sql` (chiavi primarie/esterne, FK attive). Importi come testo decimale.

| Entità (tabella) | Contenuto | Relazioni |
|---|---|---|
| **Pratica** (`pratiche`) | `practice_id` (PK), `virtual_iban` (UNIQUE), destinazione, date turno | 1 pratica → N partecipanti, N pagamenti |
| **Partecipante** (`partecipanti`) | `participant_id` (PK), `practice_id` (FK), nome, cognome | N partecipanti → 1 pratica; 1 partecipante → N servizi, N rate, N pagamenti |
| **Servizio** (`servizi`) | `id` (PK), `participant_id` (FK), codice, nome, `amount_eur` | N servizi → 1 partecipante; la somma è la quota |
| **Rata** (`rate`) | `id` (PK), `participant_id` (FK), numero, scadenza, `amount_due`, `amount_paid` | N rate → 1 partecipante (UNIQUE partecipante+numero) |
| **Pagamento** (`pagamenti`) | `id_movimento` (PK), `practice_id` (FK), `participant_id` (FK), data, IBAN, importo, causale, `non_imputato` | N pagamenti → 1 pratica e → 1 partecipante; un pagamento può coprire più rate |
| **Utente** (`utenti`) | `id` (PK), email (UNIQUE), nome, ruolo | Prevista per login/ruoli futuri; nessuna FK, non usata nella demo |

```mermaid
erDiagram
    PRATICA ||--o{ PARTECIPANTE : "ha"
    PRATICA ||--o{ PAGAMENTO : "riceve"
    PARTECIPANTE ||--o{ SERVIZIO : "acquista"
    PARTECIPANTE ||--o{ RATA : "deve"
    PARTECIPANTE ||--o{ PAGAMENTO : "versa"
    PRATICA { text practice_id PK
              text virtual_iban UK }
    PARTECIPANTE { text participant_id PK
                   text practice_id FK }
    SERVIZIO { int id PK
               text participant_id FK }
    RATA { int id PK
           text participant_id FK
           int number }
    PAGAMENTO { text id_movimento PK
                text practice_id FK
                text participant_id FK }
    UTENTE { int id PK
             text email UK }
```

Versione testuale: `pratiche 1─N partecipanti 1─N (servizi | rate | pagamenti)` e `pratiche 1─N pagamenti`; `utenti` è isolata. Indici su tutte le FK e su `pratiche(virtual_iban)`.

Il residuo non è salvato ma calcolato (`amount_due - amount_paid`), per evitare incoerenze.

## 3. Analisi dei rischi (Parte B)

| Rischio | Conseguenza concreta per InVibe | Probabilità e Impatto | Contromisura proposta |
|---|---|---|---|
| **Pagamenti**: causale errata o ambigua (omonimi, nome mancante), bonifico eccedente, import duplicato | Soldi imputati alla persona sbagliata o non imputati, saldi falsati, solleciti o rimborsi sbagliati ai clienti | Probabilità: Alta · Impatto: Alto | Chiavi univoche su `id_movimento` (già presenti), matching rigoroso con coda di movimenti "da verificare" e imputazione manuale approvata, IBAN virtuale per partecipante, riconciliazione periodica con l'estratto conto |
| **Accesso ai dati dei partecipanti**: nessuna autenticazione/RBAC, dati personali visibili a chiunque raggiunga l'app | Violazione GDPR (dati PII), sanzioni e danno reputazionale | Probabilità: Media · Impatto: Alto | Login, ruoli (operatore/admin) sulla tabella `utenti`, minimizzazione dei dati, HTTPS, log di accesso, cifratura del DB/backup |
| **Modifiche alla pratica a pagamenti avviati**: servizi aggiunti/rimossi o ritiro di un partecipante dopo gli acconti | Quote e rate non più coerenti con quanto incassato, rimborsi o conguagli gestiti a mano e contestabili | Probabilità: Alta · Impatto: Medio | Storico delle modifiche (versionamento quota), ricalcolo rate solo sul non pagato, regole di rimborso/penale esplicite, blocco modifiche senza approvazione |
| **Concorrenza in scrittura su SQLite** in produzione (più operatori/import contemporanei) | Errori `database is locked`, import falliti o parziali, possibili imputazioni incoerenti | Probabilità: Media · Impatto: Medio | Passare a PostgreSQL, transazioni e vincoli a DB, import in coda (un writer alla volta), test di carico |
| **Nessun backup/riconciliazione automatica** del DB (file locale unico) | Perdita dei dati di pagamento o saldi non allineati alla banca senza accorgersene | Probabilità: Media · Impatto: Alto | Backup automatici giornalieri e test di ripristino, riconciliazione automatica con i movimenti bancari e alert sugli scostamenti |

## 4. Utilizzo dell'AI

Ho usato Claude Code (Modello: Sonnet 5.5 con livello di Effort tra il Medium ed High) per progettare lo schema SQLite, generare il codice Python/Streamlit e scrivere i test `pytest`.
La logica finanziaria (uso di `Decimal` con `ROUND_HALF_UP` e terza rata calcolata per differenza) è stata verificata manualmente.
I risultati attesi sui dati demo sono confermati da test automatici con valori esatti, che ho eseguito e riletto.
Anche l'analisi dei rischi è stata validata manualmente e adattata al contesto di InVibe.
Il codice generato è commentato per poterlo spiegare e modificare dal vivo.
Tempo impiegato: circa 3 ore complessive tra progettazione dello schema dati, sviluppo, scrittura dei test automatici e analisi dei rischi.
