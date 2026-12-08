"""Le correzioni che insegnano e le categorie nuove (imparate.py, richieste «correggi_scheda», «conferma_proposta»,
«riclassifica»): i documenti nuovi dello stesso emittente e tipo seguono la scelta dell'utente, quelli già in
Da confermare ricevono una proposta pronta, una riclassificazione si annulla tutta insieme."""

import json
import os
import time

from conftest import metti, richiesta

import entita as E
import imparate
from classificatore import Codice, Scheda

ORA = time.time()


def fattura(numero, giorno, chi="Marco Bianchi"):
    return (f"Studio Fisio Demo\nFattura n. {numero} del {giorno:02d}/03/2026\nSpett.le {chi}\n"
            f"Prestazione: seduta di fisioterapia\nTotale da pagare € 50,00\n")


def doc_di(m, persona, nome):
    a = m.indici.uno(persona, "SELECT * FROM arrivi WHERE nome_originale = ? ORDER BY id DESC", (nome,))
    for area in ("Famiglia", "Marco", "Giulia"):
        d = m.indici.uno(area, "SELECT * FROM documenti WHERE id = ?", (a["doc_id"],))
        if d:
            f = m.indici.uno(area, "SELECT percorso FROM file WHERE doc_id = ? AND ruolo = 'principale'", (d["id"],))
            return dict(d), f["percorso"]
    raise AssertionError(nome)


def esiste(radice, rel):
    return os.path.exists(os.path.join(radice, *rel.split("/")))


def esito(m, persona, uid):
    r = m.indici.uno(persona, "SELECT stato, esiti FROM richieste WHERE uid = ?", (uid,))
    return r["stato"], json.loads(r["esiti"])


def proposte_di(m, persona, doc_id):
    return [dict(p, dati=json.loads(p["dati"])) for p in m.indici.tutti(
        persona, "SELECT p.* FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = p.id WHERE pd.doc_id = ? "
                 "AND p.stato = 'in_attesa'", (doc_id,))]


def test_la_correzione_insegna(motore, radice):
    metti(radice, "Marco", "fattura 101.txt", contenuto=fattura(101, 10), quando=ORA - 900)
    metti(radice, "Marco", "fattura 102.txt", contenuto=fattura(102, 17), quando=ORA - 800)
    motore.giro()
    f1, _ = doc_di(motore, "Marco", "fattura 101.txt")
    f2, p2 = doc_di(motore, "Marco", "fattura 102.txt")
    assert f1["stato"] == f2["stato"] == "da_confermare" and f1["emittente_breve"] == "Studio Fisio Demo"

    u = richiesta(radice, "Marco", [{"azione": "correggi_scheda", "doc_id": f1["id"], "campi": {
        "tipo": "Fattura fisioterapia", "tema": "Salute", "serie": "Fisioterapia"}}])
    motore.giro()
    stato, esiti = esito(motore, "Marco", u)
    assert stato == "applicata" and "1 documenti simili" in esiti[0]["messaggio"]
    f1, p1 = doc_di(motore, "Marco", "fattura 101.txt")
    assert p1 == "Marco/Archivio/Salute/Fisioterapia/2026-03-10 Fattura fisioterapia Studio Fisio Demo.txt"
    assert f1["classificato_da"] == "utente" and esiste(radice, p1)

    # attesa propone: il secondo non si sposta da solo, ha una proposta pronta (e solo quella)
    f2, p2_dopo = doc_di(motore, "Marco", "fattura 102.txt")
    assert f2["stato"] == "da_confermare" and p2_dopo == p2
    prop = proposte_di(motore, "Marco", f2["id"])
    assert len(prop) == 1 and prop[0]["genere"] == "classificazione"
    assert prop[0]["dati"]["simile_a"] == f1["id"] and prop[0]["dati"]["campi"]["tema"] == "Salute"
    assert prop[0]["dati"]["percorso"].startswith("Marco/Archivio/Salute/Fisioterapia/2026-03-17 Fattura fisioterapia")
    assert "Come gli altri documenti di Studio Fisio Demo" in prop[0]["domanda"]

    u = richiesta(radice, "Marco", [{"azione": "conferma_proposta", "proposta_id": prop[0]["id"], "modifiche": {}}])
    motore.giro()
    assert esito(motore, "Marco", u)[0] == "applicata"
    f2, p2 = doc_di(motore, "Marco", "fattura 102.txt")
    assert f2["stato"] == "archiviato" and p2 == prop[0]["dati"]["percorso"] and esiste(radice, p2)
    assert f2["classificato_da"] == "utente"

    # nuovi da soli: la fattura dopo va nella stessa serie senza domande
    metti(radice, "Marco", "fattura 103.txt", contenuto=fattura(103, 24), quando=ORA - 700)
    motore.giro()
    f3, p3 = doc_di(motore, "Marco", "fattura 103.txt")
    assert f3["stato"] == "archiviato" and p3.startswith("Marco/Archivio/Salute/Fisioterapia/2026-03-24 Fattura fisio")
    assert f3["classificato_da"] == "regole" and json.loads(f3["confidenze"])["regola_utente"] in (f1["id"], f2["id"])

    # ma non un documento che parla di un'altra persona della famiglia: resta la domanda
    metti(radice, "Marco", "fattura 104.txt", contenuto=fattura(104, 25, "Giulia Verdi"), quando=ORA - 600)
    motore.giro()
    f4, p4 = doc_di(motore, "Marco", "fattura 104.txt")
    assert f4["stato"] == "da_confermare" and p4 == "Marco/Da confermare/fattura 104.txt"


