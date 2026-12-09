"""Lecture automatique des valeurs « Actuel » du calendrier a partir des titres d'actualite
(ex. « US CPI MOM ACTUAL 0.4% VS 0.3% EST ») et rattachement aux evenements du calendrier."""
import html
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

FEEDS = ["https://www.financialjuice.com/feed.ashx?xy=rss", "https://investinglive.com/feed",
         "https://www.forexlive.com/feed/news"]

VS = re.compile(r"(-?\d[\d.,]*\s*[%kmbt]?)\s*(?:vs\.?|versus)\s*(-?\d[\d.,]*\s*[%kmbt]?)\s*(est|exp|fcst|forecast|consensus|expected)?",
                re.I)
# Format FinancialJuice : « Japanese Mfg PMI Flash Actual 53.7 (Forecast -, Previous 53.3) »
_N = r"-?\d[\d.,]*\s*[%kmbt]?"
FJ = re.compile(r"\bactual\s*:?\s*(" + _N + r")\s*\(\s*(?:forecast|fcst|est\w*|exp\w*|consensus)\s*:?\s*(-|\u2014|" + _N + r")?\s*,?\s*(?:prev\w*)\s*:?\s*(-|\u2014|" + _N + r")?\s*\)", re.I)
SYN = [(r"richmond\s+(?:fed\s+)?(?:manufacturing|comp\w*)(?:\s+(?:index|composite))?", " richmond "),
       (r"s&p/?\s*cs\s+composite-?\s*20(?:\s+hpi)?|case[- ]?shiller\s*(?:20|composite)?", " caseshiller "),
       (r"house price index|\bhpi\b", " hpi "),
       (r"\bmfg\b", " manufacturing "), (r"(?:initial\s+)?(?:jobless|unemployment)\s+claims", " claims "), (r"non-?farm\s+(?:employment change|payrolls?)|non-?farm|\bnfp\b", " nfp "),
       (r"consumer price index", " cpi "), (r"producer price index", " ppi "), (r"gross domestic product", " gdp "),
       (r"purchasing managers.{0,3} index", " pmi "), (r"m/m|month[- ]over[- ]month|\(mom\)|\bmom\b", " mom "),
       (r"y/y|year[- ]over[- ]year|\(yoy\)|\byoy\b", " yoy "), (r"q/q|quarter[- ]over[- ]quarter|\(qoq\)|\bqoq\b", " qoq ")]
STOP = set("us u s uk eu the of in net change flash prelim preliminary final actual est exp vs rate index a and for to sa nsa "
           "advance revised prior prev previous".split())
CTRY = {"USD": r"\b(us|u\.s\.?|usa|american|united states)\b", "EUR": r"\b(eu|eurozone|euro zone|euro area|german\w*|france|french|italy|italian|spain|spanish)\b",
        "GBP": r"\b(uk|u\.k\.|british|britain)\b", "JPY": r"\b(japan\w*|tokyo)\b", "CHF": r"\b(swiss|switzerland)\b",
        "AUD": r"\b(australia\w*|aus)\b", "CAD": r"\b(canad\w*)\b", "NZD": r"\b(nz|n\.z\.|new zealand)\b", "CNY": r"\b(china|chinese)\b"}
CTRY = {k: re.compile(v, re.I) for k, v in CTRY.items()}
# titres sans pays explicite mais forcement americains (EIA, API, Richmond Fed, MBA, Redbook...)
USD_HINT = re.compile(r"\b(eia|api|richmond|cushing|redbook|mba|nfib|ism|empire|philly|kansas|dallas|chicago pmi|"
                      r"cb consumer|michigan|treasury|\d+-?(?:week|year|yr|day)\s+(?:bill|note|bond)|\d+-week|jolts|adp|case ?shiller)\b", re.I)
SKIP = re.compile(r"speaks|press conference|meeting|minutes|statement|auction|holiday|testifies|testimony|summit", re.I)


def tokens(s):
    s = re.sub(r"\((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4])\)", " ", s.lower().replace("&amp;", "&"), flags=re.I)
    for rx, rep in SYN:
        s = re.sub(rx, rep, s)
    return {t for t in re.findall(r"[a-z]+", s) if t not in STOP and len(t) > 1}


def parse_actual(title):
    """-> dict(actual, forecast, previous, name, tok, cur) ou None."""
    clean = lambda v: re.sub(r"\s+", "", v or "").upper().rstrip(",.")
    nul = (None, "-", "\u2014")
    m = FJ.search(title)
    if m:  # « Actual X (Forecast Y, Previous Z) » ; « - » = pas de consensus
        head, a, f, p = title[:m.start()], m.group(1), m.group(2), m.group(3)
        f = "" if f in nul else f
        p = "" if p in nul else p
    else:
        m = VS.search(title)
        if not m or not (m.group(3) or re.search(r"\bactual\b", title, re.I)):
            return None
        head, a, f, p = title[:m.start()], m.group(1), m.group(2), ""
    cur = {c for c, rx in CTRY.items() if rx.search(head)}
    if not cur and USD_HINT.search(head):
        cur = {"USD"}
    return dict(actual=clean(a), forecast=clean(f), previous=clean(p), name=re.sub(r"\s+", " ", head).strip(" :-"),
                tok=tokens(head), cur=cur)


