"""Il flag del drag&drop per le cartelle (formato-indice §1.6): «organizza» (predefinito, le cartelle non contano) e
«mantieni» (la cartella va in Archivio così com'è, nel posto scelto); «pratica» è provato in test_server.py."""

import json
import os
import time

from conftest import marca, metti, richiesta

ORA = time.time()
SCONOSCIUTO = "Appunti vari\nCose da ricordare per i lavori in casa\nMisure della finestra 120 x 80\n" * 3


def doc_di(m, persona, nome):
    a = m.indici.uno(persona, "SELECT * FROM arrivi WHERE nome_originale = ? ORDER BY id DESC", (nome,))
    d = m.indici.uno(a["doc_area"], "SELECT * FROM documenti WHERE id = ?", (a["doc_id"],))
    return dict(a), dict(d)


def esiste(radice, rel):
    return os.path.exists(os.path.join(radice, *rel.split("/")))


def test_organizza_predefinito(motore, radice):
    """Senza marca le cartelle non contano: ogni file come se fosse arrivato da solo, niente pratica, Da confermare
    senza struttura; il percorso d'origine resta come parola cercabile e piccolo indizio."""
    metti(radice, "Marco", "scatola/2026/buste/Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 5000)
    metti(radice, "Marco", "scatola/Casa B/appunti.txt", contenuto=SCONOSCIUTO, quando=ORA - 5000)
    metti(radice, "Marco", "scatola/vecchi.zip", None, b"PK\x05\x06" + b"\0" * 18, quando=ORA - 5000)
    assert motore.giro() == (3, 0)
    a, d = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["percorso"].startswith("Marco/Archivio/Lavoro/Buste paga/2026/") and d["pratica_id"] is None
    a, d = doc_di(motore, "Marco", "appunti.txt")
    assert a["percorso"] == "Marco/Da confermare/appunti.txt" and d["pratica_id"] is None
    p = motore.indici.uno("Marco", "SELECT p.genere, p.dati FROM proposte p JOIN proposte_documenti pd ON "
                                  "pd.proposta_id = p.id WHERE pd.doc_id = ?", (d["id"],))
    assert p["genere"] == "nuova_entita" and json.loads(p["dati"])["nome"] == "Casa B"   # dal nome della cartella
    cod = motore.indici.uno("Marco", "SELECT valore FROM codici WHERE doc_id = ? AND genere = 'cartella'", (d["id"],))
    assert cod["valore"] == "scatola/Casa B"
    a = motore.indici.uno("Marco", "SELECT * FROM arrivi WHERE nome_originale = 'vecchi.zip'")
    assert (a["esito"], a["percorso"]) == ("altri_file", "Marco/Altri file/scatola/vecchi.zip")   # D17
    assert not motore.indici.tutti("Marco", "SELECT 1 FROM pratiche")
    assert not os.path.exists(radice / "Marco" / "In arrivo" / "scatola")


def test_mantieni_in_un_tema(motore, radice):
    marca(radice, "Marco", "Giappone 2026", "mantieni", {"area": "Marco", "tema": "Viaggi"})
    metti(radice, "Marco", "Giappone 2026/biglietti/volo.txt", contenuto=SCONOSCIUTO, quando=ORA - 5000)
    metti(radice, "Marco", "Giappone 2026/Cedolino_2026_11.pdf", "Cedolino_2026_11.pdf", quando=ORA - 5000)
    assert motore.giro() == (2, 0)
    base = "Marco/Archivio/Viaggi/Giappone 2026"
    a, d = doc_di(motore, "Marco", "volo.txt")
    assert a["percorso"] == f"{base}/biglietti/volo.txt" and esiste(radice, a["percorso"])
    assert (d["stato"], d["tema"]) == ("archiviato", "Viaggi")
    # anche un documento che DCR riconosce resta nella cartella, con il suo nome; la scheda lo descrive lo stesso
    a, ced = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["percorso"] == f"{base}/Cedolino_2026_11.pdf" and ced["tipo"] == "Busta paga"
    pr = motore.indici.uno("Marco", "SELECT * FROM pratiche WHERE id = ?", (ced["pratica_id"],))
    assert pr["percorso"] == base and pr["cartella_arrivo"] == "Marco/In arrivo/Giappone 2026"
    assert not os.path.exists(radice / "Marco" / "In arrivo" / "Giappone 2026")
    assert motore.indici.uno("Marco", "SELECT 1 FROM fts_testo WHERE fts_testo MATCH 'finestra'")   # cercabile

    # correggere la scheda non lo toglie dalla cartella; cambiare area porta la cartella uguale nell'altra area
    richiesta(radice, "Marco", [{"azione": "correggi_scheda", "doc_id": ced["id"],
                                "campi": {"data_documento": "2026-11-30"}},
                               {"azione": "sposta_area", "doc_id": ced["id"], "area": "Famiglia"}])
    motore.giro()
    a, ced = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["percorso"] == "Famiglia/Archivio/Viaggi/Giappone 2026/Cedolino_2026_11.pdf"
    assert esiste(radice, a["percorso"]) and ced["data_documento"] == "2026-11-30"
    pr = motore.indici.uno("Famiglia", "SELECT * FROM pratiche WHERE id = ?", (ced["pratica_id"],))
    assert pr["percorso"] == "Famiglia/Archivio/Viaggi/Giappone 2026"

    # se l'utente sceglie un altro posto, il documento esce dalla cartella e prende il nome di DCR
    richiesta(radice, "Marco", [{"azione": "riclassifica", "doc_ids": [ced["id"]], "destinazione": {"tema": "Lavoro"},
                                "serie": "Buste paga"}])
    motore.giro()
    a, _ = doc_di(motore, "Marco", "Cedolino_2026_11.pdf")
    assert a["percorso"].startswith("Famiglia/Archivio/Lavoro/Buste paga/2026/")


def test_mantieni_senza_posto_e_in_una_casa(motore, radice):
    casa_a = motore.indici.uno("Famiglia", "SELECT id FROM entita WHERE nome = 'Casa A'")["id"]
    marca(radice, "Marco", "Ricordi scuola", "mantieni")
    metti(radice, "Marco", "Ricordi scuola/pagella.txt", contenuto=SCONOSCIUTO, quando=ORA - 5000)
    marca(radice, "Marco", "Lavori bagno", "mantieni", {"area": "Famiglia", "entita_id": casa_a})
    metti(radice, "Marco", "Lavori bagno/foto/piastrelle.txt", contenuto=SCONOSCIUTO + "piastrelle", quando=ORA - 5000)
    assert motore.giro() == (2, 0)
    a, d = doc_di(motore, "Marco", "pagella.txt")
    assert a["percorso"] == "Marco/Archivio/Ricordi scuola/pagella.txt" and d["tema"] == "Ricordi scuola"
    a, d = doc_di(motore, "Marco", "piastrelle.txt")
    assert a["percorso"] == "Famiglia/Archivio/Casa A/Lavori bagno/foto/piastrelle.txt"
    assert (d["area"], d["entita"]) == ("Famiglia", "Casa A") and esiste(radice, a["percorso"])
