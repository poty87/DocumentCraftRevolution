"""Correzioni dopo la prima prova con documenti veri (T7): file riservati fuori dall'indice, Altri file, eliminazione
definitiva, date (testo, metadati, data del file), serie (sinonimi, documenti isolati, posto), scontrino contro
bolletta dell'IA, surrogati nel testo, registro del turno GPU, migrazione dello schema 1 → 2.

Tutti i contenuti sono inventati (D15)."""

import datetime as dt
import json
import os
import sqlite3
import time

import pytest
from conftest import REGISTRO, metti, richiesta
from test_classificatore_ia import con_ia, risposta

import estrazione
import indice
import motore_ia
import nomi
import regole
import segreti
import serie as S

ORA = time.time()


def doc_di(m, persona, nome):
    a = m.indici.uno(persona, "SELECT * FROM arrivi WHERE nome_originale = ? ORDER BY id DESC", (nome,))
    d = m.indici.uno(a["doc_area"], "SELECT * FROM documenti WHERE id = ?", (a["doc_id"],)) if a["doc_id"] else None
    return a, d


def esiste(radice, rel):
    return os.path.exists(os.path.join(radice, *rel.split("/")))


def esito(m, persona, uid):
    r = m.indici.uno(persona, "SELECT stato, esiti FROM richieste WHERE uid = ?", (uid,))
    return r["stato"], json.loads(r["esiti"])


# ---------------------------------------------------------------- segreti → Riservati

SEED = " ".join(f"{i} {w}" for i, w in enumerate(
    "abandon ability able about above absent absorb abstract absurd abuse access accident".split(), 1))
CHIAVE = "-----BEGIN OPENSSH PRIVATE KEY-----\nb3BlbnNzaC1rZXktdjEAAAAABG5vbmUAAAAEbm9uZQ\n" \
         "-----END OPENSSH PRIVATE KEY-----\n"


@pytest.mark.parametrize("nome, testo, est", [
    ("parole.txt", SEED, "txt"),
    ("id_server", CHIAVE, None),
    ("note.txt", "sito di prova\nutente: prova\npassword: Xy7-finta-99", "txt"),
    ("codici github.txt", "\n".join(f"{i:05d}-{i * 7:05d}" for i in range(10, 20)), "txt"),
    ("archivio.kdbx", "", "kdbx"),
    ("prodotto.lic.xml", "<licenza/>", "xml"),
    ("password wifi.txt", "rete di casa", "txt"),
    ("mail.txt", "utente.prova@example.com\nfragola77", "txt"),
    ("account.txt", "uno@example.com\nlampone\n\ndue@example.com\nmirtillo", "txt"),
])
def test_segreti_riconosciuti(nome, testo, est):
    perche = segreti.motivo(nome, testo, est)
    assert perche
    assert "Xy7" not in perche and "abandon" not in perche     # il motivo non contiene il segreto


@pytest.mark.parametrize("nome, testo, est", [
    ("licenza di guida.pdf", "Licenza di guida in pista rilasciata dall'autodromo. " * 10, "pdf"),
    ("carta identita.pdf", "Repubblica Italiana carta d'identità elettronica numero CA00000AA PIN e PUK nella busta "
                           "consegnata al titolare. " * 5, "pdf"),
    ("guida password.pdf", "Come scegliere una password sicura: lunga, unica per ogni sito, con un gestore. " * 60,
     "pdf"),
    ("prenotazione.pdf", "Prenotazione confermata. Codice PIN per il check-in: 4321. Hotel Demo, camera doppia, "
                         "arrivo 12/03/2026, partenza 14/03/2026. " * 8, "pdf"),
    ("lettera.txt", "Cara zia, ti scrivo per raccontarti del viaggio, del mare e delle passeggiate. " * 3, "txt"),
    ("mail.txt", "zia.prova@example.com\n\ntanti auguri", "txt"),      # una lettera con l'indirizzo (10/12)
])
def test_segreti_falsi_positivi(nome, testo, est):
    assert segreti.motivo(nome, testo, est) is None


