"""Classificatore ibrido regole + IA (fase 2) e turno GPU, con un motore finto: nessun modello caricato.

Il motore finto risponde con un JSON scritto qui (quello che direbbe il modello); i test controllano cosa ne fa il
server: cosa si fida dell'IA, cosa ricontrolla sul testo, quando chiede, e cosa succede se la GPU è occupata o il
motore si ferma a metà lotto."""

import json
import os
import threading
import time

import pytest
from conftest import REGISTRO, metti

import classificatore
import classificatore_ia as CIA
import entita as E
import motore_ia
import regole
import server

ORA = time.time()

LETTERA = """ORBIS ITALIA S.R.L.
Via Leonardo da Vinci 12/A - 10126 Torino
Bologna, 14/03/2023
Egr. Sig. Marco Bianchi
OGGETTO: VOSTRA ASSUNZIONE
Con la presente Le comunichiamo la Sua assunzione a tempo indeterminato a decorrere dal 20/03/2023 con la qualifica
di impiegato, livello 4 del CCNL Commercio. Retribuzione lorda mensile come da contratto.
Distinti saluti, la Direzione del personale"""


def risposta(**kw):
    """Una risposta completa del modello (tutti i campi dello schema), con i valori dati."""
    r = {"categoria": "altro", "tipo": "Documento", "emittente": None, "emittente_breve": None, "data_documento": None,
         "scadenza": None, "periodo_da": None, "periodo_a": None, "importo": None, "numero": None, "intestatario": None,
         "riguarda_immobile": False, "indirizzo_immobile": None, "entita": None, "tema": None, "serie": None,
         "riassunto": "Riassunto di prova.", "parole_chiave": ["prova", "test"], "sicurezza": "alta"}
    r.update(kw)
    assert set(r) == set(CIA.SCHEMA["properties"])
    return r


def con_ia(radice, dati, risposte, **kw):
    """Un server con il classificatore IA e un motore finto: `risposte` è un dict nome_file -> risposta (o
    un'eccezione da sollevare)."""
    def rispondi(messaggi):
        testo = messaggi[-1]["content"]
        for nome, r in risposte.items():
            if f"Nome del file: {nome}\n" in testo:
                if isinstance(r, Exception):
                    raise r
                return r
        raise AssertionError("domanda inattesa")
    finto = motore_ia.MotoreFinto(rispondi, nome="finto-1")
    for k, v in kw.items():
        setattr(finto, k, v)
    clf = CIA.ClassificatoreIA(finto)
    return server.Motore(str(radice), str(dati), quiet=0, registro=REGISTRO, classificatore_=clf), finto


def doc_di(m, persona, nome):
    a = m.indici.uno(persona, "SELECT * FROM arrivi WHERE nome_originale = ? ORDER BY id DESC", (nome,))
    d = m.indici.uno(a["doc_area"], "SELECT * FROM documenti WHERE id = ?", (a["doc_id"],)) if a["doc_id"] else None
    return a, d


def proposta_di(m, persona, doc_id):
    p = m.indici.uno(persona, "SELECT p.* FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = p.id "
                              "WHERE pd.doc_id = ?", (doc_id,))
    return p, json.loads(p["dati"])


# ---------------------------------------------------------------- unione regole + IA

def test_accordo_con_le_regole_e_valori_controllati(radice, dati):
    """Bolletta: IA e regole d'accordo sul tipo, entità dal POD (regole). La data e l'importo dell'IA si usano solo se
    sono davvero nel testo: qui l'importo è inventato e resta quello delle regole."""
    metti(radice, "Marco", "Bolletta_Elettra_2026-01.pdf", "Bolletta_Elettra_2026-01.pdf", quando=ORA - 9000)
    m, finto = con_ia(radice, dati, {"Bolletta_Elettra_2026-01.pdf": risposta(
        categoria="bolletta_luce", tipo="Bolletta energia", emittente="Elettra Energia S.p.A.",
        emittente_breve="Elettra", data_documento="2026-01-15", importo=999.99,
        riassunto="Bolletta della luce di gennaio 2026 di Elettra Energia.", parole_chiave=["luce", "gennaio"])})
    try:
        assert m.giro() == (1, 0)
        a, d = doc_di(m, "Marco", "Bolletta_Elettra_2026-01.pdf")
        # tipo e nome dalla tabella fissa (non "Bolletta energia" dell'IA): stessa serie, stesso nome di sempre
        assert a["percorso"] == ("Famiglia/Archivio/Casa A/Bollette luce/2026/"
                                 "2026-01-15 Bolletta luce Elettra Energia - Casa A.pdf")
        assert d["classificato_da"] == "ia" and d["modello"] == "finto-1+regole-1"
        assert d["riassunto"] == "Bolletta della luce di gennaio 2026 di Elettra Energia."
        assert d["importo_cent"] != 99999          # inventato: non è nel testo
        assert json.loads(d["confidenze"])["tipo_da"] == "accordo"
        assert not finto.acceso                     # a fine giro il motore si spegne (memoria video libera)
    finally:
        m.chiudi()


