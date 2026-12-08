"""Resoconto per categoria di un giro del server su un set SENZA atteso.json (il set vero), da far controllare
all'utente: cosa è stato archiviato e dove, cosa è in Da confermare e con quale proposta.

    python desktop/tests/resoconto_set.py --lavoro <prova>\\lavoro-veri [--json FILE] [--prima FILE] [--md FILE]

--json scrive l'esito di ogni file (per confrontare due giri); --prima legge quello di un giro precedente (per
esempio con le sole regole) e aggiunge una colonna "prima"; --md scrive il resoconto (predefinito:
<lavoro>\\RESOCONTO.md). Legge gli indici PUBBLICATI in _DCR, come prova_set.py. Il resoconto contiene nomi e
percorsi dei documenti: resta nella cartella di lavoro, mai nel repository.
"""

import argparse
import json
import os
import shutil
import sqlite3
import sys
import tempfile
from collections import Counter, defaultdict

MOTIVI = {"entita_nuova": "entità nuova", "entita_incerta": "entità incerta", "area_dubbia": "area dubbia",
          "illeggibile": "illeggibile", "indizi_in_conflitto": "indizi in conflitto",
          "confidenza_bassa": "tipo incerto o non riconosciuto", "pratica": "pratica",
          "archivio_compresso": "archivio compresso", "formato_non_supportato": "formato non supportato"}


def indice(lavoro, area):
    with open(os.path.join(lavoro, "_DCR", area, "indice.json"), encoding="utf-8") as f:
        m = json.load(f)
    copia = os.path.join(tempfile.mkdtemp(prefix="dcr-resoconto-"), f"{area}.sqlite")
    shutil.copyfile(os.path.join(lavoro, "_DCR", area, m["file"]), copia)
    con = sqlite3.connect(copia)
    con.row_factory = sqlite3.Row
    return con


def esiti(lavoro):
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    from prova_set import aree_pubblicate
    comune, persone = aree_pubblicate(lavoro)
    con = {a: indice(lavoro, a) for a in (comune, *persone)}
    out = []
    for persona in persone:
        for a in con[persona].execute("SELECT * FROM arrivi ORDER BY percorso_arrivo"):
            r = {"file": a["percorso_arrivo"].split("/In arrivo/", 1)[-1], "mittente": persona, "esito": a["esito"],
                 "percorso": a["percorso"], "messaggio": a["messaggio"] or ""}
            d = None
            if a["doc_id"] and a["doc_area"]:
                d = con[a["doc_area"]].execute("SELECT * FROM documenti WHERE id = ?", (a["doc_id"],)).fetchone()
            if d is not None:
                r.update({k: d[k] for k in ("tipo", "tema", "entita", "serie", "emittente_breve", "data_documento",
                                            "data_incerta", "importo_cent", "riassunto", "classificato_da",
                                            "confidenza", "area")})
                p = con[persona].execute("SELECT p.* FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = "
                                         "p.id WHERE pd.doc_id = ? ORDER BY p.id DESC", (d["id"],)).fetchone()
                if p is not None and a["esito"] == "da_confermare":
                    dati = json.loads(p["dati"])
                    r.update({"motivo": dati.get("motivo"), "domanda": p["domanda"],
                              "proposta": dati.get("percorso") or dati.get("nome") or dati.get("area_proposta"),
                              "genere_proposta": p["genere"]})
            out.append(r)
    return out


def riga_prima(prima, r):
    p = prima.get((r["mittente"], r["file"]))
    if not p:
        return ""
    if p["esito"] == "archiviato":
        return f"archiviato: {p.get('tipo') or '?'} → {os.path.dirname(p['percorso'] or '').split('/Archivio/')[-1]}"
    return f"{p['esito']}{' (' + MOTIVI.get(p.get('motivo'), p.get('motivo') or '') + ')' if p.get('motivo') else ''}"


