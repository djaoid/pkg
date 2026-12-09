"""Feu vert : filtre macro + geopolitique.
Dit si les conditions sont reunies pour trader (vert), a surveiller (orange) ou a eviter (rouge).
Il ne predit pas la direction du marche : il filtre les moments dangereux ou illisibles.
Tous les seuils sont reglables ci-dessous."""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime, timezone

import actuals

CUR = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]

# ------------------------------------------------------------------ SEUILS REGLABLES
GEO_AMBER, GEO_RED = 4.0, 9.0          # score de tension geopolitique (orange / rouge)
GEO_HALF_LIFE_H, GEO_WINDOW_H = 3.0, 6.0  # une info perd la moitie de son poids en 3 h
GEO_DECAY = 0.8                        # 2e titre du meme niveau compte 80 %, le 3e 64 %... (evite qu'un seul sujet repete 7 fois = alerte rouge)
VIX_AMBER, VIX_RED = 20.0, 28.0        # niveau du VIX
VIX_JUMP_AMBER, VIX_JUMP_RED = 8.0, 15.0  # hausse du VIX sur la journee (%)
EVT_RED_BEFORE, EVT_RED_AFTER = 30, 15     # minutes : rouge autour d'une annonce « High »
EVT_AMBER_BEFORE, EVT_AMBER_AFTER = 60, 45  # minutes : orange autour d'une annonce « High »
SPREAD_GREEN, SPREAD_AMBER = 0.45, 0.25    # ecart force devise la + forte / la + faible (1 jour)
FRESH_AMBER, FRESH_RED = 5, 15            # minutes : age du dernier prix (marche ouvert)
KEEP_H, KEEP_MAX = 48, 400             # memoire des infos retenues

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
STORE = os.path.join(_dir, "news_retenues.json")

GEO_HI = re.compile(r"\b(war|invasion|invade[sd]?|missiles?|air ?strikes?|attacks?|attacked|explosions?|nuclear|troops|"
                    r"escalat\w*|retaliat\w*|blockade|drones?|shelling|coup|assassinat\w*|martial law|hormuz|embargo|"
                    r"casualties|bomb\w*)\b", re.I)
GEO_MED = re.compile(r"\b(sanctions?|tariffs?|trade war|tensions?|conflict|military|hostages?|ultimatum|crisis|"
                     r"cyber ?attack|nato|russia\w*|ukrain\w*|iran\w*|israel\w*|gaza|taiwan|north korea|houthi\w*|red sea)\b", re.I)
GEO_CALM = re.compile(r"\b(cease-?fire|truce|peace|de-?escalat\w*|deal reached|reopen\w*)\b", re.I)       # apaisement net
GEO_CALM_WEAK = re.compile(r"\b(agreement|talks|negotiat\w*)\b", re.I)                                   # simple discussion : ne baisse que peu
CB_VOICE = re.compile(r"^\s*(?:fed|ecb|boe|boj|snb|rba|rbnz|boc)(?:['\u2019]s)?\b", re.I)  # « BoE's Greene: ... war ... » = macro, pas geopolitique
ELITE = re.compile(r"-\s*FJElite\b", re.I)                                                       # analyses premium : pas des faits
MACRO = re.compile(r"\b(fed|fomc|ecb|boe|boj|snb|rba|rbnz|boc|powell|lagarde|bailey|ueda|cpi|ppi|nfp|payrolls?|gdp|pmi|"
                   r"retail sales|jobless|unemployment|pce|ism|rate (?:hike|cut|decision)|interest rates?)\b", re.I)

_lock = threading.Lock()
_news = []
_vix = {"d": None}
_state = {"v": None, "since": 0}


def _load():
    try:
        with open(STORE, encoding="utf-8") as f:
            _news.extend(json.load(f))
    except Exception:
        pass


def _save():
    try:
        with open(STORE, "w", encoding="utf-8") as f:
            json.dump(_news, f, ensure_ascii=False)
    except Exception:
        pass


_load()


# ------------------------------------------------------------------ lecture des titres
def classify(title):
    """-> (tag, poids, info) ou None si le titre n'est pas important."""
    r = actuals.parse_actual(title)
    if r:
        return "data", 0.0, "%s vs %s attendu" % (r["actual"], r["forecast"] or "—")
    if not (CB_VOICE.search(title) or ELITE.search(title)):
        hi, med = GEO_HI.search(title), GEO_MED.search(title)
        if hi or med:
            w = (3.0 if hi else 0.0) + (1.5 if med else 0.0)
            if GEO_CALM.search(title):  # desescalade : le titre baisse la tension
                w = max(-3.0, w - 4.0)
            elif GEO_CALM_WEAK.search(title):
                w = max(-3.0, w - 1.5)
            return "geo", w, ""
    if MACRO.search(title):
        return "macro", 0.0, ""
    return None


def _key(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())[:70]