def test_riservati_e_altri_file_fuori_dall_indice(motore, radice):
    metti(radice, "Marco", "cose/parole.txt", contenuto=SEED, quando=ORA - 9000)
    metti(radice, "Marco", "cose/progetto.zip", contenuto=b"PK\x05\x06" + b"\0" * 18, quando=ORA - 8000)
    motore.giro()
    a, d = doc_di(motore, "Marco", "parole.txt")
    assert (a["esito"], a["percorso"], d) == ("riservato", "Marco/Riservati/cose/parole.txt", None)
    assert a["messaggio"].startswith("Riservato (") and "abandon" not in a["messaggio"]
    assert esiste(radice, a["percorso"])
    for area in ("Famiglia", "Marco", "Giulia"):
        assert not motore.indici.uno(area, "SELECT 1 FROM file WHERE nome_originale = 'parole.txt'")
        assert not motore.indici.uno(area, "SELECT 1 FROM testi WHERE testo LIKE '%abandon%'")
    a, d = doc_di(motore, "Marco", "progetto.zip")
    assert (a["esito"], a["percorso"], d) == ("altri_file", "Marco/Altri file/cose/progetto.zip", None)
    # nell'indice pubblicato c'è solo la riga di arrivi
    man = json.loads((radice / "_DCR" / "Marco" / "indice.json").read_text(encoding="utf-8"))
    assert man["schema"] == indice.FORMATO == 2
    assert b"abandon" not in (radice / "_DCR" / "Marco" / man["file"]).read_bytes()


# ---------------------------------------------------------------- eliminazione definitiva

