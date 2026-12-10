"""Nomi delle serie: sinonimi, riuso delle serie che ci sono già, documenti isolati (T7, decisione dell'utente del 9/12).

Sulla prima prova con documenti veri l'archivio aveva molte sottocartelle con un solo file («Manuali» accanto a
«Manuali tecnici», tante «Altri documenti»): l'IA inventa un nome di serie per ogni documento insolito. Le regole:

1. **sinonimi**: un nome che vuol dire una serie nota diventa quella (Manuali tecnici, Libretti di istruzioni →
   Manuali; Polizze assicurative, Assicurazioni → Polizze…);
2. **riuso**: se nello stesso posto (entità o tema) c'è già una serie con lo stesso nome a meno di maiuscole, accenti,
   singolare/plurale o con un nome che inizia allo stesso modo (Manuali ↔ Manuali tecnici), si usa quella;
3. **documenti isolati**: una serie nuova che non è fra quelle note non crea subito una cartella. Il documento va
   direttamente nella cartella dell'entità o del tema (`Barca/2017-01-27 Recensione….pdf`) e il nome proposto resta
   nella scheda (`confidenze.serie_proposta`). Dal 2° documento con la stessa serie nello stesso posto la cartella
   nasce e il primo ci viene spostato;
4. le serie **note** (quelle dei tipi di regole.py e classificatore_ia.py, più i nomi canonici dei sinonimi) hanno
   subito la loro cartella;
5. un nome scelto dall'utente (correggi_scheda con la serie, riclassifica) si rispetta così com'è.

Il posto (#5 della prova): quando un documento cambia entità o tema e la serie non la sceglie l'utente, la serie si
ricalcola: una serie legata a un tema («Carte d'identità» di Documenti d'identità) non segue il documento sotto una casa,
e le bollette di una casa (luce, gas, acqua) non stanno sotto un tema come «Garanzie e acquisti».
"""

import entita as E

SINONIMI = {
    "Manuali": ["Manuali tecnici", "Manuale", "Manuali d'uso", "Manuali utente", "Manuali di istruzioni",
                "Manuali d'istruzioni", "Manuali di officina", "Manuali di manutenzione", "Libretti di istruzioni",
                "Libretti d'istruzioni", "Libretti istruzioni", "Istruzioni", "Istruzioni d'uso", "Istruzioni software",
                "Guide", "Guide tecniche", "Guide utente", "Guide d'uso", "Guide e manuali", "Documentazione tecnica"],
    "Polizze": ["Polizze assicurative", "Assicurazioni", "Polizze auto", "Polizze casa", "Polizze moto",
                "Contratti assicurativi"],
    "Garanzie": ["Garanzie prodotti", "Certificati di garanzia"],
    "Acquisti": ["Ordini", "Ordini online", "Acquisti online", "Conferme d'ordine", "Fatture acquisti"],
    "Fatture": ["Fatture fornitori", "Fatture e ricevute"],
    "Ricevute": ["Ricevute di pagamento", "Quietanze", "Pagamenti"],
    "Preventivi": ["Offerte", "Preventivi e offerte"],
    "Contratti": ["Contratti di affitto", "Contratti affitto", "Contratti di locazione", "Locazioni"],
    "Atti": ["Atti notarili", "Successioni", "Dichiarazioni di successione", "Documenti catastali", "Visure"],
    "Lettere": ["Lettere personali", "Corrispondenza", "Lettere di Natale", "Biglietti d'auguri"],
    "Appunti": ["Note", "Appunti personali", "Promemoria"],
    "Riflessioni": ["Riflessioni personali", "Pensieri", "Diario"],
    "Moduli": ["Moduli e autocertificazioni", "Autocertificazioni", "Modulistica", "Deleghe"],
    "Comunicazioni": ["Lettere e comunicazioni", "Avvisi"],
    "Certificati": ["Attestati", "Certificazioni"],
    "Corsi": ["Corsi di formazione", "Formazione", "Dispense", "Materiale didattico"],
    "Viaggi": ["Biglietti", "Prenotazioni", "Itinerari", "Biglietti aerei", "Biglietti di viaggio"],
    "Articoli": ["Articoli e recensioni", "Recensioni", "Riviste"],
    "Libri": ["Libri di guida", "Ebook", "E-book"],
}
PAROLE_VUOTE = {"di", "del", "della", "delle", "dei", "degli", "da", "e", "per", "la", "il", "lo", "le", "in", "a", "al",
                "d", "l", "con"}


