"""Il server da capo a fondo su un set piccolo: arrivi, duplicati, Da confermare, cartelle annidate, formati non
letti, pubblicazione, richieste dei client, interruzione e ripresa."""

import json
import os
import sqlite3
import time

import pytest
from conftest import marca, metti, richiesta

import indice
import server

ORA = time.time()


def mettiset(radice):
    metti(radice, "Marco", "Bolletta_Elettra_2026-01.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 9000)
    metti(radice, "Giulia", "bolletta gennaio.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 8000)
    metti(radice, "Marco", "Bolletta_Elettra_2026-02.pdf", "Bolletta_Elettra_2026-02.pdf", quando=ORA - 7000)
    metti(radice, "Marco", "Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 6000)
    for nome, sorg, dati in (("preventivo-word97.doc", "preventivo-word97.doc", None),
                             ("preventivo.odt", "preventivo.odt", None),
                             ("foto.zip", None, b"PK\x05\x06" + b"\0" * 18),
                             ("strano.xyz", None, b"boh")):
        metti(radice, "Marco", f"doc personali/Casa B/lavori/{nome}", sorg, dati, quando=ORA - 5000)
    marca(radice, "Marco", "doc personali", "pratica")   # la cartella come pratica (R6, decisione dell'8/12)


def doc_di(m, persona, nome):
    a = m.indici.uno(persona, "SELECT * FROM arrivi WHERE nome_originale = ? ORDER BY id DESC", (nome,))
    d = m.indici.uno(a["doc_area"], "SELECT * FROM documenti WHERE id = ?", (a["doc_id"],)) if a["doc_id"] else None
    return a, d


def esiste(radice, rel):
    return os.path.exists(os.path.join(radice, *rel.split("/")))


def test_un_giro(motore, radice):
    mettiset(radice)
    fatti, ancora = motore.giro()
    assert (fatti, ancora) == (8, 0)
    assert not [f for _d, _s, fs in os.walk(radice / "Marco" / "In arrivo") for f in fs]

    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    assert a["percorso"] == ("Famiglia/Archivio/Casa A/Bollette luce/2026/"
                             "2026-01-15 Bolletta luce Elettra Energia - Casa A.pdf")
    assert esiste(radice, a["percorso"]) and d["stato"] == "archiviato"

    a, _ = doc_di(motore, "Giulia", "bolletta gennaio.pdf")       # D7: duplicato visibile a Giulia (Famiglia)
    assert (a["esito"], a["percorso"]) == ("duplicato", "Giulia/Duplicati/bolletta gennaio.pdf")

    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-02.pdf")
    assert (a["esito"], a["percorso"]) == ("da_confermare", "Marco/Da confermare/Bolletta_Elettra_2026-02.pdf")

    a, d = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["percorso"].startswith("Marco/Archivio/Lavoro/Buste paga/2026/")

    # cartelle annidate: restano annidate in Da confermare, sono una sola pratica, la cartella è nella scheda
    pratiche = motore.indici.tutti("Marco", "SELECT * FROM pratiche")
    assert len(pratiche) == 1 and pratiche[0]["cartella_arrivo"] == "Marco/In arrivo/doc personali"
    # D17 (T7): zip e formati che DCR non sa leggere vanno in Altri file, con le loro cartelle, fuori dall'indice
    for nome, motivo in (("foto.zip", "archivio compresso"), ("strano.xyz", "formato non supportato")):
        a, d = doc_di(motore, "Marco", nome)
        assert (a["esito"], a["percorso"], a["messaggio"], d) == (
            "altri_file", f"Marco/Altri file/doc personali/Casa B/lavori/{nome}", motivo, None)
        assert esiste(radice, a["percorso"])
        assert not motore.indici.uno("Marco", "SELECT 1 FROM file WHERE nome_originale = ?", (nome,))
    for nome, motivo in (("preventivo-word97.doc", "entita_nuova"), ("preventivo.odt", "entita_nuova")):
        a, d = doc_di(motore, "Marco", nome)
        assert a["percorso"] == f"Marco/Da confermare/doc personali/Casa B/lavori/{nome}"
        assert d["pratica_id"] == pratiche[0]["id"]
        cod = motore.indici.uno("Marco", "SELECT valore FROM codici WHERE doc_id = ? AND genere = 'cartella'",
                                (d["id"],))
        assert cod["valore"] == "doc personali/Casa B/lavori"
        p = motore.indici.uno("Marco", "SELECT p.dati FROM proposte p JOIN proposte_documenti pd ON "
                                      "pd.proposta_id = p.id WHERE pd.doc_id = ?", (d["id"],))
        assert json.loads(p["dati"])["motivo"] == motivo

    # pubblicazione: manifest, copia immutabile, FTS coerente, stato e battito
    for area in ("Famiglia", "Marco", "Giulia"):
        man = json.loads((radice / "_DCR" / area / "indice.json").read_text(encoding="utf-8"))
        pub = radice / "_DCR" / area / man["file"]
        con = sqlite3.connect(pub)
        assert con.execute("SELECT count(*) FROM documenti WHERE stato <> 'eliminato'").fetchone()[0] == \
            man["documenti"]
        con.execute("INSERT INTO fts_testo(fts_testo) VALUES ('integrity-check')")
        con.close()
        assert (radice / "_DCR" / area / "stato.json").exists()
    assert json.loads((radice / "_DCR" / "server.json").read_text(encoding="utf-8"))["fase"] == "attesa"
    r = motore.indici.uno("Famiglia", "SELECT d.id FROM fts_testo JOIN file f ON f.id = fts_testo.rowid "
                                      "JOIN documenti d ON d.id = f.doc_id WHERE fts_testo MATCH 'Elettra'")
    assert r is not None


def test_richieste(motore, radice):
    mettiset(radice)
    motore.giro()
    prop = motore.indici.uno("Marco", "SELECT id FROM proposte WHERE genere = 'nuova_entita' AND "
                                     "json_extract(dati, '$.nome') = 'Casa B'")
    _, bol1 = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    _, ced = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    _, zipd = doc_di(motore, "Marco", "preventivo-word97.doc")

    u1 = richiesta(radice, "Marco", [{"azione": "conferma_proposta", "proposta_id": prop["id"], "modifiche": {}}])
    u2 = richiesta(radice, "Giulia", [{"azione": "sposta_area", "doc_id": bol1["id"], "area": "Giulia"}])
    u3 = richiesta(radice, "Marco", [{"azione": "elimina_documento", "doc_id": ced["id"]}])
    u4 = richiesta(radice, "Marco", [{"azione": "correggi_scheda", "doc_id": zipd["id"],
                                     "campi": {"tipo": "Foto", "tema": "Ricordi", "data_documento": "2026-07-01"}}])
    motore.giro()

    def esito(persona, uid):
        r = motore.indici.uno(persona, "SELECT stato, esiti FROM richieste WHERE uid = ?", (uid,))
        return r["stato"], json.loads(r["esiti"])

    # conferma: Casa B confermata con il POD della bolletta, la bolletta archiviata; i file della pratica restano
    assert esito("Marco", u1)[0] == "applicata"
    casa_b = motore.indici.uno("Famiglia", "SELECT * FROM entita WHERE nome = 'Casa B'")
    assert casa_b["stato"] == "confermata"
    assert motore.indici.uno("Famiglia", "SELECT 1 FROM indizi WHERE entita_id = ? AND genere = 'pod'",
                             (casa_b["id"],))
    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-02.pdf")
    assert a["percorso"] == "Famiglia/Archivio/Casa B/Bollette luce/2026/2026-02-16 Bolletta luce Elettra Energia - " \
                            "Casa B.pdf"
    assert esiste(radice, a["percorso"]) and d["stato"] == "archiviato"
    # anche i documenti della pratica (cartella «Casa B») si archiviano (poi u4 li porta in Ricordi: il .doc e la sua
    # copia .odt sono un documento solo, D8); la pratica resta registrata, in Famiglia
    a, d = doc_di(motore, "Marco", "preventivo.odt")
    assert d["area"] == "Famiglia" and d["stato"] == "archiviato" and esiste(radice, a["percorso"])
    pr = motore.indici.uno("Famiglia", "SELECT * FROM pratiche WHERE id = ?", (d["pratica_id"],))
    assert pr["cartella_arrivo"] == "Marco/In arrivo/doc personali"

    # D13: Giulia non può portare nella sua area un documento di Famiglia mandato da Marco
    stato, esiti = esito("Giulia", u2)
    assert stato == "rifiutata" and "Solo chi ha mandato" in esiti[0]["messaggio"]

    # eliminazione: nel cestino del NAS
    assert esito("Marco", u3)[0] == "applicata"
    f = motore.indici.uno("Marco", "SELECT percorso FROM file WHERE doc_id = ?", (ced["id"],))
    assert not esiste(radice, f["percorso"]) and esiste(radice, "#recycle/" + f["percorso"])

    # correzione (dopo la conferma di Casa B): tipo, tema e data nuovi; senza serie il file sta nel tema (T7)
    assert esito("Marco", u4)[0] == "applicata"
    a, d = doc_di(motore, "Marco", "preventivo-word97.doc")
    assert a["percorso"] == "Famiglia/Archivio/Ricordi/2026-07-01 Foto Idraulica Demo.doc"
    assert d["classificato_da"] == "utente" and esiste(radice, a["percorso"])

    # le richieste applicate sono in fatte/ (dopo la pubblicazione)
    assert not [n for n in os.listdir(radice / "_DCR" / "Marco" / "richieste") if n.endswith(".json")]
    assert len(os.listdir(radice / "_DCR" / "Marco" / "richieste" / "fatte")) == 3

    # ripristino, poi annullamento di uno spostamento d'area fatto dal mittente
    u5 = richiesta(radice, "Marco", [{"azione": "ripristina_documento", "doc_id": ced["id"]},
                                    {"azione": "sposta_area", "doc_id": bol1["id"], "area": "Marco"}])
    motore.giro()
    assert esito("Marco", u5) == ("applicata", esito("Marco", u5)[1]), esito("Marco", u5)
    assert esiste(radice, f["percorso"])
    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    assert a["percorso"].startswith("Marco/Archivio/Casa A/") and d["area"] == "Marco"
    assert motore.indici.uno("Famiglia", "SELECT 1 FROM documenti WHERE id = ?", (bol1["id"],)) is None
    op = motore.indici.uno("Marco", "SELECT id FROM operazioni WHERE doc_id = ? AND genere = 'sposta'", (bol1["id"],))
    u6 = richiesta(radice, "Marco", [{"azione": "annulla_operazione", "operazione_id": op["id"]}])
    motore.giro()
    assert esito("Marco", u6)[0] == "applicata"
    a, d = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    assert d["area"] == "Famiglia" and a["percorso"].startswith("Famiglia/Archivio/Casa A/Bollette luce/2026/")
    assert esiste(radice, a["percorso"])

    # la stessa richiesta mandata due volte non fa danni
    os.makedirs(radice / "_DCR" / "Marco" / "richieste", exist_ok=True)
    fatta = next(n for n in os.listdir(radice / "_DCR" / "Marco" / "richieste" / "fatte") if u6[:8] in n)
    (radice / "_DCR" / "Marco" / "richieste" / fatta).write_bytes(
        (radice / "_DCR" / "Marco" / "richieste" / "fatte" / fatta).read_bytes())
    motore.giro()
    _, d2 = doc_di(motore, "Marco", "Bolletta_Elettra_2026-01.pdf")
    assert d2["area"] == "Famiglia"


def test_richiesta_illeggibile_poi_scartata(motore, radice):
    cart = radice / "_DCR" / "Marco" / "richieste"
    cart.mkdir(parents=True, exist_ok=True)
    p = cart / "1-rotta.json"
    p.write_text("{ non json", encoding="utf-8")
    motore.giro()
    assert p.exists()                         # si riprova: potrebbe essere scritta a metà
    vecchio = time.time() - 3600
    os.utime(p, (vecchio, vecchio))
    motore.giro()
    assert not p.exists() and (cart / "scartate" / "1-rotta.json").exists()


def test_interruzione_e_ripresa(radice, dati, monkeypatch):
    """Il PC si spegne dopo aver spostato il file ma prima di scrivere l'indice: al riavvio il giornale completa il
    lavoro, senza file persi né schede doppie."""
    from conftest import REGISTRO
    metti(radice, "Marco", "Bolletta_Elettra_2026-01.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 9000)
    m = server.Motore(str(radice), str(dati), quiet=0, registro=REGISTRO)
    vero = indice._applica

    def spento(indici, rad, piano):
        if piano.descrizione.startswith("arrivo"):
            for da, a in piano.mosse:                       # solo gli spostamenti, poi "si spegne"
                indice.nas.sposta(indice.nas.assoluto(rad, da), indice.nas.assoluto(rad, a))
            raise KeyboardInterrupt("spento")
        return vero(indici, rad, piano)

    monkeypatch.setattr(indice, "_applica", spento)
    with pytest.raises(KeyboardInterrupt):
        m.giro()
    m.chiudi()
    assert os.path.exists(os.path.join(dati, "stato", "giornale.json"))
    assert not os.listdir(radice / "Marco" / "In arrivo")
    monkeypatch.setattr(indice, "_applica", vero)

    m = server.Motore(str(radice), str(dati), quiet=0)      # riavvio
    try:
        assert not os.path.exists(os.path.join(dati, "stato", "giornale.json"))
        docs = m.indici.tutti("Famiglia", "SELECT * FROM documenti")
        assert len(docs) == 1
        f = m.indici.uno("Famiglia", "SELECT percorso FROM file WHERE doc_id = ?", (docs[0]["id"],))
        assert esiste(radice, f["percorso"])
        assert m.indici.uno("Marco", "SELECT esito FROM arrivi")["esito"] == "archiviato"
        assert m.giro() == (0, 0)
    finally:
        m.chiudi()


def test_radice_diversa_rifiutata(radice, dati, tmp_path):
    m = server.Motore(str(radice), str(dati), quiet=0)
    m.chiudi()
    altra = tmp_path / "altra"
    altra.mkdir()
    with pytest.raises(RuntimeError):
        server.Motore(str(altra), str(dati), quiet=0)


def test_pratica_riconosciuti_archiviati(motore, radice):
    """Decisione dell'8/12: dentro una cartella arrivata intera i documenti riconosciuti si archiviano come gli
    altri; restano in Da confermare (con la loro struttura di cartelle) solo quelli che le regole non sanno sistemare."""
    metti(radice, "Marco", "scatola/2026/buste/Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 5000)
    metti(radice, "Marco", "scatola/2026/appunti.txt", contenuto="Cose da ricordare\nMisure 120 x 80\n" * 4,
          quando=ORA - 5000)
    metti(radice, "Marco", "scatola/2026/vecchi.zip", None, b"PK\x05\x06" + b"\0" * 18, quando=ORA - 5000)
    marca(radice, "Marco", "scatola", "pratica")
    assert motore.giro() == (3, 0)
    assert not os.path.exists(radice / "Marco" / "In arrivo" / "scatola")   # finita: via anche la marca
    a, d = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["esito"] == "archiviato" and a["percorso"].startswith("Marco/Archivio/Lavoro/Buste paga/2026/")
    assert d["pratica_id"] and d["ordine_pratica"] in (1, 2)
    a, d2 = doc_di(motore, "Marco", "appunti.txt")
    assert a["percorso"] == "Marco/Da confermare/scatola/2026/appunti.txt"
    assert d2["pratica_id"] == d["pratica_id"]
    a, _ = doc_di(motore, "Marco", "vecchi.zip")      # D17: anche dentro una pratica, in Altri file
    assert (a["esito"], a["percorso"]) == ("altri_file", "Marco/Altri file/scatola/2026/vecchi.zip")
    assert {d["ordine_pratica"], d2["ordine_pratica"]} == {1, 2}
    cod = motore.indici.uno("Marco", "SELECT valore FROM codici WHERE doc_id = ? AND genere = 'cartella'", (d["id"],))
    assert cod["valore"] == "scatola/2026/buste"


def test_file_vuoto_non_blocca_la_pratica(motore, radice):
    """Un file di 0 byte vecchio non deve tenere ferma tutta la sua cartella (trovato sul set vero, 8/12)."""
    metti(radice, "Marco", "cartella/Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 5000)
    metti(radice, "Marco", "cartella/vuoto.pdf", None, b"", quando=ORA - 5000)
    assert motore.giro() == (2, 0)
    a, _ = doc_di(motore, "Marco", "vuoto.pdf")
    assert a["esito"] == "da_confermare"
    a, _ = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["esito"] == "archiviato"
