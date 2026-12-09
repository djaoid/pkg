"""Statistiques du calendrier economique : ce qui est sorti, par rapport a la prevision, explique en francais.
L'historique est garde 90 jours dans stats_calendrier.json (le calendrier en ligne ne remonte qu'a la veille)."""
import json
import os
import re
import sys
import threading
import time
from datetime import datetime

import alertes

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "stats_calendrier.json")
KEEP_S = 90 * 86400
CUR = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
_lock = threading.Lock()
_hist = {}
try:
    with open(FILE, encoding="utf-8") as _f:
        _hist.update(json.load(_f))
except Exception:
    pass

# (nom, motif, ce que ca mesure, lecture quand c'est au-dessus, lecture quand c'est en dessous)
THEMES = [
    ("Stocks et énergie", r"inventor|stocks|crude|gasoline|distillate|natural gas|rig count|auction",
     "des stocks, de l'énergie ou une émission de dette", "", ""),
    ("Inflation", r"\bcpi\b|\bppi\b|\bpce\b|inflation|price index|prices|deflator",
     "la hausse des prix", "Les prix montent plus que prévu : la banque centrale a moins de raisons de baisser ses taux.",
     "Les prix montent moins que prévu : une baisse des taux devient plus facile."),
    ("Emploi", r"employment|payroll|\bnfp\b|jobless|unemployment|claims|claimant|jolts|\badp\b|earnings|wage|job",
     "la santé du marché du travail", "Le marché du travail est plus solide que prévu.", "Le marché du travail est plus faible que prévu."),
    ("Taux", r"rate decision|interest rate|funds rate|cash rate|bank rate|refinancing|deposit rate|policy rate",
     "la décision de la banque centrale", "Taux plus haut que prévu : la devise est mieux rémunérée.",
     "Taux plus bas que prévu : la devise est moins rémunérée."),
    ("Croissance et activité", r"\bgdp\b|\bpmi\b|\bism\b|production|manufacturing|services|factory|durable|business|ifo|zew|tankan",
     "l'activité de l'économie et des entreprises", "L'activité est plus forte que prévu.", "L'activité est plus faible que prévu."),
    ("Consommation", r"retail|consumer|spending|confidence|sentiment|sales",
     "les dépenses et le moral des ménages", "Les ménages résistent mieux que prévu.", "Les ménages sont plus prudents que prévu."),
    ("Logement", r"housing|home|building|mortgage|construction|\bhpi\b",
     "le marché immobilier", "L'immobilier est plus dynamique que prévu.", "L'immobilier est plus faible que prévu."),
    ("Commerce extérieur", r"trade balance|exports|imports|current account",
     "les échanges avec l'étranger", "Résultat supérieur à la prévision.", "Résultat inférieur à la prévision."),
]
OTHER = ("Autres", "", "un indicateur secondaire", "Résultat supérieur à la prévision.", "Résultat inférieur à la prévision.")
NEUTRE = {"Stocks et énergie", "Autres"}  # pas de lecture fiable pour la devise : hors solde


def theme(title):
    return next((t for t in THEMES if re.search(t[1], title, re.I)), OTHER)


def record(events):
    """Garde chaque chiffre publie (le calendrier du jour finit par disparaitre de la source)."""
    now, changed = time.time(), False
    with _lock:
        for e in events or []:
            if not e.get("actual") or e.get("extra") or e.get("country") not in CUR:
                continue
            try:
                ts = datetime.fromisoformat(e["date"]).timestamp()
            except Exception:
                continue
            if not now - KEEP_S <= ts <= now + 600:
                continue
            k = "%s|%s|%d" % (e["country"], e.get("title", ""), ts)
            row = dict(ts=ts, cur=e["country"], title=e.get("title", ""), ft=e.get("ft") or e.get("title", ""),
                       impact=e.get("impact", "Low"), actual=e["actual"], forecast=e.get("forecast") or "",
                       previous=e.get("previous") or "")
            if _hist.get(k) != row:
                _hist[k] = row
                changed = True
        for k in [k for k, r in _hist.items() if now - r["ts"] > KEEP_S]:
            del _hist[k]
            changed = True
        if changed:
            try:
                with open(FILE + ".tmp", "w", encoding="utf-8") as f:
                    json.dump(_hist, f, ensure_ascii=False)
                os.replace(FILE + ".tmp", FILE)
            except Exception:
                pass


def _ecart(r):
    """+1 au-dessus de la prevision, -1 en dessous, 0 conforme, None sans prevision comparable."""
    a, f = alertes._num(r["actual"]), alertes._num(r["forecast"])
    if a is None or f is None:
        return None
    return (a > f) - (a < f)


