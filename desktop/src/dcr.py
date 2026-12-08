"""DocumentCraftRevolution: la finestra principale (client) e i punti d'ingresso del programma.

Fase 0: solo lo scheletro. Titolo, versione, aggiornamenti e il riquadro «Trascina qui i documenti», che per ora è
soltanto disegnato (il drag&drop vero arriva con la fase 5).

    DocumentCraftRevolution.exe              la finestra
    DocumentCraftRevolution.exe --server     modalità server: icona nell'area di notifica, nessuna finestra
    DocumentCraftRevolution.exe --uninstall  disinstallazione guidata (la apre Impostazioni › App)
    --msi-stop / --msi-remove / --msi-start  chiamate da Windows Installer durante aggiornamenti e disinstallazioni
"""

import os
import subprocess
import sys
import threading
import time
import tkinter as tk
from tkinter import ttk

import autostart
import configurazione
import i18n
import updater
from appdata import DATA_DIR, load_settings, log, save_settings
from i18n import registry_value, t
from ui_theme import ACCENT, MUTED, TEXT, Dialog, dark_title_bar, dpi_aware, resource, reveal, set_icon, setup_theme
from version import APP_NAME, UPGRADE_CODE, VERSION

SETUP_CACHE = os.path.join(DATA_DIR, "Setup", f"{APP_NAME}-Setup.exe")  # copia lasciata dall'installazione guidata
GUI_MUTEX = "Local\\DocumentCraftRevolution-gui"
DROP_BG, DROP_BORDER = "#232323", "#4a5568"


class DropZone(tk.Canvas):
    """Il riquadro «Trascina qui i documenti»: bordo tratteggiato arrotondato, icona e testo centrati.
    Per ora è solo grafica: i file trascinati arriveranno con la fase 5."""

    def __init__(self, master, root):
        bg = ttk.Style(master).lookup("TFrame", "background") or "#1c1c1c"
        super().__init__(master, highlightthickness=0, bd=0, bg=bg)
        self.root = root
        self.bind("<Configure>", lambda e: self.redraw())

    def rounded(self, x0, y0, x1, y1, r, **kw):
        points = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
                  x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
        return self.create_polygon(points, smooth=True, **kw)

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50 or h < 50:
            return
        m = 2
        self.rounded(m, m, w - m, h - m, 22, fill=DROP_BG, outline=DROP_BORDER, width=2, dash=(8, 6))
        cx, cy = w / 2, h / 2 - 34
        # un foglio con l'angolo piegato e una freccia che entra
        fw, fh, fold = 54, 68, 16
        x0, y0 = cx - fw / 2, cy - fh / 2
        self.create_polygon(x0, y0, x0 + fw - fold, y0, x0 + fw, y0 + fold, x0 + fw, y0 + fh, x0, y0 + fh,
                            fill="", outline=MUTED, width=2, joinstyle="round")
        self.create_line(x0 + fw - fold, y0, x0 + fw - fold, y0 + fold, x0 + fw, y0 + fold, fill=MUTED, width=2)
        self.create_line(cx, y0 + 18, cx, y0 + fh - 14, fill=ACCENT, width=3, arrow="last", arrowshape=(10, 12, 5))
        self.create_text(cx, cy + fh / 2 + 30, text=t("drop_title"), fill=TEXT, font=self.root.f_strong)
        self.create_text(cx, cy + fh / 2 + 58, text=t("drop_hint"), fill=MUTED, font=self.root.f_small,
                         width=max(200, min(520, w - 80)), justify="center")


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.withdraw()
        self.title(APP_NAME)
        self.geometry("900x600")
        self.minsize(640, 440)
        set_icon(self)
        setup_theme(self)
        self.settings = load_settings()
        i18n.set_language(self.settings.get("language") or registry_value("Language"))
        self.release = None
        self._build()
        dark_title_bar(self)
        reveal(self)
        if self.settings.get("check_updates", True):
            self.after(2500, self.check_updates)
        if configurazione.problema(self.settings) or not self.settings.get("radice"):
            self.after(400, self.open_setup)   # primo avvio: la configurazione guidata dell'archivio (D15)

    def _build(self):
        outer = ttk.Frame(self, padding=(24, 20, 24, 18))
        outer.pack(fill="both", expand=True)

        head = ttk.Frame(outer)
        head.pack(fill="x")
        try:
            self._logo = tk.PhotoImage(file=resource("assets", "icon.png")).subsample(5, 5)
            ttk.Label(head, image=self._logo).pack(side="left", padx=(0, 14))
        except tk.TclError:
            pass
        titles = ttk.Frame(head)
        titles.pack(side="left", fill="x", expand=True)
        ttk.Label(titles, text=APP_NAME, style="Title.TLabel").pack(anchor="w")
        ttk.Label(titles, text=t("app_subtitle"), style="Muted.TLabel").pack(anchor="w")

        foot = ttk.Frame(outer)
        foot.pack(side="bottom", fill="x", pady=(14, 0))
        ttk.Label(foot, text=f"v{VERSION}", style="Muted.TLabel").pack(side="left")
        check = ttk.Label(foot, text=t("upd_check_link"), style="Link.TLabel", cursor="hand2")
        check.pack(side="left", padx=(10, 0))
        check.bind("<Button-1>", lambda e: self.check_updates(manual=True))
        setup = ttk.Label(foot, text=t("settings"), style="Link.TLabel", cursor="hand2")
        setup.pack(side="left", padx=(10, 0))
        setup.bind("<Button-1>", lambda e: self.open_setup())
        self.update_link = ttk.Label(foot, style="Link.TLabel", cursor="hand2")
        self.update_link.bind("<Button-1>", lambda e: self.offer_update())
        self.status = ttk.Label(foot, style="Muted.TLabel")
        self.status.pack(side="right")

        self.drop = DropZone(outer, self)
        self.drop.pack(fill="both", expand=True, pady=(18, 0))

    # ---- configurazione guidata dell'archivio

    def open_setup(self):
        from configurazione_guidata import ConfigurazioneGuidata
        ConfigurazioneGuidata(self, on_done=self.setup_done)

    def setup_done(self, settings):
        log(f"setup: archive configured ({len(configurazione.persone_di(settings))} people)")
        self.status.configure(text="")
        try:   # il server in background riparte con le impostazioni nuove
            autostart.ensure_running()
        except Exception as e:  # noqa: BLE001
            log(f"setup: server start: {e!r}")

    # ---- aggiornamenti (come PresetCraftAppLicator)

    def check_updates(self, manual=False):
        def work():
            try:
                release, error = updater.latest_release(), None
            except Exception as e:  # noqa: BLE001 — rete assente, GitHub non raggiungibile, repository privato…
                release, error = None, e
            self.after(0, self._update_checked, release, error, manual)
        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, release, error, manual):
        if error:
            log(f"update check: {error!r}")
        else:
            self.settings["last_update_check"] = time.time()
            save_settings(self.settings)
        if release and updater.is_newer(release["version"]):
            self.release = release
            self.show_update_link()
            if manual:
                self.offer_update()
        elif manual:
            if error:
                Dialog.ask(self, t("updates_label"), t("upd_check_failed", error=error), None, level="warn")
            else:
                Dialog.ask(self, t("updates_label"), t("upd_none", version=VERSION), None, level="ok")

    def show_update_link(self):
        self.update_link.configure(text="⬆ " + t("upd_link", version=self.release["version"]))
        self.update_link.pack(side="left", padx=(10, 0))

    def offer_update(self):
        rel = self.release
        if not rel:
            return
        notes = "\n".join(rel["notes"].splitlines()[:14]) or None
        answer = Dialog.ask(self, t("upd_title"), t("upd_head", version=rel["version"]),
                            t("upd_body", current=VERSION), level="info", detail=notes,
                            buttons=[("later", t("btn_later"), False), ("update", t("btn_update_now"), True)])
        if answer != "update":
            return
        self.status.configure(text=t("upd_downloading", percent=0))

        def progress(done, total):
            percent = int(done * 100 / total) if total else 0
            self.after(0, lambda: self.status.configure(text=t("upd_downloading", percent=percent)))

        def work():
            try:
                self.after(0, self._update_downloaded, updater.download(rel, progress), None)
            except Exception as e:  # noqa: BLE001
                self.after(0, self._update_downloaded, None, e)
        threading.Thread(target=work, daemon=True).start()

    def _update_downloaded(self, path, error):
        self.status.configure(text="")
        if error:
            Dialog.ask(self, t("upd_title"), t("upd_error", error=error), None, level="error")
            return
        log(f"update {VERSION} -> {self.release['version']}: {path}")
        updater.launch_installer(path)
        self.destroy()


