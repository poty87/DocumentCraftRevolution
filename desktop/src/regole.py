"""Classificatore a regole, senza IA (fase 1). Implementa l'interfaccia di classificatore.py.

Cosa sa fare:
- riconoscere il tipo da parole tipiche (tabella TIPI: bollette, F24, referti, buste paga, contratti, garanzie…);
- leggere emittente, date, importi, numero del documento, periodo;
- trovare gli indizi forti delle entità (POD, PDR, codice fiscale, indirizzo di fornitura, comune dell'F24) e
  confrontarli con il registro (entita.md);
- decidere l'area (D3: nel dubbio privato) e se archiviare o chiedere, con il motivo e una proposta.

Cosa NON sa fare e lascia all'IA (fase 2): riassunti veri, tipi e serie insoliti, emittenti abbreviati come li
abbrevierebbe una persona, documenti senza parole chiave riconoscibili. Nel dubbio il documento va in Da confermare:
le regole preferiscono chiedere che sbagliare cartella.
"""

import re
from dataclasses import dataclass, field

import entita as E
import nas
import nomi
from classificatore import Codice, Scheda

MODELLO = "regole-1"

# ---------------------------------------------------------------- tipi di documento


@dataclass
class Tipo:
    codice: str
    nome: str                       # come nel nome del file (D6)
    serie: str | None               # cartella della serie (D4); None = da decidere
    ambito: str                     # casa | tema | incerto
    segni: list                     # [(regex, peso)]
    tema: str | None = None         # per ambito 'tema'
    area: str = "persona"           # per 'tema': famiglia | persona
    motivo: str = "entita_incerta"  # per 'incerto': perché si chiede
    emittente: bool = True          # False: il tipo non ha emittente nel nome (F24)
    nomi: list = field(default_factory=list)   # [(regex, nome più preciso)], il primo che corrisponde
    indirizzo_generico: bool = False  # per 'casa': basta un indirizzo noto ovunque nel testo (contratti, condominio)


