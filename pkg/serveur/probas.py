"""Probabilites de taux (estimation gratuite, sans cle).
- Fed : courbe des contrats a terme Fed Funds de Yahoo (ZQ + mois + annee + .CBT) -> taux implicite a chaque reunion, methode
  classique (le contrat d'un mois est la moyenne du taux sur le mois, on remonte reunion apres reunion), puis probabilite de
  hausse / maintien / baisse par paliers de 25 pb. Taux de depart : EFFR de la Fed de Saint-Louis (FRED), sinon titres d'actualite.
- Autres banques : consensus des economistes du calendrier (prevision face au taux actuel).
Ce ne sont PAS les chiffres officiels du marche (CME FedWatch, Prime Terminal) : ils peuvent differer de quelques points."""
import calendar
import csv
import io
import math
import re
import threading
import time
import urllib.request
from datetime import date, datetime, timezone

import banques
import feuvert

STEP = 25.0
# Dates de decision du FOMC (2e jour de reunion). A verifier sur federalreserve.gov : modifie cette liste si une date change.
FOMC = ["2026-12-09", "2027-01-27", "2027-03-17", "2027-04-28", "2027-06-16", "2027-07-28", "2027-09-22", "2027-11-03",
        "2027-12-15", "2028-01-26"]
CODE = "FGHJKMNQUVXZ"
_s = {"m": {}, "t": 0, "effr": None, "effr_t": 0, "found": 0}
_lock = threading.Lock()


def _months(n=18):
    t = datetime.now(timezone.utc)
    y, m = t.year, t.month
    for _ in range(n):
        yield y, m
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)


def _fred_effr():
    rq = urllib.request.Request("https://fred.stlouisfed.org/graph/fredgraph.csv?id=EFFR", headers={"User-Agent": "Mozilla/5.0"})
    rows = list(csv.reader(io.StringIO(urllib.request.urlopen(rq, timeout=15).read().decode("utf-8", "replace"))))[1:]
    for r in reversed(rows):
        try:
            return float(r[1])
        except Exception:
            pass
    return None


def refresh():
    """Arriere-plan : courbe des contrats (5 min) et EFFR (1 h). Silencieux en cas d'echec : l'ecran dit alors « indisponible »."""
    try:
        if time.time() - _s["effr_t"] > 3600:
            _s["effr_t"] = time.time()
            v = _fred_effr()
            if v is not None:
                _s["effr"] = v
    except Exception:
        pass
    try:
        import yfinance as yf
        syms = {"ZQ%s%02d.CBT" % (CODE[m - 1], y % 100): (y, m) for y, m in _months()}
        df = yf.download(list(syms), period="5d", interval="1d", progress=False, group_by="column")["Close"].ffill()
        cur = {}
        for s, k in syms.items():
            if s in df and len(df[s].dropna()):
                cur[k] = 100.0 - float(df[s].dropna().iloc[-1])
        with _lock:
            _s.update(m=cur, t=time.time(), found=len(cur))
    except Exception:
        pass


def _effr_news():
    with feuvert._lock:
        for n in sorted(feuvert._news, key=lambda n: -n["ts"]):
            m = re.search(r"effective fed funds rate\s+(\d+(?:\.\d+)?)\s*%", n["title"], re.I)
            if m:
                return float(m.group(1))
    return None


def _scen(delta_bp):
    """Delta -> {hike, hold, cut} : on repartit entre les deux paliers de 25 pb voisins."""
    x = delta_bp / STEP
    lo = math.floor(x)
    ph = x - lo
    out = {"hike": 0.0, "hold": 0.0, "cut": 0.0}
    for k, p in ((lo, 1 - ph), (lo + 1, ph)):
        out["hike" if k > 0 else "cut" if k < 0 else "hold"] += p
    return out


