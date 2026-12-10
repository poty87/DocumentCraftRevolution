"""Il motore IA locale della classificazione (fase 2): llama.cpp sul PC, nessun dato verso servizi esterni.

Pezzi generici presi da PresetCraftAppLicator (ia_worker.py, in sola lettura) e adattati:
- `MotoreLlama`: avvia `llama-server.exe` di llama.cpp con un modello GGUF, solo su 127.0.0.1, legato a un Job di
  Windows (se DCR muore, il server non resta a occupare la memoria video), lo interroga con /v1/chat/completions e lo
  spegne alla fine del lotto;
- `TurnoGPU`: il turno sulla scheda video (R8, REQUISITI §3.7): il gettone `CraftSuite-GPU` (mutex di Windows con
  nome), LightCraft aperto, uso della GPU da parte di altri programmi, memoria video libera. Se la GPU non è libera
  il server non lavora gli arrivi e scrive la fase `gpu_occupata` nel battito (formato-indice §1.4);
- `MotoreLocale`: un server OpenAI-compatibile GIÀ acceso su questo PC (per esempio Unsloth Studio con il suo
  modello): solo indirizzi locali, altrimenti si rifiuta;
- `MotoreFinto`: per i test, risponde con una funzione Python (nessun modello caricato).

Il motore non sa niente di documenti: riceve messaggi e uno schema JSON e torna il JSON della risposta.
"""

import ipaddress
import json
import os
import re
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from appdata import log

MUTEX_GPU = "CraftSuite-GPU"       # il gettone del turno GPU, lo stesso in PCA (dalla 1.37.0)
RICHIESTA_GPU = MUTEX_GPU + "-richiesta"   # evento con nome: "qualcuno aspetta il turno" (esiste finché chi aspetta
                                           # lo tiene aperto: se muore, la richiesta sparisce da sola)
GPU_OCCUPATA = 40                  # % di uso medio della GPU, con il nostro motore fermo, oltre la quale è di altri
MEMORIA_MINIMA = 1024              # MB liberi sotto cui, a motore acceso, si lascia la GPU agli altri
CONTROLLO_SPAZIO = 15              # secondi fra due controlli della GPU durante il lavoro
CONTROLLO_GPU = 120                # secondi fra due misure dell'uso della GPU da parte di altri, durante il lavoro
TURNO_MINIMO = 300                 # secondi di lavoro garantiti prima di cedere la scheda a chi la chiede
PAUSA_CEDUTA = 120                 # dopo aver ceduto il turno non lo si riprende per questi secondi (l'altro lo prende)
GRANDE = 20                        # file in coda oltre i quali un lavoro è "grande" e rispetta la fascia oraria
PCA_CONFIG = os.path.join(os.path.expanduser("~"), "AppData", "Local", "PresetCraftAppLicator", "IA", "config.json")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class GpuOccupata(Exception):
    """La GPU è di qualcun altro (LightCraft, PCA, un gioco…): gli arrivi aspettano il turno, nessun errore."""

    def __init__(self, motivo):
        super().__init__(motivo)
        self.motivo = motivo


class FuoriFascia(GpuOccupata):
    """Un lavoro grande fuori dalla fascia oraria: aspetta che cominci (battito `fuori_fascia`)."""


class MotoreNonDisponibile(Exception):
    """Il motore non parte o si è fermato a metà: il file resta in In arrivo e si riprova al giro dopo."""


# ---------------------------------------------------------------- GPU (da ia_worker.py di PCA)

def uso_gpu(campioni=4, pausa=0.5):
    """Uso medio (%) della GPU NVIDIA in questo momento, o None se non si sa."""
    vals = []
    for _ in range(campioni):
        try:
            out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
            vals.append(max(int(x) for x in out.split() if x.strip().isdigit()))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        time.sleep(pausa)
    return sum(vals) / len(vals) if vals else None


