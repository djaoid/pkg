"""Radar : scanner Forex + Crypto integre au Macro Terminal.
Classe 38 paires (28 Forex + 10 cryptos) par score, propose 3 opportunites maximum sans doublon d'exposition,
calcule stop / objectif / taille de position, et teste ses propres regles sur 60 jours.
Branche directement sur le feu vert Forex, le feu vert crypto, le calendrier et le journal : aucun port a lancer.
Trades suivis cote serveur : alertes Telegram a 1R, au stop et a l'objectif meme si la page est fermee.
Ca filtre et classe les setups, ca ne predit pas le marche."""
import json
import os
import sys
import threading
import time
import urllib.request
import uuid

import numpy as np
import pandas as pd
import yfinance as yf

import alertes
import crypto
import journal

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "radar_suivis.json")
EVERY = 45                 # secondes entre deux analyses completes
TRACK_EVERY = 5            # secondes entre deux verifications des trades suivis
ALERT_COOLDOWN_H = 4       # une meme opportunite n'est annoncee qu'une fois par 4 h
CUR = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
USD = {"EUR": ("EURUSD=X", False), "GBP": ("GBPUSD=X", False), "AUD": ("AUDUSD=X", False), "NZD": ("NZDUSD=X", False),
       "JPY": ("USDJPY=X", True), "CHF": ("USDCHF=X", True), "CAD": ("USDCAD=X", True)}
PAIRS = ("EURUSD GBPUSD AUDUSD NZDUSD USDJPY USDCHF USDCAD EURGBP EURJPY EURCHF EURAUD EURCAD EURNZD GBPJPY GBPCHF "
         "GBPAUD GBPCAD GBPNZD AUDJPY AUDCHF AUDCAD AUDNZD NZDJPY NZDCHF NZDCAD CADJPY CADCHF CHFJPY").split()
CRYPTO = dict(BTC="BTC-USD", ETH="ETH-USD", SOL="SOL-USD", XRP="XRP-USD", BNB="BNB-USD", ADA="ADA-USD",
              DOGE="DOGE-USD", AVAX="AVAX-USD", LINK="LINK-USD", LTC="LTC-USD")

_lock = threading.RLock()
_out = {}                  # derniere analyse (remplacee d'un bloc, jamais modifiee sur place)
_bt = {"t": 0, "d": {}}
_held = {}                 # opportunite gardee 3 min pour eviter le clignotement
_alerted = {}
_tr = {"open": [], "done": []}


def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            _tr.update(json.load(f))
    except Exception:
        pass


def _save():
    try:
        with open(FILE + ".tmp", "w", encoding="utf-8") as f:
            json.dump(_tr, f, ensure_ascii=False)
        os.replace(FILE + ".tmp", FILE)
    except Exception:
        pass


_load()


# ------------------------------------------------------------------ donnees
def px(syms):
    return yf.download(syms, period="5d", interval="1h", progress=False, group_by="column")["Close"].ffill().dropna()


def ohlc(syms):
    """Vraies bougies 1 h (haut, bas, cloture) par symbole."""
    out = {}
    try:
        df = yf.download(syms, period="60d", interval="1h", progress=False, group_by="ticker", threaded=True)
    except Exception:
        return out
    for s in syms:
        try:
            d = df[s][["High", "Low", "Close"]].dropna()
            if len(d) > 60:
                out[s] = d
        except Exception:
            pass
    return out


