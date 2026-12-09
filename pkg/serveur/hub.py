"""Hub « Gains crypto » : minuteurs de reclamation (faucets, minage, taches repetitives) et suivi de ce que tu gagnes.
- Minuteurs : tu declares un site / une tache et son delai (en minutes). Tu cliques « Reclame » : le compte a rebours repart.
  Quand un minuteur est pret, une alerte Telegram part une seule fois (si Telegram est configure).
- Gains : tu notes ce que tu as recu (montant + unite). Le total par unite est calcule.
Donnees dans hub_data.json a cote du serveur. Aucune donnee d'exemple."""
import json
import os
import sys
import threading
import time
import uuid

import alertes

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "hub_data.json")
_lock = threading.RLock()
_d = {"timers": [], "gains": []}


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            _d.update(json.load(f))
    except Exception:
        pass


def _save():
    try:
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_d, f, ensure_ascii=False)
        os.replace(tmp, FILE)
    except Exception:
        pass


_load()


def _num(v):
    try:
        s = str(v).strip().replace(",", ".").replace(" ", "")
        return float(s) if s else None
    except Exception:
        return None


def state():
    now = time.time()
    with _lock:
        timers = []
        for t in _d["timers"]:
            nxt = (t.get("last") or 0) + t["every"] * 60
            timers.append(dict(t, left=max(0, int(nxt - now)) if t.get("last") else 0, ready=not t.get("last") or now >= nxt))
        tot = {}
        for g in _d["gains"]:
            tot[g["unit"]] = round(tot.get(g["unit"], 0) + g["amount"], 8)
        day = {}
        for g in _d["gains"]:
            if now - g["ts"] <= 86400:
                day[g["unit"]] = round(day.get(g["unit"], 0) + g["amount"], 8)
        return dict(timers=timers, gains=list(reversed(_d["gains"][-60:])), totals=tot, today=day, now=now)


def apply(d):
    """Actions : add_timer, delete_timer, claim, add_gain, delete_gain. -> (ok, message)"""
    op = d.get("op")
    with _lock:
        if op == "add_timer":
            name = str(d.get("name", "")).strip()[:40]
            every = _num(d.get("every"))
            if not name or not every or every <= 0:
                return False, "Donne un nom et un délai en minutes (supérieur à 0)."
            url = str(d.get("url", "")).strip()[:300]
            if url and not url.startswith(("http://", "https://")):
                url = "https://" + url
            _d["timers"].append(dict(id=uuid.uuid4().hex[:8], name=name, url=url, every=every, last=0, notified=True))
        elif op == "delete_timer":
            _d["timers"] = [t for t in _d["timers"] if t["id"] != d.get("id")]
        elif op == "claim":
            t = next((x for x in _d["timers"] if x["id"] == d.get("id")), None)
            if not t:
                return False, "Minuteur introuvable."
            t["last"], t["notified"] = time.time(), False
            amt = _num(d.get("amount"))
            if amt and amt > 0:
                _d["gains"].append(dict(id=uuid.uuid4().hex[:8], ts=time.time(), src=t["name"], amount=amt,
                                        unit=str(d.get("unit", "")).strip().upper()[:10] or "?"))
        elif op == "add_gain":
            amt = _num(d.get("amount"))
            if not amt or amt <= 0:
                return False, "Saisis un montant supérieur à 0."
            _d["gains"].append(dict(id=uuid.uuid4().hex[:8], ts=time.time(), src=str(d.get("src", "")).strip()[:40] or "Divers",
                                    amount=amt, unit=str(d.get("unit", "")).strip().upper()[:10] or "?"))
        elif op == "delete_gain":
            _d["gains"] = [g for g in _d["gains"] if g["id"] != d.get("id")]
        else:
            return False, "Action inconnue."
        _d["gains"] = _d["gains"][-2000:]
        _save()
    return True, ""


def run():
    """Boucle d'arriere-plan (thread daemon) : previent sur Telegram quand un minuteur est pret."""
    while True:
        try:
            now, changed = time.time(), False
            with _lock:
                for t in _d["timers"]:
                    if t.get("last") and not t.get("notified") and now >= t["last"] + t["every"] * 60:
                        t["notified"] = True
                        changed = True
                        alertes.send("⏱ <b>%s</b> : prêt à réclamer." % t["name"].replace("<", "&lt;"))
                if changed:
                    _save()
        except Exception:
            pass
        time.sleep(15)
