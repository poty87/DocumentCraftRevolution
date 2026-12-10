"""Pubblicazione degli indici e dei file di stato in `_DCR` (formato-indice §1.4, §6.2, §6.3).

Per ogni area cambiata: revisione + 1 nell'originale, copia compatta e coerente con `VACUUM INTO` in un file locale,
copia su `_DCR/<area>/.indice-NNNNNN.sqlite.tmp` e rinomina in `indice-NNNNNN.sqlite` (mai riscritto), poi il
manifest `indice.json` in modo atomico, poi la pulizia delle revisioni vecchie (si tengono le ultime 3 e comunque
quelle pubblicate da meno di 15 minuti; dopo un'eliminazione
definitiva tutte tranne l'ultima). I delta (§6.4) sono facoltativi: questa versione pubblica sempre l'indice
intero, che i client sanno usare.
"""

import hashlib
import os
import platform
import re
import shutil
import time

import indice
import nas
from appdata import log
from indice import adesso
from version import VERSION

TIENI = 3
TIENI_MINUTI = 15


def _sha(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def cartella_area(radice, area):
    return os.path.join(radice, nas.SERVIZIO, area)


def pubblica(indici, radice, area, purga=False):
    """Pubblica una nuova revisione dell'indice di `area`. Torna il numero di revisione. Con `purga` (dopo
    un'eliminazione definitiva) cancella subito tutte le revisioni di prima, anche quelle recenti."""
    con = indici.con[area]
    ora = adesso()
    with indici.transazione(area):
        rev = int(con.execute("SELECT valore FROM meta WHERE chiave = 'revisione'").fetchone()[0]) + 1
        for k, v in (("revisione", str(rev)), ("generato", ora), ("server_versione", VERSION),
                     ("ultimo_id", str(indici.ultimo_id))):
            con.execute("INSERT OR REPLACE INTO meta (chiave, valore) VALUES (?, ?)", (k, v))
    locale = os.path.join(indici.stato, f"pubblica-{area}.sqlite")
    if os.path.exists(locale):
        os.remove(locale)
    con.execute("VACUUM INTO ?", (locale,))
    byte, sha = os.path.getsize(locale), _sha(locale)
    dest_dir = cartella_area(radice, area)
    os.makedirs(dest_dir, exist_ok=True)
    nome = f"indice-{rev:06d}.sqlite"
    tmp = os.path.join(dest_dir, f".{nome}.tmp")
    shutil.copyfile(locale, tmp)
    os.replace(tmp, os.path.join(dest_dir, nome))
    os.remove(locale)
    documenti = con.execute("SELECT count(*) FROM documenti WHERE stato <> 'eliminato'").fetchone()[0]
    nas.scrivi_json(os.path.join(dest_dir, "indice.json"), {
        "formato": 1, "area": area, "revisione": rev, "schema": indice.FORMATO,
        "leggibile_da": indice.LEGGIBILE_DA, "file": nome,
        "byte": byte, "sha256": sha, "generato": ora, "documenti": documenti, "server_versione": VERSION,
        "delta": []})
    _pulisci(dest_dir, rev, purga)
    log(f"publish: {area} revision {rev} ({documenti} documents, {byte} bytes)")
    return rev


def _pulisci(dest_dir, rev, purga=False):
    adesso_s = time.time()
    for nome in os.listdir(dest_dir):
        m = re.fullmatch(r"indice-(\d{6})\.sqlite", nome)
        if not m or int(m.group(1)) >= rev or (not purga and int(m.group(1)) > rev - TIENI):
            continue
        p = os.path.join(dest_dir, nome)
        try:
            if purga or adesso_s - os.path.getmtime(p) > TIENI_MINUTI * 60:
                os.remove(p)
        except OSError:
            pass
    for nome in os.listdir(dest_dir):   # temporanei lasciati da una pubblicazione interrotta, vecchi di un giorno
        if nome.startswith(".") and nome.endswith(".tmp"):
            p = os.path.join(dest_dir, nome)
            try:
                if adesso_s - os.path.getmtime(p) > 86400:
                    os.remove(p)
            except OSError:
                pass


def stato_area(indici, radice, area, in_arrivo=0, in_lavorazione=None, richieste_in_attesa=0):
    con = indici.con[area]
    rev = int(con.execute("SELECT valore FROM meta WHERE chiave = 'revisione'").fetchone()[0])
    da_conf = con.execute("SELECT count(*) FROM documenti WHERE stato = 'da_confermare'").fetchone()[0]
    dup = 0
    if area in nas.PERSONE:
        cart = os.path.join(radice, area, nas.DUPLICATI)
        if os.path.isdir(cart):
            dup = sum(len([f for f in fs if not f.startswith(".")]) for _d, _s, fs in os.walk(cart))
    dati = {"formato": 1, "area": area, "aggiornato_il": adesso(), "revisione": rev,
            "in_arrivo": in_arrivo if area in nas.PERSONE else 0,
            "in_lavorazione": in_lavorazione if area in nas.PERSONE else None,
            "da_confermare": da_conf, "duplicati": dup, "richieste_in_attesa": richieste_in_attesa}
    path = os.path.join(cartella_area(radice, area), "stato.json")
    vecchio = nas.leggi_json(path, {}) or {}
    if {k: v for k, v in vecchio.items() if k != "aggiornato_il"} != {k: v for k, v in dati.items()
                                                                       if k != "aggiornato_il"}:
        nas.scrivi_json(path, dati)


class Battito:
    """`_DCR/server.json`: al massimo una volta al minuto, o subito se cambia la fase (§1.4)."""

    def __init__(self, radice, intervallo=60):
        self.path = os.path.join(radice, nas.SERVIZIO, "server.json")
        self.intervallo = intervallo
        self.ultimo = 0.0
        self.fase = None

    def batti(self, fase, forza=False):
        if not forza and fase == self.fase and time.time() - self.ultimo < self.intervallo:
            return
        try:
            nas.scrivi_json(self.path, {"formato": 1, "il": adesso(), "intervallo": self.intervallo, "fase": fase,
                                        "versione": VERSION, "computer": platform.node()})
            self.ultimo, self.fase = time.time(), fase
        except OSError as e:
            log(f"server: heartbeat not written ({e!r})")
