"""Dati dell'utente sul PC: cartella, registro, impostazioni (da PresetCraftAppLicator: lightcraft.log, watcher.load_json
e save_json, presetcraft.load_settings e save_settings, senza la parte LightCraft).

Tutto sta in %LOCALAPPDATA%\\DocumentCraftRevolution. I dati dell'archivio (indice, registri degli spostamenti) non
stanno qui ma nella cartella di servizio sul NAS: arriveranno con la fase 1.
"""

import datetime
import json
import os

from version import APP_NAME

LOCAL = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
DATA_DIR = os.path.join(LOCAL, APP_NAME)  # impostazioni, registro, copia del setup
SETTINGS = os.path.join(DATA_DIR, "settings.json")
LOG = os.path.join(DATA_DIR, "dcr.log")


ECO = False  # True = ogni riga del registro anche sulla console (riga di comando del server, prove)


def log(text):
    stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if ECO:
        try:
            print(f"{stamp} {text}", flush=True)
        except (OSError, UnicodeEncodeError):
            pass
    try:
        os.makedirs(DATA_DIR, exist_ok=True)
        with open(LOG, "a", encoding="utf-8") as f:
            f.write(f"{stamp} {text}\n")
    except OSError:
        pass  # il registro non deve mai fermare l'app


def load_json(path, default=None):
    """Legge un file JSON; tollera il BOM (i file scritti da PowerShell iniziano così)."""
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {} if default is None else default


def save_json(path, data):
    """Scrittura atomica: chi legge nello stesso momento trova il file vecchio o quello nuovo, mai mezzo."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def load_settings():
    # settings.json.bak: la versione di prima, se quella attuale non si legge (vedi save_settings)
    for path in (SETTINGS, SETTINGS + ".bak"):
        try:
            with open(path, encoding="utf-8-sig") as f:
                return json.load(f)
        except (OSError, ValueError):
            continue
    return {}


def save_settings(data):
    """Scrittura a prova di riavvio improvviso: un file temporaneo scritto davvero sul disco prende il posto di
    settings.json in un colpo solo, e la versione di prima resta in settings.json.bak (in PCA una schermata blu durante
    la scrittura diretta aveva lasciato il file rovinato)."""
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = SETTINGS + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    try:
        with open(SETTINGS, encoding="utf-8-sig") as f:
            json.load(f)  # si tiene come copia solo una versione buona
        os.replace(SETTINGS, SETTINGS + ".bak")
    except (OSError, ValueError):
        pass
    os.replace(tmp, SETTINGS)