def test_tipo_nuovo_archiviato_per_il_mittente(radice, dati):
    """Un tipo che le regole non conoscono (lettera di assunzione), intestato al titolare di Marco, mandato da Marco:
    archiviato nel tema Lavoro con il nome D6; l'emittente in maiuscolo diventa leggibile (nel nome del file
    senza forma societaria né "Italia", come fanno le regole)."""
    metti(radice, "Marco", "LETTERA ASSUNZIONE.txt", contenuto=LETTERA, quando=ORA - 9000)
    m, _ = con_ia(radice, dati, {"LETTERA ASSUNZIONE.txt": risposta(
        categoria="contratto_lavoro", tipo="Lettera di assunzione", emittente="ORBIS ITALIA S.R.L.",
        data_documento="2023-03-14", intestatario="Bianchi Marco")})
    try:
        m.giro()
        a, d = doc_di(m, "Marco", "LETTERA ASSUNZIONE.txt")
        assert a["percorso"] == ("Marco/Archivio/Lavoro/Contratti di lavoro/"
                                 "2023-03-14 Lettera di assunzione Orbis.txt")
        assert d["stato"] == "archiviato" and d["emittente"] == "Orbis Italia S.r.l."
    finally:
        m.chiudi()


def test_documento_di_un_altra_persona(radice, dati):
    """Stessa lettera ma intestata a una persona che non è nel registro: Da confermare, area dubbia, con il nome nella
    domanda (D3: nel dubbio privato, nel Da confermare di chi l'ha mandato)."""
    metti(radice, "Marco", "lettera.txt", contenuto=LETTERA.replace("Marco Bianchi", "Mario Rossi"), quando=ORA - 9000)
    m, _ = con_ia(radice, dati, {"lettera.txt": risposta(
        categoria="contratto_lavoro", tipo="Lettera di assunzione", emittente="Orbis Italia", intestatario="Mario Rossi",
        data_documento="2023-03-14")})
    try:
        m.giro()
        a, d = doc_di(m, "Marco", "lettera.txt")
        assert a["percorso"] == "Marco/Da confermare/lettera.txt"
        p, dati_p = proposta_di(m, "Marco", d["id"])
        assert p["genere"] == "area" and dati_p["motivo"] == "area_dubbia" and dati_p["area_proposta"] == "Marco"
        assert "Mario Rossi" in p["domanda"]
    finally:
        m.chiudi()


def test_poca_sicurezza_proposta_pronta(radice, dati):
    """Modello poco sicuro: niente archiviazione, ma la proposta ha già tipo, tema, serie e percorso; confermandola
    il documento va lì."""
    metti(radice, "Marco", "boh.txt", contenuto=LETTERA, quando=ORA - 9000)
    m, _ = con_ia(radice, dati, {"boh.txt": risposta(
        categoria="contratto_lavoro", tipo="Lettera di assunzione", emittente="Orbis Italia",
        data_documento="2023-03-14", sicurezza="bassa")})
    try:
        m.giro()
        a, d = doc_di(m, "Marco", "boh.txt")
        assert d["stato"] == "da_confermare"
        p, dati_p = proposta_di(m, "Marco", d["id"])
        assert dati_p["motivo"] == "confidenza_bassa"
        assert dati_p["campi"]["tipo"] == "Lettera di assunzione" and dati_p["campi"]["tema"] == "Lavoro"
        assert dati_p["percorso"] == ("Marco/Archivio/Lavoro/Contratti di lavoro/"
                                      "2023-03-14 Lettera di assunzione Orbis.txt")
        from conftest import richiesta
        richiesta(radice, "Marco", [{"azione": "conferma_proposta", "proposta_id": p["id"]}])
        m.giro()
        a, d = doc_di(m, "Marco", "boh.txt")
        assert d["stato"] == "archiviato" and a["percorso"] == dati_p["percorso"]
    finally:
        m.chiudi()


