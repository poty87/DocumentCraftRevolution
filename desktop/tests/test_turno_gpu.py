"""Convivenza con PCA sulla scheda video (fase 3, R8): fasce orarie, turno GPU condiviso e richiesta del turno.

Nessuna GPU e nessun modello: i controlli (uso, memoria, LightCraft, orologio) sono funzioni finte; il mutex e l'evento
della richiesta sono veri ma con un nome proprio del test (quelli veri può tenerli un server o PCA al lavoro sul PC).
Il mutex di Windows appartiene al thread che lo prende: ogni "programma" qui ha il suo thread (Programma)."""

import datetime
import json
import os
import queue
import threading
import time

import pytest
from conftest import metti
from test_classificatore_ia import LETTERA, ORA, con_ia, risposta

import motore_ia


class Programma:
    """Un altro programma che usa il turno GPU: un thread suo, che fa le chiamate e torna risultato o eccezione."""

    def __init__(self):
        self.q = queue.Queue()
        self.th = threading.Thread(target=self._giro, daemon=True)
        self.th.start()

    def _giro(self):
        while True:
            f, risposta_ = self.q.get()
            if f is None:
                return
            try:
                risposta_.put((True, f()))
            except Exception as e:  # noqa: BLE001
                risposta_.put((False, e))

    def fa(self, f):
        r = queue.Queue()
        self.q.put((f, r))
        ok, v = r.get(timeout=10)
        if not ok:
            raise v
        return v

    def fine(self):
        self.q.put((None, None))
        self.th.join(5)


class Orologio:
    def __init__(self):
        self.t = 1_000_000.0

    def __call__(self):
        return self.t


def turno(nome, orologio, **kw):
    controlli = {"uso": lambda: 5, "libera": lambda: 20000, "lightcraft": lambda: False, "ora": orologio}
    controlli.update(kw.pop("controlli", {}))
    return motore_ia.TurnoGPU(0, controlli=controlli, nome=nome, turno_minimo=300, pausa_ceduta=120, **kw)


def nome_test():
    return f"DCR-test-turno-{os.getpid()}-{time.time_ns()}"


# ---------------------------------------------------------------- fasce orarie

def test_in_fascia():
    notte = {"da": "22:00", "a": "07:00", "oltre": 20}
    giorno = {"da": "09:00", "a": "18:30", "oltre": 0}
    d = datetime.datetime(2026, 12, 8)
    assert motore_ia.in_fascia(None) and motore_ia.in_fascia({})
    assert motore_ia.in_fascia(notte, d.replace(hour=23))
    assert motore_ia.in_fascia(notte, d.replace(hour=3))
    assert motore_ia.in_fascia(notte, d.replace(hour=22, minute=0))
    assert not motore_ia.in_fascia(notte, d.replace(hour=7, minute=0))      # "a" escluso
    assert not motore_ia.in_fascia(notte, d.replace(hour=12))
    assert motore_ia.in_fascia(giorno, d.replace(hour=18, minute=29))
    assert not motore_ia.in_fascia(giorno, d.replace(hour=18, minute=30))
    assert not motore_ia.in_fascia(giorno, d.replace(hour=8, minute=59))


def test_leggi_fascia():
    assert motore_ia.leggi_fascia({}) is None
    assert motore_ia.leggi_fascia(False) is None
    assert motore_ia.leggi_fascia({"fascia": None}) is None
    assert motore_ia.leggi_fascia({"fascia": {"da": "22:00", "a": "07:00"}}) == \
        {"da": "22:00", "a": "07:00", "oltre": motore_ia.GRANDE}
    # lo stesso formato delle impostazioni di PCA
    assert motore_ia.leggi_fascia({"fascia": {"enabled": True, "from": "21:30", "to": "06:00"}}) == \
        {"da": "21:30", "a": "06:00", "oltre": motore_ia.GRANDE}
    assert motore_ia.leggi_fascia({"fascia": {"enabled": False, "from": "21:30", "to": "06:00"}}) is None
    assert motore_ia.leggi_fascia({"fascia": {"attiva": False, "da": "22:00", "a": "07:00"}}) is None
    assert motore_ia.leggi_fascia({"fascia": {"da": "22:00", "a": "07:00", "oltre": 0}})["oltre"] == 0
    assert motore_ia.leggi_fascia({"fascia": {"da": "25:00", "a": "07:00"}}) is None   # ora sbagliata: ignorata
    f = {"da": "22:00", "a": "07:00", "oltre": 20}
    assert not motore_ia.lavoro_grande(None, 500)
    assert not motore_ia.lavoro_grande(f, 20) and motore_ia.lavoro_grande(f, 21)
    assert motore_ia.lavoro_grande({**f, "oltre": 0}, 1)


# ---------------------------------------------------------------- turno e richiesta