TIPI = [
    Tipo("bolletta_luce", "Bolletta luce", "Bollette luce", "casa",
         [(r"energia elettrica", 3), (r"\bpod\b", 2), (r"\bkwh\b", 1), (r"\bbolletta\b", 1)]),
    Tipo("bolletta_gas", "Bolletta gas", "Bollette gas", "casa",
         [(r"gas naturale", 3), (r"\bpdr\b", 2), (r"\bsmc\b", 1), (r"\bbolletta\b", 1)]),
    Tipo("bolletta_acqua", "Bolletta acqua", "Bollette acqua", "casa",
         [(r"servizio idrico", 3), (r"acquedotto", 2), (r"\bacqua\b", 1), (r"\bbolletta\b", 1)]),
    Tipo("f24", "F24", "F24", "casa", [(r"\bf24\b", 4), (r"pagamento unificato", 4)], emittente=False,
         # prima i codici tributo (3944 TARI, 3958-3959 TASI, 3912-3925 IMU), poi le parole: l'intestazione
         # "SEZIONE IMU E ALTRI TRIBUTI LOCALI" c'è su tutti gli F24 dei tributi locali
         nomi=[(r"\b3944\b|\btari\b", "F24 TARI"), (r"\b395[89]\b|\btasi\b", "F24 TASI"),
               (r"\b39(?:1[2-9]|2[0-5])\b|\bimu\b", "F24 IMU")]),
    Tipo("condominio", "Rate condominio", "Condominio", "casa",
         [(r"\bcondomin", 3), (r"\brat[ae]\b", 1), (r"amministrat", 1)], indirizzo_generico=True,
         nomi=[(r"verbale", "Verbale condominio"), (r"preventivo", "Preventivo condominio")]),
    Tipo("contratto", "Contratto", "Contratti", "casa",
         [(r"contratto di \w+", 3), (r"sottoscritt", 1), (r"\bart\.\s*1\b", 1)], indirizzo_generico=True,
         nomi=[(r"internet|fibra|adsl", "Contratto internet"), (r"energia elettrica|\bluce\b", "Contratto luce"),
               (r"gas naturale", "Contratto gas"), (r"locazione|affitto", "Contratto affitto")]),
    Tipo("disdetta", "Disdetta", "Contratti", "casa",
         [(r"oggetto:?\s*disdetta|comunica la disdetta|disdetta del contratto", 5), (r"disdett", 1)],
         indirizzo_generico=True,
         nomi=[(r"internet|fibra|adsl", "Disdetta internet"), (r"energia elettrica|\bluce\b", "Disdetta luce"),
               (r"\bgas\b", "Disdetta gas")]),
    Tipo("referto", "Referto", "Referti", "tema",
         [(r"\breferto\b", 3), (r"\bpaziente\b", 2), (r"ecografi", 2), (r"\besam[ei]\b", 1), (r"laboratorio", 1),
          (r"\bmedico\b", 1)], tema="Salute",
         nomi=[(r"ecografi", "Referto ecografia"), (r"radiografi|\brx\b", "Referto radiografia"),
               (r"laboratorio|emoglobina|prelievo|glicemia", "Referto esami sangue"),
               (r"\bvisita\b", "Referto visita")]),
    Tipo("piano_alimentare", "Piano alimentare", "Piani alimentari", "tema", [(r"piano alimentare", 5)],
         tema="Salute"),
    Tipo("busta_paga", "Busta paga", "Buste paga", "tema",
         [(r"cedolino", 4), (r"busta paga", 4), (r"netto in busta", 3), (r"retribuzione", 1)], tema="Lavoro"),
    Tipo("estratto_conto", "Estratto conto", "Estratti conto", "tema", [(r"estratto (?:di )?conto", 5)],
         tema="Banca"),
    Tipo("carta_identita", "Carta d'identità", "Carte d'identità", "tema", [(r"carta d.identit", 5)],
         tema="Documenti d'identità"),
    Tipo("patente", "Patente", "Patenti", "tema", [(r"patente di guida", 5)], tema="Documenti d'identità"),
    Tipo("garanzia", "Garanzia", "Garanzie", "tema", [(r"certificato d[il1] garanzia", 5), (r"\bgaranzia\b", 3)],
         tema="Garanzie e acquisti", area="famiglia",
         nomi=[(r"\blavatrice\b", "Garanzia lavatrice"), (r"\blavastoviglie\b", "Garanzia lavastoviglie"),
               (r"\bfrigorifero\b", "Garanzia frigorifero"), (r"\basciugatrice\b", "Garanzia asciugatrice"),
               (r"\btelevisore\b|\btv\b", "Garanzia televisore"), (r"\bforno\b", "Garanzia forno"),
               (r"condizionatore|climatizzatore", "Garanzia condizionatore"), (r"\bcaldaia\b", "Garanzia caldaia"),
               (r"aspirapolvere", "Garanzia aspirapolvere"), (r"smartphone|telefono", "Garanzia telefono"),
               (r"notebook|computer|portatile", "Garanzia computer")]),
    Tipo("scontrino", "Scontrino", "Scontrini", "tema", [(r"documento commerciale", 3), (r"\bscontrino\b", 2),
                                                        (r"(?:scontr)?ino fiscale", 2), (r"\bresto\b", 1),
                                                        (r"\bcontant[ei]\b", 1)],
         tema="Garanzie e acquisti", area="famiglia"),
    Tipo("polizza", "Polizza", None, "incerto", [(r"\bpolizza\b", 4), (r"assicura", 1)], motivo="area_dubbia",
         nomi=[(r"\brc\b.*(?:famiglia|vita privata)|vita privata", "Polizza RC famiglia"),
               (r"\brc auto\b|\bauto\b", "Polizza auto"), (r"\bcasa\b|abitazione", "Polizza casa")]),
    Tipo("comunicazione", "Comunicazione", None, "incerto",
         [(r"\bcomunicazione\b", 2), (r"gentile cliente", 2)]),
    Tipo("ricevuta_bonifico", "Ricevuta bonifico", None, "incerto", [(r"ricevuta di bonifico", 5)]),
    Tipo("preventivo", "Preventivo", None, "incerto", [(r"\bpreventivo\b", 4)]),
    Tipo("dichiarazione_conformita", "Dichiarazione conformità", None, "incerto",
         [(r"dichiarazione di conformit", 5)]),
    Tipo("ricevuta", "Ricevuta", None, "incerto", [(r"\bricevuta\b", 3)]),
    Tipo("fattura", "Fattura", None, "incerto", [(r"\bfattura\b", 2)]),
]
PER_CODICE = {t.codice: t for t in TIPI}

# ---------------------------------------------------------------- espressioni comuni

DATA = r"(\d{1,2})[/.](\d{1,2})[/.](\d{4})"
IMPORTO = (r"(?:(-)\s*)?€\s*(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})"
           r"|(\d{1,3}(?:\.\d{3})+,\d{2}|\d+,\d{2})\s*€")
VIA = (r"\b(?:Via|Viale|V\.le|Piazza|P\.zza|Piazzale|Corso|C\.so|Largo|Vicolo|Contrada|C\.da|Strada|Località|Loc\.)"
       r"\s+[A-ZÀ-Ýa-zà-ÿ'’. ]{2,40}?\s+\d{1,4}[A-Za-z]?(?:/\w+)?")
CAP_CITTA = r"(?:\s*[,\-–]\s*|\s+)(\d{5})\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ'’ ]{1,40}?)(?:\s*\(([A-Z]{2})\))?(?=[\s,.;)]|$)"
LEGALE = re.compile(r"[\s,]+(?:S\.?\s?p\.?\s?A\.?|S\.?\s?r\.?\s?l\.?(?:\s?s\.?)?|S\.?\s?n\.?\s?c\.?|S\.?\s?a\.?\s?s\.?|"
                    r"S\.?\s?c\.?\s?(?:a\.?\s?)?r\.?\s?l\.?|Soc\.?\s?Coop\.?)\s*$", re.I)