def memoria_libera():
    """MB di memoria video libera sulla GPU NVIDIA, o None se non si sa."""
    try:
        out = subprocess.run(["nvidia-smi", "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
        return min(int(x) for x in out.split() if x.strip().isdigit())
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def lightcraft_aperto():
    """True se l'app LightCraft è aperta: usa anche lei la GPU (il 26/11/2026 con PCA al lavoro aveva riempito i 24 GB)."""
    try:
        out = subprocess.run(["tasklist", "/fi", "IMAGENAME eq lightcraft.exe", "/fo", "csv", "/nh"],
                             capture_output=True, text=True, timeout=10, creationflags=NO_WINDOW).stdout
        return "lightcraft.exe" in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def leggi_fascia(cfg):
    """La fascia oraria dalle impostazioni dell'IA, o None (sempre). Formato di DCR
    {"attiva": true, "da": "22:00", "a": "07:00", "oltre": 20} o quello di PCA {"enabled", "from", "to"}.
    "oltre": file in coda oltre i quali il lavoro è grande e aspetta la fascia (0 = ogni lavoro con l'IA la aspetta;
    i pochi documenti di tutti i giorni, di solito, passano a qualunque ora, come in PCA)."""
    f = (cfg or {}).get("fascia") if isinstance(cfg, dict) else None
    if not isinstance(f, dict) or not f.get("attiva", f.get("enabled", True)):
        return None
    da, a = f.get("da") or f.get("from"), f.get("a") or f.get("to")
    if not (da and a):
        return None
    try:
        import datetime
        datetime.time.fromisoformat(da), datetime.time.fromisoformat(a)
    except ValueError:
        log(f"server: time window ignored, not valid ({da}-{a})")
        return None
    oltre = f.get("oltre", GRANDE)
    return {"da": da, "a": a, "oltre": max(0, int(GRANDE if oltre is None else oltre))}


def in_fascia(fascia, adesso=None):
    """True se l'ora è dentro la fascia (anche a cavallo della mezzanotte); senza fascia sempre True (da PCA)."""
    if not fascia:
        return True
    import datetime
    adesso = adesso or datetime.datetime.now()
    da, a = datetime.time.fromisoformat(fascia["da"]), datetime.time.fromisoformat(fascia["a"])
    t = adesso.time()
    return da <= t < a if da <= a else (t >= da or t < a)


def lavoro_grande(fascia, in_coda):
    """True se un lavoro di `in_coda` file deve rispettare la fascia."""
    return bool(fascia) and in_coda > fascia["oltre"]


class Richiesta:
    """La richiesta del turno GPU fra programmi (evento di Windows con nome, a reset manuale).
    Chi aspetta la crea e la tiene aperta (`apri`), chi ha il turno guarda se c'è (`altri`) e, dopo TURNO_MINIMO,
    cede. Esiste solo finché qualcuno la tiene aperta: se chi aspetta si chiude o muore, sparisce da sola."""

    def __init__(self, nome=RICHIESTA_GPU):
        self.nome = nome
        self.h = None

    def apri(self):
        if self.h is not None or os.name != "nt":
            return
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateEventW.restype = ctypes.c_void_p
        h = k32.CreateEventW(None, True, True, self.nome)   # reset manuale, già segnalato
        if h:
            k32.SetEvent(ctypes.c_void_p(h))                # se c'era già (aperto anche da un altro), si segnala
            self.h = h

    def chiudi(self):
        h, self.h = self.h, None
        if h is not None:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))

    def altri(self):
        """True se un altro programma sta aspettando il turno (noi non teniamo una richiesta aperta)."""
        if os.name != "nt" or self.h is not None:
            return False
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.OpenEventW.restype = ctypes.c_void_p
        h = k32.OpenEventW(0x00100000, False, self.nome)    # SYNCHRONIZE
        if not h:
            return False
        try:
            return k32.WaitForSingleObject(ctypes.c_void_p(h), 0) == 0
        finally:
            k32.CloseHandle(ctypes.c_void_p(h))