def fed_table(now=None):
    """Reunions a venir : taux implicite, mouvement a la reunion (pb), scenario le plus probable. None si pas de donnees."""
    now = now or time.time()
    with _lock:
        cur, fresh = dict(_s["m"]), time.time() - _s["t"] < 3600
    pre = _s["effr"] if _s["effr"] is not None else _effr_news()
    if not cur or not fresh or pre is None:
        return None
    rows, today = [], datetime.fromtimestamp(now).date()
    for ds in FOMC:
        d = date.fromisoformat(ds)
        if d < today:
            continue
        N = calendar.monthrange(d.year, d.month)[1]
        nxt = (d.year + (d.month == 12), d.month % 12 + 1)
        if N - d.day < 7 and nxt in cur:  # reunion en fin de mois : le mois suivant donne le taux apres reunion
            post = cur[nxt]
        elif (d.year, d.month) in cur:
            post = (cur[(d.year, d.month)] * N - pre * d.day) / (N - d.day)
        else:
            continue
        if abs(post - pre) > 1.5:  # donnee incoherente : on n'affiche rien plutot qu'un chiffre absurde
            continue
        delta, sc = (post - pre) * 100, None
        sc = _scen(delta)
        base = max(sc, key=sc.get)
        rows.append(dict(ts=datetime(d.year, d.month, d.day, 12).timestamp(), days=(d - today).days, implied=round(post, 3),
                         delta=round(delta, 2), base=base, prob=round(sc[base] * 100, 1),
                         scen={k: round(v * 100, 1) for k, v in sc.items() if v > 0.0005}))
        pre = post
    return dict(rows=rows, rate=_s["effr"] if _s["effr"] is not None else _effr_news(), contracts=_s["found"]) if rows else None


def _meetings(events, cur, now):
    """Reunions de taux a venir lues dans le calendrier (consensus : prevision face au taux precedent)."""
    rows = []
    for e in events or []:
        t = e.get("title", "")
        if e.get("country") != cur or e.get("impact") != "High" or not banques.RATE.search(t) or banques.NOT_RATE.search(t):
            continue
        try:
            ts = datetime.fromisoformat(e["date"]).timestamp()
        except Exception:
            continue
        f, p = banques.num(e.get("forecast")), banques.num(e.get("previous"))
        if ts <= now or f is None or p is None:
            continue
        sc = _scen((f - p) * 100)
        base = max(sc, key=sc.get)
        rows.append(dict(ts=ts, days=int((ts - now) // 86400), implied=f, delta=round((f - p) * 100, 2), base=base,
                         prob=round(sc[base] * 100, 1), scen={k: round(v * 100, 1) for k, v in sc.items() if v > 0.0005}))
    return sorted(rows, key=lambda r: r["ts"])


def build(events, now=None):
    now = now or time.time()
    fed = fed_table(now)
    out, miss = [], []
    for b in banques.build(events, now)["banks"]:
        n, rate = b.get("next"), b.get("rate")
        why = ""
        if not n:
            why = "Aucune réunion de taux à venir trouvée dans le calendrier."
        elif rate is None:
            why = "Taux actuel inconnu."
        else:
            f = banques.num(n.get("forecast"))
            delta, src = ((f - rate) * 100, "consensus") if f is not None else (0.0, "maintien supposé (pas de prévision)")
            if b["cur"] == "USD" and fed:
                delta, src, rate = fed["rows"][0]["delta"], "contrats à terme", fed["rate"]
        if why:
            miss.append(dict(cur=b["cur"], bank=b["bank"], why=why))
            continue
        sc = _scen(delta)
        top = max(sc, key=sc.get)
        rows = fed["rows"] if b["cur"] == "USD" and fed else _meetings(events, b["cur"], now)
        out.append(dict(cur=b["cur"], bank=b["bank"], rate=rate, ts=n["ts"], delta=round(delta, 2), src=src, move=top,
                        prob=round(sc[top] * 100, 1), scen={k: round(v * 100, 1) for k, v in sc.items() if v > 0.0005},
                        rows=rows, tone=b.get("tone"), summary=b.get("summary"), heads=b.get("heads", []), last=b.get("last"),
                        title=n.get("title", "")))
    out.sort(key=lambda x: x["ts"])
    diag = dict(events=len(events or []), contracts=_s["found"], effr=_s["effr"], fed_ok=bool(fed))
    return dict(items=out, missing=miss, diag=diag, fed=fed, updated=now,
                note="Estimation gratuite, pas les chiffres officiels du marché : « consensus » = prévision des économistes face au "
                     "taux actuel (par paliers de 25 pb) ; « contrats à terme » = courbe Fed Funds de Yahoo, méthode classique, "
                     "qui peut différer de CME FedWatch ou de Prime Terminal de quelques points.")
