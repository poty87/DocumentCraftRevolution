"""Impostazioni locali dell'archivio (D15): niente nomi di persone, NAS o percorsi nel codice.

Tutto ciò che riguarda una famiglia e un PC si imposta dalla configurazione guidata (configurazione_guidata.py) e si
salva in %LOCALAPPDATA%\\DocumentCraftRevolution\\settings.json, con la stessa meccanica di PresetCraftAppLicator:
una copia nella cartella di servizio (`<radice>\\_DCR\\impostazioni\\settings.json`), che su un PC nuovo o
reinstallato la configurazione guidata ripristina ("Ho già una cartella di servizio").

Le chiavi delle impostazioni (le altre, come language o check_updates, sono quelle del kit PCA):

    "radice": "X:\\\\"                           la cartella condivisa dei documenti (con le aree e _DCR)
    "nas": {"nome": "NAS-CASA", "cartella": "Documenti"}     solo per ricordarlo (client e telefono)
    "aree": {"comune": "Famiglia",                l'area comune (si può rinominare)
             "persone": [{"nome": "Marco", "account": "marco"}, ...]}   un'area privata per persona, account NAS
    "registro_iniziale": {...}                    entità note in partenza, nel JSON di scambio (formato-indice §3.4),
                                                  importate solo se il registro dell'area comune è ancora vuoto
    "ia": {"motore": "auto", "fascia": {"da": "22:00", "a": "07:00", "oltre": 20}}   motore IA e fascia oraria
"""

import datetime
import json
import os
import threading

import appdata
import nas

COPIA_DIR = "impostazioni"
COPIA = "settings.json"
# restano di questo PC: non vanno nella copia e il ripristino non le sovrascrive (come LOCAL_ONLY in PCA)
SOLO_LOCALI = ("last_update_check", "window", "language", "check_updates")


# ---------------------------------------------------------------- aree

def persone_di(settings):
    return [p["nome"] if isinstance(p, dict) else p for p in ((settings.get("aree") or {}).get("persone") or [])]


def comune_di(settings):
    return (settings.get("aree") or {}).get("comune") or nas.COMUNE


def problema(settings):
    """Cosa manca o non va nelle impostazioni dell'archivio (testo), None se il server può partire."""
    if not persone_di(settings):
        return "aree non configurate: manca la configurazione guidata"
    return nas.controlla_aree(persone_di(settings), comune_di(settings))


def applica(settings):
    """Imposta le aree dell'archivio dalle impostazioni. ValueError se mancano o non vanno."""
    p = problema(settings)
    if p:
        raise ValueError(p)
    nas.configura(persone_di(settings), comune_di(settings))


def nuove_impostazioni(radice, persone, comune="Famiglia", nas_nome="", nas_cartella="", registro=None, ia=None):
    """Le impostazioni dell'archivio come le scrive la configurazione guidata (anche per le prove)."""
    s = {"radice": radice, "nas": {"nome": nas_nome, "cartella": nas_cartella},
         "aree": {"comune": comune, "persone": [p if isinstance(p, dict) else {"nome": p, "account": p.lower()}
                                                for p in persone]}}
    if registro:
        s["registro_iniziale"] = registro
    if ia is not None:
        s["ia"] = ia
    return s


def carica(path):
    """Impostazioni da un file JSON a parte (prove da riga di comando, `server.py --impostazioni`)."""
    return appdata.load_json(path, {})


# ---------------------------------------------------------------- copia nella cartella di servizio

def percorso_copia(radice):
    return os.path.join(radice, nas.SERVIZIO, COPIA_DIR, COPIA)


def salva_copia(settings):
    """Tiene in `_DCR\\impostazioni` una copia delle impostazioni: su un PC nuovo la configurazione guidata le trova e le
    ripristina. Scrive solo se la radice c'è e la copia è cambiata. True se ha scritto."""
    radice = settings.get("radice")
    if not radice or not persone_di(settings) or not os.path.isdir(radice):
        return False
    data = {k: v for k, v in settings.items() if k not in SOLO_LOCALI}
    path = percorso_copia(radice)
    vecchia = appdata.load_json(path, {})
    if vecchia.get("settings") == data:
        return False
    from version import VERSION
    appdata.save_json(path, {"versione": 1, "app": VERSION, "computer": os.environ.get("COMPUTERNAME", ""),
                             "salvate_il": datetime.datetime.now().isoformat(timespec="seconds"), "settings": data})
    return True


def salva_copia_dopo(settings):
    """La copia senza bloccare chi salva (il NAS può essere lento o spento: si rifà al prossimo avvio del server)."""
    snapshot = json.loads(json.dumps(settings))

    def lavoro():
        try:
            salva_copia(snapshot)
        except Exception as e:  # noqa: BLE001
            appdata.log(f"settings: copy in the service folder not saved ({e!r})")
    threading.Thread(target=lavoro, daemon=True).start()


def leggi_copia(cartella):
    """La copia trovata scegliendo la radice dell'archivio o la sua cartella `_DCR`: {"app", "computer",
    "salvate_il", "settings"} o None."""
    cartella = os.path.normpath(cartella)
    scelte = [cartella]
    if os.path.basename(cartella).lower() == nas.SERVIZIO.lower():
        scelte.append(os.path.dirname(cartella))
    for radice in scelte:
        data = appdata.load_json(percorso_copia(radice), {})
        if isinstance(data.get("settings"), dict):
            data["radice"] = radice
            return data
    return None


def ripristina(copia, attuali):
    """Le impostazioni ripristinate da una copia: quelle solo di questo PC restano, la radice è quella scelta adesso
    (la lettera dell'unità può essere cambiata)."""
    s = dict(copia["settings"])
    for k in SOLO_LOCALI:
        if k in attuali:
            s[k] = attuali[k]
    s["radice"] = copia.get("radice") or s.get("radice")
    return s


def salva(settings):
    """Salva le impostazioni sul PC e la copia nella cartella di servizio."""
    appdata.save_settings(settings)
    salva_copia_dopo(settings)
