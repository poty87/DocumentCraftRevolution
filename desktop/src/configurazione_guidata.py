"""Configurazione guidata dell'archivio (D15), come quella di PresetCraftAppLicator: si apre al primo avvio (e dal
link «Impostazioni» della finestra) e imposta in locale ciò che il repository non contiene: NAS e cartella condivisa,
radice dei documenti, persone (un'area privata ciascuna, con l'account NAS) e area comune, entità note in partenza,
motore IA e fascia oraria. Salva con configurazione.salva: impostazioni sul PC più copia in `_DCR\\impostazioni`.
Su un PC nuovo «Ho già una cartella di servizio» ripristina quella copia; le pagine seguenti la fanno controllare.
"""

import copy
import datetime
import os
import tkinter as tk
from tkinter import filedialog, ttk

import configurazione
import nas
from i18n import t
from ui_theme import Dialog, TimeField, center_on, dark_title_bar, reveal, set_icon

MAX_PERSONE = 8
MAX_ENTITA = 12
GENERI = ("casa", "auto", "persona", "conto", "altro")


def quando(iso):
    try:
        return datetime.datetime.fromisoformat(iso).strftime("%d/%m/%Y %H:%M")
    except (TypeError, ValueError):
        return iso or "?"


class ConfigurazioneGuidata(tk.Toplevel):
    PAGINE = ("inizio", "archivio", "persone", "entita", "ia", "riepilogo")

    def __init__(self, app, on_done=None):
        super().__init__(app)
        self.withdraw()
        self.app = app
        self.on_done = on_done
        self.title(t("cg_title"))
        self.resizable(False, False)
        self.transient(app)
        set_icon(self)
        self.ripristino = tk.StringVar(value="nuova")
        self.cartella_ripristino = tk.StringVar(value="")
        self.trovata = None
        self.carica(copy.deepcopy(app.settings))
        self.pagina = 0
        outer = ttk.Frame(self, padding=(26, 22, 26, 18))
        outer.pack(fill="both", expand=True)
        self.passo = ttk.Label(outer, style="Muted.TLabel")
        self.passo.pack(anchor="w")
        self.body = ttk.Frame(outer, width=760, height=470)
        self.body.pack(fill="both", expand=True, pady=(6, 0))
        self.body.pack_propagate(False)
        bottoni = ttk.Frame(outer)
        bottoni.pack(fill="x", pady=(14, 0))
        self.btn_avanti = ttk.Button(bottoni, style="Accent.TButton", command=self.avanti)
        self.btn_avanti.pack(side="right")
        self.btn_indietro = ttk.Button(bottoni, text=t("w_back"), command=self.indietro)
        self.btn_indietro.pack(side="right", padx=(0, 8))
        ttk.Button(bottoni, text=t("btn_cancel"), command=self.destroy).pack(side="left")
        self.bind("<Escape>", lambda e: self.destroy())
        self.mostra()
        center_on(self, app)
        dark_title_bar(self)
        reveal(self)
        self.grab_set()

    # ---- stato

    def carica(self, s):
        """Prende i valori da un dizionario di impostazioni (quelle attuali o quelle ripristinate)."""
        self.s = s
        n = s.get("nas") or {}
        self.nas_nome = tk.StringVar(value=n.get("nome") or "")
        self.nas_cartella = tk.StringVar(value=n.get("cartella") or "")
        self.radice = tk.StringVar(value=s.get("radice") or "")
        self.comune = tk.StringVar(value=configurazione.comune_di(s))
        persone = (s.get("aree") or {}).get("persone") or []
        self.persone = [(tk.StringVar(value=p.get("nome", "") if isinstance(p, dict) else p),
                         tk.StringVar(value=p.get("account", "") if isinstance(p, dict) else ""))
                        for p in persone] or [(tk.StringVar(), tk.StringVar())]
        reg = s.get("registro_iniziale") or {}
        self.altro_registro = {k: v for k, v in reg.items() if k not in ("formato", configurazione.comune_di(s))}
        voci = ((reg.get(configurazione.comune_di(s)) or {}).get("entita")) or []
        self.entita = [(tk.StringVar(value=v.get("nome", "")), tk.StringVar(value=v.get("genere") or "casa"), v)
                       for v in voci]
        ia = s.get("ia")
        self.ia_motore = tk.StringVar(value="spento" if ia is False else ((ia or {}).get("motore") or "auto"))
        self.fascia = (ia or {}).get("fascia") if isinstance(ia, dict) else None

    def raccogli(self):
        """Le impostazioni come sono nelle pagine."""
        s = dict(self.s)
        s["radice"] = self.radice.get().strip()
        s["nas"] = {"nome": self.nas_nome.get().strip(), "cartella": self.nas_cartella.get().strip()}
        comune = self.comune.get().strip()
        s["aree"] = {"comune": comune, "persone": [{"nome": n.get().strip(), "account": a.get().strip()}
                                                   for n, a in self.persone if n.get().strip()]}
        voci = []
        for nome, genere, orig in self.entita:
            if nome.get().strip():
                v = dict(orig)
                v.update({"nome": nome.get().strip(), "genere": genere.get()})
                v.setdefault("indizi", {})
                voci.append(v)
        reg = {"formato": 1, **self.altro_registro}
        if voci:
            reg[comune] = {"entita": voci}
        if voci or self.altro_registro:
            s["registro_iniziale"] = reg
        else:
            s.pop("registro_iniziale", None)
        if self.ia_motore.get() == "spento":
            s["ia"] = False
        else:
            ia = dict(s.get("ia") or {}) if isinstance(s.get("ia"), dict) else {}
            ia["motore"] = self.ia_motore.get()
            if hasattr(self, "fascia_da") and self.fascia_da.winfo_exists():
                da, a = self.fascia_da.value, self.fascia_a.value
                self.fascia = {"da": f"{da[0]:02d}:{da[1]:02d}", "a": f"{a[0]:02d}:{a[1]:02d}",
                               "oltre": (self.fascia or {}).get("oltre", 20)} if da and a else None
            if self.fascia:
                ia["fascia"] = self.fascia
            else:
                ia.pop("fascia", None)
            s["ia"] = ia
        return s

    # ---- pagine

    def pulisci(self):
        for w in self.body.winfo_children():
            w.destroy()

    def titolo(self, testo, sotto=None):
        ttk.Label(self.body, text=testo, style="Title.TLabel").pack(anchor="w")
        if sotto:
            ttk.Label(self.body, text=sotto, style="Body.TLabel", wraplength=740, justify="left").pack(
                anchor="w", pady=(6, 10))

    def sezione(self, testo):
        ttk.Label(self.body, text=testo, style="CardTitle.TLabel").pack(anchor="w", pady=(12, 4))

    def nota(self, testo, master=None):
        ttk.Label(master or self.body, text=testo, style="Muted.TLabel", wraplength=740, justify="left").pack(
            anchor="w", pady=(4, 0))

    def campo(self, etichetta, var, largo=40, master=None):
        riga = ttk.Frame(master or self.body)
        riga.pack(fill="x", pady=3)
        ttk.Label(riga, text=etichetta, width=26).pack(side="left")
        ttk.Entry(riga, textvariable=var, width=largo).pack(side="left")
        return riga

    def pagina_inizio(self):
        self.titolo(t("cg_title"), t("cg_inizio_testo"))
        ttk.Radiobutton(self.body, text=t("cg_nuova"), value="nuova", variable=self.ripristino).pack(anchor="w")
        ttk.Radiobutton(self.body, text=t("cg_ripristina"), value="ripristina", variable=self.ripristino).pack(
            anchor="w", pady=(6, 0))
        riga = ttk.Frame(self.body)
        riga.pack(fill="x", padx=(24, 0), pady=(6, 0))
        ttk.Entry(riga, textvariable=self.cartella_ripristino, state="readonly", width=60).pack(side="left")
        ttk.Button(riga, text=t("btn_browse"), command=self.scegli_ripristino).pack(side="left", padx=(8, 0))
        self.info_ripristino = ttk.Label(self.body, style="Muted.TLabel", wraplength=700, justify="left")
        self.info_ripristino.pack(anchor="w", padx=(24, 0), pady=(4, 0))
        self.aggiorna_info()

    def scegli_ripristino(self):
        cartella = filedialog.askdirectory(parent=self, title=t("cg_ripristina_scegli"),
                                           initialdir=self.cartella_ripristino.get() or None)
        if not cartella:
            return
        self.cartella_ripristino.set(os.path.normpath(cartella))
        self.ripristino.set("ripristina")
        self.trovata = configurazione.leggi_copia(cartella)
        self.aggiorna_info()

    def aggiorna_info(self):
        if not self.cartella_ripristino.get():
            testo = t("cg_ripristina_hint")
        elif self.trovata:
            testo = "✓  " + t("cg_ripristina_trovata", computer=self.trovata.get("computer") or "?",
                              when=quando(self.trovata.get("salvate_il")))
        else:
            testo = "⚠  " + t("cg_ripristina_nessuna")
        self.info_ripristino.configure(text=testo)

    def pagina_archivio(self):
        self.titolo(t("cg_archivio_titolo"), t("cg_archivio_testo"))
        self.sezione(t("cg_nas"))
        self.campo(t("cg_nas_nome"), self.nas_nome, 24)
        self.campo(t("cg_nas_cartella"), self.nas_cartella, 24)
        self.sezione(t("cg_radice"))
        riga = ttk.Frame(self.body)
        riga.pack(fill="x", pady=3)
        ttk.Entry(riga, textvariable=self.radice, state="readonly", width=64).pack(side="left")
        ttk.Button(riga, text=t("btn_browse"), command=self.scegli_radice).pack(side="left", padx=(8, 0))
        self.nota(t("cg_radice_hint"))

    def scegli_radice(self):
        cartella = filedialog.askdirectory(parent=self, title=t("cg_radice"), initialdir=self.radice.get() or None)
        if cartella:
            self.radice.set(os.path.normpath(cartella))

    def pagina_persone(self):
        self.titolo(t("cg_persone_titolo"), t("cg_persone_testo"))
        self.campo(t("cg_comune"), self.comune, 24)
        self.sezione(t("cg_persone"))
        griglia = ttk.Frame(self.body)
        griglia.pack(anchor="w")
        ttk.Label(griglia, text=t("cg_persona_nome"), style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(griglia, text=t("cg_persona_account"), style="Muted.TLabel").grid(row=0, column=1, sticky="w",
                                                                                   padx=(12, 0))
        for i, (nome, account) in enumerate(self.persone, start=1):
            ttk.Entry(griglia, textvariable=nome, width=24).grid(row=i, column=0, pady=2)
            ttk.Entry(griglia, textvariable=account, width=24).grid(row=i, column=1, pady=2, padx=(12, 0))
            if len(self.persone) > 1:
                ttk.Button(griglia, text="✕", width=3, command=lambda i=i - 1: self.togli(self.persone, i)).grid(
                    row=i, column=2, padx=(8, 0))
        if len(self.persone) < MAX_PERSONE:
            ttk.Button(self.body, text=t("cg_aggiungi_persona"),
                       command=lambda: self.aggiungi(self.persone, (tk.StringVar(), tk.StringVar()))).pack(
                anchor="w", pady=(6, 0))
        self.nota(t("cg_persone_hint"))

    def togli(self, elenco, i):
        del elenco[i]
        self.mostra()

    def aggiungi(self, elenco, voce):
        elenco.append(voce)
        self.mostra()

    def pagina_entita(self):
        self.titolo(t("cg_entita_titolo"), t("cg_entita_testo"))
        for i, (nome, genere, _orig) in enumerate(self.entita):
            riga = ttk.Frame(self.body)
            riga.pack(fill="x", pady=2)
            ttk.Entry(riga, textvariable=nome, width=30).pack(side="left")
            ttk.Combobox(riga, textvariable=genere, values=GENERI, state="readonly", width=10).pack(
                side="left", padx=(8, 0))
            ttk.Button(riga, text="✕", width=3, command=lambda i=i: self.togli(self.entita, i)).pack(
                side="left", padx=(8, 0))
        if len(self.entita) < MAX_ENTITA:
            ttk.Button(self.body, text=t("cg_aggiungi_entita"),
                       command=lambda: self.aggiungi(self.entita, (tk.StringVar(), tk.StringVar(value="casa"), {}))
                       ).pack(anchor="w", pady=(6, 0))
        self.nota(t("cg_entita_hint"))

    def pagina_ia(self):
        self.titolo(t("cg_ia_titolo"), t("cg_ia_testo"))
        for valore, chiave in (("auto", "cg_ia_auto"), ("spento", "cg_ia_spento")):
            ttk.Radiobutton(self.body, text=t(chiave), value=valore, variable=self.ia_motore).pack(anchor="w",
                                                                                                    pady=2)
        self.sezione(t("cg_fascia"))
        da = tuple(int(x) for x in self.fascia["da"].split(":")) if self.fascia else None
        a = tuple(int(x) for x in self.fascia["a"].split(":")) if self.fascia else None
        self.fascia_da = TimeField(self.body, t("cg_fascia_da"), default=(22, 0))
        self.fascia_da.pack(anchor="w", pady=2)
        self.fascia_da.set(da, (22, 0))
        self.fascia_a = TimeField(self.body, t("cg_fascia_a"), default=(7, 0))
        self.fascia_a.pack(anchor="w", pady=2)
        self.fascia_a.set(a, (7, 0))
        self.nota(t("cg_fascia_hint"))

    def pagina_riepilogo(self):
        s = self.raccogli()
        self.titolo(t("cg_riepilogo"))
        griglia = ttk.Frame(self.body)
        griglia.pack(fill="x", pady=(10, 0))
        persone = ", ".join(p["nome"] + (f" ({p['account']})" if p["account"] else "") for p in s["aree"]["persone"])
        reg = s.get("registro_iniziale") or {}
        entita = ", ".join(v["nome"] for v in (reg.get(s["aree"]["comune"]) or {}).get("entita") or []) or "—"
        ia = s.get("ia")
        righe = [(t("cg_nas"), " · ".join(x for x in (s["nas"]["nome"], s["nas"]["cartella"]) if x) or "—"),
                 (t("cg_radice"), s["radice"] or "—"),
                 (t("cg_comune"), s["aree"]["comune"]),
                 (t("cg_persone"), persone or "—"),
                 (t("cg_entita_titolo"), entita),
                 (t("cg_ia_titolo"), t("cg_ia_spento") if ia is False else t("cg_ia_auto")
                  + (f" · {ia['fascia']['da']}–{ia['fascia']['a']}" if ia.get("fascia") else ""))]
        for r, (k, v) in enumerate(righe):
            ttk.Label(griglia, text=k, style="Muted.TLabel").grid(row=r, column=0, sticky="nw", pady=3, padx=(0, 14))
            ttk.Label(griglia, text=v, style="Body.TLabel", wraplength=520, justify="left").grid(
                row=r, column=1, sticky="nw", pady=3)
        self.nota(t("cg_riepilogo_hint"))

    def mostra(self):
        if hasattr(self, "fascia_da") and self.fascia_da.winfo_exists():
            self.raccogli()   # la fascia scelta resta anche cambiando pagina
        self.pulisci()
        nome = self.PAGINE[self.pagina]
        getattr(self, "pagina_" + nome)()
        self.passo.configure(text=t("cg_passo", n=self.pagina + 1, tot=len(self.PAGINE)))
        self.btn_indietro.configure(state="normal" if self.pagina else "disabled")
        self.btn_avanti.configure(text=t("w_finish") if nome == "riepilogo" else t("w_next"))

    # ---- navigazione

    def problema(self, nome):
        """Un testo d'avviso se nella pagina manca qualcosa per andare avanti, altrimenti None."""
        if nome == "inizio" and self.ripristino.get() == "ripristina" and not self.trovata:
            return t("cg_ripristina_nessuna")
        if nome == "archivio" and not self.radice.get():
            return t("cg_serve_radice")
        if nome == "persone":
            s = self.raccogli()
            p = nas.controlla_aree([x["nome"] for x in s["aree"]["persone"]], s["aree"]["comune"])
            if p:
                return t("cg_aree_non_valide", problema=p)
        return None

    def avanti(self):
        nome = self.PAGINE[self.pagina]
        p = self.problema(nome)
        if p:
            Dialog.ask(self, t("cg_title"), p, None, level="warn")
            return
        if nome == "inizio" and self.ripristino.get() == "ripristina" and self.trovata:
            self.carica(configurazione.ripristina(self.trovata, self.app.settings))
            self.trovata = None   # ripristinate: le pagine seguenti mostrano i valori da controllare
            self.ripristino.set("nuova")
        if nome == "riepilogo":
            self.fine()
            return
        if nome == "ia":
            self.raccogli()
        self.pagina += 1
        self.mostra()

    def indietro(self):
        if self.pagina:
            self.pagina -= 1
            self.mostra()

    def fine(self):
        s = self.raccogli()
        configurazione.salva(s)
        self.app.settings = s
        self.destroy()
        if self.on_done:
            self.on_done(s)
