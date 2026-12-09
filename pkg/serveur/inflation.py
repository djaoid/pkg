"""Inflation US : CPI, CPI de base, PCE, PCE de base (mensuels) et anticipations d'inflation du marche 5 ans / 10 ans (quotidiennes).
Source : FRED (Reserve federale de Saint-Louis), gratuit, sans cle. Prochaine publication CPI : prise dans le calendrier."""
import csv
import io
import re
import threading
import time
import urllib.request
from datetime import datetime

SER = {"cpi": ("CPIAUCSL", "yoy"), "core": ("CPILFESL", "yoy"), "pce": ("PCEPI", "yoy"), "corepce": ("PCEPILFE", "yoy"),
       "be5": ("T5YIE", "lvl"), "be10": ("T10YIE", "lvl")}
URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id="
EVERY = 3600
_d = {"d": None}
_lock = threading.Lock()


def fetch(sid):
    rq = urllib.request.Request(URL + sid, headers={"User-Agent": "Mozilla/5.0"})
    txt = urllib.request.urlopen(rq, timeout=20).read().decode("utf-8", "replace")
    rows = []
    for r in list(csv.reader(io.StringIO(txt)))[1:]:
        try:
            rows.append((r[0], float(r[1])))
        except Exception:  # « . » = pas de valeur ce jour-la
            pass
    return rows


def refresh():
    out = {}
    for k, (sid, kind) in SER.items():
        try:
            rows = fetch(sid)
            if kind == "yoy":
                h = [[rows[i][0], round((rows[i][1] / rows[i - 12][1] - 1) * 100, 2)] for i in range(12, len(rows))][-132:]
                mom = round((rows[-1][1] / rows[-2][1] - 1) * 100, 2)
            else:
                h, mom = [[d, v] for d, v in rows[-780:]], None
            if len(h) >= 2:
                out[k] = dict(h=h, last=dict(d=h[-1][0], v=h[-1][1], prev=h[-2][1], mom=mom))
        except Exception:
            pass
    if out:
        with _lock:
            _d["d"] = dict(series=out, updated=time.time())


def get():
    with _lock:
        return _d["d"]


def _next_cpi(events):
    now, c = time.time(), []
    for e in events or []:
        t = e.get("title", "")
        if e.get("country") != "USD" or not re.search(r"\bCPI\b", t, re.I) or re.search(r"core|median|trimmed", t, re.I):
            continue
        try:
            ts = datetime.fromisoformat(e["date"]).timestamp()
        except Exception:
            continue
        if ts > now:
            c.append((ts, e))
    if not c:
        return None
    ts, e = min(c, key=lambda x: x[0])
    return dict(ts=ts, title=e.get("ft") or e.get("title", ""), forecast=e.get("forecast") or "", previous=e.get("previous") or "")


def build(events):
    d = get()
    if not d:
        return None
    out = dict(d, next=_next_cpi(events), read="")
    c = d["series"].get("core")
    if c and len(c["h"]) >= 4:
        v, delta = c["last"]["v"], c["last"]["v"] - c["h"][-4][1]
        trend = "remonte" if delta > 0.1 else "ralentit" if delta < -0.1 else "est stable"
        tail = {"remonte": "Une inflation qui remonte pousse la Fed à garder des taux élevés : plutôt favorable au dollar.",
                "ralentit": "Une inflation qui ralentit rend des baisses de taux plus probables : plutôt défavorable au dollar.",
                "est stable": "Pas de signal net pour le dollar."}[trend]
        out["read"] = ("Inflation de base (hors alimentation et énergie) : %.1f %% sur un an, soit %+.1f point par rapport à la cible de 2 %% "
                       "de la Fed. Sur 3 mois, elle %s. %s") % (v, v - 2, trend, tail)
    return out
