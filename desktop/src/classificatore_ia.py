"""Classificatore ibrido regole + IA locale (fase 2). Stessa interfaccia di regole.py (classificatore.py).

Perché ibrido e non solo IA:
- gli **indizi forti** (POD, PDR, codice fiscale con la correzione dell'OCR, indirizzo di fornitura, comune dell'ente
  dell'F24) e il **confronto con il registro** delle entità sono confronti esatti: le regole li fanno senza errori e
  senza inventare, un modello linguistico può sbagliare una cifra. Restano alle regole, e così l'entità, l'area (D3)
  e le proposte di entità nuove (entita.md);
- **tipo, emittente, date, importi, intestatario, riassunto e parole chiave** sono comprensione del testo: le regole
  li indovinano con parole tipiche e sbagliano spesso sui documenti veri (sul set vero della fase 1 tutti e 5 i
  documenti archiviati avevano il tipo sbagliato e 71 su 110 non avevano un tipo). Li legge l'IA;
- ogni valore dell'IA che si può controllare si controlla sul testo (la data, l'importo, l'emittente, il numero, l'
  indirizzo devono comparire davvero), altrimenti si tiene quello delle regole o niente: un valore inventato è peggio
  di un valore mancante;
- **nomi dei file e cartelle** non li decide mai l'IA: li calcola nomi.py (D4, D6, D12) dalla scheda. Tipi e serie
  vengono da una tabella fissa (quella delle regole più le categorie nuove qui sotto), così la stessa serie ha sempre
  lo stesso nome; il nome libero dell'IA si usa solo per i tipi nuovi e per le proposte.

Decisione: si archivia da soli solo se tipo e destinazione sono sicuri (regole e IA d'accordo, o IA sicura su un tipo
che le regole non conoscono; per i documenti personali la persona del documento è chi l'ha mandato). Nel dubbio il
documento va in Da confermare con la proposta già pronta (tipo, emittente, data, tema o entità, serie, percorso).

Le correzioni dell'utente (schede con classificato_da = 'utente') arrivano nella domanda come esempi, insieme alle
serie che esistono già: l'IA riusa gli stessi nomi.
"""

import datetime as dt
import re

import entita as E
import regole
from appdata import log
from classificatore import Codice, Scheda
from regole import PER_CODICE, Tipo

SOGLIA = 0.6            # sotto questa confidenza sul tipo non si archivia da soli
SOGLIA_SOLO_IA = 0.85   # un tipo che le regole non riconoscono: si archivia solo se l'IA è sicura ("alta")
MAX_TESTO = 6000        # caratteri del testo mandati al modello (inizio + fine)
SICUREZZA = {"alta": 0.9, "media": 0.7, "bassa": 0.4}

# ---------------------------------------------------------------- categorie
# (codice, descrizione per il modello). I codici delle regole tengono il loro Tipo (stessi nomi e serie); i nuovi
# hanno il loro qui sotto. Le categorie senza Tipo ("altro", "non_amministrativo") vanno sempre in Da confermare.