class TurnoGPU:
    """Il turno sulla scheda video (R8). `prendi()` prende il gettone e controlla che la GPU sia libera, o solleva
    GpuOccupata; `controlla()` durante il lavoro (al massimo ogni CONTROLLO_SPAZIO secondi); `lascia()` alla fine.
    Se il gettone è di un altro, `prendi()` lascia aperta una Richiesta: l'altro, dopo il suo turno minimo, cede.
    Allo stesso modo, durante il lavoro, se un altro chiede il turno e il nostro è durato TURNO_MINIMO, si cede
    (e per PAUSA_CEDUTA secondi non lo si riprende). Durante il lavoro, ogni CONTROLLO_GPU secondi, si misura anche
    l'uso della GPU fra un file e l'altro (il nostro motore è fermo): un gioco o un altro programma → si lascia.
    Il mutex appartiene al thread che lo prende: prendi e lascia vanno chiamati dallo stesso thread (il giro del server)."""

    def __init__(self, memoria_necessaria=0, controllo_gpu=True, controlli=None, nome=MUTEX_GPU,
                 turno_minimo=TURNO_MINIMO, pausa_ceduta=PAUSA_CEDUTA):
        self.nome = nome       # nome del mutex di sistema (un altro solo nei test)
        self.memoria_necessaria = memoria_necessaria
        self.controllo_gpu = controllo_gpu
        self.turno_minimo = turno_minimo
        self.pausa_ceduta = pausa_ceduta
        self.richiesta = Richiesta(nome + "-richiesta")
        # le funzioni dei controlli si possono sostituire (test)
        self.f = {"uso": uso_gpu, "libera": memoria_libera, "lightcraft": lightcraft_aperto,
                  "richieste": self.richiesta.altri, "ora": time.time, **(controlli or {})}
        self.mutex = None
        self.preso = 0.0       # quando abbiamo preso il turno
        self.ultimo = 0.0      # ultimo controllo di LightCraft, memoria e richieste
        self.ultimo_uso = 0.0  # ultima misura dell'uso della GPU
        self.ceduto = None     # quando abbiamo ceduto il turno a chi lo chiedeva
        self.tenuto = 0.0      # secondi di turno tenuti in tutto (per le misure)
        self.attese = 0        # volte in cui il gettone era di un altro

    def _gettone(self):
        if os.name != "nt":
            return True
        import ctypes
        k32 = ctypes.windll.kernel32
        k32.CreateMutexW.restype = ctypes.c_void_p
        h = k32.CreateMutexW(None, False, self.nome)
        if not h:
            return True        # senza mutex si va avanti con gli altri controlli
        r = k32.WaitForSingleObject(ctypes.c_void_p(h), 0)
        if r in (0, 0x80):     # WAIT_OBJECT_0, WAIT_ABANDONED (l'altro è morto tenendolo: ora è nostro)
            self.mutex = h
            return True
        k32.CloseHandle(ctypes.c_void_p(h))
        return False

    def prendi(self):
        if self.mutex is not None:
            return
        ora = self.f["ora"]()
        if self.ceduto is not None and ora - self.ceduto < self.pausa_ceduta:
            raise GpuOccupata("turno GPU appena ceduto a un altro programma")
        if self.f["lightcraft"]():
            raise GpuOccupata("LightCraft è aperto")
        if not self._gettone():
            self.attese += 1
            self.richiesta.apri()      # chi ha il turno lo vede e, finito il suo turno minimo, cede
            raise GpuOccupata(f"un altro programma ha il turno GPU ({self.nome})")
        self.richiesta.chiudi()
        try:
            if self.controllo_gpu:
                u = self.f["uso"]()
                if u is not None and u >= GPU_OCCUPATA:
                    raise GpuOccupata(f"la GPU è usata da un altro programma ({u:.0f}%)")
            if self.memoria_necessaria:
                libera = self.f["libera"]()
                if libera is not None and libera < self.memoria_necessaria:
                    raise GpuOccupata(f"memoria video insufficiente ({libera} MB liberi, ne servono "
                                      f"{self.memoria_necessaria})")
        except GpuOccupata:
            self.preso = 0.0
            self._libera()             # il turno non è mai cominciato: niente durata nel registro
            raise
        self.ceduto = None
        self.preso = self.ultimo = self.ultimo_uso = self.f["ora"]()
        log(f"server: GPU turn taken ({self.nome})")

    def controlla(self):
        """A motore acceso, fra un file e l'altro: LightCraft aperto, memoria quasi piena, un altro programma che usa
        la GPU o che chiede il turno (dopo TURNO_MINIMO) → si lascia la GPU (come Controllo di PCA)."""
        ora = self.f["ora"]()
        if ora - self.ultimo < CONTROLLO_SPAZIO:
            return
        self.ultimo = ora
        if self.f["lightcraft"]():
            raise GpuOccupata("LightCraft è aperto")
        libera = self.f["libera"]()
        if libera is not None and libera < MEMORIA_MINIMA:
            raise GpuOccupata(f"memoria video quasi piena ({libera} MB liberi)")
        if self.mutex is not None and ora - self.preso >= self.turno_minimo and self.f["richieste"]():
            self.ceduto = ora
            raise GpuOccupata("un altro programma chiede il turno GPU: lo cedo")
        if self.controllo_gpu and ora - self.ultimo_uso >= CONTROLLO_GPU:
            self.ultimo_uso = ora
            u = self.f["uso"]()      # il nostro motore è fermo (si misura fra due file): quello che resta è di altri
            if u is not None and u >= GPU_OCCUPATA:
                raise GpuOccupata(f"la GPU è usata da un altro programma ({u:.0f}%)")

    def _libera(self):
        """Lascia il mutex, se è nostro. True se lo era."""
        h, self.mutex = self.mutex, None
        if h is not None and os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.ReleaseMutex(ctypes.c_void_p(h))
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))
        return h is not None

    def lascia(self):
        self.richiesta.chiudi()
        preso, self.preso = self.preso, 0.0
        if self._libera() and preso:
            # la durata solo di un turno davvero cominciato (prima, con preso = 0, il registro diceva "dopo
            # 1796826453s": i secondi dal 1970)
            durata = self.f["ora"]() - preso
            self.tenuto += durata
            log(f"server: GPU turn released after {durata:.0f}s")


