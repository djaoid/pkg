"""Journal de trades : tes vrais trades (crypto ou autre), enregistres dans journal_data.json a cote du serveur.
Le resultat de chaque trade est en R (1 R = le risque pris : distance entre l'entree et le stop).
Tu peux saisir directement le R, ou l'entree / le stop / la sortie et l'application calcule le R.
Aucune donnee d'exemple : tant que tu n'as rien saisi, la page reste vide."""
import json
import os
import sys
import threading
import time
import uuid

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "journal_data.json")
_lock = threading.RLock()
_d = {"trades": []}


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


def _trade(d):
    """Valide une saisie -> (trade, erreur)."""
    ts = _num(d.get("ts")) or time.time()
    if ts > time.time() + 86400:
        return None, "La date est dans le futur."
    side = "Short" if str(d.get("side", "")).lower().startswith("s") else "Long"
    entry, stop, out = _num(d.get("entry")), _num(d.get("stop")), _num(d.get("exit"))
    r = _num(d.get("r"))
    if r is None:
        if None in (entry, stop, out):
            return None, "Saisis le R, ou l'entrée, le stop et la sortie."
        risk = abs(entry - stop)
        if risk == 0:
            return None, "Le stop doit être différent de l'entrée."
        r = (out - entry) / risk * (1 if side == "Long" else -1)
    fv = {"g": "g", "vert": "g", "green": "g", "a": "a", "orange": "a", "r": "r", "rouge": "r", "red": "r"}.get(str(d.get("fv", "")).strip().lower(), "")
    return dict(id=uuid.uuid4().hex[:8], ts=ts, fv=fv, setup=str(d.get("setup", "")).strip()[:60], pair=str(d.get("pair", "")).strip().upper()[:20], side=side, entry=entry, stop=stop,
                exit=out, r=round(r, 3), note=str(d.get("note", ""))[:200]), ""


def state():
    with _lock:
        return dict(trades=sorted(_d["trades"], key=lambda t: t["ts"]), now=time.time())


def apply(d):
    """Une action de l'interface : add, import (liste), delete. -> (ok, message)"""
    op = d.get("op")
    with _lock:
        if op == "add":
            t, err = _trade(d)
            if err:
                return False, err
            _d["trades"].append(t)
        elif op == "import":
            new = []
            for row in d.get("rows", [])[:5000]:
                t, err = _trade(row)
                if not err:
                    new.append(t)
            if not new:
                return False, "Aucun trade lisible dans ce fichier."
            _d["trades"].extend(new)
        elif op == "delete":
            _d["trades"] = [t for t in _d["trades"] if t["id"] != d.get("id")]
        else:
            return False, "Action inconnue."
        _save()
    return True, ""