def ingest(headlines):
    """headlines : [(ts_seconds, titre)] -> garde en memoire (et sur disque) les infos importantes."""
    now, changed = time.time(), False
    with _lock:
        seen = {_key(n["title"]) for n in _news}
        for ts, t in headlines:
            if now - ts > KEEP_H * 3600:
                continue
            c = classify(t)
            k = _key(t)
            if not c or k in seen:
                continue
            seen.add(k)
            _news.append(dict(ts=ts, title=t, tag=c[0], w=c[1], info=c[2]))
            changed = True
        if changed:
            _news[:] = sorted((n for n in _news if now - n["ts"] <= KEEP_H * 3600), key=lambda n: -n["ts"])[:KEEP_MAX]
            _save()


def translate_pending(tr, limit=30):
    """Ajoute n['fr'] (titre traduit) aux infos retenues ; tr = fonction de traduction."""
    with _lock:
        todo = [n for n in _news if "fr" not in n][:limit]
    for n in todo:
        n["fr"] = tr(n["title"])
    if todo:
        _save()


CTX = [("Dollar (DXY)", "DX-Y.NYB", 2, "Indice du dollar face à un panier de devises"),
       ("Taux US 10 ans", "^TNX", 3, "Rendement des obligations américaines : en hausse, il soutient souvent le dollar"),
       ("Or", "GC=F", 1, "Valeur refuge : monte quand les investisseurs ont peur"),
       ("Pétrole WTI", "CL=F", 2, "Influence l'inflation et les devises liées au pétrole (CAD)"),
       ("S&P 500", "^GSPC", 0, "Humeur des marchés actions : en hausse = appétit pour le risque")]
_ctx = {"d": []}


def refresh_ctx():
    """Contexte de marche (dollar, taux, or, petrole, actions), en arriere-plan."""
    try:
        import yfinance as yf
        df = yf.download([s for _, s, _, _ in CTX], period="5d", interval="1d", progress=False, group_by="column")["Close"].ffill()
        out = []
        for n, s, dec, tip in CTX:
            c = df[s].dropna()
            if len(c) >= 2:
                out.append(dict(n=n, p=round(float(c.iloc[-1]), dec), c=round(float(c.iloc[-1] / c.iloc[-2] - 1) * 100, 2), tip=tip))
        if out:
            _ctx["d"] = out
    except Exception:
        pass


def refresh_vix():
    """Appele en arriere-plan (jamais pendant une requete de l'interface)."""
    try:
        import yfinance as yf
        df = yf.download("^VIX", period="5d", interval="1d", progress=False)["Close"].dropna()
        s = df.iloc[:, 0] if hasattr(df, "columns") else df
        _vix["d"] = (float(s.iloc[-1]), float(s.iloc[-2]) if len(s) >= 2 else None)
    except Exception:
        pass


# ------------------------------------------------------------------ criteres
def _geo(now):
    with _lock:
        items = [n for n in _news if n["tag"] == "geo" and now - n["ts"] <= GEO_WINDOW_H * 3600]
    pos, neg, top = [], 0.0, []
    for n in items:
        v = n["w"] * 0.5 ** ((now - n["ts"]) / 3600 / GEO_HALF_LIFE_H)
        top.append((abs(v), n.get("fr") or n["title"]))
        if v > 0:
            pos.append(v)
        else:
            neg += v
    pos.sort(reverse=True)  # rendements decroissants : les titres repetes sur un meme sujet pesent de moins en moins
    score = max(0.0, sum(v * GEO_DECAY ** i for i, v in enumerate(pos)) + neg)
    top.sort(reverse=True)
    s = "g" if score < GEO_AMBER else "a" if score < GEO_RED else "r"
    d = "Tension %.1f (calme < %g)" % (score, GEO_AMBER)
    if s != "g" and top:
        d += " · " + top[0][1][:90]
    return dict(id="geo", name="Géopolitique", s=s, detail=d)


def _calendar(events, now):
    worst, nxt = "g", None
    why = "Aucune annonce majeure proche"
    for e in events or []:
        if e.get("impact") != "High" or e.get("country") not in CUR:
            continue
        try:
            m = (datetime.fromisoformat(e["date"]).timestamp() - now) / 60
        except Exception:
            continue
        if m > 0 and (nxt is None or m < nxt[0]):
            nxt = (m, e)
        s = "r" if -EVT_RED_AFTER <= m <= EVT_RED_BEFORE else "a" if -EVT_AMBER_AFTER <= m <= EVT_AMBER_BEFORE else "g"
        if "gar".index(s) > "gar".index(worst):
            worst = s
            why = ("%s %s dans %d min" % (e["country"], e.get("title", ""), m) if m > 0
                   else "%s %s publié il y a %d min" % (e["country"], e.get("title", ""), -m))
    if worst == "g" and nxt:
        why = "Prochaine : %s %s dans %s" % (nxt[1]["country"], nxt[1].get("title", ""),
                                             "%d min" % nxt[0] if nxt[0] < 120 else "%.1f h" % (nxt[0] / 60))
    return dict(id="cal", name="Calendrier", s=worst, detail=why), nxt