# ---------------------------------------------------------------- utilità (da ia_worker.py di PCA)

def lega_al_processo(proc):
    """Mette `proc` in un Job di Windows che si chiude con questo processo: se DCR si ferma (anche ucciso)
    llama-server non resta acceso a occupare la memoria video."""
    import ctypes
    from ctypes import wintypes
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateJobObjectW.restype = wintypes.HANDLE
    job = k32.CreateJobObjectW(None, None)
    if not job:
        return None

    class Limiti(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD),
                    ("IoInfo", ctypes.c_uint64 * 6), ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t), ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t)]
    lim = Limiti()
    lim.LimitFlags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    k32.SetInformationJobObject(wintypes.HANDLE(job), 9, ctypes.byref(lim), ctypes.sizeof(lim))
    k32.AssignProcessToJobObject(wintypes.HANDLE(job), wintypes.HANDLE(int(proc._handle)))
    return job


def porta_libera():
    import socket
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def locale(url):
    """True se `url` punta a questo PC (127.0.0.0/8, ::1, localhost): i documenti non escono mai dal PC."""
    host = urllib.parse.urlparse(url).hostname or ""
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def testo_risposta(dati):
    testo = dati["choices"][0]["message"].get("content") or ""
    return re.sub(r"<think>.*?</think>", "", testo, flags=re.S).strip()


def json_da(testo):
    """Il JSON della risposta (anche se il modello l'ha messo in un blocco ``` o con del testo intorno)."""
    t = testo.strip()
    if t.startswith("```"):
        t = re.sub(r"^```\w*\s*|\s*```$", "", t)
    try:
        return json.loads(t)
    except ValueError:
        a, b = t.find("{"), t.rfind("}")
        if a >= 0 and b > a:
            return json.loads(t[a:b + 1])
        raise


# ---------------------------------------------------------------- motori

class _Base:
    nome = "?"
    usa_gpu = False
    turno = None

    def avvia(self):
        """Prepara il motore per un lotto (può sollevare GpuOccupata o MotoreNonDisponibile)."""

    def chiudi(self):
        """Fine del lotto: libera la memoria video e il turno."""

    def controlla(self):
        if self.turno:
            self.turno.controlla()

    def chiedi(self, messaggi, schema=None, max_token=900):
        raise NotImplementedError


class MotoreFinto(_Base):
    """Per i test: `risposta(messaggi) -> dict` (o un'eccezione). Tiene le domande ricevute in `domande`."""

    def __init__(self, risposta, nome="finto"):
        self.risposta = risposta
        self.nome = nome
        self.domande = []
        self.acceso = False

    def avvia(self):
        self.acceso = True

    def chiudi(self):
        self.acceso = False

    def chiedi(self, messaggi, schema=None, max_token=900):
        self.domande.append(messaggi)
        return self.risposta(messaggi)


