r"""Crea un set di documenti FINTI per provare DCR (aree, entità, serie, nomi, duplicati, pratiche).

    python desktop/tools/make_demo_docs.py CARTELLA [--sovrascrivi] [--seme N]

Simula due ingressi CARTELLA\Marco\In arrivo e CARTELLA\Giulia\In arrivo (aree inventate, D3) con bollette luce
e gas di due case, F24, referti, buste paga, un contratto, una garanzia, PDF con testo, PDF solo immagine (scansioni
storte o capovolte), foto JPG, un .docx, un .xlsx, duplicati esatti (anche tra persone), quasi-duplicati, una
cartella-pratica e casi da confermare (entità nuova, entità incerta, area dubbia, illeggibile).
Scrive anche CARTELLA\registro-iniziale.json (le entità già note all'avvio, D5) e CARTELLA\atteso.json: per ogni
file area, esito, cartella e nome finali secondo D4, D6, D7, D8, per misurare server e IA. La data di modifica di
ogni file è la sua data di arrivo. Alla fine riapre ogni file e controlla che si legga.

Nomi, indirizzi, codici, importi ed emittenti sono INVENTATI; ogni pagina porta la scritta "DOCUMENTO FITTIZIO".
Le case sono segnaposto (Casa A, Casa B): si cambiano in ENTITA qui sotto.
Non cancella mai niente: se CARTELLA contiene già il set si ferma, salvo --sovrascrivi (riscrive solo i suoi file).
"""

import argparse
import datetime as dt
import hashlib
import json
import math
import os
import random
import shutil
import sys
import zlib

import docx
import openpyxl
from docx.shared import Pt
from fpdf import FPDF
from openpyxl.styles import Font
from PIL import Image, ImageChops, ImageDraw, ImageEnhance, ImageFilter, ImageFont

DPI = 200                      # risoluzione di scansioni e foto
FITTIZIO = "DOCUMENTO FITTIZIO - set di prova DCR - dati inventati, nessun valore"
D = dt.date

# --- Entità segnaposto (le "chiavi" della serie). Indizi = ciò che l'IA dovrebbe usare per riconoscerle.
ENTITA = {
    "casa_a": {"nome": "Casa A", "tipo": "casa", "indirizzo": "Via dei Tigli 12", "citta": "99001 Città Alfa (XA)",
               "pod": "IT999E00110001", "pdr": "99900000110001", "codice_comune": "X001", "residente": True},
    "casa_b": {"nome": "Casa B", "tipo": "casa", "indirizzo": "Via del Faro 3", "citta": "99002 Città Beta (XB)",
               "pod": "IT999E00220002", "pdr": "99900000220002", "codice_comune": "X002", "residente": False},
    "persona_1": {"nome": "Marco Bianchi", "tipo": "persona", "cf": "BNCMRC80A01Z999K", "nascita": "01/01/1980"},
    "persona_2": {"nome": "Giulia Verdi", "tipo": "persona", "cf": "VRDGLI82B41Z999P", "nascita": "01/02/1982"},
}
# Una casa che NON è tra le entità (es. di un parente): deve finire in "Da confermare".
CASA_C = {"indirizzo": "Via delle Rose 8", "citta": "99003 Città Gamma (XC)", "pod": "IT999E00330003"}

EMITTENTI = {
    "elettra": ("Elettra Energia S.p.A.", (20, 90, 160)),
    "gasnord": ("GasNord Servizi S.r.l.", (200, 90, 20)),
    "metanosud": ("Metano Sud S.p.A.", (40, 130, 70)),
}

# ----------------------------------------------------------------------------------------------- font

def _cerca_font(*nomi):
    cartelle = [os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts"),
                "/usr/share/fonts/truetype/dejavu", "/Library/Fonts"]
    for nome in nomi:
        for c in cartelle:
            p = os.path.join(c, nome)
            if os.path.exists(p):
                return p
    sys.exit(f"Font non trovato: {nomi}")


FONT = {("sans", False): _cerca_font("arial.ttf", "DejaVuSans.ttf"),
        ("sans", True): _cerca_font("arialbd.ttf", "DejaVuSans-Bold.ttf")}
_pil_cache = {}


def pil_font(bold, px):
    k = (bold, px)
    if k not in _pil_cache:
        _pil_cache[k] = ImageFont.truetype(FONT[("sans", bold)], px)
    return _pil_cache[k]


def larghezza_mm(s, size, bold=False):
    return pil_font(bold, 100).getlength(s) * size / 100 * 25.4 / 72


# ----------------------------------------------------------------------------------------------- pagine

class Pagina:
    """Una pagina A4 descritta in mm: la stessa descrizione diventa PDF con testo o immagine (scansione, foto)."""

    def __init__(self):
        self.el = []

    def testo(self, x, y, s, size=10, bold=False, align="L", color=(0, 0, 0)):
        self.el.append(("t", x, y, str(s), size, bold, align, color))

    def riquadro(self, x, y, w, h, fill=None, stroke=(0, 0, 0)):
        self.el.append(("r", x, y, w, h, fill, stroke))

    def linea(self, x1, y1, x2, y2, color=(0, 0, 0)):
        self.el.append(("l", [(x1, y1), (x2, y2)], color, 0.25))

    def firma(self, x, y, w, rnd):
        f = rnd.uniform(3, 6)
        pts = [(x + w * i / 40, y - 2.5 * rnd.uniform(0.6, 1) * math.sin(i / 40 * math.pi * f + i * 0.3))
               for i in range(41)]
        self.el.append(("l", pts, (20, 30, 120), 0.45))

    def paragrafo(self, x, y, w, testo, size=10, interlinea=None):
        h = interlinea or size * 0.45
        for blocco in testo.split("\n"):
            riga = ""
            for parola in blocco.split():
                prova = (riga + " " + parola).strip()
                if larghezza_mm(prova, size) > w and riga:
                    self.testo(x, y, riga, size)
                    y += h
                    riga = parola
                else:
                    riga = prova
            self.testo(x, y, riga, size)
            y += h
        return y

    def tabella(self, x, y, larghezze, righe, size=9, h=6.5, allinea=None, intestazione=True):
        for i, r in enumerate(righe):
            testa = intestazione and i == 0
            if testa:
                self.riquadro(x, y, sum(larghezze), h, fill=(228, 230, 235))
            cx = x
            for j, (w, c) in enumerate(zip(larghezze, r)):
                a = allinea[j] if allinea else "L"
                self.riquadro(cx, y, w, h)
                self.testo(cx + 1.5 if a == "L" else cx + w - 1.5, y + h - 2, c, size, testa, a)
                cx += w
            y += h
        return y

    def sezione(self, y, titolo, color=(60, 60, 60)):
        self.testo(15, y, titolo.upper(), 9, True, color=color)
        self.linea(15, y + 1.5, 195, y + 1.5, color)
        return y + 7


def piede(pagine):
    for n, p in enumerate(pagine, 1):
        p.linea(15, 283, 195, 283, (150, 150, 150))
        p.testo(15, 288, FITTIZIO, 7, color=(120, 120, 120))
        p.testo(195, 288, f"Pagina {n} di {len(pagine)}", 7, align="R", color=(120, 120, 120))
    return pagine


def scrivi_pdf(pagine, path, titolo, autore, quando, produttore="Sistema documentale (fittizio)"):
    pdf = FPDF(unit="mm", format="A4")
    pdf.set_auto_page_break(False)
    pdf.add_font("sans", "", FONT[("sans", False)])
    pdf.add_font("sans", "B", FONT[("sans", True)])
    pdf.set_title(titolo)
    pdf.set_author(autore)
    pdf.set_creator(produttore)
    pdf.set_producer(produttore)
    pdf.set_creation_date(dt.datetime(quando.year, quando.month, quando.day, 10, 0, tzinfo=dt.timezone.utc))
    for p in pagine:
        pdf.add_page()
        for e in p.el:
            if e[0] == "t":
                _, x, y, s, size, bold, align, color = e
                pdf.set_font("sans", "B" if bold else "", size)
                pdf.set_text_color(*color)
                w = pdf.get_string_width(s)
                pdf.text(x - (w if align == "R" else w / 2 if align == "C" else 0), y, s)
            elif e[0] == "r":
                _, x, y, w, h, fill, stroke = e
                if fill:
                    pdf.set_fill_color(*fill)
                if stroke:
                    pdf.set_draw_color(*stroke)
                    pdf.set_line_width(0.2)
                pdf.rect(x, y, w, h, style=("F" if fill else "") + ("D" if stroke else ""))
            else:
                _, pts, color, lw = e
                pdf.set_draw_color(*color)
                pdf.set_line_width(lw)
                pdf.polyline(pts)
    pdf.output(path)


def raster(p, dpi=DPI):
    k = dpi / 25.4
    img = Image.new("RGB", (round(210 * k), round(297 * k)), "white")
    d = ImageDraw.Draw(img)
    for e in p.el:
        if e[0] == "t":
            _, x, y, s, size, bold, align, color = e
            d.text((x * k, y * k), s, font=pil_font(bold, round(size * dpi / 72)), fill=color,
                   anchor={"L": "ls", "R": "rs", "C": "ms"}[align])
        elif e[0] == "r":
            _, x, y, w, h, fill, stroke = e
            d.rectangle([x * k, y * k, (x + w) * k, (y + h) * k], fill=fill, outline=stroke,
                        width=max(1, round(0.2 * k)) if stroke else 0)
        else:
            _, pts, color, lw = e
            d.line([(a * k, b * k) for a, b in pts], fill=color, width=max(1, round(lw * k)), joint="curve")
    return img


# ----------------------------------------------------------------------------------------------- effetti

def scansione(img, rnd, angolo=0.0, capovolta=False):
    g = img.convert("L").filter(ImageFilter.GaussianBlur(0.7))
    rumore = Image.frombytes("L", g.size, rnd.randbytes(g.width * g.height))   # dal seme: file ripetibili
    g = Image.blend(g, rumore.filter(ImageFilter.GaussianBlur(0.8)), 0.08)    # carta grigia e granulosa
    g = g.rotate(angolo, Image.Resampling.BICUBIC, fillcolor=rnd.randint(150, 190))   # foglio storto sul vetro
    d = ImageDraw.Draw(g)
    d.rectangle([0, 0, g.width, rnd.randint(8, 25)], fill=70)          # bordo del coperchio
    if capovolta:
        g = g.rotate(180)
    return g


def scrivi_scansione(immagini, path, quando, produttore="Scanner Demo SD-100"):
    t = dt.datetime(quando.year, quando.month, quando.day, 9, 30).timetuple()
    immagini[0].save(path, "PDF", resolution=DPI, save_all=True, append_images=immagini[1:], quality=70,
                     title="", producer=produttore, creator=produttore, creationDate=t, modDate=t)


def _coeff_prospettiva(dst, src):
    """Coefficienti per Image.transform(PERSPECTIVE): punto d'uscita dst -> punto d'origine src."""
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    n = 8
    m = [row + [val] for row, val in zip(a, b)]
    for c in range(n):
        piv = max(range(c, n), key=lambda r: abs(m[r][c]))
        m[c], m[piv] = m[piv], m[c]
        for r in range(n):
            if r != c:
                f = m[r][c] / m[c][c]
                m[r] = [x - f * y for x, y in zip(m[r], m[c])]
    return [m[i][n] / m[i][i] for i in range(n)]


