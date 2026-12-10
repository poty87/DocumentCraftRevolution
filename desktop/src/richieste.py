"""Le richieste dei client (formato-indice §4): file JSON in `_DCR/<persona>/richieste/`, letti a ogni giro PRIMA di
guardare `In arrivo`, in ordine di nome.

- una richiesta con un uid già in `richieste` (indice di chi l'ha mandata) è già fatta: va in `fatte/` e basta;
- ogni azione si applica da sola (un piano indice.Piano, tutto o niente) e ha il suo esito; un file di avanzamento
  (`stato/richiesta.json`) ricorda gli esiti già dati, così un'interruzione a metà non ripete un'azione;
- la riga in `richieste` si scrive alla fine; il file va in `fatte/` solo DOPO la pubblicazione (server.py);
- JSON illeggibile: si riprova per 10 minuti, poi `scartate/`; `.tmp` più vecchi di un giorno: cancellati.

Controlli comuni: un documento si cerca solo nelle aree che chi chiede vede (Famiglia e la sua), altrimenti
"documento non trovato"; lo spostamento da Famiglia all'area privata lo può chiedere solo il mittente (D13).
"""

import datetime as dt
import json
import os
import time

import archivista
import entita as E
import imparate
import indice
import nas
from appdata import log
from indice import Piano, adesso, come_json, ins, upd

ILLEGGIBILE_PER = 600          # secondi in cui un JSON illeggibile si riprova (può essere scritto a metà)
TMP_VECCHI = 86400
TIENI_FATTE, TIENI_SCARTATE = 200, 50
GIORNI_CESTINO = 30
GIORNI_ANNUNCI = 90
MASSIMO_RICLASSIFICA = 500  # documenti in una sola azione riclassifica

CAMPI_SCHEDA = ("tipo", "entita_id", "tema", "serie", "emittente", "emittente_breve", "data_documento", "periodo_da",
                "periodo_a", "scadenza", "importo_cent", "numero", "riassunto", "parole_chiave")


class Rifiuto(Exception):
    """Azione rifiutata: il messaggio va in `richieste.esiti` e il client lo mostra."""


