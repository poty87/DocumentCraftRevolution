"""Gli indici originali sul PC del server (formato-indice §1.5): un SQLite per area, il contatore unico degli id e il
"piano" con giornale che rende ogni lavoro ripetibile dopo un'interruzione.

Il piano. Ogni lavoro che cambia il NAS e gli indici (archiviare un file, applicare una richiesta) si prepara prima
per intero: un elenco di spostamenti di file e, per ogni area, un elenco di istruzioni SQL scritte in modo da poterle
rieseguire senza danni (DELETE e poi INSERT, UPDATE con valori assoluti). Il piano si scrive nel giornale
(`stato/giornale.json`, scritto davvero sul disco) e solo dopo si esegue: spostamenti, poi una transazione per area.
Se il PC si spegne a metà, all'avvio il giornale c'è ancora e il piano si riesegue da capo: gli spostamenti già fatti
si riconoscono (il file è già arrivato), le istruzioni SQL danno lo stesso risultato. Così un file non resta mai
spostato senza scheda, né una scheda senza il suo file.
"""

import contextlib
import datetime as dt
import json
import os
import sqlite3
import sys

import nas
from appdata import log
from version import VERSION

FORMATO = 2
LEGGIBILE_DA = 1
# le migrazioni degli originali (formato-indice §2.6): MIGRAZIONI[n] porta uno schema da n-1 a n. SQLite non cambia un
# CHECK con ALTER TABLE: la tabella si ricrea (nuova, copia, rinomina) con i suoi indici.
MIGRAZIONI = {
    # 2: arrivi.esito con 'altri_file' (D17), 'riservato' (codici e chiavi fuori dall'indice) ed 'eliminato'
    # (eliminazione definitiva). Aggiunge valori: leggibile_da resta 1.
    2: """
CREATE TABLE arrivi_nuova (
    id              INTEGER PRIMARY KEY,
    sha256          TEXT NOT NULL CHECK (length(sha256) = 64),
    nome_originale  TEXT NOT NULL,
    byte            INTEGER NOT NULL,
    mittente        TEXT NOT NULL,
    origine         TEXT NOT NULL CHECK (origine IN ('telefono','desktop','cartella','cernita')),
    dispositivo     TEXT NOT NULL DEFAULT '',
    percorso_arrivo TEXT NOT NULL,
    arrivato_il     TEXT NOT NULL,
    esito           TEXT NOT NULL CHECK (esito IN ('in_coda','archiviato','da_confermare','copia_aggiunta',
                                                   'duplicato','errore','altri_file','riservato','eliminato')),
    doc_id          INTEGER,
    doc_area        TEXT,
    file_id         INTEGER,
    percorso        TEXT,
    messaggio       TEXT NOT NULL DEFAULT '',
    aggiornato_il   TEXT NOT NULL
);
INSERT INTO arrivi_nuova SELECT id, sha256, nome_originale, byte, mittente, origine, dispositivo, percorso_arrivo,
    arrivato_il, esito, doc_id, doc_area, file_id, percorso, messaggio, aggiornato_il FROM arrivi;
DROP TABLE arrivi;
ALTER TABLE arrivi_nuova RENAME TO arrivi;
CREATE INDEX arrivi_sha256 ON arrivi(sha256);
CREATE INDEX arrivi_recenti ON arrivi(arrivato_il);
""",
}
TABELLE_CON_ID = ("entita", "indizi", "serie", "pratiche", "documenti", "file", "proposte", "arrivi", "operazioni")


def adesso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def percorso_schema():
    base = os.path.dirname(sys.executable) if getattr(sys, "frozen", False) else os.path.dirname(__file__)
    return os.path.join(base, "schema.sql")


def ins(tabella, valori):
    """Istruzione INSERT da un dizionario: (sql, parametri)."""
    cols = list(valori)
    return (f"INSERT INTO {tabella} ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
            [valori[c] for c in cols])


def upd(tabella, valori, dove, parametri):
    sets = ", ".join(f"{c} = ?" for c in valori)
    return f"UPDATE {tabella} SET {sets} WHERE {dove}", list(valori.values()) + list(parametri)