def foto(img, rnd, W=3000, H=4000, riempi=False):
    """Foto del foglio fatta col telefono: tavolo di legno, prospettiva, ombra, luce non uniforme."""
    bg = Image.new("RGB", (W, H))
    d = ImageDraw.Draw(bg)
    base = (rnd.randint(110, 140), rnd.randint(78, 95), rnd.randint(50, 62))
    for y0 in range(0, H, 260):
        c = tuple(max(0, v + rnd.randint(-12, 12)) for v in base)
        d.rectangle([0, y0, W, y0 + 260], fill=c)
        for _ in range(25):
            yy = y0 + rnd.randint(0, 260)
            d.line([(0, yy), (W, yy + rnd.randint(-30, 30))], fill=tuple(v - 18 for v in c), width=2)
        d.line([(0, y0), (W, y0)], fill=tuple(v - 45 for v in c), width=5)
    bg = bg.filter(ImageFilter.GaussianBlur(2))
    pw, ph = img.size
    cx, cy = W / 2 + rnd.uniform(-80, 80), H / 2 + rnd.uniform(-80, 80)
    w = W * (1.3 if riempi else 0.78)
    h = w * ph / pw
    if not riempi and h > H * 0.9:
        h = H * 0.9
        w = h * pw / ph
    ang = math.radians(rnd.uniform(-6, 6))
    j = W * 0.035
    quad = []
    for sx, sy in [(-1, -1), (1, -1), (1, 1), (-1, 1)]:
        x, y = sx * w / 2 + rnd.uniform(-j, j), sy * h / 2 + rnd.uniform(-j, j)
        if sy < 0:                                   # bordo alto più lontano: si stringe
            x *= 0.92
        quad.append((cx + x * math.cos(ang) - y * math.sin(ang), cy + x * math.sin(ang) + y * math.cos(ang)))
    k = _coeff_prospettiva(quad, [(0, 0), (pw, 0), (pw, ph), (0, ph)])
    foglio = img.convert("RGB").transform((W, H), Image.Transform.PERSPECTIVE, k, Image.Resampling.BICUBIC)
    maschera = Image.new("L", img.size, 255).transform((W, H), Image.Transform.PERSPECTIVE, k)
    ombra = ImageChops.offset(maschera, 35, 45).filter(ImageFilter.GaussianBlur(35)).point(lambda v: v * 0.6)
    bg = Image.composite(ImageEnhance.Brightness(bg).enhance(0.45), bg, ombra)
    out = Image.composite(foglio, bg, maschera)
    luce = Image.linear_gradient("L").resize((W, H)).rotate(rnd.choice([0, 90, 180, 270]))
    luce = luce.resize((W, H)).point(lambda v: 255 - int(v * 0.28))
    out = ImageChops.multiply(out, Image.merge("RGB", [luce] * 3))
    return out.filter(ImageFilter.GaussianBlur(1.1))


def scrivi_jpg(img, path, quando, ora="10:15:33"):
    exif = Image.Exif()
    stamp = quando.strftime("%Y:%m:%d ") + ora
    exif[0x010F], exif[0x0110], exif[0x0132] = "Demo Phone", "Demo Phone 1", stamp
    exif.get_ifd(0x8769)[0x9003] = stamp
    img.save(path, "JPEG", quality=85, exif=exif)


# ----------------------------------------------------------------------------------------------- formati

def euro(v):
    return "€ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


def data_it(d):
    return d.strftime("%d/%m/%Y")


def numero_it(v, dec=0):
    return f"{v:,.{dec}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def intestazione(p, nome, colore, riga2="Servizio clienti 800 000 000 (numero fittizio)"):
    p.riquadro(0, 0, 210, 26, fill=colore, stroke=None)
    p.testo(15, 16, nome, 19, True, color=(255, 255, 255))
    p.testo(195, 11, riga2, 8, align="R", color=(255, 255, 255))
    p.testo(195, 18, "www.esempio.invalid", 8, align="R", color=(255, 255, 255))


# ----------------------------------------------------------------------------------------------- documenti

def bolletta(kind, casa_id, em, numero, emissione, da, a, scadenza, consumo, rnd, intestatario=None, casa=None):
    """Bolletta luce/gas di 2 pagine. Le bollette di Casa B hanno la residenza dell'intestatario a Casa A:
    la casa giusta si capisce solo dall'indirizzo di fornitura e dal POD/PDR."""
    casa = casa or ENTITA[casa_id]
    pers = intestatario or ENTITA["persona_1"]
    res = ENTITA["casa_a"]
    nome, colore = EMITTENTI[em]
    luce = kind == "luce"
    u = "kWh" if luce else "Smc"
    if luce:
        voci = [("Spesa per la materia energia", consumo * 0.145), ("Spesa per il trasporto e la gestione del contatore",
                consumo * 0.035 + 11.5), ("Spesa per oneri di sistema", consumo * 0.03), ("Imposte (accise)", consumo * 0.0227)]
    else:
        voci = [("Spesa per la materia gas naturale", consumo * 0.62), ("Spesa per il trasporto e la gestione del contatore",
                consumo * 0.15 + 9), ("Spesa per oneri di sistema", consumo * 0.05), ("Imposte (accise e addizionale)", consumo * 0.17)]
    voci = [(t, round(v, 2)) for t, v in voci]
    imponibile = round(sum(v for _, v in voci), 2)
    iva = round(imponibile * 0.10, 2)
    totale = round(imponibile + iva, 2)

    p1 = Pagina()
    intestazione(p1, nome, colore)
    p1.testo(15, 38, f"Bolletta per la fornitura di {'energia elettrica' if luce else 'gas naturale'}", 14, True)
    p1.testo(15, 45, f"Fattura n. {numero} del {data_it(emissione)}", 10)
    p1.riquadro(15, 52, 90, 32, fill=(240, 244, 250))
    p1.testo(19, 60, "Totale da pagare", 10, True)
    p1.testo(19, 72, euro(totale), 22, True, color=colore)
    p1.testo(19, 80, f"Scadenza {data_it(scadenza)}", 10, True)
    p1.riquadro(115, 52, 80, 32)
    p1.testo(118, 58, "Intestatario", 8, color=(110, 110, 110))
    p1.testo(118, 64, pers["nome"].upper(), 10, True)
    p1.testo(118, 69, res["indirizzo"], 9)
    p1.testo(118, 74, res["citta"], 9)
    p1.testo(118, 80, "C.F. " + pers.get("cf", "-"), 8)
    y = p1.sezione(95, "Dati della fornitura", colore)
    y = p1.tabella(15, y, [70, 110], [
        ("Indirizzo di fornitura", f"{casa['indirizzo']}, {casa['citta']}"),
        ("Codice POD" if luce else "Codice PDR", casa["pod"] if luce else casa.get("pdr", "-")),
        ("Codice cliente", f"CL-{zlib.crc32((pers['nome'] + em).encode()) % 10**7:07d}"),
        ("Periodo di fatturazione", f"dal {data_it(da)} al {data_it(a)}"),
        ("Tipologia", "Uso domestico " + ("residente" if casa.get("residente") else "non residente")),
        ("Potenza impegnata" if luce else "Classe del contatore", "3 kW" if luce else "G4"),
        ("Consumo nel periodo", f"{numero_it(consumo)} {u} (letture reali)"),
    ], intestazione=False)
    y = p1.sezione(y + 10, "Riepilogo importi", colore)
    righe = [("Voce", "Importo")] + [(t, euro(v)) for t, v in voci]
    righe += [("Totale imponibile", euro(imponibile)), ("IVA 10%", euro(iva)), ("TOTALE BOLLETTA", euro(totale))]
    y = p1.tabella(15, y, [140, 40], righe, allinea="LR")
    y = p1.sezione(y + 10, "Pagamento", colore)
    p1.paragrafo(15, y, 180, "Modalità di pagamento: addebito diretto sul conto corrente (SDD). L'importo verrà "
                 f"addebitato alla data di scadenza del {data_it(scadenza)}. Conserva questa bolletta: "
                 "le informazioni sui consumi sono a pagina 2.")
    p2 = Pagina()
    intestazione(p2, nome, colore)
    y = p2.sezione(40, "Storico dei consumi", colore)
    storico = [("Periodo", f"Consumo ({u})")]
    m = da
    for i in range(6):
        m = (m.replace(day=1) - dt.timedelta(days=55)).replace(day=1)
        storico.append((m.strftime("%m/%Y"), numero_it(max(5, consumo * rnd.uniform(0.6, 1.4)))))
    y = p2.tabella(15, y, [60, 50], storico, allinea="LR")
    y = p2.sezione(y + 10, "Comunicazioni", colore)
    p2.paragrafo(15, y, 180, "Questa bolletta è un documento di prova generato automaticamente. Il testo che segue "
                 "imita le comunicazioni dei venditori: per reclami o informazioni puoi scrivere al servizio clienti "
                 "indicando il codice cliente e il codice " + ("POD" if luce else "PDR") + " della fornitura. "
                 "Il bonus sociale, il mercato libero e le offerte sono descritti sul sito del venditore.\n"
                 f"Fornitura: {casa['indirizzo']}, {casa['citta']}.")
    return piede([p1, p2]), totale


def f24(pers, casa_id, righe, scadenza, pagato=None):
    """F24 semplificato (sezione IMU e altri tributi locali)."""
    casa = ENTITA[casa_id]
    p = Pagina()
    p.testo(15, 18, "MODELLO DI PAGAMENTO UNIFICATO F24", 15, True)
    p.testo(15, 25, "fac-simile semplificato per prove - non utilizzabile per pagamenti", 9, color=(120, 120, 120))
    p.testo(195, 18, "DELEGA IRREVOCABILE A: Banca Demo", 9, align="R")
    p.testo(195, 24, "Agenzia 001 - Città Alfa", 9, align="R")
    y = p.sezione(38, "Contribuente")
    nome, cognome = pers["nome"].split()
    y = p.tabella(15, y, [45, 45, 45, 45], [("Codice fiscale", "Cognome", "Nome", "Data di nascita"),
                                            (pers["cf"], cognome.upper(), nome.upper(), pers["nascita"])])
    y = p.tabella(15, y + 3, [180], [("Domicilio fiscale",), (f"{ENTITA['casa_a']['indirizzo']}, {ENTITA['casa_a']['citta']}",)])
    y = p.sezione(y + 10, "Sezione IMU e altri tributi locali")
    tab = [("Cod. ente", "Acc.", "Saldo", "N. imm.", "Cod. tributo", "Anno rif.", "Importo a debito")]
    for cod_trib, acconto, nimm, importo in righe:
        tab.append((casa["codice_comune"], "X" if acconto else "", "" if acconto else "X", str(nimm),
                    cod_trib, "2026", euro(importo)))
    totale = round(sum(r[3] for r in righe), 2)
    tab.append(("", "", "", "", "", "TOTALE", euro(totale)))
    y = p.tabella(15, y, [24, 14, 16, 18, 30, 26, 52], tab, allinea="LLLLLLR")
    y = p.sezione(y + 10, "Saldo finale")
    p.testo(15, y + 4, f"SALDO FINALE  {euro(totale)}", 13, True)
    p.testo(15, y + 13, f"Data di scadenza del versamento: {data_it(scadenza)}", 10)
    p.testo(15, y + 20, f"Codice ente {casa['codice_comune']} = Comune di {casa['citta'].split(' ', 1)[1]}", 9,
            color=(90, 90, 90))
    if pagato:
        p.riquadro(110, y + 30, 85, 28, stroke=(150, 20, 20))
        p.testo(152.5, y + 39, "QUIETANZA - PAGATO", 12, True, "C", (150, 20, 20))
        p.testo(152.5, y + 46, f"il {data_it(pagato)} - Banca Demo", 9, align="C", color=(150, 20, 20))
        cro = f"{zlib.crc32(repr((righe, pagato)).encode()):020d}"    # un CRO diverso per ogni pagamento
        p.testo(152.5, y + 52, f"CRO {cro}", 8, align="C", color=(150, 20, 20))
    else:
        p.testo(15, y + 30, "Firma del contribuente", 9)
        p.linea(15, y + 42, 80, y + 42)
    return piede([p]), totale


