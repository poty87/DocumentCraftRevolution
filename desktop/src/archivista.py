"""Il motore: prende un file arrivato in `In arrivo` e lo porta dove deve stare, aggiornando gli indici.

Per ogni file (in ordine di arrivo):
1. impronta sha256 e riga in `arrivi` (esito in_coda);
2. duplicato esatto (D7)? Si confronta solo con le aree che il mittente vede (Famiglia e la sua): se c'è, il file va
   nei suoi `Duplicati` e basta;
3. testo (estrazione.py, con OCR) e classificazione (classificatore.py: regole, o regole + IA); se l'utente ha già
   sistemato a mano documenti dello stesso emittente e tipo, vale la sua scelta (imparate.py);
4. quasi-duplicato (D8: stesso tipo e stesso numero, oppure stessa data, importo ed entità)? Il file diventa la copia
   del documento che c'è già (o il principale, se è il PDF digitale e l'altro una scansione);
5. altrimenti un documento nuovo: archiviato (nome D6, cartella D4) o in `Da confermare` del mittente con la proposta.
Fuori dall'indice (T7), dopo il passo 2: i file con codici, chiavi e password vanno nei `Riservati` del mittente
(segreti.py) e quelli che DCR non sa gestire (zip, formati sconosciuti) nei suoi `Altri file` (D17); di loro resta solo
la riga in `arrivi`, perché il telefono sappia che sono al sicuro.
Tutto quello che cambia NAS e indici di un file è un solo piano (indice.Piano): o fatto tutto, o ripreso da capo.
"""

import datetime as dt
import json
import os
import re

import entita as E
import estrazione
import imparate
import indice
import nas
import nomi
import segreti
import serie as S
from appdata import log
from classificatore import MOTIVI, Codice, DatiDocumento
from indice import Piano, adesso, come_json, ins, upd


def oggi():
    return dt.date.today().isoformat()


def serie_vuota(serie_id):
    """L'istruzione che toglie una serie rimasta senza documenti (10/12: dopo uno spostamento, la cartella sparisce e
    la serie non deve restare nel registro, es. un tema scritto male e poi corretto). Un documento eliminato ma ancora
    nel cestino tiene la sua serie, per il ripristino."""
    return ("DELETE FROM serie WHERE id = ? AND NOT EXISTS (SELECT 1 FROM documenti WHERE serie_id = ?)",
            [serie_id, serie_id])


def anteprima_rel(area, file_id, mini=False):
    return f"{nas.SERVIZIO}/{area}/anteprime/{file_id // 1000}/{file_id}{'-m' if mini else ''}.webp"


def sottocartella(rel):
    """'Marco/In arrivo/doc personali/Salute/x.pdf' -> 'doc personali/Salute' (None se il file era in In arrivo)."""
    parti = rel.split("/")
    return "/".join(parti[2:-1]) or None


def periodica(serie):
    return bool(serie) and serie.lower() in E.PERIODICHE


# come si tratta una cartella arrivata intera in In arrivo (il flag del drag&drop, formato-indice §1.6):
# - organizza: le cartelle non contano, ogni file come se fosse arrivato da solo (il percorso resta nella scheda come
#   parola cercabile e piccolo indizio); è il predefinito, anche per le cartelle copiate a mano;
# - mantieni: la cartella va in Archivio così com'è (sottocartelle e nomi), nel posto scelto (`dove`); i documenti
#   si leggono e si indicizzano lo stesso;
# - pratica: la regola dell'8/12 (riconosciuti archiviati, gli altri in Da confermare con la loro struttura, la
#   pratica registrata), per le cartelle mandate dal telefono come pratiche (R6).
MODI_CARTELLA = ("organizza", "mantieni", "pratica")
MODO_PREDEFINITO = "organizza"