TITOLI = re.compile(r"\b(bolletta|fattura|contratto|referto|modello|certificato|ricevuta|cedolino|comunicazione|"
                    r"piano|polizza|preventivo|dichiarazione|ufficio|oggetto|rendiconto|condominio|servizio|"
                    r"spett|gentile|delega|contribuente|documento|pagina|totale|intestatario|cliente|paziente|"
                    r"data|scadenza|codice|dati|importo|fac-simile|quietanza|ecografia|esame|garanzia|"
                    r"stimat|egregi|alla cortese|ordinante|beneficiario|committente|dipendente|contraente|"
                    r"assicurat|mittente|destinatario|causale)", re.I)
GENERICI_FINALI = ("servizi", "italia", "group", "holding", "service", "services")
RIGA_SALTA = re.compile(r"(servizio clienti|www\.|https?:|@|p\.\s?iva|partita iva|c\.f\.|tel\.?\s|telefono|fax|"
                        r"numero fittizio|documento fittizio|pagina \d)", re.I)


def iso(g, m, a):
    try:
        g, m, a = int(g), int(m), int(a)
    except ValueError:
        return None
    if not (1 <= g <= 31 and 1 <= m <= 12 and 1900 <= a <= 2100):
        return None
    return f"{a:04d}-{m:02d}-{g:02d}"


def cent(s):
    s = s.replace(".", "").replace(",", ".")
    try:
        return round(float(s) * 100)
    except ValueError:
        return None


def righe_di(testo):
    return [r.strip() for r in testo.replace("\f", "\n").split("\n") if r.strip()]


# ---------------------------------------------------------------- tipo

def riconosci_tipo(testo, nome_file):
    t = testo.lower()
    n = nome_file.lower().replace("_", " ")
    migliore, punti = None, 0
    for tipo in TIPI:
        p = sum(peso for pat, peso in tipo.segni if re.search(pat, t))
        p += sum(1 for pat, _peso in tipo.segni if re.search(pat, n))   # il nome del file aiuta un poco
        if p > punti:
            migliore, punti = tipo, p
    if migliore is None or punti < 3:
        return None, punti
    return migliore, punti


# T7: il nome della cartella d'origine come indizio del tipo, solo quando il testo non basta (un OCR rovinato)
CARTELLA_TIPO = [(r"scontrin", "scontrino"), (r"garanzi", "garanzia"), (r"referti|esami del sangue", "referto"),
                 (r"cedolin|buste? paga", "busta_paga"), (r"\bf24\b", "f24"), (r"polizz|assicuraz", "polizza"),
                 (r"condomin", "condominio"), (r"estratt\w* conto", "estratto_conto"), (r"preventiv", "preventivo"),
                 (r"ricevut", "ricevuta"), (r"fattur", "fattura")]


def tipo_da_cartella(cartella):
    """Il Tipo suggerito dal nome della cartella d'origine (prima la più vicina al file), o None."""
    for nome in reversed((cartella or "").split("/")):
        n = E.semplice(nome)
        for pat, codice in CARTELLA_TIPO:
            if re.search(pat, n):
                return PER_CODICE[codice]
    return None


def nome_preciso(tipo, testo):
    t = testo.lower()
    for pat, nome in tipo.nomi:
        if re.search(pat, t):
            return nome
    return tipo.nome


# ---------------------------------------------------------------- date, importi, numeri

ETICHETTE_DATA = [
    r"(?:fattura|ricevuta|preventivo|nota di credito|documento)\s*n\.?\s*\S+\s+del\s*$",
    r"data\s+(?:esame|prelievo|referto|visita|emissione|del documento|documento|esecuzione|acquisto|di emissione|"
    r"fattura|operazione)\s*:?\s*$",
    r"^[A-Za-zÀ-ÿ'’ ]{2,40},\s*$",                              # "Città Alfa, 20/10/2026" (lettere)
    r"(?:sottoscritt[oa]|emess[oa]|firmat[oa]|redatt[oa])\s+il\s*$",
    r"decorrenza\s*:?\s*(?:dal\s*)?$",
    r"(?:bonifico|pagat[oa]|versat[oa]|eseguit[oa]|accredit\w+)\s+il\s*$",
    r"\bdata\s*:?\s*$",
]
ESCLUSE = re.compile(r"(nat[oa]\s+il|nascita|scadenza|scade|entro|\bdal\s*$|\bal\s*$|fino al|validit|pagata il|"
                     r"\brata\b|dalla data)", re.I)


MESI = ["gennaio", "febbraio", "marzo", "aprile", "maggio", "giugno", "luglio", "agosto", "settembre", "ottobre",
        "novembre", "dicembre"]
_MESE = (r"(gen(?:naio)?|feb(?:braio)?|mar(?:zo)?|apr(?:ile)?|mag(?:gio)?|giu(?:gno)?|lug(?:lio)?|ago(?:sto)?|"
         r"set(?:tembre)?|ott(?:obre)?|nov(?:embre)?|dic(?:embre)?)\.?")
