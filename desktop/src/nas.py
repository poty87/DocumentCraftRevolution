"""Operazioni sui file della cartella condivisa dei documenti sul NAS (la radice scelta nella configurazione guidata):
percorsi relativi, impronte, nomi liberi, spostamenti, cestino, scritture atomiche. Nessuna logica di DCR qui: solo file.

Percorsi "relativi" come nel contratto (docs/formato-indice.md §0): relativi alla radice, separatore '/', senza '/'
iniziale. Le funzioni che toccano il disco vogliono il percorso assoluto (`assoluto(radice, rel)`).
"""

import ctypes
import hashlib
import json
import os
import re
import shutil
import time
from ctypes import wintypes

# Le aree dell'archivio vengono dalle impostazioni locali (configurazione.py, impostate dalla configurazione guidata):
# l'area comune (predefinita "Famiglia") e un'area privata per ogni persona. Nessun nome di persona nel codice.
COMUNE = "Famiglia"
PERSONE = ()
AREE = (COMUNE,)
IN_ARRIVO, ARCHIVIO, DA_CONFERMARE, DUPLICATI = "In arrivo", "Archivio", "Da confermare", "Duplicati"
# fuori dall'indice (T7): i file che DCR non sa gestire (D17) e quelli con codici, chiavi e password
ALTRI_FILE, RISERVATI_DIR = "Altri file", "Riservati"
# nella cartella trascinata in In arrivo: come la vuole l'utente (organizza / mantieni / pratica, formato-indice §1.6)
MARCA_CARTELLA = ".dcr-cartella.json"
SERVIZIO = "_DCR"
CESTINO = "#recycle"   # cestino del NAS Synology sulla cartella condivisa (D11: attivo su Documenti)
# cartelle di servizio dei NAS (Synology, QNAP) e di Windows: mai guardarci dentro (da PresetCraftAppLicator)
SKIP_DIRS = {"#recycle", "@eadir", "#snapshot", ".synologyworkingdirectory", "$recycle.bin",
             "@recycle", ".@__thumb", "@recently-snapshot", ".streams"}
VIETATI = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


RISERVATI = {IN_ARRIVO.lower(), ARCHIVIO.lower(), DA_CONFERMARE.lower(), DUPLICATI.lower(), SERVIZIO.lower(),
             ALTRI_FILE.lower(), RISERVATI_DIR.lower(),
             "impostazioni", "server"} | SKIP_DIRS


def controlla_aree(persone, comune=COMUNE):
    """Il problema (testo) se i nomi delle aree non vanno bene come cartelle dell'archivio, altrimenti None."""
    nomi = [comune, *persone]
    if not persone:
        return "serve almeno una persona"
    for n in nomi:
        if not isinstance(n, str) or not n.strip() or n != n.strip() or VIETATI.search(n) or n.endswith("."):
            return f"nome non valido per una cartella: {n!r}"
        if n.lower() in RISERVATI or n.startswith(("_", "#", "@", ".")):
            return f"nome riservato: {n!r}"
    if len({n.lower() for n in nomi}) != len(nomi):
        return "due aree con lo stesso nome"
    return None


def configura(persone, comune=COMUNE):
    """Imposta le aree dell'archivio: l'area comune e una privata per ogni persona (dalle impostazioni locali)."""
    persone = tuple(persone)
    problema = controlla_aree(persone, comune)
    if problema:
        raise ValueError(problema)
    global COMUNE, PERSONE, AREE
    COMUNE, PERSONE, AREE = comune, persone, (comune, *persone)


def relativo(radice, path):
    return os.path.relpath(path, radice).replace("\\", "/")


def assoluto(radice, rel):
    return os.path.join(radice, *rel.split("/"))


def pulisci_nome(nome):
    """Nome di file valido per Windows (D6): caratteri vietati tolti, spazi doppi ridotti, niente punto o spazio
    in fondo."""
    nome = VIETATI.sub("", nome)
    nome = re.sub(r"\s+", " ", nome).strip()
    return nome.rstrip(". ") or "documento"


