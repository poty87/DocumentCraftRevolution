"""Impostazioni locali dell'archivio (D15): aree configurabili, copia nella cartella di servizio e ripristino come in
PresetCraftAppLicator, server che non parte senza configurazione. Solo nomi inventati."""

import json
import os

import pytest

import appdata
import configurazione
import nas
import server
from conftest import PERSONE, REGISTRO


@pytest.fixture
def aree_ripristinate():
    """Ogni test che cambia le aree le rimette come i test si aspettano."""
    yield
    nas.configura(PERSONE)


def test_aree_configurabili(aree_ripristinate):
    nas.configura(["Anna", "Luca", "Sara"], comune="Casa")
    assert nas.AREE == ("Casa", "Anna", "Luca", "Sara")
    assert nas.PERSONE == ("Anna", "Luca", "Sara")
    assert nas.COMUNE == "Casa"


@pytest.mark.parametrize("persone, comune", [
    ([], "Famiglia"),                    # nessuna persona
    (["Anna", "anna"], "Famiglia"),      # stesso nome
    (["Anna"], "anna"),                  # l'area comune ha il nome di una persona
    (["_DCR"], "Famiglia"),              # cartella di servizio
    (["In arrivo"], "Famiglia"),
    (["Anna/Luca"], "Famiglia"),         # carattere vietato
    ([" Anna"], "Famiglia"),
    (["impostazioni"], "Famiglia"),
])
def test_aree_non_valide(persone, comune):
    assert nas.controlla_aree(persone, comune)
    with pytest.raises(ValueError):
        nas.configura(persone, comune)


def test_nessun_nome_nel_codice():
    """Senza impostazioni non ci sono persone: il codice non ne porta di suoi."""
    assert configurazione.problema({}) is not None
    with pytest.raises(ValueError):
        configurazione.applica({})


def test_server_senza_configurazione(radice, dati, aree_ripristinate):
    nas.PERSONE, nas.AREE = (), (nas.COMUNE,)
    with pytest.raises(RuntimeError, match="configurazione guidata"):
        server.Motore(str(radice), str(dati), quiet=0)


def test_area_comune_rinominata(tmp_path, dati, aree_ripristinate):
    configurazione.applica(configurazione.nuove_impostazioni("", ["Anna", "Luca"], comune="Comune"))
    r = tmp_path / "Documenti"
    for p in ("Anna", "Luca"):
        (r / p / "In arrivo").mkdir(parents=True)
    m = server.Motore(str(r), str(dati), quiet=0)
    try:
        assert sorted(os.listdir(r / "_DCR")) == ["Anna", "Comune", "Luca"]
    finally:
        m.chiudi()


def test_registro_iniziale_solo_al_primo_avvio(radice, dati):
    iniziali = {"formato": 1, "Famiglia": {"entita": [{"nome": "Casa Lago", "genere": "casa", "indizi": {}}]}}
    m = server.Motore(str(radice), str(dati), quiet=0, iniziali=iniziali)
    try:
        assert [r[0] for r in m.indici.tutti("Famiglia", "SELECT nome FROM entita")] == ["Casa Lago"]
    finally:
        m.chiudi()
    altre = {"formato": 1, "Famiglia": {"entita": [{"nome": "Casa Monte", "genere": "casa", "indizi": {}}]}}
    m = server.Motore(str(radice), str(dati), quiet=0, iniziali=altre)
    try:   # il registro non è più vuoto: le entità iniziali non si reimportano
        assert [r[0] for r in m.indici.tutti("Famiglia", "SELECT nome FROM entita")] == ["Casa Lago"]
    finally:
        m.chiudi()


def test_copia_e_ripristino(radice):
    s = configurazione.nuove_impostazioni(str(radice), PERSONE, nas_nome="NAS-CASA", nas_cartella="Documenti",
                                          registro=REGISTRO, ia={"motore": "auto"})
    s["language"] = "it"
    s["last_update_check"] = 123
    assert configurazione.salva_copia(s)
    assert not configurazione.salva_copia(s)        # uguale: non si riscrive
    path = configurazione.percorso_copia(str(radice))
    assert path == os.path.join(str(radice), "_DCR", "impostazioni", "settings.json")
    with open(path, encoding="utf-8") as f:
        copia = json.load(f)
    assert "language" not in copia["settings"] and "last_update_check" not in copia["settings"]
    assert copia["settings"]["aree"]["persone"][0] == {"nome": "Marco", "account": "marco"}

    # PC nuovo: si sceglie la cartella _DCR (o la radice), la lettera dell'unità può essere un'altra
    trovata = configurazione.leggi_copia(os.path.join(str(radice), "_DCR"))
    assert trovata and trovata["radice"] == str(radice)
    assert configurazione.leggi_copia(str(radice))["settings"] == copia["settings"]
    nuove = configurazione.ripristina(trovata, {"language": "en"})
    assert nuove["language"] == "en" and "last_update_check" not in nuove
    assert configurazione.persone_di(nuove) == list(PERSONE)
    assert nuove["registro_iniziale"] == REGISTRO
    assert configurazione.leggi_copia(str(radice / "Marco")) is None


def test_salva_scrive_sul_pc_e_nella_cartella_di_servizio(radice, monkeypatch):
    monkeypatch.setattr(configurazione, "salva_copia_dopo", configurazione.salva_copia)
    s = configurazione.nuove_impostazioni(str(radice), PERSONE)
    configurazione.salva(s)
    assert appdata.load_settings()["aree"] == s["aree"]
    assert os.path.exists(configurazione.percorso_copia(str(radice)))


def test_riga_di_comando_con_impostazioni(radice, dati, tmp_path):
    imp = tmp_path / "impostazioni.json"
    imp.write_text(json.dumps(configurazione.nuove_impostazioni(str(radice), PERSONE, registro=REGISTRO)),
                   encoding="utf-8")
    assert server.main(["--impostazioni", str(imp), "--dati", str(dati), "--una-passata", "--ia", "spento",
                        "--silenzioso"]) == 0
    assert all(os.path.exists(radice / "_DCR" / a / "indice.json") for a in ("Famiglia", *PERSONE))
