"""Estrazione del testo e anteprima della prima pagina (fase 1).

- PDF con testo: pypdf, pagina per pagina. Le pagine senza testo (scansioni dentro un PDF) passano all'OCR.
- PDF solo immagine: ogni pagina disegnata con pypdfium2 a 200 dpi e letta con l'OCR di Windows (ocr.py).
- Foto e immagini: OCR (con il verso corretto da EXIF e, se serve, ruotando).
- docx: paragrafi e tabelle (python-docx); xlsx: celle di ogni foglio (openpyxl), un foglio = una "pagina".
- TIFF multipagina: ogni pagina all'OCR. odt: il content.xml dentro lo zip (solo libreria standard). doc (Word
  97–2003): il testo dalla tabella dei pezzi del flusso WordDocument (olefile, BSD, puro Python: niente Office).
- zip: NON si scompatta (fase 1): motivo "archivio_compresso". Ogni altro formato: "formato_non_supportato". In
  tutti e due i casi il file va in Da confermare e il lotto continua.
- Anteprima: la prima pagina di PDF e immagini (docx e xlsx non hanno un motore di disegno senza Office: niente).

Le pagine del testo sono separate da '\f' (formato-indice §2.4).
"""

import mimetypes
import os
import re
from dataclasses import dataclass, field

import ocr
from appdata import log

DPI = 200
IMMAGINI = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp", ".gif"}
MIME = {".pdf": "application/pdf", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".tif": "image/tiff", ".tiff": "image/tiff", ".webp": "image/webp", ".heic": "image/heic",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".doc": "application/msword", ".xls": "application/vnd.ms-excel", ".txt": "text/plain",
        ".odt": "application/vnd.oasis.opendocument.text", ".zip": "application/zip"}
MIN_TESTO_PAGINA = 25   # caratteri alfanumerici sotto i quali una pagina di PDF si considera senza testo


@dataclass
class Estratto:
    testo: str = ""
    pagine: int | None = None
    digitale: bool = False        # True = PDF/Office con testo vero; False = scansione o foto
    testo_da: str = "nessuno"     # testo | ocr | nessuno
    mime: str = "application/octet-stream"
    anteprima: object = None      # PIL.Image della prima pagina, o None
    avvisi: list = field(default_factory=list)
    motivo: str | None = None     # archivio_compresso | formato_non_supportato: il file non si legge per scelta
    data_metadati: str | None = None   # 'AAAA-MM-GG' scritta nel file: scatto della foto, creazione del PDF/Office


def mime_di(path):
    ext = os.path.splitext(path)[1].lower()
    return MIME.get(ext) or mimetypes.guess_type(path)[0] or "application/octet-stream"


def _alnum(s):
    return sum(ch.isalnum() for ch in s)


SURROGATI = re.compile("[\ud800-\udfff]")


def senza_surrogati(s):
    """Toglie i surrogati spaiati (pypdf ne lascia in qualche PDF): in UTF-8 non si scrivono, e il giornale e l'indice
    davano UnicodeEncodeError lasciando il file in In arrivo."""
    return SURROGATI.sub("�", s) if s else s


def _pulisci(s):
    s = senza_surrogati(s)
    s = s.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")
    return re.sub(r"[ \t]+\n", "\n", s).strip()


def _pdf(path, e):
    import pypdf
    import pypdfium2 as pdfium
    testi = []
    try:
        reader = pypdf.PdfReader(path)
        for page in reader.pages:
            try:
                testi.append(_pulisci(page.extract_text() or ""))
            except Exception as ex:  # noqa: BLE001 — una pagina rotta non ferma le altre
                testi.append("")
                e.avvisi.append(f"pypdf: {ex!r}")
    except Exception as ex:  # noqa: BLE001
        e.avvisi.append(f"pypdf: {ex!r}")
    doc = pdfium.PdfDocument(path)
    try:
        n = len(doc)
        e.pagine = n
        if len(testi) != n:
            testi = (testi + [""] * n)[:n]
        con_testo = [_alnum(t) >= MIN_TESTO_PAGINA for t in testi]
        e.digitale = sum(con_testo) * 2 >= n and any(con_testo)
        usato_ocr = False
        for i in range(n):
            serve_img = i == 0 or not con_testo[i]
            if not serve_img:
                continue
            img = doc[i].render(scale=DPI / 72).to_pil()
            if not con_testo[i]:
                letto, rot = ocr.leggi(img)
                if letto.strip():
                    testi[i] = _pulisci(letto)
                    usato_ocr = True
                if rot and i == 0:
                    img = img.rotate(rot, expand=True)
            if i == 0:
                e.anteprima = img
        if any(_alnum(t) for t in testi):
            e.testo_da = "ocr" if usato_ocr and not e.digitale else "testo"
        e.testo = "\f".join(testi)
    finally:
        doc.close()