CATEGORIE = [
    ("bolletta_luce", "bolletta o fattura dell'energia elettrica"),
    ("bolletta_gas", "bolletta o fattura del gas"),
    ("bolletta_acqua", "bolletta del servizio idrico"),
    ("bolletta_telefono", "bolletta di telefono, internet o cellulare"),
    ("f24", "modello F24 o sua quietanza"),
    ("condominio", "rate, rendiconti, verbali o comunicazioni del condominio"),
    ("contratto", "contratto di fornitura o di affitto/locazione di una casa"),
    ("disdetta", "disdetta di un contratto di fornitura"),
    ("atto_immobile", "atto notarile, compravendita, successione, visura o pratica catastale di un immobile"),
    ("lavori_casa", "lavori in casa: bonus edilizi, ENEA, detrazioni, incarichi a CAF o imprese per i lavori"),
    ("referto", "referto medico, esami del sangue, ecografie, visite specialistiche"),
    ("certificato_medico", "certificato medico (idoneità sportiva, malattia…)"),
    ("ricetta", "ricetta o prescrizione medica"),
    ("piano_alimentare", "piano alimentare o dieta"),
    ("busta_paga", "busta paga o cedolino"),
    ("certificazione_unica", "Certificazione Unica (CU, ex CUD) dei redditi"),
    ("dichiarazione_redditi", "dichiarazione dei redditi (730, Redditi PF) o ricevuta di presentazione"),
    ("contratto_lavoro", "lettera di assunzione, contratto di lavoro, patto di non concorrenza"),
    ("documento_lavoro", "altri documenti del rapporto di lavoro: regolamenti, privacy, TFR, badge, dichiarazioni al "
                         "datore di lavoro, bonus in busta"),
    ("curriculum", "curriculum vitae"),
    ("estratto_conto", "estratto conto bancario o della carta"),
    ("documento_banca", "altri documenti di banca o investimenti: coordinate IBAN, contratti di conto, rendiconti di "
                        "investimenti"),
    ("carta_identita", "carta d'identità (fronte o retro)"),
    ("patente", "patente di guida (fronte o retro)"),
    ("tessera_sanitaria", "tessera sanitaria, codice fiscale o tessera europea TEAM"),
    ("passaporto", "passaporto"),
    ("certificato_anagrafico", "certificato di nascita, di residenza, di stato di famiglia, anagrafico"),
    ("titolo_studio", "diploma, laurea, attestato, certificato degli studi"),
    ("garanzia", "certificato di garanzia di un prodotto"),
    ("scontrino", "scontrino o documento commerciale di un acquisto"),
    ("ordine_acquisto", "conferma d'ordine o ricevuta di un acquisto online"),
    ("biglietto_viaggio", "biglietto, carta d'imbarco, prenotazione di viaggio o comunicazione di una compagnia"),
    ("polizza", "polizza assicurativa"),
    ("fattura", "fattura di un fornitore che non è una bolletta"),
    ("ricevuta", "ricevuta o quietanza di pagamento"),
    ("ricevuta_bonifico", "ricevuta di un bonifico"),
    ("preventivo", "preventivo"),
    ("dichiarazione_conformita", "dichiarazione di conformità di un impianto"),
    ("comunicazione", "lettera o comunicazione di un'azienda o di un ente"),
    ("modulo", "modulo, delega o autocertificazione (compilato o da compilare)"),
    ("non_amministrativo", "non è un documento amministrativo: libro, tesi, articolo, dépliant, appunti, foto"),
    ("altro", "nessuna delle categorie sopra"),
]
CODICI = [c for c, _d in CATEGORIE]

NUOVI = [
    Tipo("bolletta_telefono", "Bolletta telefono", "Bollette telefono", "casa", []),
    Tipo("atto_immobile", "Atto", "Atti", "casa", [], indirizzo_generico=True,
         nomi=[(r"successione", "Dichiarazione di successione"), (r"compravendita", "Atto di compravendita"),
               (r"visura", "Visura catastale")]),
    Tipo("lavori_casa", "Documento lavori", "Lavori", "casa", [], indirizzo_generico=True),
    Tipo("certificato_medico", "Certificato medico", "Certificati medici", "tema", [], tema="Salute"),
    Tipo("ricetta", "Ricetta medica", "Ricette", "tema", [], tema="Salute"),
    Tipo("certificazione_unica", "Certificazione Unica", "Certificazioni Uniche", "tema", [], tema="Tasse"),
    Tipo("dichiarazione_redditi", "Dichiarazione dei redditi", "Dichiarazioni dei redditi", "tema", [],
         tema="Tasse"),
    Tipo("contratto_lavoro", "Contratto di lavoro", "Contratti di lavoro", "tema", [], tema="Lavoro"),
    Tipo("documento_lavoro", "Documento di lavoro", "Documenti di lavoro", "tema", [], tema="Lavoro"),
    Tipo("curriculum", "Curriculum", "Curriculum", "tema", [], tema="Lavoro", emittente=False),
    Tipo("documento_banca", "Documento bancario", "Documenti bancari", "tema", [], tema="Banca"),
    Tipo("tessera_sanitaria", "Tessera sanitaria", "Tessere sanitarie", "tema", [], tema="Documenti d'identità"),
    Tipo("passaporto", "Passaporto", "Passaporti", "tema", [], tema="Documenti d'identità"),
    Tipo("certificato_anagrafico", "Certificato anagrafico", "Certificati anagrafici", "tema", [],
         tema="Documenti d'identità"),
    Tipo("titolo_studio", "Titolo di studio", "Titoli di studio", "tema", [], tema="Scuola"),
    Tipo("ordine_acquisto", "Ordine", "Acquisti", "tema", [], tema="Garanzie e acquisti", area="famiglia"),
    Tipo("biglietto_viaggio", "Biglietto", "Viaggi", "tema", [], tema="Viaggi"),
    Tipo("modulo", "Modulo", None, "incerto", [], motivo="confidenza_bassa"),
]
TIPI = {**PER_CODICE, **{t.codice: t for t in NUOVI}}
# le regole hanno dei tipi "di ripiego" (comunicazione, ricevuta, fattura…): se l'IA ne vede uno più preciso, vince
GENERICI = {"comunicazione", "ricevuta", "fattura", "preventivo", "modulo"}
NATURA = {"ricevuta", "fattura", "preventivo", "ricevuta_bonifico"}   # dicono cos'è il foglio, non di cosa parla
TEMI = ["Tasse", "Salute", "Lavoro", "Documenti d'identità", "Banca", "Garanzie e acquisti", "Scuola", "Viaggi"]
FORTI_REGOLE = 6        # punti delle regole oltre i quali, se l'IA non è d'accordo, si chiede

