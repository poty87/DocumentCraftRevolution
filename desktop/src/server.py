"""Modalità server (DocumentCraftRevolution.exe --server, o `python desktop/src/server.py --radice …` per le prove).

Il ciclo:
1. ripresa del lavoro interrotto (indice.riprendi: il giornale di un piano rimasto a metà);
2. richieste dei client (richieste.py), PRIMA di guardare `In arrivo` (formato-indice §4.4);
3. i file arrivati del tutto nei due `In arrivo` (osservatore.py), in ordine di arrivo e a lotti: ogni lotto finisce
   con la pubblicazione degli indici cambiati, così telefono e client vedono il lavoro avanzare. Con l'IA (fase 2)
   prima si prende il turno GPU e si accende il motore (R8): se la GPU è di altri i file aspettano in `In arrivo` e
   il battito dice `gpu_occupata`; alla fine del giro il motore si spegne e il turno si lascia;
4. pubblicazione (pubblica.py), stato delle aree e battito in `_DCR`.
Fra un giro e l'altro si aspetta un avviso di Windows sulle cartelle (folderwatch) o al massimo qualche secondo
se qualcosa sta ancora arrivando, `ATTESA` secondi se no.

Interfaccia usata da tray.Tray: run(), stop(), wake(), hold(), release(), busy(), wait_idle(secondi), status.
"""

import argparse
import ctypes
import json
import os
import sys
import threading
import time
import traceback

import appdata
from appdata import log

LOTTO = 20            # file per lotto: dopo ogni lotto si pubblica
ATTESA = 30           # secondi fra due giri senza avvisi, quando non arriva niente
ATTESA_BREVE = 5      # secondi fra due giri quando qualcosa sta arrivando o è stato appena lavorato
WAIT_OBJECT_0 = 0
ERROR_ALREADY_EXISTS = 183


class Status:
    """Cosa sta facendo il server, letto dall'icona (da un altro thread). phase: idle, working, error."""

    def __init__(self, on_change=None):
        self.lock = threading.Lock()
        self.on_change = on_change
        self.data = {"phase": "idle"}

    def set(self, **values):
        with self.lock:
            self.data.update(values)
            data = dict(self.data)
        if self.on_change:
            self.on_change(data)

    def get(self):
        with self.lock:
            return dict(self.data)


# ---------------------------------------------------------------- il lavoro (senza mutex né icona: anche per le prove)

