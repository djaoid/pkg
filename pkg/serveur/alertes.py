"""Alertes Telegram : annonce publiee, annonce imminente, changement du feu vert, prix qui touche un niveau.
Tourne en arriere-plan dans le serveur. Reglages dans « Réglages » de l'application (ou alertes_config.json)."""
import html
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime

import journal

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
CONF = os.path.join(_dir, "alertes_config.json")
STATE = os.path.join(_dir, "alertes_etat.json")
CUR = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
DEFAULT = dict(token="", chat_id="", annonces=True, avant_min=5, impact="High", devises=CUR[:], feuvert=True, prix=True,
               niveaux=[], resume=True, resume_h=8, crypto=True,
               crypto_news=True, radar=True, nuit_mouv=2.0, nuit_cassure=True, garde=True, silence=False, silence_de=23, silence_a=7)
_lock = threading.Lock()
_conf = dict(DEFAULT)
_st = dict(sent=[], warned=[], fv=None, init=False, log=[], cfv=None, fw={})
_pend = {"v": None, "n": 0}
_pendc = {"v": None, "n": 0}


def _read(path, into):
    try:
        with open(path, encoding="utf-8") as f:
            into.update(json.load(f))
    except Exception:
        pass


def _write(path, data):
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False)
    except Exception:
        pass


_read(CONF, _conf)
_read(STATE, _st)


# ------------------------------------------------------------------ Telegram
def _api(method, **params):
    url = "https://api.telegram.org/bot%s/%s" % (_conf["token"], method)
    data = urllib.parse.urlencode(params).encode()
    return json.load(urllib.request.urlopen(urllib.request.Request(url, data=data), timeout=12))


def _silent():
    """Heures de silence (heure locale) : seules les alertes urgentes passent."""
    if not _conf.get("silence"):
        return False
    h, a, b = datetime.now().hour, int(_conf.get("silence_de", 23)), int(_conf.get("silence_a", 7))
    return (a <= h < b) if a < b else (h >= a or h < b)


def send(text, urgent=False):
    """-> (ok, message). Jamais d'exception. urgent=True : passe meme pendant les heures de silence."""
    if not _conf["token"] or not _conf["chat_id"]:
        return False, "Telegram non configuré (jeton ou chat manquant)."
    if not urgent and _silent():
        return False, "Heures de silence."
    try:
        r = _api("sendMessage", chat_id=_conf["chat_id"], text=text, parse_mode="HTML", disable_web_page_preview="true")
        if r.get("ok"):
            with _lock:
                _st["log"] = ([dict(ts=time.time(), text=re.sub(r"<[^>]+>", "", text))] + _st["log"])[:15]
                _write(STATE, _st)
            return True, "Envoyé."
        return False, str(r.get("description", "refusé par Telegram"))
    except Exception as e:
        return False, "Telegram injoignable : %s" % e


def detect_chat():
    """Trouve ton chat_id apres un message envoye a ton bot."""
    if not _conf["token"]:
        return False, "Colle d'abord le jeton du bot."
    try:
        r = _api("getUpdates", limit=20)
        for u in reversed(r.get("result", [])):
            m = u.get("message") or u.get("channel_post") or {}
            if m.get("chat", {}).get("id"):
                _conf["chat_id"] = str(m["chat"]["id"])
                _write(CONF, _conf)
                return True, _conf["chat_id"]
        return False, "Aucun message reçu : ouvre ton bot dans Telegram, envoie-lui « /start », puis réessaie."
    except Exception as e:
        return False, "Jeton invalide ou Telegram injoignable : %s" % e


# ------------------------------------------------------------------ reglages
def public():
    c = dict(_conf)
    c["has_token"] = bool(c.pop("token"))
    c["log"] = _st["log"]
    return c


def update(d):
    with _lock:
        for k in DEFAULT:
            if k in d and k != "token":
                _conf[k] = d[k]
        if d.get("token"):
            _conf["token"] = str(d["token"]).strip()
        if "chat_id" in d:
            _conf["chat_id"] = str(d["chat_id"]).strip()
        _write(CONF, _conf)


# ------------------------------------------------------------------ bon / mauvais (meme logique que l'ecran)
_INV = re.compile(r"unemployment|jobless|claims|claimant|deficit|layoff|redundanc", re.I)