def test_riclassifica_e_annulla_il_gruppo(motore, radice):
    metti(radice, "Marco", "fattura 101.txt", contenuto=fattura(101, 10), quando=ORA - 900)
    metti(radice, "Marco", "fattura 102.txt", contenuto=fattura(102, 17), quando=ORA - 800)
    motore.giro()
    f1, _ = doc_di(motore, "Marco", "fattura 101.txt")
    f2, p2_prima = doc_di(motore, "Marco", "fattura 102.txt")
    richiesta(radice, "Marco", [{"azione": "correggi_scheda", "doc_id": f1["id"],
                                "campi": {"tema": "Spese", "serie": "Fatture"}}])
    motore.giro()
    f1, p1_prima = doc_di(motore, "Marco", "fattura 101.txt")
    assert p1_prima.startswith("Marco/Archivio/Spese/Fatture/")

    # serve una destinazione; un documento di un'altra area non si trova
    u = richiesta(radice, "Marco", [{"azione": "riclassifica", "doc_ids": [f1["id"]], "serie": "X"}])
    u2 = richiesta(radice, "Giulia", [{"azione": "riclassifica", "doc_ids": [f2["id"]],
                                      "destinazione": {"tema": "Salute"}}])
    motore.giro()
    assert esito(motore, "Marco", u)[0] == "rifiutata" and esito(motore, "Giulia", u2)[0] == "rifiutata"

    # scelgo i documenti (uno archiviato, uno in attesa) e dico dove vanno: categoria nuova Salute / Fisioterapia
    u = richiesta(radice, "Marco", [{"azione": "riclassifica", "doc_ids": [f1["id"], f2["id"]],
                                    "destinazione": {"tema": "Salute"}, "serie": "Fisioterapia",
                                    "tipo": "Fattura fisioterapia"}])
    motore.giro()
    stato, esiti = esito(motore, "Marco", u)
    assert stato == "applicata" and esiti[0]["messaggio"].startswith("2 documenti spostati")
    for nome in ("fattura 101.txt", "fattura 102.txt"):
        d, p = doc_di(motore, "Marco", nome)
        assert d["stato"] == "archiviato" and d["classificato_da"] == "utente" and d["serie"] == "Fisioterapia"
        assert p.startswith("Marco/Archivio/Salute/Fisioterapia/") and esiste(radice, p)
    assert not esiste(radice, p1_prima)
    serie = motore.indici.uno("Marco", "SELECT * FROM serie WHERE tema = 'Salute' AND nome = 'Fisioterapia'")
    assert serie and "Studio Fisio Demo" in json.loads(serie["fornitori"])
    assert not proposte_di(motore, "Marco", f2["id"])

    # i documenti che arriveranno seguono la categoria nuova (l'ultima scelta, non la correzione di prima)
    metti(radice, "Marco", "fattura 103.txt", contenuto=fattura(103, 24), quando=ORA - 700)
    motore.giro()
    _d, p3 = doc_di(motore, "Marco", "fattura 103.txt")
    assert p3.startswith("Marco/Archivio/Salute/Fisioterapia/")

    # annullare una delle operazioni annulla tutto il gruppo
    op = motore.indici.uno("Marco", "SELECT id FROM operazioni WHERE doc_id = ? AND richiesta_uid = ?", (f2["id"], u))
    u = richiesta(radice, "Marco", [{"azione": "annulla_operazione", "operazione_id": op["id"]}])
    motore.giro()
    stato, esiti = esito(motore, "Marco", u)
    assert stato == "applicata" and esiti[0]["messaggio"] == "2 documenti tornati com'erano"
    f1, p1 = doc_di(motore, "Marco", "fattura 101.txt")
    assert p1 == p1_prima and f1["tema"] == "Spese" and esiste(radice, p1)
    f2, p2 = doc_di(motore, "Marco", "fattura 102.txt")
    assert f2["stato"] == "da_confermare" and p2 == p2_prima and esiste(radice, p2)