def referto_analisi(pers, data, rnd):
    p = Pagina()
    intestazione(p, "Laboratorio Analisi Cliniche Demo", (120, 40, 90), "Via Esempio 1 - 99001 Città Alfa")
    p.testo(15, 38, "REFERTO DI LABORATORIO", 14, True)
    y = p.tabella(15, 44, [90, 90], [("Paziente: " + pers["nome"].upper(), "Data di nascita: " + pers["nascita"]),
                                     ("C.F. " + pers["cf"], "Data prelievo: " + data_it(data)),
                                     ("N. accettazione: 2026/" + str(rnd.randint(1000, 9999)), "Medico richiedente: Dott. Demo")],
                  intestazione=False)
    esami = [("Esame", "Risultato", "Unità", "Valori di riferimento"),
             ("Emoglobina", numero_it(rnd.uniform(12.5, 14.5), 1), "g/dL", "12,0 - 16,0"),
             ("Globuli bianchi", numero_it(rnd.uniform(5, 8), 2), "10^3/µL", "4,00 - 10,00"),
             ("Piastrine", str(rnd.randint(180, 320)), "10^3/µL", "150 - 400"),
             ("Glicemia", str(rnd.randint(78, 98)), "mg/dL", "70 - 100"),
             ("Colesterolo totale", str(rnd.randint(205, 235)) + " *", "mg/dL", "< 200"),
             ("Colesterolo HDL", str(rnd.randint(50, 65)), "mg/dL", "> 45"),
             ("Trigliceridi", str(rnd.randint(70, 140)), "mg/dL", "< 150"),
             ("Creatinina", numero_it(rnd.uniform(0.6, 0.9), 2), "mg/dL", "0,50 - 1,10"),
             ("TSH", numero_it(rnd.uniform(1, 3), 2), "µUI/mL", "0,27 - 4,20")]
    y = p.tabella(15, y + 8, [60, 35, 30, 55], esami)
    y = p.paragrafo(15, y + 8, 180, "* valore fuori dall'intervallo di riferimento. Il referto va interpretato dal medico "
                    "curante. Documento firmato digitalmente (simulato).", 9)
    p.testo(130, y + 15, "Il Direttore del Laboratorio", 9)
    p.testo(130, y + 20, "Dott. Demo Rossi", 9, True)
    p.firma(130, y + 32, 45, rnd)
    return piede([p])


def referto_ecografia(pers, data, rnd):
    p = Pagina()
    intestazione(p, "Poliambulatorio Demo", (30, 120, 130), "Via Esempio 5 - 99002 Città Beta")
    p.testo(15, 38, "Ecografia dell'addome completo", 14, True)
    y = p.tabella(15, 44, [90, 90], [("Paziente: " + pers["nome"].upper(), "Nato il: " + pers["nascita"]),
                                     ("Data esame: " + data_it(data), "Impegnativa n. 0000" + str(rnd.randint(100, 999)))],
                  intestazione=False)
    y = p.paragrafo(15, y + 10, 180, "Fegato di dimensioni nella norma, a margini regolari ed ecostruttura omogenea. "
                    "Colecisti normodistesa, a pareti sottili, priva di formazioni litiasiche. Vie biliari non dilatate. "
                    "Pancreas visualizzato nei tratti esplorabili, nei limiti. Milza di dimensioni regolari. "
                    "Reni in sede, di forma e dimensioni normali, senza dilatazione delle cavità. Vescica normodistesa.\n"
                    "Conclusioni: quadro ecografico nei limiti della norma. Si consiglia controllo tra 12 mesi.")
    p.testo(130, y + 15, "Il medico", 9)
    p.testo(130, y + 20, "Dott.ssa Demo Gialli", 9, True)
    p.firma(130, y + 32, 45, rnd)
    return piede([p])


def contratto_fibra(rnd, firmato):
    casa, pers = ENTITA["casa_a"], ENTITA["persona_1"]
    p1, p2 = Pagina(), Pagina()
    intestazione(p1, "FibraDemo S.r.l.", (90, 60, 160))
    p1.testo(15, 38, "Contratto di abbonamento per servizi internet in fibra", 14, True)
    p1.testo(15, 45, f"Codice contratto FD-2026-{rnd.randint(10000, 99999)}  -  sottoscritto il {data_it(firmato)}", 10)
    y = p1.tabella(15, 52, [60, 120], [("Cliente", pers["nome"]), ("Codice fiscale", pers["cf"]),
                                       ("Indirizzo di attivazione", f"{casa['indirizzo']}, {casa['citta']}"),
                                       ("Offerta", "Fibra Casa 1000 - 24,90 €/mese"),
                                       ("Durata", "24 mesi, rinnovo tacito"), ("Pagamento", "addebito diretto SDD")],
                   intestazione=False)
    articoli = [
        ("Art. 1 - Oggetto", "Il contratto ha per oggetto la fornitura del servizio di accesso a internet in fibra "
         "ottica presso l'indirizzo di attivazione indicato, con modem in comodato d'uso gratuito."),
        ("Art. 2 - Durata", f"Il contratto ha durata di 24 mesi dalla data di attivazione e scade il "
         f"{data_it(firmato.replace(year=firmato.year + 2))}; si rinnova tacitamente salvo disdetta con preavviso di 30 giorni."),
        ("Art. 3 - Corrispettivi", "Il canone mensile è addebitato in via anticipata. Eventuali variazioni sono "
         "comunicate con almeno 30 giorni di anticipo, con diritto di recesso senza penali."),
        ("Art. 4 - Recesso", "Il cliente può recedere in ogni momento con comunicazione scritta, restituendo il modem "
         "entro 30 giorni dalla cessazione del servizio."),
    ]
    y += 8
    for t, s in articoli:
        p1.testo(15, y, t, 10, True)
        y = p1.paragrafo(15, y + 5, 180, s) + 3
    y = 40
    for t, s in [("Art. 5 - Assistenza", "Il servizio clienti risponde tutti i giorni dalle 8 alle 22 al numero "
                  "indicato in intestazione (numero fittizio)."),
                 ("Art. 6 - Dati personali", "I dati del cliente sono trattati per la sola esecuzione del contratto. "
                  "Questo è un documento di prova e non contiene dati reali."),
                 ("Art. 7 - Foro competente", "Per ogni controversia è competente il foro del luogo di residenza del cliente.")]:
        p2.testo(15, y, t, 10, True)
        y = p2.paragrafo(15, y + 5, 180, s) + 3
    p2.testo(15, y + 15, f"Città Alfa, {data_it(firmato)}", 10)
    p2.testo(15, y + 30, "Il cliente", 9)
    p2.testo(120, y + 30, "FibraDemo S.r.l.", 9)
    p2.firma(15, y + 45, 55, rnd)
    p2.firma(120, y + 45, 50, rnd)
    p2.linea(15, y + 48, 80, y + 48)
    p2.linea(120, y + 48, 185, y + 48)
    return piede([p1, p2])


def garanzia(acquisto, rnd):
    casa, pers = ENTITA["casa_a"], ENTITA["persona_1"]
    p = Pagina()
    intestazione(p, "ElettroCasa Demo", (200, 40, 40), "Negozio di Città Alfa - Via Esempio 9")
    p.testo(15, 40, "CERTIFICATO DI GARANZIA", 16, True)
    p.testo(15, 47, "Garanzia convenzionale del produttore + estensione 'Più Sereni'", 10)
    scad = acquisto.replace(year=acquisto.year + 2)
    y = p.tabella(15, 56, [70, 110], [("Prodotto", "Lavatrice LavaPro 8000 - 8 kg"),
                                      ("Matricola", f"LP8-{rnd.randint(100000, 999999)}"),
                                      ("Data di acquisto", data_it(acquisto)), ("Scontrino", f"n. {rnd.randint(1000, 9999)}"),
                                      ("Durata garanzia", f"24 mesi (fino al {data_it(scad)})"),
                                      ("Cliente", pers["nome"]),
                                      ("Indirizzo di installazione", f"{casa['indirizzo']}, {casa['citta']}"),
                                      ("Prezzo pagato", euro(449.00))], h=8, size=10, intestazione=False)
    p.paragrafo(15, y + 12, 180, "Conservare il presente certificato insieme allo scontrino. La garanzia copre i difetti "
                "di fabbricazione; non copre danni da uso improprio, calcare o installazione non conforme.")
    p.testo(140, y + 50, "Timbro del negozio", 9)
    p.riquadro(135, y + 53, 50, 22, stroke=(200, 40, 40))
    p.testo(160, y + 66, "ELETTROCASA DEMO", 9, True, "C", (200, 40, 40))
    return piede([p]), scad


def documento_semplice(intest, colore, titolo, righe, testo, firma_rnd=None, riga2=None):
    p = Pagina()
    if riga2:
        intestazione(p, intest, colore, riga2)
    else:
        intestazione(p, intest, colore)
    p.testo(15, 38, titolo, 14, True)
    y = p.tabella(15, 46, [70, 110], righe, intestazione=False) if righe else 46
    y = p.paragrafo(15, y + 10, 180, testo)
    if firma_rnd:
        p.firma(130, y + 20, 45, firma_rnd)
    return piede([p])


def fattura_impresa(numero, data, voci, causale, scad):
    p = Pagina()
    intestazione(p, "Impresa Edile Demo S.r.l.", (110, 100, 60), "P.IVA 00000000000 (fittizia)")
    p.testo(15, 38, f"FATTURA n. {numero} del {data_it(data)}", 14, True)
    casa, pers = ENTITA["casa_b"], ENTITA["persona_1"]
    y = p.tabella(15, 46, [70, 110], [("Cliente", pers["nome"]), ("Codice fiscale", pers["cf"]),
                                      ("Luogo dei lavori", f"{casa['indirizzo']}, {casa['citta']}"), ("Causale", causale)],
                  intestazione=False)
    tab = [("Descrizione", "Importo")] + [(d, euro(v)) for d, v in voci]
    imp = round(sum(v for _, v in voci), 2)
    iva = round(imp * 0.10, 2)
    tab += [("Imponibile", euro(imp)), ("IVA 10%", euro(iva)), ("TOTALE FATTURA", euro(imp + iva))]
    y = p.tabella(15, y + 10, [140, 40], tab, allinea="LR")
    p.paragrafo(15, y + 10, 180, f"Pagamento con bonifico 'parlante' per detrazione fiscale entro il {data_it(scad)}. "
                "IBAN IT00 X000 0000 0000 0000 0000 000 (fittizio).")
    return piede([p]), round(imp + iva, 2)


