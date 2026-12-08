"""Registro delle entità (entita.md, formato-indice §3): normalizzazione degli indizi, importazione del JSON di
scambio (§3.4) e una vista in sola lettura del registro per il classificatore.

Il registro di un'area sta nel suo indice (tabelle `entita`, `indizi`, `serie`). Per un documento mandato da Marco
si guardano i registri di Famiglia (l'area comune) e di Marco, mai quello di Giulia (come per i duplicati, D7).
Le entità note in partenza (le case, per esempio) vengono dalle impostazioni locali (`registro_iniziale`).
"""

import json
import re
import unicodedata
from dataclasses import dataclass, field

import nas

FORTI = {"pod", "pdr", "utenza_acqua", "utenza_tari", "indirizzo", "targa", "telaio", "codice_fiscale", "iban4",
         "carta4"}
# serie con la sottocartella dell'anno (D4, D12.3)
PERIODICHE = {"bollette luce", "bollette gas", "bollette acqua", "bollette telefono", "f24", "buste paga",
              "estratti conto", "referti", "condominio", "tari"}
TIPO_DI_SERIE = {"bollette luce": "Bolletta luce", "bollette gas": "Bolletta gas", "bollette acqua": "Bolletta acqua",
                 "f24": "F24", "buste paga": "Busta paga", "estratti conto": "Estratto conto", "referti": "Referto",
                 "condominio": "Rate condominio", "contratti": "Contratto", "garanzie": "Garanzia"}
ABBREVIAZIONI = [(r"\bv\.le\b", "viale"), (r"\bv\.", "via "), (r"\bp\.zza\b", "piazza"), (r"\bp\.za\b", "piazza"),
                 (r"\bc\.so\b", "corso"), (r"\bc\.da\b", "contrada"), (r"\bloc\.", "localita "),
                 (r"\bp\.le\b", "piazzale")]


def forza_di(genere):
    return "forte" if genere in FORTI else "debole"


def senza_accenti(s):
    return "".join(ch for ch in unicodedata.normalize("NFKD", s) if not unicodedata.combining(ch))