def ind(d):
    c, h, l = d["Close"], d["High"], d["Low"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    dl = c.diff()
    up, dn = dl.clip(lower=0).rolling(14).mean(), (-dl.clip(upper=0)).rolling(14).mean()
    return (float(tr.rolling(14).mean().iloc[-1]), float(c.ewm(span=20).mean().iloc[-1]), float(c.ewm(span=50).mean().iloc[-1]),
            float(100 - 100 / (1 + up.iloc[-1] / (dn.iloc[-1] or 1e-12))))


def tfx(c, rule, a, b):
    r = c.resample(rule).last().dropna()
    if len(r) < b + 2:
        return 0
    x, y = float(r.ewm(span=a).mean().iloc[-1]), float(r.ewm(span=b).mean().iloc[-1])
    return 1 if r.iloc[-1] > y and x > y else -1 if r.iloc[-1] < y and x < y else 0


def quotes():
    """Prix en direct et vrai spread : Binance (crypto) et MetaTrader 5 (forex), si disponibles."""
    q = {}
    try:
        for t in json.load(urllib.request.urlopen("https://api.binance.com/api/v3/ticker/bookTicker", timeout=3)):
            for k in CRYPTO:
                if t["symbol"] == k + "USDT":
                    q[k + "USD"] = (float(t["bidPrice"]), float(t["askPrice"]), "Binance")
    except Exception:
        pass
    try:
        import MetaTrader5 as mt5
        if mt5.initialize():
            for p in PAIRS:
                t = mt5.symbol_info_tick(p)
                if t and t.bid and t.ask and time.time() - t.time < 120:
                    q[p] = (t.bid, t.ask, "MT5")
    except Exception:
        pass
    return q


def backtest(items):
    """Rejoue les regles sur 60 jours : taux de reussite et R moyen reels."""
    res = {"all": [], "trend": [], "filt": []}
    for i in items:
        d = i["d"]
        n = len(d)
        if n < 400:
            continue
        c, h, l = d["Close"].values, d["High"].values, d["Low"].values
        pc = np.roll(c, 1)
        atr = pd.Series(np.maximum(h - l, np.maximum(abs(h - pc), abs(l - pc)))).rolling(14).mean().values
        e20, e50 = pd.Series(c).ewm(span=20).mean().values, pd.Series(c).ewm(span=50).mean().values
        for t in range(130, n - 48, 6):
            comb = 0.6 * np.log(c[t] / c[t - 24]) + 0.4 * np.log(c[t] / c[t - 120])
            a = atr[t]
            if not comb or not a > 0:
                continue
            sg = 1 if comb > 0 else -1
            sw = l[t - 23:t + 1].min() if sg > 0 else h[t - 23:t + 1].max()
            sd = max(1.2 * a, (c[t] - sw if sg > 0 else sw - c[t]) + 0.25 * a)
            ext = h[t - 119:t + 1].max() if sg > 0 else l[t - 119:t + 1].min()
            room = (ext - c[t]) * sg
            td = 2.5 * sd if room < 0.3 * sd else min(3 * sd, 0.95 * room)
            rr, x = td / sd, 0
            for k in range(t + 1, t + 49):
                if (l[k] <= c[t] - sd) if sg > 0 else (h[k] >= c[t] + sd):
                    x = -1
                    break
                if (h[k] >= c[t] + td) if sg > 0 else (l[k] <= c[t] - td):
                    x = rr
                    break
            else:
                x = (c[t + 48] - c[t]) * sg / sd
            al = (c[t] > e50[t] and e20[t] > e50[t]) if sg > 0 else (c[t] < e50[t] and e20[t] < e50[t])
            res["all"].append(x)
            if al:
                res["trend"].append(x)
                if rr >= 2 and sd <= 3 * a:
                    res["filt"].append(x)
    return {k: dict(n=len(v), win=round(100 * sum(y > 0 for y in v) / len(v)), avg=round(float(np.mean(v)), 2)) for k, v in res.items() if v}


def strength(v, n):
    sub = v.tail(n)
    lg = np.log(sub.iloc[-1] / sub.iloc[0])
    tot = lg[CUR].sum()
    return {c: float((lg[c] - (tot - lg[c]) / 7) * 100) for c in CUR}


# ------------------------------------------------------------------ contexte : journal, pause
def _pair_stats():
    """R moyen par paire dans ton vrai journal (BTC/USDT et BTCUSD comptent pour la meme paire)."""
    d = {}
    for t in journal.state()["trades"]:
        p = (t.get("pair") or "").upper().replace("/", "").replace("-", "")
        p = p[:-1] if p.endswith("USDT") else p
        d.setdefault(p, []).append(t["r"])
    return {p: dict(n=len(v), avg=round(sum(v) / len(v), 2)) for p, v in d.items()}


def _pause():
    """Garde-fous du jour (perte max, pertes de suite, trades max) : memes limites que les alertes Telegram."""
    try:
        return [txt for _, txt in alertes._garde_today(crypto.GARDE)]
    except Exception:
        return []


# ------------------------------------------------------------------ analyse
def build(get_fv, get_crypto, get_events):
    first = "rows" not in _out
    fx, cr = px([s for s, _ in USD.values()]), px(list(CRYPTO.values()))
    Q = quotes()
    fxo, cro = ohlc([p + "=X" for p in PAIRS]), ohlc(list(CRYPTO.values()))
    v = pd.DataFrame(index=fx.index)
    v["USD"] = 1.0
    for c, (s, inv) in USD.items():
        v[c] = 1 / fx[s] if inv else fx[s]
    s1, s5 = strength(v, 24), strength(v, len(v))
    items = []
    for p in PAIRS:
        b, q = p[:3], p[3:]
        d = fxo.get(p + "=X")
        if d is None:
            z = v[b] / v[q]
            d = pd.DataFrame({"Close": z, "High": z, "Low": z})
        items.append(dict(sym=p, cls="Forex", d1=s1[b] - s1[q], d5=s5[b] - s5[q], ser=d["Close"], d=d, b=b, q=q,
                          usdq=float(v[q].iloc[-1]), dec=3 if q == "JPY" else 5))
    for k, s in CRYPTO.items():
        x = cr[s]
        items.append(dict(sym=k + "USD", cls="Crypto", d=cro.get(s, pd.DataFrame({"Close": x, "High": x, "Low": x})),
                          d1=float(np.log(x.iloc[-1] / x.iloc[-24]) * 100), d5=float(np.log(x.iloc[-1] / x.iloc[0]) * 100),
                          ser=x, b=k, q="USD", usdq=1.0, dec=4 if x.iloc[-1] < 10 else 2))
    scale = {c: max(abs(0.6 * i["d1"] + 0.4 * i["d5"]) for i in items if i["cls"] == c) or 1 for c in ("Forex", "Crypto")}

    def safe(f):
        try:
            return f()
        except Exception:
            return None
    # contexte : feux verts (Forex et crypto), annonces proches, journal
    fv, cfv, cal = safe(get_fv), safe(get_crypto), safe(get_events) or []
    ver = {"Forex": (fv or {}).get("verdict"), "Crypto": (cfv or {}).get("verdict")}
    pstats, pause = _pair_stats(), _pause()
    now, hot = time.time(), {}
    for e in cal:
        try:
            m = (pd.Timestamp(e["date"]).timestamp() - now) / 60
        except Exception:
            continue
        if e.get("impact") == "High" and -15 <= m <= 60:
            hot[e["country"]] = "%s %s (%+d min)" % (e["country"], e.get("ft") or e.get("title", ""), m)
    for i in items:
        comb = 0.6 * i["d1"] + 0.4 * i["d5"]
        long_ = comb > 0
        i["dir"] = "Long" if long_ else "Short"
        sc, why, block = 55 * abs(comb) / scale[i["cls"]], [], False
        if i["cls"] == "Forex":
            st, wk = (i["b"], i["q"]) if long_ else (i["q"], i["b"])
            why.append("%s forte, %s faible" % (st, wk))
        else:
            why.append("%+.1f %% sur 24 h, %+.1f %% sur 5 jours" % (i["d1"], i["d5"]))
        if i["d1"] * i["d5"] > 0:
            sc += 15
            why.append("Tendance 24 h et 5 jours dans le même sens")
        else:
            why.append("Tendance 24 h et 5 jours contradictoires")
        vv = ver[i["cls"]]
        sc += {"g": 15, "a": 7, "r": -15}.get(vv, 7)
        if vv:
            why.append("Feu vert %s : %s" % ("Forex" if i["cls"] == "Forex" else "crypto", {"g": "vert", "a": "orange", "r": "rouge"}[vv]))
        for c in ({i["b"], i["q"]} if i["cls"] == "Forex" else {"USD"}):
            if c in hot:
                sc -= 30 if i["cls"] == "Forex" else 10
                block = block or i["cls"] == "Forex"
                why.append("Annonce proche : " + hot[c])
        pr = pstats.get(i["sym"])
        if pr and pr["n"] >= 3:
            sc += 10 if pr["avg"] > 0 else -10
            why.append("Dans ton journal : %sR de moyenne sur cette paire" % pr["avg"])
        ser, d, fxc = i["ser"], i["d"], i["cls"] == "Forex"
        price, sg = float(ser.iloc[-1]), 1 if long_ else -1
        qt = Q.get(i["sym"])
        src = qt[2] if qt else "Yahoo (différé)"
        price = (qt[0] + qt[1]) / 2 if qt else price
        atr, e20, e50, rsi = ind(d)
        atr = atr if atr > 0 else price * 0.002
        age = (pd.Timestamp.now(tz="UTC") - d.index[-1]).total_seconds() / 3600
        if age > (4 if fxc else 3):
            sc -= 40
            block = True
            why.append("Données anciennes ou marché fermé")
        tr_ = 1 if price > e50 and e20 > e50 else -1 if price < e50 and e20 < e50 else 0
        t4, tdy = tfx(ser, "4h", 20, 50), tfx(ser, "1D", 5, 10)
        if t4 == sg:
            sc += 8
            why.append("Tendance 4 h alignée")
        elif t4 == -sg:
            sc -= 12
            why.append("Contre la tendance 4 h")
        if tdy == -sg:
            sc -= 8
            why.append("Contre la tendance du jour")
        if tr_ == sg:
            sc += 10
            why.append("Tendance 1 h alignée (moyennes 20/50)")
        elif tr_ == -sg:
            sc -= 15
            why.append("Contre la tendance 1 h")
        if (long_ and rsi > 75) or (not long_ and rsi < 25):
            sc -= 10
            why.append("RSI extrême (%d) : risque de retournement" % rsi)
        if abs(price - e20) > 2.5 * atr:
            sc -= 10
            why.append("Prix trop étiré de sa moyenne : mieux vaut attendre un repli")
        if fxc and not 7 <= pd.Timestamp.now(tz="UTC").hour < 17:
            sc -= 8
            why.append("Hors heures Londres/New York : liquidité faible")
        cost = (qt[1] - qt[0]) if qt else price * (0.0006 if not fxc else 0.00012 if "USD" in i["sym"] else 0.0002)  # spread estime
        swing = float(d["Low"].tail(24).min() if long_ else d["High"].tail(24).max())
        stop_d = max(1.2 * atr, (price - swing if long_ else swing - price) + 0.25 * atr + cost)
        if stop_d > 3 * atr:
            sc -= 15
            why.append("Stop structurel très éloigné : trade peu rentable")
        if cost > 0.15 * stop_d:
            sc -= 10
            why.append("Spread trop grand par rapport au stop")
        ext = float(d["High"].tail(120).max() if long_ else d["Low"].tail(120).min())
        room = (ext - price) * sg
        td = 2.5 * stop_d if room < 0.3 * stop_d else min(3 * stop_d, 0.95 * room)
        rr = (td - cost) / (stop_d + cost)
        stop, target, tp1 = (round(price - sg * stop_d, i["dec"]), round(price + sg * td, i["dec"]), round(price + sg * stop_d, i["dec"]))
        if rr < 2:
            sc -= 20
            why.append("Risque/gain insuffisant (1:%.1f) : un obstacle est trop proche" % rr)
        else:
            sc += 5 if rr >= 2.5 else 0
            why.append("Risque/gain net du spread 1:%.1f, objectif avant l'obstacle des 5 jours" % rr)
        ent = sl = rl = ul = None
        if tr_ == sg and ((long_ and e20 < price) or (not long_ and e20 > price)) and abs(price - e20) > 1.5 * atr:
            sp = price - sg * stop_d
            if abs(e20 - sp) < atr:
                sp = e20 - sg * atr
            ent, sl = round(e20, i["dec"]), round(sp, i["dec"])
            rl = round(abs(price + sg * td - e20) / abs(e20 - sp), 2)
            ul = 1 / (abs(e20 - sp) * i["usdq"])
            why.append("Entrée limite conseillée sur la moyenne 20 (R/R 1:%.1f)" % rl)
        i.update(ent=ent, sl=sl, rl=rl, ul=ul, src=src)
        i.update(score=max(0, min(100, round(sc))), why=why, block=block, price=round(price, i["dec"]),
                 stop=stop, target=target, tp1=tp1, rr=round(rr, 2), u=1 / (stop_d * i["usdq"]))
        i["verdict"] = "Éviter" if block else "Prendre" if i["score"] >= 65 and rr >= 2 else "Surveiller" if i["score"] >= 45 else "Éviter"
    used, n = set(), 0
    for i in sorted(items, key=lambda i: -i["score"]):
        i["top"] = False
        if n >= 3 or not (i["verdict"] == "Prendre" or (_held.get(i["sym"], 0) > now - 180 and i["score"] >= 55 and not i["block"] and i["rr"] >= 1.8)):
            continue
        sg = "+" if i["dir"] == "Long" else "-"
        k = {sg + i["b"], ("-" if sg == "+" else "+") + i["q"]} if i["cls"] == "Forex" else {sg + "CRYPTO"}
        if k & used:
            i["why"].append("Même exposition qu’un meilleur choix : un seul des deux suffit")
            continue
        used |= k
        i["top"] = True
        _held[i["sym"]] = now
        n += 1
    if now - _bt["t"] > 1800:
        _bt["t"] = now
        try:
            _bt["d"] = backtest(items)
        except Exception:
            pass
    # alerte Telegram : nouvelle opportunite (jamais au tout premier calcul, jamais pendant une pause)
    if not first and not pause and alertes._conf.get("radar", True):
        for i in items:
            key = i["sym"] + i["dir"]
            if i["top"] and now - _alerted.get(key, 0) > ALERT_COOLDOWN_H * 3600:
                _alerted[key] = now
                alertes.send("🎯 <b>Radar : %s %s</b> · score %d\nEntrée %s · Stop %s · Objectif %s · R/R 1:%s\n%s" % (
                    i["sym"], i["dir"], i["score"], i["price"], i["stop"], i["target"], i["rr"], i["why"][0]))
    keys = ("sym", "cls", "dir", "score", "verdict", "why", "price", "stop", "target", "tp1", "rr", "u", "top", "ent", "sl", "rl", "ul", "src")
    rows = [{k: i[k] for k in keys} for i in sorted(items, key=lambda i: -i["score"])]
    return dict(rows=rows, bt=dict(_bt["d"]), fv=ver["Forex"], cfv=ver["Crypto"], pause=pause, updated=now)


# ------------------------------------------------------------------ trades suivis (cote serveur)
def _price(sym, rows):
    if sym.endswith("USD") and sym[:-3] in crypto.COINS:
        v = crypto.price(sym[:-3])
        if v:
            return v
    r = rows.get(sym)
    return r["price"] if r else None


def _tstats():
    d = _tr["done"]
    w = sum(1 for t in d if t["R"] > 0)
    return dict(n=len(d), wins=w, net=round(sum(t["R"] for t in d), 2), rate=round(w / len(d) * 100) if d else None)


def state():
    with _lock:
        ready = "rows" in _out
        return dict(_out, ready=ready, err=_out.get("err"), track=[dict(t) for t in _tr["open"]],
                    done=list(reversed(_tr["done"][-8:])), tstats=_tstats(), now=time.time())


def apply(d):
    """Actions de l'interface : follow (sym), remove (id), clear. -> (ok, message)"""
    op = d.get("op")
    with _lock:
        if op == "follow":
            r = next((x for x in _out.get("rows", []) if x["sym"] == d.get("sym")), None)
            if not r:
                return False, "Paire introuvable : attends le prochain calcul."
            if any(t["sym"] == r["sym"] for t in _tr["open"]):
                return False, "Ce trade est déjà suivi."
            _tr["open"].append(dict(id=uuid.uuid4().hex[:8], ts=time.time(), sym=r["sym"], dir=r["dir"], entry=r["price"], stop=r["stop"],
                                    target=r["target"], tp1=r["tp1"], rr=r["rr"], be=False, p=r["price"]))
        elif op == "remove":
            _tr["open"] = [t for t in _tr["open"] if t["id"] != d.get("id")]
        elif op == "clear":
            _tr["done"].clear()
        else:
            return False, "Action inconnue."
        _save()
    return True, ""


def _check_track():
    with _lock:
        rows = {r["sym"]: r for r in _out.get("rows", [])}
        changed = False
        for t in list(_tr["open"]):
            p = _price(t["sym"], rows)
            if p is None:
                continue
            s = 1 if t["dir"] == "Long" else -1
            t["p"] = p
            res = None
            if (p - t["stop"]) * s <= 0:
                res = ("stop", 0.0 if t["be"] else -1.0, "stop touché (%g)" % t["stop"])
            elif (p - t["target"]) * s >= 0:
                res = ("obj", t["rr"], "objectif atteint (%g)" % t["target"])
            elif not t["be"] and (p - t["tp1"]) * s >= 0:
                t["be"] = True
                changed = True
                alertes.send("📌 <b>Radar %s %s</b> · 1R atteint : passe ton stop à l'entrée (%g)." % (t["sym"], t["dir"], t["entry"]), urgent=True)
            if res:
                _tr["open"].remove(t)
                _tr["done"].append(dict(sym=t["sym"], dir=t["dir"], entry=t["entry"], ts=t["ts"], end=time.time(), st=res[0], R=round(res[1], 2)))
                _tr["done"][:] = _tr["done"][-300:]
                changed = True
                alertes.send("📌 <b>Radar %s %s</b> · %s : %+.1f R" % (t["sym"], t["dir"], res[2], res[1]), urgent=True)
        if changed:
            _save()


def _track_loop():
    while True:
        try:
            _check_track()
        except Exception:
            pass
        time.sleep(TRACK_EVERY)


def run(get_fv, get_crypto, get_events):
    """Boucle d'arriere-plan (thread daemon) : analyse toutes les 45 s + surveillance des trades suivis."""
    global _out
    threading.Thread(target=_track_loop, daemon=True).start()
    while True:
        try:
            res = build(get_fv, get_crypto, get_events)
            with _lock:
                _out = res
        except Exception as e:
            with _lock:
                _out = dict(_out, err=str(e)[:120])
        time.sleep(EVERY)