def test_elimina_definitivo(motore, radice):
    metti(radice, "Marco", "Bolletta_Elettra_2026-01.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 9000)
    metti(radice, "Giulia", "bolletta gennaio.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 8000)
    metti(radice, "Marco", "nota.txt", contenuto="Appunto sul quaderno: parola Zanzibarite da ricordare. " * 4,
          quando=ORA - 7000)
    motore.giro()
    a_b, bol = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    a_d, _ = doc_di(motore, "Giulia", "bolletta gennaio.pdf")
    a_n, nota = doc_di(motore, "Marco", "nota.txt")
    f_bol = motore.indici.uno("Famiglia", "SELECT * FROM file WHERE doc_id = ?", (bol["id"],))
    assert f_bol["anteprima"] == 1
    anteprima = os.path.join(radice, "_DCR", "Famiglia", "anteprime", str(f_bol["id"] // 1000), f"{f_bol['id']}.webp")
    assert os.path.exists(anteprima)
    # un'eliminazione normale prima (il file va nel cestino): quella definitiva lo trova già lì
    richiesta(radice, "Marco", [{"azione": "elimina_documento", "doc_id": nota["id"]}])
    motore.giro()
    for _ in range(3):        # qualche revisione pubblicata in più
        motore.pubblica_tutto(forza=True)
    assert len([n for n in os.listdir(radice / "_DCR" / "Famiglia") if n.startswith("indice-")]) > 1

    u = richiesta(radice, "Marco", [{"azione": "elimina_definitivo", "doc_id": bol["id"]},
                                    {"azione": "elimina_definitivo", "doc_id": nota["id"]}])
    motore.giro()
    assert esito(motore, "Marco", u)[0] == "applicata"
    # i file nel #recycle, anche il duplicato di Giulia; l'anteprima tolta
    assert not esiste(radice, a_b["percorso"]) and esiste(radice, "#recycle/" + a_b["percorso"])
    assert not esiste(radice, a_d["percorso"]) and esiste(radice, "#recycle/" + a_d["percorso"])
    assert esiste(radice, "#recycle/" + a_n["percorso"])
    assert not os.path.exists(anteprima)
    # nell'indice: niente documento, file, testo, operazioni (tranne quella definitiva), proposte
    for doc_id in (bol["id"], nota["id"]):
        for area in ("Famiglia", "Marco", "Giulia"):
            assert not motore.indici.uno(area, "SELECT 1 FROM documenti WHERE id = ?", (doc_id,))
            assert not motore.indici.uno(area, "SELECT 1 FROM file WHERE doc_id = ?", (doc_id,))
            assert not motore.indici.uno(area, "SELECT 1 FROM proposte_documenti WHERE doc_id = ?", (doc_id,))
            ops = motore.indici.tutti(area, "SELECT dettagli, annullabile FROM operazioni WHERE doc_id = ?", (doc_id,))
            assert [(json.loads(o["dettagli"]), o["annullabile"]) for o in ops] in ([], [({"definitivo": True}, 0)])
    for persona, nome in (("Marco", "Bolletta_Elettra_2026-01.pdf"), ("Giulia", "bolletta gennaio.pdf"),
                          ("Marco", "nota.txt")):
        a, d = doc_di(motore, persona, nome)
        assert (a["esito"], a["percorso"], a["file_id"], d) == ("eliminato", None, None, None)
    assert not motore.indici.uno("Famiglia", "SELECT 1 FROM fts_testo WHERE fts_testo MATCH 'Zanzibarite'")
    assert not motore.indici.uno("Marco", "SELECT 1 FROM fts_testo WHERE fts_testo MATCH 'Zanzibarite'")
    # nessuna traccia del testo nel file dell'indice, né nel suo WAL, né nelle revisioni pubblicate (solo l'ultima)
    for area in ("Famiglia", "Marco"):
        locale = os.path.join(motore.indici.cartella, f"{area}.sqlite")
        for p in (locale, locale + "-wal"):
            if os.path.exists(p):
                assert b"Zanzibarite" not in open(p, "rb").read().replace(b"\0", b"")
        pubblicate = [n for n in os.listdir(radice / "_DCR" / area) if n.startswith("indice-")]
        man = json.loads((radice / "_DCR" / area / "indice.json").read_text(encoding="utf-8"))
        assert pubblicate == [man["file"]]
        con = sqlite3.connect(radice / "_DCR" / area / man["file"])
        con.execute("INSERT INTO fts_testo(fts_testo) VALUES ('integrity-check')")
        con.close()
        assert b"Zanzibarite" not in (radice / "_DCR" / area / man["file"]).read_bytes()
    # non si annulla
    op = motore.indici.uno("Famiglia", "SELECT id FROM operazioni WHERE doc_id = ?", (bol["id"],))
    u2 = richiesta(radice, "Marco", [{"azione": "annulla_operazione", "operazione_id": op["id"]}])
    motore.giro()
    assert esito(motore, "Marco", u2)[0] == "rifiutata"


# ---------------------------------------------------------------- date

@pytest.mark.parametrize("riga, attesa", [
    ("Emessa il 12 marzo 2026", "2026-03-12"),
    ("Data: 1° MAR. 2026", "2026-03-01"),
    ("scontrino 28-08-2018 ore 10:12", "2018-08-28"),
    ("creato 2026-03-12", "2026-03-12"),
    ("del 28-08-18", "2018-08-28"),
    ("il giorno 12 / 03 / 2026", "2026-03-12"),
])
def test_date_nel_testo(riga, attesa):
    assert attesa in [d for _pos, d in regole.date_in_riga(riga)]


@pytest.mark.parametrize("riga", ["tel. 095.12.34.56", "pratica 2026-1234-5678"])
def test_non_sono_date(riga):
    assert not regole.date_in_riga(riga)


def test_data_dei_metadati(tmp_path):
    import docx
    import pypdf
    p = tmp_path / "x.docx"
    d = docx.Document()
    d.add_paragraph("testo senza date")
    d.core_properties.created = dt.datetime(2019, 5, 6, 10, 0)
    d.save(p)
    assert estrazione.data_metadati(str(p)) == "2019-05-06"
    w = pypdf.PdfWriter()
    w.add_blank_page(100, 100)
    w.add_metadata({"/CreationDate": "D:20170203101500+01'00'"})
    with open(tmp_path / "x.pdf", "wb") as f:
        w.write(f)
    assert estrazione.data_metadati(str(tmp_path / "x.pdf")) == "2017-02-03"
    # date non plausibili: modelli di Word del 1601, fotocamere senza orologio
    assert estrazione._data_valida("1601-01-01") is None and estrazione._data_valida("2000-01-01") is None
    assert estrazione._data_valida(dt.date.today() + dt.timedelta(days=30)) is None


def test_nome_e_cartella_con_data_incerta():
    assert nomi.nome_file("2019-05-06", 1, "Manuale", None, None, "pdf", data_da="file") == \
        "2019-05-06 (data file) Manuale.pdf"
    assert nomi.nome_file("2019-05-06", 1, "Manuale", None, None, "pdf", data_da="metadati") == \
        f"2019-05-06 {nomi.DATA_INCERTA} Manuale.pdf"
    # la cartella dell'anno solo con una data letta nel testo
    assert nomi.cartella("Famiglia", "Casa A", "Bollette luce", True, "2026-01-15") == \
        "Famiglia/Archivio/Casa A/Bollette luce/2026"
    assert nomi.cartella("Famiglia", "Casa A", "Bollette luce", True, "2026-01-15", data_incerta=True) == \
        "Famiglia/Archivio/Casa A/Bollette luce"
    # senza serie: direttamente nell'entità o nel tema (niente più «Altri documenti»)
    assert nomi.cartella("Marco", "Ricordi", None, False, "2026-01-15") == "Marco/Archivio/Ricordi"


def test_data_del_file_se_non_c_e_altro(radice, dati):
    """Un appunto senza date nel testo né metadati: la data è quella del file, segnata «(data file)», e il file non
    va nella cartella di un anno."""
    quando = time.mktime((2021, 6, 10, 12, 0, 0, 0, 0, -1))
    testo = "Promemoria per la manutenzione della caldaia: controllare la pressione e pulire il filtro. " * 3
    metti(radice, "Marco", "caldaia.txt", contenuto=testo, quando=quando)
    m, _ = con_ia(radice, dati, {"caldaia.txt": risposta(categoria="altro", tipo="Promemoria", tema="Casa",
                                                         serie="Manutenzioni")})
    try:
        m.giro()
        a, d = doc_di(m, "Marco", "caldaia.txt")
        assert d["data_documento"] == "2021-06-10" and d["data_incerta"] == 1
        assert json.loads(d["confidenze"])["data_da"] == "file"
        p = m.indici.uno("Marco", "SELECT p.dati FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = p.id "
                                  "WHERE pd.doc_id = ?", (d["id"],))
        assert "2021-06-10 (data file) Promemoria" in json.loads(p["dati"])["percorso"]
    finally:
        m.chiudi()


# ---------------------------------------------------------------- serie

def test_sinonimi_e_stessa_serie():
    assert S.canonico("Manuali tecnici") == "Manuali" and S.canonico("libretti di istruzioni") == "Manuali"
    assert S.canonico("Polizze assicurative") == "Polizze"
    assert S.stessa("Manuale", "Manuali") and S.stessa("Ricette di famiglia", "Ricette famiglia")
    assert not S.stessa("Contratti", "Contratti di lavoro")          # due serie note diverse
    assert S.scegli("manuali d'uso", ["Manuali"]) == ("Manuali", True)
    assert S.scegli("Ricette di famiglia", []) == ("Ricette di famiglia", False)
    assert S.scegli("Bollette luce", []) == ("Bollette luce", True)


def test_serie_e_posto():
    assert not S.compatibile("Carte d'identità", 123, None)                 # sotto una casa no
    assert S.compatibile("Carte d'identità", None, "Documenti d'identità")
    assert not S.compatibile("Bollette luce", None, "Garanzie e acquisti")  # bolletta sotto un tema dell'archivio no
    assert S.compatibile("Bollette luce", 123, None)
    assert S.compatibile("Bollette luce", None, "Casa A")                   # in un'area privata la casa è un tema


RICETTA = "Ricetta della nonna del 14/03/2023: torta di mele. Farina, uova, zucchero, mele, burro. Cuocere un'ora. "


def test_serie_nuova_nasce_al_secondo_documento(radice, dati):
    """Una serie che non è fra quelle note: il primo documento va direttamente nel tema; al secondo nasce la cartella
    della serie e il primo ci viene spostato."""
    metti(radice, "Marco", "torta.txt", contenuto=RICETTA * 2, quando=ORA - 9000)
    metti(radice, "Marco", "crostata.txt", contenuto=RICETTA.replace("torta di mele", "crostata") * 2,
          quando=ORA - 8000)
    r = dict(categoria="altro", tipo="Ricetta di cucina", tema="Ricordi", serie="Ricette di famiglia",
             data_documento="2023-03-14")
    m, _ = con_ia(radice, dati, {"torta.txt": risposta(**r), "crostata.txt": risposta(**r)})
    try:
        m.giro()
        prop = {}
        for nome in ("torta.txt", "crostata.txt"):
            _, d = doc_di(m, "Marco", nome)
            assert d["stato"] == "da_confermare"
            prop[nome] = m.indici.uno("Marco", "SELECT p.id, p.dati FROM proposte p JOIN proposte_documenti pd "
                                               "ON pd.proposta_id = p.id WHERE pd.doc_id = ?", (d["id"],))
        # la proposta mostra dove andrebbe adesso: nel tema, senza cartella della serie
        assert json.loads(prop["torta.txt"]["dati"])["percorso"].startswith("Marco/Archivio/Ricordi/2023-03-14 ")
        richiesta(radice, "Marco", [{"azione": "conferma_proposta", "proposta_id": prop["torta.txt"]["id"]}])
        m.giro()
        a1, d1 = doc_di(m, "Marco", "torta.txt")
        assert d1["stato"] == "archiviato" and d1["serie"] is None
        assert os.path.dirname(a1["percorso"]) == "Marco/Archivio/Ricordi"
        assert json.loads(d1["confidenze"])["serie_proposta"] == "Ricette di famiglia"
        richiesta(radice, "Marco", [{"azione": "conferma_proposta", "proposta_id": prop["crostata.txt"]["id"]}])
        m.giro()
        for nome in ("torta.txt", "crostata.txt"):
            a, d = doc_di(m, "Marco", nome)
            assert d["serie"] == "Ricette di famiglia", nome
            assert os.path.dirname(a["percorso"]) == "Marco/Archivio/Ricordi/Ricette di famiglia", nome
            assert esiste(radice, a["percorso"])
        assert not esiste(radice, a1["percorso"])
    finally:
        m.chiudi()


def test_bolletta_portata_in_un_tema_perde_la_serie(motore, radice):
    """Il caso della prova: una bolletta luce finita in «Garanzie e acquisti» non si porta dietro la cartella
    «Bollette luce» (la serie si ricalcola quando cambia il posto e non la sceglie l'utente)."""
    metti(radice, "Marco", "Bolletta_Elettra_2026-01.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 9000)
    motore.giro()
    _, bol = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    u = richiesta(radice, "Marco", [{"azione": "correggi_scheda", "doc_id": bol["id"],
                                     "campi": {"entita_id": None, "tema": "Garanzie e acquisti"}}])
    motore.giro()
    assert esito(motore, "Marco", u)[0] == "applicata"
    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    assert d["serie"] != "Bollette luce" and "/Bollette luce/" not in a["percorso"]
    assert a["percorso"].startswith("Famiglia/Archivio/Garanzie e acquisti/")
    # la serie rimasta senza documenti sparisce (10/12: «Fotofrafia» corretto lasciava serie vuote nel registro)
    assert bol["serie_id"] and not motore.indici.uno("Famiglia", "SELECT 1 FROM serie WHERE id = ?", (bol["serie_id"],))


# ---------------------------------------------------------------- scontrino contro la bolletta dell'IA

SCONTRINO = """ELETTRO LUCE SNC
Via Roma 1 Città Alfa
DOCUMENTO COMMERCIALE di vendita o prestazione
LAMPADINA LED E27        4,90
TOTALE COMPLESSIVO       4,90
CONTANTE                10,00
RESTO                    5,10
28-08-2018 10:12"""


def test_scontrino_non_diventa_bolletta(radice, dati):
    metti(radice, "Marco", "scan001.txt", contenuto=SCONTRINO, quando=ORA - 9000)
    m, _ = con_ia(radice, dati, {"scan001.txt": risposta(categoria="bolletta_luce", tipo="Bolletta luce",
                                                         data_documento="2018-08-28")})
    try:
        m.giro()
        a, d = doc_di(m, "Marco", "scan001.txt")
        assert d["tipo"] == "Scontrino" and d["data_documento"] == "2018-08-28"
        assert "Bollette luce" not in (a["percorso"] or "")
        assert json.loads(d["confidenze"])["tipo_da"] == "regole"
    finally:
        m.chiudi()


# ---------------------------------------------------------------- errori della prova

def test_surrogati_tolti(tmp_path):
    assert estrazione.senza_surrogati("ab\udcffc") == "ab�c"
    "x".join([estrazione.senza_surrogati("\ud800")]).encode("utf-8")      # si codifica senza errori


def test_turno_non_cominciato_non_registra_durata(monkeypatch):
    righe = []
    monkeypatch.setattr(motore_ia, "log", righe.append)
    nome = f"DCR-test-turno-{os.getpid()}-{time.time_ns()}"
    t = motore_ia.TurnoGPU(0, controlli={"uso": lambda: 99, "libera": lambda: 20000, "lightcraft": lambda: False,
                                         "ora": lambda: 1_000_000.0}, nome=nome)
    with pytest.raises(motore_ia.GpuOccupata, match="usata da un altro programma"):
        t.prendi()
    assert t.mutex is None and t.preso == 0
    t.lascia()
    assert not [r for r in righe if "released" in r]


# ---------------------------------------------------------------- migrazione dello schema

def test_migrazione_da_1_a_2(dati):
    import indice as I
    ind = I.Indici(str(dati))
    con = ind.con["Marco"]
    # lo schema 1: arrivi senza i nuovi esiti
    con.executescript("""
        PRAGMA foreign_keys = OFF;
        CREATE TABLE arrivi_v1 AS SELECT * FROM arrivi;
        DROP TABLE arrivi;
        CREATE TABLE arrivi (
            id INTEGER PRIMARY KEY, sha256 TEXT NOT NULL CHECK (length(sha256) = 64), nome_originale TEXT NOT NULL,
            byte INTEGER NOT NULL, mittente TEXT NOT NULL,
            origine TEXT NOT NULL CHECK (origine IN ('telefono','desktop','cartella','cernita')),
            dispositivo TEXT NOT NULL DEFAULT '', percorso_arrivo TEXT NOT NULL, arrivato_il TEXT NOT NULL,
            esito TEXT NOT NULL CHECK (esito IN ('in_coda','archiviato','da_confermare','copia_aggiunta',
                                                 'duplicato','errore')),
            doc_id INTEGER, doc_area TEXT, file_id INTEGER, percorso TEXT, messaggio TEXT NOT NULL DEFAULT '',
            aggiornato_il TEXT NOT NULL);
        DROP TABLE arrivi_v1;
        INSERT INTO arrivi VALUES (1, '%s', 'a.pdf', 1, 'Marco', 'cartella', '', 'Marco/In arrivo/a.pdf',
                                   '2026-01-01T00:00:00Z', 'archiviato', NULL, NULL, NULL, NULL, '',
                                   '2026-01-01T00:00:00Z');
        UPDATE meta SET valore = '1' WHERE chiave IN ('formato', 'leggibile_da');
        PRAGMA user_version = 1;
    """ % ("0" * 64))
    with pytest.raises(sqlite3.IntegrityError):
        con.execute("UPDATE arrivi SET esito = 'riservato' WHERE id = 1")
    ind.chiudi()
    ind = I.Indici(str(dati))
    try:
        con = ind.con["Marco"]
        assert con.execute("PRAGMA user_version").fetchone()[0] == 2
        assert con.execute("SELECT valore FROM meta WHERE chiave = 'formato'").fetchone()[0] == "2"
        con.execute("UPDATE arrivi SET esito = 'riservato' WHERE id = 1")
        assert [tuple(r) for r in con.execute("SELECT nome_originale, esito FROM arrivi")] == [("a.pdf", "riservato")]
        assert con.execute("PRAGMA foreign_key_check").fetchall() == []
        assert con.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        ind.chiudi()


# ---------------------------------------------------------------- pubblicazione solo delle aree cambiate

def test_richiesta_non_ripubblica_le_aree_non_toccate(motore, radice):
    """Una richiesta di Marco su un suo documento privato non ripubblica Giulia (la prova T7: ogni richiesta di una
    persona ripubblicava anche l'area vuota dell'altra, perché il piano aggiorna `arrivi` in tutte le persone)."""
    metti(radice, "Marco", "Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 9000)
    motore.giro()

    def rev(area):
        return json.loads((radice / "_DCR" / area / "indice.json").read_text(encoding="utf-8"))["revisione"]

    prima = {a: rev(a) for a in ("Famiglia", "Marco", "Giulia")}
    _, ced = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    u = richiesta(radice, "Marco", [{"azione": "ripristina_nome_originale", "file_id": motore.indici.uno(
        "Marco", "SELECT id FROM file WHERE doc_id = ?", (ced["id"],))["id"]}])
    motore.giro()
    assert esito(motore, "Marco", u)[0] == "applicata"
    assert rev("Marco") == prima["Marco"] + 1
    assert (rev("Famiglia"), rev("Giulia")) == (prima["Famiglia"], prima["Giulia"])