# T7: oltre a 12/03/2026 e 12.03.2026 anche 12-03-2026 (con uno spazio intorno ai separatori), 12 marzo 2026
# (1° marzo, 12 MAR 2026) e 2026-03-12; le date con l'anno a due cifre (28-08-18, frequenti negli scontrini) solo se
# nella riga non ce n'è una con l'anno intero
DATE_4 = [(re.compile(r"(?<![\d/.\-])(\d{1,2}) ?[/.\-] ?(\d{1,2}) ?[/.\-] ?(\d{4})(?!\d)"), "gma"),
          (re.compile(r"(?<!\d)(\d{1,2})[°º]?\s+" + _MESE + r"\s+(\d{4})(?!\d)", re.I), "g mese a"),
          (re.compile(r"(?<![\d/.\-])(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})(?![\d/\-])"), "amg")]
DATA_2 = re.compile(r"(?<![\d/.\-])(\d{2})[/.\-](\d{2})[/.\-](\d{2})(?![\d/.\-])")


def _mese(nome):
    nome = nome.lower().rstrip(".")
    return next((i + 1 for i, m in enumerate(MESI) if m.startswith(nome[:3])), 0)


def date_in_riga(r):
    """Le date di una riga di testo: [(inizio, 'AAAA-MM-GG')] in ordine."""
    import datetime as dt
    out = []
    for rx, forma in DATE_4:
        for m in rx.finditer(r):
            if forma == "gma":
                d = iso(*m.groups())
            elif forma == "amg":
                d = iso(m.group(3), m.group(2), m.group(1))
            else:
                d = iso(m.group(1), _mese(m.group(2)), m.group(3))
            if d:
                out.append((m.start(), d))
    if not out:
        for m in DATA_2.finditer(r):
            aa = int(m.group(3))
            d = iso(m.group(1), m.group(2), (2000 if aa <= dt.date.today().year % 100 + 1 else 1900) + aa)
            if d:
                out.append((m.start(), d))
    return sorted(out)


def date_con_contesto(righe):
    for i, r in enumerate(righe):
        for inizio, d in date_in_riga(r):
            yield i, r[:inizio], d


def trova_data(righe, tipo, testo, nome_file):
    t = testo.lower()
    if tipo and tipo.codice == "f24":
        if re.search(r"quietanza|pagato", t):
            m = re.search(r"(?:quietanza[^\n]*\n?[^\n]*?|pagato)\s+il\s+" + DATA, testo, re.I)
            if m:
                return iso(*m.groups()), False
        m = re.search(r"scadenza del versamento\s*:?\s*" + DATA, testo, re.I)
        if m:
            return iso(*m.groups()), False
    date = list(date_con_contesto(righe))
    for pat in ETICHETTE_DATA:
        for _i, prima, d in date:
            if re.search(pat, prima.strip() if pat.startswith("^") else prima, re.I):
                return d, False
    for _i, prima, d in date:
        if not ESCLUSE.search(prima[-25:]):
            return d, False
    m = re.search(r"(20\d{2})[-_]?(\d{2})[-_]?(\d{2})", nome_file)   # IMG_20260402_…, Scan_20260203_…
    if m:
        d = iso(m.group(3), m.group(2), m.group(1))
        if d:
            return d, False
    return None, True


ETICHETTE_IMPORTO = [r"totale da pagare", r"netto in busta|netto a pagare|netto del mese",
                     r"totale (?:bolletta|fattura|documento|complessivo|dovuto)", r"saldo finale",
                     r"premio(?: annuo| lordo| totale)?", r"prezzo(?: pagato| totale)?",
                     r"importo(?: totale| pagato| del bonifico| a debito)?", r"\btotale\b"]


def trova_importo(righe):
    for pat in ETICHETTE_IMPORTO:
        for i, r in enumerate(righe):
            m = re.search(pat, r, re.I)
            if not m:
                continue
            dopo = r[m.end():]
            a = re.search(IMPORTO, dopo)
            if a:
                return _cent_da(a)
            if re.fullmatch(r"\s*\(?[^€\d]*\)?\s*", dopo):     # etichetta da sola sulla riga (OCR): la riga dopo
                for r2 in righe[i + 1:i + 3]:
                    a = re.match(r"\s*(?:" + IMPORTO + r")\s*$", r2)
                    if a:
                        return _cent_da(a)
            a = re.match(r"\s*(\d{1,6}(?:,\d{1,2})?)\s*$", dopo)  # fogli di calcolo: "Totale  1240"
            if a:
                return cent(a.group(1))
    tutti = [_cent_da(a) for r in righe for a in re.finditer(IMPORTO, r)]
    tutti = [x for x in tutti if x]
    return max(tutti) if tutti else None


def _cent_da(m):
    segno, v1, v2 = m.group(1), m.group(2), m.group(3)
    c = cent(v1 or v2)
    return -c if (c is not None and segno) else c


def trova_scadenza(testo, tipo):
    t = testo
    if tipo and tipo.codice == "f24" and re.search(r"quietanza|pagato", t, re.I):
        return None
    for pat in (r"scadenza(?: del versamento)?\s*:?\s*\n?\s*" + DATA, r"(?:scade il|fino al|entro il)\s+" + DATA):
        m = re.search(pat, t, re.I)
        if m:
            return iso(*m.groups()[-3:])
    return None