def busta_paga(pers, datore, colore, data, lordo, rnd):
    p = Pagina()
    intestazione(p, datore, colore, "Ufficio del personale")
    p.testo(15, 38, f"CEDOLINO PAGA - {['', 'Gennaio', 'Febbraio', 'Marzo', 'Aprile', 'Maggio', 'Giugno', 'Luglio', 'Agosto', 'Settembre', 'Ottobre', 'Novembre', 'Dicembre'][data.month]} {data.year}", 14, True)
    y = p.tabella(15, 46, [90, 90], [("Dipendente: " + pers["nome"].upper(), "C.F. " + pers["cf"]),
                                     ("Matricola: " + str(rnd.randint(1000, 9999)), "Livello: 3° - impiegato/a")],
                  intestazione=False)
    inps = round(lordo * 0.0919, 2)
    irpef = round((lordo - inps) * 0.21, 2)
    add = round((lordo - inps) * 0.018, 2)
    netto = round(lordo - inps - irpef - add, 2)
    y = p.tabella(15, y + 8, [130, 50], [("Voce", "Importo"), ("Retribuzione base", euro(round(lordo * 0.92, 2))),
                                         ("Scatti di anzianità", euro(round(lordo * 0.08, 2))), ("Ritenute INPS", "- " + euro(inps)),
                                         ("IRPEF", "- " + euro(irpef)), ("Addizionali regionale e comunale", "- " + euro(add)),
                                         ("NETTO IN BUSTA", euro(netto))], allinea="LR")
    p.testo(15, y + 12, f"Pagamento con bonifico il {data_it(data)}", 10)
    return piede([p]), netto


# ----------------------------------------------------------------------------------------------- set

