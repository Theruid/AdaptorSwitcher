import tkinter as tk
from tkinter import messagebox
import json, threading, time, os
from netcore import (is_admin, run_as_admin, refresh_desc_cache, fetch_all,
                     toggle_adapter, set_dns, get_dns, ping_once, fmt_bytes,
                     dns_query_time)

try:
    import pystray
    from PIL import Image, ImageDraw
    _HAS_TRAY = True
except Exception:
    _HAS_TRAY = False


# ─── Theme ────────────────────────────────────────────────────────────────────
BG="#0d0d0d"; CARD_UP="#0a1a0a"; CARD_DN="#1a0a0a"
GREEN="#2ecc71"; RED="#e74c3c"; YELLOW="#f1c40f"; BLUE="#3498db"
WHITE="#eeeeee"; GRAY="#777777"; DIM="#444444"
BTN_ON="#27ae60"; BTN_OFF="#c0392b"; BTN_HOV_ON="#2ecc71"; BTN_HOV_OFF="#e74c3c"
STAR_ON="#f1c40f"; STAR_OFF="#444444"
TAB_ACT="#1f1f1f"; TAB_INACT="#111111"; TAB_FG_ACT="#eeeeee"; TAB_FG_INACT="#666666"
FONT="Segoe UI"; FONT_BOLD="Segoe UI Semibold"

SETTINGS_FILE = os.path.join(os.path.expanduser("~"), ".adaptor_switcher.json")
LEGACY_FAV    = os.path.join(os.path.expanduser("~"), ".adaptor_switcher_favs.json")
NAME_MAX = 18
AUTO_INTERVAL = 3000
PING_INTERVAL = 4
PING_TARGET = "8.8.8.8"

DNS_PRESETS = [
    ("Automatic (DHCP)", None),
    ("Cloudflare",       ["1.1.1.1", "1.0.0.1"]),
    ("Google",           ["8.8.8.8", "8.8.4.4"]),
    ("Quad9",            ["9.9.9.9", "149.112.112.112"]),
    ("OpenDNS",          ["208.67.222.222", "208.67.220.220"]),
    ("AdGuard",          ["94.140.14.14", "94.140.15.15"]),
    ("Shecan (IR)",      ["178.22.122.100", "185.51.200.2"]),
    ("Electro (IR)",     ["78.157.42.100", "78.157.42.101"]),
]
CUSTOM_LABEL = "Custom\u2026"
ADD_LABEL    = "+ New\u2026"


# ─── Tooltip ──────────────────────────────────────────────────────────────────
class Tooltip:
    def __init__(self, w, t):
        self.w, self.t, self._tip = w, t, None
        w.bind("<Enter>", self._s); w.bind("<Leave>", self._h)
    def _s(self, e=None):
        if self._tip or not self.t: return
        x = self.w.winfo_rootx()
        y = self.w.winfo_rooty() + self.w.winfo_height() + 4
        self._tip = tw = tk.Toplevel(self.w)
        tw.overrideredirect(True); tw.attributes("-topmost", True)
        tk.Label(tw, text=self.t, bg="#222", fg=WHITE,
                 font=(FONT, 9), padx=8, pady=4).pack()
        tw.geometry(f"+{x}+{y}")
    def _h(self, e=None):
        if self._tip: self._tip.destroy(); self._tip = None


# ─── Settings ─────────────────────────────────────────────────────────────────
_DEF = {
    "favorites":       [],
    "custom_dns":      ["", ""],     # legacy single-custom (kept for migration)
    "custom_dns_list": [],           # [{"name": "...", "servers": ["1.2.3.4","..."]}]
    "auto_refresh":    False,
}

def load_settings():
    s = dict(_DEF)
    try:
        with open(SETTINGS_FILE) as f:
            d = json.load(f)
            if isinstance(d, dict):
                s.update({k: d[k] for k in _DEF if k in d})
    except Exception:
        try:
            with open(LEGACY_FAV) as f:
                s["favorites"] = json.load(f)
        except Exception:
            pass
    # Migrate single legacy custom_dns -> a named entry in the list (once)
    if not s.get("custom_dns_list"):
        leg = s.get("custom_dns") or []
        leg = [x for x in leg if isinstance(x, str) and x.strip()]
        if leg:
            s["custom_dns_list"] = [{"name": "My DNS", "servers": leg}]
    return s

def save_settings(s):
    try:
        with open(SETTINGS_FILE, "w") as f: json.dump(s, f)
    except Exception:
        pass


# ─── Tray icon image ──────────────────────────────────────────────────────────
def _icon_img():
    img = Image.new("RGBA", (64, 64), (13, 13, 13, 255))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([4, 4, 60, 60], radius=12, fill="#0d0d0d",
                        outline="#2ecc71", width=3)
    d.text((19, 18), "AS", fill="#2ecc71")
    return img