def _immagine(path, e):
    """Foto e immagini; i TIFF possono avere più pagine (scanner): ognuna va all'OCR."""
    from PIL import Image, ImageOps, ImageSequence
    testi = []
    with Image.open(path) as im:
        n = getattr(im, "n_frames", 1) or 1
        for i, frame in enumerate(ImageSequence.Iterator(im)):
            frame.load()
            img = (ImageOps.exif_transpose(frame) if i == 0 else frame).convert("RGB")
            letto, rot = ocr.leggi(img)
            if rot:
                img = img.rotate(rot, expand=True)
            if i == 0:
                e.anteprima = img
            testi.append(_pulisci(letto))
    e.pagine = n
    e.testo = "\f".join(testi)
    e.testo_da = "ocr" if _alnum(e.testo) else "nessuno"


def _docx(path, e):
    import docx
    d = docx.Document(path)
    righe = [p.text for p in d.paragraphs]
    for table in d.tables:
        for row in table.rows:
            celle = []
            for c in row.cells:
                if c.text not in celle:   # le celle unite si ripetono
                    celle.append(c.text)
            righe.append("\t".join(celle))
    e.testo = _pulisci("\n".join(righe))
    e.digitale = True
    e.testo_da = "testo" if _alnum(e.testo) else "nessuno"
    try:
        pagine = d.part.package.app_properties if hasattr(d.part.package, "app_properties") else None
        e.pagine = int(pagine.pages) if pagine is not None and pagine.pages else None
    except Exception:  # noqa: BLE001
        e.pagine = None


def _cella(v):
    import datetime as dt
    if isinstance(v, dt.datetime):
        return v.strftime("%d/%m/%Y") if not (v.hour or v.minute) else v.strftime("%d/%m/%Y %H:%M")
    if isinstance(v, dt.date):
        return v.strftime("%d/%m/%Y")
    if isinstance(v, float):
        return f"{v:.2f}".replace(".", ",")
    return str(v)


def _xlsx(path, e):
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    try:
        fogli = []
        for ws in wb.worksheets:
            righe = []
            for row in ws.iter_rows(values_only=True):
                celle = [_cella(v) for v in row if v is not None and str(v).strip() != ""]
                if celle:
                    righe.append("\t".join(celle))
            fogli.append("\n".join(righe))
    finally:
        wb.close()
    e.testo = "\f".join(_pulisci(f) for f in fogli)
    e.pagine = len(fogli)
    e.digitale = True
    e.testo_da = "testo" if _alnum(e.testo) else "nessuno"


def _txt(path, e):
    with open(path, "rb") as f:
        raw = f.read()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            e.testo = _pulisci(raw.decode(enc))
            break
        except UnicodeDecodeError:
            continue
    e.pagine = 1
    e.digitale = True
    e.testo_da = "testo" if _alnum(e.testo) else "nessuno"


ODT_NS = "urn:oasis:names:tc:opendocument:xmlns:text:1.0"
ODT_TAB = "urn:oasis:names:tc:opendocument:xmlns:table:1.0"


def _odt_testo(el):
    """Il testo di un paragrafo ODF, con gli spazi multipli (<text:s c="3"/>), le tabulazioni e gli a capo."""
    pezzi = [el.text or ""]
    for figlio in el:
        tag = figlio.tag.split("}")[-1]
        if tag == "s":
            pezzi.append(" " * int(figlio.get(f"{{{ODT_NS}}}c", "1")))
        elif tag == "tab":
            pezzi.append("\t")
        elif tag == "line-break":
            pezzi.append("\n")
        else:
            pezzi.append(_odt_testo(figlio))
        pezzi.append(figlio.tail or "")
    return "".join(pezzi)