class _Http(_Base):
    ATTESA_RISPOSTA = 180
    PROVE = 3              # Windows (e Unsloth Studio, se condiviso) a volte chiude una connessione: si riprova

    def _post(self, url, corpo, intestazioni=None):
        dati = json.dumps(corpo).encode("utf-8")
        ultimo = None
        for prova in range(self.PROVE):
            req = urllib.request.Request(url, dati, {"Content-Type": "application/json", **(intestazioni or {})})
            try:
                with urllib.request.urlopen(req, timeout=self.ATTESA_RISPOSTA) as r:
                    return json.load(r)
            except urllib.error.HTTPError as e:
                corpo_err = e.read()[:300].decode("utf-8", "replace")
                raise MotoreNonDisponibile(f"risposta {e.code} dal motore: {corpo_err}") from e
            except (ConnectionError, TimeoutError, urllib.error.URLError, OSError) as e:
                ultimo = e
                if not self.vivo():
                    break
                time.sleep(3 * (prova + 1))
        raise MotoreNonDisponibile(f"il motore non risponde ({ultimo!r})")

    def vivo(self):
        return True

    def corpo(self, messaggi, schema, max_token):
        c = {"messages": messaggi, "max_tokens": max_token, "temperature": 0, "top_k": 1,
             "chat_template_kwargs": {"enable_thinking": False}}
        if schema:
            # llama.cpp trasforma lo schema in una grammatica: la risposta è sempre JSON valido
            c["response_format"] = {"type": "json_schema", "json_schema": {"name": "scheda", "schema": schema}}
        return c


class MotoreLlama(_Http):
    """llama-server di llama.cpp acceso da DCR per il tempo di un lotto (come DescrittoreVeloce di PCA, ma solo testo:
    l'OCR lo fa già Windows). `cfg`: {"server": exe, "modello": gguf, "ctx": token per posto, "posti": richieste
    insieme, "memoria": MB di memoria video che servono, "gpu_check": bool}."""

    ATTESA_AVVIO = 300

    def __init__(self, cfg, cartella_log):
        self.cfg = cfg
        self.server = cfg["server"]
        self.modello = cfg["modello"]
        self.nome = cfg.get("nome") or os.path.splitext(os.path.basename(self.modello))[0].lower()
        self.usa_gpu = True
        self.turno = TurnoGPU(int(cfg.get("memoria") or 0), bool(cfg.get("gpu_check", True)),
                              turno_minimo=float(cfg.get("turno_minimo") or TURNO_MINIMO),
                              pausa_ceduta=float(cfg.get("pausa_ceduta") or PAUSA_CEDUTA))
        self.log_path = os.path.join(cartella_log, "llama-server.log")
        self.proc = self.job = None
        self.porta = None
        self.lock = threading.Lock()

    def vivo(self):
        return self.proc is not None and self.proc.poll() is None

    def avvia(self):
        if self.vivo():
            return
        for f in (self.server, self.modello):
            if not os.path.isfile(f):
                raise MotoreNonDisponibile(f"file del motore mancante: {f}")
        self.turno.prendi()
        try:
            self._avvia()
        except Exception:
            self.chiudi()
            raise

    def _avvia(self):
        posti = int(self.cfg.get("posti") or 1)
        ctx = int(self.cfg.get("ctx") or 8192)
        self.porta = porta_libera()
        cmd = [self.server, "-m", self.modello, "-ngl", "999", "-fa", "on", "-np", str(posti), "-c", str(ctx * posti),
               "--host", "127.0.0.1", "--port", str(self.porta), "--no-webui", "--jinja",
               "--cache-ram", "0", "-ctxcp", "0"]
        os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
        t0 = time.time()
        with open(self.log_path, "w", encoding="utf-8", errors="replace") as lf:
            self.proc = subprocess.Popen(cmd, stdout=lf, stderr=subprocess.STDOUT,
                                         cwd=os.path.dirname(self.server), creationflags=NO_WINDOW)
        try:
            self.job = lega_al_processo(self.proc) if os.name == "nt" else None
        except Exception:  # noqa: BLE001
            self.job = None
        fine = time.time() + self.ATTESA_AVVIO
        while True:
            if self.proc.poll() is not None:
                raise MotoreNonDisponibile(f"llama-server uscito (codice {self.proc.returncode}): {self.coda_log()}")
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{self.porta}/health", timeout=3) as r:
                    if r.status == 200:
                        break
            except Exception:  # noqa: BLE001
                pass
            if time.time() > fine:
                raise MotoreNonDisponibile("llama-server non risponde dopo il caricamento")
            time.sleep(0.5)
        log(f"server: AI engine ready ({os.path.basename(self.modello)}, {time.time() - t0:.0f}s)")

    def coda_log(self, righe=4):
        try:
            with open(self.log_path, encoding="utf-8", errors="replace") as f:
                return " | ".join(x.strip() for x in f.readlines()[-righe:])
        except OSError:
            return ""

    def chiedi(self, messaggi, schema=None, max_token=900):
        if not self.vivo():
            self.avvia()
        try:
            r = self._post(f"http://127.0.0.1:{self.porta}/v1/chat/completions",
                           self.corpo(messaggi, schema, max_token))
        except MotoreNonDisponibile:
            if not self.vivo():
                raise MotoreNonDisponibile("llama-server si è fermato: " + self.coda_log(3)) from None
            raise
        return json_da(testo_risposta(r))

    def chiudi(self):
        p, self.proc = self.proc, None
        if p is not None and p.poll() is None:
            p.terminate()
            try:
                p.wait(20)
            except subprocess.TimeoutExpired:
                p.kill()
        if self.job and os.name == "nt":
            import ctypes
            ctypes.windll.kernel32.CloseHandle(self.job)
        self.job = None
        self.turno.lascia()