def resoconto(lavoro, righe, prima=None):
    prima = {(p["mittente"], p["file"]): p for p in (prima or [])}
    col_prima = bool(prima)
    tot = Counter(r["esito"] for r in righe)
    mot = Counter(r.get("motivo") for r in righe if r["esito"] == "da_confermare")
    md = [f"# Resoconto del giro su `{lavoro}`", "",
          f"{len(righe)} file: " + ", ".join(f"{n} {e}" for e, n in tot.most_common()), ""]
    if mot:
        md.append("Da confermare per motivo: " + ", ".join(f"{n} {MOTIVI.get(m, m)}" for m, n in mot.most_common()))
        md.append("")
    if col_prima:
        pt = Counter(p["esito"] for p in prima.values())
        md += ["Giro di confronto (colonna «prima»): " + ", ".join(f"{n} {e}" for e, n in pt.most_common()), ""]
    md += ["Per ogni riga: è giusto? Se no, dove andava. (✓ / ✗ + correzione)", ""]

    md += ["## Archiviati, per cartella", ""]
    per_cart = defaultdict(list)
    for r in righe:
        if r["esito"] in ("archiviato", "copia_aggiunta"):
            per_cart[os.path.dirname(r["percorso"])].append(r)
    for cart in sorted(per_cart):
        md += [f"### {cart}", "", "| file arrivato | nome nuovo | riassunto |" + (" prima |" if col_prima else "") +
               " ok? |", "|---|---|---|" + ("---|" if col_prima else "") + "---|"]
        for r in per_cart[cart]:
            md.append(f"| {r['file']} | {os.path.basename(r['percorso'])} | {(r.get('riassunto') or '')[:140]} |" +
                      (f" {riga_prima(prima, r)} |" if col_prima else "") + "  |")
        md.append("")

    md += ["## Da confermare, per motivo", ""]
    per_mot = defaultdict(list)
    for r in righe:
        if r["esito"] == "da_confermare":
            per_mot[r.get("motivo")].append(r)
    for m, rr in sorted(per_mot.items(), key=lambda x: -len(x[1])):
        md += [f"### {MOTIVI.get(m, m)} ({len(rr)})", "",
               "| file arrivato | tipo proposto | domanda | proposta |" + (" prima |" if col_prima else "") + " ok? |",
               "|---|---|---|---|" + ("---|" if col_prima else "") + "---|"]
        for r in rr:
            md.append(f"| {r['file']} | {r.get('tipo') or ''}{' · ' + r['emittente_breve'] if r.get('emittente_breve') else ''}"
                      f" | {r.get('domanda') or ''} | {r.get('proposta') or ''} |" +
                      (f" {riga_prima(prima, r)} |" if col_prima else "") + "  |")
        md.append("")

    dup = [r for r in righe if r["esito"] == "duplicato"]
    if dup:
        md += ["## Duplicati esatti", "", "| file arrivato | originale |", "|---|---|"]
        md += [f"| {r['file']} | {r['messaggio'].replace('Già presente: ', '')} |" for r in dup]
        md.append("")
    altri = [r for r in righe if r["esito"] not in ("archiviato", "copia_aggiunta", "da_confermare", "duplicato")]
    if altri:
        md += ["## Altri esiti", ""] + [f"- {r['file']}: {r['esito']} {r['messaggio']}" for r in altri] + [""]
    return "\n".join(md)


def main(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--lavoro", required=True)
    p.add_argument("--json")
    p.add_argument("--prima")
    p.add_argument("--md")
    a = p.parse_args(argv)
    righe = esiti(a.lavoro)
    if a.json:
        with open(a.json, "w", encoding="utf-8") as f:
            json.dump(righe, f, ensure_ascii=False, indent=1)
    prima = None
    if a.prima:
        with open(a.prima, encoding="utf-8") as f:
            prima = json.load(f)
    testo = resoconto(a.lavoro, righe, prima)
    dest = a.md or os.path.join(a.lavoro, "RESOCONTO.md")
    with open(dest, "w", encoding="utf-8") as f:
        f.write(testo)
    tot = Counter(r["esito"] for r in righe)
    mot = Counter(r.get("motivo") for r in righe if r["esito"] == "da_confermare")
    print(f"{len(righe)} file: {dict(tot)}; da confermare: {dict(mot)}; resoconto in {dest}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
