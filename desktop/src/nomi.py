"""Nomi dei file archiviati e cartelle dell'archivio (REQUISITI §5: D4, D6, D12; formato-indice §2.2).

    nome:     AAAA-MM-GG <Tipo> <Emittente> - <Entità>.<ext>
              senza entità niente " - <Entità>"; senza una data letta nel testo (T7): quella dei metadati (scatto
              della foto, creazione del PDF/Office) seguita da " (data?)", se no la data del file (ultima modifica)
              seguita da " (data file)", e solo se manca anche quella la data di arrivo con " (data?)";
              le copie di un quasi-duplicato (D8) hanno " (copia scansione)", " (copia foto)"… prima dell'estensione;
              un nome già presente prende " (2)", " (3)"… (lo decide chi sposta, con nas.nome_libero)
    cartella: <Area>/Archivio/<Entità o tema>/[<Serie>]/[<Anno>]
              anno solo per le serie periodiche e solo con una data letta nel testo (T7: con una data incerta il file
              sta nella serie); senza serie (un documento isolato, T7) il file sta direttamente nell'entità o nel tema
"""

import nas

# D6/D12 vogliono "(data?)", ma Windows non ammette "?" nei nomi dei file (né lo ammette SMB): si usa il punto di
# domanda a larghezza piena U+FF1F, che si vede uguale ed è valido ovunque. Da confermare con l'utente.
DATA_INCERTA = "(data？)"
DATA_FILE = "(data file)"      # T7: la data è solo quella dell'ultima modifica del file (spesso quella di una copia)


def data_da(doc):
    """Da dove viene la data di un documento (dizionario con le colonne di documenti): confidenze.data_da."""
    import json
    c = doc.get("confidenze")
    if isinstance(c, str):
        try:
            c = json.loads(c)
        except ValueError:
            c = {}
    return (c or {}).get("data_da")

FOTO = {"jpg", "jpeg", "png", "heic", "heif", "webp", "tif", "tiff", "bmp", "gif"}


def nome_file(data, data_incerta, tipo, emittente_breve, entita, estensione, etichetta=None, data_da=None):
    pezzi = [data or "0000-00-00"]
    if data_incerta:
        pezzi.append(DATA_FILE if data_da == "file" else DATA_INCERTA)
    pezzi.append(tipo or "Documento")
    if emittente_breve and emittente_breve.lower() not in (tipo or "").lower():
        pezzi.append(emittente_breve)
    nome = " ".join(pezzi)
    if entita:
        nome += f" - {entita}"
    if etichetta:
        nome += f" ({etichetta})"
    nome = nas.pulisci_nome(nome)
    return f"{nome}.{estensione}" if estensione else nome


def cartella(area, entita_o_tema, serie, periodica, data, data_incerta=False):
    parti = [area, nas.ARCHIVIO, nas.pulisci_nome(entita_o_tema)]
    if serie:
        parti.append(nas.pulisci_nome(serie))
        if periodica and data and not data_incerta:
            parti.append(data[:4])
    return "/".join(parti)


def etichetta_copia(estensione, digitale, altro_digitale):
    """Come si chiama la copia di un quasi-duplicato (D8): foto, scansione o ristampa (due PDF digitali)."""
    if estensione in FOTO:
        return "copia foto"
    if not digitale:
        return "copia scansione"
    if altro_digitale:
        return "copia ristampa"
    return "copia"


def con_etichetta(nome, etichetta):
    """'2026-03-16 Bolletta luce … - Casa A.pdf' + 'copia scansione' → '… - Casa A (copia scansione).pdf'."""
    base, punto, ext = nome.rpartition(".")
    if not punto:
        return f"{nome} ({etichetta})"
    return f"{base} ({etichetta}).{ext}"