def trova_periodo(testo):
    m = re.search(r"\bdal\s+" + DATA + r"\s+al\s+" + DATA, testo, re.I)
    if m:
        g = m.groups()
        return iso(*g[:3]), iso(*g[3:])
    return None, None


NUMERI = [r"(?:fattura|ricevuta|preventivo|nota di credito)\s*n\.?\s*([A-Z0-9][\w/\-.]*\d[\w/\-]*)",
          r"codice contratto\s*:?\s*([\w\-/]+)", r"polizza[^\n]*?\bn\.?\s*([\w\-/]+\d)",
          r"n\.\s*accettazione\s*:?\s*([\w/\-]+)", r"impegnativa\s*n\.?\s*([\w/\-]+)", r"\bCRO\s+(\d{6,})"]


def trova_numero(testo):
    for pat in NUMERI:
        m = re.search(pat, testo, re.I)
        if m:
            return m.group(1).rstrip(".")
    return None


# ---------------------------------------------------------------- indizi (codici)

CF_LETTERA = {"0": "O", "1": "I", "2": "Z", "4": "A", "5": "S", "6": "G", "7": "T", "8": "B"}
CF_CIFRA = {"O": "0", "D": "0", "Q": "0", "I": "1", "L": "1", "Z": "2", "S": "5", "G": "6", "T": "7", "B": "8",
            "A": "4"}
CF_SCHEMA = "LLLLLLNNLNNLNNNL"
CF_RE = re.compile(r"^[A-Z]{6}[0-9LMNPQRSTUV]{2}[ABCDEHLMPRST][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]$")


def correggi_cf(s):
    """Un codice fiscale letto con l'OCR (1 al posto di I, 0 al posto di O…): si corregge carattere per carattere
    secondo lo schema lettere/cifre. None se non torna."""
    s = s.upper()
    if len(s) != 16:
        return None
    out = []
    for ch, k in zip(s, CF_SCHEMA):
        if k == "L" and ch.isdigit():
            ch = CF_LETTERA.get(ch, ch)
        elif k == "N" and ch.isalpha() and ch not in "LMNPQRSTUV":
            ch = CF_CIFRA.get(ch, ch)
        out.append(ch)
    cf = "".join(out)
    return cf if CF_RE.match(cf) else None


CONTESTO_FORNITURA = re.compile(r"(fornitura|attivazione|luogo dei lavori|impianto|immobile|installazione|"
                                r"linea attiva in|ubicazione|condominio|indirizzo\s*:?\s*$)", re.I)
CONTESTO_RESIDENZA = re.compile(r"(intestatario|domicilio|residen|contribuente|^cliente|spett)", re.I)


def trova_indirizzi(righe):
    """[(valore, contesto)] degli indirizzi nel testo. contesto: fornitura (dopo "indirizzo di fornitura", "luogo
    dei lavori", "Condominio"…), residenza (nel blocco dell'intestatario) o generico."""
    out = []
    for i, r in enumerate(righe):
        for m in re.finditer(VIA, r):
            valore = m.group(0).strip()
            resto = r[m.end():]
            c = re.match(CAP_CITTA, resto)
            if not c and i + 1 < len(righe):     # "Via dei Tigli 12" e "99001 Città Alfa (XA)" su due righe
                c2 = re.match(r"\s*(\d{5})\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ'’ ]{1,40}?)(?:\s*\(([A-Z]{2})\))?\s*$", righe[i + 1])
                if c2 and r[m.end():].strip() == "":
                    valore += ", " + c2.group(0).strip()
            elif c:
                valore += ", " + c.group(0).strip(" ,-–")
            prima = r[:m.start()]
            if CONTESTO_FORNITURA.search(prima):
                contesto = "fornitura"
            elif CONTESTO_RESIDENZA.search(prima) or any(CONTESTO_RESIDENZA.search(x) for x in righe[max(0, i - 3):i]):
                contesto = "residenza"
            else:
                contesto = "generico"
            out.append((re.sub(r"\s+", " ", valore), contesto))
    return out


def trova_codici(testo, righe, tipo):
    codici = []
    visti = set()

    def add(genere, valore, contesto=""):
        norm = E.normalizza(genere, valore)
        if (genere, norm) in visti or not norm:
            return
        visti.add((genere, norm))
        codici.append(Codice(genere, valore, norm, E.forza_di(genere), contesto))

    for m in re.finditer(r"\bIT\s*\d{3}\s*E\s*[0-9A-Z]{7,9}\b", testo):
        add("pod", re.sub(r"\s+", "", m.group(0)))
    if re.search(r"\bpdr\b|\bpor\b|gas naturale|\bsmc\b", testo, re.I):   # l'OCR legge anche "POR"
        for m in re.finditer(r"(?<![\d.,])\d{14}(?![\d.,])", testo):
            add("pdr", m.group(0))
    for m in re.finditer(r"\b[A-Z0-9]{16}\b", testo.upper()):
        cf = correggi_cf(m.group(0))
        if cf:
            add("codice_fiscale", cf)
    if re.search(r"\btarga\b", testo, re.I):
        for m in re.finditer(r"\b[A-Z]{2}\s?\d{3}\s?[A-Z]{2}\b", testo):
            add("targa", m.group(0))
    for m in re.finditer(r"\bIBAN\s*:?\s*(IT\d{2}[\sA-Z0-9]{12,30})", testo):
        cifre = re.sub(r"\D", "", m.group(1))
        if len(cifre) >= 4 and set(cifre) != {"0"}:
            add("iban4", cifre[-4:])
    for valore, contesto in trova_indirizzi(righe):
        add("indirizzo", valore, contesto)
    for m in re.finditer(r"comune di\s+([A-ZÀ-Ý][A-Za-zÀ-ÿ'’ ]{1,40}?)(?:\s*\(|\s*$|\s*[,.\n])", testo, re.I | re.M):
        add("comune", m.group(1).strip(), "ente" if tipo and tipo.codice == "f24" else "")
    numero = trova_numero(testo)
    if numero:
        add("n_documento", numero)
    return codici