def registro_con_casa(tipo_prima="Bolletta luce"):
    casa = E.Entita(7, "Casa A", "casa", "Famiglia", "confermata", False,
                    [("pod", "IT999E00110001", "IT999E00110001", "forte", "confermato")])
    esempio = {"id": 1, "tipo": "Bolletta luce", "serie": "Bollette luce", "tema": None, "entita": "Casa A",
               "entita_id": 7, "emittente_breve": "Elettra Energia", "area": "Famiglia",
               "aggiornato_il": "2026-12-08T10:00:00Z", "tipo_prima": tipo_prima, "emittente_prima": None}
    return E.Registro([casa], {}, [], [], [esempio])


def scheda(*pod, tipo="Bolletta luce"):
    s = Scheda(tipo=tipo, emittente_breve="Elettra Energia", motivo="entita_incerta", area="Famiglia")
    s.codici = [Codice("pod", p, p, "forte") for p in pod]
    return s


def test_gli_indizi_forti_battono_la_regola():
    reg = registro_con_casa()
    s = scheda()                                      # nessun POD: vale la regola
    assert imparate.applica(s, reg, "Marco") and (s.esito, s.entita) == ("archivia", "Casa A")
    s = scheda("IT999E00110001")                      # il POD della casa: vale la regola
    assert imparate.applica(s, reg, "Marco") and s.entita_id == 7
    s = scheda("IT999E00990099")                      # un POD che la casa non ha: si chiede
    assert imparate.applica(s, reg, "Marco") is None and s.esito == "da_confermare"
    s = scheda(tipo="Contratto luce")                 # stesso emittente, tipo diverso: niente regola
    assert imparate.applica(s, reg, "Marco") is None
    s = scheda(tipo="Bolletta")                       # stessa prima parola: è lo stesso tipo scritto più corto
    assert imparate.applica(s, reg, "Marco") and s.tipo == "Bolletta luce"
    s = scheda()
    s.persone = ["Giulia"]                             # parla di un'altra persona: si chiede
    assert imparate.applica(s, reg, "Marco") is None


def test_tipi_e_chiavi():
    assert imparate.tipi_compatibili("Fattura", "Fattura fisioterapia")
    assert not imparate.tipi_compatibili("Ricevuta", "Fattura")
    assert imparate.chiave("Ab") == "" and imparate.chiave("Studio Fisio Demo") == "studio fisio demo"