class Indici:
    def __init__(self, cartella_dati):
        self.cartella = os.path.join(cartella_dati, "indici")
        self.stato = os.path.join(cartella_dati, "stato")
        os.makedirs(self.cartella, exist_ok=True)
        os.makedirs(self.stato, exist_ok=True)
        self.con = {area: self._apri(area) for area in nas.AREE}
        self.cambiate = set()         # aree modificate dall'ultima pubblicazione
        self._contatore_path = os.path.join(self.stato, "contatore.json")
        self._ultimo = self._leggi_contatore()

    # ---- apertura

    def _apri(self, area):
        path = os.path.join(self.cartella, f"{area}.sqlite")
        nuovo = not os.path.exists(path)
        con = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        con.row_factory = sqlite3.Row
        con.execute("PRAGMA foreign_keys = ON")
        con.execute("PRAGMA journal_mode = WAL")
        con.execute("PRAGMA synchronous = FULL")
        con.execute("PRAGMA secure_delete = ON")    # le righe cancellate non restano leggibili nel file
        if nuovo:
            with open(percorso_schema(), encoding="utf-8") as f:
                con.executescript(f.read())
            ora = adesso()
            con.executemany("INSERT INTO meta (chiave, valore) VALUES (?, ?)",
                            [("formato", str(FORMATO)), ("leggibile_da", str(LEGGIBILE_DA)), ("area", area),
                             ("revisione", "0"), ("generato", ora), ("server_versione", VERSION),
                             ("ultimo_id", "0"), ("tipo_file", "indice")])
            log(f"indice: created {path}")
        else:
            versione = con.execute("PRAGMA user_version").fetchone()[0]
            if versione > FORMATO:
                raise RuntimeError(f"{path}: schema {versione}, questo server conosce fino al {FORMATO}")
            while versione < FORMATO:
                versione = self._migra(con, path, versione + 1)
        return con

    @staticmethod
    def _migra(con, path, verso):
        """Porta l'originale allo schema `verso`, in una transazione. La pubblicazione dopo l'avvio è intera."""
        con.execute("PRAGMA foreign_keys = OFF")
        try:
            con.execute("BEGIN IMMEDIATE")
            try:
                for istr in (x.strip() for x in MIGRAZIONI[verso].split(";")):
                    if istr:
                        con.execute(istr)
                con.execute("INSERT OR REPLACE INTO meta (chiave, valore) VALUES ('formato', ?)", (str(verso),))
                con.execute("INSERT OR REPLACE INTO meta (chiave, valore) VALUES ('leggibile_da', ?)",
                            (str(LEGGIBILE_DA),))
                con.execute(f"PRAGMA user_version = {int(verso)}")
            except BaseException:
                con.execute("ROLLBACK")
                raise
            con.execute("COMMIT")
        finally:
            con.execute("PRAGMA foreign_keys = ON")
        log(f"indice: {path} migrated to schema {verso}")
        return verso

    def dimentica(self, area):
        """Dopo un'eliminazione definitiva: compatta le FTS (i segmenti vecchi tengono ancora le parole) e svuota il
        WAL, così il testo cancellato non resta né nell'indice né nel giornale di SQLite."""
        con = self.con[area]
        with self.transazione(area):
            for t in ("fts_scheda", "fts_testo"):
                con.execute(f"INSERT INTO {t}({t}) VALUES ('optimize')")
        con.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def chiudi(self):
        for con in self.con.values():
            con.close()

    # ---- contatore unico degli id (§0, §1.5)

    def _leggi_contatore(self):
        n = int((nas.leggi_json(self._contatore_path, {}) or {}).get("ultimo_id", 0))
        for con in self.con.values():
            for t in TABELLE_CON_ID:
                m = con.execute(f"SELECT max(id) FROM {t}").fetchone()[0]
                n = max(n, m or 0)
            r = con.execute("SELECT valore FROM meta WHERE chiave = 'ultimo_id'").fetchone()
            n = max(n, int(r[0]) if r else 0)
        return n

    def nuovo_id(self):
        self._ultimo += 1
        nas.scrivi_json(self._contatore_path, {"ultimo_id": self._ultimo})
        return self._ultimo

    @property
    def ultimo_id(self):
        return self._ultimo

    # ---- transazioni

    @contextlib.contextmanager
    def transazione(self, area):
        con = self.con[area]
        prima = con.total_changes
        con.execute("BEGIN IMMEDIATE")
        try:
            yield con
        except BaseException:
            con.execute("ROLLBACK")
            raise
        con.execute("COMMIT")
        if con.total_changes != prima:    # un UPDATE che non tocca righe (arrivi delle altre persone) non ripubblica
            self.cambiate.add(area)

    def uno(self, area, sql, params=()):
        return self.con[area].execute(sql, params).fetchone()

    def tutti(self, area, sql, params=()):
        return self.con[area].execute(sql, params).fetchall()

    def trova_documento(self, doc_id, aree=None):
        """(area, riga) del documento nelle aree indicate (tutte se None), o (None, None)."""
        for area in aree or nas.AREE:
            r = self.uno(area, "SELECT * FROM documenti WHERE id = ?", (doc_id,))
            if r:
                return area, r
        return None, None

    def righe_documento(self, area, doc_id):
        """Le righe di un documento e dei suoi figli, come dizionari: per spostarlo in un'altra area con lo stesso id."""
        con = self.con[area]
        doc = dict(con.execute("SELECT * FROM documenti WHERE id = ?", (doc_id,)).fetchone())
        files = [dict(r) for r in con.execute("SELECT * FROM file WHERE doc_id = ? ORDER BY id", (doc_id,))]
        testi = [dict(r) for r in con.execute(
            "SELECT t.file_id, t.testo FROM testi t JOIN file f ON f.id = t.file_id WHERE f.doc_id = ?", (doc_id,))]
        codici = [dict(r) for r in con.execute("SELECT * FROM codici WHERE doc_id = ?", (doc_id,))]
        prom = [dict(r) for r in con.execute("SELECT * FROM promemoria WHERE doc_id = ?", (doc_id,))]
        return doc, files, testi, codici, prom


