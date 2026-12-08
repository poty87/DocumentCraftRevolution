"""Le correzioni che insegnano (PIANO, «Correzioni e categorie»; decisione dell'utente: «nuovi da soli, attesa propone»).

Ogni documento che l'utente ha sistemato a mano (`documenti.classificato_da = 'utente'`: correzione della scheda,
conferma di una proposta, riclassificazione di un gruppo) diventa una regola: «i documenti di questo emittente, di
questo tipo, vanno qui». Non c'è una tabella apposta: le regole si ricavano ogni volta dalle schede (entita.carica,
`Registro.esempi`), quindi una correzione annullata smette subito di valere.

- Un documento NUOVO dello stesso emittente e di un tipo compatibile si archivia da solo come ha deciso l'utente
  (tipo, serie, tema o entità, area), con il motivo nella scheda (`confidenze.regola_utente` = il documento da cui
  ha imparato).
- I documenti GIÀ in Da confermare non si spostano da soli: ricevono una proposta pronta (richieste.py), che si
  conferma con un tocco.

Conta l'ultima decisione: se per lo stesso emittente e tipo l'utente ha scelto posti diversi in momenti diversi,
vale la più recente (una riclassificazione cambia la strada anche per i documenti che arriveranno).

Prudenza: gli indizi forti battono la regola. Una bolletta con un POD di un'altra casa non va nella casa della
regola; un documento che parla di un'altra persona della famiglia (area dubbia) resta una domanda.
"""

from dataclasses import dataclass

import entita as E
import nas

CODICI_CASA = ("pod", "pdr", "utenza_acqua", "utenza_tari")
CONFIDENZA = 0.9


def chiave(emittente):
    """L'emittente come chiave di confronto: '' se troppo corto per fidarsi."""
    k = E.semplice(emittente or "")
    return k if len(k) >= 3 else ""


def tipi_compatibili(a, b):
    """Stesso tipo, o stessa prima parola ('Fattura' e 'Fattura fisioterapia'), come lo scrivono regole e IA."""
    a, b = E.semplice(a or ""), E.semplice(b or "")
    if not a or not b:
        return False
    return a == b or a.split()[0] == b.split()[0]


@dataclass
class Regola:
    doc_id: int
    emittenti: tuple          # chiavi: l'emittente corretto e quello che aveva letto il classificatore
    tipo: str
    tipi: tuple               # il tipo corretto e quello di prima
    serie: str | None
    tema: str | None
    entita_id: int | None
    entita: str | None
    area: str
    quando: str

    def dove(self):
        return f"{self.entita or self.tema}" + (f" / {self.serie}" if self.serie else "")


def regole_da(esempi):
    """Le regole dalle schede corrette ({tipo, tipo_prima, emittente_breve, emittente_prima, …}), dalla più recente."""
    out = []
    for e in esempi:
        if not e.get("id") or not e.get("tipo") or not (e.get("tema") or e.get("entita_id")):
            continue
        em = tuple(dict.fromkeys(k for k in (chiave(e.get("emittente_breve")), chiave(e.get("emittente_prima")))
                                 if k))
        if not em:
            continue
        tipi = tuple(t for t in (e.get("tipo"), e.get("tipo_prima")) if t)
        out.append(Regola(e["id"], em, e["tipo"], tipi, e.get("serie"), None if e.get("entita_id") else e.get("tema"),
                          e.get("entita_id"), e.get("entita"), e.get("area"), e.get("aggiornato_il") or ""))
    out.sort(key=lambda r: r.quando, reverse=True)
    return out


def trova(regole, emittente, tipo, aree=None):
    """La regola più recente per questo emittente e un tipo compatibile (None se non c'è)."""
    k = chiave(emittente)
    if not k:
        return None
    for r in regole:
        if k not in r.emittenti or (aree and r.area not in aree):
            continue
        if not tipo or any(tipi_compatibili(tipo, t) for t in r.tipi):
            return r
    return None


def entita_della_regola(r, registro):
    if not r.entita_id:
        return None
    return next((e for e in registro.entita if e.id == r.entita_id and e.stato != "dismessa"), None)


def applica(s, registro, mittente):
    """Applica alla scheda `s` di un documento nuovo la regola imparata, se c'è e se gli indizi non dicono altro.
    Torna la regola applicata (o None)."""
    if s.motivo == "indizi_in_conflitto" or s.persona_esterna or any(p != mittente for p in s.persone):
        return None
    r = trova(regole_da(registro.esempi), s.emittente_breve or s.emittente, s.tipo, (nas.COMUNE, mittente))
    if r is None:
        return None
    e = None
    if r.entita_id:
        e = entita_della_regola(r, registro)
        if e is None:
            return None        # l'entità non c'è più (o è dismessa): meglio chiedere
        forti = [c for c in s.codici if c.genere in CODICI_CASA]
        suoi = {i[2] for i in e.confermati()}
        if any(c.norm not in suoi for c in forti):
            return None        # un POD/PDR che non è di quell'entità: decide l'indizio, non la regola
    if s.entita_id and s.confidenze.get("entita_da") == "codice" and s.entita_id != r.entita_id:
        return None
    s.tipo, s.serie = r.tipo, r.serie
    s.periodica = bool(r.serie) and r.serie.lower() in E.PERIODICHE
    if e is not None:
        s.entita_id, s.entita, s.tema, s.area = e.id, e.nome, None, e.area
    else:
        s.entita_id, s.entita, s.tema, s.area = None, None, r.tema, r.area
    s.esito, s.motivo, s.nuova_entita = "archivia", None, None
    s.confidenza = max(s.confidenza or 0.0, CONFIDENZA)
    s.confidenze["regola_utente"] = r.doc_id
    return r