def _num(v):
    m = re.match(r"^\s*[<>]?(-?\d+(?:[.,]\d+)?)\s*([%KMBT]?)", re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", str(v or "").replace(" ", "")), re.I)
    return float(m.group(1).replace(",", ".")) * {"K": 1e3, "M": 1e6, "B": 1e9, "T": 1e12}.get(m.group(2).upper(), 1) if m else None


def _better(t, a, b):
    x, y = _num(a), _num(b)
    if x is None or y is None or x == y:
        return 0
    return (1 if x > y else -1) * (-1 if _INV.search(t) else 1)


def _key(e):
    return "%s|%s|%s" % (e.get("country"), e.get("title"), e.get("date"))


def _ok_impact(e):
    return {"High": 3, "Medium": 2, "Low": 1}.get(e.get("impact"), 0) >= {"High": 3, "Medium": 2, "Low": 1}[_conf["impact"]]


# ------------------------------------------------------------------ verifications
def check_events(events):
    first = not _st["init"]
    for e in events or []:
        if e.get("country") not in _conf["devises"] or not _ok_impact(e):
            continue
        k, t = _key(e), e.get("ft") or e.get("title", "")
        try:
            m = (datetime.fromisoformat(e["date"]).timestamp() - time.time()) / 60
        except Exception:
            continue
        if e.get("actual"):
            if k in _st["sent"]:
                continue
            _st["sent"].append(k)
            if first or not _conf["annonces"] or m < -180:  # premier lancement / vieille annonce : on ne spamme pas
                continue
            q = _better(e.get("title", ""), e["actual"], e.get("forecast") if _num(e.get("forecast")) is not None else e.get("previous"))
            verdict = "▲ meilleur que prévu" if q > 0 else "▼ moins bon que prévu" if q < 0 else "= en ligne"
            send("📊 <b>%s %s</b>\nActuel : <b>%s</b> · Prévu : %s · Préc. : %s\n%s" % (
                e["country"], t, e["actual"], e.get("forecast") or "—", e.get("previous") or "—", verdict))
        elif _conf["avant_min"] and 0 < m <= _conf["avant_min"] and k not in _st["warned"] and e.get("impact") == "High":
            _st["warned"].append(k)
            send("⏰ <b>Dans %d min</b> : %s %s\nPrévu : %s · Préc. : %s" % (
                round(m), e["country"], t, e.get("forecast") or "—", e.get("previous") or "—"))
    _st["sent"], _st["warned"] = _st["sent"][-600:], _st["warned"][-300:]
    _st["init"] = True


def check_feuvert(fv):
    if not fv or not _conf["feuvert"]:
        return
    v = fv.get("verdict")
    if v == _st["fv"]:
        _pend.update(v=None, n=0)
        return
    _pend["n"] = _pend["n"] + 1 if _pend["v"] == v else 1
    _pend["v"] = v
    if _pend["n"] < 2:  # il faut 2 lectures de suite : evite les faux changements
        return
    old, _st["fv"] = _st["fv"], v
    _pend.update(v=None, n=0)
    if old is None:
        return
    ico = {"g": "🟢", "a": "🟠", "r": "🔴"}.get(v, "⚪")
    send("%s <b>%s</b>\n%s" % (ico, fv.get("label", ""), fv.get("sub", "")))


def check_crypto(c):
    """Alertes crypto : changement du feu vert crypto, funding extreme (marche charge en longs ou en shorts)."""
    if not c or not _conf.get("crypto", True):
        return
    v = c.get("verdict")
    if v and v != _st.get("cfv"):
        _pendc["n"] = _pendc["n"] + 1 if _pendc["v"] == v else 1
        _pendc["v"] = v
        if _pendc["n"] >= 2:  # 2 lectures de suite : evite les faux changements
            old, _st["cfv"] = _st.get("cfv"), v
            _pendc.update(v=None, n=0)
            if old is not None:
                send("%s <b>Crypto : %s</b>\n%s" % ({"g": "🟢", "a": "🟠", "r": "🔴"}.get(v, "⚪"), c.get("label", ""), c.get("sub", "")))
    else:
        _pendc.update(v=None, n=0)
    fw = _st.setdefault("fw", {})
    for r in c.get("deriv", []):
        f = r.get("funding")
        if f is not None and abs(f) >= 0.05 and time.time() - fw.get(r["sym"], 0) > 8 * 3600:
            fw[r["sym"]] = time.time()
            send("⚠️ <b>Funding %s %+.3f %%</b> : marché chargé en %s" % (r["sym"], f, "longs" if f > 0 else "shorts"), urgent=True)
    _crypto_night(c)


def _garde_today(g):
    """Garde-fous du jour d'apres le journal : -> liste de motifs atteints."""
    t0 = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    tr = [t for t in journal.state()["trades"] if t["ts"] >= t0]
    out, total, streak = [], sum(t["r"] for t in tr), 0
    for t in reversed(tr):
        if t["r"] < 0:
            streak += 1
        else:
            break
    if total <= -g["max_r"]:
        out.append(("perte", "Perte du jour %+.1f R : limite de -%g R atteinte" % (total, g["max_r"])))
    if streak >= g["max_losses"]:
        out.append(("serie", "%d pertes de suite : pause" % streak))
    if len(tr) >= g["max_trades"]:
        out.append(("nb", "%d trades aujourd'hui : limite atteinte" % len(tr)))
    return out


def _crypto_night(c):
    """Surveillance crypto de nuit : titre critique, mouvement brusque du BTC, cassures, garde-fous du jour."""
    now = time.time()
    first = not _st.get("cinit")
    if _conf.get("crypto_news", True):
        sent = _st.setdefault("cnews", [])
        for n in c.get("news", []):
            if n.get("lvl") == 2 and n["id"] not in sent and now - n["ts"] <= 1200:
                sent.append(n["id"])
                send("🚨 <b>Actu crypto critique</b> · %s%s\n%s" % (
                    n.get("src", ""), " · " + "/".join(n["coins"]) if n.get("coins") else "", html.escape(n.get("title", ""))), urgent=True)
        _st["cnews"] = sent[-200:]
    mv = c.get("move")
    if mv and abs(mv["pct"]) >= float(_conf.get("nuit_mouv", 2.0)) and now - _st.get("mvt", 0) > 3600:
        _st["mvt"] = now
        send("⚡ <b>BTC %+.1f %% en %d min</b>" % (mv["pct"], mv["min"]), urgent=True)
    a = c.get("alerts") or {}
    if _conf.get("nuit_cassure", True):
        side = a.get("ma50")
        if side and _st.get("ma50") and side != _st["ma50"]:
            send("📉 <b>BTC passe %s sa moyenne 50 jours</b>" % ("au-dessus de" if side == "above" else "sous"), urgent=True)
        if side:
            _st["ma50"] = side
        day = time.strftime("%Y-%m-%d", time.gmtime(now))
        for key, txt in (("lo", "casse le plus bas de la veille"), ("hi", "casse le plus haut de la veille")):
            if a.get(key) and _st.get("brk_" + key) != day:
                _st["brk_" + key] = day
                if not first:
                    send("📉 <b>BTC %s</b>" % txt, urgent=True)
    g = c.get("garde")
    if g and _conf.get("garde", True):
        day = datetime.now().strftime("%Y-%m-%d")
        try:
            for code, txt in _garde_today(g):
                if _st.get("gd_" + code) != day:
                    _st["gd_" + code] = day
                    send("⛔ <b>Garde-fou</b> : %s" % txt)
        except Exception:
            pass
    _st["cinit"] = True


def check_prices(price):
    if not _conf["prix"]:
        return
    changed = False
    for n in _conf["niveaux"]:
        if n.get("done"):
            continue
        try:
            p = price(n["sym"])
        except Exception:
            p = None
        if p is None:
            continue
        v = float(n["val"])
        if (n["op"] == ">" and p >= v) or (n["op"] == "<" and p <= v):
            n["done"] = True
            changed = True
            send("🎯 <b>%s</b> %s %s\nPrix actuel : %s" % (n["sym"], "≥" if n["op"] == ">" else "≤", n["val"], p))
    if changed:
        _write(CONF, _conf)


def run(get_events, get_fv, get_price, get_crypto=None):
    """Boucle d'arriere-plan (appelee dans un thread daemon)."""
    while True:
        try:
            if _conf["token"] and _conf["chat_id"]:
                check_events(get_events())
                check_feuvert(get_fv())
                check_prices(get_price)
                if get_crypto:
                    check_crypto(get_crypto())
                _write(STATE, _st)
        except Exception:
            pass
        time.sleep(10)