# ---------------------------------------------------------------- la domanda

SISTEMA = """Sei l'archivista dei documenti di una famiglia italiana. Ricevi il testo di UN documento (spesso letto \
con l'OCR da una foto o da una scansione, quindi con errori) e compili la sua scheda in JSON.

Regole:
- Usa solo quello che c'è nel testo, nel nome del file e nel nome della cartella. Se un dato non c'è: null. Non \
inventare mai date, importi, nomi o numeri.
- categoria: il codice più adatto dell'elenco; "altro" se nessuno va bene, "non_amministrativo" per libri, tesi, \
articoli, dépliant, appunti.
- tipo: come lo scriverebbe una persona nel nome del file, 1-4 parole, iniziale maiuscola, senza nomi di persona \
(es. "Bolletta luce", "Lettera di assunzione", "Carta d'identità", "Dichiarazione di successione").
- emittente: chi ha scritto, emesso o rilasciato il documento (azienda, ente, comune, medico, datore di lavoro, \
università). MAI la persona a cui è indirizzato o intestato. emittente_breve: lo stesso come in un nome di file \
(senza S.p.A., S.r.l.; es. "Enel Energia", "Comune di Bologna", "Agenzia delle Entrate").
- data_documento: la data in cui il documento è stato emesso, firmato o rilasciato, in AAAA-MM-GG. Mai date di \
nascita né scadenze. scadenza: data entro cui pagare o data di scadenza del documento. periodo_da/periodo_a: il \
periodo a cui si riferisce (bollette, buste paga).
- importo: in euro, il totale da pagare o pagato (numero con il punto decimale), null se non c'è.
- numero: numero della fattura, della pratica, del documento, se c'è.
- intestatario: nome e cognome della persona a cui il documento si riferisce (titolare, paziente, lavoratore, \
contribuente, cliente), come scritto nel testo; null se non c'è o se è un modulo in bianco.
- riguarda_immobile e indirizzo_immobile: se il documento riguarda una casa (fornitura, affitto, lavori, catasto, \
successione, condominio) l'indirizzo dell'immobile come è scritto nel testo (via, civico, CAP, comune), non \
l'indirizzo di residenza di chi riceve una lettera.
- entita: se il documento riguarda chiaramente una delle entità note elencate (anche solo per il nome della \
cartella), il suo nome esatto; altrimenti null.
- tema e serie: dove lo metteresti nell'archivio. tema fra quelli elencati (o uno nuovo breve se nessuno va bene), \
serie = nome breve al plurale (es. "Referti", "Contratti di lavoro"). Riusa le serie che esistono già.
- riassunto: 1-2 frasi in italiano, concrete (chi, cosa, quando, quanto). parole_chiave: 5-10 parole o brevi \
espressioni utili per ritrovarlo.
- sicurezza: "alta" se il tipo del documento è chiaro, "media" se è probabile, "bassa" se il testo è frammentario \
o illeggibile e stai tirando a indovinare."""

SISTEMA += "\n\nCategorie (codice: cosa contiene):\n" + "\n".join(f"- {c}: {d}" for c, d in CATEGORIE)

N = ["string", "null"]
SCHEMA = {
    "type": "object",
    "properties": {
        "categoria": {"type": "string", "enum": CODICI},
        "tipo": {"type": "string"},
        "emittente": {"type": N}, "emittente_breve": {"type": N},
        "data_documento": {"type": N}, "scadenza": {"type": N}, "periodo_da": {"type": N}, "periodo_a": {"type": N},
        "importo": {"type": ["number", "null"]}, "numero": {"type": N},
        "intestatario": {"type": N},
        "riguarda_immobile": {"type": "boolean"}, "indirizzo_immobile": {"type": N},
        "entita": {"type": N}, "tema": {"type": N}, "serie": {"type": N},
        "riassunto": {"type": "string"},
        "parole_chiave": {"type": "array", "items": {"type": "string"}, "maxItems": 10},
        "sicurezza": {"type": "string", "enum": ["alta", "media", "bassa"]},
    },
    "required": ["categoria", "tipo", "emittente", "emittente_breve", "data_documento", "scadenza", "periodo_da",
                 "periodo_a", "importo", "numero", "intestatario", "riguarda_immobile", "indirizzo_immobile",
                 "entita", "tema", "serie", "riassunto", "parole_chiave", "sicurezza"],
    "additionalProperties": False,
}