# ---------------------------------------------------------------- emittente

def breve(nome, fornitori):
    """Emittente come va nel nome del file (D6): senza forma societaria ('Elettra Energia S.p.A.' -> 'Elettra Energia'),
    senza il titolare delle ditte individuali ('Idraulica Demo di Demo Neri' -> 'Idraulica Demo'), con il nome già
    usato per quel fornitore nel registro ('GasNord Servizi' -> 'GasNord') e senza parole generiche finali."""
    s = LEGALE.sub("", nome).strip(" ,.-")
    s = re.sub(r"\s+di\s+[A-ZÀ-Ý][a-zà-ÿ]+(?:\s+[A-ZÀ-Ý][a-zà-ÿ]+)+$", "", s)
    for f in fornitori:
        if s.lower().startswith(f.lower()) and len(f) >= 3:
            return f
    parole = s.split()
    while len(parole) > 1 and parole[-1].lower() in GENERICI_FINALI:
        parole.pop()
    return " ".join(parole) or None


def trova_emittente(righe, titolari, proprieta):
    nomi_titolari = {E.semplice(e.nome) for e in titolari.values()}
    nomi_titolari |= {" ".join(reversed(n.split())) for n in nomi_titolari}
    for r in righe:
        m = re.match(r"spett(?:\.le|abile)\s+(.+)$", r, re.I)
        if m:
            spett = m.group(1).strip()
            break
    else:
        spett = None
    for r in righe[:14]:
        if RIGA_SALTA.search(r) or re.search(r"\d{5}|" + DATA, r) or re.search(VIA, r):
            continue
        if E.semplice(r) in nomi_titolari:
            if spett:     # lettera scritta da noi: l'emittente (la controparte) è il destinatario
                return spett
            continue
        if len(r) > 60 or not re.search(r"[A-Za-z]{3}", r):
            continue
        if TITOLI.search(r) or not re.match(r"^[A-ZÀ-Ý]", r):
            continue
        return r.strip()     # la prima riga "da intestazione": di solito il nome di chi scrive
    if spett:
        return spett
    for k in ("azienda", "autore", "creatore"):
        if proprieta.get(k):
            return proprieta[k]
    return None


# ---------------------------------------------------------------- persone

def trova_persone(testo, codici, registro):
    """Titolari (persone delle aree private) di cui parla il documento: codice fiscale o nome e cognome."""
    cfs = {c.norm for c in codici if c.genere == "codice_fiscale"}
    semplice = " " + E.semplice(testo) + " "
    out = []
    for persona, e in registro.titolari.items():
        suoi = {i[2] for i in e.confermati("codice_fiscale")}
        nome = E.semplice(e.nome)
        inverso = " ".join(reversed(nome.split()))
        if suoi & cfs or (nome and (f" {nome} " in semplice or f" {inverso} " in semplice)):
            out.append(persona)
    return out


# ---------------------------------------------------------------- il classificatore

