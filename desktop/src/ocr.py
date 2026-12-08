"""OCR delle scansioni e delle foto con il motore OCR di Windows (Windows.Media.Ocr).

Perché questo e non Tesseract o un modello: è già dentro Windows 10/11 (nessun programma da installare né da
distribuire con l'MSI, nessun modello da scaricare), lavora in locale, legge l'italiano con il pacchetto di lingua
"it-IT" (sul PC del server c'è) ed è veloce (circa mezzo secondo a pagina a 200 dpi, sul set di prova). Raddrizza da
solo le pagine un po' storte (`text_angle`), ma non quelle capovolte o girate di 90°: per quelle si prova a ruotare e si
tiene il verso con il testo più sensato. Da Python lo si usa con i pacchetti `winrt-*` (MIT), solo nel .venv.
Se il motore non c'è (lingua mancante, Windows vecchio) `disponibile()` è False e i file senza testo vanno in
Da confermare come "illeggibile": niente si perde. Nella fase 2 l'IA con visione potrà leggere al suo posto.
"""

import asyncio
import io
import re

from appdata import log

LINGUE = ("it-IT", "it", "en-US")   # la prima disponibile
_motore = None
_errore = None

# parole italiane frequenti nei documenti: servono solo a capire se un verso di lettura ha senso
# (solo parole di almeno tre lettere: le lettere sparse si trovano anche nel testo letto capovolto)
_COMUNI = set("""del della dei delle dal alla gli una per con che non totale importo data codice pagina fattura
scadenza periodo euro via nome cognome indirizzo numero anno servizio cliente pagamento sono questa""".split())


def _crea():
    global _motore, _errore
    if _motore is not None or _errore is not None:
        return _motore
    try:
        from winrt.windows.globalization import Language
        from winrt.windows.media.ocr import OcrEngine
        tags = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
        for want in LINGUE:
            match = next((t for t in tags if t.lower() == want.lower() or t.lower().startswith(want.lower() + "-")),
                         None)
            if match:
                _motore = OcrEngine.try_create_from_language(Language(match))
                if _motore is not None:
                    log(f"ocr: Windows OCR, language {match}")
                    return _motore
        _errore = f"no OCR language among {tags}"
    except Exception as e:  # noqa: BLE001 — senza OCR il server continua (file "illeggibili")
        _errore = repr(e)
    log(f"ocr: not available ({_errore})")
    return None


def disponibile():
    return _crea() is not None


async def _riconosci(motore, png):
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream
    stream = InMemoryRandomAccessStream()
    writer = DataWriter(stream)
    writer.write_bytes(png)
    await writer.store_async()
    await writer.flush_async()
    writer.detach_stream()
    stream.seek(0)
    decoder = await BitmapDecoder.create_async(stream)
    bitmap = await decoder.get_software_bitmap_async()
    result = await motore.recognize_async(bitmap)
    return "\n".join(line.text for line in result.lines)


def _png(img):
    from PIL import Image
    img = img.convert("RGB") if img.mode not in ("RGB", "L") else img
    limite = 6000   # Windows OCR rifiuta immagini oltre OcrEngine.max_image_dimension (10000): si sta larghi
    if max(img.size) > limite:
        f = limite / max(img.size)
        img = img.resize((round(img.width * f), round(img.height * f)), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def qualita(testo):
    """Quanto un testo letto sembra italiano vero: parole comuni, date e importi riconosciuti."""
    parole = re.findall(r"[a-zàèéìòù]{3,}", testo.lower())
    if not parole:
        return 0
    comuni = sum(1 for p in parole if p in _COMUNI)
    date = len(re.findall(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b", testo))
    return comuni + 2 * date


def leggi(img):
    """Testo di un'immagine (PIL). Prova anche capovolta e girata di 90° se il verso dritto non dà testo sensato.
    Torna (testo, rotazione in gradi applicata). Testo vuoto se non si legge niente o se l'OCR non c'è."""
    motore = _crea()
    if motore is None:
        return "", 0
    migliore, rot_migliore, punti_migliori = "", 0, -1
    for rot in (0, 180, 90, 270):
        prova = img if rot == 0 else img.rotate(rot, expand=True)
        try:
            testo = asyncio.run(_riconosci(motore, _png(prova)))
        except Exception as e:  # noqa: BLE001
            log(f"ocr: error {e!r}")
            return "", 0
        punti = qualita(testo)
        if punti > punti_migliori:
            migliore, rot_migliore, punti_migliori = testo, rot, punti
        # abbastanza parole sensate: questo è il verso giusto, inutile provare gli altri
        if punti >= 8:
            break
    return migliore, rot_migliore
