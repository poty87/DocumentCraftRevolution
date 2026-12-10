"""File con segreti: codici, chiavi, seed dei wallet, password, codici di recupero, seriali e licenze dei programmi.

Decisione dell'utente (9/12, T7): questi file vanno nella cartella «Riservati» di chi li ha mandati e restano FUORI
dall'indice (niente scheda, testo, riassunto, anteprima): l'indice pubblicato finisce sul telefono. Nell'indice resta
solo la riga di `arrivi` (nome originale, impronta, posto), perché il telefono sappia che il file è al sicuro.

Si riconoscono dal nome e dal testo, con tre livelli per non portare via documenti veri (una dispensa universitaria che
parla di chiavi private, una «licenza agonistica»):
- sempre: estensioni di chiavi e portachiavi (.kdbx, .pem, .p12…), nomi espliciti (password, seed, wallet, codici di
  recupero…), un blocco PEM/PGP di chiave privata o una chiave estesa di un wallet in un testo di qualunque lunghezza;
- nei testi brevi (un appunto, non un libro): "password: …", parole da seed o da chiavi, una frase di 12–24 parole sole
  (seed BIP39), un elenco di codici di recupero, un seriale XXXXX-XXXXX-XXXXX-XXXXX;
- nomi deboli (seriale, licenza, product key, PIN…): solo con un indizio nel testo, o se il testo non si legge.
"""

import os
import re

BREVE = 4000            # caratteri: oltre, il testo è un documento vero e conta solo una chiave scritta per intero

ESTENSIONI = {"kdbx", "kdb", "pem", "key", "p12", "pfx", "ppk", "jks", "keystore", "wallet", "lic", "ovpn", "gpg",
              "pgp", "asc"}

_SEP = r"[\s_\-.()\[\]]*"
NOME_FORTE = re.compile(
    r"(?<![a-z])(passwords?|passwd|pwd|psw|credenzial[ei]|credentials?|seed|mnemonic|wallet|"
    r"private" + _SEP + r"keys?|privkeys?|chiav[ei]" + _SEP + r"privat[ae]|"
    r"recovery" + _SEP + r"(?:codes?|phrase|keys?)|backup" + _SEP + r"codes?|"
    r"codic[ei]" + _SEP + r"(?:di" + _SEP + r")?(?:recupero|backup|sicurezza)|2fa|otp|authenticator|"
    r"keystore|api" + _SEP + r"keys?|secret" + _SEP + r"keys?)(?![a-z])", re.I)
NOME_DEBOLE = re.compile(
    r"(?<![a-z])(serial[ei]?|seriali|licen[sz][ae]|licence|product" + _SEP + r"key|activation|attivazione|"
    r"pin|puk|login|account|accesso|codic[ei]" + _SEP + r"utente|chiav[ei])(?![a-z])", re.I)

TESTO_SEMPRE = re.compile(
    r"-----BEGIN (?:RSA |EC |DSA |OPENSSH |ENCRYPTED )?PRIVATE KEY-----|-----BEGIN PGP PRIVATE KEY BLOCK-----|"
    r"\b[xyz]prv[1-9A-HJ-NP-Za-km-z]{100,}\b")
TESTO_BREVE = re.compile(
    r"(?<![a-z])(?:password|passwd|pwd|psw|parola chiave|codice segreto)\s*[:=]\s*\S|"
    r"(?<![a-z])(?:seed(?: phrase)?|mnemonic|recovery phrase|frase di recupero|parole di recupero|private key|"
    r"chiave privata|secret key|api[ _-]?key|recovery codes?|backup codes?|codici di (?:backup|recupero)|"
    r"two[- ]factor|autenticazione a due fattori|2fa|license key|product key|chiave (?:di )?(?:licenza|prodotto)|"
    r"serial number|codice di attivazione)(?![a-z])", re.I)
# PIN e PUK solo negli appunti cortissimi: una prenotazione o una lettera della banca ne hanno uno, e restano documenti
PIN = re.compile(r"(?<![a-z])(?:pin|puk)\s*[:=]\s*\d{4,8}(?!\d)", re.I)
MOLTO_BREVE = 800
SERIALE = re.compile(r"(?<![A-Za-z0-9-])[A-Z0-9]{4,6}(?:-[A-Z0-9]{4,6}){3,7}(?![A-Za-z0-9-])")
CODICE_RECUPERO = re.compile(r"^\s*(?:\d+[.)]\s*)?(?:[a-z0-9]{4,5}-[a-z0-9]{4,5}|\d{6,10}|"
                             r"(?=[a-z]*\d)(?=\d*[a-z])[a-z0-9]{8,12})\s*$",
                             re.I | re.M)
CHIAVE_HEX = re.compile(r"(?<![0-9a-fA-F])(?:0x)?[0-9a-fA-F]{64}(?![0-9a-fA-F])")
PAROLA_SEED = re.compile(r"^[a-z]{3,8}$")
# segreto di un'app di autenticazione (base32, 16-32 caratteri); il codice fiscale ha la sua forma e si esclude
BASE32 = re.compile(r"(?<![A-Za-z0-9])[A-Z2-7]{16,32}(?![A-Za-z0-9])")
CF = re.compile(r"^[A-Z]{6}[0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{2}[A-Z][0-9LMNPQRSTUV]{3}[A-Z]$")
CHIAVE_LUNGA = re.compile(r"(?<![A-Za-z0-9])[A-Z0-9]{15,}(?![A-Za-z0-9])")    # una product key senza trattini
EMAIL = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
NOME_CHIAVE = re.compile(r"^[A-Za-z0-9_+=-]{32,}$")       # un file che si chiama come una chiave (base64)
APPUNTI = {"txt", "rtf", "docx", "doc", "odt", "md", ""}                       # appunti scritti a mano
IMMAGINI = {"jpg", "jpeg", "png", "bmp", "gif", "webp", "heic", "tif", "tiff"}   # schermate e foto di un codice
FORTE_FINO_A = 2000     # un file che si chiama "password" ma è una guida lunga è un documento (decidono le parole)