def test_categoria_altro_e_risposta_rotta(radice, dati):
    """'Non amministrativo' → Da confermare con la proposta dell'IA; una risposta inservibile non ferma niente:
    quel file prende la classificazione delle regole."""
    metti(radice, "Giulia", "tesi.txt", contenuto="Università eCampus. Tesi di master: l'insegnamento dell'italiano "
                                                 "agli stranieri, capitolo primo, la lingua come ponte. " * 3,
          quando=ORA - 9000)
    metti(radice, "Giulia", "altro.txt", contenuto=LETTERA, quando=ORA - 8000)
    m, _ = con_ia(radice, dati, {"tesi.txt": risposta(categoria="non_amministrativo", tipo="Tesi di master",
                                                      tema="Scuola", serie="Tesi"),
                                 "altro.txt": ValueError("JSON rotto")})
    try:
        assert m.giro() == (2, 0)
        a, d = doc_di(m, "Giulia", "tesi.txt")
        assert d["stato"] == "da_confermare" and d["tipo"] == "Tesi di master" and d["tema"] == "Scuola"
        a, d = doc_di(m, "Giulia", "altro.txt")
        assert a["esito"] in ("da_confermare", "archiviato") and d["classificato_da"] == "regole"
    finally:
        m.chiudi()


def test_controlli_sul_testo():
    assert CIA.data_nel_testo("2026-03-05", "emessa il 5/3/2026")
    assert CIA.data_nel_testo("2026-03-05", "Bologna, 05.03.26")
    assert CIA.data_nel_testo("2026-03-05", "5 marzo 2026")
    assert not CIA.data_nel_testo("2026-03-05", "emessa il 15/03/2026")
    assert CIA.data_nel_testo("2026-04-02", "", "IMG_20260402_1234.jpg")
    assert CIA.importo_nel_testo(8430, "Totale da pagare € 84,30")
    assert CIA.importo_nel_testo(124000, "Totale 1.240,00")
    assert not CIA.importo_nel_testo(8430, "Totale 184,30")
    assert CIA.pulisci_nome("AGENZIA DELLE ENTRATE") == "Agenzia delle Entrate"
    assert CIA.pulisci_nome("ASP DI BOLOGNA") == "ASP di Bologna"
    reg = E.Registro([], {"Marco": E.Entita(1, "Marco Bianchi", "persona", "Marco", "confermata", True)}, [])
    assert CIA.persona_di("BIANCHI MARCO", reg) == "Marco" and CIA.persona_di("Mario Rossi", reg) is None
    assert CIA.persona_di("Bianchl Marco", reg) == "Marco"          # nome sporcato dall'OCR
    # data di nascita: non è la data del documento
    t = "TESSERA SANITARIA nato il 04/03/1980 rilascio 29/09/2022 scadenza 29/09/2028"
    assert CIA.data_di_nascita("1980-03-04", t) and not CIA.data_di_nascita("2022-09-29", t)
    cf = classificatore.Codice("codice_fiscale", "RSSMRA80A41H501U", "RSSMRA80A41H501U", "forte", "generico")
    assert "1980-01-01" in CIA.nascite_cf([cf])                   # donna: giorno + 40
    garanzia = CIA.TIPI["garanzia"]
    assert not CIA.traccia(garanzia, "Ariston SG 50 V/2 matricola 1234") and CIA.traccia(garanzia, "Garanzia 2 anni")
    assert CIA.traccia(CIA.TIPI["patente"], "REPUBBLICA ITALIANA 4a 4b", "patente fronte.jpg")
    assert CIA.traccia(CIA.TIPI["curriculum"], "qualunque testo")    # i tipi nuovi non hanno parole proprie


def test_esempi_e_serie_nella_domanda():
    """Le correzioni dell'utente (classificato_da = utente) e le serie esistenti arrivano al modello."""
    reg = E.Registro([], {}, [], serie=[("Famiglia", "Casa A", "Bollette luce", ["Elettra Energia"])],
                     esempi=[{"tipo": "Rate condominio", "serie": "Condominio", "tema": None, "entita": "Casa A",
                              "emittente_breve": "Studio Rossi", "area": "Famiglia"}])
    doc = classificatore.DatiDocumento(testo="Studio Rossi amministrazioni, rata n. 3", nome_originale="rata.pdf",
                                       estensione="pdf", mittente="Marco")
    testo = CIA.domanda(doc, reg)[-1]["content"]
    assert "Casa A: Bollette luce" in testo and "Studio Rossi → tipo «Rate condominio», Casa A / Condominio" in testo


def test_scegli():
    assert isinstance(classificatore.scegli({"ia": False}), regole.Regole)
    assert isinstance(classificatore.scegli({"ia": {"motore": "spento"}}), regole.Regole)
    clf = classificatore.scegli({"ia": {"motore": "llama", "server": "x.exe", "modello": "m.gguf"}})
    assert isinstance(clf, CIA.ClassificatoreIA) and isinstance(clf.motore, motore_ia.MotoreLlama)


# ---------------------------------------------------------------- turno GPU e motore che si ferma

