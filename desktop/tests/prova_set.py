"""Prova del server sul set di documenti finti (<prova>\\finti, generato da desktop/tools/make_demo_docs.py).

<prova> è la cartella delle prove sul NAS, data con la variabile d'ambiente DCR_PROVA (es. X:\\_PROVA) o con le
opzioni --finti e --lavoro: nessun percorso di un PC nel repository (D15).

    python desktop/tests/prova_set.py prepara [--finti <prova>\\finti] [--lavoro <prova>\\lavoro] [--dati DIR]
        copia di lavoro del set (le date di modifica restano: sono l'ordine di arrivo) e cartella degli indici vuota.
        Non tocca mai gli originali; rifiuta le cartelle di lavoro il cui nome non comincia con "lavoro" (lavoro, lavoro-veri…).
    python desktop/tests/prova_set.py misura [--lavoro <prova>\\lavoro] [--json FILE]
        confronta il risultato con atteso.json: per ogni file atteso vs ottenuto, poi il punteggio complessivo.
        Legge gli indici PUBBLICATI in _DCR (quelli che vedranno telefono e client), non gli originali; le aree sono
        quelle pubblicate (le persone sono le aree con un `In arrivo`).

Il server si fa girare con le aree delle impostazioni di questo PC (configurazione guidata) o di un file a parte:
    python desktop/src/server.py --impostazioni FILE --radice <prova>\\lavoro --dati DIR --una-passata --registro …

Prima di importare i moduli dell'app LOCALAPPDATA punta a una cartella temporanea (il registro dell'app non si
mescola a quello vero).
"""

import argparse
import datetime as dt
import json
import os
import shutil
import sqlite3
import sys
import tempfile

# le impostazioni vere di questo PC (le aree), lette prima di spostare LOCALAPPDATA
IMPOSTAZIONI_PC = os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"), "DocumentCraftRevolution",
                               "settings.json")
PROVA = os.environ.get("DCR_PROVA")
os.environ["LOCALAPPDATA"] = os.environ.get("DCR_PROVA_LOCALAPPDATA") or tempfile.mkdtemp(prefix="dcr-prova-")
SRC = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "src")
sys.path.insert(0, os.path.abspath(SRC))

import nomi  # noqa: E402
from entita import PERIODICHE  # noqa: E402

MOTIVI = {"entità nuova": "entita_nuova", "entità incerta": "entita_incerta", "area dubbia": "area_dubbia",
          "illeggibile": "illeggibile", "indizi in conflitto": "indizi_in_conflitto",
          "tipo non riconosciuto": "confidenza_bassa"}
ESITI = {"archivio": ("archiviato", "copia_aggiunta"), "da_confermare": ("da_confermare",), "duplicati": ("duplicato",)}


# ---------------------------------------------------------------- aree

def configura_aree(impostazioni=None):
    """Le aree dell'archivio dalle impostazioni (un file a parte o quelle di questo PC), per far girare il server."""
    import appdata
    import configurazione
    path = impostazioni or IMPOSTAZIONI_PC
    configurazione.applica(appdata.load_json(path, {}))
    return path


def aree_pubblicate(lavoro):
    """(area comune, [persone]) dagli indici pubblicati in _DCR: le persone sono le aree con un `In arrivo`."""
    servizio = os.path.join(lavoro, "_DCR")
    aree = sorted(a for a in os.listdir(servizio) if os.path.exists(os.path.join(servizio, a, "indice.json")))
    persone = [a for a in aree if os.path.isdir(os.path.join(lavoro, a, "In arrivo"))]
    comuni = [a for a in aree if a not in persone]
    if len(comuni) != 1 or not persone:
        sys.exit(f"aree pubblicate non riconosciute in {servizio}: {aree}")
    return comuni[0], persone


def cartella_prova(nome):
    """Il predefinito di --finti/--lavoro: <DCR_PROVA>\\<nome>, o None (l'opzione diventa obbligatoria)."""
    return os.path.join(PROVA, nome) if PROVA else None