# Les flux RSS ne gardent que quelques dizaines de titres : sans memoire, un « Actuel » disparait du
# calendrier des que son titre sort du flux. On retient donc les titres « actual » 36 h (et sur disque).
KEEP_S = 36 * 3600
_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
MEM_FILE = os.path.join(_dir, "actuels_retenus.json")
_mem = {}


def _mem_load():
    try:
        with open(MEM_FILE, encoding="utf-8") as f:
            for ts, t in json.load(f):
                _mem.setdefault(t, ts)
    except Exception:
        pass


def remember(headlines):
    """Ajoute les nouveaux titres « actual » a la memoire et renvoie toute la memoire [(ts, titre)]."""
    now, changed = time.time(), False
    for ts, t in headlines:
        if now - ts <= KEEP_S and t not in _mem and parse_actual(t):
            _mem[t] = ts
            changed = True
    for t in [t for t, ts in _mem.items() if now - ts > KEEP_S]:
        del _mem[t]
        changed = True
    if changed:
        try:
            with open(MEM_FILE, "w", encoding="utf-8") as f:
                json.dump([[ts, t] for t, ts in _mem.items()], f, ensure_ascii=False)
        except Exception:
            pass
    return [(ts, t) for t, ts in _mem.items()]


_mem_load()


def collect(headlines):
    """headlines : [(ts_seconds, titre)] -> enregistrements 'actual'."""
    out = []
    for ts, t in headlines:
        r = parse_actual(t)
        if r:
            r["ts"] = ts
            r["title"] = t
            out.append(r)
    return out


PERIOD = {"mom", "yoy", "qoq"}


def _score(et, r):
    """0 si incompatible, sinon part des mots de l'evenement retrouves dans le titre (1 = exact)."""
    if ("core" in et) != ("core" in r["tok"]) or not (et & PERIOD) <= r["tok"]:
        return 0
    if et <= r["tok"]:
        return 1.0
    hit = len(et & r["tok"])
    return hit / len(et) if hit >= 2 and hit / len(et) >= 0.75 else 0


def attach(events, records, now=None, extras=True):
    """Ajoute actual / forecast / previous quand un titre correspond a l'evenement, puis ajoute en fin de liste
    les annonces vues dans l'actualite mais absentes du calendrier (asrc='news'). La liste d'origine n'est pas modifiee."""
    out, used = [], set()
    for e in events:
        e = dict(e)
        if not e.get("actual") and records and not SKIP.search(e.get("title", "")):
            try:
                ev = datetime.fromisoformat(e["date"]).timestamp()
            except Exception:
                ev = None
            et = tokens(e.get("title", ""))
            if ev and et:
                best = None
                for i, r in enumerate(records):
                    d = r["ts"] - ev
                    if not -600 <= d <= 8 * 3600 or e.get("country") not in r["cur"]:
                        continue
                    sc = _score(et, r)
                    if not sc:
                        continue
                    key = (sc, -len(r["tok"] - et), -abs(d))  # d'abord le titre le plus proche de l'evenement (CPI != CPI median/tronque)
                    if best is None or key > best[0]:
                        best = (key, i, r)
                if best:
                    r = best[2]
                    used.add(best[1])
                    e["actual"] = r["actual"]
                    e["asrc"] = "news"
                    if not e.get("forecast") and r["forecast"]:
                        e["forecast"] = r["forecast"]
                    if not e.get("previous") and r["previous"]:
                        e["previous"] = r["previous"]
        out.append(e)
    seen = set()
    for i, r in enumerate(records or [] if extras else []):
        k = (r["name"].lower(), r["actual"])
        if i in used or k in seen or not r["cur"] or SKIP.search(r["name"]):
            continue
        seen.add(k)
        out.append(dict(title=r["name"], country=sorted(r["cur"])[0], impact="Low", forecast=r["forecast"],
                        previous=r["previous"], actual=r["actual"], asrc="news", extra=True,
                        date=datetime.fromtimestamp(r["ts"], timezone.utc).astimezone().isoformat()))
    return out


# ------------------------------------------------------------------ recuperation des titres (RSS)
def _date(s):
    try:
        d = parsedate_to_datetime(s)
    except Exception:
        try:
            d = datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _one(url):
    try:
        rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        root = ET.fromstring(urllib.request.urlopen(rq, timeout=10).read())
    except Exception:
        return []
    out = []
    for it in root.iter():
        if it.tag.split("}")[-1] not in ("item", "entry"):
            continue
        g = {c.tag.split("}")[-1]: (c.text or "") for c in it}
        t = html.unescape(re.sub(r"<[^>]+>", " ", g.get("title", ""))).strip()
        t = re.sub(r"^(FinancialJuice|Financial Juice)\s*:\s*", "", t, flags=re.I)
        d = _date((g.get("pubDate") or g.get("published") or g.get("updated") or "").strip())
        if t:
            out.append((min(d or time.time(), time.time()), t))
    return out


def fetch_headlines():
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as ex:
        return [h for part in ex.map(_one, FEEDS) for h in part]