def chiave(nome):
    """Il nome ridotto per i confronti: minuscole senza accenti né parole vuote, ogni parola senza le vocali finali
    (manuale e manuali → manual)."""
    parole = [p for p in E.semplice(nome or "").replace("'", " ").split() if p not in PAROLE_VUOTE]
    return tuple(p.rstrip("aeiou") or p for p in parole)


_CANONICO = {}
for _nome, _varianti in SINONIMI.items():
    for _v in [_nome, *_varianti]:
        _CANONICO.setdefault(chiave(_v), _nome)


def _note():
    import classificatore_ia
    import regole
    nomi = {t.serie for t in regole.TIPI if t.serie} | {t.serie for t in classificatore_ia.NUOVI if t.serie}
    return {chiave(n) for n in nomi | set(SINONIMI)}


NOTE = None


def nota(nome):
    global NOTE
    if NOTE is None:
        NOTE = _note()
    return chiave(nome) in NOTE


def canonico(nome):
    """Il nome della serie dopo i sinonimi (o il nome stesso, ripulito)."""
    nome = " ".join((nome or "").split())
    if not nome:
        return None
    return _CANONICO.get(chiave(nome), nome[0].upper() + nome[1:])


def stessa(a, b):
    """True se due nomi di serie sono la stessa serie (uguali dopo sinonimi e chiave, o uno inizia come l'altro:
    Manuali ↔ Manuali tecnici; non due serie note diverse come Contratti e Contratti di lavoro)."""
    ka, kb = chiave(canonico(a)), chiave(canonico(b))
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    corta, lunga = (ka, kb) if len(ka) < len(kb) else (kb, ka)
    if lunga[:len(corta)] != corta or len(corta[0]) < 4:
        return False
    return not (nota(a) and nota(b))


def scegli(proposta, esistenti):
    """(nome, nota) per una serie proposta nel posto dove ci sono già le serie `esistenti` (nomi). nome è quello di una
    serie esistente se è la stessa, se no il nome canonico; nota = True se la serie ha subito la sua cartella."""
    nome = canonico(proposta)
    if not nome:
        return None, False
    for e in esistenti:
        if stessa(nome, e):
            return e, True
    return nome, nota(nome)


def compatibile(serie, entita_id, tema):
    """False se la serie non può stare nel posto (entità `entita_id`, o tema `tema`): la serie di un tipo legato a un tema
    (Carte d'identità, Referti, Buste paga…) fuori dal suo tema, o le bollette di una casa sotto un tema."""
    if not serie:
        return True
    import classificatore_ia
    k = chiave(serie)
    for t in classificatore_ia.TIPI.values():
        if not t.serie or chiave(t.serie) != k:
            continue
        if t.ambito == "tema" and t.tema:
            return not entita_id and E.semplice(tema or "") == E.semplice(t.tema)
        if t.codice in ("bolletta_luce", "bolletta_gas", "bolletta_acqua"):
            # sotto uno dei temi dell'archivio no (in un'area privata una casa può essere un tema con il suo nome)
            return bool(entita_id) or E.semplice(tema or "") not in {E.semplice(x) for x in classificatore_ia.TEMI}
    return True


def tipo_per_nome(nome):
    """Il Tipo (classificatore_ia.TIPI) del nome di tipo di una scheda ('Referto ecografia' → referto), o None."""
    if not nome:
        return None
    import classificatore_ia
    n = E.semplice(nome)
    for t in classificatore_ia.TIPI.values():
        nomi = [t.nome] + [x for _p, x in t.nomi]
        if any(n == E.semplice(x) for x in nomi):
            return t
    for t in classificatore_ia.TIPI.values():
        if n.startswith(E.semplice(t.nome) + " ") and len(t.nome) >= 4:
            return t
    return None