# ---------------------------------------------------------------- prepara

def prepara(finti, lavoro, dati):
    finti, lavoro = os.path.abspath(finti), os.path.abspath(lavoro)
    if not os.path.basename(lavoro).lower().startswith("lavoro"):
        sys.exit(f"cartella di lavoro rifiutata: {lavoro} (il nome deve cominciare con 'lavoro')")
    if os.path.normcase(finti) == os.path.normcase(lavoro):
        sys.exit("la copia di lavoro non può essere l'originale")
    if os.path.exists(lavoro):
        shutil.rmtree(lavoro)
    shutil.copytree(finti, lavoro, copy_function=shutil.copy2)
    if dati:
        if os.path.exists(dati):
            shutil.rmtree(dati)
        os.makedirs(dati)
    n = sum(len(fs) for _d, _s, fs in os.walk(lavoro))
    print(f"copia di lavoro pronta: {lavoro} ({n} file)" + (f", indici in {dati} (vuota)" if dati else ""))


# ---------------------------------------------------------------- misura

def indice_pubblicato(lavoro, area):
    man = os.path.join(lavoro, "_DCR", area, "indice.json")
    with open(man, encoding="utf-8") as f:
        m = json.load(f)
    path = os.path.join(lavoro, "_DCR", area, m["file"])
    copia = os.path.join(tempfile.mkdtemp(prefix="dcr-misura-"), f"{area}.sqlite")
    shutil.copyfile(path, copia)
    con = sqlite3.connect(copia)
    con.row_factory = sqlite3.Row
    return con, m