def test_richiesta_e_cessione_del_turno():
    """DCR ha il turno; PCA (un altro thread) lo chiede: DCR cede solo dopo il turno minimo, poi per PAUSA_CEDUTA non
    lo riprende; PCA lo prende, la richiesta sparisce; DCR a sua volta lo chiede e PCA lo vede."""
    nome = nome_test()
    ora = Orologio()
    dcr, pca = turno(nome, ora), turno(nome, ora)
    p_dcr, p_pca = Programma(), Programma()
    try:
        p_dcr.fa(dcr.prendi)
        assert not pca.richiesta.altri()                 # nessuno chiede
        with pytest.raises(motore_ia.GpuOccupata, match="turno GPU"):
            p_pca.fa(pca.prendi)                         # gettone di DCR: PCA lascia aperta la richiesta
        assert pca.attese == 1 and pca.richiesta.h is not None
        assert dcr.richiesta.altri()                     # DCR la vede
        ora.t += 100
        p_dcr.fa(dcr.controlla)                          # turno minimo non finito: DCR continua
        ora.t += 250
        with pytest.raises(motore_ia.GpuOccupata, match="cedo"):
            p_dcr.fa(dcr.controlla)
        p_dcr.fa(dcr.lascia)
        assert dcr.tenuto == pytest.approx(350)
        with pytest.raises(motore_ia.GpuOccupata, match="ceduto"):
            p_dcr.fa(dcr.prendi)                         # appena ceduto: non lo riprende subito
        p_pca.fa(pca.prendi)                             # PCA lo prende e chiude la sua richiesta
        assert pca.richiesta.h is None and not dcr.richiesta.altri()
        ora.t += 130                                     # pausa finita: DCR lo chiede di nuovo
        with pytest.raises(motore_ia.GpuOccupata, match="turno GPU"):
            p_dcr.fa(dcr.prendi)
        assert pca.richiesta.altri()
        p_dcr.fa(dcr.lascia)                             # DCR non ha più niente da fare: la richiesta sparisce
        assert not pca.richiesta.altri()
        p_pca.fa(pca.lascia)
        p_dcr.fa(dcr.prendi)
        p_dcr.fa(dcr.lascia)
    finally:
        p_dcr.fine()
        p_pca.fine()


def test_richiesta_sparisce_se_chi_aspetta_muore():
    """La richiesta vive solo finché chi aspetta tiene aperto l'evento (un programma che muore la chiude)."""
    nome = nome_test()
    r1, r2 = motore_ia.Richiesta(nome), motore_ia.Richiesta(nome)
    assert not r2.altri()
    r1.apri()
    assert r2.altri() and not r1.altri()                 # chi la tiene aperta non la conta per sé
    r1.chiudi()
    assert not r2.altri()


def test_controlli_durante_il_lavoro():
    """Fra un file e l'altro: LightCraft, memoria quasi piena, GPU usata da altri (ogni CONTROLLO_GPU secondi)."""
    nome = nome_test()
    ora = Orologio()
    uso, libera, lc = [5], [20000], [False]
    t = turno(nome, ora, controlli={"uso": lambda: uso[0], "libera": lambda: libera[0], "lightcraft": lambda: lc[0]})
    p = Programma()
    try:
        p.fa(t.prendi)
        uso[0] = 90
        ora.t += motore_ia.CONTROLLO_SPAZIO
        p.fa(t.controlla)                                # l'uso si misura solo ogni CONTROLLO_GPU secondi
        ora.t += 1
        p.fa(t.controlla)                                # entro CONTROLLO_SPAZIO: nessun controllo
        ora.t = t.preso + motore_ia.CONTROLLO_GPU
        with pytest.raises(motore_ia.GpuOccupata, match="90%"):
            p.fa(t.controlla)
        uso[0] = 5
        ora.t += motore_ia.CONTROLLO_SPAZIO
        libera[0] = 500
        with pytest.raises(motore_ia.GpuOccupata, match="memoria"):
            p.fa(t.controlla)
        libera[0] = 20000
        lc[0] = True
        ora.t += motore_ia.CONTROLLO_SPAZIO
        with pytest.raises(motore_ia.GpuOccupata, match="LightCraft"):
            p.fa(t.controlla)
        p.fa(t.lascia)
        # senza controllo dell'uso (gpu_check spento) un altro programma al 90% non ferma il lavoro
        lc[0] = False
        uso[0] = 90
        t2 = turno(nome, ora, controllo_gpu=False, controlli={"uso": lambda: uso[0]})
        p.fa(t2.prendi)
        ora.t += motore_ia.CONTROLLO_GPU + 1
        p.fa(t2.controlla)
        p.fa(t2.lascia)
    finally:
        p.fine()


# ---------------------------------------------------------------- il server

def fascia_adesso(dentro, oltre=0):
    n = datetime.datetime.now()
    if dentro:
        da, a = n - datetime.timedelta(hours=1), n + datetime.timedelta(hours=1)
    else:
        da, a = n + datetime.timedelta(hours=1), n + datetime.timedelta(hours=2)
    return {"da": da.strftime("%H:%M"), "a": a.strftime("%H:%M"), "oltre": oltre}


def fase(radice):
    return json.loads((radice / "_DCR" / "server.json").read_text(encoding="utf-8"))["fase"]


