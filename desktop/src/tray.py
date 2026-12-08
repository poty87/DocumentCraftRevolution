"""Icona nell'area di notifica della modalità server (da PresetCraftAppLicator, senza la parte LightCraft e IA).

- Il pallino sull'icona dice lo stato: verde = attivo e in attesa, blu = sta lavorando, giallo = in attesa di
  qualcosa, rosso = errore.
- Il doppio clic apre la finestra di DocumentCraftRevolution.
- Il tasto destro mostra cosa sta facendo, più i comandi.
- Allo spegnimento di Windows ferma i lavori salvando (WM_QUERYENDSESSION / WM_ENDSESSION).
"""

import ctypes
import os
import subprocess
import sys
import time

import pystray
from PIL import Image, ImageDraw
from pystray._util import win32

import i18n
from appdata import LOG, load_settings, log
from i18n import registry_value, t
from server import Server, Status
from ui_theme import resource
from version import APP_NAME

WM_LBUTTONDBLCLK = 0x0203
WM_QUERYENDSESSION = 0x0011
WM_ENDSESSION = 0x0016
SHUTDOWN_WAIT = 600  # al massimo così tanto per finire un lavoro (Windows mostra il motivo)
DOTS = {"idle": "#4ade80", "working": "#60a5fa", "waiting": "#fbbf24", "error": "#f87171"}


def badge_icon(color):
    """L'icona dell'app con un pallino colorato in basso a destra."""
    try:
        base = Image.open(resource("assets", "icon.png")).convert("RGBA").resize((64, 64), Image.LANCZOS)
    except OSError:
        base = Image.new("RGBA", (64, 64), "#3b82f6")
    draw = ImageDraw.Draw(base)
    draw.ellipse((36, 36, 63, 63), fill="#111111")
    draw.ellipse((40, 40, 59, 59), fill=color)
    return base


def describe(s):
    """(riga principale, riga secondaria) del menu."""
    phase = s.get("phase", "idle")
    if phase == "error":
        return t("tray_error"), (s.get("error") or "")[:90]
    if phase == "working":
        return t("tray_working"), s.get("detail") or ""
    return t("tray_idle"), ""


def dark_menus():
    """Menu scuri come l'app: Windows li disegna col tema scuro se il processo lo chiede (uxtheme, funzioni 135
    SetPreferredAppMode e 136 FlushMenuThemes: senza nome, ma le stesse che usa Esplora file; da Windows 10 1903).
    Se non ci sono, il menu resta chiaro."""
    try:
        ux = ctypes.WinDLL("uxtheme")
        set_mode = ux[135]
        set_mode.argtypes = [ctypes.c_int]
        set_mode(2)  # ForceDark
        ux[136]()
    except Exception as e:  # noqa: BLE001
        log(f"tray: dark menu not available ({e!r})")


