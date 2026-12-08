"""Avvisi di Windows quando una cartella osservata cambia (ReadDirectoryChangesW, anche su cartelle di rete).

Copiato così com'è da PresetCraftAppLicator (src/folderwatch.py), dove è collaudato sulle cartelle del NAS.

Servono solo a risparmiare lavoro, mai a decidere da soli: il servizio rilegge la cartella intera
  - quando arriva un avviso (subito, invece di aspettare il giro dopo);
  - quando l'avviso non è attivo o si è interrotto (rete caduta, NAS riavviato, unità non collegata);
  - comunque ogni SAFETY_SCAN secondi, anche se non è arrivato niente.
Ogni avviso, errore o riattivazione fa salire `gen`: un elenco letto con un `gen` diverso da quello attuale non vale più.
"""
import ctypes
import os
import threading
import time
from ctypes import wintypes

SAFETY_SCAN = 30 * 60  # secondi: rilettura completa anche senza avvisi
RETRY = 30  # secondi prima di riattivare un avviso interrotto
BUFFER = 64 * 1024  # oltre 64 KB le cartelle di rete rifiutano la richiesta

FILE_LIST_DIRECTORY = 0x0001
SHARE_ALL = 0x1 | 0x2 | 0x4
OPEN_EXISTING = 3
FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
INVALID_HANDLE = ctypes.c_void_p(-1).value
NOTIFY = 0x1 | 0x2 | 0x8 | 0x10  # nome file, nome cartella, dimensione, ultima scrittura

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateFileW.restype = ctypes.c_void_p
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                             wintypes.DWORD, ctypes.c_void_p]
_k32.ReadDirectoryChangesW.restype = wintypes.BOOL
_k32.ReadDirectoryChangesW.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, wintypes.BOOL,
                                       wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
                                       ctypes.c_void_p]
_k32.CancelIoEx.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
_k32.CloseHandle.argtypes = [ctypes.c_void_p]


def _names(buf, size):
    """I percorsi relativi di un blocco FILE_NOTIFY_INFORMATION."""
    out, pos = [], 0
    while pos < size:
        nxt, _action, length = (int.from_bytes(buf[pos + i:pos + i + 4], "little") for i in (0, 4, 8))
        out.append(bytes(buf[pos + 12:pos + 12 + length]).decode("utf-16-le", "replace"))
        if not nxt:
            break
        pos += nxt
    return out


class FolderWatch:
    """Un filo che resta in ascolto su una cartella (e sottocartelle). `relevant(percorso relativo)` dice quali
    cambiamenti contano; `on_change()` viene chiamato per quelli."""

    def __init__(self, folder, subfolders, relevant=None, on_change=None):
        self.folder, self.subfolders = folder, bool(subfolders)
        self.relevant, self.on_change = relevant, on_change
        self.gen = 0
        self.healthy = False
        self.events = 0  # avvisi utili ricevuti (per il log e le prove)
        self._handle = None
        self._stop = False
        self._lock = threading.Lock()
        self._thread = threading.Thread(target=self._run, name=f"folderwatch {folder}", daemon=True)
        self._thread.start()

    def _bump(self, healthy=None):
        with self._lock:
            self.gen += 1
            changed = healthy is not None and healthy != self.healthy
            if healthy is not None:
                self.healthy = healthy
        if changed and log_fn and not self._stop:
            log_fn(f"watch: change notifications {'on' if healthy else 'off (full scan every round)'} for {self.folder}")

    def _run(self):
        buf = ctypes.create_string_buffer(BUFFER)
        got = wintypes.DWORD()
        while not self._stop:
            h = _k32.CreateFileW(self.folder, FILE_LIST_DIRECTORY, SHARE_ALL, None, OPEN_EXISTING,
                                 FILE_FLAG_BACKUP_SEMANTICS, None)
            if not h or h == INVALID_HANDLE:
                self._bump(healthy=False)
                self._sleep(RETRY)
                continue
            self._handle = h
            # la prima richiesta è attiva solo dopo questa chiamata: quello che è successo prima lo trova la rilettura
            # completa che segue (gen cambia qui, quindi l'elenco vecchio non vale più)
            first = True
            try:
                while not self._stop:
                    if first:
                        self._bump(healthy=True)
                        first = False
                    ok = _k32.ReadDirectoryChangesW(h, buf, BUFFER, self.subfolders, NOTIFY, ctypes.byref(got),
                                                    None, None)
                    if not ok:  # rete caduta, cartella sparita, stop()
                        break
                    if got.value == 0:  # troppi cambiamenti insieme: Windows non li elenca, si rilegge tutto
                        self.events += 1
                        self._bump()
                        self._notify()
                        continue
                    names = _names(buf.raw, got.value)
                    if self.relevant is None or any(self.relevant(n) for n in names):
                        self.events += 1
                        self._bump()
                        self._notify()
            finally:
                self._handle = None
                _k32.CloseHandle(h)
                self._bump(healthy=False)
            if not self._stop:
                self._sleep(RETRY)

    def _notify(self):
        if self.on_change:
            try:
                self.on_change()
            except Exception:  # noqa: BLE001
                pass

    def _sleep(self, seconds):
        end = time.time() + seconds
        while not self._stop and time.time() < end:
            time.sleep(0.5)

    def valid(self, gen, scanned_at, now=None):
        """True se un elenco letto con `gen` alle `scanned_at` vale ancora: avviso attivo da allora, nessun
        cambiamento, rilettura di sicurezza non ancora dovuta."""
        now = now or time.time()
        return self.healthy and gen == self.gen and now - scanned_at < SAFETY_SCAN

    def snapshot(self):
        """Il `gen` da ricordare con un elenco che si sta per leggere, o None se l'avviso non è attivo."""
        with self._lock:
            return self.gen if self.healthy else None

    def stop(self):
        self._stop = True
        h = self._handle
        if h:
            _k32.CancelIoEx(h, None)


log_fn = None  # funzione di log (impostata dal servizio)

_watches = {}  # (cartella normalizzata, sottocartelle) -> FolderWatch


def ensure(folders, relevant=None, on_change=None):
    """Tiene attivi gli avvisi per [(cartella, sottocartelle)] e ferma quelli delle cartelle non più osservate."""
    wanted = {(os.path.normcase(os.path.normpath(f)), bool(s)): f for f, s in folders}
    for k in list(_watches):
        if k not in wanted:
            _watches.pop(k).stop()
    for k, f in wanted.items():
        if k not in _watches:
            _watches[k] = FolderWatch(f, k[1], relevant, on_change)


def get(folder, subfolders):
    return _watches.get((os.path.normcase(os.path.normpath(folder)), bool(subfolders)))


def stop_all():
    for w in _watches.values():
        w.stop()
    _watches.clear()
