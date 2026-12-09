"""Banques centrales : taux actuel, prochaine reunion, mouvement attendu, discours a venir et ton (hawkish / dovish).
Tout est deduit du calendrier (Investing.com) et des titres d'actualite deja recuperes : aucune saisie."""
import re
import time

import feuvert

BANKS = {"USD": "Fed", "EUR": "BCE", "GBP": "BoE", "JPY": "BoJ", "CHF": "BNS", "AUD": "RBA", "CAD": "BoC", "NZD": "RBNZ"}
RATE = re.compile(r"rate decision|funds rate|refinancing rate|deposit (?:facility )?rate|bank rate|policy rate|cash rate|"
                  r"overnight rate|boc rate|snb (?:interest )?rate|official cash rate|interest rate", re.I)
NOT_RATE = re.compile(r"minutes|press|speaks|projection|meeting|testif|mortgage|real |interbank|swap|futures|expectations", re.I)
TALK = re.compile(r"speaks|press conference|minutes|testifies|testimony|meeting|statement|projections|monetary policy report", re.I)
WHO = {"USD": r"\b(fed|fomc|powell|federal reserve)\b", "EUR": r"\b(ecb|lagarde|bce)\b", "GBP": r"\b(boe|bailey|bank of england)\b",
       "JPY": r"\b(boj|ueda|bank of japan)\b", "CHF": r"\b(snb|schlegel|swiss national bank)\b", "AUD": r"\b(rba|bullock)\b",
       "CAD": r"\b(boc|macklem|bank of canada)\b", "NZD": r"\b(rbnz|orr|breman)\b"}
WHO = {k: re.compile(v, re.I) for k, v in WHO.items()}
HAWK = re.compile(r"\b(hik\w+|hawkish|tighten\w*|restrictive|raise[sd]? rates?|higher for longer|inflation (?:risks?|persist\w*|pressures?|remains? (?:high|elevated))|"
                  r"sticky|upside risks?|not done|further (?:tightening|increases?)|vigilan\w+|rates? (?:to )?stay high)\b", re.I)
DOVE = re.compile(r"\b(cuts?|cutting|dovish|eas(?:e|es|ing)|lower rates?|downside risks?|slowdown|weak\w*|softening|cooling|"
                  r"further (?:cuts?|easing)|pause|rate relief|recession|labou?r market (?:weak\w*|soft\w*|cool\w*))\b", re.I)


def num(v):
    m = re.match(r"^\s*[<>]?(-?\d+(?:[.,]\d+)?)", re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", str(v or "").replace(" ", "")))
    return float(m.group(1).replace(",", ".")) if m else None


def _tone(cur, now):
    """Score (hawkish - dovish) des titres des 48 h, les plus recents pesant plus. -> (score, nb, [titres])"""
    with feuvert._lock:
        items = [n for n in feuvert._news if now - n["ts"] <= 48 * 3600 and n["tag"] in ("macro", "geo")]
    sc, k, tops = 0.0, 0, []
    for n in items:
        t = n["title"]
        if not WHO[cur].search(t):
            continue
        h, d = len(HAWK.findall(t)), len(DOVE.findall(t))
        w = 0.5 ** ((now - n["ts"]) / 3600 / 24)
        k += 1
        sc += (h - d) * w
        tops.append((n["ts"], n.get("fr") or t))
    tops.sort(reverse=True)
    return sc, k, [t for _, t in tops[:3]]


def build(events, now=None):
    now = now or time.time()
    out = []
    for cur, bank in BANKS.items():
        ev = []
        for e in events or []:
            if e.get("country") != cur or e.get("impact") != "High":
                continue
            t = e.get("title", "")
            if RATE.search(t) and not NOT_RATE.search(t):
                try:
                    ev.append((__import__("datetime").datetime.fromisoformat(e["date"]).timestamp(), e))
                except Exception:
                    pass
        ev.sort(key=lambda x: x[0])
        past = [x for x in ev if x[0] <= now and x[1].get("actual")]
        fut = [x for x in ev if x[0] > now]
        nxt = fut[0] if fut else None
        rate = num(nxt[1].get("previous")) if nxt and nxt[1].get("previous") else (num(past[-1][1].get("actual")) if past else None)
        if rate is None and past:
            rate = num(past[-1][1].get("actual"))
        exp = None
        if nxt:
            f, p = num(nxt[1].get("forecast")), (rate if rate is not None else num(nxt[1].get("previous")))
            if f is not None and p is not None:
                exp = "up" if f > p + 1e-9 else "down" if f < p - 1e-9 else "hold"
        sc, k, tops = _tone(cur, now)
        tone = "hawk" if sc >= 1.5 else "dove" if sc <= -1.5 else "neutral"
        lab = {"hawk": "plutôt hawkish (restrictif : favorable à la devise)", "dove": "plutôt dovish (accommodant : défavorable à la devise)",
               "neutral": "neutre"}[tone]
        if k:
            sumr = "Ton %s d'après %d titre%s des 48 dernières heures." % (lab, k, "s" if k > 1 else "")
        else:
            sumr = "Aucune déclaration récente détectée dans l'actualité."
        out.append(dict(cur=cur, bank=bank, rate=rate, last=dict(ts=past[-1][0], actual=past[-1][1].get("actual")) if past else None,
                        next=dict(ts=nxt[0], forecast=nxt[1].get("forecast") or "", previous=nxt[1].get("previous") or "",
                                  title=nxt[1].get("ft") or nxt[1].get("title", "")) if nxt else None,
                        expected=exp, tone=tone, score=round(sc, 1), n=k, summary=sumr, heads=tops))
    talks = []
    for e in events or []:
        if e.get("country") in BANKS and e.get("impact") in ("High", "Medium") and TALK.search(e.get("title", "")):
            try:
                ts = __import__("datetime").datetime.fromisoformat(e["date"]).timestamp()
            except Exception:
                continue
            if now - 6 * 3600 <= ts <= now + 7 * 86400:
                talks.append(dict(ts=ts, cur=e["country"], title=e.get("ft") or e["title"], impact=e["impact"]))
    talks.sort(key=lambda x: x["ts"])
    return dict(banks=out, talks=talks[:14], updated=now)