class Motore:
    def __init__(self, radice, dati=None, quiet=None, classificatore_=None, registro=None, ia=False, iniziali=None):
        # importati qui: il guscio (tray, installazione) non deve caricare OCR e librerie dei documenti
        import archivista
        import classificatore
        import entita as E
        import indice
        import nas
        import osservatore
        import pubblica
        import richieste

        if not nas.PERSONE:   # le aree vengono dalle impostazioni locali (configurazione.applica)
            raise RuntimeError("aree dell'archivio non configurate: manca la configurazione guidata")
        self._indice, self._pubblica, self._E = indice, pubblica, E
        self.radice = os.path.abspath(radice)
        self.dati = dati or appdata.DATA_DIR
        self.indici = indice.Indici(self.dati)
        self._controlla_radice()
        # ia: impostazioni del motore IA (motore_ia.crea); False = solo regole (test e prove della fase 1)
        clf = classificatore_ or classificatore.scegli({"ia": ia}, os.path.join(self.dati, "stato"))
        self.archivista = archivista.Archivista(self.radice, self.indici, clf)
        import motore_ia
        self._ia = motore_ia
        # fascia oraria dei lavori grandi con l'IA (R8, come in PCA): None = a qualunque ora
        self.fascia = motore_ia.leggi_fascia(ia) if isinstance(ia, dict) else None
        self.gpu_attesa = None   # motivo per cui si aspetta il turno GPU (per non ripeterlo nel registro a ogni giro)
        self.fase_attesa = None  # "gpu_occupata" o "fuori_fascia" mentre si aspetta
        self.richieste = richieste.Richieste(self.radice, self.indici, self.archivista)
        self.osservatore = osservatore.Osservatore(self.radice, self.indici.stato,
                                                   osservatore.DEFAULT_QUIET if quiet is None else quiet)
        self.battito = pubblica.Battito(self.radice)
        self.errori = {}      # percorso -> (byte, mtime): file che hanno dato errore, non si riprovano se non cambiano
        self.in_lavorazione = {}
        if registro:
            nuove, nuovi = E.importa(self.indici, registro, indice.adesso())
            log(f"server: registry imported ({nuove} entities, {nuovi} clues)")
        elif iniziali and not self.indici.uno(nas.COMUNE, "SELECT 1 FROM entita LIMIT 1"):
            # le entità note in partenza (impostazioni locali, D4): solo al primo avvio, a registro vuoto
            nuove, nuovi = E.importa(self.indici, iniziali, indice.adesso())
            log(f"server: initial registry imported ({nuove} entities, {nuovi} clues)")
        if indice.riprendi(self.indici, self.radice):
            log("server: interrupted work completed")
        self.pubblica_tutto(forza=not self._pubblicato())

    def _controlla_radice(self):
        """Gli indici di un PC valgono per una sola radice: mai mescolare l'archivio vero con una prova."""
        path = os.path.join(self.indici.stato, "radice.json")
        r = (appdata.load_json(path, {}) or {}).get("radice")
        if r and os.path.normcase(os.path.normpath(r)) != os.path.normcase(os.path.normpath(self.radice)):
            raise RuntimeError(f"Gli indici in {self.dati} sono della radice {r}, non di {self.radice}")
        if not r:
            appdata.save_json(path, {"radice": self.radice})

    def _pubblicato(self):
        return all(os.path.exists(os.path.join(self.radice, "_DCR", a, "indice.json")) for a in self._aree())

    def _aree(self):
        import nas
        return nas.AREE

    def chiudi(self):
        self._rilascia()
        self.indici.chiudi()

    # ---- turno GPU (classificatore IA)

    def _usa_ia(self):
        return hasattr(self.archivista.classificatore, "prepara")

    def _aspetta(self, e):
        """La GPU non è nostra (GpuOccupata) o si è fuori fascia (FuoriFascia): i file aspettano in In arrivo."""
        fase = "fuori_fascia" if isinstance(e, self._ia.FuoriFascia) else "gpu_occupata"
        if self.gpu_attesa != e.motivo:
            log(f"server: waiting for the GPU turn ({e.motivo})")
        self.gpu_attesa, self.fase_attesa = e.motivo, fase

    def _fuori_fascia(self, in_coda):
        """FuoriFascia se un lavoro di `in_coda` file con l'IA deve aspettare la fascia oraria, se no None."""
        if self._usa_ia() and self._ia.lavoro_grande(self.fascia, in_coda) and not self._ia.in_fascia(self.fascia):
            return self._ia.FuoriFascia(f"{in_coda} file: lavoro grande, aspetta la fascia oraria "
                                        f"{self.fascia['da']}-{self.fascia['a']}")
        return None

    def _prepara(self, in_coda=0):
        """Accende il classificatore per un lotto. False se la GPU è di altri, si è fuori fascia o il motore non parte:
        i file aspettano."""
        if not self._usa_ia():
            return True
        try:
            e = self._fuori_fascia(in_coda)
            if e:
                self._rilascia()   # il motore acceso da un giro prima si spegne: la GPU torna libera
                raise e
            self.archivista.classificatore.prepara()
        except self._ia.GpuOccupata as e:
            self._aspetta(e)
            self.battito.batti(self.fase_attesa)
            return False
        except self._ia.MotoreNonDisponibile as e:
            log(f"server: ERROR, AI engine not available: {e}")
            self.gpu_attesa = self.fase_attesa = None
            self.battito.batti("errore", forza=True)
            return False
        self.gpu_attesa = self.fase_attesa = None
        return True

    def _rilascia(self):
        clf = getattr(getattr(self, "archivista", None), "classificatore", None)
        if clf is not None and hasattr(clf, "rilascia"):
            clf.rilascia()

    # ---- pubblicazione

    def pubblica_tutto(self, forza=False):
        import nas
        purga = self.richieste.purga
        aree = set(nas.AREE) if forza else set(self.indici.cambiate) | purga
        for area in nas.AREE:
            if area in aree:
                self._pubblica.pubblica(self.indici, self.radice, area, purga=area in purga)
        self.indici.cambiate.clear()
        purga.clear()
        self.richieste.chiudi()
        for area in nas.AREE:
            self._pubblica.stato_area(self.indici, self.radice, area,
                                      in_arrivo=self.osservatore.in_attesa.get(area, 0),
                                      in_lavorazione=self.in_lavorazione.get(area),
                                      richieste_in_attesa=self.richieste.in_attesa(area) if area in nas.PERSONE else 0)

    # ---- un giro

    def giro(self, fermati=None, massimo=None, status=None):
        """Un giro completo. Torna (file lavorati, file ancora in arrivo)."""
        fermati = fermati or (lambda: False)
        self._indice.riprendi(self.indici, self.radice)
        if self.richieste.giro():
            self.pubblica_tutto()
        pronti = [p for p in self.osservatore.pronti() if not self._da_saltare(p[0])]
        if not pronti:
            self.gpu_attesa = self.fase_attesa = None
        fatti = 0
        if pronti and not self._prepara(len(pronti)):
            if status:
                status.set(phase="idle", file=None, queue=len(pronti),
                           detail=("Fuori dalla fascia oraria: " if self.fase_attesa == "fuori_fascia" else
                                   "In attesa della scheda video: ") + self.gpu_attesa if self.gpu_attesa else "")
            self.pubblica_tutto()
            return 0, len(pronti)
        if pronti:
            self.battito.batti("lavoro")
        motore_ia = self._ia
        interrotto = 0     # file rimasti in In arrivo perché la GPU o il motore si sono fermati
        for i, (path, persona, pratica, _mtime) in enumerate(pronti):
            if fermati() or (massimo is not None and fatti >= massimo):
                break
            if not os.path.exists(path):
                continue
            e = self._fuori_fascia(len(pronti) - i)   # un lavoro grande cominciato in fascia si ferma quando finisce
            if e:
                log(f"server: {e.motivo}: batch stopped")
                self._aspetta(e)
                interrotto = len(pronti) - i
                break
            nome = os.path.basename(path)
            self.in_lavorazione = {persona: nome}
            if status:
                status.set(phase="working", file=nome, queue=len(pronti) - i)
            try:
                self.archivista.elabora(path, persona, pratica)
            except motore_ia.GpuOccupata as e:
                # la GPU serve a un altro programma (LightCraft, memoria piena, PCA che chiede il turno): il file
                # resta in In arrivo
                log(f"server: GPU needed elsewhere ({e.motivo}): batch stopped, {nome} waits")
                self._aspetta(e)
                interrotto = len(pronti) - i
                break
            except motore_ia.MotoreNonDisponibile as e:
                log(f"server: ERROR, AI engine stopped ({e}): batch stopped, {nome} waits")
                interrotto = len(pronti) - i
                break
            except Exception as e:  # noqa: BLE001 — un file sbagliato non ferma gli altri
                self._errore(path, persona, e)
            fatti += 1
            if fatti % LOTTO == 0:
                self.in_lavorazione = {}
                self.pubblica_tutto()
                self.battito.batti("lavoro", forza=True)
        self.in_lavorazione = {}
        ancora = sum(self.osservatore.in_attesa.values()) + interrotto
        if interrotto or not ancora:
            self._rilascia()   # memoria video e turno GPU tornano liberi (se arriva ancora qualcosa, il motore resta)
        self.pubblica_tutto()
        if interrotto and self.gpu_attesa:
            self.battito.batti(self.fase_attesa or "gpu_occupata", forza=True)
        else:
            self.battito.batti("lavoro" if ancora else "attesa", forza=bool(fatti))
        return fatti, ancora

    def _da_saltare(self, path):
        try:
            st = os.stat(path)
        except OSError:
            return True
        prima = self.errori.get(path)
        return prima is not None and prima == (st.st_size, st.st_mtime)

    def _errore(self, path, persona, e):
        # l'errore si accorcia: un UnicodeEncodeError porta con sé tutto il testo del documento (che può essere privato)
        # e finiva per intero nel registro e in arrivi.messaggio, cioè nell'indice pubblicato
        breve = repr(e)
        breve = breve if len(breve) <= 300 else breve[:300] + "…"
        tb = traceback.format_exc()
        log(f"server: ERROR on {path}: {breve}\n{tb if len(tb) <= 4000 else tb[-4000:]}")
        try:
            st = os.stat(path)
            self.errori[path] = (st.st_size, st.st_mtime)
        except OSError:
            return
        import nas
        rel = nas.relativo(self.radice, path)
        with self.indici.transazione(persona) as con:
            con.execute("UPDATE arrivi SET esito = 'errore', messaggio = ?, aggiornato_il = ? WHERE percorso_arrivo = ?"
                        " AND esito IN ('in_coda', 'errore')", (f"Errore: {str(e)[:200]}", self._indice.adesso(), rel))

    def cartelle_da_osservare(self):
        import nas
        out = []
        for p in nas.PERSONE:
            for c in (os.path.join(self.radice, p, nas.IN_ARRIVO), self.richieste.cartella(p)):
                os.makedirs(c, exist_ok=True)
                out.append((c, True))
        return out