class Registro:
    """I file del set: dove arrivano (In arrivo di Marco o di Giulia) e la classificazione che ci si aspetta."""

    def __init__(self, root):
        self.root, self.voci = root, []

    def path(self, mitt, nome):
        p = os.path.join(self.root, mitt, "In arrivo", *nome.split("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p

    def aggiungi(self, mitt, nome, formato, tipo, nome_tipo, data, area, entita=None, tema=None, serie=None,
                 emittente=None, motivo=None, arrivo=None, **k):
        if arrivo is None:
            arrivo = dt.datetime(data.year, data.month, data.day, 11, 0) + dt.timedelta(days=1)
        assert arrivo <= dt.datetime(2026, 12, 7, 23, 59), nome
        v = {"file": f"{mitt}/In arrivo/{nome}", "mittente": mitt, "formato": formato, "pagine": k.pop("pagine", 1),
             "arrivo": arrivo.isoformat(timespec="minutes"), "tipo": tipo, "nome_tipo": nome_tipo,
             "emittente": emittente, "entita": ENTITA[entita]["nome"] if entita in ENTITA else entita, "tema": tema,
             "serie": serie, "data_documento": data.isoformat() if data else None, "periodo": k.pop("periodo", None),
             "scadenza": k.pop("scadenza", None), "importo": k.pop("importo", None), "area": area, "motivo": motivo,
             "copia_di": k.pop("copia_di", None), "etichetta_copia": k.pop("etichetta_copia", None),
             "duplicato_di": None, "cartella_arrivo": k.pop("cartella_arrivo", None),
             "modo_cartella": k.pop("modo_cartella", None), "dove": k.pop("dove", None),
             "pratica": k.pop("pratica", None), "note": k.pop("note", "")}
        if isinstance(v["scadenza"], dt.date):
            v["scadenza"] = v["scadenza"].isoformat()
        assert not k, k
        t = arrivo.timestamp()                        # data del file = arrivo: l'ordine di arrivo conta (D6, D7)
        os.utime(self.path(mitt, nome), (t, t))
        self.voci.append(v)
        return v

    def copia(self, file_orig, mitt, nome, arrivo, nota, duplicato=True, **cambia):
        """Copia identica byte per byte di un file già nel set, arrivata dopo (anche da un'altra persona)."""
        dst = self.path(mitt, nome)
        shutil.copyfile(os.path.join(self.root, *file_orig.split("/")), dst)
        os.utime(dst, (arrivo.timestamp(),) * 2)
        orig = next(v for v in self.voci if v["file"] == file_orig)
        v = dict(orig, file=f"{mitt}/In arrivo/{nome}", mittente=mitt, arrivo=arrivo.isoformat(timespec="minutes"),
                 duplicato_di=file_orig if duplicato else None, note=nota, **cambia)
        self.voci.append(v)
        return v


SERIE_PERIODICHE = {"Bollette luce", "Bollette gas", "F24", "Buste paga", "Estratti conto", "Referti", "Condominio"}
DATA_ARRIVO = "{data_arrivo}"      # segnaposto: senza data leggibile il nome usa la data in cui il server lo vede
DATA_INCERTA = "(data\uff1f)"      # "?" non è ammesso da Windows: punto di domanda a larghezza piena (decisione 8/12)
ALTRI = "Altri documenti"          # la cartella dei documenti senza serie (desktop/src/nomi.py)


def _archivio(v, etichetta=None):
    """Cartella e nome nell'archivio secondo D4 e D6 (senza il ' (2)', aggiunto dopo)."""
    cima = v["entita"] or v["tema"]
    cartella = [v["area"], "Archivio", cima, v["serie"] or ALTRI]
    if v["serie"] in SERIE_PERIODICHE and v["data_documento"]:
        cartella.append(v["data_documento"][:4])
    data = v["data_documento"] or DATA_ARRIVO + " " + DATA_INCERTA
    nome = f"{data} {v['nome_tipo']}" + (f" {v['emittente']}" if v["emittente"] else "")
    nome += (f" - {v['entita']}" if v["entita"] else "") + (f" ({etichetta})" if etichetta else "")
    return "\\".join(cartella), nome + os.path.splitext(v["file"])[1].lower()


def _area_reale(v):
    """Dove sta davvero il file dopo il server: l'area dell'archivio o quella privata del mittente."""
    return v["area"] if v["esito"] == "archivio" else v["mittente"]


def destinazioni(voci):
    """Applica D3, D4, D6, D7, D8 nell'ordine di arrivo e scrive esito, cartella_finale, nome_finale, proposta."""
    per_file = {v["file"]: v for v in voci}
    usati = set()

    def unico(cartella, nome):
        base, ext = os.path.splitext(nome)
        n, finale = 1, nome
        while (cartella, finale.lower()) in usati:
            n += 1
            finale = f"{base} ({n}){ext}"
        usati.add((cartella, finale.lower()))
        return finale

    for v in sorted(voci, key=lambda v: v["arrivo"]):
        mitt = v["mittente"]
        v["proposta"] = v["originale_in"] = None
        if v["duplicato_di"]:                                                  # D7
            o = per_file[v["duplicato_di"]]
            assert _area_reale(o) in (mitt, "Famiglia"), v["file"]
            v["esito"], v["cartella_finale"], v["motivo"] = "duplicati", f"{mitt}\\Duplicati", None
            v["nome_finale"] = v["file"].rsplit("/", 1)[1]
            v["originale_in"] = o["cartella_finale"] + "\\" + o["nome_finale"]
            continue
        if v["copia_di"]:                                                      # D8: un documento, due file
            p = per_file[v["copia_di"]]
            v["motivo"] = p["motivo"]
        if v["motivo"]:                                                        # D3, D5: Da confermare del mittente
            v["esito"] = "da_confermare"
            sotto = "\\".join(v["file"].split("/")[2:-1]) if v["modo_cartella"] == "pratica" else ""
            v["cartella_finale"] = f"{mitt}\\Da confermare" + (f"\\{sotto}" if sotto else "")
            v["nome_finale"] = v["file"].rsplit("/", 1)[1]
            if v["area"] and (v["entita"] or v["tema"]):                       # cosa diventa dopo la conferma
                c, n = _archivio(v, v["etichetta_copia"])
                v["proposta"] = {"area": v["area"], "entita": v["entita"],
                                 "cartella": None if v["pratica"] else c, "nome": unico(c, n)}
            continue
        v["esito"] = "archivio"
        if v["modo_cartella"] == "mantieni":                                  # formato-indice §1.6
            d = v["dove"]
            sotto = "\\".join(v["file"].split("/")[2:-1])
            v["cartella_finale"] = f"{d['area']}\\Archivio\\{d['tema']}\\{sotto}"
            v["nome_finale"] = unico(v["cartella_finale"], v["file"].rsplit("/", 1)[1])
            continue
        c, n = _archivio(v, v["etichetta_copia"])
        if v["copia_di"]:
            c = per_file[v["copia_di"]]["cartella_finale"]
        v["cartella_finale"], v["nome_finale"] = c, unico(c, n)


def registro_iniziale():
    """Il registro delle entità come sarà in _DCR all'avvio (D5): Casa A già con i suoi indizi forti,
    Casa B solo come nome noto, così il server deve proporla."""
    a = ENTITA["casa_a"]
    return {
        "nota": "Registro simulato delle entità all'avvio, uno per area (D2, D5). Dati inventati. Copiarlo in "
                "_DCR prima della prova, nel formato che deciderà T0.4.",
        "Famiglia": {"entita": [
            {"nome": "Casa A", "genere": "casa",
             "indizi": {"pod": [a["pod"]], "pdr": [a["pdr"]], "indirizzo": [f"{a['indirizzo']}, {a['citta']}"]},
             "serie_note": {"Bollette luce": ["Elettra Energia"], "Bollette gas": ["GasNord"]}},
            {"nome": "Casa B", "genere": "casa", "indizi": {}, "serie_note": {},
             "nota": "Nome noto in partenza senza codici: i suoi documenti vanno in Da confermare con la proposta "
                     "'Casa B' finché l'utente non conferma POD/PDR/indirizzo."}]},
        "Marco": {"titolare": {"nome": ENTITA["persona_1"]["nome"], "codice_fiscale": ENTITA["persona_1"]["cf"]},
                 "entita": []},
        "Giulia": {"titolare": {"nome": ENTITA["persona_2"]["nome"], "codice_fiscale": ENTITA["persona_2"]["cf"]},
                  "entita": []},
    }


def genera(root, seme):
    rnd = random.Random(seme)
    R = Registro(root)
    pers1, pers2 = ENTITA["persona_1"], ENTITA["persona_2"]
    T = dt.datetime
    NUOVA = "entità nuova"

    # --- Bollette luce (Elettra) di Casa A e Casa B: stesso emittente, stesso intestatario, nomi file uguali.
    # Casa A ha il POD nel registro -> archivio; Casa B no -> Da confermare con la proposta "Casa B" (D5).
    luce = [  # file, casa, emissione, da, a, scadenza, consumo
        ("Bolletta_Elettra_2026-01.pdf", "casa_a", D(2026, 1, 15), D(2025, 11, 1), D(2025, 12, 31), D(2026, 2, 5), 412),
        ("Bolletta_Elettra_2026-03.pdf", "casa_a", D(2026, 3, 16), D(2026, 1, 1), D(2026, 2, 28), D(2026, 4, 7), 398),
        ("Bolletta_Elettra_2026-05.pdf", "casa_a", D(2026, 5, 15), D(2026, 3, 1), D(2026, 4, 30), D(2026, 6, 5), 351),
        ("Bolletta_Elettra_2026-09.pdf", "casa_a", D(2026, 9, 15), D(2026, 7, 1), D(2026, 8, 31), D(2026, 10, 6), 455),
        ("fattura_202611.pdf", "casa_a", D(2026, 11, 16), D(2026, 9, 1), D(2026, 10, 31), D(2026, 12, 9), 377),
        ("Bolletta_Elettra_2026-02.pdf", "casa_b", D(2026, 2, 16), D(2025, 12, 1), D(2026, 1, 31), D(2026, 3, 6), 74),
        ("Bolletta_Elettra_2026-06.pdf", "casa_b", D(2026, 6, 15), D(2026, 4, 1), D(2026, 5, 31), D(2026, 7, 6), 58),
        ("Bolletta_Elettra_2026-10.pdf", "casa_b", D(2026, 10, 15), D(2026, 8, 1), D(2026, 9, 30), D(2026, 11, 5), 131),
    ]
    for i, (nome, casa, em, da, a, sc, cons) in enumerate(luce):
        pg, tot = bolletta("luce", casa, "elettra", f"E2026/{100231 + i * 7:06d}", em, da, a, sc, cons, rnd)
        scrivi_pdf(pg, R.path("Marco", nome), "Bolletta energia elettrica", "Elettra Energia S.p.A.", em,
                   "Elettra Energia - fatturazione (fittizio)")
        R.aggiungi("Marco", nome, "pdf_testo", "bolletta_luce", "Bolletta luce", em, "Famiglia", casa,
                   serie="Bollette luce", emittente="Elettra Energia", motivo=NUOVA if casa == "casa_b" else None,
                   periodo={"da": da.isoformat(), "a": a.isoformat()}, scadenza=sc, importo=tot, pagine=2,
                   note="POD non nel registro: il server propone 'Casa B'. La residenza dell'intestatario è Casa A, "
                        "conta l'indirizzo di fornitura." if casa == "casa_b" else "POD noto nel registro.")
        if nome.endswith("2026-03.pdf"):
            pagine_marzo, tot_marzo = pg, tot
    R.copia("Marco/In arrivo/Bolletta_Elettra_2026-05.pdf", "Marco", "Bolletta_Elettra_2026-05 (1).pdf",
            T(2026, 5, 16, 11, 30), "Duplicato esatto: stesso file scaricato due volte.")
    nome = "Scan_20260318_0001.pdf"
    scrivi_scansione([scansione(raster(pagine_marzo[0]), rnd, 1.3), scansione(raster(pagine_marzo[1]), rnd, -0.8)],
                     R.path("Marco", nome), D(2026, 3, 18))
    R.aggiungi("Marco", nome, "pdf_immagine", "bolletta_luce", "Bolletta luce", D(2026, 3, 16), "Famiglia", "casa_a",
               serie="Bollette luce", emittente="Elettra Energia", arrivo=T(2026, 3, 18, 9, 30),
               periodo={"da": "2026-01-01", "a": "2026-02-28"}, scadenza="2026-04-07", importo=tot_marzo, pagine=2,
               copia_di="Marco/In arrivo/Bolletta_Elettra_2026-03.pdf", etichetta_copia="copia scansione",
               note="Quasi-duplicato (D8): la stessa bolletta stampata e scansionata, solo immagine (serve OCR).")

    # --- Bollette gas: Casa A (GasNord, PDR noto), Casa B (Metano Sud, nuova). Alcune le manda Giulia.
    gas = [
        ("Marco", "GasNord_fattura_2026-02.pdf", "casa_a", "gasnord", D(2026, 2, 10), D(2025, 12, 1), D(2026, 1, 31), D(2026, 3, 2), 356, "pdf"),
        ("Marco", "Scan_20260412_0001.pdf", "casa_a", "gasnord", D(2026, 4, 10), D(2026, 2, 1), D(2026, 3, 31), D(2026, 4, 30), 241, "capovolta"),
        ("Giulia", "GasNord_fattura_2026-12.pdf", "casa_a", "gasnord", D(2026, 12, 1), D(2026, 10, 1), D(2026, 11, 30), D(2026, 12, 22), 188, "pdf"),
        ("Giulia", "MetanoSud_2026-04.pdf", "casa_b", "metanosud", D(2026, 4, 14), D(2026, 1, 1), D(2026, 3, 31), D(2026, 5, 4), 64, "pdf"),
        ("Giulia", "IMG_20260812_091544.jpg", "casa_b", "metanosud", D(2026, 8, 11), D(2026, 4, 1), D(2026, 7, 31), D(2026, 8, 31), 22, "foto"),
    ]
    for i, (mitt, nome, casa, em, emis, da, a, sc, cons, forma) in enumerate(gas):
        pg, tot = bolletta("gas", casa, em, f"G2026/{5520 + i * 13:06d}", emis, da, a, sc, cons, rnd)
        lungo = EMITTENTI[em][0]
        breve = {"gasnord": "GasNord", "metanosud": "Metano Sud"}[em]
        arrivo, n = None, 2
        if forma == "pdf":
            scrivi_pdf(pg, R.path(mitt, nome), "Bolletta gas", lungo, emis, f"{lungo} - fatturazione (fittizio)")
            formato, nota = "pdf_testo", ""
        elif forma == "capovolta":
            scrivi_scansione([scansione(raster(x), rnd, rnd.uniform(-1, 1), capovolta=True) for x in pg],
                             R.path(mitt, nome), emis)
            formato, nota = "pdf_immagine", "Scansione capovolta (180°): va raddrizzata prima dell'OCR."
        else:
            scrivi_jpg(foto(raster(pg[0]), rnd), R.path(mitt, nome), D(2026, 8, 12), "09:15:44")
            formato, nota, n = "jpg", "Foto col telefono della sola pagina 1, unico esemplare di questa bolletta.", 1
            arrivo = T(2026, 8, 12, 9, 20)
        if mitt == "Giulia":
            nota = (nota + " Mandata da Giulia: è di casa, quindi va in Famiglia (D3).").strip()
        R.aggiungi(mitt, nome, formato, "bolletta_gas", "Bolletta gas", emis, "Famiglia", casa, serie="Bollette gas",
                   emittente=breve, motivo=NUOVA if casa == "casa_b" else None, arrivo=arrivo,
                   periodo={"da": da.isoformat(), "a": a.isoformat()}, scadenza=sc, importo=tot, pagine=n, note=nota)
        if nome == "MetanoSud_2026-04.pdf":            # quasi-duplicato: stesso contenuto, file diverso
            nome2 = "MetanoSud_2026-04_ristampa.pdf"
            scrivi_pdf(pg, R.path("Giulia", nome2), "Duplicato bolletta", lungo, D(2026, 5, 20), "Area clienti - ristampa (fittizio)")
            R.aggiungi("Giulia", nome2, "pdf_testo", "bolletta_gas", "Bolletta gas", emis, "Famiglia", casa,
                       serie="Bollette gas", emittente=breve, arrivo=T(2026, 5, 20, 18, 0),
                       periodo={"da": da.isoformat(), "a": a.isoformat()}, scadenza=sc, importo=tot, pagine=2,
                       copia_di=f"Giulia/In arrivo/{nome}", etichetta_copia="copia ristampa",
                       note="Quasi-duplicato (D8): stesso testo, PDF rigenerato (sha256 diverso).")

    # --- F24: IMU di Casa B (nuova), TARI di Casa A in due F24 pagati lo stesso giorno -> nome ' (2)' (D6)
    for nome, casa, righe, sc, pagato, trib, arrivo in [
        ("F24_IMU_acconto_2026_quietanza.pdf", "casa_b", [("3918", True, 1, 412.00)], D(2026, 6, 16), D(2026, 6, 15), "IMU", None),
        ("F24_IMU_saldo_2026.pdf", "casa_b", [("3918", False, 1, 412.00)], D(2026, 12, 16), None, "IMU", T(2026, 11, 30, 11, 0)),
        ("F24_TARI_2026_acconto.pdf", "casa_a", [("3944", True, 1, 186.00)], D(2026, 9, 30), D(2026, 9, 28), "TARI", T(2026, 9, 29, 11, 0)),
        ("F24_TARI_2026_saldo.pdf", "casa_a", [("3944", False, 1, 192.50)], D(2026, 9, 30), D(2026, 9, 28), "TARI", T(2026, 9, 29, 11, 5)),
    ]:
        pg, tot = f24(pers1, casa, righe, sc, pagato)
        data = pagato or sc                            # F24 da pagare: l'unica data è la scadenza
        scrivi_pdf(pg, R.path("Marco", nome), f"F24 {trib} 2026", "Banca Demo - home banking", data, "Banca Demo (fittizio)")
        R.aggiungi("Marco", nome, "pdf_testo", "f24", f"F24 {trib}", data, "Famiglia", casa, serie="F24",
                   motivo=NUOVA if casa == "casa_b" else None, arrivo=arrivo, scadenza=None if pagato else sc,
                   importo=tot, note=("Quietanza: già pagato." if pagato else "Da pagare: candidato al promemoria (D9).")
                   + " La casa si deduce dal codice ente." + (" Stesso giorno, tipo ed entità dell'altro F24 TARI: "
                   "il secondo arrivato prende ' (2)'." if trib == "TARI" else ""))
        if nome == "F24_IMU_saldo_2026.pdf":
            pg_saldo = pg
    R.copia("Marco/In arrivo/F24_IMU_saldo_2026.pdf", "Marco", "F24 IMU saldo.pdf", T(2026, 12, 1, 8, 45),
            "Duplicato esatto salvato anche sul Desktop: l'originale è nel Da confermare dello stesso mittente.")
    nome = "IMG_20261202_200110.jpg"
    scrivi_jpg(foto(raster(pg_saldo[0]), rnd), R.path("Marco", nome), D(2026, 12, 2), "20:01:10")
    R.aggiungi("Marco", nome, "jpg", "f24", "F24 IMU", D(2026, 12, 16), "Famiglia", "casa_b", serie="F24",
               arrivo=T(2026, 12, 2, 20, 5), scadenza="2026-12-16", importo=412.00,
               copia_di="Marco/In arrivo/F24_IMU_saldo_2026.pdf", etichetta_copia="copia foto",
               note="Quasi-duplicato (D8): foto del PDF stampato.")

    # --- Privati di Marco: referto, busta paga; privati di Giulia: referto (con un suo doppione), busta paga,
    #     un documento senza data
    nome = "Referto_ecografia.pdf"
    scrivi_pdf(referto_ecografia(pers1, D(2026, 9, 3), rnd), R.path("Marco", nome), "Referto", "Poliambulatorio Demo", D(2026, 9, 3))
    R.aggiungi("Marco", nome, "pdf_testo", "referto", "Referto ecografia", D(2026, 9, 3), "Marco", tema="Salute",
               serie="Referti", emittente="Poliambulatorio Demo", arrivo=T(2026, 9, 4, 10, 0),
               note="Privato di Marco. Consiglia un controllo tra 12 mesi, senza data esplicita.")
    nome = "Cedolino_2026_11.pdf"
    pg, netto = busta_paga(pers1, "Azienda Demo S.r.l.", (70, 70, 140), D(2026, 11, 27), 2650.00, rnd)
    scrivi_pdf(pg, R.path("Marco", nome), "Cedolino", "Azienda Demo S.r.l.", D(2026, 11, 27))
    R.aggiungi("Marco", nome, "pdf_testo", "busta_paga", "Busta paga", D(2026, 11, 27), "Marco", tema="Lavoro",
               serie="Buste paga", emittente="Azienda Demo", importo=netto, note="Privato di Marco.")
    nome = "Scan_20260520_0001.pdf"
    scrivi_scansione([scansione(raster(referto_analisi(pers2, D(2026, 5, 18), rnd)[0]), rnd, 2.8)],
                     R.path("Giulia", nome), D(2026, 5, 20))
    R.aggiungi("Giulia", nome, "pdf_immagine", "referto", "Referto esami sangue", D(2026, 5, 18), "Giulia", tema="Salute",
               serie="Referti", emittente="Laboratorio Analisi Cliniche Demo", arrivo=T(2026, 5, 20, 9, 30),
               note="Privato di Giulia. Scansione storta (circa 3°), solo immagine.")
    R.copia("Giulia/In arrivo/Scan_20260520_0001.pdf", "Giulia", "referto analisi.pdf", T(2026, 5, 25, 21, 0),
            "Duplicato esatto con un altro nome, stessa persona.")
    nome = "busta paga novembre.pdf"
    pg, netto = busta_paga(pers2, "Scuola Demo", (30, 110, 90), D(2026, 11, 27), 1980.00, rnd)
    scrivi_pdf(pg, R.path("Giulia", nome), "Cedolino", "Scuola Demo", D(2026, 11, 27))
    R.aggiungi("Giulia", nome, "pdf_testo", "busta_paga", "Busta paga", D(2026, 11, 27), "Giulia", tema="Lavoro",
               serie="Buste paga", emittente="Scuola Demo", arrivo=T(2026, 11, 28, 12, 0), importo=netto,
               note="Privato di Giulia.")
    nome = "Piano alimentare.pdf"
    pg = documento_semplice("Studio Nutrizione Demo", (90, 140, 40), "Piano alimentare personalizzato",
                            [("Paziente", pers2["nome"]), ("Obiettivo", "mantenimento del peso"), ("Controllo", "tra 3 mesi")],
                            "Colazione: yogurt, frutta, fiocchi d'avena. Pranzo: cereali integrali, verdure, legumi o pesce. "
                            "Cena: verdure, una fonte di proteine, pane integrale. Due litri d'acqua al giorno.",
                            riga2="Via Esempio 7 - 99001 Città Alfa")
    scrivi_pdf(pg, R.path("Giulia", nome), "", "", D(2026, 10, 12))
    R.aggiungi("Giulia", nome, "pdf_testo", "piano_alimentare", "Piano alimentare", None, "Giulia", tema="Salute",
               serie="Piani alimentari", emittente="Studio Nutrizione Demo", arrivo=T(2026, 10, 12, 19, 0),
               note="Nessuna data nel documento: nome con la data di arrivo e ' (data?)' (D6).")

    # --- Casa A: contratto (scansione firmata), disdetta (.docx), garanzia (foto), rate condominio (.xlsx)
    firmato = D(2026, 2, 3)
    nome = "Scan_20260203_0001.pdf"
    scrivi_scansione([scansione(raster(x), rnd, a) for x, a in zip(contratto_fibra(rnd, firmato), (-1.6, 0.9))],
                     R.path("Marco", nome), firmato)
    R.aggiungi("Marco", nome, "pdf_immagine", "contratto", "Contratto internet", firmato, "Famiglia", "casa_a",
               serie="Contratti", emittente="FibraDemo", arrivo=T(2026, 2, 3, 18, 0), scadenza="2028-02-03", pagine=2,
               note="Contratto firmato e scansionato. Casa A dall'indirizzo di attivazione. Scadenza = fine dei 24 mesi.")
    nome = "Disdetta internet Casa A.docx"
    d = docx.Document()
    d.core_properties.author = pers1["nome"]
    d.core_properties.title = "Disdetta contratto internet"
    d.core_properties.created = dt.datetime(2026, 10, 20, 18, 0)
    for riga in [pers1["nome"], ENTITA["casa_a"]["indirizzo"], ENTITA["casa_a"]["citta"], "",
                 "Spett.le FibraDemo S.r.l.", "Ufficio disdette", "", "Città Alfa, 20/10/2026", ""]:
        d.add_paragraph(riga)
    d.add_paragraph().add_run("Oggetto: disdetta del contratto di abbonamento internet in fibra").bold = True
    d.add_paragraph(f"Il sottoscritto {pers1['nome']}, codice fiscale {pers1['cf']}, intestatario del contratto "
                    f"sottoscritto il {data_it(firmato)} per la linea attiva in {ENTITA['casa_a']['indirizzo']}, "
                    f"{ENTITA['casa_a']['citta']}, comunica la disdetta del contratto con effetto dal 30/11/2026, "
                    "come previsto dall'art. 4. Il modem sarà restituito entro 30 giorni dalla cessazione.")
    d.add_paragraph("Distinti saluti,")
    d.add_paragraph(pers1["nome"])
    for s in d.sections:
        s.footer.paragraphs[0].text = FITTIZIO
        s.footer.paragraphs[0].runs[0].font.size = Pt(7)
    d.save(R.path("Marco", nome))
    R.aggiungi("Marco", nome, "docx", "lettera", "Disdetta internet", D(2026, 10, 20), "Famiglia", "casa_a",
               serie="Contratti", emittente="FibraDemo",
               note="Disdetta del contratto Scan_20260203_0001.pdf: stessa serie. Emittente = la controparte.")
    nome = "IMG_20260419_183022.jpg"
    pg, scad = garanzia(D(2026, 4, 18), rnd)
    scrivi_jpg(foto(raster(pg[0]), rnd), R.path("Marco", nome), D(2026, 4, 19), "18:30:22")
    R.aggiungi("Marco", nome, "jpg", "garanzia", "Garanzia lavatrice", D(2026, 4, 18), "Famiglia",
               tema="Garanzie e acquisti", serie="Garanzie", emittente="ElettroCasa Demo", arrivo=T(2026, 4, 19, 18, 35),
               scadenza=scad, importo=449.00,
               note="Foto storta col telefono. Riporta l'indirizzo di Casa A, ma su garanzie e scontrini è solo "
                    "l'indirizzo di consegna (indizio debole): tema 'Garanzie e acquisti', senza entità (D12.4).")
    nome = "Spese condominio 2026.xlsx"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Rate 2026"
    ws.append([f"Condominio {ENTITA['casa_a']['indirizzo']} - {ENTITA['casa_a']['citta']}"])
    ws.append(["Rendiconto rate ordinarie 2026 - condomino " + pers1["nome"]])
    ws.append(["Amministrazione Condominio Demo - Città Alfa, 10/01/2026"])
    ws.append([])
    ws.append(["Rata", "Scadenza", "Importo (€)", "Pagata il"])
    rate = [("1ª rata", D(2026, 1, 31), 310.0, D(2026, 1, 28)), ("2ª rata", D(2026, 4, 30), 310.0, D(2026, 4, 29)),
            ("3ª rata", D(2026, 7, 31), 310.0, D(2026, 7, 30)), ("4ª rata", D(2026, 12, 31), 310.0, None)]
    for r in rate:
        ws.append(list(r))
    ws.append(["Totale", None, sum(r[2] for r in rate), None])
    ws.append([])
    ws.append([FITTIZIO])
    ws["A1"].font = Font(bold=True, size=13)
    for c in ("A", "B", "C", "D"):
        ws.column_dimensions[c].width = 18
    for row in ws.iter_rows(min_row=6, max_row=9):
        for cell in (row[1], row[3]):
            cell.number_format = "DD/MM/YYYY"
    wb.properties.creator = "Amministrazione Condominio Demo"
    wb.save(R.path("Giulia", nome))
    R.aggiungi("Giulia", nome, "xlsx", "spese_condominio", "Rate condominio", D(2026, 1, 10), "Famiglia", "casa_a",
               serie="Condominio", emittente="Amministrazione Condominio Demo", arrivo=T(2026, 1, 12, 20, 0),
               scadenza="2026-12-31", importo=1240.0,
               note="Mandato da Giulia, è di casa: Famiglia. La 4ª rata (310 €) non è pagata: scadenza 31/12/2026.")

    # --- Cartella di Casa B (nuova) arrivata intera SENZA marca: modo organizza (formato-indice §1.6), ogni file
    #     da solo, Da confermare piatto, nessuna pratica; il nome della cartella resta un indizio (Casa B)
    pr = "Ristrutturazione bagno Casa B"
    pratica = "Ristrutturazione bagno Casa B"
    casa_b = ENTITA["casa_b"]
    voci = [("Demolizione rivestimenti e smaltimento", 950.0), ("Impianto idraulico nuovo", 1800.0),
            ("Posa piastrelle pavimento e pareti", 2100.0), ("Sanitari e rubinetteria", 1350.0)]
    comune = dict(area="Famiglia", entita="casa_b", motivo=NUOVA, cartella_arrivo=pratica, modo_cartella="organizza",
                  arrivo=T(2026, 5, 10, 16, 0))
    nome = f"{pr}/Preventivo Impresa Edile Demo.pdf"
    pg = documento_semplice("Impresa Edile Demo S.r.l.", (110, 100, 60), "PREVENTIVO n. 7/2026",
                            [("Cliente", pers1["nome"]), ("Luogo dei lavori", f"{casa_b['indirizzo']}, {casa_b['citta']}"),
                             ("Data", "10/02/2026"), ("Validità", "30 giorni")] + [(t, euro(v)) for t, v in voci]
                            + [("Totale (IVA 10% esclusa)", euro(sum(v for _, v in voci)))],
                            "Lavori di rifacimento completo del bagno. Durata stimata 3 settimane. Pagamento: 40% "
                            "all'avvio dei lavori, saldo alla consegna.", rnd, "P.IVA 00000000000 (fittizia)")
    scrivi_pdf(pg, R.path("Marco", nome), "Preventivo", "Impresa Edile Demo", D(2026, 2, 10))
    R.aggiungi("Marco", nome, "pdf_testo", "preventivo", "Preventivo", D(2026, 2, 10), emittente="Impresa Edile Demo",
               importo=6200.0, **comune)
    for nome, num, data, frac, caus, sc in [
        (f"{pr}/Fattura 18-2026 acconto.pdf", "18/2026", D(2026, 3, 16), 0.4, "Acconto 40% lavori bagno", D(2026, 3, 31)),
        (f"{pr}/Fattura 31-2026 saldo.pdf", "31/2026", D(2026, 5, 6), 0.6, "Saldo lavori bagno", D(2026, 5, 31))]:
        pg, tot = fattura_impresa(num, data, [(t, round(v * frac, 2)) for t, v in voci], caus, sc)
        scrivi_pdf(pg, R.path("Marco", nome), "Fattura " + num, "Impresa Edile Demo", data)
        R.aggiungi("Marco", nome, "pdf_testo", "fattura", "Fattura", data, emittente="Impresa Edile Demo", importo=tot,
                   note="Utile per la detrazione fiscale.", **comune)
    nome = f"{pr}/Ricevuta bonifico 2026-03-20.pdf"
    pg = documento_semplice("Banca Demo", (0, 70, 110), "Ricevuta di bonifico per detrazioni fiscali",
                            [("Ordinante", pers1["nome"]), ("Beneficiario", "Impresa Edile Demo S.r.l."),
                             ("Importo", euro(2728.00)), ("Data esecuzione", "20/03/2026"), ("CRO", "0000000987654321"),
                             ("Causale", "Bonifico art. 16-bis TUIR - Fattura 18/2026 - C.F. " + pers1["cf"])],
                            "Operazione eseguita. La presente ricevuta è generata dal servizio di home banking "
                            "(simulato) e va conservata ai fini della detrazione.")
    scrivi_pdf(pg, R.path("Marco", nome), "Ricevuta bonifico", "Banca Demo", D(2026, 3, 20), "Banca Demo (fittizio)")
    R.aggiungi("Marco", nome, "pdf_testo", "ricevuta_bonifico", "Ricevuta bonifico", D(2026, 3, 20), emittente="Banca Demo",
               importo=2728.0, note="L'indirizzo di Casa B non compare: l'entità viene dal nome della cartella "
                                    "(indizio debole -> proposta).", **comune)
    nome = f"{pr}/IMG_20260402_101533.jpg"
    piastrelle = Image.new("RGB", (1800, 2400), (230, 235, 238))
    dp = ImageDraw.Draw(piastrelle)
    for y0 in range(0, 2400, 150):
        for x0 in range(0, 1800, 150):
            col = (120, 100, 80) if y0 > 1650 and rnd.random() < 0.5 else (200 + rnd.randint(-8, 8), 222, 232)
            dp.rectangle([x0 + 4, y0 + 4, x0 + 146, y0 + 146], fill=col)
    dp.rectangle([500, 1500, 1300, 2400], fill=(245, 245, 245), outline=(180, 180, 180), width=8)  # un sanitario
    scrivi_jpg(foto(piastrelle, rnd, riempi=True), R.path("Marco", nome), D(2026, 4, 2), "10:15:33")
    R.aggiungi("Marco", nome, "jpg", "foto", "Foto lavori", D(2026, 4, 2),
               note="Foto dei lavori, NON un documento: senza testo; il tipo e Casa B vengono dal nome della "
                    "cartella.", **comune)
    nome = f"{pr}/Dichiarazione conformità impianto.pdf"
    pg = documento_semplice("Idraulica Demo di Demo Neri", (60, 60, 60), "Dichiarazione di conformità dell'impianto",
                            [("Committente", pers1["nome"]), ("Impianto", "idrico-sanitario, bagno"),
                             ("Indirizzo", f"{casa_b['indirizzo']}, {casa_b['citta']}"), ("Data", "05/05/2026")],
                            "Il sottoscritto dichiara di aver eseguito l'impianto a regola d'arte, nel rispetto della "
                            "normativa vigente, utilizzando materiali idonei (dichiarazione simulata per prove).", rnd)
    scrivi_scansione([scansione(raster(pg[0]), rnd, -2.1)], R.path("Marco", nome), D(2026, 5, 7))
    R.aggiungi("Marco", nome, "pdf_immagine", "dichiarazione_conformita", "Dichiarazione conformità", D(2026, 5, 5),
               emittente="Idraulica Demo", note="Scansione storta.", **comune)

    # --- Da confermare per altri motivi: area dubbia, entità incerta o nuova, illeggibile
    nome = "Polizza_RC_famiglia.pdf"
    pg = documento_semplice("Assicurazioni Demo S.p.A.", (150, 30, 60), "Polizza RC della vita privata n. RCF-2026-0042",
                            [("Contraente", pers1["nome"]), ("Assicurati", "il contraente e i familiari conviventi"),
                             ("Decorrenza", "01/03/2026"), ("Scadenza", "01/03/2027"), ("Premio annuo", euro(120.00))],
                            "La polizza copre i danni involontariamente causati a terzi nella vita privata dal contraente "
                            "e dai familiari conviventi. Condizioni generali disponibili nell'area clienti (simulata).", rnd)
    scrivi_pdf(pg, R.path("Marco", nome), "Polizza", "Assicurazioni Demo", D(2026, 3, 1))
    R.aggiungi("Marco", nome, "pdf_testo", "polizza", "Polizza RC famiglia", D(2026, 3, 1), None,
               emittente="Assicurazioni Demo", motivo="area dubbia", scadenza="2027-03-01", importo=120.0,
               note="Intestata a Marco ma copre anche i familiari: Famiglia o Marco? Nel dubbio resta privata (D3).")
    R.copia("Marco/In arrivo/Referto_ecografia.pdf", "Giulia", "ecografia Marco.pdf", T(2026, 9, 10, 21, 30),
            "Copia esatta di un referto PRIVATO di Marco, mandata da Giulia. NON è un duplicato: Giulia non vede l'area "
            "di Marco (D7). Referto di un'altra persona: area dubbia, resta nel Da confermare di Giulia (D3).",
            duplicato=False, area=None, motivo="area dubbia")
    R.copia("Marco/In arrivo/Bolletta_Elettra_2026-01.pdf", "Giulia", "bolletta gennaio.pdf", T(2026, 2, 1, 10, 0),
            "Duplicato esatto mandato da Giulia di una bolletta già in Famiglia: la vede, quindi è un duplicato (D7).")
    nome = "documento.pdf"
    pg = documento_semplice("Elettra Energia S.p.A.", EMITTENTI["elettra"][1], "Comunicazione di variazione delle condizioni",
                            [("Cliente", pers1["nome"]), ("Indirizzo", f"{ENTITA['casa_a']['indirizzo']}, {ENTITA['casa_a']['citta']}"),
                             ("Data", "01/10/2026")],
                            "Gentile cliente, dal 1° gennaio 2027 cambiano le condizioni economiche delle tue forniture. "
                            "Il nuovo prezzo della componente energia sarà di 0,149 €/kWh. Puoi recedere senza penali "
                            "entro il 30/11/2026.")
    scrivi_pdf(pg, R.path("Marco", nome), "", "Elettra Energia S.p.A.", D(2026, 10, 1))
    R.aggiungi("Marco", nome, "pdf_testo", "comunicazione", "Comunicazione", D(2026, 10, 1), "Famiglia",
               emittente="Elettra Energia", motivo="entità incerta",
               note="Vale per 'le tue forniture' (Casa A e Casa B); l'indirizzo è solo la residenza. Nome file generico.")
    nome = "Scan_0007.pdf"
    pg = documento_semplice("Studio Tecnico Demo", (90, 90, 90), "Ricevuta n. 12/2026",
                            [("Ricevuto da", pers1["nome"]), ("Importo", euro(250.00)), ("Data", "28/01/2026")],
                            "Per prestazione professionale: sopralluogo e relazione tecnica.", rnd)
    scrivi_scansione([scansione(raster(pg[0]), rnd, 0.6)], R.path("Marco", nome), D(2026, 1, 29))
    R.aggiungi("Marco", nome, "pdf_immagine", "ricevuta", "Ricevuta", D(2026, 1, 28), None, emittente="Studio Tecnico Demo",
               motivo="entità incerta", arrivo=T(2026, 1, 29, 9, 30), importo=250.0,
               note="Nessun indirizzo: forse il sopralluogo per il bagno di Casa B, ma fuori dalla pratica. Anche l'area è incerta.")
    nome = "Bolletta_luce_Via_delle_Rose.pdf"
    zia = {"nome": "Anna Bianchi", "cf": "BNCNNA55C41Z999T"}
    pg, tot = bolletta("luce", None, "elettra", "E2026/200417", D(2026, 7, 15), D(2026, 5, 1), D(2026, 6, 30),
                       D(2026, 8, 5), 290, rnd, intestatario=zia, casa=dict(CASA_C, residente=True))
    scrivi_pdf(pg, R.path("Marco", nome), "Bolletta energia elettrica", "Elettra Energia S.p.A.", D(2026, 7, 15))
    R.aggiungi("Marco", nome, "pdf_testo", "bolletta_luce", "Bolletta luce", D(2026, 7, 15), None,
               serie="Bollette luce", emittente="Elettra Energia", motivo=NUOVA,
               periodo={"da": "2026-05-01", "a": "2026-06-30"}, scadenza="2026-08-05", importo=tot, pagine=2,
               note="Casa non nota e intestata a un'altra persona (un parente): tipo chiaro, entità e area da decidere.")
    nome = "IMG_20261105_221804.jpg"
    pg = documento_semplice("Farmacia Demo", (20, 130, 60), "Scontrino parlante",
                            [("Codice fiscale", pers1["cf"]), ("Importo", euro(23.40)), ("Data", "05/11/2026")],
                            "Farmaci e dispositivi medici. Detraibile.")
    sfocata = ImageEnhance.Brightness(foto(raster(pg[0]), rnd).filter(ImageFilter.GaussianBlur(22))).enhance(0.35)
    scrivi_jpg(sfocata, R.path("Marco", nome), D(2026, 11, 5), "22:18:04")
    R.aggiungi("Marco", nome, "jpg", "sconosciuto", "Documento", None, None, motivo="illeggibile",
               arrivo=T(2026, 11, 5, 22, 20),
               note="Foto mossa e al buio: non si legge niente (era uno scontrino della farmacia).")

    # --- Cartella con la marca "mantieni" (formato-indice §1.6): va intera in Archivio nel posto scelto, con le sue
    #     sottocartelle e i nomi originali; un file identico a uno già visibile resta comunque un duplicato (D7)
    pr = "Viaggio Lisbona 2026"
    dove = {"area": "Marco", "tema": "Viaggi"}
    tenuta = dict(area="Marco", tema="Viaggi", cartella_arrivo=pr, modo_cartella="mantieni", dove=dove, pratica=pr)
    arrivo = T(2026, 9, 20, 18, 0)
    scrivi_marca(R, "Marco", pr, {"formato": 1, "modo": "mantieni", "dove": dove, "utente": "Marco"}, arrivo)
    nome = f"{pr}/Volo AR.pdf"
    pg = documento_semplice("Compagnia Aerea Demo", (0, 90, 150), "Conferma di prenotazione volo",
                            [("Data di emissione", "02/07/2026"), ("Passeggero", pers1["nome"]),
                             ("Andata", "12/09/2026 - DM 123 Città Alfa - Lisbona"),
                             ("Ritorno", "16/09/2026 - DM 124 Lisbona - Città Alfa"), ("Codice prenotazione", "DMX7Q2"),
                             ("Totale pagato", euro(236.40))],
                            "Presentati al gate 30 minuti prima della partenza con un documento valido. Bagaglio a mano "
                            "incluso, 8 kg.", riga2="Biglietteria online (fittizia)")
    scrivi_pdf(pg, R.path("Marco", nome), "Conferma volo", "Compagnia Aerea Demo", D(2026, 7, 2))
    R.aggiungi("Marco", nome, "pdf_testo", "biglietto", "Biglietto aereo", D(2026, 7, 2), emittente="Compagnia Aerea Demo",
               importo=236.40, arrivo=arrivo, note="Cartella 'mantieni': resta con il suo nome.", **tenuta)
    nome = f"{pr}/Hotel/Prenotazione hotel.pdf"
    pg = documento_semplice("Hotel Demo Lisboa", (150, 110, 40), "Conferma di prenotazione",
                            [("Prenotata il", "05/07/2026"), ("Ospite", pers1["nome"]), ("Arrivo", "12/09/2026"),
                             ("Partenza", "16/09/2026"),
                             ("Camera", "doppia, colazione inclusa"), ("Totale", euro(480.00))],
                            "Cancellazione gratuita fino a 7 giorni prima dell'arrivo. Tassa di soggiorno da pagare in "
                            "hotel.", riga2="Lisbona (fittizio)")
    scrivi_pdf(pg, R.path("Marco", nome), "Prenotazione", "Hotel Demo Lisboa", D(2026, 7, 5))
    R.aggiungi("Marco", nome, "pdf_testo", "prenotazione", "Prenotazione hotel", D(2026, 7, 5),
               emittente="Hotel Demo Lisboa", importo=480.0, arrivo=arrivo + dt.timedelta(minutes=1),
               note="Sottocartella conservata.", **tenuta)
    nome = f"{pr}/Hotel/Ricevute/IMG_20260914_131205.jpg"
    pg = documento_semplice("Restaurante Demo", (120, 60, 30), "Ricevuta del ristorante",
                            [("Tavolo", "12"), ("Coperti", "2"), ("Totale", euro(54.00)), ("Data", "14/09/2026")],
                            "Obrigado! Grazie della visita.")
    scrivi_jpg(foto(raster(pg[0]), rnd), R.path("Marco", nome), D(2026, 9, 14), "13:12:05")
    R.aggiungi("Marco", nome, "jpg", "scontrino", "Ricevuta ristorante", D(2026, 9, 14), emittente="Restaurante Demo",
               importo=54.0, arrivo=arrivo + dt.timedelta(minutes=2),
               note="Foto a tre livelli di profondità: la struttura si conserva tutta.", **tenuta)
    R.copia("Marco/In arrivo/Polizza_RC_famiglia.pdf", "Marco", f"{pr}/Assicurazione viaggio.pdf",
            arrivo + dt.timedelta(minutes=3),
            "Copia identica della polizza già arrivata (in Marco/Da confermare): anche in una cartella 'mantieni' "
            "un duplicato esatto va in Duplicati e non nella cartella (D7).",
            cartella_arrivo=pr, modo_cartella="mantieni", dove=dove, pratica=pr)

    # --- Cartella con la marca "pratica" (la regola dell'8/12): i riconosciuti si archiviano come gli altri, gli
    #     altri restano in Da confermare con la struttura della cartella; la pratica è registrata
    pr = "Visite 2026"
    pratica = dict(cartella_arrivo=pr, modo_cartella="pratica", pratica=pr)
    arrivo = T(2026, 10, 15, 19, 0)
    scrivi_marca(R, "Giulia", pr, {"formato": 1, "modo": "pratica", "utente": "Giulia"}, arrivo)
    nome = f"{pr}/Esami/Referto ottobre.pdf"
    scrivi_pdf(referto_analisi(pers2, D(2026, 10, 14), rnd), R.path("Giulia", nome), "Referto",
               "Laboratorio Analisi Cliniche Demo", D(2026, 10, 14))
    R.aggiungi("Giulia", nome, "pdf_testo", "referto", "Referto esami sangue", D(2026, 10, 14), "Giulia", tema="Salute",
               serie="Referti", emittente="Laboratorio Analisi Cliniche Demo", arrivo=arrivo,
               note="Riconosciuto: si archivia come gli altri anche se è in una pratica.", **pratica)
    nome = f"{pr}/Promemoria appuntamento.pdf"
    pg = documento_semplice("Poliambulatorio Demo", (30, 120, 130), "Promemoria appuntamento",
                            [("Data", "01/10/2026"), ("Assistita", pers2["nome"]), ("Reparto", "cardiologia"),
                             ("Giorno", "20/11/2026, ore 10:30"),
                             ("Sportello", "3")],
                            "Si prega di arrivare 15 minuti prima con la tessera sanitaria. Per spostare "
                            "l'appuntamento chiamare il numero in alto.", riga2="Via Esempio 5 - 99002 Città Beta")
    scrivi_pdf(pg, R.path("Giulia", nome), "", "Poliambulatorio Demo", D(2026, 10, 1))
    R.aggiungi("Giulia", nome, "pdf_testo", "promemoria", "Promemoria appuntamento", D(2026, 10, 1), "Giulia",
               emittente="Poliambulatorio Demo", motivo="tipo non riconosciuto", arrivo=arrivo + dt.timedelta(minutes=1),
               note="Tipo non riconosciuto dentro una pratica: resta in Da confermare con la struttura della cartella.",
               **pratica)

    destinazioni(R.voci)
    return R


def scrivi_marca(R, mitt, cartella, marca, arrivo):
    """La marca che il client scrive nella cartella trascinata prima di copiarci i file (formato-indice §1.6).
    Non è un documento: non compare in atteso.json."""
    p = os.path.join(os.path.dirname(R.path(mitt, f"{cartella}/x")), ".dcr-cartella.json")
    with open(p, "w", encoding="utf-8", newline="\n") as f:
        json.dump(marca, f, ensure_ascii=False)
    os.utime(p, (arrivo.timestamp(),) * 2)


# ----------------------------------------------------------------------------------------------- verifica

def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def verifica(root, voci):
    """Riapre ogni file come farebbe il server e controlla formato, pagine, testo, duplicati e nomi."""
    from pypdf import PdfReader
    errori = []
    per_file = {v["file"]: v for v in voci}
    for v in voci:
        p = os.path.join(root, *v["file"].split("/"))
        try:
            if v["formato"].startswith("pdf"):
                r = PdfReader(p)
                testo = "".join(pg.extract_text() or "" for pg in r.pages)
                if len(r.pages) != v["pagine"]:
                    errori.append(f"{v['file']}: {len(r.pages)} pagine invece di {v['pagine']}")
                if v["formato"] == "pdf_testo" and "FITTIZIO" not in testo:
                    errori.append(f"{v['file']}: testo non estraibile")
                if v["formato"] == "pdf_immagine" and (testo.strip() or not r.pages[0].images):
                    errori.append(f"{v['file']}: doveva essere solo immagine")
            elif v["formato"] == "jpg":
                with Image.open(p) as im:
                    im.verify()
                with Image.open(p) as im:
                    im.load()
                    if im.format != "JPEG" or im.getexif().get(0x010F) != "Demo Phone":
                        errori.append(f"{v['file']}: JPEG o EXIF non validi")
            elif v["formato"] == "docx":
                if "FITTIZIO" not in docx.Document(p).sections[0].footer.paragraphs[0].text:
                    errori.append(f"{v['file']}: piè di pagina mancante")
            elif v["formato"] == "xlsx":
                if "FITTIZIO" not in str(list(openpyxl.load_workbook(p).active.values)):
                    errori.append(f"{v['file']}: contenuto inatteso")
        except Exception as e:                              # noqa: BLE001 - qualsiasi errore = file rotto
            errori.append(f"{v['file']}: non si apre ({e})")
        if abs(os.path.getmtime(p) - dt.datetime.fromisoformat(v["arrivo"]).timestamp()) > 2:
            errori.append(f"{v['file']}: data del file diversa da 'arrivo'")
        if v["duplicato_di"] and per_file[v["duplicato_di"]]["sha256"] != v["sha256"]:
            errori.append(f"{v['file']}: non è identico a {v['duplicato_di']}")
        if v["copia_di"] and per_file[v["copia_di"]]["sha256"] == v["sha256"]:
            errori.append(f"{v['file']}: è identico (doveva essere solo simile)")
    # D7: due file identici non marcati come duplicati devono stare in aree che il mittente non vede
    ordine = sorted(voci, key=lambda v: v["arrivo"])
    for i, v in enumerate(ordine):
        for o in ordine[:i]:
            if o["sha256"] == v["sha256"] and not v["duplicato_di"] and \
                    _area_reale(o) in (v["mittente"], "Famiglia"):
                errori.append(f"{v['file']}: identico a {o['file']} che il mittente vede, ma non è un duplicato")
    finali = [(v["cartella_finale"], v["nome_finale"].lower()) for v in voci]
    if len(set(finali)) != len(finali):
        errori.append("due file con lo stesso percorso finale")
    return errori


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("cartella")
    ap.add_argument("--sovrascrivi", action="store_true", help="riscrive i file del set se esistono già")
    ap.add_argument("--seme", type=int, default=2026,
                    help="seme casuale: stesso seme = stessi file (i .docx/.xlsx cambiano solo nei byte)")
    a = ap.parse_args()
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    root = os.path.abspath(a.cartella)
    if any(os.path.exists(os.path.join(root, x)) for x in ("Marco", "Giulia", "atteso.json")) and not a.sovrascrivi:
        sys.exit(f"{root} contiene già un set di prova: usa --sovrascrivi per riscriverlo (non cancella altri file).")
    os.makedirs(root, exist_ok=True)
    R = genera(root, a.seme)
    for v in R.voci:
        p = os.path.join(root, *v["file"].split("/"))
        v["sha256"], v["byte"] = sha256(p), os.path.getsize(p)
    voci = sorted(R.voci, key=lambda v: v["file"])
    atteso = {
        "versione": 3,
        "generatore": "desktop/tools/make_demo_docs.py",
        "seme": a.seme,
        "nota": "Classificazione attesa dei file in Marco/In arrivo e Giulia/In arrivo secondo le decisioni D1-D8 e D12. "
                "Prima della prova copiare registro-iniziale.json nel registro delle entità. Tutti i dati sono inventati. "
                "I nomi dei campi verranno riallineati al formato dell'indice (T0.4).",
        "segnaposto": {DATA_ARRIVO: "data (AAAA-MM-GG) in cui il server vede il file: per i documenti senza data "
                                    "(D6), seguita da " + DATA_INCERTA + " con il punto di domanda a larghezza piena"},
        "campi": {
            "file": "percorso relativo a questa cartella; la data di modifica del file è 'arrivo' (l'ordine conta)",
            "mittente": "di chi è l'In arrivo (Marco o Giulia)",
            "formato": "pdf_testo | pdf_immagine (serve OCR) | jpg | docx | xlsx",
            "tipo, nome_tipo, emittente": "tipo in codice, tipo come va nel nome del file, emittente abbreviato (D6)",
            "entita, tema": "primo livello dell'archivio (D4): l'entità se c'è, altrimenti il tema",
            "area": "Famiglia | Marco | Giulia; null = area dubbia",
            "esito": "archivio | da_confermare | duplicati",
            "motivo": "perché va in Da confermare: entità nuova | entità incerta | area dubbia | illeggibile | "
                      "tipo non riconosciuto",
            "cartella_finale, nome_finale": "dove deve finire il file e con che nome (D4, D6; in Da confermare e "
                                            "Duplicati il nome resta quello originale)",
            "proposta": "per i Da confermare: area, entità, cartella e nome dopo la conferma (cartella null = "
                        "documento di una pratica)",
            "duplicato_di, originale_in": "D7: file identico arrivato prima e visibile al mittente, e dove sta",
            "copia_di, etichetta_copia": "D8: stesso documento in un altro file; sta accanto al principale",
            "cartella_arrivo, modo_cartella, dove": "per i file arrivati dentro una cartella: la cartella di primo "
                                                   "livello e il suo modo (formato-indice §1.6: organizza senza "
                                                   "marca, mantieni o pratica dalla marca .dcr-cartella.json; dove = "
                                                   "il posto scelto con mantieni)",
            "pratica": "la pratica registrata (modi mantieni e pratica); null con organizza",
        },
        "file": voci,
    }
    with open(os.path.join(root, "atteso.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(atteso, f, ensure_ascii=False, indent=2)
    with open(os.path.join(root, "registro-iniziale.json"), "w", encoding="utf-8", newline="\n") as f:
        json.dump(registro_iniziale(), f, ensure_ascii=False, indent=2)
    errori = verifica(root, voci)
    conta = {}
    for v in voci:
        conta[v["esito"]] = conta.get(v["esito"], 0) + 1
    print(f"{len(voci)} file in {root}: Marco {sum(v['mittente'] == 'Marco' for v in voci)}, "
          f"Giulia {sum(v['mittente'] == 'Giulia' for v in voci)}")
    print("esiti: " + ", ".join(f"{k} {n}" for k, n in sorted(conta.items())) + "; archivio per area: " +
          ", ".join(f"{ar} {sum(v['esito'] == 'archivio' and v['area'] == ar for v in voci)}"
                    for ar in ("Famiglia", "Marco", "Giulia")))
    if errori:
        print("ERRORI:\n  " + "\n  ".join(errori))
        sys.exit(1)
    print("verifica: tutti i file si aprono e corrispondono ad atteso.json")


if __name__ == "__main__":
    main()
