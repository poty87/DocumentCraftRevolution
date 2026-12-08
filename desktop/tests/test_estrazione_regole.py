"""Estrazione del testo (PDF, doc, odt, tif multipagina, zip, formati sconosciuti) e classificazione a regole."""

import os

import pytest
from conftest import FIXTURES, REGISTRO

import entita as E
import estrazione
import ocr
import regole
from classificatore import DatiDocumento
from indice import Indici, adesso


def test_pdf_digitale():
    e = estrazione.estrai(os.path.join(FIXTURES, "Bolletta_Elettra_2026-01.pdf"))
    assert e.digitale and e.testo_da == "testo" and e.pagine >= 1
    assert "IT999E00110001" in e.testo.replace(" ", "")
    assert e.anteprima is not None


@pytest.mark.parametrize("nome", ["preventivo-word97.doc", "preventivo.odt"])
def test_doc_e_odt(nome):
    e = estrazione.estrai(os.path.join(FIXTURES, nome))
    assert e.testo_da == "testo" and not e.avvisi
    assert "PREVENTIVO N. 42/2026" in e.testo
    assert "€ 2.350,00" in e.testo and "Città Alfa" in e.testo


def test_zip_e_formato_sconosciuto(tmp_path):
    z = tmp_path / "a.zip"
    z.write_bytes(b"PK\x05\x06" + b"\0" * 18)
    assert estrazione.estrai(str(z)).motivo == "archivio_compresso"
    x = tmp_path / "a.xyz"
    x.write_bytes(b"boh")
    assert estrazione.estrai(str(x)).motivo == "formato_non_supportato"


def test_file_rovinato_non_solleva(tmp_path):
    p = tmp_path / "rotto.pdf"
    p.write_bytes(b"%PDF-1.4 non proprio")
    e = estrazione.estrai(str(p))
    assert e.avvisi and not e.testo


@pytest.mark.skipif(not ocr.disponibile(), reason="OCR di Windows non disponibile")
def test_tif_multipagina(tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    pagine = []
    for t in ("Pagina uno della ricevuta di prova", "Pagina due totale pagato euro 45,00"):
        im = Image.new("RGB", (1654, 1170), "white")
        ImageDraw.Draw(im).text((100, 200), t, fill="black", font=ImageFont.truetype("arial.ttf", 48))
        pagine.append(im)
    p = tmp_path / "scansione.tif"
    pagine[0].save(p, save_all=True, append_images=pagine[1:], compression="tiff_deflate")
    e = estrazione.estrai(str(p))
    assert e.pagine == 2
    uno, due = e.testo.split("\f")
    assert "ricevuta" in uno.lower() and "45,00" in due


@pytest.fixture(scope="module")
def registro(tmp_path_factory):
    ind = Indici(str(tmp_path_factory.mktemp("reg")))
    E.importa(ind, REGISTRO, adesso())
    r = E.carica(ind.con, ("Famiglia", "Marco"))
    ind.chiudi()
    return r


def classifica(nome, registro, mittente="Marco", pratica=None, cartella=None):
    e = estrazione.estrai(os.path.join(FIXTURES, nome))
    d = DatiDocumento(testo=e.testo, nome_originale=nome, estensione=nome.rsplit(".", 1)[1], mittente=mittente,
                      digitale=e.digitale, testo_da=e.testo_da, pagine=e.pagine, pratica=pratica, cartella=cartella,
                      formato=e.motivo)
    return regole.Regole().classifica(d, registro)


def test_bolletta_di_casa_nota(registro):
    s = classifica("Bolletta_Elettra_2026-01.pdf", registro)
    assert (s.esito, s.area, s.entita, s.tipo, s.emittente_breve, s.data_documento) == \
        ("archivia", "Famiglia", "Casa A", "Bolletta luce", "Elettra Energia", "2026-01-15")


def test_bolletta_di_casa_nuova(registro):
    s = classifica("Bolletta_Elettra_2026-02.pdf", registro)
    assert s.esito == "da_confermare" and s.motivo == "entita_nuova"
    assert s.nuova_entita["nome"] == "Casa B"


def test_busta_paga_privata(registro):
    s = classifica("Cedolino_2026_11.pdf", registro)
    assert (s.esito, s.area, s.tema, s.tipo) == ("archivia", "Marco", "Lavoro", "Busta paga")


def test_cartella_annidata_suggerisce_entita(registro):
    s = classifica("preventivo-word97.doc", registro, pratica="lavori", cartella="lavori/Casa B/idraulico")
    assert s.esito == "da_confermare"
    assert s.nuova_entita and s.nuova_entita["nome"] == "Casa B"