# ---------------------------------------------------------------- il processo in background (icona)

class Server:
    def __init__(self, status=None, radice=None, dati=None, quiet=None, ia=None, settings=None):
        self.status = status or Status()
        self.settings = settings   # None = le impostazioni locali del PC (appdata), lette a ogni avvio del motore
        self.ia = ia
        self.radice = radice
        self.dati = dati
        self.quiet = quiet
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._held = threading.Event()
        self._busy = threading.Event()

    # ---- comandi dall'icona e da Windows

    def stop(self):
        self._stop.set()
        self._wake.set()

    def wake(self):
        self._wake.set()

    def hold(self):
        """Windows si spegne: niente lavori nuovi (quello in corso finisce: ogni file è un piano tutto o niente)."""
        self._held.set()

    def release(self):
        self._held.clear()
        self._wake.set()

    def busy(self):
        """Nomi dei lavori in corso (per il motivo mostrato da Windows allo spegnimento)."""
        return ["Archiviazione dei documenti"] if self._busy.is_set() else []

    def wait_idle(self, timeout):
        fine = time.time() + timeout
        while self._busy.is_set() and time.time() < fine:
            time.sleep(0.2)
        return not self._busy.is_set()

    # ---- ciclo

    def run(self):
        """Tiene il mutex finché non lo si ferma (da qui, dall'icona o con l'evento di stop). 0 = uscita normale,
        1 = un altro server era già in esecuzione."""
        from autostart import MUTEX, STOP_EVENT
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = k32.CreateEventW.restype = ctypes.c_void_p
        mutex = k32.CreateMutexW(None, True, MUTEX)
        if k32.GetLastError() == ERROR_ALREADY_EXISTS:
            k32.CloseHandle(ctypes.c_void_p(mutex))
            log("server: already running")
            return 1
        event = k32.CreateEventW(None, True, False, STOP_EVENT)  # reset manuale, non segnalato
        log("server: started")
        motore = None
        try:
            self.status.set(phase="idle")
            attesa = 0
            while not self._stop.is_set():
                # l'evento di stop arriva da un altro processo (installazione guidata, MSI): lo si guarda ogni tanto
                if k32.WaitForSingleObject(ctypes.c_void_p(event), 0) == WAIT_OBJECT_0:
                    log("server: stop requested from outside")
                    break
                self._wake.wait(min(attesa, 1.0))
                if not self._wake.is_set() and attesa > 1:
                    attesa -= 1
                    continue
                self._wake.clear()
                if self._held.is_set():
                    attesa = ATTESA
                    continue
                try:
                    if motore is None:
                        motore = self._avvia_motore()
                        if motore is None:
                            attesa = ATTESA
                            continue
                    self._busy.set()
                    fatti, ancora = motore.giro(fermati=lambda: self._stop.is_set() or self._held.is_set(),
                                                status=self.status)
                    self.status.set(phase="idle", file=None, queue=ancora)
                    # aspettando il turno GPU si riprova ogni ATTESA secondi (o al prossimo avviso sulle cartelle)
                    attesa = ATTESA if motore.gpu_attesa else (ATTESA_BREVE if (fatti or ancora) else ATTESA)
                except Exception as e:  # noqa: BLE001
                    log(f"server: ERROR in cycle: {e!r}\n{traceback.format_exc()}")
                    self.status.set(phase="error", error=str(e))
                    if motore:
                        motore.battito.batti("errore", forza=True)
                    attesa = ATTESA
                finally:
                    self._busy.clear()
        finally:
            if motore:
                import folderwatch
                folderwatch.stop_all()
                motore.battito.batti("fermo", forza=True)
                motore.chiudi()
            k32.CloseHandle(ctypes.c_void_p(event))
            k32.ReleaseMutex(ctypes.c_void_p(mutex))
            k32.CloseHandle(ctypes.c_void_p(mutex))
            log("server: stopped")
        return 0

    def _avvia_motore(self):
        import configurazione
        settings = self.settings if self.settings is not None else appdata.load_settings()
        try:
            configurazione.applica(settings)
        except ValueError as e:
            self.status.set(phase="error", error=str(e))
            return None
        radice = self.radice or settings.get("radice")
        if not radice or not os.path.isdir(radice):
            self.status.set(phase="error", error="cartella dell'archivio non impostata o non raggiungibile")
            return None
        if self.settings is None:
            try:   # la copia nella cartella di servizio (se il NAS non c'era quando sono state salvate)
                configurazione.salva_copia(settings)
            except OSError as e:
                log(f"server: settings copy not saved ({e!r})")
        motore = Motore(radice, self.dati, self.quiet, ia=self.ia if self.ia is not None
                        else (settings.get("ia") or {}), iniziali=settings.get("registro_iniziale"))
        import folderwatch
        import osservatore
        folderwatch.log_fn = log
        folderwatch.ensure(motore.cartelle_da_osservare(), osservatore.rilevante, self.wake)
        return motore


