"""L'interfaccia del classificatore: cosa riceve, cosa restituisce, e quale si usa.

Il motore (archivista.py) non sa come si classifica: passa un `DatiDocumento` e il `Registro` delle entità visibili al
mittente e riceve una `Scheda` con la classificazione e la decisione (archiviare o chiedere). Due classificatori:
le regole (regole.py, fase 1) e l'ibrido regole + IA locale (classificatore_ia.py, fase 2): regole per gli indizi
forti e il registro, IA per tipo, emittente, date, importi, riassunto e per i documenti che le regole non conoscono.
Un classificatore che usa la GPU ha anche prepara() / rilascia() / controlla() (il turno GPU, server.py).

La scheda NON contiene nomi di file né percorsi: li calcola nomi.py dalle regole D4, D6 e D12, uguali per tutti.
"""

from dataclasses import dataclass, field

# motivi per cui un documento va in Da confermare (in proposte.dati["motivo"])
MOTIVI = {"entita_nuova": "entità nuova", "entita_incerta": "entità incerta", "area_dubbia": "area dubbia",
          "illeggibile": "illeggibile", "indizi_in_conflitto": "indizi in conflitto",
          "confidenza_bassa": "tipo non riconosciuto", "pratica": "pratica (posto deciso in fase 8)",
          "archivio_compresso": "archivio compresso", "formato_non_supportato": "formato non supportato"}


@dataclass
class DatiDocumento:
    testo: str                    # pagine separate da '\f'
    nome_originale: str
    estensione: str               # minuscola, senza punto
    mittente: str                 # una delle persone (nas.PERSONE, dalle impostazioni)
    digitale: bool = False
    testo_da: str = "nessuno"
    pagine: int | None = None
    pratica: str | None = None    # nome della cartella arrivata in In arrivo, se il file era dentro una cartella
    cartella: str | None = None   # percorso della cartella d'origine sotto In arrivo ('doc personali/Salute/Esami')
    formato: str | None = None    # archivio_compresso | formato_non_supportato: il file non si è letto per scelta
    proprieta: dict = field(default_factory=dict)   # autore/titolo dei file Office, se ci sono


@dataclass
class Codice:
    genere: str                   # pod, pdr, codice_fiscale, indirizzo, comune, n_fattura…
    valore: str                   # come letto
    norm: str                     # normalizzato (entita.normalizza)
    forza: str = "debole"
    contesto: str = ""            # per gli indirizzi: fornitura | residenza | generico


@dataclass
class Scheda:
    # classificazione (colonne di `documenti`)
    tipo: str | None = None               # come nel nome del file: 'Bolletta luce', 'F24 IMU', 'Referto ecografia'
    tipo_codice: str | None = None        # 'bolletta_luce'
    serie: str | None = None              # 'Bollette luce'
    periodica: bool = False
    emittente: str | None = None
    emittente_breve: str | None = None
    data_documento: str | None = None
    periodo_da: str | None = None
    periodo_a: str | None = None
    scadenza: str | None = None
    importo_cent: int | None = None
    numero: str | None = None
    codici: list = field(default_factory=list)       # [Codice]
    persone: list = field(default_factory=list)      # aree private dei titolari a cui il documento si riferisce
    riassunto: str = ""
    parole_chiave: list = field(default_factory=list)
    # decisione
    esito: str = "da_confermare"          # archivia | da_confermare
    area: str | None = None               # area finale, o quella proposta; None = dubbia
    entita_id: int | None = None
    entita: str | None = None
    tema: str | None = None
    motivo: str | None = None             # chiave di MOTIVI, se da_confermare
    nuova_entita: dict | None = None      # {genere, nome, entita_id, area, indizi: [Codice]} se va proposta
    persona_esterna: str | None = None    # il documento è di una persona che non è il mittente (nome come scritto)
    confidenza: float = 0.0
    confidenze: dict = field(default_factory=dict)
    modello: str = ""


def scegli(impostazioni=None, cartella_log=None):
    """Il classificatore da usare. impostazioni["ia"] (motore_ia.crea): senza, l'IA si usa se sul PC c'è il motore di
    PresetCraftAppLicator (llama.cpp e Qwen3.5-9B); {"motore": "spento"} = solo regole (fase 1)."""
    import regole
    impostazioni = impostazioni or {}
    if impostazioni.get("ia") is False:
        return regole.Regole()
    import motore_ia
    from appdata import DATA_DIR
    motore = motore_ia.crea(impostazioni.get("ia") or {}, cartella_log or DATA_DIR)
    if motore is None:
        return regole.Regole()
    import classificatore_ia
    return classificatore_ia.ClassificatoreIA(motore)