def test_fuori_fascia_i_file_aspettano(radice, dati):
    metti(radice, "Marco", "a.txt", contenuto=LETTERA, quando=ORA - 9000)
    metti(radice, "Marco", "b.txt", contenuto=LETTERA.replace("14/03/2023", "15/03/2023"), quando=ORA - 8000)
    buona = risposta(categoria="contratto_lavoro", tipo="Lettera di assunzione", intestatario="Marco Bianchi",
                     emittente="Orbis Italia")
    m, finto = con_ia(radice, dati, {"a.txt": buona, "b.txt": buona})
    try:
        # due file, "grande" oltre 1: fuori fascia aspettano, il motore non si accende
        m.fascia = fascia_adesso(dentro=False, oltre=1)
        assert m.giro() == (0, 2)
        assert fase(radice) == "fuori_fascia" and m.fase_attesa == "fuori_fascia"
        assert not finto.acceso and not finto.domande
        assert (radice / "Marco" / "In arrivo" / "a.txt").exists()
        # lavoro piccolo (oltre 5): si fa anche fuori fascia
        m.fascia = fascia_adesso(dentro=False, oltre=5)
        assert m.giro() == (2, 0)
        assert fase(radice) == "attesa" and m.gpu_attesa is None
    finally:
        m.chiudi()


def test_fascia_finisce_a_meta_lotto(radice, dati):
    """Un lavoro grande cominciato in fascia si ferma quando la fascia finisce: i file restanti aspettano."""
    for i in range(3):
        metti(radice, "Marco", f"f{i}.txt", contenuto=LETTERA.replace("14/03/2023", f"1{i}/03/2023"),
              quando=ORA - 9000 + i)
    buona = risposta(categoria="contratto_lavoro", tipo="Lettera di assunzione", intestatario="Marco Bianchi",
                     emittente="Orbis Italia")
    m, finto = con_ia(radice, dati, {f"f{i}.txt": buona for i in range(3)})
    dentro, fuori = fascia_adesso(True, oltre=1), fascia_adesso(False, oltre=1)
    m.fascia = dentro
    vera = finto.chiedi

    def chiedi(messaggi, schema=None, max_token=900):
        m.fascia = fuori                      # durante il primo file la fascia finisce
        return vera(messaggi, schema, max_token)
    finto.chiedi = chiedi
    try:
        assert m.giro() == (1, 2)
        assert fase(radice) == "fuori_fascia"
        assert not finto.acceso                # motore spento e turno lasciato
        m.fascia = dentro
        assert m.giro() == (2, 0)
    finally:
        m.chiudi()


def test_server_cede_il_turno_a_meta_lotto(radice, dati):
    """Il turno vero (mutex del test) dentro il giro: dopo il turno minimo, se PCA chiede, DCR si ferma fra un file
    e l'altro, lascia il gettone e scrive gpu_occupata; il file non fatto aspetta e passa al giro dopo."""
    for i in range(3):
        metti(radice, "Marco", f"f{i}.txt", contenuto=LETTERA.replace("14/03/2023", f"1{i}/03/2023"),
              quando=ORA - 9000 + i)
    buona = risposta(categoria="contratto_lavoro", tipo="Lettera di assunzione", intestatario="Marco Bianchi",
                     emittente="Orbis Italia")
    m, finto = con_ia(radice, dati, {f"f{i}.txt": buona for i in range(3)})
    nome = nome_test()
    ora = Orologio()
    finto.turno = turno(nome, ora)
    avvia_finto = finto.avvia

    def avvia():
        finto.turno.prendi()
        avvia_finto()

    def chiudi():
        finto.acceso = False
        finto.turno.lascia()
    finto.avvia, finto.chiudi = avvia, chiudi
    vera = finto.chiedi
    pca, altro = Programma(), turno(nome, ora)

    def chiedi(messaggi, schema=None, max_token=900):
        ora.t += 200                          # ogni file "dura" 200 s
        if len(finto.domande) == 0:
            with pytest.raises(motore_ia.GpuOccupata):
                pca.fa(altro.prendi)          # PCA chiede il turno mentre DCR lavora il primo file
        return vera(messaggi, schema, max_token)
    finto.chiedi = chiedi
    try:
        # primo file: turno a 200 s (< 300) → si continua; secondo: 400 s e PCA chiede → si cede prima del terzo
        assert m.giro() == (2, 1)
        assert fase(radice) == "gpu_occupata" and "cedo" in m.gpu_attesa
        assert finto.turno.mutex is None and not finto.acceso
        pca.fa(altro.prendi)                  # ora PCA ha il gettone
        assert m.giro() == (0, 1)             # appena ceduto: DCR aspetta
        ora.t += 200
        assert m.giro() == (0, 1)             # gettone di PCA: DCR aspetta e lascia la sua richiesta
        assert altro.richiesta.altri()
        pca.fa(altro.lascia)
        assert m.giro() == (1, 0)
        assert fase(radice) == "attesa" and finto.turno.mutex is None
    finally:
        pca.fa(altro.lascia)
        pca.fine()
        m.chiudi()
