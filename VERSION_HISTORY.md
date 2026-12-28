# Version History — MedData Collector

Αναλυτικό ιστορικό εκδόσεων του προγράμματος για τον developer.
Κάθε έκδοση ομαδοποιεί τις αλλαγές μεγάλης κλίμακας σε μία κατηγορία.

> **Τελευταία ενημέρωση:** 2026-12-28 · **Τρέχουσα έκδοση: 1.0.1**

---

## Έκδοση 1.0.1 — 2026-12-28 — Ορατή πρόοδος export & SQL format (PATCH)

**Τύπος:** PATCH (διόρθωση UX + συμπλήρωση format)

- **Bug:** το κουμπί «Export (all formats)» στη σελίδα Results έμοιαζε να μην κάνει
  τίποτα — το πάνελ ζωντανής προόδου (`#job-live`) βρισκόταν μόνο στη σελίδα
  Sources, οπότε οι χρήστες δεν έβλεπαν ότι η εργασία export τρέχει
- **Fix:** το πάνελ «Active job» μετακινήθηκε στην κορυφή του `<main>` ώστε να
  εμφανίζεται σε **όλες** τις σελίδες όσο τρέχει οποιαδήποτε εργασία
- **Feedback στο export:** το κουμπί απενεργοποιείται με κατάσταση «Exporting…»,
  και στο τέλος εμφανίζεται μήνυμα «✓ Exported to output/&lt;scan_id&gt;/» δίπλα στο
  κουμπί + toast με τον φάκελο εξαγωγής· η λίστα σαρώσεων ανανεώνεται αυτόματα
- **SQL format:** η raw εξαγωγή KVNO γράφει πλέον και `*.sql` (CREATE + INSERT)
  για κάθε πίνακα (`records`, `unresolved`, `master`) — το «all formats» είναι
  πλέον πράγματι CSV + Parquet + Excel + SQL (+ `records.jsonl`, `report.json`,
  `SCOPE_*.txt`)
- **Τεκμηρίωση τοποθεσίας εξαγωγών:** τα αποτελέσματα σάρωσης γράφονται στον
  φάκελο `output/&lt;scan_id&gt;/` (Docker: τόμος `meddata_output` στο `/output`,
  ορατό και από τη σελίδα Files του UI)

**Αρχεία:** `app/static/index.html`, `app/static/app.js`, `app/collectors/kvno.py`,
`app/__init__.py`, `README.md`, `VERSION_HISTORY.md`

---

## Πολιτική εκδόσεων (από την 1.0.0 και πέρα)

**Κάθε merge στο `main` πρέπει να ανανεώνει αυτό το αρχείο με νέα έκδοση.**

1. Ανέβασε το version number στο `app/__init__.py` (`__version__`) — είναι η μία και μόνη πηγή
   του version (το χρησιμοποιούν το `/api/health`, το OpenAPI και η σελίδα About).
2. Πρόσθεσε νέα εγγραφή **στην κορυφή** αυτού του αρχείου (πάνω από τις προηγούμενες)
   με: ημερομηνία, αριθμό PR, κατηγορία και αναλυτική λίστα αλλαγών.
3. Τσεκάρε το checkbox «Updated VERSION HISTORY» στο πρότυπο του PR.

Τύποι αλλαγών (SemVer `MAJOR.MINOR.PATCH`):

| Τύπος | Πότε | Παράδειγμα |
|---|---|---|
| **MAJOR** (x.0.0) | Ασυμβατές αλλαγές σε API, schema ή UI | αλλαγή REST endpoints, δομής βάσης |
| **MINOR** (1.x.0) | Νέες λειτουργίες, πρόσθετα, νέα σελίδα UI | νέος collector plugin, νέο endpoint |
| **PATCH** (1.0.x) | Διορθώσεις σφαλμάτων, βελτιώσεις, τεκμηρίωση | bug fix, μετάφραση κειμένων |

---

## Έκδοση 1.0.0 — 2026-12-24

