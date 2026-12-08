"""Prova della convivenza con PresetCraftAppLicator sulla scheda video (fase 3, R8).

    python desktop/tests/prova_convivenza.py [--finti <prova>\\finti] [--lavoro <prova>\\lavoro-conv]
        [--impostazioni FILE] [--turno-minimo 300] [--pausa-ceduta 120] [--massimo 3600] [--json FILE]

<prova> è la variabile d'ambiente DCR_PROVA (come in prova_set.py); le aree vengono dalle impostazioni di questo PC
o da --impostazioni FILE.

Prepara una copia del set finto (prova_set.prepara: mai gli originali, solo cartelle che cominciano con "lavoro"),
poi fa girare il server con l'IA (motore llama di PCA) giro dopo giro, come farebbe il server con l'icona, finché tutti
i file sono lavorati. Intanto registra:
  - quando DCR prende e lascia il turno GPU (mutex CraftSuite-GPU) e perché aspetta (gpu_occupata, fuori_fascia);
  - la memoria video usata e l'uso della GPU, una volta al secondo (nvidia-smi);
  - gli errori del server (esito "errore" negli arrivi) e le righe di llama-server con "out of memory".
Alla fine scrive il riassunto (e, con --json, tutta la cronologia). Si fa girare insieme al motore IA di PCA che
descrive foto di prova: i due devono alternarsi senza errori di memoria.

Prima di importare i moduli dell'app LOCALAPPDATA punta a una cartella temporanea (il registro dell'app non si
mescola a quello vero).
"""

import argparse
import json
import os
import subprocess
import sys
import tempfile
import threading
import time

import prova_set  # noqa: E402  (legge le impostazioni del PC e sposta LOCALAPPDATA in una cartella temporanea)

QUI = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(QUI, "..", "src")))
sys.path.insert(0, QUI)

T0 = time.time()
EVENTI = []


def evento(tipo, **kw):
    e = {"t": round(time.time() - T0, 1), "tipo": tipo, **kw}
    EVENTI.append(e)
    print(f"[{e['t']:7.1f}s] {tipo} {json.dumps(kw, ensure_ascii=False) if kw else ''}", flush=True)


class Campioni(threading.Thread):
    """Memoria video usata (MB) e uso della GPU (%) ogni `passo` secondi."""

    def __init__(self, passo=1.0):
        super().__init__(daemon=True)
        self.passo = passo
        self.dati = []
        self.fine = threading.Event()

    def run(self):
        while not self.fine.is_set():
            try:
                out = subprocess.run(["nvidia-smi", "--query-gpu=memory.used,memory.total,utilization.gpu",
                                      "--format=csv,noheader,nounits"], capture_output=True, text=True, timeout=10,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
                usata, totale, uso = (int(x) for x in out.strip().splitlines()[0].split(","))
                self.dati.append((round(time.time() - T0, 1), usata, totale, uso))
            except (OSError, ValueError, IndexError, subprocess.SubprocessError):
                pass
            self.fine.wait(self.passo)


def spia_turno():
    """Registra prendi/lascia del turno GPU di DCR (senza cambiarne il comportamento)."""
    import motore_ia
    prendi, lascia = motore_ia.TurnoGPU.prendi, motore_ia.TurnoGPU.lascia

    def prendi_(self):
        if self.mutex is not None:
            return prendi(self)
        try:
            prendi(self)
        except motore_ia.GpuOccupata as e:
            evento("dcr_aspetta", motivo=e.motivo)
            raise
        evento("dcr_turno_preso")

    def lascia_(self):
        aveva = self.mutex is not None
        lascia(self)
        if aveva:
            evento("dcr_turno_lasciato", tenuto_s=round(time.time() - self.preso, 1) if self.preso > 1e9 else None)
    motore_ia.TurnoGPU.prendi, motore_ia.TurnoGPU.lascia = prendi_, lascia_


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--finti", default=prova_set.cartella_prova("finti"), required=not prova_set.PROVA)
    ap.add_argument("--lavoro", default=prova_set.cartella_prova("lavoro-conv"), required=not prova_set.PROVA)
    ap.add_argument("--impostazioni", help="impostazioni con le aree (predefinite: quelle di questo PC)")
    ap.add_argument("--turno-minimo", type=float, default=None)
    ap.add_argument("--pausa-ceduta", type=float, default=None)
    ap.add_argument("--massimo", type=float, default=3600, help="secondi al massimo")
    ap.add_argument("--json")
    a = ap.parse_args()
    prova_set.configura_aree(a.impostazioni)
    dati = tempfile.mkdtemp(prefix="dcr-conv-dati-")
    prova_set.prepara(a.finti, a.lavoro, dati)
    import appdata
    import server
    appdata.ECO = False
    spia_turno()
    campioni = Campioni()
    campioni.start()
    with open(os.path.join(a.lavoro, "registro-iniziale.json"), encoding="utf-8-sig") as f:
        registro = json.load(f)
    ia = {"motore": "llama"}
    if a.turno_minimo:
        ia["turno_minimo"] = a.turno_minimo
    if a.pausa_ceduta:
        ia["pausa_ceduta"] = a.pausa_ceduta
    m = server.Motore(a.lavoro, dati, quiet=0, registro=registro, ia=ia)
    evento("dcr_inizio", lavoro=a.lavoro)
    fatti_tot, giri, attesa_s, ultimo = 0, 0, 0.0, time.time()
    try:
        while time.time() - T0 < a.massimo:
            g0 = time.time()
            fatti, ancora = m.giro()
            giri += 1
            fatti_tot += fatti
            if fatti:
                evento("dcr_giro", file=fatti, ancora=ancora, durata_s=round(time.time() - g0, 1))
            if m.gpu_attesa:
                attesa_s += time.time() - ultimo if not fatti else 0
            ultimo = time.time()
            if not ancora:
                break
            time.sleep(server.ATTESA if m.gpu_attesa else 1)   # come il server con l'icona: 30 s se aspetta il turno
    finally:
        m.chiudi()
        campioni.fine.set()
        campioni.join(3)
    import sqlite3
    errori = 0
    import nas
    for area in nas.PERSONE:
        p = os.path.join(dati, "indici", f"{area}.sqlite")
        if os.path.exists(p):
            con = sqlite3.connect(p)
            errori += con.execute("SELECT COUNT(*) FROM arrivi WHERE esito = 'errore'").fetchone()[0]
            con.close()
    oom = 0
    log_llama = os.path.join(dati, "stato", "llama-server.log")
    if os.path.exists(log_llama):
        with open(log_llama, encoding="utf-8", errors="replace") as f:
            oom = sum("out of memory" in r.lower() for r in f)
    turni = [e for e in EVENTI if e["tipo"] == "dcr_turno_preso"]
    riassunto = {"durata_s": round(time.time() - T0, 1), "file_lavorati": fatti_tot, "giri": giri,
                 "turni_presi": len(turni), "attese": sum(e["tipo"] == "dcr_aspetta" for e in EVENTI),
                 "errori_server": errori, "oom_llama": oom,
                 "memoria_max_mb": max((c[1] for c in campioni.dati), default=None),
                 "memoria_totale_mb": campioni.dati[0][2] if campioni.dati else None}
    evento("dcr_fine", **riassunto)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump({"riassunto": riassunto, "eventi": EVENTI, "gpu": campioni.dati}, f, ensure_ascii=False)
    return 0


if __name__ == "__main__":
    sys.exit(main())
