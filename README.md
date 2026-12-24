# MedData Collector

**Τρέχουσα έκδοση: 1.0.0** — [VERSION HISTORY](VERSION_HISTORY.md) (αναλυτικό ιστορικό εκδόσεων για τον developer)

Πλατφόρμα συλλογής και επεξεργασίας ιατρικών δεδομένων από πολλές ιστοσελίδες
μέσω των δικών τους APIs — με web UI στον browser.

> **Πολιτική εκδόσεων:** κάθε merge στο `main` ανανεώνει το [VERSION_HISTORY.md](VERSION_HISTORY.md)
> με νέα έκδοση και ανεβάζει το `__version__` στο `app/__init__.py` (SemVer — βλ. πολιτική στο αρχείο).

## Αρχιτεκτονική

```
Στάδιο 1 — ΣΥΛΛΟΓΗ (collect)                Στάδιο 2 — ΕΠΕΞΕΡΓΑΣΙΑ (process)
┌──────────────────────────────────┐        ┌──────────────────────────────────┐
│ Collector plugins (app/collectors)│        │ Import raw datasets (csv/xlsx/   │
│  • kvno  (arztsuche.kvno.de)      │  raw  │  parquet/json)                   │
│  • <νέες πηγές ως πρόσθετα>       │ ───►  │ Clean / validate / deduplicate   │
├──────────────────────────────────┤        ├──────────────────────────────────┤
│ Raw store: data/kvno/state.sqlite │        │ Export: CSV • Parquet • SQL •     │
│ Raw files: data/kvno/raw/, output/│ ───►  │          Excel                   │
└──────────────────────────────────┘        └──────────────────────────────────┘
              ▲                                        ▲
              └────────── Web UI (FastAPI + SSE) ───────┘
                    background jobs, schedules, audit
```

* **Πρόσθετα πηγών:** κάθε ιστοσελίδα = ένα module που υλοποιεί τη διεπαφή
  `BaseCollector` (`app/collectors/base.py`) και καταχωρείται στο
  `app/collectors/registry.py`. Το UI και το job engine την ανακαλύπτουν μόνα τους.
* **Raw data:** στη βάση `data/kvno/state.sqlite` + αρχεία JSON στο `data/kvno/raw/`.
  Export σε CSV/Parquet/SQL/Excel στο `output/<scan_id>/`.
* **Επεξεργασία:** εισαγωγή raw αρχείων (όπως και master/records από σαρώσεις),
  καθαρισμός, validation, deduplication, έξοδος σε όλα τα formats.

## Λειτουργίες UI

| Σελίδα | Λειτουργίες |
|---|---|
| Dashboard | Σύνολα, κατάσταση πηγών, τελευταίες εργασίες/datasets |
| Πηγές & Συλλογή | Δοκιμή σύνδεσης, νέα συλλογή (mode/max_records/παράμετροι), ζωντανή πρόοδος (SSE), παύση/συνέχιση, ακύρωση |
| Αποτελέσματα | Λίστα σαρώσεων, report (scope/λόγια), preview πινάκων, export, μετατροπή σε dataset |
| Επεξεργασία | Upload datasets, ρυθμίσεις καθαρισμού, εκτέλεση, προεπισκόπηση + λήψεις εξόδου |
| Αρχεία | Περιήγηση στα output/, λήψεις, εκκίνηση επεξεργασίας οποιουδήποτε αρχείου |
| Προγραμματισμός | Αυτόματες συλλογές κάθε N ώρες (run now / pause / delete) |
| Ρυθμίσεις | Όλες οι παράμετροι της συλλογής από το UI |
| Αρχείο ενεργειών | Audit trail όλων των ενεργειών |

Επιπλέον: background jobs με ακύρωση, επανεκκίνηση → ασφαλής συνέχιση,
αυτόματα backups της βάσης, health endpoint, δοκιμή σύνδεσης ανά πηγή.

## Εκτέλεση

### Docker (προτεινόμενο)

```bash
docker build -t meddata-collector .
docker run -d --name meddata -p 8000:8000 \
  -v meddata_data:/data -v meddata_output:/output \
  meddata-collector
```

Άνοιγμα: http://localhost:8000

### Τοπικά

```bash
pip install -r requirements.txt
python -m app.main
```

## Δομή

```
app/
├── main.py            # εκκίνηση (uvicorn)
├── api_routes.py      # REST API + SSE + static
├── jobs.py            # background jobs, ακυρώσεις, scheduler
├── process.py         # στάδιο 2: καθαρισμός + export
├── db.py              # βάση εφαρμογής (jobs, settings, audit, schedules)
├── config.py          # paths / env
├── sse.py             # Server-Sent Events
├── collectors/
│   ├── base.py        # διεπαφή πρόσθετων πηγών
│   ├── registry.py    # εγγραφή νέων collectors
│   └── kvno.py        # KVNO Arztsuche (πρωτότυπο module)
└── static/            # UI (index.html, style.css, app.js)
```

## Προσθήκη νέας πηγής

1. Δημιούργησε `app/collectors/mypage.py` με κλάση που κληρονομεί `BaseCollector`
   (`get_status`, `list_scans`, `start_scan`, `export_scan`).
2. Κατέγραψέ την στο `app/collectors/registry.py`.
3. Το UI εμφανίζει αυτόματα τη νέα πηγή με φόρμα συλλογής και λήψεις.

## API (συνοπτικό)

```
GET  /api/health | /api/overview
GET  /api/collectors            POST /api/collectors/{name}/test
POST /api/collectors/{name}/scan
GET  /api/scans/{src}           GET  /api/scans/{src}/{id}/report|preview
POST /api/scans/{src}/{id}/export | /raw-export
GET  /api/jobs | /api/jobs/{id} | /api/jobs/{id}/events (SSE)
POST /api/jobs/{id}/cancel      DELETE /api/jobs/{id}
POST /api/datasets/upload       GET/DELETE /api/datasets
POST /api/process | /api/process/file   GET /api/process/runs | /preview
GET  /api/files                 GET /api/download?path=...
GET/POST /api/settings          CRUD /api/schedules (+ /{id}/run)
GET  /api/audit
```