def testo_ridotto(testo):
    t = re.sub(r"[ \t]+", " ", testo.replace("\f", "\n--- pagina ---\n"))
    t = re.sub(r"\n\s*\n+", "\n", t).strip()
    if len(t) <= MAX_TESTO:
        return t
    return t[:MAX_TESTO - 1200] + "\n[…]\n" + t[-1000:]


def parole(s, minimo=4):
    return {p for p in E.semplice(s or "").split() if len(p) >= minimo}


def esempi_simili(registro, testo, nome_file, n=6):
    """Le schede corrette dall'utente il cui emittente compare in questo documento (le prime n)."""
    t = " " + E.semplice(testo + " " + nome_file) + " "
    out, visti = [], set()
    for e in registro.esempi:
        em = E.semplice(e.get("emittente_breve") or "")
        k = (e.get("tipo"), e.get("serie"), e.get("entita") or e.get("tema"))
        if em and len(em) >= 3 and f" {em} " in t and k not in visti:
            visti.add(k)
            out.append(e)
        if len(out) >= n:
            break
    return out


def domanda(doc, registro):
    righe = [f"Mittente (chi ha mandato il documento all'archivio): {doc.mittente}"]
    tit = [f"{p} = {e.nome}" for p, e in registro.titolari.items()]
    if tit:
        righe.append("Persone della famiglia con un'area privata: " + "; ".join(tit))
    ent = [f"{e.nome} ({e.genere})" for e in registro.entita if e.stato != "dismessa"]
    if ent:
        righe.append("Entità note: " + ", ".join(ent[:30]))
    righe.append("Temi dell'archivio: " + ", ".join(TEMI))
    serie = {}
    for _area, dove, nome, _forn in registro.serie:
        serie.setdefault(dove, [])
        if nome not in serie[dove]:
            serie[dove].append(nome)
    if serie:
        righe.append("Serie che esistono già: " + "; ".join(f"{k}: {', '.join(v)}" for k, v in list(serie.items())[:25]))
    es = esempi_simili(registro, doc.testo or "", doc.nome_originale)
    if es:
        righe.append("Scelte dell'utente su documenti dello stesso emittente: " + "; ".join(
            f"{e['emittente_breve']} → tipo «{e['tipo']}», {e.get('entita') or e.get('tema')} / {e.get('serie')}"
            for e in es))
    righe.append(f"Nome del file: {doc.nome_originale}")
    if doc.cartella:
        righe.append(f"Cartella in cui è arrivato: {doc.cartella}")
    letto = "letto con l'OCR" if doc.testo_da == "ocr" else "digitale"
    righe.append(f"Pagine: {doc.pagine or 1}; testo {letto}")
    righe += ["--- TESTO ---", testo_ridotto(doc.testo or ""), "--- FINE ---"]
    return [{"role": "system", "content": SISTEMA}, {"role": "user", "content": "\n".join(righe)}]


# ---------------------------------------------------------------- controlli sul testo

MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]


def data_iso(v):
    if not isinstance(v, str):
        return None
    m = re.fullmatch(r"\s*(\d{4})-(\d{1,2})-(\d{1,2})\s*", v)
    if not m:
        return None
    try:
        d = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None
    if not (1900 <= d.year <= dt.date.today().year + 3):
        return None
    return d.isoformat()


def data_nel_testo(iso, testo, nome_file=""):
    """True se la data compare davvero nel testo (12/03/2026, 12.3.26, 12 marzo 2026, 2026-03-12…) o nel nome."""
    if not iso:
        return False
    a, m, g = (int(x) for x in iso.split("-"))
    sep = r"\s*[/.\-]\s*"
    anni = f"(?:{a}|{a % 100:02d})"
    pats = [rf"(?<!\d)0?{g}{sep}0?{m}{sep}{anni}(?!\d)", rf"(?<!\d){a}{sep}0?{m}{sep}0?{g}(?!\d)",
            rf"(?<!\d)0?{g}\s*(?:{MESI[m - 1]}|{MESI[m - 1][:3]}\.?)\s*{a}(?!\d)",
            rf"(?<!\d){g:02d}{m:02d}{a}(?!\d)"]
    t = testo.lower()
    if any(re.search(p, t) for p in pats):
        return True
    return bool(re.search(rf"{a}[-_]?{m:02d}[-_]?{g:02d}", nome_file))