def nome_libero(cartella, nome, occupati=()):
    """`nome` se nella cartella non c'è, altrimenti `nome (2)`, `nome (3)`… (D6). `occupati`: altri nomi (minuscoli)
    da considerare presi (per esempio quelli già nell'indice, o di file che stanno per arrivare)."""
    base, ext = os.path.splitext(nome)
    n = 1
    while True:
        prova = nome if n == 1 else f"{base} ({n}){ext}"
        if prova.lower() not in occupati and not os.path.exists(os.path.join(cartella, prova)):
            return prova
        n += 1


# ---------------------------------------------------------------- lettura condivisa e impronta

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = ctypes.c_void_p
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, ctypes.c_void_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]
GENERIC_READ = 0x80000000
FILE_SHARE_READ, FILE_SHARE_WRITE, FILE_SHARE_DELETE = 1, 2, 4
OPEN_EXISTING = 3
INVALID_HANDLE = ctypes.c_void_p(-1).value


def in_uso(path):
    """True se un altro programma ha il file aperto in scrittura (trasferimento in corso: Esplora risorse, app di
    sincronizzazione). Si apre in lettura negando agli altri la scrittura: se qualcuno sta scrivendo, Windows (anche
    attraverso SMB) rifiuta."""
    h = _k32.CreateFileW(path, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE, None, OPEN_EXISTING, 0, None)
    if not h or h == INVALID_HANDLE:
        return ctypes.get_last_error() in (32, 33)   # ERROR_SHARING_VIOLATION, ERROR_LOCK_VIOLATION
    _k32.CloseHandle(h)
    return False


def sha256(path, blocco=1024 * 1024):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(blocco)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


# ---------------------------------------------------------------- spostamenti

def sposta(da, a):
    """Sposta un file creando le cartelle che mancano. Sulla stessa cartella condivisa è una rinomina (atomica); fra
    dischi diversi copia, controlla l'impronta e solo dopo cancella l'originale. Non sovrascrive mai: se `a` esiste
    solleva FileExistsError."""
    os.makedirs(os.path.dirname(a), exist_ok=True)
    if os.path.exists(a):
        raise FileExistsError(a)
    try:
        os.rename(da, a)
        return
    except OSError as e:
        if getattr(e, "winerror", None) != 17:   # ERROR_NOT_SAME_DEVICE: si copia
            raise
    shutil.copy2(da, a)
    if sha256(da) != sha256(a):
        os.remove(a)
        raise OSError(f"copia non uguale all'originale: {da} -> {a}")
    os.remove(da)


def togli_cartelle_vuote(cartella, fino_a):
    """Dopo uno spostamento: toglie le cartelle rimaste vuote risalendo fino a `fino_a` (esclusa)."""
    cartella, fino_a = os.path.normpath(cartella), os.path.normpath(fino_a)
    while os.path.normcase(cartella) != os.path.normcase(fino_a) and \
            os.path.normcase(cartella).startswith(os.path.normcase(fino_a) + os.sep):
        try:
            if os.listdir(cartella) == [MARCA_CARTELLA]:
                os.remove(os.path.join(cartella, MARCA_CARTELLA))   # la cartella trascinata è finita tutta
            os.rmdir(cartella)   # solo se vuota
        except OSError:
            return
        cartella = os.path.dirname(cartella)


def cestino_di(radice, rel):
    """Dove finisce `rel` nel cestino del NAS: `#recycle/<percorso>` sulla cartella condivisa, come fa Synology
    quando si cancella un file via SMB con il cestino attivo. Lo spostamento esplicito (invece della cancellazione)
    permette al server di sapere dove ritrovarlo per `ripristina_documento` e `annulla_operazione`."""
    return f"{CESTINO}/{rel}"


# ---------------------------------------------------------------- JSON

def scrivi_json(path, dati, indent=1):
    """Scrittura atomica come da contratto (§0): `.<nome>.tmp` nella stessa cartella, poi rinomina. Se Windows
    rifiuta la sostituzione (un client sta leggendo il file) si riprova per qualche secondo."""
    cartella = os.path.dirname(path)
    os.makedirs(cartella, exist_ok=True)
    tmp = os.path.join(cartella, "." + os.path.basename(path) + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(dati, f, indent=indent, ensure_ascii=False)
        f.flush()
        os.fsync(f.fileno())
    for tentativo in range(10):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if tentativo == 9:
                raise
            time.sleep(0.5)


def leggi_json(path, default=None):
    try:
        with open(path, encoding="utf-8-sig") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default