def _volat():
    v = _vix["d"]
    if not v:
        return dict(id="vix", name="Volatilité (VIX)", s="na", detail="Donnée indisponible")
    last, prev = v
    jump = (last / prev - 1) * 100 if prev else 0.0
    s = "r" if last >= VIX_RED or jump >= VIX_JUMP_RED else "a" if last >= VIX_AMBER or jump >= VIX_JUMP_AMBER else "g"
    return dict(id="vix", name="Volatilité (VIX)", s=s, detail="VIX %.1f (%+.1f %% sur la journée)" % (last, jump))


def _trend(s1d, std, pairs):
    if not s1d:
        return dict(id="trend", name="Tendance des devises", s="na", detail="Données de prix indisponibles"), None
    r1 = sorted(CUR, key=lambda c: -s1d[c])
    spread = s1d[r1[0]] - s1d[r1[-1]]
    rt = sorted(CUR, key=lambda c: -std[c]) if std else r1
    ok = r1[0] in rt[:2] and r1[-1] in rt[-2:]
    s = "g" if spread >= SPREAD_GREEN and ok else "a" if spread >= SPREAD_AMBER else "r"
    d = "%s fort / %s faible · écart %.2f" % (r1[0], r1[-1], spread)
    d += "" if ok else " · incohérent avec la séance"
    if s == "r":
        d = "Marché sans direction · " + d
    a, b = r1[0], r1[-1]
    pair = None
    if a + b in pairs:
        pair = dict(sym=a + b, dir="Long")
    elif b + a in pairs:
        pair = dict(sym=b + a, dir="Short")
    return dict(id="trend", name="Tendance des devises", s=s, detail=d), pair


def _session(now):
    d = datetime.fromtimestamp(now, timezone.utc)
    h, wd = d.hour + d.minute / 60, d.weekday()
    if wd == 5 or (wd == 4 and h >= 21) or (wd == 6 and h < 22):
        return dict(id="ses", name="Session", s="r", detail="Marché fermé (week-end)")
    if wd == 4 and h >= 20:
        return dict(id="ses", name="Session", s="r", detail="Fin de semaine : liquidité faible")
    if 21 <= h < 23:
        return dict(id="ses", name="Session", s="r", detail="Rollover : spreads élargis")
    if 7 <= h < 17:
        return dict(id="ses", name="Session", s="g", detail="Londres / New York : bonne liquidité")
    return dict(id="ses", name="Session", s="a", detail="Hors Londres/NY : liquidité plus faible")


def _closed(now):
    d = datetime.fromtimestamp(now, timezone.utc)
    h, wd = d.hour + d.minute / 60, d.weekday()
    return wd == 5 or (wd == 4 and h >= 21) or (wd == 6 and h < 22)


def _fresh(age, now):
    """Securite : on ne trade pas sur des prix en retard."""
    if _closed(now):
        return dict(id="dat", name="Données de prix", s="na", detail="Marché fermé : derniers prix connus")
    if age is None:
        return dict(id="dat", name="Données de prix", s="na", detail="Prix pas encore chargés")
    s = "g" if age <= FRESH_AMBER else "a" if age <= FRESH_RED else "r"
    d = "Dernier prix il y a %d min" % age
    return dict(id="dat", name="Données de prix", s=s, detail=d if s == "g" else d + " : ne trade pas sur des prix en retard")


# ------------------------------------------------------------------ verdict
def evaluate(events, s1d, std, pairs, now=None, age=None):
    now = now or time.time()
    cal, nxt = _calendar(events, now)
    trend, pair = _trend(s1d, std, pairs)
    crit = [cal, _geo(now), _volat(), trend, _session(now), _fresh(age, now)]
    sev = {"g": 0, "a": 1, "r": 2}
    act = [c for c in crit if c["s"] in sev]
    v = max((c["s"] for c in act), key=lambda s: sev[s], default="a")
    bad = [c for c in act if c["s"] == v and v != "g"]
    if v == "g":
        label, sub, why = "FEU VERT", "Toutes les conditions sont réunies : tu peux chercher un setup.", ""
    elif v == "a":
        why = ", ".join(c["name"] for c in bad)
        label, sub = "PRUDENCE", "À surveiller : " + why
    else:
        why = ", ".join(c["name"] for c in bad)
        label, sub = "PAS LE MOMENT", "Bloquant : " + why
    if _state["v"] != v:
        _state.update(v=v, since=now)
    with _lock:
        news = sorted(_news, key=lambda n: -n["ts"])[:30]
    return dict(verdict=v, label=label, sub=sub, why=why, criteria=crit, pair=pair, since=_state["since"],
                next=dict(min=round(nxt[0]), country=nxt[1]["country"], title=nxt[1].get("title", "")) if nxt else None,
                news=news, ctx=_ctx["d"], updated=now)