# ---------------------------------------------------------------- punti d'ingresso

def launch_uninstaller():
    """Voce di Impostazioni › App: apre la disinstallazione guidata (o quella di Windows Installer, se manca)."""
    if os.path.isfile(SETUP_CACHE):
        subprocess.Popen([SETUP_CACHE, "--uninstall"], close_fds=True)
        return 0
    import ctypes
    buf = ctypes.create_unicode_buffer(39)
    if ctypes.windll.msi.MsiEnumRelatedProductsW(UPGRADE_CODE, 0, 0, buf) == 0:
        subprocess.Popen(["msiexec.exe", "/x", buf.value], close_fds=True)
    return 0


def already_open():
    """Se la finestra dell'app è già aperta la porta in primo piano e restituisce True (il mutex resta al processo)."""
    import ctypes
    k32, user32 = ctypes.windll.kernel32, ctypes.windll.user32
    k32.CreateMutexW.restype = ctypes.c_void_p
    already_open.mutex = k32.CreateMutexW(None, False, GUI_MUTEX)
    if k32.GetLastError() != 183:  # ERROR_ALREADY_EXISTS
        return False
    hwnd = user32.FindWindowW("TkTopLevel", APP_NAME)
    if hwnd:
        user32.ShowWindow(hwnd, 9)  # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
    return True


def main():
    args = sys.argv[1:]
    if "--server" in args:  # modalità server in background: icona nell'area di notifica, nessuna finestra
        import tray
        sys.exit(tray.run())
    # chiamate da Windows Installer (azioni dell'MSI): veloci e senza finestre
    if "--msi-stop" in args:  # aggiornamento: il server in background si ferma, la nuova versione lo riavvia
        autostart.stop_running()
        sys.exit(0)
    if "--msi-remove" in args:  # disinstallazione: si ferma, l'attività pianificata e la copia del setup spariscono
        autostart.stop_running()
        try:
            autostart.disable()
        finally:
            # se la disinstallazione l'ha avviata proprio questa copia, è in uso: la toglie lei quando si chiude
            import shutil
            shutil.rmtree(os.path.dirname(SETUP_CACHE), ignore_errors=True)
        sys.exit(0)
    if "--msi-start" in args:
        autostart.start_now()
        sys.exit(0)
    if "--uninstall" in args:
        sys.exit(launch_uninstaller())
    if already_open():
        sys.exit(0)

    def background():
        try:
            if autostart.ensure_running():
                log("app: server mode was not running, started it again")
        except Exception as e:  # noqa: BLE001 — l'app si apre lo stesso
            log(f"app: background start: {e!r}")
    threading.Thread(target=background, daemon=True).start()
    dpi_aware()
    App().mainloop()


if __name__ == "__main__":
    main()