IDENTITA = {"carta_identita", "patente", "tessera_sanitaria", "passaporto"}


def date_nel_testo(testo):
    """Tutte le date gg/mm/aaaa (anche con . o -) del testo, in ISO."""
    out = []
    for m in re.finditer(r"(?<!\d)(\d{1,2})\s*[/.\-]\s*(\d{1,2})\s*[/.\-]\s*(\d{4})(?!\d)", testo):
        d = regole.iso(*m.groups())
        if d:
            out.append(d)
    return out


def data_di_nascita(iso, testo):
    """True se la data compare nel testo solo dopo "nato il", "data di nascita"…"""
    a, m, g = (int(x) for x in iso.split("-"))
    trovate = list(re.finditer(rf"(?<!\d)0?{g}\s*[/.\-]\s*0?{m}\s*[/.\-]\s*(?:{a}|{a % 100:02d})(?!\d)", testo))
    def prima(x):
        # il pezzo di testo prima della data, fino alla data precedente ("nato il 04/03/1980 rilascio 29/09/2022")
        pezzo = testo[max(0, x.start() - 40):x.start()]
        return re.split(r"\d{1,4}\s*[/.\-]\s*\d{1,2}\s*[/.\-]\s*\d{2,4}", pezzo)[-1]
    return bool(trovate) and all(re.search(r"(nat[oa]\s|nascita)", prima(x), re.I) for x in trovate)


def nascite_cf(codici):
    """Le date di nascita scritte nei codici fiscali trovati (AAAA-MM-GG; il secolo non si sa: tutte e due)."""
    cifre = str.maketrans("LMNPQRSTUV", "0123456789")       # omocodia
    out = set()
    for c in codici:
        if c.genere != "codice_fiscale" or len(c.norm or "") != 16:
            continue
        cf = c.norm.upper()
        try:
            aa = int(cf[6:8].translate(cifre))
            mm = "ABCDEHLMPRST".index(cf[8]) + 1
            gg = int(cf[9:11].translate(cifre)) % 40
        except ValueError:
            continue
        out |= {f"{secolo + aa:04d}-{mm:02d}-{gg:02d}" for secolo in (1900, 2000)}
    return out


def traccia(tipo, testo, nome_file=""):
    """True se il tipo non ha parole sue (tipi nuovi) o se almeno una compare nel testo o nel nome del file."""
    if not tipo.segni:
        return True
    t = (testo + " " + nome_file.replace("_", " ")).lower()
    nome = tipo.nome.split()[0].lower()       # "patente fronte.jpg", "PATENTE" senza "di guida"
    return any(re.search(pat, t) for pat, _peso in tipo.segni) or (len(nome) >= 5 and re.search(rf"\b{nome}", t))


def importo_cent(v):
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    if not (0 < abs(v) < 10_000_000):
        return None
    return round(v * 100)


def importo_nel_testo(c, testo):
    if c is None:
        return False
    euro, cent = abs(c) // 100, abs(c) % 100
    migliaia = f"{euro:,}".replace(",", ".")
    forme = {f"{euro},{cent:02d}", f"{euro}.{cent:02d}", f"{migliaia},{cent:02d}"}
    if cent == 0:
        forme |= {f"€ {migliaia}", f"€{migliaia}", f"{migliaia} €", f"{migliaia} euro", f"euro {migliaia}"}
    t = re.sub(r"[ \t]+", " ", testo)
    return any(re.search(r"(?<![\d.,])" + re.escape(f) + r"(?![\d])", t) for f in forme)


def nel_testo(valore, testo, nome_file=""):
    """True se le parole significative di `valore` compaiono nel testo o nel nome del file (almeno la metà)."""
    pv = parole(valore) or parole(valore, 2)          # "ASP", "Inps": anche le sigle
    if not pv:
        return False
    pt = parole(testo + " " + nome_file, min(len(p) for p in pv))
    return len(pv & pt) * 2 >= len(pv)


def compatto(s):
    return re.sub(r"[^0-9A-Z]", "", (s or "").upper())


PICCOLE = {"di", "del", "della", "delle", "dei", "degli", "da", "e", "per", "la", "il", "lo", "le", "in", "a", "al"}