def data_locale(utc):
    t = dt.datetime.strptime(utc, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
    return t.astimezone().date().isoformat()


def p(s):
    return s.replace("\\", "/") if s else s


def nome_atteso(nome, data_arr):
    """{data_arrivo} sostituito; "(data?)" come lo scrive il server: "?" non è ammesso da Windows (nomi.DATA_INCERTA)."""
    return nome.replace("{data_arrivo}", data_arr).replace("(data?)", nomi.DATA_INCERTA)


def misura(lavoro, json_out=None):
    with open(os.path.join(lavoro, "atteso.json"), encoding="utf-8") as f:
        atteso = json.load(f)["file"]
    comune, persone = aree_pubblicate(lavoro)
    con, manifest = {}, {}
    for area in (comune, *persone):
        con[area], manifest[area] = indice_pubblicato(lavoro, area)

    righe, punti, totale, sec_punti, sec_totale = [], 0, 0, 0, 0
    for a in atteso:
        mitt = a["mittente"]
        arr = con[mitt].execute("SELECT * FROM arrivi WHERE sha256 = ? AND percorso_arrivo = ? ORDER BY id DESC",
                                (a["sha256"], a["file"])).fetchone()
        controlli = []          # (nome, atteso, ottenuto, principale?)
        if not arr:
            controlli.append(("visto", "sì", "no", True))
        else:
            controlli.append(("esito", a["esito"], arr["esito"] if arr["esito"] not in ESITI[a["esito"]]
                              else a["esito"], True))
            data_arr = data_locale(arr["arrivato_il"])
            cart, nome = p(a["cartella_finale"]), nome_atteso(a["nome_finale"], data_arr)
            controlli.append(("posizione", f"{cart}/{nome}", arr["percorso"], True))
            controlli.append(("file al suo posto", "sì",
                              "sì" if arr["percorso"] and os.path.exists(os.path.join(lavoro, arr["percorso"]))
                              else "no", True))
            doc = None
            if arr["doc_id"] and arr["doc_area"]:
                doc = con[arr["doc_area"]].execute("SELECT * FROM documenti WHERE id = ?", (arr["doc_id"],)).fetchone()
            if a["esito"] == "duplicati":
                originale = arr["messaggio"].replace("Già presente: ", "")
                controlli.append(("originale", p(a["originale_in"]), originale, True))
            elif a["esito"] == "da_confermare" and doc is not None:
                prop = con[mitt].execute(
                    "SELECT p.* FROM proposte p JOIN proposte_documenti pd ON pd.proposta_id = p.id "
                    "WHERE pd.doc_id = ? AND p.stato = 'in_attesa' ORDER BY p.id", (doc["id"],)).fetchone()
                dati = json.loads(prop["dati"]) if prop else {}
                controlli.append(("motivo", MOTIVI.get(a["motivo"], a["motivo"]), dati.get("motivo"), True))
                pa = a["proposta"]
                if pa:
                    controlli.append(("proposta: entità", pa["entita"], dati.get("nome") or dati.get("entita"), True))
                    controlli.append(("proposta: area", pa["area"], dati.get("area"), True))
                    nome_prop = None
                    ent = dati.get("nome") or dati.get("entita")
                    if ent:
                        f_row = con[arr["doc_area"]].execute("SELECT * FROM file WHERE id = ?",
                                                             (arr["file_id"],)).fetchone()
                        princ = con[arr["doc_area"]].execute("SELECT * FROM file WHERE doc_id = ? AND ruolo = "
                                                             "'principale'", (doc["id"],)).fetchone()
                        etich = None
                        if f_row and f_row["ruolo"] == "copia":
                            etich = nomi.etichetta_copia(f_row["estensione"], f_row["digitale"], princ["digitale"])
                        nome_prop = nomi.nome_file(doc["data_documento"], doc["data_incerta"], doc["tipo"],
                                                   doc["emittente_breve"], ent, f_row["estensione"], etich)
                        cart_prop = None if doc["pratica_id"] else nomi.cartella(
                            dati.get("area") or comune, ent, doc["serie"],
                            (doc["serie"] or "").lower() in PERIODICHE, doc["data_documento"])
                        if pa["cartella"] is not None or cart_prop is not None:
                            controlli.append(("proposta: cartella", p(pa["cartella"]), cart_prop, True))
                    controlli.append(("proposta: nome", nome_atteso(pa["nome"], data_arr), nome_prop,
                                      True))
            if doc is not None and a["esito"] != "duplicati":
                controlli.append(("tipo", a["nome_tipo"], doc["tipo"], False))
                if a["emittente"]:
                    controlli.append(("emittente", a["emittente"], doc["emittente_breve"], False))
                if a["data_documento"]:
                    controlli.append(("data", a["data_documento"], doc["data_documento"] if not doc["data_incerta"]
                                      else None, False))
                if a["importo"] is not None:
                    controlli.append(("importo", round(a["importo"] * 100), doc["importo_cent"], False))
                if a["esito"] == "archivio":
                    controlli.append(("area", a["area"], doc["area"], False))
                    controlli.append(("entità/tema", a["entita"] or a["tema"], doc["entita"] or doc["tema"], False))
        esiti = []
        for nome_c, att, ott, princ in controlli:
            ok = att == ott
            if princ:
                totale += 1
                punti += ok
            else:
                sec_totale += 1
                sec_punti += ok
            esiti.append({"controllo": nome_c, "atteso": att, "ottenuto": ott, "ok": ok, "principale": princ})
        righe.append({"file": a["file"], "ok": all(e["ok"] for e in esiti if e["principale"]), "controlli": esiti})

    # controlli d'insieme: In arrivo vuoto, ogni file indicizzato c'è, ogni file dell'archivio è indicizzato, FTS
    insieme = []
    rimasti = [os.path.join(d, f) for persona in persone
               for d, _s, fs in os.walk(os.path.join(lavoro, persona, "In arrivo")) for f in fs]
    insieme.append(("In arrivo vuoto", not rimasti, f"{len(rimasti)} file rimasti"))
    noti = set()
    mancanti = []
    for area, c in con.items():
        for r in c.execute("SELECT f.percorso, d.stato FROM file f JOIN documenti d ON d.id = f.doc_id"):
            noti.add(r["percorso"].lower())
            if r["stato"] != "eliminato" and not os.path.exists(os.path.join(lavoro, r["percorso"])):
                mancanti.append(r["percorso"])
        for r in c.execute("SELECT percorso FROM arrivi WHERE esito = 'duplicato'"):
            noti.add(r["percorso"].lower())
    insieme.append(("ogni file dell'indice esiste", not mancanti, ", ".join(mancanti[:5])))
    sconosciuti = []
    for top in (comune, *persone):
        for d, _s, fs in os.walk(os.path.join(lavoro, top)):
            for f in fs:
                rel = os.path.relpath(os.path.join(d, f), lavoro).replace("\\", "/")
                if "/In arrivo/" in rel + "/" and rel.split("/")[1] == "In arrivo":
                    continue
                if rel.lower() not in noti:
                    sconosciuti.append(rel)
    insieme.append(("ogni file dell'archivio è nell'indice", not sconosciuti, ", ".join(sconosciuti[:5])))
    for area, c in con.items():
        try:
            c.execute("INSERT INTO fts_testo(fts_testo) VALUES ('integrity-check')")
            c.execute("INSERT INTO fts_scheda(fts_scheda) VALUES ('integrity-check')")
            insieme.append((f"FTS {area} coerente", True, ""))
        except sqlite3.DatabaseError as e:
            insieme.append((f"FTS {area} coerente", False, str(e)))
        n = c.execute("SELECT count(*) FROM documenti WHERE stato <> 'eliminato'").fetchone()[0]
        insieme.append((f"manifest {area}: documenti", manifest[area]["documenti"] == n,
                        f"{manifest[area]['documenti']} vs {n}"))
        try:
            fk = c.execute("PRAGMA foreign_key_check").fetchall()
            insieme.append((f"chiavi esterne {area}", not fk, f"{len(fk)} errori"))
        except sqlite3.DatabaseError as e:
            insieme.append((f"chiavi esterne {area}", False, str(e)))

    # stampa
    for r in righe:
        print(("OK  " if r["ok"] else "NO  ") + r["file"])
        for e in r["controlli"]:
            if not e["ok"]:
                print(f"      {'✗' if e['principale'] else '·'} {e['controllo']}: atteso {e['atteso']!r}, "
                      f"ottenuto {e['ottenuto']!r}")
    print()
    for nome_c, ok, info in insieme:
        print(f"{'OK' if ok else 'NO'}  {nome_c}" + (f" ({info})" if not ok and info else ""))
    file_ok = sum(r["ok"] for r in righe)
    print()
    print(f"File interamente corretti (esito, posizione, motivo, proposta, originale): {file_ok}/{len(righe)}")
    print(f"Controlli principali: {punti}/{totale} = {100 * punti / max(1, totale):.1f}%")
    print(f"Campi della scheda (tipo, emittente, data, importo, area, entità/tema): {sec_punti}/{sec_totale} = "
          f"{100 * sec_punti / max(1, sec_totale):.1f}%")
    print(f"Controlli d'insieme: {sum(ok for _n, ok, _i in insieme)}/{len(insieme)}")
    if json_out:
        with open(json_out, "w", encoding="utf-8") as f:
            json.dump({"file": righe, "insieme": insieme, "punti": punti, "totale": totale, "secondari": sec_punti,
                       "secondari_totale": sec_totale}, f, ensure_ascii=False, indent=1)
    return punti, totale


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("prepara")
    a1.add_argument("--finti", default=cartella_prova("finti"), required=not PROVA)
    a1.add_argument("--lavoro", default=cartella_prova("lavoro"), required=not PROVA)
    a1.add_argument("--dati")
    a2 = sub.add_parser("misura")
    a2.add_argument("--lavoro", default=cartella_prova("lavoro"), required=not PROVA)
    a2.add_argument("--json")
    a = ap.parse_args()
    if a.cmd == "prepara":
        prepara(a.finti, a.lavoro, a.dati)
    else:
        misura(a.lavoro, a.json)


if __name__ == "__main__":
    main()