def test_gpu_occupata_i_file_aspettano(radice, dati):
    metti(radice, "Marco", "lettera.txt", contenuto=LETTERA, quando=ORA - 9000)
    m, finto = con_ia(radice, dati, {"lettera.txt": risposta(categoria="contratto_lavoro",
                                                             intestatario="Marco Bianchi")})
    occupata = [True]

    def avvia():
        if occupata[0]:
            raise motore_ia.GpuOccupata("LightCraft è aperto")
        finto.acceso = True
    finto.avvia = avvia
    try:
        assert m.giro() == (0, 1)
        assert (radice / "Marco" / "In arrivo" / "lettera.txt").exists()
        assert json.loads((radice / "_DCR" / "server.json").read_text(encoding="utf-8"))["fase"] == "gpu_occupata"
        assert m.gpu_attesa == "LightCraft è aperto"
        occupata[0] = False
        assert m.giro() == (1, 0)
        assert not (radice / "Marco" / "In arrivo" / "lettera.txt").exists()
        assert json.loads((radice / "_DCR" / "server.json").read_text(encoding="utf-8"))["fase"] == "attesa"
    finally:
        m.chiudi()


def test_motore_fermo_a_meta_lotto(radice, dati):
    """Il motore si ferma sul secondo file: il primo è archiviato, il secondo resta in In arrivo (non 'errore') e
    passa al giro dopo."""
    metti(radice, "Marco", "a.txt", contenuto=LETTERA, quando=ORA - 9000)
    metti(radice, "Marco", "b.txt", contenuto=LETTERA.replace("14/03/2023", "15/03/2023"), quando=ORA - 8000)
    buona = risposta(categoria="contratto_lavoro", tipo="Lettera di assunzione", intestatario="Marco Bianchi",
                     emittente="Orbis Italia", data_documento="2023-03-14")
    m, _ = con_ia(radice, dati, {"a.txt": buona, "b.txt": motore_ia.MotoreNonDisponibile("CUDA error")})
    try:
        assert m.giro() == (1, 1)
        assert (radice / "Marco" / "In arrivo" / "b.txt").exists()
        a, _ = doc_di(m, "Marco", "b.txt")
        assert a["esito"] == "in_coda"
        m.archivista.classificatore.motore.risposta = lambda msg: {**buona, "data_documento": "2023-03-15"}
        assert m.giro() == (1, 0)
        a, d = doc_di(m, "Marco", "b.txt")
        assert d["stato"] == "archiviato" and d["data_documento"] == "2023-03-15"
    finally:
        m.chiudi()


def test_turno_gpu():
    # un mutex col nome proprio del test: quello vero può tenerlo il server in prova sul PC
    nome = f"DCR-test-GPU-{os.getpid()}"
    libera = [20000]
    t = motore_ia.TurnoGPU(12000, controlli={"uso": lambda: 5, "libera": lambda: libera[0],
                                             "lightcraft": lambda: False}, nome=nome)
    t.prendi()
    # un altro programma (un altro thread qui) non prende il gettone finché lo teniamo
    altro = motore_ia.TurnoGPU(0, controllo_gpu=False, controlli={"lightcraft": lambda: False}, nome=nome)
    esito = []

    def prova():
        try:
            altro.prendi()
            esito.append("preso")
            altro.lascia()
        except motore_ia.GpuOccupata as e:
            esito.append(e.motivo)
    th = threading.Thread(target=prova)
    th.start()
    th.join()
    assert nome in esito[0]
    t.lascia()
    th = threading.Thread(target=prova)
    th.start()
    th.join()
    assert esito[1] == "preso"
    # memoria video insufficiente, GPU usata da altri, LightCraft aperto
    libera[0] = 3000
    with pytest.raises(motore_ia.GpuOccupata, match="memoria"):
        t.prendi()
    t2 = motore_ia.TurnoGPU(0, controlli={"uso": lambda: 90, "libera": lambda: 20000, "lightcraft": lambda: False},
                            nome=nome)
    with pytest.raises(motore_ia.GpuOccupata, match="usata"):
        t2.prendi()
    t3 = motore_ia.TurnoGPU(0, controlli={"lightcraft": lambda: True})
    with pytest.raises(motore_ia.GpuOccupata, match="LightCraft"):
        t3.prendi()


def test_solo_motori_locali():
    with pytest.raises(ValueError):
        motore_ia.MotoreLocale({"url": "https://api.example.com/v1"})
    assert motore_ia.locale("http://127.0.0.1:8888/v1") and motore_ia.locale("http://localhost:1234/v1")
    assert not motore_ia.locale("http://10.0.0.5:8080/v1")