def _odt(path, e):
    import xml.etree.ElementTree as ET
    import zipfile
    with zipfile.ZipFile(path) as z:
        radice = ET.fromstring(z.read("content.xml"))
    righe = []

    def visita(el):
        tag = el.tag
        if tag in (f"{{{ODT_NS}}}p", f"{{{ODT_NS}}}h"):
            righe.append(_odt_testo(el))
        elif tag == f"{{{ODT_TAB}}}table-row":
            celle = []
            for c in el:
                if c.tag == f"{{{ODT_TAB}}}table-cell":
                    celle.append(" ".join(_odt_testo(p) for p in c.iter() if p.tag == f"{{{ODT_NS}}}p"))
            righe.append("\t".join(celle))
        else:
            for figlio in el:
                visita(figlio)

    visita(radice)
    e.testo = _pulisci("\n".join(righe))
    e.digitale = True
    e.testo_da = "testo" if _alnum(e.testo) else "nessuno"


def _doc(path, e):
    """Word 97–2003. Il testo sta nel flusso WordDocument, a pezzi: la tabella dei pezzi (Clx/PlcPcd, nel flusso
    0Table o 1Table) dice dove sta ogni pezzo e se è in cp1252 (compresso) o in UTF-16 (MS-DOC §2.8.35, §2.9.177)."""
    import struct

    import olefile
    with olefile.OleFileIO(path) as ole:
        wd = ole.openstream("WordDocument").read()
        if struct.unpack_from("<H", wd, 0)[0] != 0xA5EC:
            raise ValueError("non è un documento Word 97-2003")
        flags = struct.unpack_from("<H", wd, 0x0A)[0]
        if flags & 0x0100:
            raise ValueError("documento cifrato")
        tavola = "1Table" if flags & 0x0200 else "0Table"
        fc_clx, lcb_clx = struct.unpack_from("<II", wd, 0x01A2)
        tbl = ole.openstream(tavola).read()
    clx = tbl[fc_clx:fc_clx + lcb_clx]
    i = 0
    while i < len(clx) and clx[i] == 0x01:            # Prc: proprietà, si saltano
        i += 3 + struct.unpack_from("<H", clx, i + 1)[0]
    if i >= len(clx) or clx[i] != 0x02:
        raise ValueError("tabella dei pezzi non trovata")
    lcb = struct.unpack_from("<I", clx, i + 1)[0]
    plc = clx[i + 5:i + 5 + lcb]
    n = (lcb - 4) // 12
    cps = struct.unpack_from(f"<{n + 1}I", plc, 0)
    pezzi = []
    for k in range(n):
        fc = struct.unpack_from("<I", plc, 4 * (n + 1) + 8 * k + 2)[0]
        lung = cps[k + 1] - cps[k]
        if fc & 0x40000000:
            off = (fc & 0x3FFFFFFF) // 2
            pezzi.append(wd[off:off + lung].decode("cp1252", "replace"))
        else:
            pezzi.append(wd[fc:fc + 2 * lung].decode("utf-16-le", "replace"))
    testo = "".join(pezzi)
    # caratteri speciali di Word: 13 fine paragrafo, 7 fine cella, 11 a capo, 12 interruzione di pagina; i campi
    # (19 inizio, 20 separatore, 21 fine) tengono solo il risultato
    testo = re.sub(r"\x13[^\x13\x14\x15]*\x14", "", testo)
    testo = re.sub(r"\x13[^\x13\x14\x15]*\x15", "", testo)
    testo = testo.translate({13: "\n", 7: "\t", 11: "\n", 12: "\f", 21: None, 1: None, 8: None})
    testo = "".join(ch for ch in testo if ch in "\n\t\f" or ord(ch) >= 32)
    e.testo = _pulisci(testo)
    e.digitale = True
    e.testo_da = "testo" if _alnum(e.testo) else "nessuno"