**Πρώτη σταθερή έκδοση (stable release)** — ολοκληρωμένη πλατφόρμα συλλογής & επεξεργασίας
ιατρικών δεδομένων με web UI και Docker deployment. Όλες οι λειτουργίες των εκδόσεων
0.1.0–0.4.0 ενσωματώνονται στο `main`.

Αλλαγές αυτής της έκδοσης (διαδικασία & τεκμηρίωση):

- **`VERSION_HISTORY.md`** (το παρόν αρχείο): αναλυτικό ιστορικό εκδόσεων + πολιτική —
  *από εδώ και πέρα κάθε merge ανανεώνει τη VERSION HISTORY με νέα έκδοση*
- **`.github/PULL_REQUEST_TEMPLATE.md`**: πρότυπο PR με υποχρεωτικό έλεγχο για την
  ανανέωση του VERSION HISTORY και του version number
- **Ενιαία πηγή version**: `app/__init__.py` → `__version__ = "1.0.0"`, που χρησιμοποιείται
  από το FastAPI (`version=`), το `/api/health` και τη σελίδα About του UI
- **Τεκμηρίωση**: README συνδέεται με το VERSION_HISTORY, ενημερώθηκαν οι οδηγίες
  εκτέλεσης (θύρα 8081, bind mounts, αναβάθμιση με `git pull` + rebuild)

**Αρχεία:** `VERSION_HISTORY.md`, `.github/PULL_REQUEST_TEMPLATE.md`, `app/__init__.py`,
`app/api_routes.py`, `app/static/index.html`, `README.md`

---

## Έκδοση 0.4.0 — 2026-12-24 — Αξιοπιστία, έλεγχος εργασιών & αγγλικό UI

