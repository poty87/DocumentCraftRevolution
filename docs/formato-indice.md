# DCR — Formato dei dati condivisi (indice, scheda, richieste)

Prima stesura 7/12/2026; **formato 2** del 9/12/2026 (T7, dopo la prima prova con documenti veri: vedi
[§2.7](#27-formato-2-912-cosa-cambia-per-i-client)). È il **contratto** tra il server (PC con l'IA), il client desktop e l'app Android: chi
scrive cosa, dove e in che formato. Lo schema eseguibile è [`desktop/src/schema.sql`](../desktop/src/schema.sql)
(fa fede lui per nomi e tipi delle colonne); questo documento spiega come usarlo.
Si basa sulle decisioni di progetto (codici D1–D15, R…, A…: note di lavoro non pubblicate) e copia dalla
Suite Foto quello che lì funziona già: cartella di servizio, scritture atomiche, richieste a file (`changes/`),
battito del server, impronte in un file binario con manifest.

Indice: [1. Cartella di servizio](#1-la-cartella-di-servizio-x_dcr) ·
[2. L'indice SQLite](#2-lindice-sqlite) · [3. Registro delle entità](#3-il-registro-delle-entità) ·
[4. Chi scrive cosa: le richieste](#4-chi-scrive-cosa-le-richieste-dei-client) ·
[5. Stati di un documento](#5-gli-stati-di-un-documento-visti-da-telefono-e-client) ·
[6. Come i client ricevono l'indice](#6-come-i-client-ricevono-lindice) ·
[7. Impronte semantiche](#7-impronte-semantiche-fase-7-posto-riservato) ·
[8. Esempio completo](#8-esempio-completo-la-bolletta-luce-di-casa-lago) · [9. Domande](#9-domande-per-lutente)

## 0. Convenzioni (valgono ovunque: SQLite, JSON, nomi di file)

| Cosa | Formato | Esempio |
|---|---|---|
| Aree | l'area comune e un'area privata per persona, con i nomi scelti nella configurazione guidata e salvati nelle impostazioni locali (D15): sono i nomi delle cartelle. In questo documento gli esempi usano `Famiglia` (l'area comune, nome predefinito), `Marco` e `Giulia` | `Famiglia` |
| Persone (mittenti, utenti) | i nomi delle aree private, es. `Marco`, `Giulia` | `Marco` |
| Momenti | ISO 8601 in **UTC** con la `Z`, al secondo. Le app li mostrano nell'ora locale. | `2026-06-18T07:41:02Z` |
| Date del documento | `AAAA-MM-GG`, senza ora | `2026-06-15` |
| Importi | **interi in centesimi**, negativi per rimborsi e crediti; valuta a parte (`EUR`) | `2750` = 27,50 € |
| Percorsi | relativi alla radice della cartella condivisa `Documenti` (per esempio `\\NAS-CASA\Documenti`, collegata a Windows come unità di rete), separatore `/`, senza `/` iniziale. Python e Kotlin li convertono in `\` per Windows/SMB. | `Famiglia/Archivio/Casa Lago/Bollette luce/2026/…pdf` |
| Impronta di un file | sha256 del contenuto, 64 caratteri esadecimali **minuscoli** | `dc5ab7cb…75cbb` |
| id interi | assegnati **solo dal server**, da un unico contatore crescente: unici in tutte le tabelle e in tutte le aree, mai riutilizzati. Un documento che cambia area tiene il suo id. | `8812` |
| uid | UUID v4 in minuscolo, scelto da chi crea la cosa (client): richieste, azioni, promemoria | `6f1c2d1e-4b7a-4c55-9a43-0f4f1f9b2a10` |
| JSON | UTF-8 senza BOM, chiavi in italiano come qui; chi legge ignora le chiavi che non conosce | |
| Valori elencati (stato, esito…) | chi legge deve tollerare valori nuovi che non conosce (li mostra come "altro") | |

Scrittura atomica (ovunque, server e client): si scrive un file temporaneo nascosto nella **stessa cartella**
(`.<nome>.tmp`) e poi lo si rinomina nel nome vero. Chi legge **ignora i file che iniziano con `.`** e trova sempre
un file intero o nessun file. È il metodo di `save_json` di PCA e di `LibraryEdits.send` di VCS.

---

## 1. La cartella di servizio `X:\_DCR\`

### 1.1 Cosa c'è

```
X:\_DCR\
  server.json                    battito del server (§1.4)
  modelli\                       (fase 7) modello delle impronte per telefono e client, uno solo per tutti
  impostazioni\                  copia delle impostazioni del server (aree, NAS, entità iniziali, IA): la
    settings.json                ripristina la configurazione guidata su un PC nuovo ("Ho già una cartella di servizio")
  Famiglia\                      ── una cartella per area, con i permessi dell'area (D2)
    indice.json                  manifest: quale revisione è l'ultima (§6.2)
    indice-000042.sqlite         l'indice dell'area, revisione 42 (immutabile; si tengono le ultime 3)
    indice-000041.sqlite
    delta\
      delta-000042.sqlite        le modifiche dalla 41 alla 42 (facoltativi, ultimi 30; §6.4)
    anteprime\
      8\8813.webp                anteprima della prima pagina del file 8813 (1200 px sul lato lungo)
      8\8813-m.webp              miniatura (300 px)
    impronte\                    (fase 7) impronte semantiche dei documenti dell'area (§7)
    stato.json                   stato dell'area: in coda, da confermare… (§1.4)
  Marco\                          ── come Famiglia, più:
    richieste\                   le richieste di Marco (telefono e client scrivono SOLO qui, §4)
      fatte\                     richieste lette e applicate (le ultime 200)
      scartate\                  file illeggibili (le ultime 50)
  Giulia\                         ── come Marco
```

`anteprime\<n>\`: `n` = id del file diviso 1000 (parte intera), per non avere decine di migliaia di file in una
sola cartella SMB. Formato WebP, qualità 80. Si fanno per tutti i file che hanno una pagina da mostrare
(`file.anteprima = 1`). Le anteprime stanno nell'area del **documento**: se il documento cambia area il server le
sposta.

### 1.2 Dove sta ogni cosa

| Cosa | Dove | Note |
|---|---|---|
| Schede dei documenti, file collegati, codici | `indice-*.sqlite` dell'area del documento | tabelle `documenti`, `file`, `codici` |
| **Testi estratti** (testo digitale o OCR) | nell'indice, tabella `testi` | non c'è una cartella di testi a parte: servono alla ricerca (FTS5) e il telefono li ha comunque nell'indice |
| Anteprime | `_DCR\<area>\anteprime\` | file WebP, scaricati dal telefono quando servono |
| Impronte semantiche | `_DCR\<area>\impronte\` | fase 7, file binario fuori dall'indice (§7) |
| **Registro delle entità** | nell'indice dell'area, tabelle `entita`, `indizi`, `serie` | quindi ha i permessi dell'area (D5: mai nel repository) |
| Proposte in attesa (Da confermare) | nell'indice di chi deve rispondere (il mittente), tabelle `proposte`, `proposte_documenti` | |
| **Promemoria** | nell'indice dell'area del **documento**, tabella `promemoria`; quelli senza documento nell'area di chi li crea | D9; su un documento di Famiglia li vedono tutti e due (§9, risposta 1) |
| Arrivi (cosa è entrato da `In arrivo` e com'è finito) | nell'indice di chi l'ha mandato, tabella `arrivi` | serve agli stati 🔵🟢 (§5) |
| **Registro delle operazioni** (spostamenti, rinomine, correzioni; annullabile) | nell'indice dell'area del documento, tabella `operazioni` | |
| Esito delle richieste dei client | nell'indice di chi le ha mandate, tabella `richieste` | |
| Stati del server e delle code | `_DCR\server.json`, `_DCR\<area>\stato.json` | |
| Impostazioni del server | `_DCR\impostazioni\settings.json` (copia) | l'originale è sul PC |

### 1.3 Permessi

| Cartella | Marco | Giulia | Account del server |
|---|---|---|---|
| `_DCR\` (i file nella radice, `modelli\`) | lettura | lettura | lettura e scrittura |
| `_DCR\impostazioni\` | — | — | lettura e scrittura |
| `_DCR\Famiglia\` | lettura | lettura | lettura e scrittura |
| `_DCR\Marco\` | lettura e scrittura | — | lettura e scrittura |
| `_DCR\Giulia\` | — | lettura e scrittura | lettura e scrittura |

Le richieste di una persona vanno **sempre nella sua cartella**, anche quando riguardano un documento di Famiglia:
così il permesso del NAS dice con certezza chi le ha mandate, e `_DCR\Famiglia\` resta in sola lettura per i client.
Se il NAS non permette di dare la scrittura solo su `richieste\`, Marco ha la scrittura su tutta `_DCR\Marco\`: per
contratto i client scrivono solo in `richieste\`. L'account del server si sceglie in fase 6 (D2); finché il server
usa l'account di Marco, `impostazioni\` è anche di Marco.

### 1.4 File di stato (JSON)

`_DCR\server.json` — battito, come `heartbeat.json` di PCA. Scritto al massimo una volta al minuto, o subito se
cambia la fase. Il telefono lo usa per dire "il PC di casa è spento: i documenti al sicuro verranno archiviati alla
sua accensione".

```json
{"formato": 1, "il": "2026-06-18T07:41:30Z", "intervallo": 60, "fase": "lavoro",
 "versione": "0.4.0", "computer": "PC-STUDIO"}
```

`fase`: `attesa` (acceso, niente da fare), `lavoro`, `gpu_occupata` (aspetta il turno GPU, R8), `fuori_fascia`,
`errore`, `fermo` (scritto all'uscita pulita). Il server è considerato spento se `il` è più vecchio di
3 × `intervallo` secondi, o se `fase` è `fermo`.

`_DCR\<area>\stato.json` — riscritto quando cambia. Non contiene nomi di file di altre aree.

```json
{"formato": 1, "area": "Marco", "aggiornato_il": "2026-06-18T07:43:31Z", "revisione": 118,
 "in_arrivo": 2, "in_lavorazione": "Bolletta_Elettra_2026-06.pdf",
 "da_confermare": 1, "duplicati": 0, "richieste_in_attesa": 0}
```

(`in_arrivo` e `duplicati` sono 0 e `in_lavorazione` è `null` per Famiglia, che non ha `In arrivo`.)

### 1.5 Il server sul PC

SQLite non si scrive in modo affidabile attraverso SMB (blocchi incerti, WAL impossibile). Perciò:

- l'**originale** di ogni indice sta sul PC del server, `%LOCALAPPDATA%\DocumentCraftRevolution\indici\<area>.sqlite`,
  in modalità WAL; lo scrive solo il processo `--server`;
- su `_DCR` il server **pubblica copie** complete e immutabili (§6). Una copia pubblicata contiene tutto: un PC nuovo
  riparte copiando l'ultima revisione di ogni area (e `impostazioni\settings.json`), come il ripristino di PCA;
- il contatore degli id: all'avvio il server prende il massimo fra `meta.ultimo_id` e il più alto id di ogni tabella
  dei tre indici, e da lì continua (tiene il valore anche in `%LOCALAPPDATA%\…\stato\contatore.json`). Ogni
  pubblicazione scrive in `meta.ultimo_id` il valore attuale;
- sul PC del server la finestra del client legge direttamente gli originali, con una connessione in sola lettura.

### 1.6 Cartelle trascinate: organizza o mantieni (il flag del drag&drop)

Una cartella che arriva intera in `<persona>/In arrivo/` può portare, nella sua radice, la marca
`.dcr-cartella.json`. Il client la scrive **prima** di copiarci i file (decisione dell'utente dell'8/12):

```json
{"formato": 1, "modo": "mantieni", "dove": {"area": "Marco", "tema": "Viaggi"}, "utente": "Marco"}
```

| `modo` | Cosa fa il server |
|---|---|
| `organizza` (**predefinito**: anche senza marca, quindi anche per le cartelle copiate a mano) | Le cartelle non contano: ogni file come se fosse arrivato da solo, niente pratica, in Da confermare senza la struttura. Il percorso d'origine resta nella scheda (`codici`, genere `cartella`) come parola cercabile e piccolo indizio (un'entità nota nel nome di una cartella diventa una proposta). |
| `mantieni` | La cartella va in Archivio così com'è (sottocartelle e nomi dei file, `file.nome_scelto = 1`) in `dove`: `{"area", "tema"}` → `<area>/Archivio/<tema>/<cartella>/…`, `{"entita_id"}` → `<area dell'entità>/Archivio/<entità>/<cartella>/…`, senza `dove` → `<mittente>/Archivio/<cartella>/…` con il nome della cartella come tema. I documenti si leggono, si classificano e si cercano come gli altri; niente quasi-duplicati né regole imparate; la pratica è registrata con `pratiche.percorso`. Correggere la scheda o cambiare area non li toglie dalla cartella; cambiare tema, entità o serie sì (prendono posto e nome di DCR). |
| `pratica` | La regola dell'8/12: i riconosciuti si archiviano come gli altri, gli altri restano in Da confermare con la loro struttura, la pratica è registrata (R6; per le cartelle mandate dal telefono come pratiche). |

Un `modo` sconosciuto vale `organizza`; un'area di `dove` che chi manda non vede vale la sua area. La marca è un file
nascosto (comincia con il punto): non è un documento. Il server la toglie insieme alla cartella quando l'ha svuotata.
Il client parte con `organizza` (adatto alla prima sistemazione: si trascina tutto e DCR organizza) e chiede il posto
solo quando si sceglie `mantieni`.

---

## 2. L'indice SQLite

Un database per area, con lo **stesso schema** per tutte e tre (`schema.sql`). Il telefono e il client di Marco
scaricano quello di Famiglia e quello di Marco, e cercano in tutti e due (`ATTACH`, oppure due interrogazioni unite).

### 2.1 Tabelle in breve

| Tabella | Una riga per | Chiave |
|---|---|---|
| `meta` | chiave–valore: `formato`, `leggibile_da`, `area`, `revisione`, `generato`, `server_versione`, `ultimo_id`, `tipo_file` (`indice`/`delta`), `delta_da` | `chiave` |
| `entita`, `indizi`, `serie` | registro delle entità (§3) | `id` |
| `pratiche` | pratica (R6), predisposta: si usa dalla fase 8 | `id` |
| `documenti` | **scheda** di un documento | `id` |
| `codici` | codice letto nel documento (POD, PDR, targa, n. fattura…) | `doc_id, genere, valore` |
| `file` | file di un documento (uno `principale`, eventuali `copia`) | `id` |
| `testi` | testo estratto di un file | `file_id` |
| `fts_scheda`, `fts_testo` | ricerca a parole (FTS5), tenute dai trigger | `rowid` |
| `proposte`, `proposte_documenti` | domanda in attesa in Da confermare, e i documenti a cui si riferisce | `id` |
| `arrivi` | file visto in `In arrivo` e com'è finito (solo indici di Marco e Giulia) | `id` |
| `promemoria` | promemoria (fase 9) | `uid` |
| `richieste` | richiesta di un client letta dal server, con l'esito | `uid` |
| `operazioni` | registro delle operazioni, annullabili | `id` |
| `delta_eliminati` | solo nei file delta: righe da togliere | `tabella, chiave` |

### 2.2 La scheda: `documenti`

È la scheda di REQUISITI §3.2, più i campi aggiunti da D6, D8, R6 e da questo task. Corrispondenza:

| Scheda (§3.2) | Colonne |
|---|---|
| Tipo | `tipo` (`Bolletta luce`, `F24`, `Referto`…; NULL se non riconosciuto) |
| Entità | `entita_id` + `entita` (nome copiato) — oppure `tema` (`Tasse`, `Salute`…) se il documento non ha entità; mai tutti e due |
| Serie | `serie_id` + `serie` (nome della cartella, `Bollette luce`). L'etichetta completa da mostrare è `serie — entita` (`Bollette luce — Casa Lago`) |
| Emittente | `emittente` (ragione sociale letta, `Elettra Energia S.p.A.`), `emittente_breve` (come nel nome del file, `Elettra Energia`) |
| Date | `data_documento` (emissione: decide nome del file e anno della cartella, D4/D6), `data_incerta` (1 = non letta nel testo; da dove viene la data lo dice `confidenze.data_da`, §2.7), `periodo_da`, `periodo_a`, `scadenza` |
| Importi, numero, codici | `importo_cent`, `valuta`, `numero`; gli altri codici in `codici` |
| Riassunto e parole chiave | `riassunto` (2 righe), `parole_chiave` (array JSON di 5–10 stringhe) |
| Testo completo | `testi.testo` dei suoi file |
| Proprietario, origine, impronta | `area`, `mittente`; origine e impronta sono **per file** (`file.origine`, `file.sha256`), perché un documento può avere due file arrivati per strade diverse |
| **Nome originale** (D6) | `file.nome_originale` |
| **Area** (D1–D3) | `area` |
| **File collegati** (D8) | righe di `file` con lo stesso `doc_id`: una `principale` (il PDF digitale, se c'è), le altre `copia` |
| **Pratica** (R6) | `pratica_id`, `ordine_pratica` (predisposti) |
| **Stato e confidenza** | `stato`, `classificato_da` (`regole`/`ia`/`utente`), `confidenza` (0–1, complessiva), `confidenze` (JSON per campo), `modello` |
| **Proposta in attesa** | righe di `proposte_documenti` → `proposte` con `stato = 'in_attesa'` |
| **Date di arrivo e archiviazione** | `arrivato_il` (primo file), `classificato_il`, `archiviato_il`, `aggiornato_il`, `eliminato_il` |

`documenti.stato`:

| Stato | Dove sta il file principale | Area del documento |
|---|---|---|
| `archiviato` | `<area>/Archivio/<Entità o tema>/[<Serie>/[<Anno>]/]` (senza serie direttamente nell'entità o nel tema, §2.7) | quella decisa |
| `da_confermare` | `<mittente>/Da confermare/` | **sempre quella del mittente** (D3: nel dubbio resta privato) |
| `eliminato` | nel cestino del NAS (`#recycle`) | invariata; la riga resta 30 giorni per poterla ripristinare, poi il server la toglie (con `elimina_definitivo` sparisce subito, §4.3) |

I duplicati esatti **non sono documenti** (D7): sono righe di `arrivi` con `esito = 'duplicato'` e il file sta in
`<mittente>/Duplicati/`.

Dal formato 2 non sono documenti nemmeno (solo una riga di `arrivi`, senza scheda, testo né anteprima):

- i file che DCR non sa leggere (formati non supportati, archivi zip, programmi, codice, file che non sono documenti):
  `esito = 'altri_file'`, il file va in `<mittente>/Altri file/` con le sue sottocartelle d'origine (D17);
- i file con codici, chiavi, seed, password o token (portafogli di criptovalute, chiavi private, codici di recupero,
  licenze e seriali, appunti con una password): `esito = 'riservato'`, il file va in `<mittente>/Riservati/`, **mai** in
  Famiglia, e il testo **non entra mai nell'indice** (che finisce sul telefono). `arrivi.messaggio` dice il motivo in
  breve (`Riservato (frase di recupero): fuori dall'indice`), senza il segreto.

Riferimenti fra aree: `entita_id`, `serie_id`, `proposte_documenti.doc_id`, `arrivi.doc_id`, `promemoria.doc_id` non
hanno chiave esterna, perché l'oggetto può stare nell'indice di un'altra area (di regola Famiglia). Per questo accanto
c'è sempre o il nome copiato (`entita`, `serie`) o l'area dove cercare (`doc_area`). Regola: un documento archiviato
ha l'entità e la serie della **sua** area; un documento in Da confermare non ha `entita_id` (l'entità proposta è nella
proposta).

Nome del file (D6), calcolato dal server (tranne quando `file.nome_scelto = 1`, vedi `ripristina_nome_originale`): `AAAA-MM-GG <tipo> <emittente_breve> - <entita>.<estensione>`; senza entità
niente ` - <entita>`; con `data_incerta = 1` la data è seguita da ` (data？)` se viene dai metadati del file o dalla data
di arrivo, da ` (data file)` se è la data di ultima modifica del file (`2026-06-18 (data？) Referto … .pdf`, D12, §2.7);
un nome già
presente prende ` (2)`, ` (3)`…; caratteri vietati da Windows (`\ / : * ? " < > |`) tolti; le copie (D8) hanno
` (copia scansione)` o ` (copia foto)` prima dell'estensione. **In Da confermare e in Duplicati il file tiene il nome
originale** (D6 rinomina solo gli archiviati; un nome già presente prende ` (2)`): lo rinomina il server quando lo
archivia, con il nome che la proposta mostra già (`dati.percorso`).

### 2.3 I file: `file`

Una riga per ogni file fisico. Vincoli (nello schema): **un solo principale per documento**; **uno sha256 una volta
sola per area** (D7); un percorso una volta sola. Colonne principali: `ruolo`, `percorso` (dove sta adesso),
`nome_originale`, `estensione`, `mime`, `byte`, `sha256`, `pagine`, `digitale` (1 = PDF/Office con testo, 0 =
scansione o foto), `testo_da` (`testo`/`ocr`/`nessuno`), `anteprima`, e da dove è arrivato: `mittente`, `origine`
(`telefono`, `desktop`, `cartella` = copiato a mano in `In arrivo`, `cernita` = fase 10), `dispositivo`,
`percorso_arrivo`, `arrivato_il`, `archiviato_il`, `modificato_il`; `nome_scelto` (1 = nome deciso dall'utente,
il server non lo ricalcola).

Quasi-duplicato (D8): il secondo file diventa una riga `ruolo = 'copia'` dello stesso documento; se il nuovo file è il
PDF digitale e il vecchio una scansione, il server scambia i ruoli (il digitale diventa principale) e rinomina.

### 2.4 Testo: `testi`

Una riga per file, `testo` con le pagine separate dal carattere `\f` (U+000C, "nuova pagina"), così pagina e
posizione di un risultato si ricostruiscono. Testo vuoto se il file non ne ha (`testo_da = 'nessuno'`).

### 2.5 Ricerca a parole: FTS5

Due tabelle virtuali, tokenizzatore `unicode61 remove_diacritics 2` (accenti ignorati: `citta` trova `Città`),
prefissi indicizzati da 2 e 3 caratteri:

- **`fts_scheda`**, `rowid = documenti.id`, colonne `tipo, entita, serie, emittente, numero, codici, riassunto,
  parole_chiave, nomi, altro`. `entita` contiene l'entità o il tema; `nomi` i nomi originali e attuali dei file;
  `altro` la data, la scadenza, l'importo scritto all'italiana (`27,50`) e l'area. Una riga per documento **non
  eliminato**. Non si scrive mai a mano: la tengono i trigger su `documenti`, `file` e `codici`, attraverso la vista
  `v_fts_scheda`.
- **`fts_testo`**, `rowid = file.id`, contenuto esterno (`content='testi'`): il testo non è copiato due volte. La
  tengono i trigger su `testi`.

Chi legge l'indice usa i trigger solo applicando i delta (§6.4); per il resto le FTS sono già pronte.

Ricerca consigliata (provata in `schema.sql`, vedi la verifica in fondo): un risultato per documento, la scheda pesa
più del testo.

```sql
WITH colpi AS (
    SELECT rowid AS doc_id, bm25(fts_scheda, 5, 8, 6, 4, 6, 8, 2, 3, 3, 1) AS punti
      FROM fts_scheda WHERE fts_scheda MATCH :q
    UNION ALL
    SELECT f.doc_id, bm25(fts_testo) * 0.5
      FROM fts_testo JOIN file f ON f.id = fts_testo.rowid
     WHERE fts_testo MATCH :q)
SELECT d.id, d.tipo, d.entita, d.tema, d.serie, d.data_documento, d.stato, min(punti) AS punti
  FROM colpi JOIN documenti d ON d.id = colpi.doc_id
 WHERE d.stato <> 'eliminato'               -- più i filtri: d.tipo = ?, d.entita_id = ?, d.data_documento BETWEEN ? AND ?…
 GROUP BY d.id ORDER BY punti LIMIT 50;
```

Come l'app trasforma ciò che scrive l'utente in `:q` (stessa regola su telefono e desktop): le parole fra virgolette
restano una frase (`"27,50"`); le altre parole diventano prefissi (`"bollett"*`), togliendo l'ultima vocale alle parole
di 5 lettere o più, così `bollette` trova anche `bolletta`; le parti si uniscono con AND. Un codice
(`IT999E00220002`) si cerca così com'è. Filtri (tipo, entità, area, date, importi, scadenza) sono colonne normali con
i loro indici. Le interrogazioni `MATCH` vanno sempre con parametri, mai incollando il testo dell'utente.

### 2.6 Versione dello schema e migrazioni

- `PRAGMA user_version` = `meta.formato` = versione dello schema (oggi **2**, `leggibile_da` 1: §2.7).
- `meta.leggibile_da` = la versione più vecchia di lettore che capisce il file.
- **Modifica che aggiunge** (tabella nuova, colonna nuova con default, valore nuovo in un elenco): `formato` + 1,
  `leggibile_da` invariato. Le app vecchie continuano a funzionare, perché chiamano le colonne per nome (mai
  `SELECT *`), ignorano tabelle e colonne che non conoscono e tollerano valori nuovi.
- **Modifica che rompe** (colonna tolta o rinominata, significato cambiato): `leggibile_da` = nuovo `formato`. Un'app
  con una versione più vecchia tiene la sua ultima copia e dice "aggiorna l'app per vedere i documenti nuovi".
- Il server ha le migrazioni in `indice.MIGRAZIONI` (`desktop/src/indice.py`; la chiave `N` porta da `N-1` a `N`), le
  applica agli originali all'avvio, in una transazione ciascuna, e poi pubblica una revisione **intera** (i delta non attraversano un cambio
  di schema). SQLite non cambia un `CHECK` con `ALTER TABLE`: in quel caso la migrazione ricrea la tabella (nuova
  tabella, copia, rinomina), poi ricrea trigger e viste e ricostruisce le FTS:
  `INSERT INTO fts_testo(fts_testo) VALUES('rebuild')` per il testo, e per la scheda
  `DELETE FROM fts_scheda; INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto,
  parole_chiave, nomi, altro) SELECT * FROM v_fts_scheda;` (provati tutti e due).
- I client che hanno bisogno di SQLite: versione **3.38 o successiva** con FTS5 e JSON. Python 3.13 sul PC ha
  SQLite 3.49.1 (provato). Sul telefono il SQLite di Android non garantisce FTS5: l'app usa il driver SQLite
  **incluso nell'app** (`androidx.sqlite:sqlite-bundled`), da verificare in fase 4.

### 2.7 Formato 2 (9/12): cosa cambia per i client

Solo aggiunte (`leggibile_da` resta 1): un'app che conosce il formato 1 continua a leggere gli indici, ma deve
tollerare i valori nuovi (§0) e mostrarli bene appena può.

| Cosa | Formato 2 |
|---|---|
| `arrivi.esito` | tre valori nuovi: `altri_file` (file in `<mittente>/Altri file/`), `riservato` (file in `<mittente>/Riservati/`, fuori dall'indice), `eliminato` (documento eliminato per sempre: `doc_id`, `doc_area`, `file_id`, `percorso` NULL). Stati per il telefono in §5.1 |
| `documenti.confidenze.data_da` | da dove viene `data_documento`. Letta nel testo (`data_incerta = 0`): `ia` (data dell'IA, ricontrollata sul testo), `regole` (trovata dalle regole), `testo` (classificazione con le sole regole). Non letta: `metadati` (data di creazione del PDF/Office o di scatto della foto: nome con `(data？)`), `file` (data di ultima modifica del file: nome con `(data file)`), `arrivo` (nessuna data plausibile: nome con `(data？)`). Le ultime tre hanno `data_incerta = 1` |
| Anno nel percorso | la cartella dell'anno (`…/Bollette luce/2026/`) solo per una serie periodica **e** una data letta nel testo; con `data_incerta = 1` il file sta nella cartella della serie |
| Serie e cartelle (cambia D4) | una serie **nota** (quelle dei tipi fissi e i loro sinonimi: Manuali, Polizze, Garanzie…) ha subito la sua cartella. Una serie **nuova** no: il primo documento va direttamente nella cartella dell'entità o del tema, con `serie` NULL e il nome proposto in `confidenze.serie_proposta`; dal 2° documento con la stessa serie nello stesso posto la cartella nasce e il primo ci viene spostato (operazione `sposta`, `dettagli.serie_nata`). Non c'è più la cartella «Altri documenti»: un documento senza serie sta nell'entità o nel tema |
| Nomi delle serie | il server riduce i sinonimi (Manuali tecnici, Libretti di istruzioni → Manuali) e riusa una serie che c'è già nel posto con lo stesso nome a meno di maiuscole, accenti, singolare/plurale. Un nome scelto dall'utente (`correggi_scheda` con `serie`, `riclassifica`) resta com'è |
| Cartelle della persona | `<persona>/Altri file/` e `<persona>/Riservati/` accanto a `In arrivo`, `Archivio`, `Da confermare`, `Duplicati`; le crea e le riempie il server, l'utente le gestisce a mano |
| Manifest | `"schema": 2` |
| Azione nuova | `elimina_definitivo` (§4.3) |

---

## 3. Il registro delle entità

Regole: decisione D5; qui il formato. Il registro di un'area sta nel suo indice: Famiglia ha le
case e le auto di famiglia, Marco e Giulia le loro persone e i loro conti. Il server, per un documento mandato da Marco,
confronta gli indizi con i registri di **Famiglia e Marco** (mai Giulia, come per i duplicati in D7).

### 3.1 Tabelle

- **`entita`**: `nome` (quello scelto dall'utente: diventa la cartella e la fine del nome del file), `genere`
  (`casa`, `auto`, `persona`, `conto`, `altro`), `area`, `stato`:
  `nota` = nome noto in partenza senza indizi (al primo avvio il server crea le entità note in partenza della configurazione guidata, es. `Casa Mare` e `Casa Lago`, in
  Famiglia così), `confermata`, `dismessa` (casa venduta, auto rottamata: non si propone più per i documenti nuovi).
  Nome unico nell'area, senza distinguere maiuscole. `titolare = 1` segna la persona a cui appartiene l'area (Marco,
  Giulia: genere `persona`, con il codice fiscale come indizio forte): serve solo a decidere l'area di un documento
  (intestato a Giulia → area Giulia) e **non diventa una cartella**, perché i documenti personali vanno sotto i temi
  (D4: `Marco\Archivio\Salute\Referti\2026\`).
- **`indizi`**: `entita_id`, `genere`, `valore` (come letto), `valore_norm` (per il confronto, §3.2), `forza`
  (`forte`/`debole`, tabella di entita.md), `stato` (`confermato`, `proposto`, `scartato`), `fonte_doc_id`.
  Un indizio forte confermato appartiene a **una sola** entità (indice unico nello schema; fra aree diverse lo
  controlla il server).
- **`serie`**: le serie note: `area`, `entita_id` **o** `tema`, `nome` (cartella, plurale), `tipo` dei documenti,
  `periodica` (1 = sottocartella per anno, D4), `fornitori` (JSON degli emittenti visti).

Generi di indizio (elenco aperto; `valore_norm` fra parentesi):

| Genere | Forza | Normalizzazione |
|---|---|---|
| `pod` | forte | maiuscolo, senza spazi (`IT999E00110001`) |
| `pdr` | forte | solo cifre (14) |
| `utenza_acqua`, `utenza_tari` | forte | maiuscolo, senza spazi |
| `indirizzo` (di fornitura) | forte | minuscolo, senza accenti e punteggiatura, abbreviazioni sciolte (`v.`→`via`, `p.zza`→`piazza`), poi `via e civico|CAP` (`via del faro 3|99002`) |
| `targa`, `telaio` | forte | maiuscolo, senza spazi e trattini |
| `codice_fiscale` | forte | maiuscolo |
| `iban4`, `carta4` | forte | **solo le ultime 4 cifre**: l'IBAN e la carta interi non si salvano mai |
| `comune`, `intestatario`, `amministratore`, `nome_cognome`, `banca`, `compagnia`, `modello` | debole | minuscolo, senza accenti, spazi singoli |
| `polizza`, `tessera_sanitaria` | debole | maiuscolo, senza spazi |
| `data_nascita` | debole | `AAAA-MM-GG` |

### 3.2 Come si usa (server)

1. L'IA estrae gli indizi del documento (finiscono anche in `codici`).
2. Un indizio **forte confermato** di Famiglia o del mittente → entità trovata: il documento va nella sua serie.
   Due indizi forti che portano a entità diverse → Da confermare, proposta `classificazione` con motivo
   "indizi in conflitto".
3. Indizi **nuovi** → proposta (§3.3) e documento in Da confermare del mittente. Se nel frattempo arrivano altri
   documenti con lo stesso indizio, si aggiungono alla **stessa** proposta (`proposte_documenti`): una conferma vale
   per tutti.
4. Solo indizi deboli che indicano un'entità nota → proposta, non certezza.
5. Proposta rifiutata: il server non ripropone gli stessi indizi (li ritrova nelle proposte `rifiutata`).
6. Entità rinominata: il server rinomina la cartella e i file, aggiorna `documenti.entita` e registra le operazioni.

### 3.3 Proposte e conferme

`proposte`: `genere`, `stato` (`in_attesa`, `confermata`, `corretta` = confermata con modifiche, `rifiutata`,
`superata` = non serve più, per esempio perché l'utente ha corretto la scheda a mano), `per` (chi deve rispondere:
il mittente, D3), `domanda` (frase pronta, scritta dal server, che l'app mostra così com'è), `dati`, `risposta`,
`richiesta_uid`. Sta nell'indice di `per`. Il contenuto di `dati` per genere:

| Genere | Domanda tipo | `dati` |
|---|---|---|
| `nuova_entita` | "Nuova casa: Via del Faro 3, POD IT…, 3 bollette → è *Casa Lago*?" | `{"genere":"casa", "nome":"Casa Lago", "entita_id":3 o null, "area":"Famiglia", "indizi":[{"genere","valore","forza"}], "serie":"Bollette luce", "tipo":"Bolletta luce", "periodica":true, "percorso":"<dove andrà il primo documento>"}` — `entita_id` c'è quando il nome proposto è un'entità `nota` |
| `indizio` | "Nuovo POD per Casa Lago (cambio contatore?): lo aggiungo?" | `{"entita_id":3, "entita":"Casa Lago", "area":"Famiglia", "indizi":[…]}` |
| `area` | "È un documento di famiglia o solo tuo?" | `{"area_proposta":"Famiglia", "motivo":"…"}` |
| `classificazione` | "Non sono sicuro: è un F24 IMU di Casa Mare?" | `{"campi":{"tipo":"F24", "entita_id":2, …}, "percorso":"…", "motivo":"confidenza_bassa" / "illeggibile" / "indizi_in_conflitto"}`; con `"area"` e `"simile_a": <doc_id>` è la proposta «come gli altri» (§3.5) |
| `quasi_duplicato` | "È la stessa bolletta di quella del 16/03?" | `{"doc_id":8700, "doc_area":"Famiglia", "motivo":"…"}` (solo quando il server non è sicuro; se è sicuro unisce da solo, D8) |

L'utente risponde con le azioni `conferma_proposta` / `rifiuta_proposta` (§4.3). Con la risposta il server compila
`risposta` (per esempio `{"nome":"Casa Lago"}`), mette lo stato, aggiorna il registro (entità `confermata`, indizi
`confermato`), sposta i documenti e scrive le operazioni.

### 3.4 Formato di scambio del registro (JSON)

Per riempire il registro all'installazione (le entità note in partenza: `registro_iniziale` nelle impostazioni locali), per le prove (`<prova>\finti\registro-iniziale.json`
del set di prova è già in questo formato) e per esportarlo in un file leggibile, il server legge e scrive questo JSON
con un suo comando (fase 2). Il file contiene dati personali: sta sul NAS o sul PC, **mai nel repository**.

```json
{
  "formato": 1,
  "Famiglia": {
    "entita": [
      {"nome": "Casa Lago", "genere": "casa", "stato": "confermata",
       "indizi": {"pod": ["IT999E00220002"], "indirizzo": ["Via del Faro 3, 99002 Città Beta (XB)"], "comune": ["Città Beta"]},
       "serie_note": {"Bollette luce": ["Elettra Energia"]},
       "nota": ""}
    ]
  },
  "Marco":  {"titolare": {"nome": "Marco Bianchi", "codice_fiscale": "BNCMRC80A01Z999K"}, "entita": []},
  "Giulia": {"titolare": {"nome": "Giulia Verdi", "codice_fiscale": "VRDGLI82B41Z999P"}, "entita": []}
}
```

Regole di lettura: `formato` mancante = 1; chiavi sconosciute (`nota` in cima al file…) ignorate. Per ogni entità:
`stato` mancante = `nota` se `indizi` è vuoto, altrimenti `confermata`; `indizi` è `{genere: [valori]}`, la forza
viene dalla tabella del §3.1 (genere sconosciuto = debole), `valore_norm` si calcola; `serie_note` diventa righe di
`serie` (`nome` = chiave, `fornitori` = valori, `periodica` = 1 se il nome è nell'elenco delle serie periodiche del
server, `tipo` dedotto dal nome). `titolare` diventa un'entità `persona` con `titolare = 1` e il codice fiscale come
indizio forte. L'importazione **aggiunge** e non cancella: un'entità con lo stesso nome nella stessa area si completa
con gli indizi nuovi.

### 3.5 Le scelte dell'utente insegnano

Un documento che l'utente ha sistemato (`classificato_da = 'utente'`: `correggi_scheda`, `riclassifica`, la
conferma di una proposta `classificazione` o `area`) è una regola: «i documenti di questo emittente e di questo tipo
vanno qui». Non c'è una tabella: il server le ricava dalle schede (con il tipo e l'emittente di prima, presi dalle
`operazioni`), quindi una scelta annullata smette subito di valere. Decisione dell'utente dell'8/12:

- **i nuovi da soli**: un documento nuovo dello stesso emittente e di un tipo compatibile (lo stesso, o la stessa prima
  parola: "Fattura" e "Fattura fisioterapia") si archivia come ha deciso l'utente; `confidenze.regola_utente` = il
  documento da cui ha imparato. Vale l'ultima scelta. Gli indizi forti battono la regola (un POD che l'entità della
  regola non ha, un documento di un'altra persona, indizi in conflitto: resta la domanda);
- **l'attesa propone**: i documenti già in Da confermare non si spostano: ricevono una proposta `classificazione` pronta
  («Come gli altri documenti di Studio Fisio Demo: Fattura fisioterapia in Salute / Fisioterapia?»), che prende il
  posto delle loro proposte (non di quelle `area` e `indizio`). L'esito della richiesta dice quante.

---

## 4. Chi scrive cosa: le richieste dei client

### 4.1 Regola

**Il server è l'unico che scrive gli indici, l'Archivio, Da confermare, Duplicati, Altri file e Riservati.** Telefono e client non aprono
mai in scrittura un SQLite sul NAS e non spostano file nell'archivio. Scrivono solo:

| Chi | Dove | Cosa |
|---|---|---|
| Telefono, client, utente a mano | `<persona>/In arrivo/` | i file nuovi (l'app di sincronizzazione, il drag&drop, Esplora risorse) |
| Telefono e client di una persona | `_DCR/<persona>/richieste/` | file-richiesta JSON, solo nuovi, mai modificati dopo |
| L'utente, a mano | `<persona>/Duplicati/`, `<persona>/Altri file/`, `<persona>/Riservati/` | svuotarle, spostare i file altrove (D7, D17) |

Tutto il resto (`_DCR/<area>/…`, `Archivio`, `Da confermare`) lo scrive il server.

### 4.2 Il file-richiesta

Nome: `<momento in millisecondi>-<primi 8 caratteri dell'uid>.json`, scritto come `.…json.tmp` e poi rinominato
(come `changes/` di VCS). Contenuto:

```json
{
  "formato": 1,
  "uid": "6f1c2d1e-4b7a-4c55-9a43-0f4f1f9b2a10",
  "utente": "Marco",
  "dispositivo": "Pixel 11 Pro",
  "app": "DCR Android 0.4.0",
  "creata_il": "2026-06-18T09:01:40Z",
  "revisioni_viste": {"Famiglia": 41, "Marco": 118},
  "azioni": [
    {"uid": "0b9e4c3a-…", "azione": "conferma_proposta", "proposta_id": 8814, "modifiche": {}}
  ]
}
```

- `utente` deve coincidere con la cartella; se non coincide vale la cartella e la richiesta è `rifiutata`.
- `revisioni_viste`: le revisioni degli indici su cui l'utente ha deciso (servono al server per riconoscere i
  conflitti e al registro).
- Una richiesta può avere più azioni (per esempio "elimina questi 5 documenti"); ognuna ha il suo `uid`.

### 4.3 Le azioni

| Azione | Campi | Cosa fa il server |
|---|---|---|
| `annuncia_invio` | `sha256`, `nome`, `byte`, `origine`, `dispositivo`, `pratica` (facoltativo, fase 8) | Ricorda origine e dispositivo di un file che sta per arrivare in `In arrivo`. Quando arriva il file con quello sha256, li copia in `arrivi` e `file`. Senza annuncio: `origine = 'cartella'`, `dispositivo = ''`. Annunci mai arrivati dimenticati dopo 90 giorni. Il telefono lo manda quando mette un file nella cartella sincronizzata; il client desktop prima di copiare. |
| `conferma_proposta` | `proposta_id`, `modifiche` (`{"nome":…}` per correggere il nome dell'entità, `{"area":…}` per scegliere l'area, `{"campi":{…}}` per correggere la classificazione proposta) | §3.3. Senza modifiche: `confermata`; con modifiche: `corretta`. |
| `rifiuta_proposta` | `proposta_id`, `motivo` (facoltativo) | Proposta `rifiutata`; i documenti restano in Da confermare finché l'utente corregge la scheda. |
| `correggi_scheda` | `doc_id`, `campi`: qualunque fra `tipo`, `entita_id`, `tema`, `serie`, `emittente`, `emittente_breve`, `data_documento`, `periodo_da`, `periodo_a`, `scadenza`, `importo_cent`, `numero`, `riassunto`, `parole_chiave` | Cambia solo i campi indicati, `classificato_da = 'utente'`, ricalcola nome e percorso e sposta il file se serve; un documento in Da confermare completo viene archiviato. Le proposte del documento diventano `superata`. Insegna (§3.5). |
| `riclassifica` | `doc_ids` (fino a 500, anche di serie diverse), `destinazione`: `{"tema":"Salute"}` o `{"entita_id":…}`, `serie` (`"Fisioterapia"`; nuova se non c'è), `tipo` e `area` facoltativi | Porta i documenti scelti nella categoria (spostati e rinominati, `classificato_da = 'utente'`; quelli senza tipo restano in Da confermare con la scheda sistemata). Prima controlla tutti i documenti: se uno non va, non si muove niente. Le operazioni (`correggi`) hanno in `dettagli` lo stesso `gruppo` (l'uid della richiesta): `annulla_operazione` su una di esse riporta indietro tutto il gruppo. I documenti dello stesso emittente e tipo che arriveranno seguono la categoria nuova (§3.5). |
| `sposta_area` | `doc_id`, `area` | Solo fra Famiglia e l'area di chi chiede. Da Famiglia alla propria area privata: **solo se chi chiede è `documenti.mittente`** (D13); se lo chiede l'altra persona l'azione è `rifiutata` con il messaggio "Solo chi ha mandato il documento può spostarlo nella sua area privata" (in `richieste.esiti`; il documento resta in Famiglia). Dalla propria area privata a Famiglia: il proprietario. Il documento passa all'indice dell'altra area con lo stesso id, insieme ai suoi promemoria. |
| `elimina_documento` | `doc_id` | File nel cestino del NAS, `stato = 'eliminato'` per 30 giorni. |
| `elimina_definitivo` | `doc_id` | **Formato 2, senza annullamento**: il client chiede una doppia conferma prima di mandarla. Vale in ogni stato (anche su un documento già eliminato). Il file (e i suoi duplicati in `Duplicati`) va nel `#recycle` del NAS e lì resta; dall'indice spariscono subito la scheda, i file, il testo, i codici, le anteprime, le proposte, i promemoria e le operazioni del documento, in tutte le aree; resta una sola operazione `elimina` con `dettagli` `{"definitivo": true}`, `annullabile = 0`. Le righe di `arrivi` passano a `esito = 'eliminato'`. Dopo la pubblicazione il server cancella **tutte** le revisioni pubblicate prima (§6.3), così il testo non resta in una copia vecchia sul NAS. |
| `elimina_copia` | `file_id` | Solo `ruolo = 'copia'` (D8: "la copia si elimina con un tocco"). |
| `ripristina_documento` | `doc_id` | Entro i 30 giorni, se il file è ancora nel cestino del NAS. |
| `rinomina_entita` | `entita_id`, `nome` | §3.2 punto 6. |
| `ripristina_nome_originale` | `file_id` | Rinomina il file archiviato con `nome_originale` (` (2)` se il nome c'è già nella cartella) e mette `file.nome_scelto = 1`: da lì il server non ricalcola più quel nome, nemmeno dopo una correzione della scheda (§9, risposta 5). |
| `annulla_operazione` | `operazione_id` | Solo se `annullabile = 1` e non già annullata; scrive un'operazione `annulla`. |
| `promemoria_salva` | `promemoria`: l'oggetto intero (`uid`, `doc_id`, `doc_area`, `quando`, `testo`, `stato`, `origine`) | Crea o sostituisce il promemoria con quell'`uid` nell'indice dell'area del documento (o di chi chiede, se non ha documento). Su un documento di Famiglia lo può modificare anche l'altra persona. |
| `promemoria_elimina` | `uid` | Lo toglie. |
| `pratica_crea`, `pratica_unisci`, `pratica_estrai` | riservate alla fase 8 (`nome`, `doc_ids`, `pratica_ids`) | Fino alla fase 8: `rifiutata`, "non ancora disponibile". |

Controlli comuni: il documento deve essere in un'area che chi chiede può vedere (Famiglia o la sua), altrimenti
"documento non trovato" (non si rivela che esiste). Nelle aree private decide solo il proprietario; i documenti di
Famiglia li gestiscono tutti e due (correggere la scheda, eliminare, copie, promemoria), tranne lo spostamento
nell'area privata, che spetta solo a chi l'ha mandato (D11, D13). L'app mostra "Sposta nella mia area" solo su quei
documenti, ma il controllo vero lo fa il server. Proposta già risolta → `rifiutata`, "già risolta".

### 4.4 Come il server le applica, e come il client sa che è fatto

1. A ogni giro, **prima** di guardare `In arrivo`, il server legge `_DCR/<persona>/richieste/*.json` (non nascosti)
   in ordine di nome.
2. Una richiesta con un `uid` già in `richieste` è già stata applicata: si sposta in `fatte/` e basta (così mandarla
   due volte non fa danni: il client può ripeterla se non è sicuro di averla scritta).
3. Le azioni si applicano in ordine, ognuna nella sua transazione sull'originale. Correzioni di campi: vince
   l'ultima (per `creata_il`), come le modifiche del telefono in PCA.
4. Il server scrive la riga in `richieste` (`stato` `applicata` / `parziale` / `rifiutata`, `esiti` per azione con
   l'eventuale `messaggio`) e le righe in `operazioni` (`richiesta_uid`).
5. Pubblica le revisioni degli indici toccati (§6), **poi** sposta il file in `fatte/`. Se il PC si spegne in mezzo,
   al giro dopo il punto 2 rimette le cose a posto.
6. JSON illeggibile: si riprova per 10 minuti (può essere un file a metà), poi va in `scartate/`.
7. File `.tmp` più vecchi di un giorno: cancellati.

Il client tiene ogni richiesta mandata come **"in attesa"** (pallino arancione, come VCS) e può già mostrarne
l'effetto previsto (per esempio nascondere il documento eliminato). Quando scarica un indice in cui
`richieste.uid` c'è, la richiesta è chiusa: se è `rifiutata` o `parziale` mostra il messaggio e torna allo stato
dell'indice. Se il PC è spento la richiesta aspetta sul NAS: niente si perde.

---

## 5. Gli stati di un documento visti da telefono e client

Valgono per i file mandati **da quel telefono o quel client** (la lista "Inviati", A4) e, per i documenti in archivio,
nella ricerca.

| Simbolo | Stato | Significato | Si può togliere dal telefono? |
|---|---|---|---|
| 🔴 | Non sul NAS | Il file è solo nel telefono (o in coda all'app di sincronizzazione) | no |
| 🔵 | Al sicuro | È in `In arrivo` sul NAS, il server non l'ha ancora archiviato (PC spento o in coda) | sì |
| 🟡 | Da confermare | Il server l'ha letto ma ha una domanda (`proposte`): è in `<persona>/Da confermare/` | sì |
| ⚪ | Duplicato | Era già nell'archivio: è in `<persona>/Duplicati/`, con il rimando all'originale | sì |
| 🟢 | Archiviato | Nell'Archivio, con il suo percorso finale | sì |
| ⚫ | Eliminato | Il documento è stato eliminato dall'archivio (cestino del NAS) | sì |

### 5.1 Come il telefono lo riconosce: l'impronta sha256

Quando "Invia a DCR" copia un file nella cartella sincronizzata, il telefono calcola subito lo **sha256** e lo tiene
nella sua lista degli inviati (con nome, byte, momento). Poi, a ogni aggiornamento, per ogni file non ancora 🟢:

1. cerca lo sha256 in `arrivi` del **suo** indice (la riga più recente):
   `archiviato` o `copia_aggiunta` → 🟢 (percorso in `arrivi.percorso`, scheda in `doc_id` nell'indice di `doc_area`);
   `da_confermare` → 🟡; `duplicato` → ⚪ (l'originale è `doc_id` in `doc_area`); `in_coda` o `errore` → 🔵
   (con `errore` mostra `messaggio`: il server riproverà); dal formato 2 `altri_file` e `riservato` → 🔵 «al sicuro,
   fuori dall'archivio» (il file è sul NAS in `arrivi.percorso`, ma non ha scheda: con `riservato` l'app non mostra
   altro che il nome), `eliminato` → ⚫;
2. altrimenti lo cerca in `file.sha256` degli indici di Famiglia e suo: documento `archiviato` → 🟢,
   `da_confermare` → 🟡, `eliminato` → ⚫ (il file era arrivato per un'altra strada);
3. altrimenti guarda `<persona>/In arrivo/` sul NAS (sottocartelle comprese) cercando un file con **lo stesso nome e la
   stessa dimensione**; se c'è, lo legge e ne calcola lo sha256: se è uguale → 🔵. (I documenti sono piccoli: leggere
   il file per esserne certi costa poco, e da 🔵 in poi il telefono permette di cancellare la sua copia e l'originale
   nei Download, quindi deve essere sicuro.) Se l'app di sincronizzazione ha cambiato il nome per un conflitto, il
   passo 3 non lo trova: lo troverà il passo 1 appena il server l'ha visto;
4. altrimenti 🔴.

Gli stati **non tornano indietro**: un file visto 🔵 non torna 🔴 (fra il momento in cui il server lo toglie da
`In arrivo` e la pubblicazione dell'indice non lo si trova da nessuna parte per qualche secondo). Lo stato del server
(`server.json`) serve a spiegare un 🔵 che dura: "il PC di casa è spento dalle 18:20".

Il client desktop fa lo stesso per i file trascinati (P2): calcola lo sha256 **prima** di copiare, copia, ricalcola
lo sha256 della copia sul NAS e solo allora manda l'originale nel Cestino di Windows (REQUISITI §3.5).

Nella ricerca ogni documento mostra il suo `documenti.stato` (🟢, 🟡, e ⚫ solo nel cestino dell'app).

---

## 6. Come i client ricevono l'indice

### 6.1 Copia locale

Telefono e client lavorano sempre su una **copia locale** degli indici (Famiglia + la propria area): la ricerca è
immediata e funziona anche senza NAS, sull'ultima copia (REQUISITI §3.3). Dove:
telefono `filesDir/indici/<area>/indice.sqlite`; client desktop
`%LOCALAPPDATA%\DocumentCraftRevolution\indici-client\<area>.sqlite`. Accanto, l'ultima `revisione` scaricata.

### 6.2 Il manifest `indice.json`

```json
{
  "formato": 1,
  "area": "Famiglia",
  "revisione": 42,
  "schema": 2,
  "leggibile_da": 1,
  "file": "indice-000042.sqlite",
  "byte": 258048,
  "sha256": "9f2c…",
  "generato": "2026-06-18T09:05:20Z",
  "documenti": 1,
  "server_versione": "0.4.0",
  "delta": [
    {"da": 41, "a": 42, "file": "delta/delta-000042.sqlite", "byte": 241664, "sha256": "41aa…"}
  ]
}
```

`revisione` è un intero per area che cresce di 1 a ogni pubblicazione (lo stesso valore è in `meta.revisione`
dentro il file). `documenti` conta i documenti non eliminati.

### 6.3 Pubblicazione (server)

1. Alla fine di ogni lotto (e al massimo ogni 60 secondi durante un lavoro lungo), nella stessa transazione che chiude
   il lotto, il server fa `revisione + 1` nell'originale.
2. `VACUUM INTO` in un file temporaneo locale (copia compatta e coerente anche con il WAL attivo), poi calcola byte e
   sha256.
3. Lo copia su `_DCR/<area>/.indice-000043.sqlite.tmp` e lo rinomina in `indice-000043.sqlite`. Il nome con la
   revisione non esiste prima: il file pubblicato **non si riscrive mai**.
4. Se conviene, prepara il delta (§6.4) allo stesso modo in `delta/`.
5. Riscrive `indice.json` in modo atomico (`.indice.json.tmp` → `indice.json`). Se Windows rifiuta la
   sostituzione perché un client lo sta leggendo, riprova dopo qualche secondo.
6. Cancella le revisioni più vecchie delle **ultime 3** e pubblicate da più di **15 minuti** (tutte e due le
   condizioni), e i delta oltre gli ultimi 30. Dopo un `elimina_definitivo` cancella subito **tutte** le revisioni
   tranne quella appena pubblicata (un client che stava scaricando una revisione vecchia rilegge il manifest). Prima
   della pubblicazione l'originale sul PC è già pulito: `PRAGMA secure_delete`, FTS compattate (`optimize`) e WAL
   svuotato. Sul NAS un file cancellato via SMB passa dal `#recycle` (D11); le istantanee del NAS non si toccano.
7. Aggiorna `stato.json`.

### 6.4 I delta (aggiornamenti incrementali, facoltativi)

Un delta `delta-000043.sqlite` porta un indice dalla revisione 42 alla 43. È un database **con lo stesso schema**
(`meta.tipo_file = 'delta'`, `meta.delta_da = 42`, `meta.revisione = 43`) che contiene solo le righe nuove o cambiate,
più `delta_eliminati` con le righe da togliere. Regola del server: un "genitore" cambiato porta con sé **tutti** i suoi
figli — documento → tutti i suoi `file`, `testi`, `codici`; entità → tutti i suoi `indizi`; proposta → tutti i suoi
`proposte_documenti`. Il server pubblica un delta solo se è meno della metà dell'indice intero (un indice vuoto pesa
già circa 240 KB: con pochi documenti si scarica sempre l'indice intero). Un client può ignorare i delta e scaricare
sempre il file intero: è corretto, solo più lento.

Applicazione (client), provata nella verifica: su una **copia di lavoro** della copia locale,

```sql
ATTACH 'delta-000043.sqlite' AS d;
-- controllo: d.meta.delta_da = main.meta.revisione e d.meta.formato = main.meta.formato, altrimenti indice intero
PRAGMA foreign_keys = OFF;            -- fuori dalla transazione: i REPLACE non devono cancellare a cascata
BEGIN;
-- 1. figli dei genitori presenti nel delta
DELETE FROM main.testi  WHERE file_id IN (SELECT id FROM main.file WHERE doc_id IN (SELECT id FROM d.documenti));
DELETE FROM main.file   WHERE doc_id IN (SELECT id FROM d.documenti);
DELETE FROM main.codici WHERE doc_id IN (SELECT id FROM d.documenti);
DELETE FROM main.indizi WHERE entita_id IN (SELECT id FROM d.entita);
DELETE FROM main.proposte_documenti WHERE proposta_id IN (SELECT id FROM d.proposte);
DELETE FROM main.documenti WHERE id IN (SELECT id FROM d.documenti);
-- 2. righe nuove o cambiate, in quest'ordine
INSERT OR REPLACE INTO main.<T> SELECT * FROM d.<T>;
--    per T = entita, indizi, serie, pratiche, documenti, codici, file, testi, proposte, proposte_documenti,
--            arrivi, promemoria, richieste, operazioni
-- 3. righe eliminate: per ogni (tabella, chiave) di d.delta_eliminati
--    documenti → prima testi, file, codici del documento; entita → prima i suoi indizi;
--    proposte → prima i suoi proposte_documenti; poi DELETE FROM main.<tabella> WHERE <id o uid> = chiave
--    (la chiave è uid per promemoria e richieste, id per le altre)
-- 4. meta
INSERT OR REPLACE INTO main.meta SELECT * FROM d.meta
 WHERE chiave IN ('revisione', 'generato', 'server_versione', 'ultimo_id');
-- controllo: PRAGMA foreign_key_check deve essere vuoto, altrimenti ROLLBACK e indice intero
COMMIT;
PRAGMA foreign_keys = ON;
DETACH d;
```

I trigger di `main` aggiornano da soli `fts_scheda` e `fts_testo`. Dopo l'ultimo delta la copia di lavoro sostituisce
la copia locale (rinomina). È l'unico punto in cui un client usa `SELECT *`: è sicuro perché i due file hanno lo
stesso `formato`.

### 6.5 Lettura (client)

1. Legge `indice.json` (il telefono, come VCS, prima confronta data di modifica e dimensione con quelle della volta
   prima, e se non sono cambiate non lo scarica). Se manca o non si legge: tiene la copia locale e riprova dopo.
2. Se `leggibile_da` è più alto della versione che l'app conosce: tiene la copia locale e chiede di aggiornare l'app.
3. Se `revisione` è uguale alla sua: niente da fare.
4. Se ha la revisione `r` e il manifest elenca tutti i delta da `r+1` alla nuova: li scarica, controlla byte e
   sha256 e li applica in ordine (§6.4). Se uno manca o fallisce: passo 5.
5. Altrimenti scarica `file` in un temporaneo locale, controlla byte e sha256 del manifest, lo apre e controlla
   `meta.revisione` e `PRAGMA quick_check`, poi lo rinomina sulla copia locale (chiudendo prima le connessioni).
6. Se il file indicato dal manifest non c'è più (il server ha pubblicato due volte nel frattempo), rilegge
   `indice.json` una volta; poi riprova al giro dopo.

Quando: all'apertura dell'app, con il gesto "tira giù per aggiornare", ogni 5 minuti mentre l'app è aperta e dopo
aver mandato una richiesta (telefono); ogni minuto (client desktop: legge solo `indice.json`).

### 6.6 E se il server scrive mentre il telefono legge?

Non succede niente di male: i file `indice-NNNNNN.sqlite` e i delta non cambiano mai dopo la pubblicazione, i
temporanei sono nascosti, `indice.json` si sostituisce in un colpo solo e le revisioni vecchie restano almeno
15 minuti. Il caso peggiore è che il telefono scarichi la revisione 42 mentre esce la 43: la vedrà al giro dopo.
Nessuno apre mai un SQLite direttamente sul NAS.

---

## 7. Impronte semantiche (fase 7, posto riservato)

Il modello **non si sceglie ora** (R7). Si fissano il posto e la forma del file, copiati da `visivo.bin` di PCA.

```
_DCR\<area>\impronte\
  manifest.json
  <modello>-r000042.bin        impronte allineate alla revisione 42 dell'indice (immutabile, si tengono le ultime 2)
_DCR\modelli\<modello>\        la parte "domanda" del modello per telefono e client (ONNX + tokenizer), una sola copia
  model.json
```

`<modello>.bin`, tutto little-endian:

| Pezzo | Tipo | Contenuto |
|---|---|---|
| intestazione (20 byte) | `4s I I I I` | `DCRE`, formato (= 1), `dim`, `n` (quante impronte), tipo (1 = float16) |
| documenti | `int32 × n` | `doc_id` di ogni impronta |
| pezzi | `int32 × n` | 0 = scheda (tipo, entità, serie, emittente, riassunto, parole chiave); 1, 2, … = pezzi del testo in ordine |
| vettori | `float16 × n × dim` | normalizzati (lunghezza 1): la somiglianza è il prodotto scalare |

Un documento può avere più impronte (la scheda e i pezzi di un testo lungo); nella ricerca vale la migliore. Le
impronte di documenti che non sono nell'indice (eliminati) si ignorano.

`manifest.json`:

```json
{"formato": 1, "area": "Famiglia", "modello": "<id>", "hf": "<repo del modello>", "licenza": "…",
 "dim": 384, "tipo": "float16", "normalizzate": true,
 "prefisso_domanda": "query: ", "prefisso_documento": "passage: ",
 "pezzo_caratteri": 1500, "pezzo_sovrapposizione": 200,
 "revisione_indice": 42, "file": "<modello>-r000042.bin", "n": 1, "byte": 796, "sha256": "…",
 "telefono": {"cartella": "modelli/<modello>", "bit": 8}, "aggiornato_il": "…"}
```

(`dim`, prefissi e lunghezza dei pezzi sono **esempi**: li decide il modello scelto in fase 7.) Cambiare modello
significa rifare tutte le impronte: il client lo capisce da `modello` diverso e scarica tutto. Le impronte non
entrano nell'indice SQLite, così l'indice resta piccolo e chi non usa la ricerca per significato non le scarica.

---

## 8. Esempio completo: la bolletta luce di Casa Lago

Dati finti, presi dal set di prova (`<prova>\finti\`, file `download/Bolletta_Elettra_2026-06.pdf`, entità
segnaposto `casa_b` = Casa Lago). È la **prima** bolletta di Casa Lago: Casa Lago è nota solo per nome, senza
indizi, quindi DCR chiede conferma una volta. Gli id seguono il contatore unico del server.

**Prima.** Nell'indice di Famiglia c'è l'entità nota solo per nome; in quello di Marco il titolare:

| indice | entita.id | nome | genere | area | stato | titolare | indizi |
|---|---|---|---|---|---|---|---|
| Famiglia | 3 | Casa Lago | casa | Famiglia | nota | 0 | nessuno |
| Marco | 1 | Marco Bianchi | persona | Marco | confermata | 1 | id 2: codice_fiscale BNCMRC80A01Z999K, forte |

**1 · 17/06, sera — Marco manda il PDF dal telefono.** Dal browser, Condividi → *Invia a DCR*. L'app copia il file
nella sua cartella sincronizzata, calcola lo sha256 `dc5ab7cb8b6a4b24e2c976083cdc840769c2eaf01dbee6a54f96f591c1075cbb`
(60.756 byte) e lo mostra 🔴. Scrive in `_DCR\Marco\richieste\` una richiesta con
`{"azione":"annuncia_invio","sha256":"dc5ab7…","nome":"Bolletta_Elettra_2026-06.pdf","byte":60756,"origine":"telefono","dispositivo":"Pixel 11 Pro"}`.

**2 · 18/06 07:40 — arriva sul NAS.** L'app di sincronizzazione carica il file in
`Marco\In arrivo\Bolletta_Elettra_2026-06.pdf`. Il telefono trova lì un file con lo stesso nome e la stessa dimensione,
lo legge, lo sha256 coincide → 🔵 *al sicuro*. (Se il PC fosse spento resterebbe 🔵 fino all'accensione.)

**3 · 07:41 — il server lo vede.** Dopo 60 secondi senza cambiamenti il file è completo: sha256, nessun duplicato
negli indici di Marco e Famiglia. Nell'indice di **Marco**:

| arrivi.id | sha256 | nome_originale | mittente | origine | dispositivo | esito |
|---|---|---|---|---|---|---|
| 8811 | dc5ab7… | Bolletta_Elettra_2026-06.pdf | Marco | telefono | Pixel 11 Pro | in_coda |

**4 · 07:43 — lettura e classificazione.** PDF digitale: testo estratto senza OCR (2 pagine). L'IA compila la scheda:
Bolletta luce, Elettra Energia S.p.A., emessa il 15/06/2026, periodo 01/04–31/05/2026, scadenza 06/07/2026,
27,50 €, n. 2026/0612345; indizi: POD `IT999E00220002` (forte), indirizzo di fornitura `Via del Faro 3, 99002 Città
Beta (XB)` (forte), comune (debole). Il POD non è in nessun registro → indizio nuovo. Il comune corrisponde al nome
noto "Casa Lago" (nella realtà l'indirizzo sarà nel comune di Lago) → l'IA propone quel nome. Confidenza complessiva 0,71
(entità 0,55): **Da confermare**, nell'area di Marco (D3), con il nome originale. (È l'esito che `atteso.json` del set
di prova chiede per questo file, dove Casa Lago si chiama ancora "Casa B".)

Nell'indice di **Marco**:

- `documenti` 8812: `area` Marco, `stato` da_confermare, `mittente` Marco, `tipo` Bolletta luce, `entita` NULL,
  `serie` Bollette luce, `emittente` Elettra Energia S.p.A., `emittente_breve` Elettra Energia, `data_documento`
  2026-06-15, `periodo_da` 2026-04-01, `periodo_a` 2026-05-31, `scadenza` 2026-07-06, `importo_cent` 2750,
  `numero` 2026/0612345, `riassunto` "Bolletta luce Elettra Energia di aprile-maggio 2026 per la fornitura di Via del
  Faro 3: 58 kWh, 27,50 € da pagare entro il 6 luglio 2026.", `parole_chiave`
  `["bolletta","luce","energia elettrica","Elettra Energia","Via del Faro","58 kWh"]`, `classificato_da` ia,
  `confidenza` 0.71, `confidenze` `{"tipo":0.99,"emittente":0.98,"data_documento":0.97,"importo":0.97,"entita":0.55,"area":0.6}`;
- `codici`: (8812, pod, IT999E00220002), (8812, indirizzo, Via del Faro 3…), (8812, n_fattura, 2026/0612345);
- `file` 8813: principale, `percorso` `Marco/Da confermare/Bolletta_Elettra_2026-06.pdf`,
  `nome_originale` Bolletta_Elettra_2026-06.pdf, pdf, 60756 byte, sha256 dc5ab7…, 2 pagine, digitale, testo,
  anteprima 1, Marco, telefono, Pixel 11 Pro, `percorso_arrivo` `Marco/In arrivo/Bolletta_Elettra_2026-06.pdf`;
- `testi` 8813: il testo, con `\f` fra le due pagine;
- `proposte` 8814: `nuova_entita`, in_attesa, per Marco, domanda "Nuova casa: Via del Faro 3, Città Beta, POD
  IT999E00220002, 1 bolletta → è Casa Lago?", `dati`
  `{"genere":"casa","nome":"Casa Lago","entita_id":3,"area":"Famiglia","indizi":[{"genere":"pod","valore":"IT999E00220002","forza":"forte"},{"genere":"indirizzo","valore":"Via del Faro 3, 99002 Città Beta (XB)","forza":"forte"},{"genere":"comune","valore":"Città Beta","forza":"debole"}],"serie":"Bollette luce","tipo":"Bolletta luce","periodica":true,"percorso":"Famiglia/Archivio/Casa Lago/Bollette luce/2026/2026-06-15 Bolletta luce Elettra Energia - Casa Lago.pdf"}`;
  `proposte_documenti` (8814, 8812);
- `arrivi` 8811: `esito` da_confermare, `doc_id` 8812, `doc_area` Marco, `file_id` 8813, `percorso`
  `Marco/Da confermare/Bolletta_Elettra_2026-06.pdf`;
- `operazioni` 8815: server, `da_confermare`, da `Marco/In arrivo/Bolletta_Elettra_2026-06.pdf` a
  `Marco/Da confermare/Bolletta_Elettra_2026-06.pdf`, annullabile.

Pubblicazione: indice di Marco revisione 118. Già cercabile da Marco (`bolletta luce elettra` lo trova).

**5 · Il telefono** scarica la revisione 118: il file diventa 🟡, e in *Da confermare* compare la domanda della
proposta 8814 con i pulsanti *Sì*, *Cambia nome*, *No*.

**6 · 09:01 — Marco tocca "Sì".** Il telefono scrive `_DCR\Marco\richieste\1781773300000-6f1c2d1e.json`:

```json
{"formato": 1, "uid": "6f1c2d1e-4b7a-4c55-9a43-0f4f1f9b2a10", "utente": "Marco", "dispositivo": "Pixel 11 Pro",
 "app": "DCR Android 0.4.0", "creata_il": "2026-06-18T09:01:40Z", "revisioni_viste": {"Famiglia": 41, "Marco": 118},
 "azioni": [{"uid": "0b9e4c3a-5d2f-4e8a-b1c7-3f6a9d2e8b41", "azione": "conferma_proposta",
             "proposta_id": 8814, "modifiche": {}}]}
```

e la segna "in attesa".

**7 · 09:05 — il server applica la conferma.**

- Registro di **Famiglia**: entità 3 → `confermata` (`confermata_da` Marco); `indizi` 8820 (pod, `IT999E00220002`,
  forte), 8821 (indirizzo, `valore_norm` `via del faro 3|99002`, forte), 8822 (comune, `citta beta`, debole), tutti
  `confermato`, `fonte_doc_id` 8812; `serie` 8823 (Famiglia, entità 3, Bollette luce, Bolletta luce, periodica,
  fornitori `["Elettra Energia S.p.A."]`).
- Il file va da `Marco\Da confermare\Bolletta_Elettra_2026-06.pdf` a
  `Famiglia\Archivio\Casa Lago\Bollette luce\2026\2026-06-15 Bolletta luce Elettra Energia - Casa Lago.pdf`
  (cartelle create se mancano; è qui che viene rinominato), l'anteprima da `_DCR\Marco\anteprime\8\` a `_DCR\Famiglia\anteprime\8\`.
- Il documento 8812 **lascia l'indice di Marco ed entra in quello di Famiglia con lo stesso id**, insieme ai suoi
  `file`, `codici`, `testi`.
- Indice di **Marco**: proposta 8814 → `confermata`, `risposta` `{"nome":"Casa Lago"}`, `richiesta_uid`;
  `arrivi` 8811 → `esito` archiviato, `doc_area` Famiglia, `percorso` finale; `richieste`
  (6f1c2d1e…, applicata, esiti `[{"uid":"0b9e4c3a…","stato":"applicata","messaggio":""}]`).
- Indice di **Famiglia**: `operazioni` 8824 (Marco, archivia, da Da confermare all'Archivio, `richiesta_uid`
  6f1c2d1e…, annullabile).
- Pubblicazione: Famiglia revisione 42, Marco revisione 119; poi la richiesta va in `fatte\`.

**8 · La scheda finale** (indice di Famiglia, `documenti` 8812):

| Colonna | Valore |
|---|---|
| id / area / stato / mittente | 8812 / Famiglia / archiviato / Marco |
| tipo / entita_id / entita / tema | Bolletta luce / 3 / Casa Lago / NULL |
| serie_id / serie | 8823 / Bollette luce |
| emittente / emittente_breve | Elettra Energia S.p.A. / Elettra Energia |
| data_documento / data_incerta | 2026-06-15 / 0 |
| periodo_da / periodo_a / scadenza | 2026-04-01 / 2026-05-31 / 2026-07-06 |
| importo_cent / valuta / numero | 2750 / EUR / 2026/0612345 |
| riassunto / parole_chiave | come al passo 4 |
| pratica_id | NULL |
| classificato_da / confidenza / modello | utente / 0.71 / (il modello della fase 2) |
| arrivato_il / classificato_il / archiviato_il / aggiornato_il | 2026-06-18T07:41:02Z / 2026-06-18T07:43:30Z / 2026-06-18T09:05:12Z / 2026-06-18T09:05:12Z |
| file 8813 | principale, `Famiglia/Archivio/Casa Lago/Bollette luce/2026/2026-06-15 Bolletta luce Elettra Energia - Casa Lago.pdf`, originale `Bolletta_Elettra_2026-06.pdf`, sha256 dc5ab7…, telefono, Pixel 11 Pro |
| codici | pod IT999E00220002; indirizzo Via del Faro 3, 99002 Città Beta (XB); n_fattura 2026/0612345 |

**9 · Il telefono** scarica Famiglia 42 e Marco 119: la richiesta è chiusa, il file è 🟢 (passo 1 di §5.1: `arrivi`
→ archiviato) e compare nel cestino dell'app, dove un tocco cancella la copia sincronizzata e il PDF nei Download.
Se Marco vuole un promemoria per la scadenza manda `promemoria_salva` con
`{"uid":"…","doc_id":8812,"doc_area":"Famiglia","quando":"2026-07-04T07:00:00Z","testo":"Pagare la bolletta luce di Casa Lago (27,50 €)","stato":"attivo","origine":"proposta"}`:
il promemoria sta nell'indice di **Famiglia** (`utente` Marco), quindi lo vedono e lo ricevono sia Marco sia Giulia.

**10 · Si ritrova** cercando (tutte provate): `bolletta luce lago`, `IT999E00220002`, `elettr*`, `citta beta`
(senza accento), `"27,50"`, `Bolletta_Elettra_2026` (il nome originale), `contatore` (solo nel testo, pagina 2),
`lago AND 2026`; con i filtri "scadenza a luglio 2026, importo sotto 50 €".

**11 · La bolletta dopo** (ottobre): il POD `IT999E00220002` è un indizio forte confermato di Casa Lago → archiviata
subito in `…\Casa Lago\Bollette luce\2026\`, senza domande; il telefono passa da 🔵 a 🟢.

---

## 9. Domande per l'utente — ✅ tutte risolte il 7/12/2026

Le sei domande lasciate aperte da questo task sono **risolte**: le risposte sono registrate in REQUISITI §5 come
**D11**, con la correzione **D13** sullo spostamento dei documenti di Famiglia, e sono già applicate nelle sezioni sopra.

1. ✅ (D11) **Promemoria su un documento di Famiglia**: li vedono **tutti e due**. Stanno nell'indice di Famiglia e arrivano
   sui telefoni di tutti e due; quelli su documenti privati o senza documento restano di chi li crea.
2. ✅ (D11) **Documenti eliminati**: il **cestino è attivo** sulla cartella condivisa `Documenti`, quindi "elimina" manda il
   file nel cestino del NAS. La scheda resta 30 giorni per il ripristino (valore proposto, non discusso): conviene che
   il cestino del NAS non si svuoti prima di 30 giorni.
3. ✅ (D11, corretta da D13) **Chi gestisce cosa**: per ora le aree private le gestisce solo il proprietario; i
   documenti di **Famiglia** li gestiscono **tutti e due** (correggere, eliminare, promemoria), ma **spostarli nella
   propria area privata lo può solo chi li ha mandati** (D13).
4. ✅ (D11) **In Famiglia si vede chi ha mandato un documento** (`mittente`, nome originale, dispositivo): **sì**.
5. ✅ (D11) **"Il nome originale si può ripristinare" (D6)**: **sì**, vuol dire rinominare davvero il file nell'archivio
   (azione `ripristina_nome_originale`, colonna `file.nome_scelto`).
6. ✅ (D11) **Duplicati (D7)**: per ora **niente** file di testo accanto al doppione: il rimando all'originale lo dà l'app (⚪).

Da decidere più avanti, non dall'utente ora: nome della cartella sincronizzata sul telefono e comportamento di
Synology Drive con i file nascosti (fase 4), FTS5 nel SQLite incluso nell'app Android (fase 4), dove stanno le
pratiche nell'archivio (fase 8, D4), il modello delle impronte (fase 7), cosa fa il server se qualcuno sposta a mano
un file nell'Archivio (fase 1: un controllo periodico che confronta percorsi e sha256 e aggiorna l'indice).

---

## Verifica (7/12/2026)

Con Python 3.13.5 (SQLite 3.49.1) uno script di prova (fuori dal repository) ha: creato i due indici di Famiglia e
Marco da `schema.sql` (FTS5 compresa, `user_version` 1) e importato `registro-iniziale.json` del set di prova con le
regole del §3.4; seguito l'esempio del §8 passo per passo con gli stessi id e
valori; trovato il documento con le 8 ricerche del passo 10 e con i filtri; controllato che correzioni ed
eliminazioni aggiornino `fts_scheda` (trigger) e che i controlli di integrità FTS5 passino; che i vincoli rifiutino
un secondo file principale, uno sha256 doppio e un indizio forte doppio; pubblicato con `VACUUM INTO` e riaperto la
copia; costruito e applicato un delta 42 → 43 (importo corretto, entità rinominata con i suoi indizi, documento
eliminato tolto) con la procedura del §6.4, `foreign_key_check` vuoto.
Non verificato: Kotlin e il SQLite incluso nell'app Android, le scritture vere su SMB e i permessi del NAS.