class TrayIcon(pystray.Icon):
    """pystray con il doppio clic (pystray conosce solo il clic singolo, che qui non fa niente)."""

    def __init__(self, *args, on_double_click=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.on_double_click = on_double_click

    def _on_notify(self, wparam, lparam):
        if lparam == WM_LBUTTONDBLCLK:
            if self.on_double_click:
                self.on_double_click()
            return
        if lparam == win32.WM_LBUTTONUP:
            return
        return super()._on_notify(wparam, lparam)


def open_app():
    """Avvia la finestra di DocumentCraftRevolution (se è già aperta, l'app porta in primo piano quella)."""
    if getattr(sys, "frozen", False):
        cmd = [sys.executable]
    else:
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        cmd = [exe if os.path.exists(exe) else sys.executable,
               os.path.join(os.path.dirname(os.path.abspath(__file__)), "dcr.py")]
    subprocess.Popen(cmd, close_fds=True)


def open_log():
    if os.path.exists(LOG):
        os.startfile(LOG)


class Tray:
    def __init__(self, server=None):
        settings = load_settings()
        i18n.set_language(settings.get("language") or registry_value("Language"))
        self.images = {}
        dark_menus()
        self.status = Status(on_change=self.changed)
        self.server = server or Server(self.status)
        self.server.status = self.status
        self.icon = TrayIcon(f"{APP_NAME}-server", self.image("idle"), APP_NAME, menu=self.menu(),
                             on_double_click=open_app)
        self.shown_phase = None
        self.blocking = False
        self.code = 0
        # spegnimento o disconnessione: la finestra nascosta dell'icona riceve i messaggi di Windows
        self.icon._message_handlers[WM_QUERYENDSESSION] = self.on_query_end_session
        self.icon._message_handlers[WM_ENDSESSION] = self.on_end_session

    def on_query_end_session(self, _wparam, _lparam):
        """Windows chiede se può spegnersi: sì, ma prima i lavori si fermano salvando. Se qualcosa sta ancora
        lavorando, Windows mostra il motivo e aspetta (con «Arresta comunque» per chi ha fretta)."""
        log("server: Windows is shutting down, stopping the work in progress")
        self.server.hold()
        busy = self.server.busy()
        if busy:
            log(f"server: still working: {', '.join(busy)}")
            try:
                user32 = ctypes.windll.user32
                user32.ShutdownBlockReasonCreate.argtypes = (ctypes.c_void_p, ctypes.c_wchar_p)
                self.blocking = bool(user32.ShutdownBlockReasonCreate(self.icon._hwnd, t("shutdown_reason")))
            except Exception as e:  # noqa: BLE001
                log(f"server: shutdown reason: {e!r}")
        return 1

    def on_end_session(self, wparam, _lparam):
        """Windows si spegne davvero (wparam) o ci ha ripensato. Al ritorno di qui il processo può essere chiuso in
        qualsiasi momento: prima si aspetta che il lavoro in corso sia finito e salvato."""
        try:
            if wparam:
                t0 = time.time()
                idle = self.server.wait_idle(SHUTDOWN_WAIT)
                log(f"server: ready for shutdown in {time.time() - t0:.1f}s"
                    + ("" if idle else f" (still working: {', '.join(self.server.busy())})"))
            else:
                log("server: shutdown cancelled, resuming")
                self.server.release()
        finally:
            if self.blocking:
                self.blocking = False
                try:
                    ctypes.windll.user32.ShutdownBlockReasonDestroy.argtypes = (ctypes.c_void_p,)
                    ctypes.windll.user32.ShutdownBlockReasonDestroy(self.icon._hwnd)
                except Exception:  # noqa: BLE001
                    pass
        return 0

    def image(self, phase):
        color = DOTS.get(phase, DOTS["idle"])
        if color not in self.images:
            self.images[color] = badge_icon(color)
        return self.images[color]

    def menu(self):
        def text(index):
            return lambda _item: describe(self.status.get())[index] or " "

        def visible(index):
            return lambda _item: bool(describe(self.status.get())[index])

        return pystray.Menu(
            # righe di stato attive (scritte bianche, quelle disattivate sono grigie e si leggono male): un clic apre
            # l'app
            pystray.MenuItem(text(0), lambda: open_app()),
            pystray.MenuItem(text(1), lambda: open_app(), visible=visible(1)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_open"), lambda: open_app(), default=True),
            pystray.MenuItem(t("open_log"), lambda: open_log()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_quit"), lambda: self.server.stop()),
        )

    def changed(self, s):
        """Chiamato dal server a ogni cambio di stato: aggiorna icona, suggerimento e menu."""
        if not self.icon.visible:
            return
        phase = s.get("phase", "idle")
        main, _sub = describe(s)
        try:
            if phase != self.shown_phase:
                self.icon.icon = self.image(phase)
            self.icon.title = f"{APP_NAME}\n{main}"[:127]
            self.icon.update_menu()
        except Exception as e:  # noqa: BLE001 — l'icona non deve mai fermare il server
            log(f"tray: {e!r}")
        self.shown_phase = phase

    def loop(self, icon):
        icon.visible = True
        try:
            self.code = self.server.run()
        finally:
            try:
                icon.visible = False  # toglie subito l'icona dall'area di notifica (niente icone fantasma)
            finally:
                icon.stop()

    def run(self):
        self.icon.run(setup=self.loop)
        return self.code


def run():
    return Tray().run()
