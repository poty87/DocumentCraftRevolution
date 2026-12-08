"""Preparazione comune dei test del server.

LOCALAPPDATA punta a una cartella temporanea PRIMA di importare i moduli dell'app (appdata.py legge la variabile
all'import): i test non toccano mai i dati veri del PC. I file in fixtures/ sono inventati (set di prova DCR e due
documenti scritti apposta).
"""

import json
import os
import shutil
import sys
import tempfile
import time
import uuid

os.environ["LOCALAPPDATA"] = tempfile.mkdtemp(prefix="dcr-test-appdata-")
SRC = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "src"))
FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

import pytest  # noqa: E402

import configurazione  # noqa: E402

# le aree dei test: nomi inventati, come quelli che un utente sceglie nella configurazione guidata (D15)
PERSONE = ("Marco", "Giulia")
configurazione.applica(configurazione.nuove_impostazioni("", PERSONE))

REGISTRO = {
    "Famiglia": {"entita": [
        {"nome": "Casa A", "genere": "casa",
         "indizi": {"pod": ["IT999E00110001"], "pdr": ["99900000110001"],
                    "indirizzo": ["Via dei Tigli 12, 99001 Città Alfa (XA)"]},
         "serie_note": {"Bollette luce": ["Elettra Energia"], "Bollette gas": ["GasNord"]}},
        {"nome": "Casa B", "genere": "casa", "indizi": {}}]},
    "Marco": {"titolare": {"nome": "Marco Bianchi", "codice_fiscale": "BNCMRC80A01Z999K"}, "entita": []},
    "Giulia": {"titolare": {"nome": "Giulia Verdi", "codice_fiscale": "VRDGLI82B41Z999P"}, "entita": []},
}


@pytest.fixture
def radice(tmp_path):
    r = tmp_path / "Documenti"
    for p in PERSONE:
        for c in ("In arrivo", "Archivio", "Da confermare", "Duplicati"):
            (r / p / c).mkdir(parents=True)
    (r / "Famiglia" / "Archivio").mkdir(parents=True)
    return r


@pytest.fixture
def dati(tmp_path):
    d = tmp_path / "dati"
    d.mkdir()
    return d


@pytest.fixture
def motore(radice, dati):
    import server
    m = server.Motore(str(radice), str(dati), quiet=0, registro=REGISTRO)
    yield m
    m.chiudi()


def metti(radice, persona, nome, sorgente=None, contenuto=None, quando=None):
    """Mette un file in `<persona>/In arrivo/<nome>` (nome può contenere sottocartelle), con la data di modifica
    `quando` (l'ordine di arrivo)."""
    dest = os.path.join(radice, persona, "In arrivo", *nome.split("/"))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if sorgente:
        shutil.copyfile(os.path.join(FIXTURES, sorgente), dest)
    else:
        with open(dest, "wb") as f:
            f.write(contenuto if isinstance(contenuto, bytes) else (contenuto or "").encode("utf-8"))
    t = quando or (time.time() - 3600)
    os.utime(dest, (t, t))
    return dest


def marca(radice, persona, cartella, modo, dove=None):
    """La marca che il client scrive nella cartella trascinata prima di copiarci i file (il flag organizza/mantieni,
    formato-indice §1.6)."""
    dest = os.path.join(radice, persona, "In arrivo", cartella)
    os.makedirs(dest, exist_ok=True)
    with open(os.path.join(dest, ".dcr-cartella.json"), "w", encoding="utf-8") as f:
        json.dump({"formato": 1, "modo": modo, "dove": dove or {}, "utente": persona}, f)


def richiesta(radice, persona, azioni):
    uid = str(uuid.uuid4())
    for a in azioni:
        a.setdefault("uid", str(uuid.uuid4()))
    d = {"formato": 1, "uid": uid, "utente": persona, "dispositivo": "test", "app": "pytest",
         "creata_il": "2026-12-08T10:00:00Z", "revisioni_viste": {}, "azioni": azioni}
    cart = os.path.join(radice, "_DCR", persona, "richieste")
    os.makedirs(cart, exist_ok=True)
    ms = int(time.time() * 1000)
    with open(os.path.join(cart, f"{ms}-{uid[:8]}.json"), "w", encoding="utf-8") as f:
        json.dump(d, f)
    time.sleep(0.002)
    return uid
