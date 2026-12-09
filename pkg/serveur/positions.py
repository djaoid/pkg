"""Trades en cours (reels, suivis et alertes) et paper trading (simules, prix reels de Binance).
- Paper trading : tu ouvres un trade fictif, le serveur le ferme tout seul quand le prix touche le stop ou l'objectif
  (verification toutes les 5 s). Les trades simules ont leur propre historique : ils ne se melangent jamais au vrai journal.
- Trade reel : tu declares la position que tu as prise sur ton exchange ; le serveur la surveille et t'ecrit sur Telegram
  (stop ou objectif touche, prix pres du stop, feu vert passe au rouge, titre critique sur ta crypto, funding extreme).
  Tu la clotures depuis la page : le trade est alors note dans ton journal, en R.
Le resultat est en R : 1 R = la distance entre l'entree et le stop."""
import json
import os
import sys
import threading
import time
import uuid

import alertes
import crypto
import journal

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "positions_data.json")
PAPER_GOAL = 30          # nombre de trades simules a faire avant de passer au reel
NEAR_STOP_R = -0.75      # alerte quand un trade reel est a -0.75 R (proche du stop)
FUND_ALERT = 0.05        # funding (% par 8 h) a partir duquel on previent
_lock = threading.RLock()
_d = {"open": [], "paper": []}
_last = {"verdict": ""}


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


def r_of(p, price):
    """Resultat en R d'une position au prix donne."""
    risk = abs(p["entry"] - p["stop"])
    return (price - p["entry"]) / risk * (1 if p["side"] == "Long" else -1) if risk else 0.0


def _hit(p, price):
    """-> 'stop', 'target' ou ''."""
    long = p["side"] == "Long"
    if (price <= p["stop"]) if long else (price >= p["stop"]):
        return "stop"
    if p.get("target") and ((price >= p["target"]) if long else (price <= p["target"])):
        return "target"
    return ""


def _stats():
    c = _d["paper"]
    w = sum(1 for t in c if t["r"] > 0)
    return dict(n=len(c), wins=w, net=round(sum(t["r"] for t in c), 2), rate=round(w / len(c) * 100) if c else None, goal=PAPER_GOAL,
                open=sum(1 for p in _d["open"] if p["paper"]))


def state():
    with _lock:
        return dict(open=[dict(p) for p in _d["open"]], stats=_stats(), closed=list(reversed(_d["paper"][-6:])), now=time.time())


def _close_paper(p, price, why):
    t = dict(id=p["id"], ts_open=p["ts"], ts=time.time(), sym=p["sym"], side=p["side"], entry=p["entry"], stop=p["stop"],
             exit=round(price, 6), r=round(r_of(p, price), 3), why=why)
    _d["paper"].append(t)
    _d["paper"][:] = _d["paper"][-1000:]
    _d["open"][:] = [x for x in _d["open"] if x["id"] != p["id"]]


def apply(d):
    """Actions de l'interface : open, close, delete, reset_paper. -> (ok, message)"""
    op = d.get("op")
    with _lock:
        if op == "open":
            sym = str(d.get("sym", "")).upper()
            if sym not in crypto.COINS:
                return False, "Crypto inconnue."
            side = "Short" if str(d.get("side", "")).lower().startswith("s") else "Long"
            live = crypto.price(sym)
            paper = bool(d.get("paper"))
            entry = live if paper and live else (_num(d.get("entry")) or live)   # simule : toujours au prix reel du moment
            stop, target = _num(d.get("stop")), _num(d.get("target"))
            if not entry:
                return False, "Prix indisponible : réessaie dans quelques secondes."
            if not stop or stop <= 0 or (stop >= entry if side == "Long" else stop <= entry):
                return False, "Le stop doit être sous l'entrée (long) ou au-dessus (short)."
            if target and (target <= entry if side == "Long" else target >= entry):
                target = None
            _d["open"].append(dict(id=uuid.uuid4().hex[:8], ts=time.time(), sym=sym, side=side, entry=float(entry), stop=float(stop),
                                   target=float(target) if target else None, paper=paper, fv=_last["verdict"],
                                   risk=_num(d.get("risk")), size=_num(d.get("size")), flags={}))
        elif op == "close":
            p = next((x for x in _d["open"] if x["id"] == d.get("id")), None)
            if not p:
                return False, "Trade introuvable."
            price = _num(d.get("exit")) or crypto.price(p["sym"])
            if not price:
                return False, "Saisis le prix de sortie."
            if p["paper"]:
                _close_paper(p, price, "manuel")
            else:
                ok, msg = journal.apply(dict(op="add", pair=p["sym"] + "USDT", side=p["side"], entry=p["entry"], stop=p["stop"],
                                             exit=price, fv=p.get("fv", ""), setup="Trade suivi"))
                if not ok:
                    return False, msg
                _d["open"][:] = [x for x in _d["open"] if x["id"] != p["id"]]
        elif op == "delete":
            _d["open"][:] = [x for x in _d["open"] if x["id"] != d.get("id")]
        elif op == "reset_paper":
            _d["paper"].clear()
            _d["open"][:] = [x for x in _d["open"] if not x["paper"]]
        else:
            return False, "Action inconnue."
        _save()
    return True, ""


def _alert(p, key, text):
    """Une alerte par trade et par motif (le funding : une fois par 8 h)."""
    fl = p["flags"]
    now = time.time()
    if key == "fund":
        if now - fl.get("fund", 0) < 8 * 3600:
            return False
    elif fl.get(key):
        return False
    fl[key] = now
    alertes.send("📌 <b>%s %s</b> · %s" % (p["sym"], p["side"], text), urgent=True)
    return True


def check(c):
    """Surveille les positions ouvertes. c = resultat de crypto.evaluate (ou None)."""
    c = c or {}
    changed = False
    with _lock:
        for p in list(_d["open"]):
            price = crypto.price(p["sym"])
            if price is None:
                continue
            hit, r = _hit(p, price), r_of(p, price)
            if p["paper"]:
                if hit:
                    _close_paper(p, p["stop"] if hit == "stop" else p["target"], hit)
                    changed = True
                continue
            if hit == "stop":
                changed |= _alert(p, "stop", "stop touché (%g). Clôture ton trade." % p["stop"])
            elif hit == "target":
                changed |= _alert(p, "target", "objectif atteint (%g). Pense à sécuriser." % p["target"])
            elif r <= NEAR_STOP_R:
                changed |= _alert(p, "near", "proche du stop : %+.1f R" % r)
            if c.get("verdict") == "r" and p.get("fv") != "r":
                changed |= _alert(p, "fv", "le feu vert est passé au rouge : %s" % c.get("sub", ""))
            for n in c.get("news", []):
                if n.get("lvl") == 2 and n["ts"] > p["ts"] and p["sym"] in n.get("coins", []):
                    changed |= _alert(p, "n_" + n["id"][:12], "titre critique : %s" % n.get("en", n.get("title", ""))[:140])
            f = next((x.get("funding") for x in c.get("deriv", []) if x["sym"] == p["sym"]), None)
            if f is not None and abs(f) >= FUND_ALERT:
                changed |= _alert(p, "fund", "funding extrême %+.3f %%" % f)
        if changed:
            _save()


def run(get_crypto):
    """Boucle d'arriere-plan (thread daemon) : ferme les trades simules et surveille les trades reels."""
    while True:
        try:
            c = get_crypto()
            _last["verdict"] = (c or {}).get("verdict", "")
            check(c)
        except Exception:
            pass
        time.sleep(5)
