"""Nomi dei file e cartelle (D4, D6, D8, D12) e normalizzazione degli indizi (formato-indice §3.1)."""

import entita as E
import nas
import nomi


def test_nome_completo():
    assert nomi.nome_file("2026-03-16", 0, "Bolletta luce", "Elettra Energia", "Casa A", "pdf") == \
        "2026-03-16 Bolletta luce Elettra Energia - Casa A.pdf"


def test_nome_senza_entita_e_senza_data():
    n = nomi.nome_file("2026-12-08", 1, "Referto", None, None, "pdf")
    assert n == f"2026-12-08 {nomi.DATA_INCERTA} Referto.pdf"
    assert "?" not in n                      # Windows non lo ammette


def test_emittente_gia_nel_tipo_non_si_ripete():
    assert nomi.nome_file("2026-06-15", 0, "F24 IMU", "F24", "Casa B", "pdf") == "2026-06-15 F24 IMU - Casa B.pdf"


def test_etichette_copia():
    assert nomi.etichetta_copia("jpg", False, True) == "copia foto"
    assert nomi.etichetta_copia("pdf", False, True) == "copia scansione"
    assert nomi.etichetta_copia("pdf", True, True) == "copia ristampa"
    assert nomi.con_etichetta("a b.pdf", "copia foto") == "a b (copia foto).pdf"


def test_cartella_periodica_con_anno():
    assert nomi.cartella("Famiglia", "Casa A", "Bollette luce", True, "2026-03-16") == \
        "Famiglia/Archivio/Casa A/Bollette luce/2026"
    assert nomi.cartella("Famiglia", "Casa A", "Contratti", False, "2026-03-16") == "Famiglia/Archivio/Casa A/Contratti"


def test_pulisci_nome_e_nome_libero(tmp_path):
    assert nas.pulisci_nome('a:b*c?"d.  ') == "abcd"
    (tmp_path / "x.pdf").write_bytes(b"1")
    (tmp_path / "x (2).pdf").write_bytes(b"1")
    assert nas.nome_libero(str(tmp_path), "x.pdf") == "x (3).pdf"
    assert nas.nome_libero(str(tmp_path), "y.pdf", {"y.pdf"}) == "y (2).pdf"


def test_normalizza_pod_e_cf():
    assert E.normalizza("pod", "it 999 e0011 0001") == "IT999E00110001"
    assert E.normalizza("codice_fiscale", "bncmrc80a01z999k") == "BNCMRC80A01Z999K"


def test_stesso_indirizzo():
    a = E.normalizza("indirizzo", "Via dei Tigli 12, 99001 Città Alfa (XA)")
    b = E.normalizza("indirizzo", "V. dei Tigli, 12 - Citta' Alfa")
    c = E.normalizza("indirizzo", "Via dei Tigli 14, 99001 Città Alfa (XA)")
    assert E.stesso_indirizzo(a, b)
    assert not E.stesso_indirizzo(a, c)