def pulisci_nome(s, massimo=60):
    if not isinstance(s, str):
        return None
    s = re.sub(r"\s+", " ", s).strip(" ,;:-–\"'«»")
    if not s or len(s) > massimo:
        return None
    if s.isupper() and len(s) > 4:     # "ORBIS ITALIA" → "Orbis Italia"; le sigle brevi restano (INPS, ASP)
        s = " ".join(w.lower() if w.lower() in PICCOLE and i else w if len(w) <= 3 else w.capitalize()
                     for i, w in enumerate(s.split()))
    return s


def pulisci_tipo(s):
    s = pulisci_nome(s, 40)
    if not s or not re.search(r"[A-Za-zÀ-ÿ]{3}", s):
        return None
    s = re.sub(r"[\\/:*?\"<>|]", " ", s)
    return s[0].upper() + s[1:]


def persona_di(nome, registro):
    """L'area privata (es. 'Marco') se `nome` è il suo titolare (nome e cognome in qualunque ordine), None se no."""
    import difflib
    pn = {p for p in E.semplice(nome or "").split() if len(p) >= 3}
    if not pn:
        return None

    def uguale(a, b):
        return a == b or (len(a) >= 5 and difflib.SequenceMatcher(None, a, b).ratio() >= 0.8)
    for persona, e in registro.titolari.items():
        pt = set(E.semplice(e.nome).split())
        presi = {t for t in pt if any(uguale(t, x) for x in pn)}
        # nome e cognome (anche letti male dall'OCR: "Bianchl" per "Bianchi"), o solo il nome di battesimo se è l'unico scritto
        if pt and (presi == pt or len(presi) >= 2 or
                   (len(pn) == 1 and presi and all(any(uguale(t, x) for t in pt) for x in pn))):
            return persona
    return None


# ---------------------------------------------------------------- il classificatore