def semplice(s):
    """minuscolo, senza accenti e punteggiatura, spazi singoli"""
    s = senza_accenti(s).lower()
    s = re.sub(r"[^\w\s]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def parti_indirizzo(valore):
    """'Via del Faro 3, 99002 Città Beta (XB)' -> ('via del faro 3', '99002', 'citta beta')."""
    s = senza_accenti(valore).lower()
    for pat, rep in ABBREVIAZIONI:
        s = re.sub(pat, rep, s)
    cap = re.search(r"\b(\d{5})\b", s)
    comune = ""
    if cap:
        dopo = s[cap.end():]
        dopo = re.sub(r"\(.*", "", dopo)
        comune = semplice(dopo)
        via = s[:cap.start()]
    else:
        via = s
    via = re.sub(r"[^\w\s/]", " ", via)
    via = re.sub(r"\s+", " ", via).strip(" -")
    # la via finisce con il civico: quello che segue (senza CAP: "Via dei Tigli, 12 - Città Alfa") è il comune
    m = re.match(r"^(.*\d+(?: ?[a-z]\b)?(?:/\w+)?)\s+(\D.*)$", via)
    if m and not re.match(r"^(scala|piano|int|interno|sc|p)\b", m.group(2)):
        via = m.group(1)
        if not comune:
            comune = semplice(re.sub(r"\(.*", "", m.group(2)))
    return via, cap.group(1) if cap else "", comune


def normalizza(genere, valore):
    """valore_norm per il confronto (formato-indice §3.1)."""
    v = str(valore).strip()
    if genere in ("pod", "utenza_acqua", "utenza_tari", "polizza", "tessera_sanitaria"):
        return re.sub(r"\s+", "", v).upper()
    if genere == "pdr":
        return re.sub(r"\D", "", v)
    if genere in ("targa", "telaio"):
        return re.sub(r"[\s\-]", "", v).upper()
    if genere == "codice_fiscale":
        return re.sub(r"\s+", "", v).upper()
    if genere in ("iban4", "carta4"):
        return re.sub(r"\D", "", v)[-4:]
    if genere == "indirizzo":
        via, cap, _comune = parti_indirizzo(v)
        return f"{via}|{cap}"
    if genere == "data_nascita":
        m = re.match(r"(\d{1,2})/(\d{1,2})/(\d{4})", v)
        return f"{m.group(3)}-{int(m.group(2)):02d}-{int(m.group(1)):02d}" if m else v
    return semplice(v)


def stesso_indirizzo(a_norm, b_norm):
    """Confronto di due indirizzi normalizzati: la via e il civico devono coincidere; il CAP solo se c'è in tutti e
    due (l'OCR spesso spezza "via" e "CAP città" su due righe)."""
    va, _, ca = a_norm.partition("|")
    vb, _, cb = b_norm.partition("|")
    return va == vb and (not ca or not cb or ca == cb)


# ---------------------------------------------------------------- vista del registro per il classificatore

@dataclass
class Entita:
    id: int
    nome: str
    genere: str
    area: str
    stato: str
    titolare: bool
    indizi: list = field(default_factory=list)   # [(genere, valore, valore_norm, forza, stato)]

    def comuni(self):
        """Comuni dove sta l'entità: dagli indirizzi e dagli indizi 'comune' confermati."""
        out = set()
        for g, v, _n, _f, st in self.indizi:
            if st != "confermato":
                continue
            if g == "indirizzo":
                c = parti_indirizzo(v)[2]
                if c:
                    out.add(c)
            elif g == "comune":
                out.add(semplice(v))
        return out

    def confermati(self, genere=None):
        return [i for i in self.indizi if i[4] == "confermato" and (genere is None or i[0] == genere)]


class Registro:
    """Le entità visibili a un mittente (Famiglia + la sua area) e i titolari di tutte le aree private (servono a
    riconoscere di chi è un documento personale: solo nome e codice fiscale, non i documenti)."""

    def __init__(self, entita, titolari, fornitori, serie=None, esempi=None):
        self.entita = entita            # [Entita] di Famiglia e dell'area del mittente, tranne i titolari
        self.titolari = titolari        # {persona: Entita}
        self.fornitori = fornitori      # nomi brevi degli emittenti visti nelle serie: ['Elettra Energia', …]
        # per il classificatore IA (fase 2): le serie che ci sono già, per riusarne i nomi, e le schede corrette a mano
        # dall'utente, che diventano esempi per i documenti dopo (PIANO, fase 2)
        self.serie = serie or []        # [(area, entità o tema, nome della serie, [fornitori])]
        self.esempi = esempi or []      # [{CAMPI_ESEMPIO}] dei più recenti (anche le regole imparate, imparate.py)

    def per_indizio(self, genere, valore_norm):
        trovate = []
        for e in self.entita:
            if e.stato == "dismessa":
                continue
            for g, _v, n, _f, st in e.indizi:
                if g != genere or st != "confermato":
                    continue
                if (stesso_indirizzo(n, valore_norm) if genere == "indirizzo" else n == valore_norm):
                    trovate.append(e)
                    break
        return trovate

    def per_comune(self, comune, genere="casa"):
        c = semplice(comune)
        return [e for e in self.entita if e.genere == genere and e.stato == "confermata" and c in e.comuni()]

    def note(self, genere="casa"):
        """Entità note solo per nome (stato 'nota', nessun indizio confermato): candidate per una proposta."""
        return [e for e in self.entita if e.genere == genere and e.stato == "nota" and not e.confermati()]

    def per_nome(self, nome):
        n = semplice(nome)
        return next((e for e in self.entita if semplice(e.nome) == n), None)


def carica(con_per_area, aree):
    """Registro dalle connessioni SQLite {area: con}: entità delle `aree`, titolari di tutte le aree."""
    entita, titolari, fornitori, serie, esempi = [], {}, [], [], []
    for area, con in con_per_area.items():
        righe = con.execute("SELECT id, nome, genere, area, stato, titolare FROM entita").fetchall()
        indizi = {}
        for r in con.execute("SELECT entita_id, genere, valore, valore_norm, forza, stato FROM indizi"):
            indizi.setdefault(r[0], []).append(tuple(r[1:]))
        for r in righe:
            e = Entita(r[0], r[1], r[2], r[3], r[4], bool(r[5]), indizi.get(r[0], []))
            if e.titolare:
                titolari[area] = e
            elif area in aree:
                entita.append(e)
        if area in aree:
            for nome_s, tema, nome_e, f in con.execute("SELECT s.nome, s.tema, e.nome, s.fornitori FROM serie s "
                                                       "LEFT JOIN entita e ON e.id = s.entita_id ORDER BY s.id"):
                try:
                    questi = [x for x in json.loads(f) if isinstance(x, str)]
                except ValueError:
                    questi = []
                fornitori += questi
                serie.append((area, nome_e or tema or "", nome_s, questi))
            esempi += [dict(zip(CAMPI_ESEMPIO, r)) for r in con.execute(SQL_ESEMPI)]
    esempi.sort(key=lambda e: e.get("aggiornato_il") or "", reverse=True)
    return Registro(entita, titolari, sorted(set(fornitori), key=len, reverse=True), serie, esempi)


# le schede sistemate dall'utente (esempi per l'IA e regole imparate, imparate.py), con il tipo e l'emittente che
# avevano prima della prima correzione (dall'operazione che li ha cambiati: il classificatore li scriverà ancora così)
CAMPI_ESEMPIO = ("id", "tipo", "serie", "tema", "entita", "entita_id", "emittente_breve", "area", "aggiornato_il",
                 "tipo_prima", "emittente_prima")
SQL_ESEMPIO = (
    "SELECT d.id, d.tipo, d.serie, d.tema, d.entita, d.entita_id, d.emittente_breve, d.area, d.aggiornato_il, "
    "(SELECT json_extract(o.dettagli, '$.campi.tipo[0]') FROM operazioni o WHERE o.doc_id = d.id AND o.chi <> 'server' "
    " AND json_extract(o.dettagli, '$.campi.tipo') IS NOT NULL ORDER BY o.id LIMIT 1), "
    "(SELECT json_extract(o.dettagli, '$.campi.emittente_breve[0]') FROM operazioni o WHERE o.doc_id = d.id "
    " AND o.chi <> 'server' AND json_extract(o.dettagli, '$.campi.emittente_breve') IS NOT NULL ORDER BY o.id LIMIT 1) "
    "FROM documenti d WHERE d.classificato_da = 'utente' AND d.stato = 'archiviato' AND d.tipo IS NOT NULL")
SQL_ESEMPI = SQL_ESEMPIO + " ORDER BY d.aggiornato_il DESC LIMIT 300"


def esempi_di(con, ids):
    """Gli esempi (come in Registro.esempi) di alcuni documenti, se sono stati sistemati dall'utente."""
    ids = list(ids)
    if not ids:
        return []
    return [dict(zip(CAMPI_ESEMPIO, r)) for r in con.execute(SQL_ESEMPIO + f" AND d.id IN ({','.join('?' * len(ids))})",
                                                              ids)]


# ---------------------------------------------------------------- importazione del JSON di scambio (§3.4)

def importa(indici, dati, quando):
    """Aggiunge al registro il contenuto del JSON di scambio. Non cancella niente: un'entità con lo stesso nome nella
    stessa area si completa con gli indizi nuovi. Torna quante entità e quanti indizi ha aggiunto."""
    nuove = nuovi = 0
    for area in nas.AREE:
        blocco = dati.get(area) or {}
        voci = list(blocco.get("entita") or [])
        tit = blocco.get("titolare")
        if tit and tit.get("nome"):
            ind = {"codice_fiscale": [tit["codice_fiscale"]]} if tit.get("codice_fiscale") else {}
            voci.append({"nome": tit["nome"], "genere": "persona", "indizi": ind, "_titolare": True,
                         "stato": "confermata"})
        if not voci:
            continue
        with indici.transazione(area) as con:
            for v in voci:
                ind = {g: [x for x in (vals if isinstance(vals, list) else [vals]) if str(x).strip()]
                       for g, vals in (v.get("indizi") or {}).items()}
                stato = v.get("stato") or ("confermata" if any(ind.values()) else "nota")
                riga = con.execute("SELECT id FROM entita WHERE area = ? AND nome = ? COLLATE NOCASE",
                                   (area, v["nome"])).fetchone()
                if riga:
                    eid = riga[0]
                    if stato == "confermata":
                        con.execute("UPDATE entita SET stato = 'confermata' WHERE id = ? AND stato = 'nota'", (eid,))
                else:
                    eid = indici.nuovo_id()
                    genere = v.get("genere") if v.get("genere") in ("casa", "auto", "persona", "conto") else "altro"
                    con.execute("INSERT INTO entita (id, nome, genere, area, stato, titolare, creata_il, confermata_il,"
                                " note) VALUES (?,?,?,?,?,?,?,?,?)",
                                (eid, v["nome"], genere, area, stato, 1 if v.get("_titolare") else 0, quando,
                                 quando if stato == "confermata" else None, str(v.get("nota") or "")))
                    nuove += 1
                for genere, valori in ind.items():
                    for valore in valori:
                        norm = normalizza(genere, valore)
                        forza = forza_di(genere)
                        if con.execute("SELECT 1 FROM indizi WHERE entita_id = ? AND genere = ? AND valore_norm = ?",
                                       (eid, genere, norm)).fetchone():
                            continue
                        con.execute("INSERT INTO indizi (id, entita_id, genere, valore, valore_norm, forza, stato,"
                                    " fonte_doc_id, aggiunto_il) VALUES (?,?,?,?,?,?,'confermato',NULL,?)",
                                    (indici.nuovo_id(), eid, genere, str(valore), norm, forza, quando))
                        nuovi += 1
                for nome_serie, fornitori in (v.get("serie_note") or {}).items():
                    riga = con.execute("SELECT id, fornitori FROM serie WHERE area = ? AND entita_id = ? AND nome = ?"
                                       " COLLATE NOCASE", (area, eid, nome_serie)).fetchone()
                    if riga:
                        vecchi = json.loads(riga[1])
                        uniti = vecchi + [f for f in fornitori if f not in vecchi]
                        con.execute("UPDATE serie SET fornitori = ? WHERE id = ?",
                                    (json.dumps(uniti, ensure_ascii=False), riga[0]))
                    else:
                        k = nome_serie.lower()
                        con.execute("INSERT INTO serie (id, area, entita_id, tema, nome, tipo, periodica, fornitori,"
                                    " creata_il) VALUES (?,?,?,NULL,?,?,?,?,?)",
                                    (indici.nuovo_id(), area, eid, nome_serie, TIPO_DI_SERIE.get(k),
                                     1 if k in PERIODICHE else 0, json.dumps(list(fornitori), ensure_ascii=False),
                                     quando))
    return nuove, nuovi
