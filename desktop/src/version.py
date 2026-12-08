"""Dati del prodotto condivisi da app, installazione guidata e build."""

APP_NAME = "DocumentCraftRevolution"
VERSION = "0.1.0"
REPO = "poty87/DocumentCraftRevolution"
EXE = APP_NAME + ".exe"
# NON CAMBIARLO MAI: è ciò che permette a una nuova versione di sostituire quella installata
# (generato con uuid il 7/12/2026 per DCR; quello di PresetCraftAppLicator è un altro)
UPGRADE_CODE = "{0262D821-E688-4721-AFCD-76DA2097D832}"
REG_KEY = r"Software\DocumentCraftRevolution"  # scelte fatte durante l'installazione (lingua, collegamento sul Desktop)


def parse_version(text):
    """"v1.10.2" → (1, 10, 2); parti non numeriche contano 0."""
    parts = []
    for p in str(text).strip().lstrip("vV").split("."):
        digits = "".join(ch for ch in p if ch.isdigit())
        parts.append(int(digits) if digits else 0)
    return tuple(parts + [0] * (3 - len(parts)))