# ─── Widget App ───────────────────────────────────────────────────────────────
class Widget(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Adaptor Switcher")
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.95)
        self.configure(bg=BG)
        self._ww, self._wh = 340, 520
        self._place()
        self._dx = self._dy = 0
        self._adapters = []
        self._busy = set()
        self._settings = load_settings()
        self._favorites = set(self._settings.get("favorites", []))
        self._tab = "favorites"
        self._auto = self._settings.get("auto_refresh", False)
        self._auto_id = None
        self._ping = {}
        self._rate = {}
        self._prev_io = {}
        self._tray = None
        self._dns_widgets = {}
        self._stop = False
        self._cards = {}          # name -> dict of widget refs + state
        self._card_order = []     # current visual order of card names
        self._empty_lbl = None
        self._dns_rows = {}       # adapter name -> dns row widgets
        self._dns_empty = None
        self._selected_preset_label = "Cloudflare"
        self._dns_speeds = {}     # preset label -> latency ms (None = failed)
        self._dns_canvas = None   # set in _build_dns_panel

        threading.Thread(target=refresh_desc_cache, daemon=True).start()

        self._build_header()
        self._build_tabs()
        self._build_scroll()
        self._build_dns_panel()
        self._dns_panel.pack_forget()

        self.refresh()
        self._start_loops()
        if self._auto:
            self._auto_tick()

    def _place(self):
        sw = self.winfo_screenwidth(); sh = self.winfo_screenheight()
        self.geometry(f"{self._ww}x{self._wh}+{sw - self._ww - 20}+{sh - self._wh - 60}")

    # ── Header ────────────────────────────────────────────────────────────
    def _build_header(self):
        h = tk.Frame(self, bg="#111", height=32); h.pack(fill="x"); h.pack_propagate(False)
        t = tk.Label(h, text=" \u26a1 Adaptor Switcher", bg="#111", fg=WHITE,
                     font=(FONT_BOLD, 11), anchor="w")
        t.pack(side="left", padx=6)

        def add(txt, hov, cb):
            l = tk.Label(h, text=txt, bg="#111", fg=GRAY, font=(FONT, 11), cursor="hand2")
            l.pack(side="right", padx=1)
            l.bind("<Button-1>", lambda e: cb())
            l.bind("<Enter>", lambda e: l.config(fg=hov))
            l.bind("<Leave>", lambda e: l.config(fg=GRAY))
            return l

        add(" \u2715 ", RED, self._quit)
        if _HAS_TRAY:
            mb = add(" \u2013 ", BLUE, self._to_tray)
            Tooltip(mb, "Minimize to tray")
        rb = add(" \u21bb ", GREEN, self.refresh)
        Tooltip(rb, "Refresh")

        self._auto_lbl = tk.Label(h, text="\u25cf" if self._auto else "\u25cb",
                                  bg="#111", fg=GREEN if self._auto else GRAY,
                                  font=(FONT, 10), cursor="hand2")
        self._auto_lbl.pack(side="right", padx=(0, 2))
        self._auto_lbl.bind("<Button-1>", lambda e: self._toggle_auto())
        Tooltip(self._auto_lbl, "Auto-refresh (live polling)")

        for w in (h, t):
            w.bind("<Button-1>", self._ds)
            w.bind("<B1-Motion>", self._dm)

    # ── Tabs ──────────────────────────────────────────────────────────────
    def _build_tabs(self):
        b = tk.Frame(self, bg="#111", height=28); b.pack(fill="x"); b.pack_propagate(False)
        def mk(txt, key):
            l = tk.Label(b, text=txt, bg=TAB_INACT, fg=TAB_FG_INACT,
                         font=(FONT_BOLD, 9), cursor="hand2", padx=10, pady=4)
            l.pack(side="left")
            l.bind("<Button-1>", lambda e, k=key: self._switch_tab(k))
            return l
        self._tab_fav = mk("\u2605 Favorites", "favorites")
        self._tab_all = mk("\u2261 All", "all")
        self._tab_dns = mk("\u2699 DNS", "dns")
        tk.Frame(self, bg=DIM, height=1).pack(fill="x")
        self._update_tabs()

    def _update_tabs(self):
        for k, btn in (("favorites", self._tab_fav), ("all", self._tab_all), ("dns", self._tab_dns)):
            if k == self._tab:
                btn.config(bg=TAB_ACT, fg=TAB_FG_ACT)
            else:
                btn.config(bg=TAB_INACT, fg=TAB_FG_INACT)

    def _switch_tab(self, k):
        self._tab = k
        self._update_tabs()
        if k == "dns":
            self._scroll_outer.pack_forget()
            self._dns_panel.pack(fill="both", expand=True, padx=0, pady=(4, 4))
            self._refresh_dns_panel()
        else:
            self._dns_panel.pack_forget()
            self._scroll_outer.pack(fill="both", expand=True, padx=0, pady=(4, 4))
            self._render(self._adapters)

    # ── Scroll area ───────────────────────────────────────────────────────
    def _build_scroll(self):
        o = tk.Frame(self, bg=BG); o.pack(fill="both", expand=True, padx=0, pady=(4, 4))
        self._scroll_outer = o
        self._canvas = tk.Canvas(o, bg=BG, bd=0, highlightthickness=0)
        self._sb = tk.Scrollbar(o, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._sb.set)
        self._sb.pack(side="right", fill="y")
        self._canvas.pack(side="left", fill="both", expand=True)
        self._inner = tk.Frame(self._canvas, bg=BG)
        self._cwin = self._canvas.create_window((0, 0), window=self._inner, anchor="nw")
        self._inner.bind("<Configure>", self._on_inner)
        self._canvas.bind("<Configure>", self._on_canvas)
        # Global wheel — dispatcher routes to whichever canvas is visible
        self.bind_all("<MouseWheel>", self._on_wheel)

    def _on_inner(self, e):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        ch = self._inner.winfo_reqheight(); cnh = self._canvas.winfo_height()
        if ch <= cnh: self._sb.pack_forget()
        else: self._sb.pack(side="right", fill="y")

    def _on_canvas(self, e):
        self._canvas.itemconfig(self._cwin, width=e.width)

    def _on_wheel(self, e):
        delta = int(-1 * (e.delta / 120))
        if self._tab == "dns" and self._dns_canvas is not None:
            try:
                self._dns_canvas.yview_scroll(delta, "units"); return
            except Exception:
                pass
        try:
            self._canvas.yview_scroll(delta, "units")
        except Exception:
            pass

    # ── Drag ──────────────────────────────────────────────────────────────
    def _ds(self, e):
        self._dx = e.x_root - self.winfo_x(); self._dy = e.y_root - self.winfo_y()
    def _dm(self, e):
        self.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    # ── Refresh ───────────────────────────────────────────────────────────
    def refresh(self):
        def work():
            data = fetch_all()
            data.sort(key=lambda a: (0 if a.get("Status") == "Up" else 1, a.get("Name", "")))
            self.after(0, lambda: self._on_data(data))
        threading.Thread(target=work, daemon=True).start()

    def _on_data(self, data):
        # update IO rates
        now = time.time()
        for a in data:
            n = a["Name"]; bs = a.get("BS", 0); br = a.get("BR", 0)
            prev = self._prev_io.get(n)
            if prev:
                dt = max(now - prev[2], 0.001)
                self._rate[n] = (max(0, (bs - prev[0]) / dt), max(0, (br - prev[1]) / dt))
            self._prev_io[n] = (bs, br, now)
        self._adapters = data
        if self._tab != "dns":
            self._render(data)
        else:
            self._refresh_dns_panel()

    def _render(self, adapters):
        if self._tab == "favorites":
            visible = [a for a in adapters if a.get("Name") in self._favorites]
        else:
            visible = adapters
        visible_names = [a["Name"] for a in visible]
        visible_set = set(visible_names)

        # Destroy cards no longer visible
        for n in list(self._cards.keys()):
            if n not in visible_set:
                try: self._cards[n]["frame"].destroy()
                except Exception: pass
                del self._cards[n]
                if n in self._card_order:
                    self._card_order.remove(n)

        # Empty-state placeholder
        if not visible:
            if self._empty_lbl is None:
                msg = ("No favorites yet.\nClick \u2606 on any adapter\nin the All tab to pin it here."
                       if self._tab == "favorites" else "No adapters found.")
                self._empty_lbl = tk.Label(self._inner, text=msg, bg=BG, fg=GRAY,
                                           font=(FONT, 9), justify="center")
                self._empty_lbl.pack(pady=30)
        else:
            if self._empty_lbl is not None:
                try: self._empty_lbl.destroy()
                except Exception: pass
                self._empty_lbl = None

        # Create new cards / update existing in place
        for a in visible:
            n = a["Name"]
            if n not in self._cards:
                self._make_card(a)
            else:
                self._update_card(a)

        # Reorder only if order actually changed
        if visible_names != self._card_order:
            for n in visible_names:
                if n in self._cards:
                    self._cards[n]["frame"].pack_forget()
            for n in visible_names:
                if n in self._cards:
                    self._cards[n]["frame"].pack(fill="x", padx=6, pady=2)
            self._card_order = list(visible_names)

        # Tab counts
        fav = sum(1 for a in adapters if a.get("Name") in self._favorites)
        self._tab_fav.config(text=f"\u2605 Favorites ({fav})")
        self._tab_all.config(text=f"\u2261 All ({len(adapters)})")

    def _toggle_fav(self, name):
        if name in self._favorites: self._favorites.discard(name)
        else: self._favorites.add(name)
        self._settings["favorites"] = list(self._favorites)
        save_settings(self._settings)
        self._render(self._adapters)

    def _make_card(self, a):
        name = a.get("Name", "?")
        is_up = a.get("Status", "") == "Up"
        cbg = CARD_UP if is_up else CARD_DN

        card = tk.Frame(self._inner, bg=cbg, bd=0, highlightthickness=1,
                        highlightbackground=DIM)
        card.pack(fill="x", padx=6, pady=2)

        top = tk.Frame(card, bg=cbg); top.pack(fill="x", padx=8, pady=(6, 0))

        star = tk.Label(top, text="\u2606", fg=STAR_OFF, bg=cbg,
                        font=(FONT, 10), cursor="hand2")
        star.pack(side="left", padx=(0, 4))

        dot = tk.Label(top, text="\u2b24", fg=GREEN if is_up else RED,
                       bg=cbg, font=(FONT, 7))
        dot.pack(side="left", padx=(0, 6))

        disp = name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "\u2026"
        nl = tk.Label(top, text=disp, fg=WHITE, bg=cbg,
                      font=(FONT_BOLD, 11), anchor="w")
        nl.pack(side="left")
        if len(name) > NAME_MAX:
            Tooltip(nl, name)

        btn = tk.Label(top, text=" OFF ", fg=WHITE, bg=BTN_OFF,
                       font=(FONT_BOLD, 9), cursor="hand2", padx=6, pady=1)
        btn.pack(side="right")

        desc_lbl = tk.Label(card, text="", fg=GRAY, bg=cbg,
                            font=(FONT, 8), anchor="w")
        # Packed only if desc present (handled in update)

        detail_lbl = tk.Label(card, text="", fg=YELLOW, bg=cbg,
                              font=(FONT, 8), anchor="w")
        # Always packed when there's content

        stats_lbl = tk.Label(card, text="", fg=BLUE, bg=cbg,
                             font=(FONT, 8), anchor="w")
        # Packed only when adapter is up

        spacer = tk.Frame(card, bg=cbg, height=5)
        # Packed only when adapter is down (replaces stats line)

        state = {"name": name, "is_up": None, "is_fav": None,
                 "busy": None, "cbg": cbg}

        # Bindings (read live state from `state` dict so they don't go stale)
        star.bind("<Button-1>", lambda e, n=name: self._toggle_fav(n))
        star.bind("<Enter>", lambda e, s=star: s.config(fg=STAR_ON))
        star.bind("<Leave>", lambda e, s=star, st=state: s.config(
            fg=STAR_ON if st["is_fav"] else STAR_OFF))

        def on_btn_click(e, n=name, st=state):
            if st["busy"]: return
            self._do_toggle(n, st["is_up"])
        def on_btn_enter(e, b=btn, st=state):
            if st["busy"]: return
            b.config(bg=BTN_HOV_ON if st["is_up"] else BTN_HOV_OFF)
        def on_btn_leave(e, b=btn, st=state):
            if st["busy"]: return
            b.config(bg=BTN_ON if st["is_up"] else BTN_OFF)
        btn.bind("<Button-1>", on_btn_click)
        btn.bind("<Enter>", on_btn_enter)
        btn.bind("<Leave>", on_btn_leave)

        self._cards[name] = {
            "frame": card, "top": top,
            "star": star, "dot": dot, "name_lbl": nl, "btn": btn,
            "desc": desc_lbl, "detail": detail_lbl,
            "stats": stats_lbl, "spacer": spacer,
            "state": state,
        }
        self._update_card(a)

    def _update_card(self, a):
        name = a.get("Name", "?")
        c = self._cards.get(name)
        if not c: return
        st = c["state"]
        is_up  = a.get("Status", "") == "Up"
        is_fav = name in self._favorites
        busy   = name in self._busy
        cbg    = CARD_UP if is_up else CARD_DN

        # Card background flip when status changes
        if st["is_up"] != is_up:
            for w in (c["frame"], c["top"], c["star"], c["dot"], c["name_lbl"],
                      c["desc"], c["detail"], c["stats"], c["spacer"]):
                try: w.config(bg=cbg)
                except Exception: pass
            try: c["dot"].config(fg=GREEN if is_up else RED)
            except Exception: pass
            st["cbg"] = cbg

        # Star
        if st["is_fav"] != is_fav:
            c["star"].config(text="\u2605" if is_fav else "\u2606",
                             fg=STAR_ON if is_fav else STAR_OFF)

        # Toggle button
        if st["is_up"] != is_up or st["busy"] != busy:
            bt = "..." if busy else ("ON" if is_up else "OFF")
            c["btn"].config(
                text=f" {bt} ",
                bg=BTN_ON if is_up else BTN_OFF,
                cursor="" if busy else "hand2",
            )

        st["is_up"], st["is_fav"], st["busy"] = is_up, is_fav, busy

        # Description (constant per adapter, but cheap to keep in sync)
        desc = a.get("Desc", "")
        if desc:
            if c["desc"].cget("text") != desc:
                c["desc"].config(text=desc)
            if not c["desc"].winfo_ismapped():
                c["desc"].pack(fill="x", padx=26)
        else:
            if c["desc"].winfo_ismapped():
                c["desc"].pack_forget()

        # Detail line
        speed = a.get("Speed", ""); ipv4 = a.get("IPv4", "")
        parts = []
        if is_up and speed: parts.append(speed)
        if is_up and ipv4:  parts.append(ipv4)
        if not is_up:       parts.append("Disabled")
        new_detail = "  \u00b7  ".join(parts)
        if new_detail:
            if c["detail"].cget("text") != new_detail:
                c["detail"].config(text=new_detail, fg=YELLOW if is_up else RED)
            if not c["detail"].winfo_ismapped():
                c["detail"].pack(fill="x", padx=26)
        else:
            if c["detail"].winfo_ismapped():
                c["detail"].pack_forget()

        # Stats line (ping + rates + totals)
        if is_up:
            ping_v = self._ping.get(name)
            ping_txt = f"{ping_v}ms" if isinstance(ping_v, int) else "\u2026"
            up_bps, dn_bps = self._rate.get(name, (0, 0))
            tot_up = a.get("BS", 0); tot_dn = a.get("BR", 0)
            stats = (f"\u25c9 {ping_txt}   "
                     f"\u2193 {fmt_bytes(dn_bps)}/s  \u2191 {fmt_bytes(up_bps)}/s   "
                     f"({fmt_bytes(tot_dn)} / {fmt_bytes(tot_up)})")
            if c["stats"].cget("text") != stats:
                c["stats"].config(text=stats)
            if not c["stats"].winfo_ismapped():
                c["stats"].pack(fill="x", padx=26, pady=(0, 5))
            if c["spacer"].winfo_ismapped():
                c["spacer"].pack_forget()
        else:
            if c["stats"].winfo_ismapped():
                c["stats"].pack_forget()
            if not c["spacer"].winfo_ismapped():
                c["spacer"].pack()

    def _do_toggle(self, name, is_up):
        self._busy.add(name)
        self._render(self._adapters)
        def work():
            toggle_adapter(name, is_up)
            self._busy.discard(name)
            time.sleep(0.6)
            threading.Thread(target=refresh_desc_cache, daemon=True).start()
            self.after(0, self.refresh)
        threading.Thread(target=work, daemon=True).start()

    # ── DNS Panel ─────────────────────────────────────────────────────────
    def _build_dns_panel(self):
        # Scrollable container
        outer = tk.Frame(self, bg=BG)
        self._dns_panel = outer
        canvas = tk.Canvas(outer, bg=BG, bd=0, highlightthickness=0)
        sb = tk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        canvas.pack(side="left", fill="both", expand=True)
        self._dns_canvas = canvas
        self._dns_sb = sb

        p = tk.Frame(canvas, bg=BG)
        cwin = canvas.create_window((0, 0), window=p, anchor="nw")

        def _on_p_cfg(e):
            canvas.configure(scrollregion=canvas.bbox("all"))
            # show/hide scrollbar
            if p.winfo_reqheight() <= canvas.winfo_height():
                sb.pack_forget()
            else:
                sb.pack(side="right", fill="y")
        def _on_c_cfg(e):
            canvas.itemconfig(cwin, width=e.width)
        p.bind("<Configure>", _on_p_cfg)
        canvas.bind("<Configure>", _on_c_cfg)

        tk.Label(p, text="DNS Switcher", bg=BG, fg=WHITE,
                 font=(FONT_BOLD, 11), anchor="w").pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(p, text="Pick a preset, then Apply per adapter.",
                 bg=BG, fg=GRAY, font=(FONT, 8), anchor="w",
                 wraplength=320, justify="left").pack(fill="x", padx=12)

        # Dropdown + Speed-test row
        toprow = tk.Frame(p, bg=BG); toprow.pack(fill="x", padx=12, pady=(8, 2))
        tk.Label(toprow, text="Preset:", bg=BG, fg=GRAY, font=(FONT, 9)).pack(side="left")

        self._dns_mb_menu = tk.Menu(toprow, tearoff=0,
                                    bg="#1a1a1a", fg=WHITE,
                                    activebackground=BTN_ON, activeforeground=WHITE,
                                    bd=0)
        # Custom Label-based dropdown trigger (Menubutton is unreliable on
        # overrideredirect windows — its menu can fail to open due to focus
        # issues). We pop the menu manually with tk_popup.
        self._dns_mb = tk.Label(
            toprow, text="Cloudflare  \u25be", bg="#1a1a1a", fg=WHITE,
            font=(FONT_BOLD, 9), cursor="hand2", relief="flat",
            padx=10, pady=3, anchor="w",
            highlightthickness=1, highlightbackground=DIM,
        )
        self._dns_mb.pack(side="left", fill="x", expand=True, padx=(6, 6))
        self._dns_mb.bind("<Button-1>", self._open_preset_menu)
        self._dns_mb.bind("<Enter>", lambda e: self._dns_mb.config(bg="#222"))
        self._dns_mb.bind("<Leave>", lambda e: self._dns_mb.config(bg="#1a1a1a"))

        self._dns_speed_btn = tk.Label(
            toprow, text=" \u26a1 Test ", fg=WHITE, bg=BLUE,
            font=(FONT_BOLD, 9), cursor="hand2", padx=8, pady=2,
        )
        self._dns_speed_btn.pack(side="left")
        self._dns_speed_btn.bind("<Button-1>", lambda e: self._speed_test_all())
        self._dns_speed_btn.bind("<Enter>", lambda e: self._dns_speed_btn.config(bg="#2980b9"))
        self._dns_speed_btn.bind("<Leave>", lambda e: self._dns_speed_btn.config(bg=BLUE))
        Tooltip(self._dns_speed_btn, "Speed-test all DNS presets")

        # Compatibility shim: the rest of the code expects self._dns_grid to exist
        # for placement of the editor frame. We use this as an invisible anchor.
        self._dns_grid = tk.Frame(p, bg=BG, height=0)
        self._dns_grid.pack(fill="x", padx=0)
        self._dns_preset_btns = {}

        # Custom / Add inline editor (one form does both jobs)
        self._dns_custom_frame = tk.Frame(p, bg=BG)
        ef = tk.Frame(self._dns_custom_frame, bg=BG); ef.pack(fill="x", padx=12, pady=(0, 2))
        self._dns_name_lbl = tk.Label(ef, text="Name:", bg=BG, fg=GRAY, font=(FONT, 9))
        self._dns_name_e = tk.Entry(ef, bg="#1a1a1a", fg=WHITE,
                                    insertbackground=WHITE, relief="flat", width=12,
                                    font=(FONT, 9))
        ef2 = tk.Frame(self._dns_custom_frame, bg=BG); ef2.pack(fill="x", padx=12, pady=(2, 0))
        tk.Label(ef2, text="DNS 1:", bg=BG, fg=GRAY, font=(FONT, 9)).pack(side="left")
        self._dns_e1 = tk.Entry(ef2, bg="#1a1a1a", fg=WHITE,
                                insertbackground=WHITE, relief="flat", width=14, font=(FONT, 9))
        self._dns_e1.pack(side="left", padx=(4, 6))
        tk.Label(ef2, text="DNS 2:", bg=BG, fg=GRAY, font=(FONT, 9)).pack(side="left")
        self._dns_e2 = tk.Entry(ef2, bg="#1a1a1a", fg=WHITE,
                                insertbackground=WHITE, relief="flat", width=14, font=(FONT, 9))
        self._dns_e2.pack(side="left", padx=(4, 0))

        ef3 = tk.Frame(self._dns_custom_frame, bg=BG); ef3.pack(fill="x", padx=12, pady=(4, 0))
        self._dns_save_btn = tk.Label(ef3, text=" Save ", fg=WHITE, bg=BTN_ON,
                                      font=(FONT_BOLD, 9), cursor="hand2", padx=6, pady=1)
        self._dns_save_btn.pack(side="left")
        self._dns_save_btn.bind("<Button-1>", lambda e: self._save_custom_preset())
        self._dns_save_btn.bind("<Enter>", lambda e: self._dns_save_btn.config(bg=BTN_HOV_ON))
        self._dns_save_btn.bind("<Leave>", lambda e: self._dns_save_btn.config(bg=BTN_ON))
        self._dns_save_hint = tk.Label(ef3, text="(name + 1+ DNS, then Save)",
                                       bg=BG, fg=GRAY, font=(FONT, 8))
        self._dns_save_hint.pack(side="left", padx=8)

        # Saved DNS list (only shown when there are saved entries)
        self._dns_saved_header = tk.Label(p, text="Saved DNS", bg=BG, fg=WHITE,
                                          font=(FONT_BOLD, 10), anchor="w")
        self._dns_saved_list = tk.Frame(p, bg=BG)

        # Adapter list
        tk.Label(p, text="Adapters", bg=BG, fg=WHITE,
                 font=(FONT_BOLD, 10), anchor="w").pack(fill="x", padx=12, pady=(8, 2))
        self._dns_list = tk.Frame(p, bg=BG)
        self._dns_list.pack(fill="both", expand=True, padx=6)

        # Status line
        self._dns_status = tk.Label(p, text="", bg=BG, fg=GRAY,
                                    font=(FONT, 8), anchor="w")
        self._dns_status.pack(fill="x", padx=12, pady=(4, 6))

        self._build_preset_menu()
        self._build_saved_list()
        self._select_preset("Cloudflare")

    # ── Preset grid (built-in + saved customs + Custom + + New) ──────────
    def _all_preset_entries(self):
        """Returns list of (label, kind, value).
        kind: 'builtin' | 'user' | 'custom' | 'add'"""
        entries = [(lb, "builtin", val) for lb, val in DNS_PRESETS]
        for c in self._settings.get("custom_dns_list", []):
            entries.append((c.get("name", "DNS"), "user", list(c.get("servers", []))))
        entries.append((CUSTOM_LABEL, "custom", None))
        entries.append((ADD_LABEL,    "add",    None))
        return entries

    def _menu_label_for(self, label, kind, val):
        """Build the menu item label including speed (if known) and server preview."""
        if kind in ("custom", "add"):
            return label
        ms = self._dns_speeds.get(label, "?")
        if isinstance(ms, int):
            tag = f"{ms} ms"
        elif ms is None:
            tag = "fail"
        else:
            tag = "—"
        if kind == "builtin" and val is None:
            return f"{label}   [{tag}]"
        return f"{label}   [{tag}]"

    def _ordered_preset_entries(self):
        """Order presets by speed (fastest first), keeping special items last."""
        regular = []
        for lb, kind, val in self._all_preset_entries():
            if kind in ("custom", "add"):
                continue
            regular.append((lb, kind, val))

        def sort_key(e):
            lb, kind, val = e
            ms = self._dns_speeds.get(lb)
            # Untested -> after tested; failed -> last
            if isinstance(ms, int):
                return (0, ms, lb)
            if ms is None and lb in self._dns_speeds:
                return (2, 0, lb)
            return (1, 0, lb)
        regular.sort(key=sort_key)
        regular.append((CUSTOM_LABEL, "custom", None))
        regular.append((ADD_LABEL,    "add",    None))
        return regular

    def _build_preset_menu(self):
        m = self._dns_mb_menu
        m.delete(0, "end")
        # Reset registry too (used by _current_dns_servers et al.)
        self._dns_preset_btns.clear()
        prev_kind = None
        for label, kind, val in self._ordered_preset_entries():
            if prev_kind is not None and kind != prev_kind and (kind in ("custom", "add") or prev_kind in ("custom", "add")):
                m.add_separator()
            m.add_command(label=self._menu_label_for(label, kind, val),
                          command=lambda lb=label: self._select_preset(lb))
            self._dns_preset_btns[label] = (None, kind, val)
            prev_kind = kind
        # update visible button text for current selection
        self._refresh_menubutton_text()

    def _refresh_menubutton_text(self):
        sel = self._selected_preset_label
        info = self._dns_preset_btns.get(sel)
        if info:
            kind, val = info[1], info[2]
            txt = self._menu_label_for(sel, kind, val)
        else:
            txt = sel
        self._dns_mb.config(text=f"{txt}  \u25be")

    def _open_preset_menu(self, event=None):
        try:
            # Position menu just below the dropdown trigger
            x = self._dns_mb.winfo_rootx()
            y = self._dns_mb.winfo_rooty() + self._dns_mb.winfo_height()
            self._dns_mb_menu.tk_popup(x, y)
        finally:
            self._dns_mb_menu.grab_release()

    def _build_saved_list(self):
        for w in self._dns_saved_list.winfo_children():
            w.destroy()
        saved = self._settings.get("custom_dns_list", [])
        if not saved:
            if self._dns_saved_header.winfo_ismapped():
                self._dns_saved_header.pack_forget()
            if self._dns_saved_list.winfo_ismapped():
                self._dns_saved_list.pack_forget()
            return
        if not self._dns_saved_header.winfo_ismapped():
            self._dns_saved_header.pack(fill="x", padx=12, pady=(8, 2),
                                        before=self._dns_list.master if False else None)
        # safer: re-pack before adapters area by matching previous order via 'before'
        # but our pack order already places adapters after; just pack now:
        if not self._dns_saved_list.winfo_ismapped():
            self._dns_saved_list.pack(fill="x", padx=10, pady=(0, 4))
        for c in saved:
            row = tk.Frame(self._dns_saved_list, bg="#1a1a1a",
                           highlightthickness=1, highlightbackground=DIM)
            row.pack(fill="x", padx=2, pady=2)
            servers = ", ".join(c.get("servers", [])) or "—"
            tk.Label(row, text=c.get("name", "?"), bg="#1a1a1a", fg=WHITE,
                     font=(FONT_BOLD, 9), anchor="w").pack(side="left", padx=(8, 4), pady=4)
            tk.Label(row, text=servers, bg="#1a1a1a", fg=GRAY,
                     font=(FONT, 8), anchor="w").pack(side="left", padx=(0, 4), pady=4)
            x = tk.Label(row, text=" \u2715 ", bg="#1a1a1a", fg=GRAY,
                         font=(FONT_BOLD, 10), cursor="hand2")
            x.pack(side="right", padx=4)
            x.bind("<Button-1>", lambda e, name=c.get("name", ""): self._delete_custom_preset(name))
            x.bind("<Enter>", lambda e, w=x: w.config(fg=RED))
            x.bind("<Leave>", lambda e, w=x: w.config(fg=GRAY))

    def _select_preset(self, label):
        self._selected_preset_label = label
        info = self._dns_preset_btns.get(label)
        kind = info[1] if info else "builtin"
        self._refresh_menubutton_text()
        # Editor visibility
        if kind in ("custom", "add"):
            if kind == "add":
                self._dns_name_lbl.pack(side="left")
                self._dns_name_e.pack(side="left", padx=(4, 0))
                self._dns_save_btn.config(text=" Save ")
                self._dns_save_hint.config(text="(name + 1+ DNS, then Save)")
            else:
                self._dns_name_lbl.pack_forget()
                self._dns_name_e.pack_forget()
                self._dns_save_btn.config(text=" Apply only ")
                self._dns_save_hint.config(text="(use the Apply button on an adapter)")
            if not self._dns_custom_frame.winfo_ismapped():
                self._dns_custom_frame.pack(fill="x", pady=(2, 0),
                                            after=self._dns_grid)
        else:
            if self._dns_custom_frame.winfo_ismapped():
                self._dns_custom_frame.pack_forget()

    def _speed_test_all(self):
        targets = []
        for label, kind, val in self._all_preset_entries():
            if kind in ("custom", "add"):
                continue
            if not val or not isinstance(val, list) or not val[0]:
                continue
            targets.append((label, val[0]))
        if not targets:
            return
        self._dns_status.config(text=f"Testing {len(targets)} DNS servers\u2026", fg=YELLOW)
        self._dns_speed_btn.config(text=" \u26a1 \u2026 ")

        remaining = {"n": len(targets)}
        def run_one(label, server):
            ms = dns_query_time(server, host="example.com", timeout=2.0)
            self._dns_speeds[label] = ms
            def done():
                remaining["n"] -= 1
                # Rebuild menu with new ordering each time a result lands
                self._build_preset_menu()
                if remaining["n"] <= 0:
                    self._dns_speed_btn.config(text=" \u26a1 Test ")
                    fastest = None
                    for lb, m in self._dns_speeds.items():
                        if isinstance(m, int) and (fastest is None or m < fastest[1]):
                            fastest = (lb, m)
                    if fastest:
                        self._dns_status.config(
                            text=f"\u2713 Fastest: {fastest[0]} ({fastest[1]} ms)",
                            fg=GREEN)
                    else:
                        self._dns_status.config(text="\u2717 No DNS replied.", fg=RED)
            self.after(0, done)
        for label, server in targets:
            threading.Thread(target=run_one, args=(label, server), daemon=True).start()

    def _current_dns_servers(self):
        """Resolve currently-selected preset to a server list (or None for DHCP)."""
        label = self._selected_preset_label
        info = self._dns_preset_btns.get(label)
        if not info:
            return None
        btn, kind, val = info
        if kind == "builtin":
            return val          # list or None
        if kind == "user":
            return list(val) if val else None
        if kind == "custom":
            a = self._dns_e1.get().strip()
            b = self._dns_e2.get().strip()
            servers = [x for x in (a, b) if x]
            return servers if servers else None
        return None             # 'add' shouldn't be applied

    # ── Save / delete custom presets ─────────────────────────────────────
    def _save_custom_preset(self):
        label = self._selected_preset_label
        info = self._dns_preset_btns.get(label)
        kind = info[1] if info else "builtin"
        a = self._dns_e1.get().strip()
        b = self._dns_e2.get().strip()
        servers = [x for x in (a, b) if x]
        if not servers:
            self._dns_status.config(text="\u2717 Enter at least one DNS address.", fg=RED)
            return

        if kind == "add":
            name = self._dns_name_e.get().strip()
            if not name:
                self._dns_status.config(text="\u2717 Enter a name for the preset.", fg=RED)
                return
            existing = self._settings.get("custom_dns_list", [])
            # Replace if same name, else append
            existing = [c for c in existing if c.get("name") != name]
            existing.append({"name": name, "servers": servers})
            self._settings["custom_dns_list"] = existing
            save_settings(self._settings)
            self._dns_status.config(text=f"\u2713 Saved \u201c{name}\u201d", fg=GREEN)
            self._dns_name_e.delete(0, "end")
            self._dns_e1.delete(0, "end")
            self._dns_e2.delete(0, "end")
            self._build_preset_menu()
            self._build_saved_list()
            self._select_preset(name)
        else:
            self._dns_status.config(text="Pick \u201c+ New\u2026\u201d to save a preset, or use Apply on a row.", fg=GRAY)

    def _delete_custom_preset(self, label):
        if not messagebox.askyesno("Delete DNS preset",
                                   f"Delete saved DNS preset \u201c{label}\u201d?",
                                   parent=self):
            return
        lst = [c for c in self._settings.get("custom_dns_list", [])
               if c.get("name") != label]
        self._settings["custom_dns_list"] = lst
        save_settings(self._settings)
        if self._selected_preset_label == label:
            self._selected_preset_label = "Cloudflare"
        self._build_preset_menu()
        self._build_saved_list()
        self._select_preset(self._selected_preset_label)
        self._dns_status.config(text=f"\u2713 Deleted \u201c{label}\u201d", fg=GREEN)

    # ── Adapter rows (incremental, no flicker) ───────────────────────────
    def _refresh_dns_panel(self):
        ups = [a for a in self._adapters if a.get("Status") == "Up"]
        up_names = {a["Name"] for a in ups}

        # Remove rows for adapters that disappeared / went down
        for n in list(self._dns_rows.keys()):
            if n not in up_names:
                try: self._dns_rows[n]["row"].destroy()
                except Exception: pass
                del self._dns_rows[n]

        # Empty placeholder
        if not ups:
            if self._dns_empty is None:
                self._dns_empty = tk.Label(self._dns_list, text="No active adapters.",
                                           bg=BG, fg=GRAY, font=(FONT, 9))
                self._dns_empty.pack(pady=20)
        else:
            if self._dns_empty is not None:
                try: self._dns_empty.destroy()
                except Exception: pass
                self._dns_empty = None

        # Add rows for new adapters (does NOT touch existing ones)
        for a in ups:
            if a["Name"] not in self._dns_rows:
                self._make_dns_row(a)

    def _make_dns_row(self, a):
        name = a.get("Name", "?")
        row = tk.Frame(self._dns_list, bg=CARD_UP, highlightthickness=1,
                       highlightbackground=DIM)
        row.pack(fill="x", padx=4, pady=2)

        top = tk.Frame(row, bg=CARD_UP); top.pack(fill="x", padx=8, pady=(6, 2))
        disp = name if len(name) <= NAME_MAX else name[:NAME_MAX - 1] + "\u2026"
        tk.Label(top, text=disp, fg=WHITE, bg=CARD_UP,
                 font=(FONT_BOLD, 10), anchor="w").pack(side="left")

        ap = tk.Label(top, text=" Apply ", fg=WHITE, bg=BTN_ON,
                      font=(FONT_BOLD, 9), cursor="hand2", padx=8, pady=1)
        ap.pack(side="right")
        ap.bind("<Button-1>", lambda e, n=name: self._apply_dns(n))
        ap.bind("<Enter>", lambda e, b=ap: b.config(bg=BTN_HOV_ON))
        ap.bind("<Leave>", lambda e, b=ap: b.config(bg=BTN_ON))

        cur_lbl = tk.Label(row, text="current: \u2026", fg=GRAY, bg=CARD_UP,
                           font=(FONT, 8), anchor="w")
        cur_lbl.pack(fill="x", padx=10, pady=(0, 6))

        self._dns_rows[name] = {"row": row, "current": cur_lbl}
        self._fetch_current_dns(name)

    def _fetch_current_dns(self, name):
        def work():
            servers = get_dns(name)
            txt = "current: " + (", ".join(servers) if servers else "Automatic (DHCP)")
            def apply_text():
                row = self._dns_rows.get(name)
                if row: row["current"].config(text=txt)
            self.after(0, apply_text)
        threading.Thread(target=work, daemon=True).start()

    def _apply_dns(self, name):
        info = self._dns_preset_btns.get(self._selected_preset_label)
        kind = info[1] if info else "builtin"
        if kind == "add":
            self._dns_status.config(text="Pick a preset (not \u201c+ New\u2026\u201d) before Apply.", fg=RED)
            return
        servers = self._current_dns_servers()
        label = self._selected_preset_label
        self._dns_status.config(text=f"Applying {label} to {name}\u2026", fg=YELLOW)
        def work():
            ok, err = set_dns(name, servers)
            if ok:
                self.after(0, lambda: self._dns_status.config(
                    text=f"\u2713 {label} applied to {name}", fg=GREEN))
            else:
                self.after(0, lambda: self._dns_status.config(
                    text=f"\u2717 Failed: {err or 'unknown error'}", fg=RED))
            self.after(0, lambda: self._fetch_current_dns(name))
        threading.Thread(target=work, daemon=True).start()

    # ── Background loops ──────────────────────────────────────────────────
    def _start_loops(self):
        threading.Thread(target=self._ping_loop, daemon=True).start()
        threading.Thread(target=self._rate_loop, daemon=True).start()

    def _ping_loop(self):
        while not self._stop:
            try:
                ups = [a for a in self._adapters if a.get("Status") == "Up"]
                for a in ups:
                    if self._stop: break
                    src = a.get("IPv4") or None
                    ms = ping_once(PING_TARGET, src=src)
                    self._ping[a["Name"]] = ms
                self.after(0, self._update_ping_only)
            except Exception:
                pass
            for _ in range(PING_INTERVAL * 2):
                if self._stop: return
                time.sleep(0.5)

    def _update_ping_only(self):
        # cheap re-render so ping/rate updates appear
        if self._tab != "dns":
            self._render(self._adapters)

    def _rate_loop(self):
        # poll psutil counters every second to update rates without full PS hit
        while not self._stop:
            time.sleep(1)
            try:
                data = fetch_all()
                self.after(0, lambda d=data: self._on_data(d))
            except Exception:
                pass

    # ── Auto-refresh toggle ───────────────────────────────────────────────
    def _toggle_auto(self):
        self._auto = not self._auto
        self._settings["auto_refresh"] = self._auto
        save_settings(self._settings)
        self._auto_lbl.config(text="\u25cf" if self._auto else "\u25cb",
                              fg=GREEN if self._auto else GRAY)
        if self._auto:
            self._auto_tick()
        elif self._auto_id:
            try: self.after_cancel(self._auto_id)
            except Exception: pass
            self._auto_id = None

    def _auto_tick(self):
        if not self._auto: return
        # rate_loop already polls, this just refreshes desc cache occasionally
        self._auto_id = self.after(AUTO_INTERVAL * 4, self._auto_tick)
        threading.Thread(target=refresh_desc_cache, daemon=True).start()

    # ── Tray ──────────────────────────────────────────────────────────────
    def _to_tray(self):
        if not _HAS_TRAY:
            self.iconify(); return
        self.withdraw()
        if self._tray is not None:
            return
        def on_show(icon, item):
            self.after(0, self._from_tray)
        def on_quit(icon, item):
            self.after(0, self._quit)
        menu = pystray.Menu(
            pystray.MenuItem("Show", on_show, default=True),
            pystray.MenuItem("Refresh", lambda i, it: self.after(0, self.refresh)),
            pystray.MenuItem("Quit", on_quit),
        )
        self._tray = pystray.Icon("AdaptorSwitcher", _icon_img(),
                                  "Adaptor Switcher", menu)
        threading.Thread(target=self._tray.run, daemon=True).start()

    def _from_tray(self):
        try:
            if self._tray is not None:
                self._tray.stop()
                self._tray = None
        except Exception:
            pass
        self.deiconify()
        self.overrideredirect(True)
        self.attributes("-topmost", True)
        self.attributes("-alpha", 0.95)

    # ── Quit ──────────────────────────────────────────────────────────────
    def _quit(self):
        self._stop = True
        try:
            if self._tray is not None:
                self._tray.stop()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


# ─── Entry ────────────────────────────────────────────────────────────────────
if __name__ == "__main__":
    if not is_admin():
        run_as_admin()
    else:
        Widget().mainloop()