class MotoreLocale(_Http):
    """Un server OpenAI-compatibile già acceso su questo PC (Unsloth Studio, un llama-server lanciato a mano…).
    DCR non lo accende né lo spegne e non tocca la GPU: il modello è già caricato da chi l'ha acceso.
    `cfg`: {"url": "http://127.0.0.1:8888/v1", "nome_modello": "...", "chiave_env": "NOME_VARIABILE"}."""

    def __init__(self, cfg):
        self.url = cfg["url"].rstrip("/")
        if not locale(self.url):
            raise ValueError(f"il motore IA deve stare su questo PC, non su {self.url}")
        self.nome_modello = cfg.get("nome_modello")
        self.nome = cfg.get("nome") or (self.nome_modello or "locale").split("/")[-1].lower()
        chiave = os.environ.get(cfg["chiave_env"]) if cfg.get("chiave_env") else None
        self.intestazioni = {"Authorization": f"Bearer {chiave}"} if chiave else {}

    def avvia(self):
        try:
            req = urllib.request.Request(f"{self.url}/models", headers=self.intestazioni)
            with urllib.request.urlopen(req, timeout=40) as r:
                modelli = [m.get("id", "") for m in json.load(r).get("data", []) if m.get("loaded", True)]
        except Exception as e:  # noqa: BLE001
            raise GpuOccupata(f"il motore locale {self.url} non risponde ({e.__class__.__name__})") from e
        if self.nome_modello and modelli and not any(self.nome_modello.lower() in m.lower() for m in modelli):
            raise GpuOccupata(f"il motore locale ha un altro modello caricato ({', '.join(modelli)[:120]})")

    def chiedi(self, messaggi, schema=None, max_token=900):
        corpo = self.corpo(messaggi, schema, max_token)
        if self.nome_modello:
            corpo["model"] = self.nome_modello
        return json_da(testo_risposta(self._post(f"{self.url}/chat/completions", corpo, self.intestazioni)))


# ---------------------------------------------------------------- scelta del motore

def config_pca():
    """Il motore di PresetCraftAppLicator, se c'è: llama-server e Qwen3.5-9B Q8_0 già scaricati e verificati.
    DCR li usa in sola lettura (stesso modello di PCA: REQUISITI §3.7)."""
    try:
        with open(PCA_CONFIG, encoding="utf-8") as f:
            fe = json.load(f).get("fast_engine") or {}
    except (OSError, ValueError):
        return None
    if fe.get("server") and fe.get("model") and os.path.isfile(fe["server"]) and os.path.isfile(fe["model"]):
        return {"motore": "llama", "server": fe["server"], "modello": fe["model"]}
    return None


PREDEFINITI = {"ctx": 8192, "posti": 1, "memoria": 12000, "gpu_check": True}


def crea(cfg, cartella_log):
    """Il motore descritto da `cfg` (impostazioni["ia"]), o None se l'IA è spenta o non c'è un modello.
    cfg["motore"]: "llama" (predefinito se c'è il modello di PCA), "locale" (server OpenAI già acceso sul PC),
    "spento" (solo regole)."""
    cfg = dict(cfg or {})
    tipo = cfg.get("motore") or "auto"
    if tipo == "spento":
        return None
    if tipo == "locale":
        return MotoreLocale(cfg)
    if tipo in ("auto", "llama") and not (cfg.get("server") and cfg.get("modello")):
        pca = config_pca()
        if not pca:
            if tipo == "llama":
                log("server: AI engine not found (PresetCraftAppLicator's llama.cpp and model): rules only")
            return None
        cfg = {**pca, **{k: v for k, v in cfg.items() if v}}
    return MotoreLlama({**PREDEFINITI, **cfg}, cartella_log)