# ---------------------------------------------------------------- riga di comando (prove)

def main(argv=None):
    p = argparse.ArgumentParser(description="Server di DocumentCraftRevolution (senza icona)")
    p.add_argument("--radice", help="cartella dell'archivio (quella con le aree e _DCR); predefinita: quella delle "
                                    "impostazioni")
    p.add_argument("--impostazioni", help="file JSON di impostazioni (aree, registro iniziale…) al posto di quelle del "
                                          r"PC (%%LOCALAPPDATA%%\DocumentCraftRevolution\settings.json)")
    p.add_argument("--dati", help="cartella degli indici originali (predefinita: %%LOCALAPPDATA%%\\DocumentCraftRevolution)")
    p.add_argument("--una-passata", action="store_true", help="un giro solo e poi esce")
    p.add_argument("--registro", help="JSON del registro delle entità da importare (formato-indice §3.4)")
    p.add_argument("--attesa", type=float, default=None,
                   help="secondi di quiete prima di considerare arrivato un file (predefinito 60)")
    p.add_argument("--max", type=int, default=None, help="al massimo N file (per le prove di ripresa)")
    p.add_argument("--silenzioso", action="store_true", help="non ripetere il registro sulla console")
    p.add_argument("--ia", default="auto", choices=("auto", "llama", "locale", "spento"),
                   help="classificazione: auto (llama.cpp e il modello di PresetCraftAppLicator, se ci sono), llama, "
                        "locale (server OpenAI già acceso su questo PC), spento (solo regole, come la fase 1)")
    p.add_argument("--ia-server", help="llama-server.exe (con --ia llama)")
    p.add_argument("--ia-gguf", help="modello GGUF (con --ia llama)")
    p.add_argument("--ia-url", default="http://127.0.0.1:8888/v1", help="indirizzo del server locale (con --ia locale)")
    p.add_argument("--ia-nome", help="nome del modello da chiedere al server locale")
    p.add_argument("--ia-chiave-env", help="variabile d'ambiente con la chiave del server locale")
    p.add_argument("--fascia", help="fascia oraria dei lavori grandi con l'IA, es. 22:00-07:00 (R8)")
    p.add_argument("--fascia-oltre", type=int, default=None,
                   help="file in coda oltre i quali il lavoro è grande e aspetta la fascia (predefinito 20, 0 = tutti)")
    p.add_argument("--turno-minimo", type=float, help="secondi di turno GPU prima di cederlo a chi lo chiede (prove)")
    p.add_argument("--pausa-ceduta", type=float, help="secondi senza riprendere il turno dopo averlo ceduto (prove)")
    a = p.parse_args(argv)
    appdata.ECO = not a.silenzioso
    import configurazione
    settings = configurazione.carica(a.impostazioni) if a.impostazioni else appdata.load_settings()
    try:
        configurazione.applica(settings)
    except ValueError as e:
        p.error(f"{e} (impostazioni: {a.impostazioni or appdata.SETTINGS})")
    a.radice = a.radice or settings.get("radice")
    if not a.radice:
        p.error("manca --radice (e le impostazioni non hanno una radice)")
    registro = None
    if a.registro:
        with open(a.registro, encoding="utf-8-sig") as f:
            registro = json.load(f)
    ia = False if a.ia == "spento" else {k: v for k, v in {
        "motore": a.ia, "server": a.ia_server, "modello": a.ia_gguf, "url": a.ia_url if a.ia == "locale" else None,
        "nome_modello": a.ia_nome, "chiave_env": a.ia_chiave_env, "turno_minimo": a.turno_minimo,
        "pausa_ceduta": a.pausa_ceduta}.items() if v}
    if ia is not False and a.fascia:
        da, _, fino = a.fascia.partition("-")
        ia["fascia"] = {"da": da.strip(), "a": fino.strip(), "oltre": a.fascia_oltre}
    motore = Motore(a.radice, a.dati, a.attesa, registro=registro, ia=ia, iniziali=settings.get("registro_iniziale"))
    try:
        if a.una_passata:
            fatti, ancora = motore.giro(massimo=a.max)
            log(f"server: one pass done: {fatti} files, {ancora} still arriving")
            return 0
        server = Server(radice=a.radice, dati=a.dati, quiet=a.attesa, ia=ia, settings=settings)
        motore.chiudi()
        motore = None
        return server.run()
    finally:
        if motore:
            motore.battito.batti("fermo", forza=True)
            motore.chiudi()


if __name__ == "__main__":
    sys.exit(main())