class Piano:
    """Un lavoro da fare tutto o niente (vedi in cima): spostamenti di file e istruzioni SQL per area."""

    def __init__(self, descrizione=""):
        self.descrizione = descrizione
        self.mosse = []      # [(da_rel, a_rel)]
        self.fasi = {}       # area -> [(sql, params)]
        self.ordine = []     # ordine delle aree (la prima è quella che riceve, l'ultima quella che lascia)

    def sposta(self, da, a):
        if da != a:
            self.mosse.append((da, a))

    def sql(self, area, istruzione, params=None):
        if isinstance(istruzione, tuple):
            istruzione, params = istruzione
        if area not in self.fasi:
            self.fasi[area] = []
            self.ordine.append(area)
        self.fasi[area].append((istruzione, list(params or [])))

    def vuoto(self):
        return not self.mosse and not self.fasi

    def come_json(self):
        return {"descrizione": self.descrizione, "mosse": self.mosse,
                "fasi": [[a, self.fasi[a]] for a in self.ordine], "il": adesso()}

    @classmethod
    def da_json(cls, d):
        p = cls(d.get("descrizione", ""))
        p.mosse = [tuple(m) for m in d.get("mosse", [])]
        for area, istruzioni in d.get("fasi", []):
            for s, params in istruzioni:
                p.sql(area, s, params)
        return p


def giornale_path(indici):
    return os.path.join(indici.stato, "giornale.json")


def esegui(indici, radice, piano):
    """Scrive il piano nel giornale, lo esegue e cancella il giornale. Se qualcosa fallisce il giornale resta e il
    piano si riprova (riprendi) al giro dopo o al prossimo avvio."""
    if piano.vuoto():
        return
    path = giornale_path(indici)
    nas.scrivi_json(path, piano.come_json())
    _applica(indici, radice, piano)
    os.remove(path)


def riprendi(indici, radice):
    """All'avvio: se un piano era rimasto a metà (PC spento, errore) lo si completa. True se c'era."""
    path = giornale_path(indici)
    d = nas.leggi_json(path)
    if not d:
        return False
    piano = Piano.da_json(d)
    log(f"indice: resuming interrupted work: {piano.descrizione}")
    _applica(indici, radice, piano)
    os.remove(path)
    return True


def _applica(indici, radice, piano):
    for da, a in piano.mosse:
        pda, pa = nas.assoluto(radice, da), nas.assoluto(radice, a)
        if os.path.exists(pa) and not os.path.exists(pda):
            continue   # già fatto (ripresa dopo un'interruzione)
        if not os.path.exists(pda):
            raise FileNotFoundError(f"{da} non c'è più (e non è in {a})")
        nas.sposta(pda, pa)
        # le cartelle rimaste vuote si tolgono (una pratica svuotata, un anno senza più file), mai quelle fisse
        # (`Marco/In arrivo`, `Famiglia/Archivio`, `_DCR/Marco`…): ci si ferma ai primi due livelli
        fisse = "/".join(da.split("/")[:2])
        nas.togli_cartelle_vuote(os.path.dirname(pda), nas.assoluto(radice, fisse))
    for area in piano.ordine:
        with indici.transazione(area) as con:
            for istruzione, params in piano.fasi[area]:
                con.execute(istruzione, params)


def come_json(v):
    return json.dumps(v, ensure_ascii=False)