*(PR #2 + PR #3)*

### Διόρθωση κρίσιμου bug: «κόλλημα» στην ακύρωση (PR #2)

- **Ρίζα προβλήματος**: η SSE ροή προόδου έκανε συγχρονό `time.sleep()` μέσα στο async
  generator του uvicorn → το event loop μπλοκαρόταν όσο ήταν ανοιχτή μια ροή εργασίας
  (μετρήσεις: `/api/health` timeout 15s → **0.001s** μετά τη διόρθωση)
- **`app/sse.py`**: πλήρως async ροή (`asyncio.sleep`), SSE keep-alive comments,
  εγγυημένο τελικό `job_end` ακόμα και για clients που συνδέονται ξανά μετά το τέλος
  εργασίας (retained event queues + συνθετικό `job_end` από την κατάσταση του job)

### Νέες λειτουργίες: παύση/συνέχιση εργασιών (PR #2)

- **`JobControl`** (`app/jobs.py`): σημαίες `cancel` + `pause` κοινές μεταξύ API και worker
- Νέα endpoints: `POST /api/jobs/{id}/pause` και `POST /api/jobs/{id}/resume`,
  πεδίο `paused` στα job dicts, badge «paused» στο dashboard
- **Διακόπτειμες/παυσιμένες εντολές** στα sleeps του KVNO collector (pacing, backoff,
  cooldown δεύτερης πάσης) — η ακύρωση παρατηρείται σε ≤1s
- **Σημεία παύσης** στο processing pipeline μεταξύ σταδίων
- Σωστός τερματισμός «cancelled» όταν η ακύρωση εμφανίζεται ως εξαίρεση (StopRun /
  InterruptedError) αντί για «failed»
- Upload endpoint μετακινήθηκε εκτός event loop (sync def)
- UI: κουμπί **⏸ Pause / ▶ Resume** δίπλα στην ακύρωση, events `paused`/`resumed`/
  `cancel_requested` στο live feed, απενεργοποίηση κουμπιών στο τέλος εργασίας

### Τοπικοποίηση UI στα αγγλικά (PR #3)

- `app/static/index.html` + `app/static/app.js`: μετάφραση όλων των κειμένων — τίτλοι
  σελίδων, πλοήγηση, φόρμες, στήλες πινάκων, toasts, ζωντανό feed, confirm dialogs,
  empty states (IDs/λογική αμετάβλητα· τα μηνύματα backend ήταν ήδη αγγλικά)

**Αρχεία:** `app/sse.py`, `app/jobs.py`, `app/api_routes.py`, `app/collectors/kvno.py`,
`app/collectors/base.py`, `app/process.py`, `app/static/*`, `README.md`

---

## Έκδοση 0.3.0 — 2026-12-24 — Web εφαρμογή, εργασίες & deployment

*(μέρος του PR #1)*

### Backend (FastAPI)

- **REST API** (~40 endpoints): health, overview, collectors (λίστα/status/test/scan),
  scans (λίστα/report/preview/export/raw-export), jobs (λίστα/detail/events/cancel/delete),
  datasets (upload/list/delete), processing (run/file/runs/preview), files (list/download),
  settings, schedules (CRUD + run-now), audit
- **Job engine** (`app/jobs.py`): background threads με κατάσταση σε SQLite (queued/running/
  done/failed), mirror προόδου στη βάση, εναλλαγή μεταξύ εργασιών, καθαρισμός stale jobs
  μετά από restart, διαγραφή εργασιών
- **SSE events** για ζωντανή πρόοδο εργασιών στον browser
- **Scheduler**: προγραμματισμένες συλλογές κάθε N ώρες (run now / enable / disable / delete)
- **Settings**: παράμετροι από το UI, αποθήκευση στη βάση, type coercion
- **Audit log**: καταγραφή όλων των ενεργειών (scan/process/settings/schedules/jobs)
- **Ασφάλεια**: download/list files περιορισμένα στους φακέλους `data/` και `output/`
  (προστασία path traversal — δοκιμασμένο)

### Frontend (vanilla JS SPA)

- 8 σελίδες: Dashboard, Sources & Collection, Results, Processing, Files, Schedules,
  Settings, Activity Log — με hash navigation
- Dashboard με σύνολα, κατάσταση πηγών, τελευταίες εργασίες/datasets (auto-refresh 15s)
- Φόρμα συλλογής με προεπιλογές από τις ρυθμίσεις, ζωντανή πρόοδος με progress bar
- Scan details: report (FULL/PARTIAL + λόγια), preview πινάκων records/master/unresolved
- Processing wizard: upload → ρυθμίσεις → εκτέλεση → preview + λήψεις εξόδου
- File browser με λήψεις και εκκίνηση επεξεργασίας οποιουδήποτε αρχείου
- Αρχικά το UI ήταν στα ελληνικά (μεταφράστηκε στα αγγλικά στην 0.4.0)

### Deployment

- **`Dockerfile`**: python:3.11-slim, τόμοι `/data` + `/output`, `HEALTHCHECK`, EXPOSE 8000
- `.dockerignore`, `.gitignore`, `requirements.txt`
- **README.md**: αρχιτεκτονική (2 στάδια + plugins), οδηγίες Docker/τοπικής εκτέλεσης,
  δομή αρχείων, οδηγός προσθήκης νέας πηγής, συνοπτικό API reference

**Αρχεία:** `app/api_routes.py`, `app/jobs.py`, `app/db.py`, `app/sse.py`, `app/config.py`,
`app/main.py`, `app/static/*`, `Dockerfile`, `.dockerignore`, `README.md`

---

## Έκδοση 0.2.0 — 2026-12-24 — Σωλήνας επεξεργασίας δεδομένων (Στάδιο 2)

*(μέρος του PR #1)*

- **`app/process.py`**: φόρτωση raw αρχείων **CSV/TSV/TXT** (αυτόματος εντοπισμός
  delimiter), **Excel** (xlsx/xls), **Parquet**, **JSON** (flat ή nested list)
- **Καθαρισμός & validation** με επιλογές (όλα προαιρετικά):
  - `drop_duplicates` (+ προαιρετικό subset στηλών), `strip_strings`, `to_snake_case`
  - `drop_columns`, `rename_columns` (JSON mapping), `numeric_columns` (coerce errors → NaN)
  - `date_columns` (auto-parse με στατιστικά parsed/was_string), `fill_na`
  - Στατιστικά: rows_in/out, columns, duplicates_removed, ανά-βήματα stages
- **Εξαγωγή σε 4 formats**: CSV (utf-8-sig), Parquet, Excel (xlsxwriter με έλεγχο
  πλάτους στηλών), SQL (`.sql` script + πλήρες **SQLite database** με τον πίνακα)
- **Dataset registry**: upload αρχείων μέσω UI (multipart), λίστα με όνομα/μεγέθος/στήλες,
  διαγραφή, δομή `ProcessingRun` με στατιστικά
- **Γέφυρα σταδίου 1 → 2**: αυτόματη καταχώρηση του `master.csv` κάθε σάρωσης ως dataset
  μετά από export· λειτουργία «Convert to dataset»
- **Επεξεργασία οποιουδήποτε αρχείου** από τον file browser (`POST /api/process/file`)
- **Preview endpoints**: `GET /api/process/preview` (path-based) και scan previews
- Διορθώσεις ανάπτυξης: σωστό sqlite `to_sql` (SQLAlchemy URL parse), `base_url` override
  για δοκιμές εναντίον mock API

**Αρχεία:** `app/process.py`, `app/api_routes.py`, `app/db.py`, `scripts/mock_kvno.py`

---

## Έκδοση 0.1.0 — 2026-12-24 — Μηχανή συλλογής (Στάδιο 1)

*(μέρος του PR #1)* — η αρχή του προγράμματος

### Αρχιτεκτονική plugins

- **`app/collectors/base.py`**: διεπαφή `BaseCollector` (`get_status`, `list_scans`,
  `start_scan`, `export_scan`, `test_connection`) — κάθε ιστοσελίδα = ένα πρόσθετο
- **`app/collectors/registry.py`**: εγγραφή νέων collectors — το UI και το job engine
  τους ανακαλύπτουν αυτόματα

### KVNO Arztsuche collector (`app/collectors/kvno.py`)

- Προσαρμογή του αρχικού standalone module σε plugin με συμβατό Config:
  λειτουργίες `auto | new | resume | retry | export`, pilot ceiling προστασία,
  παράμετροι αναζήτησης (διεύθυνση, σελίδα, απόσταση), ρύθμιση `base_url`
- **HTTP client**: session, retries σε 429/502/503/504 + σφάλματα σύνδεσης,
  σεβασμός `Retry-After`, exponential backoff, ρύθμιση ρυθμού (pacing), ασφαλής διακοπή
- **Βάση κατάστασης** (`state.sqlite`, WAL): `scans`, `pages`, `entries`, `profiles`,
  `master` με σχήματα, indexes και upsert λογική
- **Raw storage**: JSON σελίδες ανά σάρωση + cache προφίλ με χρονικό όριο
  (`profile_max_age_days`) και εισαγωγή legacy προφίλ
- **Λογική εγγραφών**: dedup με `relationship_key` (location_id ή διεύθυνση),
  `build_record` με αντιστοίχιση summary↔profile, κατάσταση `match_status`
- **Report & master**: έλεγχος πληρότητας (FULL/PARTIAL με λόγια), master upsert,
  απενεργοποίηση εγγραφών μόνο σε πλήρη σάρωση
- **Raw export**: records/unresolved/master σε CSV · Parquet · SQL · Excel + JSONL +
  `report.json` + `SCOPE_*.txt`
- **Αντοχή**: guard με καταγραφή αποτυχιών, δεύτερη πάση σε αποτυχίες με cooldown,
  σταμάτηση σε συνεχείς αποτυχίες, αυτόματα backups της βάσης (ρύθμιση αριθμού)
- **Logging**: αρχεία `data/kvno/logs/run_*.log` + stdout
- **`scripts/mock_kvno.py`**: τοπικό mock του KVNO API για end-to-end δοκιμές
  (σελίδες + προφίλ) — χρησιμοποιήθηκε για όλες τις δοκιμές της ανάπτυξης

**Αρχεία:** `app/collectors/base.py`, `app/collectors/registry.py`,
`app/collectors/kvno.py`, `app/config.py`, `requirements.txt`, `scripts/mock_kvno.py`

---

*Επόμενη έκδοση: δημιουργήθηκε με το επόμενο merge στο `main` (βλ. Πολιτική εκδόσεων παραπάνω).*