def _count(rows):
    e = [_ecart(r) for r in rows]
    solde = sum(alertes._better(r["title"], r["actual"], r["forecast"]) for r in rows
                if _ecart(r) is not None and theme(r["title"])[0] not in NEUTRE)
    return dict(n=len(rows), up=e.count(1), down=e.count(-1), eq=e.count(0), na=e.count(None), solde=solde)


def _line(label, c):
    if not c["n"]:
        return "%s : aucun chiffre enregistré." % label
    return "%s : %d chiffre(s) publié(s), %d au-dessus de la prévision, %d en dessous, %d conforme(s), %d sans prévision." % (
        label, c["n"], c["up"], c["down"], c["eq"], c["na"])


def _table(title, first, groups):
    rows = []
    for name, rs in groups:
        c = _count(rs)
        if c["n"]:
            rows.append([name, c["n"], c["up"], c["down"], c["eq"], "%+d" % c["solde"] if c["solde"] else "0"])
    return dict(title=title, head=[first, "Publiés", "Au-dessus", "En dessous", "Conformes", "Solde devise"], rows=rows)


def sections(events, now=None):
    """-> sections du rapport (memes champs que rapport.py, plus « tables »)."""
    now = now or time.time()
    record(events)
    with _lock:
        hist = sorted((r for r in _hist.values() if r["ts"] <= now + 600), key=lambda r: -r["ts"])
    mid = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    day = [r for r in hist if r["ts"] >= mid]
    week = [r for r in hist if now - r["ts"] <= 7 * 86400]
    month = [r for r in hist if now - r["ts"] <= 30 * 86400]
    item = lambda t, c="", d="": dict(t=t, c=c, d=d)
    items = [item(_line("Aujourd'hui", _count(day))), item(_line("7 derniers jours", _count(week))),
             item(_line("30 derniers jours", _count(month)))]
    net = {c: _count([r for r in week if r["cur"] == c])["solde"] for c in CUR}
    best, worst = max(net, key=net.get), min(net, key=net.get)
    if net[best] > 0:
        items.append(item("Meilleures surprises sur 7 jours : %s (solde %+d)." % (best, net[best]), "g"))
    if net[worst] < 0:
        items.append(item("Plus mauvaises surprises sur 7 jours : %s (solde %+d)." % (worst, net[worst]), "r"))
    note = "Aucun historique pour l'instant."
    if hist:
        note = ("Historique enregistré depuis le %s : les périodes de 7 et 30 jours ne sont complètes que si l'application "
                "a tourné pendant ce temps. Solde devise = surprises favorables moins défavorables (chômage inversé ; stocks "
                "et indicateurs non classés exclus). Tous niveaux d'impact comptés, sans pondération.") % (
            datetime.fromtimestamp(hist[-1]["ts"]).strftime("%d/%m/%Y"))
    tables = [_table("Par devise, 7 jours", "Devise", [(c, [r for r in week if r["cur"] == c]) for c in CUR]),
              _table("Par thème, 7 jours", "Thème", [(t[0], [r for r in week if theme(r["title"]) is t])
                                                     for t in THEMES + [OTHER]])]
    out = [dict(id="stats", title="Statistiques du calendrier économique", items=items,
                tables=[t for t in tables if t["rows"]], note=note)]

    expl = []
    for r in [r for r in hist if now - r["ts"] <= 48 * 3600 and r["impact"] in ("High", "Medium")][:10]:
        t, e = theme(r["title"]), _ecart(r)
        q = 0 if e is None or t[0] in NEUTRE else alertes._better(r["title"], r["actual"], r["forecast"])
        inverse = bool(alertes._INV.search(r["title"]))
        if e is None:
            sens = "Pas de prévision comparable."
        elif e == 0:
            sens = "Conforme à la prévision : peu de surprise."
        else:
            up = (e > 0) != inverse  # chomage en hausse = marche du travail plus faible
            sens = t[3] if up else t[4]
        if q:
            sens += " Effet habituel : %s pour %s." % ("favorable" if q > 0 else "défavorable", r["cur"])
        expl.append(item("%s %s · %s : %s (prévu %s, précédent %s)" % (
            datetime.fromtimestamp(r["ts"]).strftime("%d/%m %H:%M"), r["cur"], r["ft"], r["actual"],
            r["forecast"] or "—", r["previous"] or "—"), "g" if q > 0 else "r" if q < 0 else "",
            ("Mesure %s. %s" % (t[2], sens)).strip()))
    if expl:
        out.append(dict(id="expl", title="Les chiffres expliqués (48 h)", items=expl,
                        note="Lecture générale : la réaction réelle du marché peut être différente."))
    return out
