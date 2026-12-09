"""Discours en direct (Fed, BCE...) : les phrases reconnues par la voix dans le navigateur arrivent ici, sont traduites,
notees par importance (inflation, taux, emploi...) et gardees pour le rapport (conclusion).
Aucune prevision : on retient seulement ce que l'orateur a dit."""
import json
import os
import re
import sys
import threading
import time

import banques

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "fed_session.json")
KEEP_S = 24 * 3600
MAX_SEG = 500
SEUIL = 3.0          # score minimum pour etre une « phrase clé »
_lock = threading.Lock()
_seg = []

# (motif, poids) : chaque motif compte une fois par phrase
KEY = [(r"\binflation\w*|\bprices?\b", 2.0), (r"\b2 percent|two percent|2% ", 2.0),
       (r"\blabou?r market|unemployment|employment|\bjobs?\b|hiring|wages?", 1.5),
       (r"\brates? (?:cuts?|hikes?|increases?|decreases?|reductions?)|\b(?:cut|raise|lower|reduce|hike)\w* (?:the )?(?:policy |interest )?rates?", 3.0),
       (r"interest rates?|policy rate|federal funds|funds rate|policy stance", 2.0),
       (r"restrictive|accommodat\w+|\bneutral\b|higher for longer", 2.0),
       (r"balance sheet|quantitative|asset purchases", 2.0), (r"tariffs?", 1.5), (r"recession|downturn|slowdown|contraction", 2.0),
       (r"data[- ]dependent|meeting[- ]by[- ]meeting|wait and see|well positioned|preset course|not in a hurry|patient", 2.0),
       (r"\brisks?\b|uncertain\w*|vulnerab\w+", 1.0), (r"forecasts?|projections?|outlook|expect\w*", 1.0),
       (r"\bwe (?:will|are|have|decided|expect|see|anticipate|judge)\b|\bthe committee\b|\bI (?:would|expect|think)\b", 1.0),
       (r"financial (?:stability|conditions|stress)|banking|credit", 1.0), (r"\d+(?:\.\d+)? ?(?:percent|%)|basis points?|\bbps\b", 1.5),
       (r"\bgrowth\b|\bGDP\b|economic activity|consumer spending", 1.0), (r"\bdollar\b|treasur\w+|\byields?\b", 0.7)]
KEY = [(re.compile(p, re.I), w) for p, w in KEY]
FILLER = re.compile(r"\b(thank you|thanks|good (?:morning|afternoon|evening)|welcome|let me|as I said|you know|I'?ll take|next question|"
                    r"operator|please|sorry|I mean|kind of|sort of)\b", re.I)


def _norm(s):
    return re.sub(r"[^a-z0-9]", "", s.lower())[:90]


def score(text):
    n = len(text.split())
    s = sum(w for rx, w in KEY if rx.search(text))
    if n < 6:
        s -= 2
    elif 8 <= n <= 45:
        s += 0.5
    if FILLER.search(text):
        s -= 1.5
    return max(0.0, min(10.0, s))


def tone(text):
    h, d = len(banques.HAWK.findall(text)), len(banques.DOVE.findall(text))
    return "hawk" if h > d else "dove" if d > h else ""


def split(text):
    """Texte reconnu -> phrases (coupe sur la ponctuation, et tous les ~25 mots si la voix n'a mis aucun point)."""
    out = []
    for part in re.split(r"(?<=[.!?])\s+", re.sub(r"\s+", " ", text or "").strip()):
        w = part.split()
        while len(w) > 45:
            out.append(" ".join(w[:25]))
            w = w[25:]
        if w:
            if out and len(w) < 4 and not re.search(r"[.!?]$", out[-1]):
                out[-1] += " " + " ".join(w)
            else:
                out.append(" ".join(w))
    return [s for s in out if len(s.split()) >= 3]


def _save():
    try:
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_seg, f, ensure_ascii=False)
        os.replace(tmp, FILE)
    except Exception:
        pass


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            _seg.extend(json.load(f))
    except Exception:
        pass


_load()


def add(text, who="Fed", tr=None):
    """Ajoute le texte reconnu (traduit avec tr si fourni). -> liste des nouvelles phrases."""
    out = []
    who = (who or "Fed").strip()[:30] or "Fed"
    for s in split(text)[:12]:
        k = _norm(s)
        with _lock:
            if any(_norm(x["en"]) == k for x in _seg[-30:]):
                continue
        fr = ""
        if tr:
            try:
                fr = tr(s)
            except Exception:
                fr = ""
        out.append(dict(ts=time.time(), who=who, en=s, fr=fr, score=round(score(s), 1), tone=tone(s)))
    if out:
        with _lock:
            _seg.extend(out)
            now = time.time()
            _seg[:] = [x for x in _seg if now - x["ts"] <= KEEP_S][-MAX_SEG:]
            _save()
    return out


def reset():
    with _lock:
        _seg.clear()
        _save()


def key_phrases(hours=12, n=6):
    now = time.time()
    with _lock:
        recent = [x for x in _seg if now - x["ts"] <= hours * 3600 and x["score"] >= SEUIL]
    best = sorted(recent, key=lambda x: (-x["score"], -x["ts"]))[:n]
    return sorted(best, key=lambda x: x["ts"])


def session(n=60):
    with _lock:
        last = list(_seg[-n:])
    return dict(segments=last, key=key_phrases(24, 8), now=time.time())


def report(hours=12):
    """Resume pour le rapport : ton general du discours + phrases cles. None si rien d'enregistre."""
    now = time.time()
    with _lock:
        recent = [x for x in _seg if now - x["ts"] <= hours * 3600]
    if not recent:
        return None
    h = sum(1 for x in recent if x["tone"] == "hawk")
    d = sum(1 for x in recent if x["tone"] == "dove")
    t = "hawk" if h - d >= 2 else "dove" if d - h >= 2 else "neutral"
    return dict(n=len(recent), who=recent[-1]["who"], tone=t, hawk=h, dove=d, last=recent[-1]["ts"], key=key_phrases(hours, 6))