class Archivista:
    def __init__(self, radice, indici, classificatore):
        self.radice = radice
        self.indici = indici
        self.classificatore = classificatore
        self.annunci_path = os.path.join(indici.stato, "annunci.json")

    # ------------------------------------------------------------ utilità

    def abs(self, rel):
        return nas.assoluto(self.radice, rel)

    def aree_visibili(self, persona):
        return (nas.COMUNE, persona)

    def annuncio(self, sha):
        a = (nas.leggi_json(self.annunci_path, {}) or {}).get(sha)
        return a or {}

    def libero(self, cartella_rel, nome, riservati=()):
        return nas.nome_libero(self.abs(cartella_rel), nome, {r.lower() for r in riservati})

    def destinazione(self, doc, area, entita_nome, tema, estensione, etichetta=None):
        """(cartella, nome) di un file di `doc` (dizionario con le colonne di documenti) archiviato in `area`."""
        cart = nomi.cartella(area, entita_nome or tema, doc.get("serie"), periodica(doc.get("serie")),
                             doc.get("data_documento"), doc.get("data_incerta"))
        nome = nomi.nome_file(doc.get("data_documento"), doc.get("data_incerta"), doc.get("tipo"),
                              doc.get("emittente_breve"), entita_nome, estensione, etichetta, nomi.data_da(doc))
        return cart, nome

    def serie_per(self, piano, area, entita_id, tema, nome, tipo, emittente, quando):
        """id della serie (la crea se manca, con il fornitore visto). Una serie creata in questo piano si riusa: due
        documenti dello stesso piano (la serie che nasce dal 2° documento, T7) hanno la stessa riga."""
        if not nome:
            return None
        nuove = piano.__dict__.setdefault("serie_nuove", {})
        k = (area, entita_id or 0, tema or "" if not entita_id else "", nome.lower())
        if k in nuove:
            return nuove[k]
        r = self.indici.uno(area, "SELECT id, fornitori FROM serie WHERE area = ? AND IFNULL(entita_id, 0) = ? "
                                  "AND IFNULL(tema, '') = ? AND nome = ? COLLATE NOCASE",
                            (area, entita_id or 0, tema or "" if not entita_id else "", nome))
        if r:
            fornitori = json.loads(r["fornitori"])
            if emittente and emittente not in fornitori:
                piano.sql(area, upd("serie", {"fornitori": come_json(fornitori + [emittente])}, "id = ?", [r["id"]]))
            return r["id"]
        sid = self.indici.nuovo_id()
        piano.sql(area, "INSERT OR IGNORE INTO serie (id, area, entita_id, tema, nome, tipo, periodica, fornitori, "
                        "creata_il) VALUES (?,?,?,?,?,?,?,?,?)",
                  [sid, area, entita_id, tema if not entita_id else None, nome, tipo, 1 if periodica(nome) else 0,
                   come_json([emittente] if emittente else []), quando])
        nuove[k] = sid
        return sid

    # ------------------------------------------------------------ serie (T7: sinonimi, riuso, documenti isolati)

    def serie_del_posto(self, area, entita_id, tema):
        """I nomi delle serie con almeno un documento archiviato nel posto (entità, o tema) di `area`."""
        return [r[0] for r in self.indici.tutti(
            area, "SELECT DISTINCT d.serie FROM documenti d WHERE d.area = ? AND d.stato = 'archiviato' AND "
                  "d.serie IS NOT NULL AND IFNULL(d.entita_id, 0) = ? AND IFNULL(d.tema, '') = ? ORDER BY d.serie",
            (area, entita_id or 0, "" if entita_id else (tema or "")))]

    def _isolati(self, area, entita_id, tema, nome, escludi=None):
        """I documenti archiviati senza serie nel posto, la cui serie proposta è la stessa di `nome`."""
        out = []
        for r in self.indici.tutti(
                area, "SELECT id, json_extract(confidenze, '$.serie_proposta') AS sp FROM documenti WHERE area = ? "
                      "AND stato = 'archiviato' AND serie IS NULL AND IFNULL(entita_id, 0) = ? AND IFNULL(tema, '') = ? "
                      "AND json_extract(confidenze, '$.serie_proposta') IS NOT NULL",
                (area, entita_id or 0, "" if entita_id else (tema or ""))):
            if r["id"] != escludi and S.stessa(r["sp"], nome):
                out.append(r["id"])
        return out

    def serie_prevista(self, area, entita_id, tema, proposta):
        """La serie che avrebbe un documento archiviato ora nel posto (come serie_finale, senza spostare niente)."""
        if not proposta or not S.compatibile(proposta, entita_id, tema):
            return None
        nome, nota = S.scegli(proposta, self.serie_del_posto(area, entita_id, tema))
        return nome if nota or self._isolati(area, entita_id, tema, nome) else None

    def serie_finale(self, piano, area, entita_id, tema, proposta, quando, escludi=None):
        """(serie, serie_proposta) per un documento che si archivia nel posto: la serie dopo sinonimi e riuso; None se
        il documento è il primo di una serie nuova (resta nella cartella dell'entità o del tema e serie_proposta
        ricorda il nome). Se nel posto c'è già un documento isolato della stessa serie, la serie nasce e quel
        documento ci viene spostato nello stesso piano."""
        if not proposta:
            return None, None
        nome, nota = S.scegli(proposta, self.serie_del_posto(area, entita_id, tema))
        if nota:
            return nome, None
        isolati = self._isolati(area, entita_id, tema, nome, escludi)
        if not isolati:
            return None, nome
        for did in isolati:
            self.piano_documento(piano, area, did, area, {"serie": nome}, "archiviato", "server", quando,
                                 genere_op="sposta", dettagli={"serie_nata": nome}, serie_esplicita=True)
        log(f"server: series '{nome}' created ({len(isolati)} document(s) moved into it)")
        return nome, None

    # ------------------------------------------------------------ un file

    def elabora(self, path, mittente, pratica=None):
        """Porta un file di `<mittente>/In arrivo` dove deve stare. Torna l'esito ('archiviato', 'da_confermare',
        'duplicato', 'copia_aggiunta')."""
        rel = nas.relativo(self.radice, path)
        nome = os.path.basename(path)
        st = os.stat(path)
        sha = nas.sha256(path)
        quando = adesso()
        ann = self.annuncio(sha)
        origine = ann.get("origine") if ann.get("origine") in ("telefono", "desktop", "cernita") else "cartella"
        dispositivo = ann.get("dispositivo") or ""
        modificato = dt.datetime.fromtimestamp(st.st_mtime, dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

        # 1. la riga in arrivi (la stessa se il file era già stato visto e il lavoro si era interrotto)
        r = self.indici.uno(mittente, "SELECT id, arrivato_il FROM arrivi WHERE sha256 = ? AND percorso_arrivo = ? "
                                      "AND esito IN ('in_coda', 'errore') ORDER BY id DESC", (sha, rel))
        if r:
            arrivo_id, arrivato_il = r["id"], r["arrivato_il"]
        else:
            arrivo_id, arrivato_il = self.indici.nuovo_id(), quando
            with self.indici.transazione(mittente) as con:
                con.execute(*ins("arrivi", {
                    "id": arrivo_id, "sha256": sha, "nome_originale": nome, "byte": st.st_size, "mittente": mittente,
                    "origine": origine, "dispositivo": dispositivo, "percorso_arrivo": rel, "arrivato_il": quando,
                    "esito": "in_coda", "aggiornato_il": quando}))
        piano = Piano(f"arrivo {rel}")

        # 2. duplicato esatto (D7)
        for area in self.aree_visibili(mittente):
            f = self.indici.uno(area, "SELECT f.id, f.doc_id, f.percorso, d.stato FROM file f JOIN documenti d "
                                      "ON d.id = f.doc_id WHERE f.sha256 = ?", (sha,))
            if not f:
                continue
            if f["stato"] == "eliminato":   # era stato eliminato: chi lo rimanda lo rivuole, si toglie la scheda vecchia
                piano.sql(area, "DELETE FROM documenti WHERE id = ?", [f["doc_id"]])
                continue
            dest_cart = f"{mittente}/{nas.DUPLICATI}"
            dest = f"{dest_cart}/{self.libero(dest_cart, nome)}"
            piano.sposta(rel, dest)
            piano.sql(mittente, upd("arrivi", {
                "esito": "duplicato", "doc_id": f["doc_id"], "doc_area": area, "file_id": None, "percorso": dest,
                "messaggio": f"Già presente: {f['percorso']}", "aggiornato_il": quando}, "id = ?", [arrivo_id]))
            piano.sql(mittente, "INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, "
                                "dettagli, annullabile) VALUES (?,?,?,?,?,?,?,?,?,0)",
                      [self.indici.nuovo_id(), quando, "server", "duplicato", f["doc_id"], f["id"], rel, dest,
                       come_json({"sha256": sha, "originale": f["percorso"], "area_originale": area})])
            indice.esegui(self.indici, self.radice, piano)
            log(f"server: {rel} -> {dest} (duplicate of {f['percorso']})")
            return "duplicato"

        # 3. testo e classificazione
        estratto = estrazione.estrai(path)
        est = os.path.splitext(nome)[1].lower().lstrip(".")
        modo, dove = self.modo_cartella(mittente, pratica)
        perche = segreti.motivo(nome, estratto.testo, est)
        if perche:      # codici, chiavi, password: mai nell'indice (che finisce sul telefono), in ogni modo di cartella
            return self._fuori_indice(piano, rel, nome, mittente, arrivo_id, quando, nas.RISERVATI_DIR, "riservato",
                                      f"Riservato ({perche}): fuori dall'indice")
        if estratto.motivo and modo != "mantieni":   # D17; in una cartella da mantenere il file resta con lei
            return self._fuori_indice(piano, rel, nome, mittente, arrivo_id, quando, nas.ALTRI_FILE, "altri_file",
                                      MOTIVI.get(estratto.motivo, estratto.motivo))
        if modo == "organizza":
            pratica = None          # niente pratica: la cartella resta solo come parola e indizio
        dati = DatiDocumento(testo=estratto.testo, nome_originale=nome, estensione=est, mittente=mittente,
                             digitale=estratto.digitale, testo_da=estratto.testo_da, pagine=estratto.pagine,
                             pratica=pratica if modo == "pratica" else None, cartella=sottocartella(rel),
                             formato=estratto.motivo,
                             proprieta=self._proprieta(path, est) if not estratto.motivo else {})
        registro = E.carica(self.indici.con, self.aree_visibili(mittente))
        scheda = self.classificatore.classifica(dati, registro)
        regola = imparate.applica(scheda, registro, mittente) if modo != "mantieni" else None
        if regola:
            log(f"server: {rel}: as the user decided for {regola.emittenti[0]} (document {regola.doc_id}): "
                f"{regola.dove()}")
        if dati.cartella:
            # la cartella d'origine resta nella scheda: si cerca con le parole e servirà alle regole e all'IA
            scheda.codici.append(Codice("cartella", dati.cartella, dati.cartella.lower(), "debole", "origine"))
        data_doc, data_incerta = scheda.data_documento, 0
        if not data_doc:
            # T7: senza una data nel testo, quella dei metadati, poi quella del file, poi quella di arrivo
            mtime = dt.date.fromtimestamp(st.st_mtime)
            if estratto.data_metadati:
                data_doc, data_da = estratto.data_metadati, "metadati"
            elif dt.date(1980, 1, 1) <= mtime <= dt.date.today():
                data_doc, data_da = mtime.isoformat(), "file"
            else:
                data_doc, data_da = oggi(), "arrivo"
            data_incerta = 1
            scheda.confidenze["data_da"] = data_da
        elif scheda.confidenze.get("data_da") not in ("ia", "regole"):
            scheda.confidenze["data_da"] = "testo"
        file_id = self.indici.nuovo_id()
        riga_file = {
            "id": file_id, "doc_id": None, "ruolo": "principale", "percorso": None, "nome_originale": nome,
            "estensione": est, "mime": estratto.mime, "byte": st.st_size, "sha256": sha, "pagine": estratto.pagine,
            "digitale": 1 if estratto.digitale else 0, "testo_da": estratto.testo_da,
            "anteprima": 1 if estratto.anteprima is not None else 0, "mittente": mittente, "origine": origine,
            "dispositivo": dispositivo, "percorso_arrivo": rel, "arrivato_il": arrivato_il, "archiviato_il": None,
            "modificato_il": modificato, "nome_scelto": 0}

        # 4. quasi-duplicato (D8); in una cartella da mantenere ogni file resta il suo documento, al suo posto
        tenuta = self._tenuta(scheda, mittente, pratica, dove, registro) if modo == "mantieni" else None
        simile = None if tenuta else self._quasi_duplicato(scheda, data_doc if not data_incerta else None, mittente)
        if simile:
            esito = self._aggiungi_copia(piano, simile, riga_file, estratto, scheda, rel, arrivo_id, mittente,
                                         quando)
        else:
            esito = self._nuovo_documento(piano, scheda, riga_file, estratto, data_doc, data_incerta, rel, arrivo_id,
                                          mittente, pratica, quando, tenuta)
        indice.esegui(self.indici, self.radice, piano)
        return esito

    def _fuori_indice(self, piano, rel, nome, mittente, arrivo_id, quando, cartella, esito, messaggio):
        """Il file va in `<mittente>/<cartella>` (con le sottocartelle con cui è arrivato, per riconoscerlo) e non entra
        nell'indice: niente scheda, testo né anteprima, solo l'esito in `arrivi`."""
        sotto = sottocartella(rel)
        cart = f"{mittente}/{cartella}" + (f"/{sotto}" if sotto else "")
        dest = f"{cart}/{self.libero(cart, nome)}"
        piano.sposta(rel, dest)
        piano.sql(mittente, upd("arrivi", {"esito": esito, "doc_id": None, "doc_area": None, "file_id": None,
                                           "percorso": dest, "messaggio": messaggio, "aggiornato_il": quando},
                                "id = ?", [arrivo_id]))
        indice.esegui(self.indici, self.radice, piano)
        log(f"server: {rel} -> {dest} ({esito})")
        return esito

    def modo_cartella(self, mittente, pratica):
        """(modo, dove) della cartella `pratica` arrivata in `<mittente>/In arrivo`: dalla marca che il client scrive
        nella cartella prima di copiarci i file (nas.MARCA_CARTELLA); senza marca, il predefinito."""
        if not pratica:
            return "file", {}
        m = nas.leggi_json(os.path.join(self.radice, mittente, nas.IN_ARRIVO, pratica, nas.MARCA_CARTELLA), {})
        m = m if isinstance(m, dict) else {}
        modo = m.get("modo") if m.get("modo") in MODI_CARTELLA else MODO_PREDEFINITO
        return modo, m.get("dove") if isinstance(m.get("dove"), dict) else {}

    def _tenuta(self, s, mittente, pratica, dove, registro):
        """Per una cartella da mantenere: dove va in Archivio (la cartella base) e la scheda archiviata lì. `dove` =
        {"area", "tema"} o {"entita_id"}; senza, la cartella va direttamente sotto l'Archivio del mittente e il suo
        nome fa da tema."""
        nome = nas.pulisci_nome(pratica)
        area = dove.get("area") if dove.get("area") in self.aree_visibili(mittente) else mittente
        e = next((x for x in registro.entita if x.id == dove.get("entita_id") and x.stato != "dismessa"), None) \
            if dove.get("entita_id") else None
        tema = str(dove.get("tema") or "").strip()
        tema = nas.pulisci_nome(tema) if tema else None
        if e is not None:
            s.entita_id, s.entita, s.tema, area = e.id, e.nome, None, e.area
            base = f"{area}/{nas.ARCHIVIO}/{nas.pulisci_nome(e.nome)}/{nome}"
        elif tema:
            s.entita_id, s.entita, s.tema = None, None, tema
            base = f"{area}/{nas.ARCHIVIO}/{tema}/{nome}"
        else:
            s.entita_id, s.entita, s.tema = None, None, nome
            base = f"{area}/{nas.ARCHIVIO}/{nome}"
        s.area, s.esito, s.motivo, s.nuova_entita, s.serie, s.periodica = area, "archivia", None, None, None, False
        return base

    def _proprieta(self, path, est):
        """Autore dei file Office (l'emittente di un foglio di calcolo, quando il testo non lo dice)."""
        out = {}
        try:
            if est == "xlsx":
                import openpyxl
                wb = openpyxl.load_workbook(path, read_only=True)
                out = {"autore": wb.properties.creator or "", "titolo": wb.properties.title or ""}
                wb.close()
            elif est == "docx":
                import docx
                cp = docx.Document(path).core_properties
                out = {"autore": cp.author or "", "titolo": cp.title or ""}
        except Exception:  # noqa: BLE001
            pass
        return {k: v for k, v in out.items() if v}

    # ------------------------------------------------------------ quasi-duplicati

    def _quasi_duplicato(self, scheda, data_doc, mittente):
        if not scheda.tipo:
            return None
        numero = re.sub(r"\s+", "", (scheda.numero or "")).upper()
        miei = {(c.genere, c.norm) for c in scheda.codici if c.genere in ("pod", "pdr", "indirizzo", "comune",
                                                                            "targa", "utenza_acqua", "utenza_tari")}
        for area in self.aree_visibili(mittente):
            for d in self.indici.tutti(area, "SELECT * FROM documenti WHERE tipo = ? AND stato <> 'eliminato'",
                                       (scheda.tipo,)):
                suo = re.sub(r"\s+", "", d["numero"] or "").upper()
                if numero and suo:
                    if numero == suo:
                        return area, d
                    continue    # numeri diversi: documenti diversi anche con stessa data e importo (F24 acconto/saldo)
                if not (data_doc and d["data_documento"] == data_doc and not d["data_incerta"]):
                    continue
                if scheda.importo_cent is None or d["importo_cent"] != scheda.importo_cent:
                    continue
                if scheda.entita_id and d["entita_id"] == scheda.entita_id:
                    return area, d
                if scheda.tema and d["tema"] == scheda.tema:
                    return area, d
                suoi = {(r[0], r[1]) for r in self.indici.tutti(area, "SELECT genere, valore FROM codici WHERE "
                                                                     "doc_id = ?", (d["id"],))}
                suoi = {(g, E.normalizza(g, v)) for g, v in suoi}
                if miei & suoi:
                    return area, d
        return None

    def _aggiungi_copia(self, piano, simile, riga_file, estratto, scheda, rel, arrivo_id, mittente, quando):
        area, doc = simile
        doc = dict(doc)
        princ = dict(self.indici.uno(area, "SELECT * FROM file WHERE doc_id = ? AND ruolo = 'principale'",
                                     (doc["id"],)))
        nuovo_principale = bool(riga_file["digitale"]) and not princ["digitale"]
        riga_file["doc_id"] = doc["id"]
        if doc["stato"] == "archiviato":
            cart = princ["percorso"].rsplit("/", 1)[0]
            riservati = []
            if nuovo_principale:
                # il PDF digitale diventa il principale e prende il nome; la scansione diventa la copia (D8)
                etich = nomi.etichetta_copia(princ["estensione"], princ["digitale"], True)
                base = princ["percorso"].rsplit("/", 1)[1]
                nome_copia = self.libero(cart, nomi.con_etichetta(base, etich))
                nuova_copia = f"{cart}/{nome_copia}"
                stem = base.rsplit(".", 1)[0]
                nome_nuovo = f"{stem}.{riga_file['estensione']}"
                if nome_nuovo.lower() != base.lower():
                    nome_nuovo = self.libero(cart, nome_nuovo, [nome_copia])
                piano.sposta(princ["percorso"], nuova_copia)
                piano.sql(area, upd("file", {"ruolo": "copia", "percorso": nuova_copia}, "id = ?", [princ["id"]]))
                dest = f"{cart}/{nome_nuovo}"
                riga_file["ruolo"] = "principale"
            else:
                etich = nomi.etichetta_copia(riga_file["estensione"], riga_file["digitale"], princ["digitale"])
                if princ["nome_scelto"]:
                    base = princ["percorso"].rsplit("/", 1)[1].rsplit(".", 1)[0] + "." + riga_file["estensione"]
                else:
                    base = self.destinazione(doc, doc["area"], doc["entita"], doc["tema"], riga_file["estensione"])[1]
                dest = f"{cart}/{self.libero(cart, nomi.con_etichetta(base, etich), riservati)}"
                riga_file["ruolo"] = "copia"
            riga_file["archiviato_il"] = quando
            esito_arrivo, genere_op = "copia_aggiunta", "copia_aggiunta"
        else:
            cart = princ["percorso"].rsplit("/", 1)[0]
            dest = f"{cart}/{self.libero(cart, riga_file['nome_originale'])}"
            if nuovo_principale:
                piano.sql(area, upd("file", {"ruolo": "copia"}, "id = ?", [princ["id"]]))
                riga_file["ruolo"] = "principale"
            else:
                riga_file["ruolo"] = "copia"
            esito_arrivo, genere_op = "da_confermare", "copia_aggiunta"
        riga_file["percorso"] = dest
        piano.sposta(rel, dest)
        piano.sql(area, "DELETE FROM file WHERE id = ?", [riga_file["id"]])
        piano.sql(area, *ins("file", riga_file))
        piano.sql(area, *ins("testi", {"file_id": riga_file["id"], "testo": estratto.testo}))
        for c in scheda.codici:
            piano.sql(area, "INSERT OR IGNORE INTO codici (doc_id, genere, valore) VALUES (?,?,?)",
                      [doc["id"], c.genere, c.valore])
        piano.sql(area, upd("documenti", {"aggiornato_il": quando}, "id = ?", [doc["id"]]))
        self._anteprima(estratto, area, riga_file["id"])
        piano.sql(mittente, upd("arrivi", {"esito": esito_arrivo, "doc_id": doc["id"], "doc_area": area,
                                           "file_id": riga_file["id"], "percorso": dest, "aggiornato_il": quando},
                                "id = ?", [arrivo_id]))
        piano.sql(area, "INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli, "
                        "annullabile) VALUES (?,?,?,?,?,?,?,?,?,0)",
                  [self.indici.nuovo_id(), quando, "server", genere_op, doc["id"], riga_file["id"], rel, dest,
                   come_json({"ruolo": riga_file["ruolo"], "quasi_duplicato_di": princ["id"]})])
        log(f"server: {rel} -> {dest} (near-duplicate of document {doc['id']}, {riga_file['ruolo']})")
        return esito_arrivo

    # ------------------------------------------------------------ documento nuovo

    def _nuovo_documento(self, piano, s, riga_file, estratto, data_doc, data_incerta, rel, arrivo_id, mittente,
                         pratica, quando, tenuta=None):
        doc_id = self.indici.nuovo_id()
        riga_file["doc_id"] = doc_id
        archivia = s.esito == "archivia"
        area = s.area if archivia else mittente
        if archivia and not tenuta:
            # T7: la serie giusta per il posto (sinonimi, riuso, documento isolato nella cartella del tema)
            ent, tema = s.entita_id, (None if s.entita else s.tema)
            if not S.compatibile(s.serie, ent, tema):
                s.serie = None
            s.serie, proposta = self.serie_finale(piano, area, ent, tema, s.serie, quando)
            if proposta:
                s.confidenze["serie_proposta"] = proposta
        doc = {
            "id": doc_id, "area": area, "stato": "archiviato" if archivia else "da_confermare", "mittente": mittente,
            "tipo": s.tipo, "entita_id": s.entita_id if archivia else None, "entita": s.entita if archivia else None,
            "tema": s.tema if not (archivia and s.entita) else None, "serie_id": None, "serie": s.serie,
            "emittente": s.emittente, "emittente_breve": s.emittente_breve, "data_documento": data_doc,
            "data_incerta": data_incerta, "periodo_da": s.periodo_da, "periodo_a": s.periodo_a,
            "scadenza": s.scadenza, "importo_cent": s.importo_cent, "valuta": "EUR", "numero": s.numero,
            "riassunto": s.riassunto, "parole_chiave": come_json(s.parole_chiave), "lingua": "it",
            "pratica_id": None, "ordine_pratica": None, "classificato_da": "regole" if s.modello.startswith("regole")
            else "ia",   # l'ibrido si chiama "<modello>+regole-1": è 'ia'
 "confidenza": round(s.confidenza, 2), "confidenze": come_json(s.confidenze),
            "modello": s.modello, "arrivato_il": riga_file["arrivato_il"], "classificato_il": quando,
            "archiviato_il": quando if archivia else None, "aggiornato_il": quando, "eliminato_il": None}
        if archivia:
            doc["serie_id"] = self.serie_per(piano, area, s.entita_id, s.tema, s.serie, s.tipo, s.emittente_breve,
                                             quando)
            if tenuta:     # la cartella come l'ha fatta l'utente: stesse sottocartelle, stesso nome
                sotto = "/".join(rel.split("/")[3:-1])
                cart, nome = tenuta + (f"/{sotto}" if sotto else ""), riga_file["nome_originale"]
                riga_file["nome_scelto"] = 1
            else:
                cart, nome = self.destinazione(doc, area, s.entita, s.tema, riga_file["estensione"])
            occupati = piano.__dict__.setdefault("occupati", {}).setdefault(cart.lower(), set())
            dest = f"{cart}/{self.libero(cart, nome, occupati)}"
            occupati.add(dest.rsplit("/", 1)[1].lower())
            riga_file["archiviato_il"] = quando
            genere_op, esito = "archivia", "archiviato"
        else:
            sotto = sottocartella(rel) if pratica else None     # 'organizza': Da confermare senza la struttura
            cart = f"{mittente}/{nas.DA_CONFERMARE}" + (f"/{sotto}" if sotto else "")
            dest = f"{cart}/{self.libero(cart, riga_file['nome_originale'])}"
            genere_op, esito = "da_confermare", "da_confermare"
        if pratica:   # la pratica si registra sempre, anche per i documenti archiviati (decisione dell'8/12)
            doc["pratica_id"], doc["ordine_pratica"] = self._pratica(piano, area, pratica,
                                                                     "/".join(rel.split("/")[:3]), quando, tenuta)
        riga_file["percorso"] = dest
        piano.sposta(rel, dest)
        piano.sql(area, "DELETE FROM documenti WHERE id = ?", [doc_id])
        piano.sql(area, *ins("documenti", doc))
        for c in s.codici:
            piano.sql(area, "INSERT OR IGNORE INTO codici (doc_id, genere, valore) VALUES (?,?,?)",
                      [doc_id, c.genere, c.valore])
        piano.sql(area, *ins("file", riga_file))
        piano.sql(area, *ins("testi", {"file_id": riga_file["id"], "testo": estratto.testo}))
        self._anteprima(estratto, area, riga_file["id"])
        if not archivia:
            self._proposta(piano, s, doc, riga_file, mittente, pratica, quando)
        piano.sql(mittente, upd("arrivi", {"esito": esito, "doc_id": doc_id, "doc_area": area,
                                           "file_id": riga_file["id"], "percorso": dest, "messaggio": "",
                                           "aggiornato_il": quando}, "id = ?", [arrivo_id]))
        piano.sql(area, "INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli, "
                        "annullabile) VALUES (?,?,?,?,?,?,?,?,?,?)",
                  [self.indici.nuovo_id(), quando, "server", genere_op, doc_id, riga_file["id"], rel, dest,
                   come_json({"motivo": s.motivo} if s.motivo else {}), 1 if archivia else 0])
        log(f"server: {rel} -> {dest} ({esito}{', ' + s.motivo if s.motivo else ''})")
        return esito

    def _pratica(self, piano, area, nome, cartella, quando, percorso=None):
        """(id, ordine) della pratica nata dalla cartella `cartella` ('Marco/In arrivo/<cartella arrivata intera>')
        nell'indice di `area`. Una pratica i cui documenti stanno in aree diverse (una bolletta in Famiglia, una busta
        paga in Marco) ha una riga in ogni area, con la stessa cartella_arrivo; l'ordine conta tutti i suoi documenti."""
        r = self.indici.uno(area, "SELECT id FROM pratiche WHERE cartella_arrivo = ?", (cartella,))
        pid = r["id"] if r else self.indici.nuovo_id()
        if not r:
            piano.sql(area, "INSERT OR IGNORE INTO pratiche (id, area, nome, origine, cartella_arrivo, percorso, "
                            "creata_il) VALUES (?,?,?,?,?,?,?)", [pid, area, nome, "cartella", cartella, percorso, quando])
        n = sum(self.indici.uno(a, "SELECT count(*) FROM documenti d JOIN pratiche p ON p.id = d.pratica_id "
                                   "WHERE p.cartella_arrivo = ?", (cartella,))[0] for a in nas.AREE)
        return pid, n + 1

    def _anteprima(self, estratto, area, file_id):
        if estratto.anteprima is None:
            return
        try:
            estrazione.salva_anteprime(estratto.anteprima, self.abs(anteprima_rel(area, file_id)),
                                       self.abs(anteprima_rel(area, file_id, True)))
        except OSError as e:
            log(f"server: preview {file_id} not written ({e!r})")

    # ------------------------------------------------------------ proposte (Da confermare)

    def _proposta(self, piano, s, doc, riga_file, mittente, pratica, quando):
        motivo = s.motivo or "confidenza_bassa"
        ne = s.nuova_entita
        indizi = [{"genere": c.genere, "valore": c.valore, "forza": c.forza} for c in (ne or {}).get("indizi", [])]
        if ne and ne.get("genere") == "indizio":
            genere = "indizio"
            dati = {"entita_id": ne["entita_id"], "entita": ne["nome"], "area": ne["area"], "indizi": indizi}
            desc = ", ".join(f"{i['genere'].upper()} {i['valore']}" for i in indizi)
            domanda = f"Nuovo indizio per {ne['nome']} ({desc}): lo aggiungo?"
        elif ne and ne.get("genere") != "indizio":
            genere = "nuova_entita"
            percorso = None
            if ne.get("nome"):
                cart, nome = self.destinazione(doc, ne["area"] or nas.COMUNE, ne["nome"], None, riga_file["estensione"])
                percorso = f"{cart}/{nome}"
            dati = {"genere": ne["genere"], "nome": ne.get("nome"), "entita_id": ne.get("entita_id"),
                    "area": ne.get("area"), "indizi": indizi, "serie": doc["serie"], "tipo": doc["tipo"],
                    "periodica": periodica(doc["serie"]), "percorso": percorso}
            desc = self._descrivi(indizi) or (f"cartella «{pratica}»" if pratica else "")
            if ne.get("nome"):
                domanda = f"Nuova casa: {desc} → è {ne['nome']}?" if ne["genere"] == "casa" else \
                    f"{desc} → è {ne['nome']}?"
            else:
                domanda = f"Casa non nota ({desc}), intestata a una persona che non conosco: di chi è?"
        elif motivo == "area_dubbia":
            genere = "area"
            altri = [p for p in s.persone if p != mittente] or ([s.persona_esterna] if s.persona_esterna else [])
            dati = {"area_proposta": s.area, "motivo": "documento di un'altra persona" if altri else
                    "può riguardare tutta la famiglia"}
            if s.persona_esterna:
                dati["persona"] = s.persona_esterna
            domanda = (f"Sembra un documento di {altri[0]}: dove lo archivio?" if altri
                       else "È un documento di famiglia o solo tuo?")
        else:
            genere = "classificazione"
            campi = {k: doc[k] for k in ("tipo", "tema", "serie", "emittente", "emittente_breve", "data_documento")
                     if doc.get(k)}
            dati = {"campi": campi, "percorso": None}
            if doc.get("tipo") and doc.get("tema"):
                # proposta completa (fase 2, IA): dove finirebbe confermandola così com'è (T7: con la serie dopo
                # sinonimi e riuso; se sarebbe la prima della sua serie, nella cartella del tema)
                area_p = s.area if s.area in self.aree_visibili(mittente) else mittente
                prevista = doc.get("serie")
                if prevista:
                    prevista = self.serie_prevista(area_p, None, doc["tema"], prevista)
                    campi["serie"] = S.scegli(doc["serie"], self.serie_del_posto(area_p, None, doc["tema"]))[0]
                cart, nome = self.destinazione({**doc, "serie": prevista}, area_p, None, doc["tema"],
                                               riga_file["estensione"])
                dati["area"], dati["percorso"] = area_p, f"{cart}/{nome}"
            domanda = {"illeggibile": "Non riesco a leggere questo documento: cos'è?",
                       "pratica": f"Cartella «{pratica}»: dove la archivio?",
                       "indizi_in_conflitto": "Gli indizi portano a entità diverse: a quale appartiene?",
                       "confidenza_bassa": "Non ho riconosciuto il tipo di documento: cos'è?",
                       "archivio_compresso": "È un archivio compresso: per ora non lo apro. Cosa contiene e dove "
                                             "lo archivio?",
                       "formato_non_supportato": "Non so ancora leggere questo formato: cos'è e dove lo archivio?"
                       }.get(
                motivo, f"Non so a cosa si riferisce: {doc['tipo'] or 'documento'}"
                        f"{' di ' + doc['emittente_breve'] if doc.get('emittente_breve') else ''}. Dove lo archivio?")
        dati["motivo"] = motivo
        if pratica:
            dati["pratica"] = pratica
        # documenti con gli stessi indizi (o la stessa entità proposta) si aggiungono alla stessa proposta (§3.2.3)
        pid = self._proposta_aperta(mittente, genere, dati) if genere in ("nuova_entita", "indizio") else None
        if pid is not None:
            # gli indizi nuovi di questo documento si aggiungono alla proposta (una conferma vale per tutti)
            vecchia = json.loads(self.indici.uno(mittente, "SELECT dati FROM proposte WHERE id = ?", (pid,))[0])
            visti = {(i["genere"], E.normalizza(i["genere"], i["valore"])) for i in vecchia.get("indizi", [])}
            aggiunti = [i for i in dati.get("indizi", [])
                        if (i["genere"], E.normalizza(i["genere"], i["valore"])) not in visti]
            if aggiunti:
                vecchia["indizi"] = vecchia.get("indizi", []) + aggiunti
                piano.sql(mittente, upd("proposte", {"dati": come_json(vecchia)}, "id = ?", [pid]))
        if pid is None:
            pid = self.indici.nuovo_id()
            piano.sql(mittente, "INSERT OR IGNORE INTO proposte (id, genere, stato, per, domanda, dati, creata_il) "
                                "VALUES (?,?,'in_attesa',?,?,?,?)",
                      [pid, genere, mittente, domanda, come_json(dati), quando])
        piano.sql(mittente, "INSERT OR IGNORE INTO proposte_documenti (proposta_id, doc_id) VALUES (?, ?)",
                  [pid, doc["id"]])

    @staticmethod
    def _descrivi(indizi):
        ordine = {"indirizzo": 0, "comune": 1, "pod": 2, "pdr": 3}
        pezzi = []
        for i in sorted(indizi, key=lambda i: ordine.get(i["genere"], 9)):
            if i["genere"] == "indirizzo":
                pezzi.append(i["valore"])
            elif i["genere"] == "comune":
                if not any(i["valore"].lower() in p.lower() for p in pezzi):
                    pezzi.append(i["valore"])
            elif i["genere"] in ("pod", "pdr", "targa"):
                pezzi.append(f"{i['genere'].upper()} {i['valore']}")
        return ", ".join(pezzi[:3])

    def _proposta_aperta(self, mittente, genere, dati):
        miei = {(i["genere"], E.normalizza(i["genere"], i["valore"])) for i in dati.get("indizi", [])}
        comuni = {E.parti_indirizzo(i["valore"])[2] if i["genere"] == "indirizzo" else E.semplice(i["valore"])
                  for i in dati.get("indizi", []) if i["genere"] in ("indirizzo", "comune")} - {""}
        for p in self.indici.tutti(mittente, "SELECT id, dati FROM proposte WHERE per = ? AND genere = ? AND "
                                             "stato = 'in_attesa' ORDER BY id", (mittente, genere)):
            d = json.loads(p["dati"])
            if genere == "indizio":
                if d.get("entita_id") == dati.get("entita_id"):
                    return p["id"]
                continue
            if dati.get("nome") and d.get("nome") == dati.get("nome") and d.get("area") == dati.get("area"):
                return p["id"]
            suoi = {(i["genere"], E.normalizza(i["genere"], i["valore"])) for i in d.get("indizi", [])}
            if any(g == "indirizzo" and any(g2 == "indirizzo" and E.stesso_indirizzo(n, n2) for g2, n2 in suoi)
                   for g, n in miei) or (miei - {x for x in miei if x[0] == "indirizzo"}) & suoi:
                return p["id"]
            suoi_comuni = {E.parti_indirizzo(i["valore"])[2] if i["genere"] == "indirizzo" else E.semplice(i["valore"])
                           for i in d.get("indizi", []) if i["genere"] in ("indirizzo", "comune")} - {""}
            if not dati.get("nome") and not d.get("nome") and comuni & suoi_comuni:
                return p["id"]
        return None


    # ------------------------------------------------------------ spostare un documento già nell'indice

    def _serie_nel_posto(self, piano, prima, doc, campi, quando):
        """T7 (#5 della prova): quando un documento arriva in Archivio o cambia entità o tema, la sua serie deve
        stare nel posto nuovo. Una serie che non c'entra (Carte d'identità sotto una casa, Bollette luce sotto un tema)
        lascia il posto a quella del tipo, se va bene lì, o a nessuna; poi sinonimi, riuso e documenti isolati."""
        ent, tema = doc.get("entita_id"), (None if doc.get("entita_id") else doc.get("tema"))
        # il posto si confronta per nome: cambiando area un'entità può diventare il tema con lo stesso nome
        posto_prima = (prima.get("entita") or prima.get("tema") or "").lower()
        posto = (doc.get("entita") or doc.get("tema") or "").lower()
        cambiato = prima.get("stato") != "archiviato" or posto_prima != posto or "serie" in campi or "tipo" in campi
        if not cambiato:
            return
        cand = doc.get("serie")
        t = S.tipo_per_nome(doc.get("tipo"))
        serie_tipo = t.serie if t and t.serie and S.compatibile(t.serie, ent, tema) else None
        if not S.compatibile(cand, ent, tema) or (not cand and "serie" not in campi):
            cand = serie_tipo
        try:
            conf = json.loads(doc.get("confidenze") or "{}")
        except (TypeError, ValueError):
            conf = {}
        if not cand and "serie" not in campi:     # un documento isolato che cambia posto porta con sé la sua proposta
            cand = conf.get("serie_proposta")
        nome, proposta = self.serie_finale(piano, doc["area"], ent, tema, cand, quando, escludi=doc["id"])
        doc["serie"] = nome
        if proposta:
            conf["serie_proposta"] = proposta
        else:
            conf.pop("serie_proposta", None)
        doc["confidenze"] = come_json(conf)

    def piano_documento(self, piano, area_da, doc_id, area_a, campi, stato, chi, quando, uid=None,
                        genere_op="sposta", dettagli=None, serie_esplicita=None):
        """Prepara nel `piano` il passaggio di un documento a un nuovo stato/area/scheda: applica `campi` alla scheda,
        calcola dove vanno tutti i suoi file (Archivio con il nome D6, o Da confermare con il nome originale), li
        sposta, porta le righe nell'indice di `area_a` con lo stesso id (se cambia area), aggiorna `arrivi` e scrive
        le operazioni (annullabili). È il pezzo comune a conferme, correzioni, cambi d'area e annullamenti."""
        doc, files, testi, codici, prom = self.indici.righe_documento(area_da, doc_id)
        prima = dict(doc)
        doc.update(campi)
        doc["area"], doc["stato"], doc["aggiornato_il"] = area_a, stato, quando
        # una cartella mantenuta com'era (modo 'mantieni'): i suoi file restano dove sono finché l'utente non cambia
        # il posto (tema, entità, serie); cambiando area, la cartella si ritrova uguale nell'area nuova
        tenuta = None
        if prima.get("pratica_id") and stato == "archiviato" and                 not any(k in campi for k in ("tema", "entita_id", "entita", "serie")):
            r = self.indici.uno(area_da, "SELECT percorso FROM pratiche WHERE id = ?", (prima["pratica_id"],))
            tenuta = r["percorso"] if r and r["percorso"] else None
        if area_a != area_da:
            # la pratica segue il documento: nell'area nuova si usa (o si crea) la riga con la stessa cartella
            pr = None
            if prima.get("pratica_id"):
                pr = self.indici.uno(area_da, "SELECT * FROM pratiche WHERE id = ?", (prima["pratica_id"],))
            if pr:
                doc["pratica_id"] = self._pratica(piano, area_a, pr["nome"], pr["cartella_arrivo"], quando,
                                                  area_a + tenuta[len(area_da):] if tenuta else None)[0]
            else:
                doc["pratica_id"], doc["ordine_pratica"] = None, None
            # un documento archiviato ha l'entità e la serie della SUA area (formato-indice §2.2): cambiando area,
            # l'entità si ritrova per nome nell'area nuova; se lì non c'è, il suo nome diventa il tema (la cartella
            # resta la stessa: Marco/Archivio/Casa A/…)
            nome_e = doc.get("entita") or doc.get("tema")
            r = self.indici.uno(area_a, "SELECT id, nome FROM entita WHERE nome = ? COLLATE NOCASE AND titolare = 0",
                                (nome_e,)) if nome_e else None
            if r:
                doc["entita_id"], doc["entita"], doc["tema"] = r["id"], r["nome"], None
            elif doc.get("entita_id"):
                doc["entita_id"], doc["entita"], doc["tema"] = None, None, nome_e
        if stato == "archiviato":
            doc["archiviato_il"] = doc.get("archiviato_il") or quando
            if doc.get("entita"):
                doc["tema"] = None
            if serie_esplicita is None:     # la serie l'ha scritta l'utente (o si torna indietro): si rispetta
                serie_esplicita = genere_op == "annulla"
            if not serie_esplicita and not tenuta:
                self._serie_nel_posto(piano, prima, doc, campi, quando)
            doc["serie_id"] = self.serie_per(piano, area_a, doc.get("entita_id"), doc.get("tema"), doc.get("serie"),
                                             doc.get("tipo"), doc.get("emittente_breve"), quando)
        elif stato == "da_confermare":
            doc["archiviato_il"], doc["entita_id"], doc["entita"] = None, None, None
        princ = next((f for f in files if f["ruolo"] == "principale"), files[0] if files else None)
        riservati = piano.__dict__.setdefault("occupati", {})   # nomi presi da altri documenti dello stesso piano
        mosse = []
        for f in sorted(files, key=lambda f: f["ruolo"] != "principale"):
            if stato == "eliminato":
                dest = f["percorso"]
            elif stato == "archiviato" and tenuta and f["percorso"].lower().startswith(tenuta.lower() + "/"):
                cart, nome = f["percorso"].rsplit("/", 1)
                cart = area_a + cart[len(area_da):]
            elif stato == "archiviato":
                if f["ruolo"] == "principale":
                    cart, nome = self.destinazione(doc, area_a, doc.get("entita"), doc.get("tema"), f["estensione"])
                else:
                    etich = nomi.etichetta_copia(f["estensione"], f["digitale"], princ["digitale"] if princ else 0)
                    cart, nome = self.destinazione(doc, area_a, doc.get("entita"), doc.get("tema"), f["estensione"],
                                                   etich)
                if f["nome_scelto"]:
                    nome = f["percorso"].rsplit("/", 1)[1]
            else:
                sotto = sottocartella(f["percorso_arrivo"]) if prima.get("pratica_id") else None
                cart = f"{doc['mittente']}/{nas.DA_CONFERMARE}" + (f"/{sotto}" if sotto else "")
                nome = f["nome_originale"]
            if stato != "eliminato":
                attuale_cart, attuale_nome = f["percorso"].rsplit("/", 1)
                if attuale_cart.lower() == cart.lower() and (attuale_nome.lower() == nome.lower() or
                                                            re.fullmatch(re.escape(nome.rsplit(".", 1)[0]) +
                                                                         r" \(\d+\)\." + re.escape(f["estensione"]),
                                                                         attuale_nome, re.I)):
                    dest = f["percorso"]          # è già lì (anche con il suo " (2)")
                else:
                    occupati = riservati.setdefault(cart.lower(), set())
                    nome = self.libero(cart, nome, occupati)
                    occupati.add(nome.lower())
                    dest = f"{cart}/{nome}"
            if dest != f["percorso"]:
                mosse.append((f["id"], f["percorso"], dest))
                piano.sposta(f["percorso"], dest)
            f["percorso"] = dest
            if stato == "archiviato":
                f["archiviato_il"] = f.get("archiviato_il") or quando
            if area_a != area_da and f["anteprima"]:
                for mini in (False, True):
                    da, a = anteprima_rel(area_da, f["id"], mini), anteprima_rel(area_a, f["id"], mini)
                    if os.path.exists(self.abs(da)):
                        piano.sposta(da, a)
        # righe: prima l'area che riceve, poi quella che lascia (se il lavoro si interrompe, si ripete tutto)
        piano.sql(area_a, "DELETE FROM documenti WHERE id = ?", [doc_id])
        piano.sql(area_a, *ins("documenti", doc))
        for c in codici:
            piano.sql(area_a, "INSERT OR IGNORE INTO codici (doc_id, genere, valore) VALUES (?,?,?)",
                      [doc_id, c["genere"], c["valore"]])
        for f in files:
            piano.sql(area_a, *ins("file", f))
        for t in testi:
            piano.sql(area_a, *ins("testi", t))
        if area_a != area_da:
            for p in prom:
                p["doc_area"] = area_a
                piano.sql(area_a, "DELETE FROM promemoria WHERE uid = ?", [p["uid"]])
                piano.sql(area_a, *ins("promemoria", p))
            piano.sql(area_da, "DELETE FROM promemoria WHERE doc_id = ?", [doc_id])
            piano.sql(area_da, "DELETE FROM documenti WHERE id = ?", [doc_id])
        if prima.get("serie_id") and (area_a != area_da or prima["serie_id"] != doc.get("serie_id")):
            piano.sql(area_da, *serie_vuota(prima["serie_id"]))
        for persona in nas.PERSONE:
            for f in files:
                esito = ("archiviato" if f["ruolo"] == "principale" else "copia_aggiunta") if stato == "archiviato" \
                    else stato
                if esito == "eliminato":
                    continue
                piano.sql(persona, upd("arrivi", {"esito": esito, "doc_area": area_a, "percorso": f["percorso"],
                                                  "aggiornato_il": quando}, "file_id = ?", [f["id"]]))
        cambiati = {k: [prima.get(k), doc.get(k)] for k in campi if prima.get(k) != doc.get(k)}
        dett = dict(dettagli or {})
        if cambiati:
            dett["campi"] = cambiati
        if area_a != area_da:
            dett["area"] = [area_da, area_a]
        dett["stato"] = [prima["stato"], stato]
        annullabile = 0 if genere_op == "annulla" else 1
        piano.operazioni = getattr(piano, "operazioni", [])
        if not mosse:
            oid = self.indici.nuovo_id()
            piano.operazioni.append(oid)
            piano.sql(area_a, "INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli,"
                              " richiesta_uid, annullabile) VALUES (?,?,?,?,?,NULL,NULL,NULL,?,?,?)",
                      [oid, quando, chi, genere_op, doc_id, come_json(dett), uid, annullabile])
        for i, (fid, da, a) in enumerate(mosse):
            oid = self.indici.nuovo_id()
            piano.operazioni.append(oid)
            piano.sql(area_a, "INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli,"
                              " richiesta_uid, annullabile) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                      [oid, quando, chi, genere_op, doc_id, fid, da, a,
                       come_json(dett if i == 0 else {"insieme_a": mosse[0][0]}), uid, annullabile])
        return doc


def motivo_leggibile(codice):
    return MOTIVI.get(codice, codice)