class Regole:
    nome = MODELLO

    def classifica(self, doc, registro):
        s = Scheda(modello=MODELLO)
        testo = doc.testo or ""
        righe = righe_di(testo)
        alnum = sum(ch.isalnum() for ch in testo)
        tipo, punti = riconosci_tipo(testo, doc.nome_originale) if alnum >= 40 else (None, 0)
        s.codici = trova_codici(testo, righe, tipo)
        s.persone = trova_persone(testo, s.codici, registro)
        if doc.formato or alnum < 40:
            s.motivo, s.area = doc.formato or "illeggibile", doc.mittente
            s.data_documento, _ = trova_data([], None, "", doc.nome_originale)   # IMG_20260402_… : la data dal nome
            s.confidenza = 0.0
            if not doc.formato and doc.estensione in nomi.FOTO and (doc.pratica or doc.cartella):
                # foto senza testo dentro una cartella: le foto dei lavori, del danno, dell'oggetto…
                s.tipo = "Foto lavori" if re.search(r"lavor|ristruttur|cantier|bagno|cucina|impiant|tetto|facciat",
                                                    E.semplice(doc.pratica or doc.cartella)) else "Foto"
            return self._fine(s, doc, tipo, registro)
        s.data_documento, _ = trova_data(righe, tipo, testo, doc.nome_originale)
        s.periodo_da, s.periodo_a = trova_periodo(testo)
        s.scadenza = trova_scadenza(testo, tipo)
        s.importo_cent = trova_importo(righe)
        s.numero = trova_numero(testo)
        if tipo is None:
            s.motivo, s.area = "confidenza_bassa", doc.mittente
            return self._fine(s, doc, tipo, registro)
        s.tipo_codice, s.tipo = tipo.codice, nome_preciso(tipo, testo)
        s.serie = tipo.serie
        s.periodica = bool(tipo.serie) and tipo.serie.lower() in E.PERIODICHE
        if tipo.emittente:
            em = trova_emittente(righe, registro.titolari, doc.proprieta)
            if em:
                s.emittente, s.emittente_breve = em, breve(em, registro.fornitori)
        s.confidenze["tipo"] = min(1.0, 0.5 + punti / 10)
        if tipo.ambito == "casa":
            self._casa(s, doc, tipo, registro)
        elif tipo.ambito == "tema":
            self._tema(s, doc, tipo, registro)
        else:
            s.motivo = tipo.motivo
            s.area = None if tipo.motivo == "area_dubbia" else doc.mittente
        return self._fine(s, doc, tipo, registro)

    # -- documenti di una casa (bollette, F24 IMU/TARI, contratti, condominio)
    def _casa(self, s, doc, tipo, registro):
        codici = [c for c in s.codici if c.genere in ("pod", "pdr", "utenza_acqua", "utenza_tari")]
        noti_codici, ignoti_codici = set(), []
        for c in codici:
            trovate = registro.per_indizio(c.genere, c.norm)
            if trovate:
                noti_codici.update(e.id for e in trovate)
            else:
                ignoti_codici.append(c)
        indirizzi = [c for c in s.codici if c.genere == "indirizzo"]
        noti_forn, ignoti_forn, noti_altri, ignoti_altri = set(), [], set(), []
        for c in indirizzi:
            trovate = {e.id for e in registro.per_indizio("indirizzo", c.norm)}
            if c.contesto == "fornitura":
                (noti_forn.update(trovate) if trovate else ignoti_forn.append(c))
            elif trovate:
                noti_altri.update(trovate)
            elif c.contesto != "residenza":
                ignoti_altri.append(c)
        comuni = [c for c in s.codici if c.genere == "comune" and c.contesto == "ente"]
        per_id = {e.id: e for e in registro.entita}

        def scegli(ids, conf, come):
            e = per_id[next(iter(ids))]
            s.esito, s.entita_id, s.entita, s.area = "archivia", e.id, e.nome, e.area
            s.confidenza = conf
            s.confidenze["entita"] = conf
            s.confidenze["entita_da"] = come

        if len(noti_codici) > 1 or (noti_codici and noti_forn and noti_codici != noti_forn):
            s.motivo, s.area = "indizi_in_conflitto", nas.COMUNE
            return
        if noti_codici:
            return scegli(noti_codici, 0.95, "codice")
        if ignoti_codici or ignoti_forn:
            nuovi = ignoti_codici + ignoti_forn + [c for c in ignoti_altri if c not in ignoti_forn]
            if not ignoti_forn and not ignoti_altri and (noti_forn or noti_altri) and len(noti_forn | noti_altri) == 1:
                # codice nuovo all'indirizzo di una casa nota (cambio contatore?): si chiede se aggiungerlo
                e = per_id[next(iter(noti_forn | noti_altri))]
                s.motivo, s.area = "entita_incerta", e.area
                s.nuova_entita = {"genere": "indizio", "nome": e.nome, "entita_id": e.id, "area": e.area,
                                  "indizi": ignoti_codici}
                return
            return self._proponi_casa(s, doc, registro, nuovi)
        if noti_forn:
            if len(noti_forn) == 1:
                return scegli(noti_forn, 0.9, "indirizzo di fornitura")
            s.motivo, s.area = "indizi_in_conflitto", nas.COMUNE
            return
        if comuni:
            case = {e.id for c in comuni for e in registro.per_comune(c.valore)}
            if len(case) == 1:   # F24 IMU/TARI: il comune dell'ente è quello della casa (una sola casa lì)
                return scegli(case, 0.85, "comune dell'ente")
            if not case:
                return self._proponi_casa(s, doc, registro, comuni)
            s.motivo, s.area = "entita_incerta", nas.COMUNE
            return
        if tipo.indirizzo_generico and len(noti_altri) == 1:
            return scegli(noti_altri, 0.8, "indirizzo")
        if tipo.indirizzo_generico and ignoti_altri:
            return self._proponi_casa(s, doc, registro, ignoti_altri)
        s.motivo, s.area = "entita_incerta", nas.COMUNE if (s.persone or not s.codici) else None

    def _proponi_casa(self, s, doc, registro, indizi):
        """Una casa che il registro non conosce. Si propone un nome solo se il documento è intestato a una persona
        della famiglia (altrimenti è la casa di qualcun altro: area dubbia): il nome è quello di una casa nota solo
        per nome (D5: es. 'Casa Lago', nel comune di Lago), o l'unica casa nota rimasta."""
        s.motivo = "entita_nuova"
        if not s.persone:
            s.area = None
            s.nuova_entita = {"genere": "casa", "nome": None, "entita_id": None, "area": None, "indizi": indizi}
            return
        s.area = nas.COMUNE
        comuni = set()
        for c in indizi:
            if c.genere == "indirizzo":
                comuni.add(E.parti_indirizzo(c.valore)[2])
            elif c.genere == "comune":
                comuni.add(E.semplice(c.valore))
        note = registro.note("casa")
        scelta = None
        for e in note:
            parole = [p for p in E.semplice(e.nome).split() if p != "casa" and len(p) > 2]
            if parole and any(p in c.split() for p in parole for c in comuni):
                scelta = e
                break
        if scelta is None and len(note) == 1:
            scelta = note[0]
        nome = scelta.nome if scelta else (f"Casa {next(iter(comuni)).title()}" if comuni else None)
        s.nuova_entita = {"genere": "casa", "nome": nome, "entita_id": scelta.id if scelta else None,
                          "area": nas.COMUNE, "indizi": indizi}

    # -- documenti sotto un tema (referti, buste paga, garanzie…)
    def _tema(self, s, doc, tipo, registro):
        s.tema = tipo.tema
        if tipo.area == "famiglia":
            s.esito, s.area, s.confidenza = "archivia", nas.COMUNE, 0.85
            return
        altri = [p for p in s.persone if p != doc.mittente]
        if altri:   # documento personale di un'altra persona (D12.5): area dubbia
            s.motivo, s.area = "area_dubbia", None
            s.confidenze["area"] = 0.3
            return
        s.esito, s.area = "archivia", doc.mittente
        s.confidenza = 0.85 if s.persone else 0.7
        s.confidenze["area"] = s.confidenza

    def _fine(self, s, doc, tipo, registro):
        if s.esito == "archivia" and not s.data_documento:
            s.confidenza = min(s.confidenza, 0.6)
        if (doc.pratica or doc.cartella) and s.esito != "archivia":
            # cartella arrivata intera (R6). Decisione dell'8/12: i documenti riconosciuti si archiviano come gli
            # altri (la pratica resta registrata in documenti.pratica_id); solo quelli che le regole non sanno
            # sistemare restano in Da confermare, nella stessa struttura di cartelle. Se il nome di una delle cartelle
            # (anche annidate) contiene un'entità nota, la si propone (indizio debole: proposta, non certezza).
            # Con il flag 'organizza' (nessuna pratica) la cartella d'origine resta solo questo piccolo indizio
            cartelle = E.semplice((doc.cartella or doc.pratica).replace("/", " / "))
            e = next((x for x in registro.entita if x.genere != "persona" and
                      re.search(r"\b" + re.escape(E.semplice(x.nome)) + r"\b", cartelle)), None)
            if e and doc.formato:
                s.area = e.area
            elif e and s.motivo not in ("area_dubbia", "indizi_in_conflitto"):
                s.entita, s.entita_id = (None, None)
                s.nuova_entita = {"genere": e.genere, "nome": e.nome, "entita_id": e.id, "area": e.area,
                                  "indizi": [c for c in s.codici if c.genere in ("indirizzo", "pod", "pdr")]}
                s.motivo = "entita_nuova" if e.stato == "nota" else "entita_incerta"
                s.area = e.area
            elif s.motivo is None:
                s.motivo = "pratica" if doc.pratica else "confidenza_bassa"
            s.esito = "da_confermare"
        if s.esito == "archivia":
            s.motivo = None
            s.nuova_entita = s.nuova_entita if s.nuova_entita and s.nuova_entita.get("genere") == "indizio" else None
        else:
            s.confidenza = min(s.confidenza or 0.5, 0.5)
        s.confidenze.setdefault("tipo", 0.0)
        if s.riassunto and s.parole_chiave:     # scritti dall'IA (classificatore_ia.py)
            return s
        # riassunto e parole chiave semplici (quando non c'è l'IA)
        pezzi = [s.tipo or "Documento"]
        if s.emittente_breve:
            pezzi.append(s.emittente_breve)
        if s.entita or (s.nuova_entita or {}).get("nome"):
            pezzi.append("di " + (s.entita or s.nuova_entita["nome"]))
        if s.data_documento:
            a, m, g = s.data_documento.split("-")
            pezzi.append(f"del {g}/{m}/{a}")
        if s.importo_cent is not None:
            pezzi.append(f"importo {abs(s.importo_cent) // 100},{abs(s.importo_cent) % 100:02d} €")
        if s.scadenza:
            a, m, g = s.scadenza.split("-")
            pezzi.append(f"scadenza {g}/{m}/{a}")
        s.riassunto = " ".join(pezzi) + "."
        chiavi = []
        for x in (s.tipo, s.emittente_breve, s.entita or s.tema, s.serie, s.numero):
            if x and x not in chiavi:
                chiavi.append(x)
        chiavi += [c.valore for c in s.codici if c.forza == "forte" and c.genere != "codice_fiscale"][:4]
        s.parole_chiave = chiavi[:10]
        return s