def _frase_seed(testo):
    """True se il testo è quasi solo una fila di almeno 12 parole minuscole (3-8 lettere), al più numerate 1, 2, 3…
    («1. word», «1word»): la forma di un seed BIP39. Una frase italiana ha articoli brevi, maiuscole e punteggiatura;
    un elenco di parole e numeri qualunque («roma milano 3») non ha la numerazione in fila."""
    toks = [t for t in re.split(r"[\s,;]+", testo) if t]
    fila = migliore = parole_seed = numeri = 0
    atteso = 1
    for tok in toks:
        m = re.fullmatch(r"(\d{1,2})[.):]?([a-z]{3,8})?", tok)
        if m and int(m.group(1)) == atteso:       # numerazione in fila: non interrompe e non conta fra le parole
            atteso += 1
            if not m.group(2):
                numeri += 1
                continue
            tok = m.group(2)
        elif m:
            fila, atteso = 0, 1
            continue
        if PAROLA_SEED.fullmatch(tok):
            fila += 1
            parole_seed += 1
            migliore = max(migliore, fila)
        else:
            fila = 0
    return migliore >= 12 and parole_seed * 4 >= (len(toks) - numeri) * 3


def _credenziali(testo):
    """True se l'appunto ha la forma «email e password»: ogni riga è un indirizzo email oppure una parola sola (senza
    spazi, almeno 4 caratteri), e c'è almeno una parola oltre alle email. Una riga con più parole («tanti auguri»,
    decisione del 10/12: una lettera con l'indirizzo non è riservata) basta a escluderlo."""
    righe = [r.strip() for r in testo.splitlines() if r.strip()]
    if not any(EMAIL.search(r) for r in righe):
        return False
    altre = [EMAIL.sub("", r).strip(" :;,-") for r in righe]
    altre = [a for a in altre if a]
    return bool(altre) and all(len(a.split()) == 1 and len(a) >= 4 for a in altre)


def _elenco_codici(testo):
    """Codici di recupero o di backup: almeno 6 righe che sono solo un codice, e sono la maggior parte delle righe."""
    righe = [r for r in testo.splitlines() if r.strip()]
    codici = CODICE_RECUPERO.findall(testo)
    return len(codici) >= 6 and len(codici) * 2 >= len(righe)


def motivo(nome, testo="", estensione=None, cartella=None):
    """Perché il file è riservato (testo breve per il registro, senza il segreto), o None se non lo è."""
    estensione = (estensione if estensione is not None else os.path.splitext(nome)[1].lstrip(".")).lower()
    base = os.path.splitext(nome)[0] if estensione else nome
    testo = testo or ""
    if estensione in ESTENSIONI:
        return f"estensione .{estensione}"
    parti = nome.lower().split(".")
    if any(p in ESTENSIONI for p in parti[1:-1]):              # licenza.lic.xml
        return "estensione doppia"
    if not estensione and NOME_CHIAVE.fullmatch(base):
        return "nome come una chiave"
    m = NOME_FORTE.search(base)
    if m and len(re.sub(r"\s+", " ", testo).strip()) <= FORTE_FINO_A:
        return f"nome ({m.group(1).lower()})"
    if TESTO_SEMPRE.search(testo):
        return "chiave privata nel testo"
    pieno = re.sub(r"\s+", " ", testo).strip()
    breve = len(pieno) <= BREVE
    if breve and pieno:
        m = TESTO_BREVE.search(pieno)
        if m:
            return f"testo ({m.group(0).split(':')[0].split('=')[0].strip().lower()[:30]})"
        if len(pieno) <= MOLTO_BREVE and PIN.search(pieno):
            return "testo (pin)"
        if len(pieno) <= MOLTO_BREVE and _frase_seed(testo):
            return "frase di parole sole (seed)"
        if len(pieno) <= MOLTO_BREVE and _elenco_codici(testo):
            return "elenco di codici"
        if SERIALE.search(testo):
            return "seriale nel testo"
        if CHIAVE_HEX.search(testo) and len(pieno) <= MOLTO_BREVE:
            return "chiave esadecimale"
        if estensione in APPUNTI and len(pieno) <= MOLTO_BREVE and \
                any(not CF.fullmatch(x) for x in BASE32.findall(testo)):
            return "segreto di autenticazione"
        if estensione in APPUNTI and len(pieno) <= 120 and _credenziali(testo):
            return "credenziali (appunto cortissimo)"
    m = NOME_DEBOLE.search(base) if estensione in APPUNTI | IMMAGINI else None
    if m and (len(pieno) <= 200 or (breve and (SERIALE.search(testo) or CHIAVE_HEX.search(testo) or
                                               CHIAVE_LUNGA.search(testo)))):
        return f"nome ({m.group(1).lower()}) e testo breve"
    return None