class ClassificatoreIA:
    def __init__(self, motore, regole_=None):
        self.motore = motore
        self.regole = regole_ or regole.Regole()
        self.nome = f"{motore.nome}+{regole.MODELLO}"
        self.risposte = 0
        self.errori = 0

    # -- turno GPU (server.py)
    def prepara(self):
        self.motore.avvia()

    def rilascia(self):
        self.motore.chiudi()

    # -- interfaccia
    def classifica(self, doc, registro):
        base = self.regole.classifica(doc, registro)
        alnum = sum(ch.isalnum() for ch in doc.testo or "")
        if doc.formato or alnum < 40:
            return base        # niente testo da capire: zip, formati sconosciuti, foto senza scritte
        self.motore.controlla()
        try:
            r = self.motore.chiedi(domanda(doc, registro), SCHEMA, max_token=900)
            if not isinstance(r, dict) or r.get("categoria") not in CODICI:
                raise ValueError(f"risposta senza categoria valida: {str(r)[:200]}")
        except Exception as e:  # noqa: BLE001
            import motore_ia
            if isinstance(e, (motore_ia.GpuOccupata, motore_ia.MotoreNonDisponibile)):
                raise
            self.errori += 1
            log(f"server: AI answer not usable for {doc.nome_originale} ({e!r}): rules only")
            return base
        self.risposte += 1
        return self.unisci(doc, registro, base, r)

    # -- l'unione
    def unisci(self, doc, registro, base, r):
        testo = doc.testo or ""
        nome_f = doc.nome_originale
        s = Scheda(modello=self.nome)
        s.codici = list(base.codici)
        s.persone = list(base.persone)

        # tipo: regole e IA a confronto
        t_reg, punti = regole.riconosci_tipo(testo, nome_f)
        t_ia = TIPI.get(r["categoria"])
        sic = SICUREZZA.get(r.get("sicurezza"), 0.4)
        conflitto = False
        if t_reg and t_ia and t_reg.codice == t_ia.codice:
            tipo, conf = t_reg, max(0.95, sic)
        elif t_reg is None:
            tipo, conf = t_ia, sic if sic >= SOGLIA_SOLO_IA else min(sic, SOGLIA - 0.05)
            if t_ia is not None and not traccia(t_ia, testo, nome_f):
                conf = min(conf, SOGLIA - 0.05)    # un tipo delle regole senza nessuna delle sue parole nel testo
        elif t_ia is None:
            # l'IA dice "altro" o "non amministrativo": le regole valgono solo se molto sicure, e comunque si chiede
            tipo, conf = (t_reg, 0.5) if punti >= FORTI_REGOLE else (None, sic)
            conflitto = tipo is not None
        elif t_reg.codice in GENERICI:
            tipo, conf = t_ia, sic             # le regole avevano solo un tipo di ripiego: l'IA è più precisa
        elif t_ia.codice in GENERICI:
            tipo, conf = t_reg, 0.8            # l'IA è solo più vaga ("comunicazione"), non contraddice
        elif punti >= FORTI_REGOLE:
            tipo, conf, conflitto = t_reg, 0.5, True
        elif not traccia(t_ia, testo, nome_f):
            # T7: l'IA dice "bolletta luce" ma nel testo non c'è nessuna delle sue parole (lo scontrino di un negozio
            # che si chiama "…luce"), le regole hanno trovato le parole di un altro tipo: vince quello, e si chiede
            tipo, conf = t_reg, SOGLIA - 0.05
        else:
            tipo, conf = t_ia, min(sic, 0.75)
        if tipo is t_ia and t_ia is not None and t_reg is None and not traccia(t_ia, testo, nome_f):
            # nessuna parola del tipo dell'IA nel testo (spesso un OCR rovinato): la cartella d'origine
            # («scontrini garanzia») può dire di più; in ogni caso si chiede
            dalla_cartella = regole.tipo_da_cartella(doc.cartella)
            if dalla_cartella is not None:
                tipo, conf = dalla_cartella, min(conf, SOGLIA - 0.05)
        s.confidenze["tipo"] = round(conf, 2)
        s.confidenze["tipo_da"] = ("accordo" if t_reg and t_ia and t_reg.codice == t_ia.codice
                                   else "regole" if tipo is t_reg and tipo else "ia")

        # date, importi, numero: quelli dell'IA se si ritrovano nel testo, altrimenti quelli delle regole
        d = data_iso(r.get("data_documento"))
        if d and t_ia is not None and t_ia.codice in IDENTITA and d == min(date_nel_testo(testo) or [d]) and                 len(set(date_nel_testo(testo))) >= 2:
            d = None        # sui documenti d'identità la data più vecchia è quella di nascita, non del rilascio
        nascite = nascite_cf(base.codici)
        if d and (data_di_nascita(d, testo) or d in nascite):
            d = None
        s.data_documento = d if data_nel_testo(d, testo, nome_f) else base.data_documento
        if s.data_documento and s.data_documento != d and (s.data_documento in nascite or
                                                           data_di_nascita(s.data_documento, testo)):
            s.data_documento = None      # anche la data di ripiego delle regole può essere quella di nascita
        s.confidenze["data_da"] = "ia" if s.data_documento and s.data_documento == d else "regole"
        for campo in ("scadenza", "periodo_da", "periodo_a"):
            v = data_iso(r.get(campo))
            setattr(s, campo, v if data_nel_testo(v, testo) else getattr(base, campo))
        c = importo_cent(r.get("importo"))
        s.importo_cent = c if importo_nel_testo(c, testo) else base.importo_cent
        num = r.get("numero")
        s.numero = num.strip() if isinstance(num, str) and len(compatto(num)) >= 3 and \
            compatto(num) in compatto(testo) else base.numero

        # l'indirizzo dell'immobile letto dall'IA diventa un indizio, se è davvero nel testo e le regole non l'hanno
        ind = r.get("indirizzo_immobile") if r.get("riguarda_immobile") else None
        if isinstance(ind, str) and re.search(r"\d", ind) and nel_testo(ind, testo):
            norm = E.normalizza("indirizzo", ind)
            if not any(x.genere == "indirizzo" and E.stesso_indirizzo(x.norm, norm) for x in s.codici):
                s.codici.append(Codice("indirizzo", ind.strip(), norm, "forte", "fornitura"))
            else:   # c'era già: se le regole non ne conoscevano il ruolo, ora sappiamo che è l'immobile
                for x in s.codici:
                    if x.genere == "indirizzo" and E.stesso_indirizzo(x.norm, norm) and x.contesto == "generico":
                        x.contesto = "fornitura"

        # intestatario: una persona della famiglia (titolare) o qualcun altro
        intest = pulisci_nome(r.get("intestatario"))
        chi = persona_di(intest, registro) if intest else None
        if chi and chi not in s.persone:
            s.persone.append(chi)

        # riassunto e parole chiave dell'IA
        s.riassunto = (r.get("riassunto") or "").strip()[:500]
        s.parole_chiave = [p.strip()[:60] for p in (r.get("parole_chiave") or []) if isinstance(p, str) and
                           p.strip()][:10]

        # emittente
        em = pulisci_nome(r.get("emittente"), 90)
        if em and (persona_di(em, registro) or (intest and set(E.semplice(em).split()) == set(
                E.semplice(intest).split())) or not nel_testo(em, testo, nome_f)):
            em = None
        if em:
            br = regole.breve(em, registro.fornitori)
            br_ia = pulisci_nome(r.get("emittente_breve"), 40)
            if (not br or len(br) > 32) and br_ia and nel_testo(br_ia, testo, nome_f):
                br = br_ia
            s.emittente, s.emittente_breve = em, (br[:40].strip() if br else None)
        elif base.emittente and t_reg and tipo is t_reg:
            s.emittente, s.emittente_breve = base.emittente, base.emittente_breve

        if tipo is None:
            # tipo che non sta nella tabella: va in Da confermare con la proposta dell'IA (tipo, tema, serie)
            s.tipo = pulisci_tipo(r.get("tipo"))
            s.tema = pulisci_nome(r.get("tema"), 40)
            s.serie = pulisci_nome(r.get("serie"), 40)
            s.motivo, s.area = "confidenza_bassa", doc.mittente
            self._entita_proposta(s, r, registro)
            return self.regole._fine(s, doc, None, registro)

        s.tipo_codice = tipo.codice
        if tipo.codice in PER_CODICE:
            s.tipo = regole.nome_preciso(tipo, testo)      # nomi già usati dalle regole (stesse serie, stessi file)
        elif t_reg is not None and t_reg.codice in NATURA and                 t_reg.nome.split()[0].lower() in (r.get("tipo") or "").lower():
            # è una fattura (o un preventivo, una ricevuta) di lavori in casa: l'IA decide dove va, il nome resta
            # "Fattura <emittente>" (D6), non "Fattura lavori bagno"
            s.tipo = regole.nome_preciso(t_reg, testo)
        else:
            s.tipo = regole.nome_preciso(tipo, testo) if tipo.nomi and regole.nome_preciso(tipo, testo) != tipo.nome \
                else (pulisci_tipo(r.get("tipo")) or tipo.nome)
        s.serie = tipo.serie
        s.periodica = bool(tipo.serie) and tipo.serie.lower() in E.PERIODICHE
        if not tipo.emittente:
            s.emittente = s.emittente_breve = None

        if tipo.ambito == "casa":
            self.regole._casa(s, doc, tipo, registro)
        elif tipo.ambito == "tema":
            self.regole._tema(s, doc, tipo, registro)
            self._persona(s, doc, tipo, registro, intest, chi)
        else:
            s.motivo = tipo.motivo
            s.area = None if tipo.motivo == "area_dubbia" else doc.mittente
            s.tema = pulisci_nome(r.get("tema"), 40)
            s.serie = tipo.serie or pulisci_nome(r.get("serie"), 40)

        if s.esito == "archivia":
            if conflitto or conf < SOGLIA:
                s.esito, s.motivo = "da_confermare", "confidenza_bassa"
                s.area = s.area or doc.mittente
            else:
                s.confidenza = min(s.confidenza or conf, conf)
        if s.esito != "archivia":
            self._entita_proposta(s, r, registro)
        return self.regole._fine(s, doc, tipo, registro)

    def _persona(self, s, doc, tipo, registro, intest, chi):
        """Documenti personali (tema, area privata): si archiviano da soli solo se sono di chi li ha mandati."""
        if tipo.area == "famiglia" or s.esito != "archivia":
            return
        if doc.mittente in s.persone and not (chi and chi != doc.mittente):
            s.confidenza = max(s.confidenza, 0.85)
            return
        if not intest:
            return                           # nessuna persona nel documento: privato di chi l'ha mandato (D3)
        if chi == doc.mittente:
            return
        # il documento è di un'altra persona: un altro titolare (D12.5) o qualcuno fuori dal registro
        s.esito, s.motivo = "da_confermare", "area_dubbia"
        s.area = doc.mittente if not chi else None
        s.persona_esterna = intest if not chi else None
        s.confidenze["area"] = 0.3

    def _entita_proposta(self, s, r, registro):
        """L'IA riconosce un'entità nota (anche dal nome della cartella): diventa una proposta, mai una certezza."""
        if s.nuova_entita or s.motivo in ("area_dubbia", "indizi_in_conflitto") or not r.get("entita"):
            return
        e = registro.per_nome(r["entita"])
        if e is None or e.genere == "persona":
            return
        if s.tipo_codice and TIPI.get(s.tipo_codice) and TIPI[s.tipo_codice].ambito == "tema":
            return                           # un referto o una patente non vanno sotto una casa
        s.nuova_entita = {"genere": e.genere, "nome": e.nome, "entita_id": e.id, "area": e.area,
                          "indizi": [c for c in s.codici if c.genere in ("indirizzo", "pod", "pdr")]}
        s.motivo = "entita_nuova" if e.stato == "nota" else "entita_incerta"
        s.area = e.area
