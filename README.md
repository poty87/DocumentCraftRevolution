<p align="center"><img src="desktop/assets/icon.png" width="96" alt=""></p>

<h1 align="center">DocumentCraftRevolution</h1>

<p align="center">
A smart archive for your family's documents on a NAS: drop bills, payslips, medical reports and contracts in a folder,
and they are recognized, renamed and filed in a clean structure — then found again in a second, from the PC or the phone.<br>
<a href="#-italiano">🇮🇹 Italiano</a> · <a href="https://github.com/poty87/DocumentCraftRevolution/releases/latest">⬇ Download</a>
</p>

> [!NOTE]
> **Work in progress.** The server (watching, filing, local AI, indexes) works and is tested; the desktop window with
> drag & drop and search is coming. Everything runs at home: documents, indexes and AI never leave your PC and NAS.

## What it does

- **One "In arrivo" (incoming) folder per person** on the NAS. Whatever lands there — from the PC, the phone, a
  scanner — is processed by the server running on a Windows PC.
- **Exact duplicates are stopped** (sha256), near-duplicates (the scan and the PDF of the same bill) become one
  document with two files.
- **Text extraction and OCR** (digital PDFs, Office files, Windows OCR for scans and photos).
- **Classification** with simple rules plus an optional **local AI** (llama.cpp, same engine as
  PresetCraftAppLicator, sharing the graphics card with it in turns): type, issuer, dates, amounts, summary.
- **Entities** (homes, cars, people, accounts) learned from the documents with your confirmation: the electricity bill
  of *Casa Lago* goes to `Famiglia\Archivio\Casa Lago\Bollette luce\2026\`, named
  `2026-06-15 Bolletta luce Elettra Energia - Casa Lago.pdf`.
- What it is not sure about goes to **"Da confermare"** with a ready-made proposal; your corrections teach it.
- **Areas**: a shared one (default "Famiglia") and a private one per person, each with its own archive and index.
- **Indexes** (SQLite + full-text search) published in the service folder `_DCR` for the phone and the other PCs.

## Setup

The first time you open the app, a **setup wizard** asks for everything that is specific to your home — nothing of it
is in this repository:

| Step | Example |
|---|---|
| NAS and shared folder | `NAS-CASA`, `Documenti`, connected as a network drive (`X:\`) |
| People | one private area each, with their NAS account: `Marco`, `Giulia` |
| Shared area | `Famiglia` |
| Known entities | `Casa Lago` (home), `Auto blu` (car) |
| AI and time window | local AI if available, big jobs only 22:00–07:00 |

The settings are saved on the PC (`%LOCALAPPDATA%\DocumentCraftRevolution\settings.json`) and copied to the service
folder (`_DCR\impostazioni\settings.json`). On a new or reinstalled PC choose **"I already have a service folder"** and
they are restored — the same mechanism as PresetCraftAppLicator.

## Part of a suite

| App | Runs on | What it does |
|---|---|---|
| **DocumentCraftRevolution** | Windows PC | The document archive server (this repository). |
| **DocumentCraftStar** <!-- TODO link: https://github.com/poty87/DocumentCraftStar --> | Android | Optional companion app (separate project, repository coming soon): browse and search the archive, send documents to DCR from the share menu. |
| [**PresetCraftAppLicator**](https://github.com/poty87/PresetCraftAppLicator) | Windows PC | The photo suite's import tool; DCR shares its local AI engine and takes turns with it on the GPU. |

## Documentation

- [Index and data format](docs/formato-indice.md) (Italian): the contract between server, desktop client and phone
  app — service folder, SQLite schema, entity registry, client requests, publishing.
- [`desktop/src/schema.sql`](desktop/src/schema.sql): the executable schema of an area's index.

Decision codes in comments and docs (D1…, R1…, A1…) refer to the project's working notes, which are not published.

## Build from source

Windows, Python 3.13:

```powershell
cd desktop
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements-server.txt -r requirements-dev.txt
.venv\Scripts\python -m pytest tests          # the tests use invented names and a temporary folder
.venv\Scripts\python src\dcr.py               # the window (setup wizard on first run)
.\build.ps1                                    # MSI and setup
```

Server from the command line, for trials: `python src\server.py --impostazioni settings.json --radice X:\ --una-passata`.

## License

[MIT](LICENSE)

---

## 🇮🇹 Italiano

**DocumentCraftRevolution** è l'archivio intelligente dei documenti di famiglia sul NAS: bollette, buste paga, referti
e contratti messi in una cartella vengono riconosciuti, rinominati e archiviati in una struttura ordinata, e si
ritrovano in un attimo dal PC o dal telefono. Tutto resta in casa: documenti, indici e IA non escono dal PC e dal NAS.

> [!NOTE]
> **In sviluppo.** Il server (osservazione, archiviazione, IA locale, indici) funziona ed è provato; la finestra con il
> trascinamento e la ricerca arriva più avanti.

### Cosa fa

- Un **"In arrivo"** per persona sul NAS: quello che arriva lo lavora il server, su un PC Windows.
- **Duplicati esatti** fermati, **quasi-duplicati** (scansione e PDF della stessa bolletta) uniti in un documento.
- Testo dai PDF e dai file Office, **OCR** di Windows per scansioni e foto.
- **Classificazione** con regole e, se c'è, **IA locale** (llama.cpp, lo stesso motore di PresetCraftAppLicator, con la
  scheda video a turno): tipo, emittente, date, importi, riassunto.
- **Entità** (case, auto, persone, conti) imparate dai documenti con la tua conferma: la bolletta della luce di
  *Casa Lago* finisce in `Famiglia\Archivio\Casa Lago\Bollette luce\2026\`.
- Quello su cui non è sicuro va in **"Da confermare"** con la proposta pronta; le tue correzioni gli insegnano.
- **Aree**: una comune (predefinita "Famiglia") e una privata per persona, ognuna con il suo archivio e il suo indice.

### Configurazione

Al primo avvio la **configurazione guidata** chiede quello che riguarda casa tua, che nel repository non c'è: NAS e
cartella condivisa (es. `NAS-CASA`, `Documenti`, unità `X:\`), le persone con il loro account NAS (es. `Marco`,
`Giulia`), il nome dell'area comune, le entità note in partenza (es. `Casa Lago`), il motore IA e la fascia oraria dei
lavori grandi. Le impostazioni si salvano sul PC e in copia nella cartella di servizio (`_DCR\impostazioni`): su un PC
nuovo basta scegliere **"Ho già una cartella di servizio"**, come in PresetCraftAppLicator.

### Fa parte di una suite

DocumentCraftStar <!-- TODO link: https://github.com/poty87/DocumentCraftStar --> (Android, facoltativa, progetto a sé: repository in arrivo) per sfogliare e cercare
l'archivio dal telefono e inviare documenti a DCR; [PresetCraftAppLicator](https://github.com/poty87/PresetCraftAppLicator)
per le foto, di cui DCR usa il motore IA locale.

Documentazione tecnica: [formato dell'indice e dei dati](docs/formato-indice.md). Licenza [MIT](LICENSE).
