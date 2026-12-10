-- DocumentCraftRevolution — schema dell'indice di un'area (formato 2).
-- Contratto tra server, client desktop e app Android: spiegato in docs/formato-indice.md.
-- Uno stesso file per tutte le aree (l'area comune e una per persona): ogni area ha il suo database con questo schema.
--
-- Regole valide per tutto il file:
--   * id INTEGER: assegnati SOLO dal server, unici fra tutte le aree, mai riutilizzati (un documento che cambia
--     area tiene il suo id). I client non inventano mai id interi: per ciò che creano usano un uid (UUID v4).
--   * momenti (…_il, creato, aggiornato…): testo ISO 8601 in UTC con la Z, al secondo: '2026-06-18T07:42:10Z'.
--   * date del documento (data_documento, scadenza…): testo 'AAAA-MM-GG', senza ora.
--   * importi: interi in centesimi (2750 = 27,50 €), negativi per rimborsi e crediti.
--   * percorsi: relativi alla radice della cartella condivisa dei documenti (es. \\NAS-CASA\Documenti), separatore '/',
--     senza '/' iniziale: 'Famiglia/Archivio/Casa B/Bollette luce/2026/2026-06-15 Bolletta luce … .pdf'.
--   * impronte: sha256 del contenuto del file, 64 caratteri esadecimali minuscoli.
--   * aree: i nomi scelti nella configurazione guidata (impostazioni locali), es. 'Famiglia' (l'area comune),
--     'Marco', 'Giulia'. Persone (mittenti, utenti): le aree private, es. 'Marco', 'Giulia'. Lo schema non li fissa.
--   * JSON: testo JSON valido (oggetti o array), mai NULL dove il default è '{}' o '[]'.
-- Chi legge usa sempre colonne con il nome (mai SELECT * nel codice dell'app, tranne l'applicazione dei delta).
-- Ogni connessione esegue PRAGMA foreign_keys = ON.

PRAGMA user_version = 2;          -- versione dello schema (vedi meta.leggibile_da)

-- ------------------------------------------------------------------ meta

CREATE TABLE meta (
    chiave TEXT PRIMARY KEY,
    valore TEXT NOT NULL
) WITHOUT ROWID;
-- chiavi: formato ('2', = user_version), leggibile_da ('1': il più vecchio lettore che capisce questo file),
-- area, revisione (intero crescente per area), generato (momento), server_versione (es. '0.4.0'),
-- ultimo_id (il più alto id assegnato dal server in qualunque tabella e area al momento della pubblicazione),
-- tipo_file ('indice' o 'delta'), delta_da (solo nei delta: revisione di partenza).

-- ------------------------------------------------------------------ registro delle entità

CREATE TABLE entita (
    id            INTEGER PRIMARY KEY,
    nome          TEXT NOT NULL,                 -- scelto/confermato dall'utente: 'Casa B'
    genere        TEXT NOT NULL CHECK (genere IN ('casa','auto','persona','conto','altro')),
    area          TEXT NOT NULL,
    stato         TEXT NOT NULL DEFAULT 'confermata'
                  CHECK (stato IN ('nota','confermata','dismessa')),
                  -- nota = nome noto in partenza senza indizi (es. Casa A, Casa B); dismessa = casa venduta…
    titolare      INTEGER NOT NULL DEFAULT 0 CHECK (titolare IN (0,1)),
                  -- 1 = la persona a cui appartiene l'area (genere 'persona'): serve a decidere l'area,
                  -- non diventa una cartella (i suoi documenti vanno sotto i temi, D4)
    creata_il     TEXT NOT NULL,
    confermata_il TEXT,
    confermata_da TEXT,
    note          TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX entita_nome ON entita(area, nome COLLATE NOCASE);

CREATE TABLE indizi (
    id          INTEGER PRIMARY KEY,
    entita_id   INTEGER NOT NULL REFERENCES entita(id) ON DELETE CASCADE,
    genere      TEXT NOT NULL,   -- pod, pdr, utenza_acqua, utenza_tari, indirizzo, targa, telaio, codice_fiscale,
                                 -- iban4, carta4, comune, intestatario, amministratore, modello, compagnia, polizza,
                                 -- nome_cognome, data_nascita, tessera_sanitaria, banca (elenco aperto)
    valore      TEXT NOT NULL,   -- come letto: 'Via del Faro 3, 99002 Città Beta (XB)'
    valore_norm TEXT NOT NULL,   -- normalizzato per il confronto (vedi docs §3.2)
    forza       TEXT NOT NULL CHECK (forza IN ('forte','debole')),
    stato       TEXT NOT NULL DEFAULT 'confermato' CHECK (stato IN ('confermato','proposto','scartato')),
    fonte_doc_id INTEGER,        -- il documento da cui è stato imparato (può essere in un'altra area)
    aggiunto_il TEXT NOT NULL
);
CREATE INDEX indizi_entita ON indizi(entita_id);
CREATE INDEX indizi_valore ON indizi(genere, valore_norm);
-- un indizio forte confermato identifica una sola entità
CREATE UNIQUE INDEX indizi_forti ON indizi(genere, valore_norm) WHERE forza = 'forte' AND stato = 'confermato';

CREATE TABLE serie (
    id          INTEGER PRIMARY KEY,
    area        TEXT NOT NULL,
    entita_id   INTEGER REFERENCES entita(id),   -- NULL se la serie è sotto un tema
    tema        TEXT,                            -- 'Tasse', 'Salute'… NULL se la serie è sotto un'entità
    nome        TEXT NOT NULL,                   -- nome della cartella, plurale: 'Bollette luce'
    tipo        TEXT,                            -- tipo dei documenti della serie: 'Bolletta luce'
    periodica   INTEGER NOT NULL DEFAULT 0 CHECK (periodica IN (0,1)),   -- 1 = sottocartella per anno
    fornitori   TEXT NOT NULL DEFAULT '[]',      -- JSON: emittenti visti, ['Elettra Energia S.p.A.']
    creata_il   TEXT NOT NULL,
    CHECK ((entita_id IS NULL) <> (tema IS NULL))
);
CREATE UNIQUE INDEX serie_cartella ON serie(area, IFNULL(entita_id, 0), IFNULL(tema, ''), nome COLLATE NOCASE);

-- ------------------------------------------------------------------ pratiche (R6, predisposte: si usano dalla fase 8)

CREATE TABLE pratiche (
    id          INTEGER PRIMARY KEY,
    area        TEXT NOT NULL,
    nome        TEXT NOT NULL,
    origine     TEXT NOT NULL CHECK (origine IN ('cartella','utente','unione','estrazione')),
    cartella_arrivo TEXT,        -- percorso della cartella arrivata in In arrivo, se nata da una cartella
    percorso    TEXT,            -- dove sta nell'archivio (deciso in fase 8), NULL finché non è decisa
    creata_il   TEXT NOT NULL,
    note        TEXT NOT NULL DEFAULT ''
);

-- ------------------------------------------------------------------ documenti (la scheda)

CREATE TABLE documenti (
    id              INTEGER PRIMARY KEY,
    area            TEXT NOT NULL,
    stato           TEXT NOT NULL CHECK (stato IN ('archiviato','da_confermare','eliminato')),
    mittente        TEXT NOT NULL,   -- chi l'ha mandato (il primo file)
    -- classificazione
    tipo            TEXT,            -- 'Bolletta luce'; NULL se non riconosciuto
    entita_id       INTEGER,         -- entità della stessa area del documento (o di Famiglia); niente FK: vedi docs
    entita          TEXT,            -- nome dell'entità copiato qui (si legge anche senza il registro)
    tema            TEXT,            -- 'Tasse'… quando non c'è entità
    serie_id        INTEGER,
    serie           TEXT,            -- 'Bollette luce'
    emittente       TEXT,            -- 'Elettra Energia S.p.A.'
    emittente_breve TEXT,            -- come compare nel nome del file: 'Elettra Energia'
    data_documento  TEXT,            -- emissione, 'AAAA-MM-GG'
    data_incerta    INTEGER NOT NULL DEFAULT 0 CHECK (data_incerta IN (0,1)),  -- 1 = data non letta nel testo: dai metadati '(data？)', dal file '(data file)', di arrivo '(data？)' (confidenze.data_da, D12)
    periodo_da      TEXT,
    periodo_a       TEXT,
    scadenza        TEXT,
    importo_cent    INTEGER,
    valuta          TEXT NOT NULL DEFAULT 'EUR',
    numero          TEXT,            -- numero del documento (fattura, protocollo…)
    riassunto       TEXT NOT NULL DEFAULT '',
    parole_chiave   TEXT NOT NULL DEFAULT '[]',   -- JSON array di stringhe
    lingua          TEXT NOT NULL DEFAULT 'it',
    pratica_id      INTEGER REFERENCES pratiche(id) ON DELETE SET NULL,
    ordine_pratica  INTEGER,
    -- come è stato classificato
    classificato_da TEXT NOT NULL CHECK (classificato_da IN ('regole','ia','utente')),
    confidenza      REAL CHECK (confidenza BETWEEN 0 AND 1),     -- complessiva; NULL se classificato_da = 'utente'
    confidenze      TEXT NOT NULL DEFAULT '{}',   -- JSON per campo: {"tipo":0.98,"entita":0.62,"area":0.55}
    modello         TEXT,                         -- modello o versione delle regole che ha classificato
    -- tempi
    arrivato_il     TEXT NOT NULL,   -- arrivo in In arrivo del primo file
    classificato_il TEXT NOT NULL,
    archiviato_il   TEXT,            -- NULL finché è in Da confermare
    aggiornato_il   TEXT NOT NULL,   -- ultima modifica della scheda o dei suoi file
    eliminato_il    TEXT,
    CHECK (stato <> 'archiviato' OR (archiviato_il IS NOT NULL AND (entita IS NOT NULL OR tema IS NOT NULL))),
    CHECK (entita IS NULL OR tema IS NULL)
);
CREATE INDEX documenti_stato    ON documenti(stato, area);
CREATE INDEX documenti_data     ON documenti(data_documento);
CREATE INDEX documenti_scadenza ON documenti(scadenza) WHERE scadenza IS NOT NULL;
CREATE INDEX documenti_entita   ON documenti(entita_id);
CREATE INDEX documenti_serie    ON documenti(serie_id);
CREATE INDEX documenti_tipo     ON documenti(tipo);
CREATE INDEX documenti_pratica  ON documenti(pratica_id) WHERE pratica_id IS NOT NULL;

-- codici letti nel documento (POD, PDR, targa, codice fiscale, IBAN ultime 4, codice cliente…)
CREATE TABLE codici (
    doc_id  INTEGER NOT NULL REFERENCES documenti(id) ON DELETE CASCADE,
    genere  TEXT NOT NULL,          -- stessi nomi di indizi.genere, più codice_cliente, n_fattura…
    valore  TEXT NOT NULL,
    PRIMARY KEY (doc_id, genere, valore)
) WITHOUT ROWID;
CREATE INDEX codici_valore ON codici(genere, valore);

-- i file di un documento: uno principale, eventuali copie (quasi-duplicati, D8)
CREATE TABLE file (
    id              INTEGER PRIMARY KEY,
    doc_id          INTEGER NOT NULL REFERENCES documenti(id) ON DELETE CASCADE,
    ruolo           TEXT NOT NULL CHECK (ruolo IN ('principale','copia')),
    percorso        TEXT NOT NULL,      -- dove sta adesso (Archivio o Da confermare)
    nome_originale  TEXT NOT NULL,      -- com'era arrivato: 'Bolletta_Elettra_2026-06.pdf' (D6)
    estensione      TEXT NOT NULL,      -- minuscola senza punto: 'pdf'
    mime            TEXT NOT NULL,
    byte            INTEGER NOT NULL,
    sha256          TEXT NOT NULL CHECK (length(sha256) = 64),
    pagine          INTEGER,
    digitale        INTEGER NOT NULL CHECK (digitale IN (0,1)),   -- 1 = PDF/Office con testo, 0 = scansione o foto
    testo_da        TEXT NOT NULL CHECK (testo_da IN ('testo','ocr','nessuno')),
    anteprima       INTEGER NOT NULL DEFAULT 0 CHECK (anteprima IN (0,1)),   -- 1 = c'è anteprime/<…>/<id>.webp
    -- da dove è arrivato
    mittente        TEXT NOT NULL,
    origine         TEXT NOT NULL CHECK (origine IN ('telefono','desktop','cartella','cernita')),
                    -- telefono = app Android; desktop = drag&drop del client; cartella = copiato a mano in In arrivo;
                    -- cernita = fase 10
    dispositivo     TEXT NOT NULL DEFAULT '',     -- 'Pixel 11 Pro', 'PC-STUDIO'; '' se non si sa
    percorso_arrivo TEXT NOT NULL,      -- dove era in In arrivo: 'Marco/In arrivo/Bolletta_Elettra_2026-06.pdf'
    arrivato_il     TEXT NOT NULL,
    archiviato_il   TEXT,
    modificato_il   TEXT,               -- data di modifica del file originale, se nota
    nome_scelto     INTEGER NOT NULL DEFAULT 0 CHECK (nome_scelto IN (0,1))
                    -- 1 = nome deciso dall'utente (ripristina_nome_originale): il server non lo ricalcola più
);
CREATE UNIQUE INDEX file_sha256 ON file(sha256);           -- un contenuto una volta sola per area (D7)
CREATE UNIQUE INDEX file_principale ON file(doc_id) WHERE ruolo = 'principale';
CREATE UNIQUE INDEX file_percorso ON file(percorso COLLATE NOCASE);
CREATE INDEX file_doc ON file(doc_id);

-- testo estratto di ogni file, pagine separate da '\f' (U+000C)
CREATE TABLE testi (
    file_id INTEGER PRIMARY KEY REFERENCES file(id) ON DELETE CASCADE,
    testo   TEXT NOT NULL
);

-- ------------------------------------------------------------------ ricerca a parole (FTS5)

-- campi della scheda: una riga per documento non eliminato, rowid = documenti.id. Tenuta dai trigger qui sotto.
CREATE VIRTUAL TABLE fts_scheda USING fts5(
    tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro,
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '2 3'
);

-- testo completo: rowid = file.id, contenuto letto da testi (external content)
CREATE VIRTUAL TABLE fts_testo USING fts5(
    testo,
    content = 'testi', content_rowid = 'file_id',
    tokenize = 'unicode61 remove_diacritics 2',
    prefix = '2 3'
);

-- la riga di fts_scheda di ogni documento, calcolata
CREATE VIEW v_fts_scheda AS
SELECT d.id AS id,
       IFNULL(d.tipo, ''),
       IFNULL(d.entita, IFNULL(d.tema, '')),
       IFNULL(d.serie, ''),
       IFNULL(d.emittente, '') || ' ' || IFNULL(d.emittente_breve, ''),
       IFNULL(d.numero, ''),
       IFNULL((SELECT group_concat(c.valore, ' ') FROM codici c WHERE c.doc_id = d.id), ''),
       d.riassunto,
       IFNULL((SELECT group_concat(j.value, ' ') FROM json_each(d.parole_chiave) j), ''),
       IFNULL((SELECT group_concat(f.nome_originale || ' ' ||
                      substr(f.percorso, length(rtrim(f.percorso, replace(f.percorso, '/', ''))) + 1), ' ')
               FROM file f WHERE f.doc_id = d.id), ''),             -- nome originale e nome attuale dei file
       IFNULL(d.data_documento, '') || ' ' || IFNULL(d.scadenza, '') || ' ' ||
       IFNULL(printf('%s%d,%02d', CASE WHEN d.importo_cent < 0 THEN '-' ELSE '' END,
                     abs(d.importo_cent) / 100, abs(d.importo_cent) % 100), '') || ' ' || d.area
FROM documenti d
WHERE d.stato <> 'eliminato';

CREATE TRIGGER documenti_ai AFTER INSERT ON documenti BEGIN
    DELETE FROM fts_scheda WHERE rowid = NEW.id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = NEW.id;
END;
CREATE TRIGGER documenti_au AFTER UPDATE ON documenti BEGIN
    DELETE FROM fts_scheda WHERE rowid = OLD.id;
    DELETE FROM fts_scheda WHERE rowid = NEW.id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = NEW.id;
END;
CREATE TRIGGER documenti_ad AFTER DELETE ON documenti BEGIN
    DELETE FROM fts_scheda WHERE rowid = OLD.id;
END;

CREATE TRIGGER file_ai AFTER INSERT ON file BEGIN
    DELETE FROM fts_scheda WHERE rowid = NEW.doc_id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = NEW.doc_id;
END;
CREATE TRIGGER file_au AFTER UPDATE ON file BEGIN
    DELETE FROM fts_scheda WHERE rowid IN (OLD.doc_id, NEW.doc_id);
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id IN (OLD.doc_id, NEW.doc_id);
END;
CREATE TRIGGER file_ad AFTER DELETE ON file BEGIN
    DELETE FROM fts_scheda WHERE rowid = OLD.doc_id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = OLD.doc_id;
END;

CREATE TRIGGER codici_ai AFTER INSERT ON codici BEGIN
    DELETE FROM fts_scheda WHERE rowid = NEW.doc_id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = NEW.doc_id;
END;
CREATE TRIGGER codici_ad AFTER DELETE ON codici BEGIN
    DELETE FROM fts_scheda WHERE rowid = OLD.doc_id;
    INSERT INTO fts_scheda(rowid, tipo, entita, serie, emittente, numero, codici, riassunto, parole_chiave, nomi, altro)
        SELECT * FROM v_fts_scheda WHERE id = OLD.doc_id;
END;

CREATE TRIGGER testi_ai AFTER INSERT ON testi BEGIN
    INSERT INTO fts_testo(rowid, testo) VALUES (NEW.file_id, NEW.testo);
END;
CREATE TRIGGER testi_ad AFTER DELETE ON testi BEGIN
    INSERT INTO fts_testo(fts_testo, rowid, testo) VALUES ('delete', OLD.file_id, OLD.testo);
END;
CREATE TRIGGER testi_au AFTER UPDATE ON testi BEGIN
    INSERT INTO fts_testo(fts_testo, rowid, testo) VALUES ('delete', OLD.file_id, OLD.testo);
    INSERT INTO fts_testo(rowid, testo) VALUES (NEW.file_id, NEW.testo);
END;

-- ------------------------------------------------------------------ proposte in attesa (Da confermare)

CREATE TABLE proposte (
    id          INTEGER PRIMARY KEY,
    genere      TEXT NOT NULL CHECK (genere IN ('nuova_entita','indizio','area','classificazione','quasi_duplicato')),
    stato       TEXT NOT NULL DEFAULT 'in_attesa'
                CHECK (stato IN ('in_attesa','confermata','corretta','rifiutata','superata')),
    per         TEXT NOT NULL,   -- chi deve rispondere (il mittente, D3)
    domanda     TEXT NOT NULL,      -- frase pronta da mostrare: 'Nuova casa: Via del Faro 3 … → Casa B?'
    dati        TEXT NOT NULL DEFAULT '{}',   -- JSON, forma per genere: vedi docs §3.4
    risposta    TEXT,               -- JSON: ciò che ha scelto l'utente (nome corretto, area…)
    creata_il   TEXT NOT NULL,
    risolta_il  TEXT,
    richiesta_uid TEXT              -- la richiesta che l'ha risolta
);
CREATE INDEX proposte_attesa ON proposte(per, stato);

CREATE TABLE proposte_documenti (
    proposta_id INTEGER NOT NULL REFERENCES proposte(id) ON DELETE CASCADE,
    doc_id      INTEGER NOT NULL,   -- niente FK: il documento può essere in un'altra area (Famiglia)
    PRIMARY KEY (proposta_id, doc_id)
) WITHOUT ROWID;
CREATE INDEX proposte_documenti_doc ON proposte_documenti(doc_id);

-- ------------------------------------------------------------------ arrivi (solo negli indici delle persone)

-- ogni file visto in In arrivo, con com'è finito: serve a telefono e client per gli stati 🔵🟢 e agli
-- ultimi caricamenti. Un file mandato da Marco che finisce in Famiglia ha la sua riga qui, nell'indice di Marco.
CREATE TABLE arrivi (
    id              INTEGER PRIMARY KEY,
    sha256          TEXT NOT NULL CHECK (length(sha256) = 64),
    nome_originale  TEXT NOT NULL,
    byte            INTEGER NOT NULL,
    mittente        TEXT NOT NULL,
    origine         TEXT NOT NULL CHECK (origine IN ('telefono','desktop','cartella','cernita')),
    dispositivo     TEXT NOT NULL DEFAULT '',
    percorso_arrivo TEXT NOT NULL,
    arrivato_il     TEXT NOT NULL,   -- quando il server l'ha visto completo in In arrivo
    esito           TEXT NOT NULL CHECK (esito IN ('in_coda','archiviato','da_confermare','copia_aggiunta',
                                                   'duplicato','errore','altri_file','riservato','eliminato')),
                     -- formato 2: altri_file = in <persona>/Altri file (D17), riservato = in <persona>/Riservati
                     -- (codici, chiavi, password: fuori dall'indice), eliminato = documento eliminato per sempre
    doc_id          INTEGER,         -- archiviato, da_confermare, copia_aggiunta, duplicato (= l'originale)
    doc_area        TEXT,   -- in quale indice cercare doc_id
    file_id         INTEGER,         -- il file creato (non per duplicato)
    percorso        TEXT,            -- dove è finito il file (per duplicato: in Duplicati)
    messaggio       TEXT NOT NULL DEFAULT '',   -- per errore e duplicato: spiegazione da mostrare
    aggiornato_il   TEXT NOT NULL
);
CREATE INDEX arrivi_sha256 ON arrivi(sha256);
CREATE INDEX arrivi_recenti ON arrivi(arrivato_il);

-- ------------------------------------------------------------------ promemoria (D9, fase 9)
-- Stanno nell'indice dell'area del documento: su un documento di Famiglia li vedono (e li ricevono) tutti e due;
-- un promemoria libero (doc_id NULL) sta nell'area di chi lo crea. Se il documento cambia area, i suoi promemoria
-- lo seguono.

CREATE TABLE promemoria (
    uid         TEXT PRIMARY KEY,   -- UUID v4 scelto da chi lo crea (anche dal telefono, senza server)
    utente      TEXT NOT NULL,   -- chi l'ha creato
    doc_id      INTEGER,            -- NULL = promemoria libero
    doc_area    TEXT,
    quando      TEXT NOT NULL,      -- momento della notifica, UTC: '2026-07-04T07:00:00Z'
    testo       TEXT NOT NULL,
    stato       TEXT NOT NULL DEFAULT 'attivo' CHECK (stato IN ('attivo','fatto','annullato')),
    origine     TEXT NOT NULL CHECK (origine IN ('utente','proposta')),   -- proposta = scadenza letta dall'IA
    creato_il   TEXT NOT NULL,
    aggiornato_il TEXT NOT NULL
) WITHOUT ROWID;
CREATE INDEX promemoria_quando ON promemoria(stato, quando);

-- ------------------------------------------------------------------ richieste dei client e registro delle operazioni

-- ogni richiesta letta da _DCR/<persona>/richieste/, con il suo esito: il client la considera fatta quando la
-- trova qui (stesso meccanismo del pallino arancione di VCS)
CREATE TABLE richieste (
    uid         TEXT PRIMARY KEY,
    utente      TEXT NOT NULL,
    dispositivo TEXT NOT NULL DEFAULT '',
    creata_il   TEXT NOT NULL,      -- dal client
    letta_il    TEXT NOT NULL,      -- dal server
    stato       TEXT NOT NULL CHECK (stato IN ('applicata','parziale','rifiutata')),
    esiti       TEXT NOT NULL DEFAULT '[]'   -- JSON: [{"uid":…, "stato":"applicata"|"rifiutata", "messaggio":…}]
) WITHOUT ROWID;

CREATE TABLE operazioni (
    id          INTEGER PRIMARY KEY,
    il          TEXT NOT NULL,
    chi         TEXT NOT NULL,      -- 'server' o una persona
    genere      TEXT NOT NULL CHECK (genere IN ('archivia','da_confermare','duplicato','copia_aggiunta','sposta',
                                                'rinomina','correggi','elimina','ripristina','entita','proposta',
                                                'promemoria','pratica','annulla')),
    doc_id      INTEGER,
    file_id     INTEGER,
    da          TEXT,               -- percorso prima (spostamenti e rinomine)
    a           TEXT,               -- percorso dopo
    dettagli    TEXT NOT NULL DEFAULT '{}',   -- JSON: campi cambiati {"campo":[prima, dopo]}, ecc.
    richiesta_uid TEXT,
    annullabile INTEGER NOT NULL DEFAULT 0 CHECK (annullabile IN (0,1)),
    annullata_da INTEGER REFERENCES operazioni(id)
);
CREATE INDEX operazioni_doc ON operazioni(doc_id);
CREATE INDEX operazioni_il ON operazioni(il);

-- ------------------------------------------------------------------ delta (solo nei file delta, vuota negli indici)

CREATE TABLE delta_eliminati (
    tabella TEXT NOT NULL,          -- 'documenti', 'entita', 'proposte', 'promemoria', …
    chiave  TEXT NOT NULL,          -- id o uid, come testo
    PRIMARY KEY (tabella, chiave)
) WITHOUT ROWID;
