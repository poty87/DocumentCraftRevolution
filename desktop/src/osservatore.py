"""Osservazione degli `In arrivo` delle persone: quali file sono arrivati del tutto e si possono lavorare.

Viene dal nucleo del watcher di PresetCraftAppLicator (list_photos, l'attesa "finché qualcosa arriva o cambia il
trasferimento non è finito", lo stato salvato su disco), adattato ai documenti:
- un file è pronto quando non cambia (dimensione e data di modifica) da `quiet` secondi, oppure quando la sua data
  di modifica è più vecchia di `quiet` secondi (arrivato mentre il PC era spento: all'avvio si lavora subito, R4);
  in più nessun altro programma deve averlo aperto in scrittura (nas.in_uso: copia o sincronizzazione in corso);
- una cartella dentro `In arrivo` è una pratica (R6): è pronta solo quando lo sono tutti i suoi file;
- file nascosti o temporanei (`.SYNOTEMP…`, `~$…`, `.tmp`) e cartelle di servizio del NAS si ignorano;
- lo stato (`stato/arrivi.json`) sopravvive ai riavvii: un file già visto fermo non si riaspetta da capo.
Gli avvisi di Windows sulle cartelle (folderwatch) servono solo a cominciare prima: si rilegge sempre tutto.
"""

import os
import time

import nas

DEFAULT_QUIET = 60     # secondi senza cambiamenti: il trasferimento è finito (come PCA)
VUOTO_ATTESA = 600     # secondi: un file di 0 byte fermo da tanto è arrivato davvero vuoto
TEMPORANEI = (".tmp", ".part", ".crdownload", ".partial", ".download")


def nascosto(nome):
    n = nome.lower()
    return nome.startswith((".", "~$")) or n.endswith(TEMPORANEI) or n in ("thumbs.db", "desktop.ini")


def rilevante(rel):
    """Un cambiamento segnalato da Windows che può cambiare l'elenco (come watcher.relevant_change di PCA)."""
    parti = [p for p in rel.replace("/", "\\").split("\\") if p]
    return not any(nascosto(p) or p.lower() in nas.SKIP_DIRS for p in parti)


class Osservatore:
    def __init__(self, radice, cartella_stato, quiet=DEFAULT_QUIET):
        self.radice = radice
        self.quiet = quiet
        self.path = os.path.join(cartella_stato, "arrivi.json")
        self.visti = (nas.leggi_json(self.path, {}) or {}).get("visti", {})
        self.in_attesa = {}      # persona -> quanti file stanno ancora arrivando

    def cartella(self, persona):
        return os.path.join(self.radice, persona, nas.IN_ARRIVO)

    def elenca(self, persona):
        """{percorso assoluto: (byte, mtime, pratica)} dei file in `<persona>/In arrivo`, sottocartelle comprese."""
        base = self.cartella(persona)
        trovati = {}
        pila = [(base, None)]
        while pila:
            cartella, pratica = pila.pop()
            try:
                voci = list(os.scandir(cartella))
            except OSError:
                if cartella == base:
                    raise
                continue
            for v in voci:
                if nascosto(v.name):
                    continue
                try:
                    if v.is_dir():
                        if v.name.lower() not in nas.SKIP_DIRS:
                            pila.append((v.path, pratica or v.name))
                    else:
                        st = v.stat()
                        trovati[v.path] = (st.st_size, st.st_mtime, pratica)
                except OSError:
                    continue
        return trovati

    def pronti(self, ora=None):
        """[(percorso, persona, pratica, mtime)] dei file pronti, nell'ordine di arrivo (data di modifica): conta
        per i duplicati, l'originale è quello arrivato prima."""
        ora = ora or time.time()
        out, ancora = [], {}
        visti = {}
        for persona in nas.PERSONE:
            if not os.path.isdir(self.cartella(persona)):
                continue
            files = self.elenca(persona)
            attesa = 0
            per_pratica = {}
            for path, (byte, mtime, pratica) in files.items():
                k = nas.relativo(self.radice, path)
                prima = self.visti.get(k)
                fermo_da = prima[2] if prima and prima[0] == byte and prima[1] == mtime else ora
                visti[k] = [byte, mtime, fermo_da]
                pronto = ora - fermo_da >= self.quiet or ora - mtime >= self.quiet
                if byte == 0:
                    # un file vuoto può essere il segnaposto di una copia appena cominciata: lo si aspetta di più, ma
                    # non per sempre (un file vuoto vero bloccherebbe tutta la sua cartella-pratica)
                    pronto = ora - fermo_da >= VUOTO_ATTESA or ora - mtime >= VUOTO_ATTESA
                if pronto and nas.in_uso(path):
                    pronto = False
                per_pratica.setdefault(pratica, []).append((pronto, path, mtime))
            for pratica, voci in per_pratica.items():
                tutti = all(p for p, _path, _m in voci)
                for p, path, mtime in voci:
                    if p and (pratica is None or tutti):
                        out.append((path, persona, pratica, mtime))
                    else:
                        attesa += 1
            ancora[persona] = attesa
        self.visti = visti
        self.in_attesa = ancora
        nas.scrivi_json(self.path, {"visti": visti})
        # ordine di arrivo; a parità, le cartelle-pratica insieme e i nomi in ordine
        out.sort(key=lambda x: (x[3], x[2] or "", x[0].lower()))
        return out