class Richieste:
    def __init__(self, radice, indici, archivista):
        self.radice = radice
        self.indici = indici
        self.arch = archivista
        self.avanzamento = os.path.join(indici.stato, "richiesta.json")
        self.da_chiudere = []          # file applicati, da spostare in fatte/ dopo la pubblicazione
        self.purga = set()             # aree le cui revisioni vecchie vanno cancellate dopo la pubblicazione

    # ------------------------------------------------------------ cartelle

    def cartella(self, persona):
        return os.path.join(self.radice, nas.SERVIZIO, persona, "richieste")

    def elenco(self, persona):
        c = self.cartella(persona)
        try:
            return sorted(n for n in os.listdir(c) if n.lower().endswith(".json") and not n.startswith(".")
                          and os.path.isfile(os.path.join(c, n)))
        except OSError:
            return []

    def in_attesa(self, persona):
        return len(self.elenco(persona))

    def _archivia_file(self, path, sotto, tieni):
        dest_dir = os.path.join(os.path.dirname(path), sotto)
        os.makedirs(dest_dir, exist_ok=True)
        dest = os.path.join(dest_dir, os.path.basename(path))
        if os.path.exists(dest):
            os.remove(dest)
        os.replace(path, dest)
        vecchi = sorted(os.listdir(dest_dir))
        for n in vecchi[:max(0, len(vecchi) - tieni)]:
            try:
                os.remove(os.path.join(dest_dir, n))
            except OSError:
                pass

    def chiudi(self):
        """Dopo la pubblicazione: le richieste applicate vanno in `fatte/` (§4.4 punto 5)."""
        for path in self.da_chiudere:
            if os.path.exists(path):
                self._archivia_file(path, "fatte", TIENI_FATTE)
        self.da_chiudere = []

    # ------------------------------------------------------------ giro

    def giro(self):
        """Applica tutte le richieste in attesa. Torna quante ne ha lette."""
        n = 0
        self._dimentica_annunci()
        for persona in nas.PERSONE:
            c = self.cartella(persona)
            if not os.path.isdir(c):
                continue
            for nome in os.listdir(c):       # temporanei dimenticati da un client
                p = os.path.join(c, nome)
                if nome.endswith(".tmp") and os.path.isfile(p) and time.time() - os.path.getmtime(p) > TMP_VECCHI:
                    try:
                        os.remove(p)
                    except OSError:
                        pass
            for nome in self.elenco(persona):
                path = os.path.join(c, nome)
                try:
                    with open(path, encoding="utf-8-sig") as f:
                        richiesta = json.load(f)
                    if not isinstance(richiesta, dict) or not richiesta.get("uid"):
                        raise ValueError("manca uid")
                except (OSError, ValueError) as e:
                    try:
                        vecchia = time.time() - os.path.getmtime(path) > ILLEGGIBILE_PER
                    except OSError:
                        continue
                    if vecchia:
                        log(f"requests: {persona}/{nome} unreadable ({e}): discarded")
                        self._archivia_file(path, "scartate", TIENI_SCARTATE)
                    continue
                self.applica(persona, richiesta)
                self.da_chiudere.append(path)
                n += 1
        return n

    def applica(self, persona, richiesta):
        uid = str(richiesta["uid"])
        if self.indici.uno(persona, "SELECT 1 FROM richieste WHERE uid = ?", (uid,)):
            return None    # già applicata (mandata due volte, o PC spento prima di fatte/)
        avanz = nas.leggi_json(self.avanzamento, {}) or {}
        esiti = avanz.get("esiti", []) if avanz.get("uid") == uid else []
        fatti = {e["uid"] for e in esiti}
        utente_ok = richiesta.get("utente") == persona
        for i, azione in enumerate(richiesta.get("azioni") or []):
            if not isinstance(azione, dict):
                continue
            a_uid = str(azione.get("uid") or f"{uid}#{i}")
            if a_uid in fatti:
                continue
            if not utente_ok:
                esito = {"uid": a_uid, "stato": "rifiutata",
                         "messaggio": "La richiesta non è nella cartella di chi l'ha mandata"}
            else:
                try:
                    msg = self.azione(persona, azione, uid, richiesta)
                    esito = {"uid": a_uid, "stato": "applicata"}
                    if msg:
                        esito["messaggio"] = msg
                except Rifiuto as e:
                    esito = {"uid": a_uid, "stato": "rifiutata", "messaggio": str(e)}
                except Exception as e:  # noqa: BLE001 — un'azione sbagliata non ferma le altre
                    log(f"requests: action {azione.get('azione')} failed: {e!r}")
                    esito = {"uid": a_uid, "stato": "rifiutata", "messaggio": f"Errore del server: {e}"}
            esiti.append(esito)
            nas.scrivi_json(self.avanzamento, {"uid": uid, "esiti": esiti})
        stati = {e["stato"] for e in esiti}
        stato = "applicata" if stati <= {"applicata"} else "rifiutata" if stati == {"rifiutata"} else "parziale"
        with self.indici.transazione(persona) as con:
            con.execute("INSERT OR IGNORE INTO richieste (uid, utente, dispositivo, creata_il, letta_il, stato, esiti)"
                        " VALUES (?,?,?,?,?,?,?)",
                        (uid, persona, str(richiesta.get("dispositivo") or ""),
                         str(richiesta.get("creata_il") or adesso()), adesso(), stato, come_json(esiti)))
        try:
            os.remove(self.avanzamento)
        except OSError:
            pass
        log(f"requests: {persona} {uid[:8]}: {stato} "
            f"({', '.join(e['stato'] for e in esiti)})")
        return stato

    # ------------------------------------------------------------ smistamento

    def azione(self, persona, a, uid, richiesta):
        nome = a.get("azione")
        f = {
            "annuncia_invio": self.annuncia_invio, "conferma_proposta": self.conferma_proposta,
            "rifiuta_proposta": self.rifiuta_proposta, "correggi_scheda": self.correggi_scheda,
            "sposta_area": self.sposta_area, "elimina_documento": self.elimina_documento,
            "elimina_copia": self.elimina_copia, "ripristina_documento": self.ripristina_documento,
            "rinomina_entita": self.rinomina_entita, "ripristina_nome_originale": self.ripristina_nome_originale,
            "annulla_operazione": self.annulla_operazione, "promemoria_salva": self.promemoria_salva,
            "promemoria_elimina": self.promemoria_elimina, "riclassifica": self.riclassifica,
            "elimina_definitivo": self.elimina_definitivo,
        }.get(nome)
        if nome in ("pratica_crea", "pratica_unisci", "pratica_estrai"):
            raise Rifiuto("Non ancora disponibile")
        if f is None:
            raise Rifiuto(f"Azione sconosciuta: {nome}")
        return f(persona, a, uid)

    # ------------------------------------------------------------ utilità

    def _documento(self, persona, doc_id):
        try:
            doc_id = int(doc_id)
        except (TypeError, ValueError):
            raise Rifiuto("Documento non trovato") from None
        area, doc = self.indici.trova_documento(doc_id, self.arch.aree_visibili(persona))
        if not doc:
            raise Rifiuto("Documento non trovato")
        return area, dict(doc)

    def _file(self, persona, file_id):
        for area in self.arch.aree_visibili(persona):
            r = self.indici.uno(area, "SELECT * FROM file WHERE id = ?", (file_id,))
            if r:
                return area, dict(r)
        raise Rifiuto("File non trovato")

    def _entita(self, persona, entita_id):
        for area in self.arch.aree_visibili(persona):
            r = self.indici.uno(area, "SELECT * FROM entita WHERE id = ?", (entita_id,))
            if r:
                return area, dict(r)
        raise Rifiuto("Entità non trovata")

    def _proposte_superate(self, piano, persona, doc_id, quando, uid, tranne=None):
        """Le proposte in attesa che riguardano solo documenti non più da confermare diventano `superata`."""
        for p in self.indici.tutti(persona, "SELECT p.id FROM proposte p JOIN proposte_documenti pd ON "
                                            "pd.proposta_id = p.id WHERE pd.doc_id = ? AND p.stato = 'in_attesa'",
                                   (doc_id,)):
            if p["id"] == tranne:
                continue
            altri = [r[0] for r in self.indici.tutti(persona, "SELECT doc_id FROM proposte_documenti WHERE "
                                                              "proposta_id = ? AND doc_id <> ?", (p["id"], doc_id))]
            ancora = [d for d in altri
                      if (self.indici.trova_documento(d)[1] or {"stato": ""})["stato"] == "da_confermare"]
            if not ancora:
                piano.sql(persona, upd("proposte", {"stato": "superata", "risolta_il": quando, "richiesta_uid": uid},
                                       "id = ?", [p["id"]]))

    def _registra(self, area, persona, genere, doc_id, dettagli, uid, quando, annullabile=0, file_id=None, da=None,
                  a=None):
        return ("INSERT OR REPLACE INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli, "
                "richiesta_uid, annullabile) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                [self.indici.nuovo_id(), quando, persona, genere, doc_id, file_id, da, a, come_json(dettagli), uid,
                 annullabile])

    @staticmethod
    def _completa(doc):
        return bool(doc.get("tipo") and (doc.get("entita_id") or doc.get("tema")))

    def _archivia(self, persona, area_da, doc_id, area_a, campi, uid, genere_op, dettagli=None,
                  serie_esplicita=False):
        piano = Piano(f"richiesta {uid}: {genere_op} {doc_id}")
        quando = adesso()
        self.arch.piano_documento(piano, area_da, doc_id, area_a, campi, "archiviato", persona, quando, uid,
                                  genere_op, dettagli, serie_esplicita=serie_esplicita)
        self._proposte_superate(piano, persona, doc_id, quando, uid)
        indice.esegui(self.indici, self.radice, piano)

    def _campi_entita(self, persona, campi):
        """Se i campi indicano un'entità, ne aggiungono il nome (e tolgono il tema); torna l'area dell'entità."""
        if campi.get("entita_id"):
            area_e, e = self._entita(persona, campi["entita_id"])
            campi["entita_id"], campi["entita"], campi["tema"] = e["id"], e["nome"], None
            return area_e
        if campi.get("tema"):
            campi["entita_id"], campi["entita"] = None, None
        return None

    # ------------------------------------------------------------ annunci

    def annuncia_invio(self, persona, a, uid):
        sha = str(a.get("sha256") or "").lower()
        if len(sha) != 64:
            raise Rifiuto("Impronta mancante")
        path = self.arch.annunci_path
        annunci = nas.leggi_json(path, {}) or {}
        annunci[sha] = {"nome": a.get("nome"), "byte": a.get("byte"), "origine": a.get("origine"),
                        "dispositivo": a.get("dispositivo") or "", "pratica": a.get("pratica"), "utente": persona,
                        "il": adesso()}
        nas.scrivi_json(path, annunci)

    def _dimentica_annunci(self):
        path = self.arch.annunci_path
        annunci = nas.leggi_json(path, {}) or {}
        limite = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=GIORNI_ANNUNCI)).strftime("%Y-%m-%dT%H:%M:%SZ")
        tenuti = {k: v for k, v in annunci.items() if (v.get("il") or "") >= limite}
        if len(tenuti) != len(annunci):
            nas.scrivi_json(path, tenuti)

    # ------------------------------------------------------------ proposte

    def _proposta(self, persona, proposta_id):
        r = self.indici.uno(persona, "SELECT * FROM proposte WHERE id = ?", (proposta_id,))
        if not r:
            raise Rifiuto("Proposta non trovata")
        r = dict(r)
        if r["stato"] != "in_attesa":
            raise Rifiuto("Proposta già risolta")
        return r, json.loads(r["dati"] or "{}")

    def _documenti_proposta(self, persona, proposta_id):
        return [d for (d,) in self.indici.tutti(persona, "SELECT doc_id FROM proposte_documenti WHERE proposta_id = ?"
                                                         " ORDER BY doc_id", (proposta_id,))]

    def _aggiungi_indizi(self, con, entita_id, indizi, fonte, quando):
        aggiunti, saltati = 0, []
        for i in indizi:
            genere, valore = i.get("genere"), str(i.get("valore") or "").strip()
            if not genere or not valore:
                continue
            norm = E.normalizza(genere, valore)
            forza = E.forza_di(genere)
            if con.execute("SELECT 1 FROM indizi WHERE entita_id = ? AND genere = ? AND valore_norm = ?",
                           (entita_id, genere, norm)).fetchone():
                continue
            altra = con.execute("SELECT e.nome FROM indizi i JOIN entita e ON e.id = i.entita_id WHERE i.genere = ? "
                                "AND i.valore_norm = ? AND i.forza = 'forte' AND i.stato = 'confermato'",
                                (genere, norm)).fetchone() if forza == "forte" else None
            if altra:
                saltati.append(f"{genere.upper()} {valore} è già di {altra[0]}")
                continue
            con.execute("INSERT INTO indizi (id, entita_id, genere, valore, valore_norm, forza, stato, fonte_doc_id, "
                        "aggiunto_il) VALUES (?,?,?,?,?,?,'confermato',?,?)",
                        (self.indici.nuovo_id(), entita_id, genere, valore, norm, forza, fonte, quando))
            aggiunti += 1
        return aggiunti, saltati

    def conferma_proposta(self, persona, a, uid):
        prop, dati = self._proposta(persona, a.get("proposta_id"))
        modifiche = a.get("modifiche") or {}
        quando = adesso()
        docs = self._documenti_proposta(persona, prop["id"])
        genere = prop["genere"]
        messaggi = []
        campi_extra = dict(modifiche.get("campi") or {})
        entita_scelta = None    # (area, id, nome)

        if genere in ("nuova_entita", "indizio"):
            if genere == "nuova_entita":
                nome = (modifiche.get("nome") or dati.get("nome") or "").strip()
                area = modifiche.get("area") or dati.get("area") or nas.COMUNE
                if not nome:
                    raise Rifiuto("Manca il nome dell'entità")
                if area not in self.arch.aree_visibili(persona):
                    raise Rifiuto("Area non permessa")
                with self.indici.transazione(area) as con:
                    r = con.execute("SELECT id, stato FROM entita WHERE area = ? AND nome = ? COLLATE NOCASE",
                                    (area, nome)).fetchone()
                    if r:
                        eid = r["id"]
                        con.execute("UPDATE entita SET stato = 'confermata', confermata_il = ?, confermata_da = ? "
                                    "WHERE id = ? AND stato <> 'confermata'", (quando, persona, eid))
                    else:
                        eid = self.indici.nuovo_id()
                        g = dati.get("genere") if dati.get("genere") in ("casa", "auto", "persona", "conto") \
                            else "altro"
                        con.execute(*ins("entita", {"id": eid, "nome": nome, "genere": g, "area": area,
                                                    "stato": "confermata", "titolare": 0, "creata_il": quando,
                                                    "confermata_il": quando, "confermata_da": persona, "note": ""}))
                    _n, saltati = self._aggiungi_indizi(con, eid, dati.get("indizi") or [], docs[0] if docs else None,
                                                        quando)
                    con.execute(*self._registra(area, persona, "entita", None,
                                                {"entita_id": eid, "nome": nome, "proposta_id": prop["id"]},
                                                uid, quando))
            else:
                area, e = self._entita(persona, dati.get("entita_id"))
                eid, nome = e["id"], e["nome"]
                with self.indici.transazione(area) as con:
                    _n, saltati = self._aggiungi_indizi(con, eid, dati.get("indizi") or [], docs[0] if docs else None,
                                                        quando)
            messaggi += saltati
            entita_scelta = (area, eid, nome)
        elif genere == "area":
            area = modifiche.get("area") or dati.get("area_proposta")
            if area not in self.arch.aree_visibili(persona):
                raise Rifiuto("Area non permessa")
        elif genere == "classificazione":
            campi_extra = {**(dati.get("campi") or {}), **campi_extra}
            area = modifiche.get("area") or dati.get("area")   # dati["area"]: l'area proposta (fase 2)
        else:
            raise Rifiuto("Non ancora disponibile")

        archiviati = rimasti = 0
        decisi = []
        for doc_id in docs:
            area_d, doc = self.indici.trova_documento(doc_id, self.arch.aree_visibili(persona))
            if not doc or doc["stato"] != "da_confermare":
                continue
            campi = {k: v for k, v in campi_extra.items() if k in CAMPI_SCHEDA}
            if entita_scelta:
                campi.update({"entita_id": entita_scelta[1], "entita": entita_scelta[2], "tema": None})
                area_a = entita_scelta[0]
            else:
                area_e = self._campi_entita(persona, campi)
                area_a = area_e or area or (doc["area"] if genere != "area" else area)
            prova = {**dict(doc), **campi}
            if not self._completa(prova):
                rimasti += 1
                continue
            if area_a == nas.COMUNE or area_a == persona:
                if genere in ("classificazione", "area"):
                    campi["classificato_da"] = "utente"     # dove va l'ha deciso l'utente: insegna (imparate.py)
                    decisi.append(doc_id)
                self._archivia(persona, area_d, doc_id, area_a, campi, uid, "proposta",
                               {"proposta_id": prop["id"]},
                               serie_esplicita="serie" in (modifiche.get("campi") or {}))
                archiviati += 1
            else:
                rimasti += 1
        stato = "corretta" if modifiche else "confermata"
        with self.indici.transazione(persona) as con:
            con.execute(*upd("proposte", {"stato": stato, "risposta": come_json(modifiche or {"conferma": True}),
                                          "risolta_il": quando, "richiesta_uid": uid}, "id = ?", [prop["id"]]))
        if rimasti:
            messaggi.append(f"{rimasti} documenti restano in Da confermare")
        simili = self._proponi_simili(persona, decisi, uid)
        if simili:
            messaggi.append(f"{simili} documenti simili in Da confermare hanno una proposta pronta")
        return "; ".join(messaggi) or None

    def rifiuta_proposta(self, persona, a, uid):
        prop, _dati = self._proposta(persona, a.get("proposta_id"))
        with self.indici.transazione(persona) as con:
            con.execute(*upd("proposte", {"stato": "rifiutata", "risposta": come_json({"motivo": a.get("motivo")}),
                                          "risolta_il": adesso(), "richiesta_uid": uid}, "id = ?", [prop["id"]]))

    # ------------------------------------------------------------ scheda e area

    def _puo_gestire(self, persona, area):
        if area not in (nas.COMUNE, persona):
            raise Rifiuto("Documento non trovato")

    def correggi_scheda(self, persona, a, uid):
        area, doc = self._documento(persona, a.get("doc_id"))
        self._puo_gestire(persona, area)
        if doc["stato"] == "eliminato":
            raise Rifiuto("Il documento è eliminato")
        campi = {k: v for k, v in (a.get("campi") or {}).items() if k in CAMPI_SCHEDA}
        if "parole_chiave" in campi and not isinstance(campi["parole_chiave"], str):
            campi["parole_chiave"] = come_json(campi["parole_chiave"])
        if campi.get("data_documento"):
            campi["data_incerta"] = 0
        area_e = self._campi_entita(persona, campi)
        campi["classificato_da"] = "utente"
        prova = {**doc, **campi}
        quando = adesso()
        piano = Piano(f"richiesta {uid}: correggi {doc['id']}")
        if doc["stato"] == "archiviato" or self._completa(prova):
            area_a = area_e or (area if doc["stato"] == "archiviato" else
                                (nas.COMUNE if area == persona and prova.get("entita_id") is None and
                                 self._tema_di_famiglia(prova.get("tema")) else area))
            self.arch.piano_documento(piano, area, doc["id"], area_a, campi, "archiviato", persona, quando, uid,
                                      "correggi", serie_esplicita="serie" in campi)
        else:
            self.arch.piano_documento(piano, area, doc["id"], area, campi, "da_confermare", persona, quando, uid,
                                      "correggi")
        self._proposte_superate(piano, persona, doc["id"], quando, uid)
        if doc["stato"] == "da_confermare" and self._completa(prova):
            for p in self.indici.tutti(persona, "SELECT proposta_id FROM proposte_documenti WHERE doc_id = ?",
                                       (doc["id"],)):
                piano.sql(persona, upd("proposte", {"stato": "superata", "risolta_il": quando, "richiesta_uid": uid},
                                       "id = ? AND stato = 'in_attesa'", [p[0]]))
        indice.esegui(self.indici, self.radice, piano)
        simili = self._proponi_simili(persona, [doc["id"]], uid)
        if simili:
            return f"{simili} documenti simili in Da confermare hanno una proposta pronta"
        return None

    @staticmethod
    def _tema_di_famiglia(tema):
        import regole
        return any(t.tema == tema and t.area == "famiglia" for t in regole.TIPI if t.tema)

    def sposta_area(self, persona, a, uid):
        area, doc = self._documento(persona, a.get("doc_id"))
        dest = a.get("area")
        if dest not in (nas.COMUNE, persona):
            raise Rifiuto("Area non permessa")
        if dest == area:
            return "Il documento è già in quell'area"
        if area == nas.COMUNE and doc["mittente"] != persona:
            raise Rifiuto("Solo chi ha mandato il documento può spostarlo nella sua area privata")
        if doc["stato"] != "archiviato":
            raise Rifiuto("Il documento non è archiviato")
        piano = Piano(f"richiesta {uid}: sposta {doc['id']} in {dest}")
        self.arch.piano_documento(piano, area, doc["id"], dest, {}, "archiviato", persona, adesso(), uid, "sposta")
        indice.esegui(self.indici, self.radice, piano)

    # ------------------------------------------------------------ categorie nuove e documenti simili

    def riclassifica(self, persona, a, uid):
        """Una serie di documenti scelti dall'utente (anche di serie diverse) va in una categoria, magari nuova:
        `destinazione` = {"tema": "Salute"} o {"entita_id": …}, `serie` = "Fisioterapia", `tipo` e `area` se servono.
        Ogni documento si sposta e si rinomina con il suo piano; le operazioni hanno lo stesso `gruppo` e un
        annulla_operazione su una di esse annulla tutto il gruppo. I documenti diventano scelte dell'utente: quelli
        dello stesso emittente e tipo che arriveranno andranno nella categoria nuova (imparate.py)."""
        ids = a.get("doc_ids")
        if not isinstance(ids, list) or not ids:
            raise Rifiuto("Nessun documento scelto")
        if len(ids) > MASSIMO_RICLASSIFICA:
            raise Rifiuto(f"Troppi documenti in una volta (al massimo {MASSIMO_RICLASSIFICA})")
        dest = a.get("destinazione") or {}
        base = {}
        if dest.get("entita_id"):
            area_e, e = self._entita(persona, dest["entita_id"])
            if area_e not in (nas.COMUNE, persona) or e["titolare"]:
                raise Rifiuto("Entità non trovata")
            base["entita_id"] = e["id"]
        elif str(dest.get("tema") or "").strip():
            base["tema"] = nas.pulisci_nome(str(dest["tema"]).strip())
        else:
            raise Rifiuto("Manca la destinazione: un tema o un'entità")
        if a.get("serie") is not None:
            serie = str(a["serie"]).strip()
            base["serie"] = nas.pulisci_nome(serie) if serie else None    # "": nessuna serie, direttamente nel tema
        if str(a.get("tipo") or "").strip():
            base["tipo"] = nas.pulisci_nome(str(a["tipo"]).strip())
        area_chiesta = a.get("area")
        if area_chiesta is not None and area_chiesta not in (nas.COMUNE, persona):
            raise Rifiuto("Area non permessa")
        docs = []
        for doc_id in ids:          # prima tutti i controlli: o si sposta il gruppo, o niente
            area, doc = self._documento(persona, doc_id)
            self._puo_gestire(persona, area)
            if doc["stato"] == "eliminato":
                raise Rifiuto(f"Il documento {doc['id']} è eliminato")
            docs.append((area, doc))
        quando = adesso()
        dettagli = {"gruppo": uid, "riclassifica": len(docs)}
        spostati, rimasti = [], 0
        for area, doc in docs:
            campi = dict(base)
            area_e = self._campi_entita(persona, campi)
            campi["classificato_da"] = "utente"
            prova = {**doc, **campi}
            piano = Piano(f"richiesta {uid}: riclassifica {doc['id']}")
            if self._completa(prova):
                area_a = area_e or area_chiesta or (area if doc["stato"] == "archiviato" else (
                    nas.COMUNE if self._tema_di_famiglia(prova.get("tema")) else area))
                self.arch.piano_documento(piano, area, doc["id"], area_a, campi, "archiviato", persona, quando, uid,
                                          "correggi", dettagli, serie_esplicita="serie" in base)
                spostati.append(doc["id"])
            else:      # senza tipo resta in Da confermare, con la scheda già sistemata
                self.arch.piano_documento(piano, area, doc["id"], area, campi, "da_confermare", persona, quando, uid,
                                          "correggi", dettagli)
                rimasti += 1
            self._proposte_superate(piano, persona, doc["id"], quando, uid)
            if doc["stato"] == "da_confermare" and self._completa(prova):
                for (pid,) in self.indici.tutti(persona, "SELECT proposta_id FROM proposte_documenti WHERE doc_id = ?",
                                                (doc["id"],)):
                    piano.sql(persona, upd("proposte", {"stato": "superata", "risolta_il": quando,
                                                        "richiesta_uid": uid}, "id = ? AND stato = 'in_attesa'", [pid]))
            indice.esegui(self.indici, self.radice, piano)
        messaggi = [f"{len(spostati)} documenti spostati"]
        if rimasti:
            messaggi.append(f"{rimasti} senza tipo restano in Da confermare")
        simili = self._proponi_simili(persona, spostati, uid)
        if simili:
            messaggi.append(f"{simili} documenti simili in Da confermare hanno una proposta pronta")
        return "; ".join(messaggi)

    def _proponi_simili(self, persona, doc_ids, uid):
        """Dopo una scelta dell'utente sui documenti `doc_ids`: quelli in Da confermare dello stesso emittente e di
        un tipo compatibile ricevono una proposta pronta («come gli altri»), da confermare con un tocco. Non si
        spostano da soli (decisione dell'utente: «nuovi da soli, attesa propone»). Torna quante proposte ha fatto."""
        esempi = []
        for area in self.arch.aree_visibili(persona):
            esempi += E.esempi_di(self.indici.con[area], doc_ids)
        regole_ = imparate.regole_da(esempi)
        if not regole_:
            return 0
        quando = adesso()
        n = 0
        for mitt in nas.PERSONE:
            for d in self.indici.tutti(mitt, "SELECT * FROM documenti WHERE stato = 'da_confermare'"):
                d = dict(d)
                if d["id"] in doc_ids:
                    continue
                r = imparate.trova(regole_, d["emittente_breve"] or d["emittente"], d["tipo"], (nas.COMUNE, mitt))
                if r and self._proposta_simile(mitt, d, r, uid, quando):
                    n += 1
        return n

    def _proposta_simile(self, mitt, d, r, uid, quando):
        """La proposta «come gli altri» per il documento `d` (in Da confermare di `mitt`), se gli indizi non dicono
        altro. Le sue proposte in attesa lasciano il posto a questa."""
        vecchie = [dict(p) for p in self.indici.tutti(
            mitt, "SELECT p.* FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = p.id WHERE pd.doc_id = ? "
                  "AND p.stato = 'in_attesa'", (d["id"],))]
        motivo = "confidenza_bassa"
        for p in vecchie:
            dp = json.loads(p["dati"] or "{}")
            if p["genere"] in ("area", "indizio") or dp.get("motivo") == "indizi_in_conflitto":
                return False      # un'altra persona, un indizio da confermare, un conflitto: resta la domanda vera
            motivo = dp.get("motivo") or motivo
        campi = {"tipo": r.tipo, "serie": r.serie}
        if r.entita_id:
            e = None
            for area in (nas.COMUNE, mitt):
                e = self.indici.uno(area, "SELECT * FROM entita WHERE id = ? AND stato <> 'dismessa'", (r.entita_id,))
                if e:
                    break
            if not e:
                return False
            suoi = {i[0] for i in self.indici.tutti(e["area"], "SELECT valore_norm FROM indizi WHERE entita_id = ? "
                                                               "AND stato = 'confermato'", (e["id"],))}
            for c in self.indici.tutti(mitt, "SELECT genere, valore FROM codici WHERE doc_id = ?", (d["id"],)):
                if c["genere"] in imparate.CODICI_CASA and E.normalizza(c["genere"], c["valore"]) not in suoi:
                    return False
            campi["entita_id"] = e["id"]
            area, nome_e, tema = e["area"], e["nome"], None
        else:
            campi["tema"] = r.tema
            area, nome_e, tema = r.area, None, r.tema
        for p in vecchie:
            dp = json.loads(p["dati"] or "{}")
            if dp.get("simile_a") and dp.get("campi") == campi and dp.get("area") == area:
                return False      # c'è già la stessa proposta
        f = self.indici.uno(mitt, "SELECT estensione FROM file WHERE doc_id = ? ORDER BY ruolo = 'principale' DESC",
                            (d["id"],))
        cart, nome = self.arch.destinazione({**d, **campi}, area, nome_e, tema, f["estensione"] if f else "pdf")
        piano = Piano(f"richiesta {uid}: proposta come i simili per {d['id']}")
        for p in vecchie:
            altri = self.indici.uno(mitt, "SELECT count(*) FROM proposte_documenti WHERE proposta_id = ? AND "
                                          "doc_id <> ?", (p["id"], d["id"]))[0]
            if altri:   # la proposta vale anche per altri documenti: questo ne esce
                piano.sql(mitt, "DELETE FROM proposte_documenti WHERE proposta_id = ? AND doc_id = ?",
                          [p["id"], d["id"]])
            else:
                piano.sql(mitt, upd("proposte", {"stato": "superata", "risolta_il": quando, "richiesta_uid": uid},
                                    "id = ?", [p["id"]]))
        pid = self.indici.nuovo_id()
        chi = d["emittente_breve"] or d["emittente"]
        piano.sql(mitt, *ins("proposte", {
            "id": pid, "genere": "classificazione", "stato": "in_attesa", "per": mitt,
            "domanda": f"Come gli altri documenti di {chi}: {r.tipo} in {r.dove()}?",
            "dati": come_json({"campi": campi, "area": area, "percorso": f"{cart}/{nome}", "motivo": motivo,
                               "simile_a": r.doc_id}), "creata_il": quando}))
        piano.sql(mitt, "INSERT OR IGNORE INTO proposte_documenti (proposta_id, doc_id) VALUES (?, ?)", [pid, d["id"]])
        indice.esegui(self.indici, self.radice, piano)
        return True

    # ------------------------------------------------------------ eliminare e ripristinare

    def _nel_cestino(self, rel):
        cest = nas.cestino_di(self.radice, rel)
        cart, nome = cest.rsplit("/", 1)
        return f"{cart}/{nas.nome_libero(nas.assoluto(self.radice, cart), nome)}"

    def elimina_documento(self, persona, a, uid):
        area, doc = self._documento(persona, a.get("doc_id"))
        self._puo_gestire(persona, area)
        if doc["stato"] == "eliminato":
            return "Già eliminato"
        quando = adesso()
        piano = Piano(f"richiesta {uid}: elimina {doc['id']}")
        files = self.indici.tutti(area, "SELECT id, percorso FROM file WHERE doc_id = ?", (doc["id"],))
        mosse = []
        for f in files:
            dest = self._nel_cestino(f["percorso"])
            piano.sposta(f["percorso"], dest)
            mosse.append((f["id"], f["percorso"], dest))
        piano.sql(area, upd("documenti", {"stato": "eliminato", "eliminato_il": quando, "aggiornato_il": quando},
                            "id = ?", [doc["id"]]))
        for i, (fid, da, a_) in enumerate(mosse):
            piano.sql(area, *self._registra(area, persona, "elimina", doc["id"],
                                            {"stato": [doc["stato"], "eliminato"]} if i == 0 else
                                            {"insieme_a": mosse[0][0]}, uid, quando, 1, fid, da, a_))
        self._proposte_superate(piano, persona, doc["id"], quando, uid)
        indice.esegui(self.indici, self.radice, piano)

    def elimina_definitivo(self, persona, a, uid):
        """Elimina per sempre (decisione del 9/12): il file (e i suoi duplicati in Duplicati) va nel `#recycle` del
        NAS e lì resta; dall'indice spariscono subito scheda, testo, codici, anteprime, proposte, promemoria e la
        storia delle operazioni del documento, in tutte le aree. In `arrivi` resta solo la riga con esito
        `eliminato`. Le revisioni pubblicate prima vengono cancellate dopo la prossima pubblicazione (`purga`).
        Non si annulla: la doppia conferma la chiede il client."""
        area, doc = self._documento(persona, a.get("doc_id"))
        self._puo_gestire(persona, area)
        doc_id, quando = doc["id"], adesso()
        piano = Piano(f"richiesta {uid}: elimina per sempre {doc_id}")
        files = [dict(f) for f in self.indici.tutti(area, "SELECT id, percorso, anteprima FROM file WHERE doc_id = ?",
                                                    (doc_id,))]
        nel_cestino = f"{nas.CESTINO}/"
        for f in files:
            if not f["percorso"].startswith(nel_cestino) and os.path.exists(nas.assoluto(self.radice, f["percorso"])):
                piano.sposta(f["percorso"], self._nel_cestino(f["percorso"]))
        fids = [f["id"] for f in files]
        segni = ",".join("?" * len(fids)) or "NULL"
        for ar in nas.AREE:
            piano.sql(ar, "DELETE FROM proposte WHERE id IN (SELECT proposta_id FROM proposte_documenti WHERE "
                          "doc_id = ?)", [doc_id])
        for p in nas.PERSONE:
            for r in self.indici.tutti(p, "SELECT percorso FROM arrivi WHERE esito = 'duplicato' AND doc_id = ? AND "
                                          "percorso IS NOT NULL", (doc_id,)):
                if os.path.exists(nas.assoluto(self.radice, r["percorso"])):
                    piano.sposta(r["percorso"], self._nel_cestino(r["percorso"]))
            piano.sql(p, upd("arrivi", {"esito": "eliminato", "doc_id": None, "doc_area": None, "file_id": None,
                                        "percorso": None, "messaggio": "Eliminato definitivamente",
                                        "aggiornato_il": quando},
                             f"doc_id = ? OR file_id IN ({segni})", [doc_id, *fids]))
        for ar in nas.AREE:
            piano.sql(ar, "DELETE FROM promemoria WHERE doc_id = ?", [doc_id])
            piano.sql(ar, "UPDATE indizi SET fonte_doc_id = NULL WHERE fonte_doc_id = ?", [doc_id])
            piano.sql(ar, "UPDATE operazioni SET annullata_da = NULL WHERE annullata_da IN (SELECT id FROM operazioni "
                          "WHERE doc_id = ?)", [doc_id])
            piano.sql(ar, "DELETE FROM operazioni WHERE doc_id = ?", [doc_id])
        piano.sql(area, "DELETE FROM documenti WHERE id = ?", [doc_id])    # file, testi, codici: a cascata
        if doc.get("serie_id"):
            piano.sql(area, *archivista.serie_vuota(doc["serie_id"]))
        piano.sql(area, *self._registra(area, persona, "elimina", doc_id, {"definitivo": True}, uid, quando, 0))
        prima = {ar: self.indici.con[ar].total_changes for ar in nas.AREE}
        indice.esegui(self.indici, self.radice, piano)
        toccate = [ar for ar in nas.AREE if self.indici.con[ar].total_changes != prima[ar]]
        for f in files:
            if f["anteprima"]:
                for mini in (False, True):
                    try:
                        os.remove(self.arch.abs(archivista.anteprima_rel(area, f["id"], mini)))
                    except OSError:
                        pass
        for ar in toccate:
            self.indici.dimentica(ar)
        self.purga.update(toccate)
        log(f"requests: document {doc_id} deleted for good by {persona}")

    def _ripristina(self, persona, area, doc, uid, quando, genere_op="ripristina"):
        """Riporta i file di un documento eliminato dal cestino al loro posto (o con un nome libero)."""
        ops = self.indici.tutti(area, "SELECT * FROM operazioni WHERE doc_id = ? AND genere = 'elimina' AND "
                                      "annullata_da IS NULL AND file_id IN (SELECT id FROM file WHERE doc_id = ?) "
                                      "ORDER BY id DESC", (doc["id"], doc["id"]))
        ultima = {}
        for o in ops:
            ultima.setdefault(o["file_id"], o)
        if not ultima:
            raise Rifiuto("Non trovo dove è stato messo il file")
        piano = Piano(f"richiesta {uid}: ripristina {doc['id']}")
        stato_prima = "archiviato"
        for o in ultima.values():
            d = json.loads(o["dettagli"] or "{}")
            if d.get("stato"):
                stato_prima = d["stato"][0]
        for fid, o in ultima.items():
            if not os.path.exists(nas.assoluto(self.radice, o["a"])):
                raise Rifiuto("Il file non è più nel cestino del NAS")
            cart, nome = o["da"].rsplit("/", 1)
            dest = f"{cart}/{nas.nome_libero(nas.assoluto(self.radice, cart), nome)}"
            piano.sposta(o["a"], dest)
            piano.sql(area, upd("file", {"percorso": dest}, "id = ?", [fid]))
            registra = self._registra(area, persona, genere_op, doc["id"], {"stato": ["eliminato", stato_prima]},
                                      uid, quando, 0, fid, o["a"], dest)
            piano.sql(area, *registra)
            piano.sql(area, upd("operazioni", {"annullata_da": registra[1][0]}, "id = ?", [o["id"]]))
        piano.sql(area, upd("documenti", {"stato": stato_prima, "eliminato_il": None, "aggiornato_il": quando},
                            "id = ?", [doc["id"]]))
        indice.esegui(self.indici, self.radice, piano)

    def ripristina_documento(self, persona, a, uid):
        area, doc = self._documento(persona, a.get("doc_id"))
        self._puo_gestire(persona, area)
        if doc["stato"] != "eliminato":
            return "Il documento non è eliminato"
        limite = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=GIORNI_CESTINO)).strftime("%Y-%m-%dT%H:%M:%SZ")
        if (doc["eliminato_il"] or "") < limite:
            raise Rifiuto("Eliminato da più di 30 giorni")
        self._ripristina(persona, area, doc, uid, adesso())

    def elimina_copia(self, persona, a, uid):
        area, f = self._file(persona, a.get("file_id"))
        self._puo_gestire(persona, area)
        if f["ruolo"] != "copia":
            raise Rifiuto("Si possono eliminare solo le copie")
        quando = adesso()
        testo = self.indici.uno(area, "SELECT testo FROM testi WHERE file_id = ?", (f["id"],))
        dest = self._nel_cestino(f["percorso"])
        piano = Piano(f"richiesta {uid}: elimina copia {f['id']}")
        piano.sposta(f["percorso"], dest)
        piano.sql(area, "DELETE FROM file WHERE id = ?", [f["id"]])
        piano.sql(area, *self._registra(area, persona, "elimina", f["doc_id"],
                                        {"copia": f, "testo": testo[0] if testo else None}, uid, quando, 1, f["id"],
                                        f["percorso"], dest))
        indice.esegui(self.indici, self.radice, piano)

    # ------------------------------------------------------------ nomi

    def rinomina_entita(self, persona, a, uid):
        area, e = self._entita(persona, a.get("entita_id"))
        self._puo_gestire(persona, area)
        nome = nas.pulisci_nome(str(a.get("nome") or "").strip())
        if not nome:
            raise Rifiuto("Nome vuoto")
        if self.indici.uno(area, "SELECT 1 FROM entita WHERE area = ? AND nome = ? COLLATE NOCASE AND id <> ?",
                           (area, nome, e["id"])):
            raise Rifiuto(f"C'è già un'entità che si chiama {nome}")
        quando = adesso()
        with self.indici.transazione(area) as con:
            con.execute("UPDATE entita SET nome = ? WHERE id = ?", (nome, e["id"]))
            con.execute(*self._registra(area, persona, "entita", None, {"entita_id": e["id"],
                                                                        "nome": [e["nome"], nome]}, uid, quando))
        for area_d in self.arch.aree_visibili(persona):
            for (doc_id,) in self.indici.tutti(area_d, "SELECT id FROM documenti WHERE entita_id = ? AND stato = "
                                                       "'archiviato'", (e["id"],)):
                piano = Piano(f"richiesta {uid}: rinomina entità, documento {doc_id}")
                self.arch.piano_documento(piano, area_d, doc_id, area_d, {"entita": nome}, "archiviato", persona,
                                          quando, uid, "rinomina")
                indice.esegui(self.indici, self.radice, piano)

    def ripristina_nome_originale(self, persona, a, uid):
        area, f = self._file(persona, a.get("file_id"))
        self._puo_gestire(persona, area)
        cart, attuale = f["percorso"].rsplit("/", 1)
        if attuale.lower() == f["nome_originale"].lower():
            return "Ha già il nome originale"
        dest = f"{cart}/{nas.nome_libero(nas.assoluto(self.radice, cart), f['nome_originale'])}"
        quando = adesso()
        piano = Piano(f"richiesta {uid}: nome originale {f['id']}")
        piano.sposta(f["percorso"], dest)
        piano.sql(area, upd("file", {"percorso": dest, "nome_scelto": 1}, "id = ?", [f["id"]]))
        for persona_a in nas.PERSONE:
            piano.sql(persona_a, upd("arrivi", {"percorso": dest, "aggiornato_il": quando}, "file_id = ?", [f["id"]]))
        piano.sql(area, *self._registra(area, persona, "rinomina", f["doc_id"], {"nome_scelto": [0, 1]}, uid, quando, 1,
                                        f["id"], f["percorso"], dest))
        indice.esegui(self.indici, self.radice, piano)

    # ------------------------------------------------------------ annullare

    def annulla_operazione(self, persona, a, uid):
        op = area = None
        for ar in self.arch.aree_visibili(persona):
            r = self.indici.uno(ar, "SELECT * FROM operazioni WHERE id = ?", (a.get("operazione_id"),))
            if r:
                op, area = dict(r), ar
                break
        if not op:
            raise Rifiuto("Operazione non trovata")
        self._puo_gestire(persona, area)
        if not op["annullabile"]:
            raise Rifiuto("Questa operazione non si può annullare")
        if op["annullata_da"]:
            raise Rifiuto("Già annullata")
        d = json.loads(op["dettagli"] or "{}")
        if "insieme_a" in d:
            raise Rifiuto("Annulla l'operazione principale")
        quando = adesso()
        if op["genere"] == "elimina" and "copia" in d:
            f = d["copia"]
            if not os.path.exists(nas.assoluto(self.radice, op["a"])):
                raise Rifiuto("Il file non è più nel cestino del NAS")
            cart, nome = op["da"].rsplit("/", 1)
            dest = f"{cart}/{nas.nome_libero(nas.assoluto(self.radice, cart), nome)}"
            f["percorso"] = dest
            nuova = self.indici.nuovo_id()
            piano = Piano(f"richiesta {uid}: annulla {op['id']}")
            piano.sposta(op["a"], dest)
            piano.sql(area, "DELETE FROM file WHERE id = ?", [f["id"]])
            piano.sql(area, *ins("file", f))
            if d.get("testo") is not None:
                piano.sql(area, *ins("testi", {"file_id": f["id"], "testo": d["testo"]}))
            piano.sql(area, "INSERT INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli, "
                            "richiesta_uid, annullabile) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                      [nuova, quando, persona, "annulla", op["doc_id"], f["id"], op["a"], dest,
                       come_json({"annulla": op["id"]}), uid])
            piano.sql(area, upd("operazioni", {"annullata_da": nuova}, "id = ?", [op["id"]]))
            indice.esegui(self.indici, self.radice, piano)
            return None
        if op["genere"] == "correggi" and d.get("gruppo"):
            return self._annulla_gruppo(persona, op, d, uid, quando)
        doc_area, doc = self._documento(persona, op["doc_id"])
        if op["genere"] == "elimina":
            if doc["stato"] != "eliminato":
                raise Rifiuto("Il documento non è più eliminato")
            self._ripristina(persona, doc_area, doc, uid, quando, "annulla")
        elif op["genere"] == "rinomina" and op["file_id"] and "nome_scelto" in d:
            f = self.indici.uno(doc_area, "SELECT * FROM file WHERE id = ?", (op["file_id"],))
            if not f or f["percorso"] != op["a"]:
                raise Rifiuto("Il file è stato spostato di nuovo")
            nuova = self.indici.nuovo_id()
            piano = Piano(f"richiesta {uid}: annulla {op['id']}")
            piano.sposta(op["a"], op["da"])
            piano.sql(doc_area, upd("file", {"percorso": op["da"], "nome_scelto": 0}, "id = ?", [op["file_id"]]))
            piano.sql(doc_area, "INSERT INTO operazioni (id, il, chi, genere, doc_id, file_id, da, a, dettagli, "
                                "richiesta_uid, annullabile) VALUES (?,?,?,?,?,?,?,?,?,?,0)",
                      [nuova, quando, persona, "annulla", op["doc_id"], op["file_id"], op["a"], op["da"],
                       come_json({"annulla": op["id"]}), uid])
            piano.sql(doc_area, upd("operazioni", {"annullata_da": nuova}, "id = ?", [op["id"]]))
            indice.esegui(self.indici, self.radice, piano)
        else:
            self._annulla_scheda(persona, area, op, d, uid, quando)

    def _annulla_scheda(self, persona, area, op, d, uid, quando):
        doc_area, doc = self._documento(persona, op["doc_id"])
        # spostamenti, correzioni, conferme, archiviazioni del server: si torna ai campi, all'area e allo
        # stato di prima (i nomi dei file si ricalcolano)
        campi = {k: v[0] for k, v in (d.get("campi") or {}).items() if k in CAMPI_SCHEDA + ("entita",
                                                                                             "classificato_da")}
        area_a = (d.get("area") or [doc_area])[0]
        stato_a = (d.get("stato") or [None])[0] or ("da_confermare" if op["genere"] == "archivia" else
                                                    doc["stato"])
        if stato_a not in ("archiviato", "da_confermare"):
            raise Rifiuto("Questa operazione non si può annullare")
        if stato_a == "da_confermare":
            area_a = doc["mittente"]
        piano = Piano(f"richiesta {uid}: annulla {op['id']}")
        self.arch.piano_documento(piano, doc_area, doc["id"], area_a, campi, stato_a, persona, quando, uid,
                                  "annulla", {"annulla": op["id"]})
        nuova_op = piano.operazioni[0]
        if d.get("proposta_id"):          # la conferma annullata: la domanda torna in attesa
            piano.sql(doc["mittente"], upd("proposte", {"stato": "in_attesa", "risolta_il": None,
                                                        "richiesta_uid": None}, "id = ?", [d["proposta_id"]]))
        rif = nuova_op
        if area != area_a:
            # l'operazione annullata sta in un altro indice: annullata_da deve puntare a una riga dello stesso
            # indice, quindi lì si scrive anche un'operazione 'annulla' che rimanda a quella vera
            rif = self.indici.nuovo_id()
            piano.sql(area, *ins("operazioni", {
                "id": rif, "il": quando, "chi": persona, "genere": "annulla", "doc_id": op["doc_id"],
                "file_id": None, "da": None, "a": None, "richiesta_uid": uid, "annullabile": 0,
                "dettagli": come_json({"annulla": op["id"], "operazione": nuova_op, "area": area_a})}))
        piano.sql(area, "UPDATE operazioni SET annullata_da = ? WHERE id = ? OR (doc_id = ? AND il = ? AND "
                        "genere = ? AND annullata_da IS NULL AND id <> ?)",
                  [rif, op["id"], op["doc_id"], op["il"], op["genere"], rif])
        if stato_a == "da_confermare" and op["genere"] == "archivia":
            pid = self.indici.nuovo_id()
            piano.sql(doc["mittente"], "INSERT OR IGNORE INTO proposte (id, genere, stato, per, domanda, dati, "
                                       "creata_il) VALUES (?,?,'in_attesa',?,?,?,?)",
                      [pid, "classificazione", doc["mittente"], "Archiviazione annullata: dove lo archivio?",
                       come_json({"campi": {k: doc[k] for k in ("tipo", "tema", "serie", "emittente_breve",
                                                                "data_documento") if doc.get(k)},
                                  "percorso": None, "motivo": "confidenza_bassa"}), quando])
            piano.sql(doc["mittente"], "INSERT OR IGNORE INTO proposte_documenti (proposta_id, doc_id) "
                                       "VALUES (?, ?)", [pid, doc["id"]])
        indice.esegui(self.indici, self.radice, piano)

    def _annulla_gruppo(self, persona, op, d, uid, quando):
        """Una riclassificazione si annulla tutta insieme: ogni documento del gruppo torna com'era."""
        ops = []
        for ar in self.arch.aree_visibili(persona):
            for o in self.indici.tutti(ar, "SELECT * FROM operazioni WHERE richiesta_uid = ? AND genere = 'correggi' "
                                           "AND annullabile = 1 AND annullata_da IS NULL ORDER BY id",
                                       (op["richiesta_uid"],)):
                do = json.loads(o["dettagli"] or "{}")
                if do.get("gruppo") == d["gruppo"] and "insieme_a" not in do:
                    ops.append((ar, dict(o), do))
        for ar, o, do in ops:
            self._annulla_scheda(persona, ar, o, do, uid, quando)
        return f"{len(ops)} documenti tornati com'erano"

    # ------------------------------------------------------------ promemoria

    def promemoria_salva(self, persona, a, uid):
        p = a.get("promemoria") or {}
        if not p.get("uid") or not p.get("quando") or p.get("testo") is None:
            raise Rifiuto("Promemoria incompleto")
        area = persona
        if p.get("doc_id"):
            area, _doc = self._documento(persona, p["doc_id"])
        vecchio = self.indici.uno(area, "SELECT utente, creato_il FROM promemoria WHERE uid = ?", (p["uid"],))
        if vecchio and area != nas.COMUNE and vecchio["utente"] != persona:
            raise Rifiuto("Promemoria non trovato")
        quando = adesso()
        riga = {"uid": str(p["uid"]), "utente": vecchio["utente"] if vecchio else persona,
                "doc_id": p.get("doc_id"), "doc_area": area if p.get("doc_id") else None, "quando": p["quando"],
                "testo": str(p["testo"]), "stato": p.get("stato") if p.get("stato") in ("attivo", "fatto", "annullato")
                else "attivo", "origine": p.get("origine") if p.get("origine") in ("utente", "proposta") else "utente",
                "creato_il": vecchio["creato_il"] if vecchio else quando, "aggiornato_il": quando}
        with self.indici.transazione(area) as con:
            con.execute("DELETE FROM promemoria WHERE uid = ?", (riga["uid"],))
            con.execute(*ins("promemoria", riga))
            con.execute(*self._registra(area, persona, "promemoria", riga["doc_id"], {"uid": riga["uid"]}, uid,
                                        quando))

    def promemoria_elimina(self, persona, a, uid):
        for area in self.arch.aree_visibili(persona):
            r = self.indici.uno(area, "SELECT * FROM promemoria WHERE uid = ?", (a.get("uid"),))
            if r:
                if area != nas.COMUNE and r["utente"] != persona:
                    break
                with self.indici.transazione(area) as con:
                    con.execute("DELETE FROM promemoria WHERE uid = ?", (r["uid"],))
                    con.execute(*self._registra(area, persona, "promemoria", r["doc_id"],
                                                {"uid": r["uid"], "eliminato": True}, uid, adesso()))
                return None
        raise Rifiuto("Promemoria non trovato")