def estrai(path):
    """Testo, pagine, anteprima di un file. Non solleva eccezioni per file rotti: li segnala in `avvisi` e torna
    un Estratto senza testo (il file andrà in Da confermare come illeggibile)."""
    e = Estratto(mime=mime_di(path))
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            _pdf(path, e)
        elif ext in IMMAGINI:
            _immagine(path, e)
        elif ext == ".docx":
            _docx(path, e)
        elif ext == ".xlsx":
            _xlsx(path, e)
        elif ext == ".txt":
            _txt(path, e)
        elif ext == ".odt":
            _odt(path, e)
        elif ext == ".doc":
            _doc(path, e)
        elif ext == ".zip":
            e.motivo = "archivio_compresso"
        else:
            e.motivo = "formato_non_supportato"
            e.avvisi.append(f"formato non letto: {ext or '(senza estensione)'}")
    except Exception as ex:  # noqa: BLE001 — file rovinato o protetto da password
        e.avvisi.append(f"{type(ex).__name__}: {ex}")
        log(f"estrazione: {path}: {ex!r}")
    e.testo = senza_surrogati(e.testo)
    if not e.motivo:
        e.data_metadati = data_metadati(path)
    return e


def _data_valida(v):
    """'AAAA-MM-GG' da una data dei metadati, se plausibile: dal 1980 a oggi (i modelli di Word hanno date del 1601 o
    del 1899, le fotocamere senza orologio il 2000-01-01 o il futuro)."""
    import datetime as dt
    if isinstance(v, dt.datetime):
        v = v.date()
    if isinstance(v, str):
        m = re.match(r"\s*(?:D:)?(\d{4})[-:]?(\d{2})[-:]?(\d{2})", v)
        if not m:
            return None
        try:
            v = dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    if not isinstance(v, dt.date) or not (dt.date(1980, 1, 1) <= v <= dt.date.today()) or (v.month, v.day) == (1, 1) \
            and v.year in (1980, 2000):
        return None
    return v.isoformat()


def data_metadati(path):
    """La data che il file porta con sé (T7): data di scatto (EXIF) di foto e scansioni, data di creazione di PDF,
    docx, xlsx, odt e doc. Meno sicura di quella letta nel testo (un PDF rifatto, una foto scattata anni dopo): nel nome
    del file si segna con «(data？)». None se non c'è o non è plausibile."""
    ext = os.path.splitext(path)[1].lower()
    try:
        if ext == ".pdf":
            import pypdf
            info = pypdf.PdfReader(path).metadata or {}
            return _data_valida(str(info.get("/CreationDate") or "")) or _data_valida(str(info.get("/ModDate") or ""))
        if ext in IMMAGINI or ext in (".heic", ".heif"):
            from PIL import Image
            with Image.open(path) as im:
                ex = im.getexif()
                sotto = ex.get_ifd(0x8769)
                return _data_valida(str(sotto.get(36867) or sotto.get(36868) or ex.get(306) or ""))
        if ext == ".docx":
            import docx
            cp = docx.Document(path).core_properties
            return _data_valida(cp.created) or _data_valida(cp.modified)
        if ext == ".xlsx":
            import openpyxl
            wb = openpyxl.load_workbook(path, read_only=True)
            try:
                return _data_valida(wb.properties.created) or _data_valida(wb.properties.modified)
            finally:
                wb.close()
        if ext == ".odt":
            import zipfile
            with zipfile.ZipFile(path) as z:
                meta = z.read("meta.xml").decode("utf-8", "replace")
            m = re.search(r"<meta:creation-date>([^<]+)<", meta)
            return _data_valida(m.group(1)) if m else None
        if ext == ".doc":
            import olefile
            with olefile.OleFileIO(path) as ole:
                md = ole.get_metadata()
            return _data_valida(md.create_time) or _data_valida(md.last_saved_time)
    except Exception:  # noqa: BLE001 — metadati rotti: nessuna data, il resto va avanti
        return None
    return None


def salva_anteprime(img, grande, piccola, lato=1200, lato_mini=300):
    """Prima pagina in WebP (qualità 80): `grande` con 1200 px sul lato lungo, `piccola` con 300 (formato-indice §1.1).
    Scrittura atomica (file nascosto e poi rinomina)."""
    from PIL import Image
    for dest, max_lato in ((grande, lato), (piccola, lato_mini)):
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        im = img.copy()
        im.thumbnail((max_lato, max_lato), Image.LANCZOS)
        tmp = os.path.join(os.path.dirname(dest), "." + os.path.basename(dest) + ".tmp")
        im.save(tmp, "WEBP", quality=80)
        os.replace(tmp, dest)
