"""Charts : bougies (Yahoo Finance), plans de trade sauvegardes par actif, alertes Telegram quand le prix touche l'entree.
Le terminal ne passe aucun ordre : il sert a preparer le plan avant de trader chez ton broker."""
import json
import os
import sys
import threading
import time

import pandas as pd

import alertes

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
FILE = os.path.join(_dir, "charts_plans.json")

FX = ("EURUSD GBPUSD AUDUSD NZDUSD USDJPY USDCHF USDCAD EURGBP EURJPY EURCHF EURAUD EURCAD EURNZD GBPJPY GBPCHF GBPAUD "
      "GBPCAD GBPNZD AUDJPY AUDCHF AUDCAD AUDNZD NZDJPY NZDCHF NZDCAD CADJPY CADCHF CHFJPY").split()
OTHER = [("XAUUSD", "Or (XAU/USD)", "GC=F", 0.1), ("XAGUSD", "Argent (XAG/USD)", "SI=F", 0.01),
         ("USOIL", "Pétrole WTI", "CL=F", 0.01), ("UKOIL", "Pétrole Brent", "BZ=F", 0.01),
         ("US500", "S&P 500", "^GSPC", 1.0), ("NAS100", "Nasdaq 100", "^NDX", 1.0), ("US30", "Dow Jones", "^DJI", 1.0),
         ("GER40", "DAX 40", "^GDAXI", 1.0), ("DXY", "Indice dollar", "DX-Y.NYB", 0.01),
         ("BTCUSD", "Bitcoin", "BTC-USD", 1.0), ("ETHUSD", "Ethereum", "ETH-USD", 0.1), ("SOLUSD", "Solana", "SOL-USD", 0.01),
         ('BNBUSD', 'BNB', 'BNB-USD', 0.1),
         ('XRPUSD', 'XRP', 'XRP-USD', 0.0001),
         ('DOGEUSD', 'Dogecoin', 'DOGE-USD', 1e-05),
         ('ADAUSD', 'Cardano', 'ADA-USD', 0.0001),
         ('AVAXUSD', 'Avalanche', 'AVAX-USD', 0.01),
         ('LINKUSD', 'Chainlink', 'LINK-USD', 0.01),
         ('LTCUSD', 'Litecoin', 'LTC-USD', 0.01),
         ('DOTUSD', 'Polkadot', 'DOT-USD', 0.001),
         ('TRXUSD', 'Tron', 'TRX-USD', 0.0001),
         ('BCHUSD', 'Bitcoin Cash', 'BCH-USD', 0.1),
         ('NEARUSD', 'NEAR', 'NEAR-USD', 0.001),
         ('ATOMUSD', 'Cosmos', 'ATOM-USD', 0.001),
         ('UNIUSD', 'Uniswap', 'UNI7083-USD', 0.001),
         ('SHIBUSD', 'Shiba Inu', 'SHIB-USD', 1e-07),
         ('PEPEUSD', 'Pepe', 'PEPE24478-USD', 1e-07),
         ('SUIUSD', 'Sui', 'SUI20947-USD', 0.0001),
         ('APTUSD', 'Aptos', 'APT21794-USD', 0.001),
         ('ARBUSD', 'Arbitrum', 'ARB11841-USD', 0.0001),
         ('OPUSD', 'Optimism', 'OP-USD', 0.001),
         ('XLMUSD', 'Stellar', 'XLM-USD', 0.0001),
         ('ETCUSD', 'Ethereum Classic', 'ETC-USD', 0.01),
         ('FILUSD', 'Filecoin', 'FIL-USD', 0.001),
         ('INJUSD', 'Injective', 'INJ-USD', 0.001),
         ('AAVEUSD', 'Aave', 'AAVE-USD', 0.01)]
YAHOO = {p: p + "=X" for p in FX}
YAHOO.update({s: y for s, _, y, _ in OTHER})
PIP = {s: p for s, _, _, p in OTHER}

# unite -> (profondeur Yahoo, intervalle Yahoo, secondes par bougie, regroupement)
TF = {"M1": ("5d", "1m", 60, None), "M5": ("1mo", "5m", 300, None), "M15": ("1mo", "15m", 900, None),
      "H1": ("6mo", "60m", 3600, None), "H4": ("1y", "60m", 14400, "4h"), "D1": ("5y", "1d", 86400, None),
      "W1": ("10y", "1wk", 604800, None)}

_lock = threading.Lock()
_c = {}
_plock = threading.RLock()
_plans = {}


def symbols():
    names = [(p, p[:3] + "/" + p[3:]) for p in FX]
    maj = names[:7]
    return [dict(g="Forex majeures", items=[dict(s=s, n=n) for s, n in maj]),
            dict(g="Forex croisées", items=[dict(s=s, n=n) for s, n in names[7:]]),
            dict(g="Matières premières et indices", items=[dict(s=s, n=n) for s, n, _, _ in OTHER[:9]]),
            dict(g="Crypto", items=[dict(s=s, n=n) for s, n, _, _ in OTHER[9:]])]


def digits(sym):
    if sym.endswith("JPY"):
        return 3
    if sym in FX:
        return 5
    p = PIP.get(sym, 1.0)
    return 2 if p >= 0.01 else len(("%.10f" % p).rstrip("0").split(".")[1]) + 2  # petites cryptos (SHIB, PEPE...) : plus de decimales


def candles(sym, tf):
    """-> liste de bougies {t (UTC, secondes), o, h, l, c, v}. Leve une exception si Yahoo ne repond pas."""
    if sym not in YAHOO or tf not in TF:
        raise ValueError("Actif ou unité inconnu.")
    per, itv, secs, rs = TF[tf]
    key, ttl = (sym, tf), (10 if secs <= 3600 else 120)
    hit = _c.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with _lock:
        hit = _c.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        try:
            import yfinance as yf
            df = yf.Ticker(YAHOO[sym]).history(period=per, interval=itv, auto_adjust=False)
            if df is None or df.empty:
                raise RuntimeError("Aucune donnée pour %s." % sym)
            daily = secs >= 86400
            if daily:  # une bougie par jour : on garde la date telle quelle (sans decalage de fuseau)
                df.index = pd.DatetimeIndex([pd.Timestamp(i.date()) for i in df.index]).tz_localize("UTC")
            else:
                df.index = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
            if rs:
                df = df.resample(rs, origin="start_day").agg(
                    {"Open": "first", "High": "max", "Low": "min", "Close": "last", "Volume": "sum"}).dropna(subset=["Open"])
            df = df[~df.index.duplicated()].dropna(subset=["Open", "High", "Low", "Close"])
            d = digits(sym)
            out = [dict(t=int(i.timestamp()), o=round(float(r.Open), d), h=round(float(r.High), d), l=round(float(r.Low), d),
                        c=round(float(r.Close), d), v=int(r.Volume) if r.Volume == r.Volume else 0) for i, r in df.iterrows()]
            if not out:
                raise RuntimeError("Aucune donnée pour %s." % sym)
        except Exception:
            if hit:  # source en panne : on garde les dernieres donnees
                return hit[1]
            raise
        _c[key] = (time.time(), out)
        return out


def _last(sym):
    return candles(sym, "D1")[-1]["c"]


def _quote_usd(q):
    """Combien vaut 1 unite de la devise q en dollars."""
    if q == "USD":
        return 1.0
    if q in ("EUR", "GBP", "AUD", "NZD"):
        return _last(q + "USD")
    return 1 / _last("USD" + q)  # JPY, CHF, CAD


def info(sym):
    """Taille d'un pip et valeur d'un pip pour 1 lot standard (100 000 unites), en dollars et en euros."""
    if sym not in YAHOO:
        raise ValueError("Actif inconnu.")
    fx = sym in FX
    pip = (0.01 if sym.endswith("JPY") else 0.0001) if fx else PIP.get(sym, 1.0)
    out = dict(sym=sym, fx=fx, pip=pip, digits=digits(sym), pip_usd=None, eurusd=None)
    try:
        out["eurusd"] = _last("EURUSD")
        if fx:
            out["pip_usd"] = round(100000 * pip * _quote_usd(sym[3:]), 4)
    except Exception:
        pass
    return out


# ------------------------------------------------------------------ plans de trade
def _load():
    try:
        with open(FILE, encoding="utf-8") as f:
            _plans.update(json.load(f))
    except Exception:
        pass


def _save():
    try:
        tmp = FILE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_plans, f, ensure_ascii=False)
        os.replace(tmp, FILE)
    except Exception:
        pass


_load()


def get_plan(sym):
    with _plock:
        return dict(_plans.get(sym) or dict(drawings=[], note=""))


def set_plan(sym, drawings, note):
    if sym not in YAHOO or not isinstance(drawings, list):
        return False
    drawings = [d for d in drawings if isinstance(d, dict) and d.get("type") in ("h", "t", "r", "f", "p")][:200]
    with _plock:
        _plans[sym] = dict(drawings=drawings, note=str(note or "")[:5000], ts=time.time())
        _save()
    return True


def sync_alerts(sym, drawings, price):
    """Cree (ou retire) les alertes Telegram « le prix touche l'entree » des positions marquees d'une cloche.
    Utilise le systeme de niveaux de alertes.py (Forex uniquement)."""
    if sym not in FX:
        return
    want = []
    for d in drawings:
        try:
            if d.get("type") == "p" and d.get("alert"):
                want.append(float(d["entry"]))
        except Exception:
            pass
    try:
        p = price(sym)
    except Exception:
        p = None
    with alertes._lock:
        niv = alertes._conf.setdefault("niveaux", [])
        keep = [n for n in niv if not (n.get("src") == "plan" and n.get("sym") == sym and float(n.get("val", 0)) not in want)]
        have = {float(n["val"]) for n in keep if n.get("src") == "plan" and n.get("sym") == sym}
        for e in want:
            if e not in have and p is not None:
                keep.append(dict(sym=sym, op=">" if e > p else "<", val=e, src="plan"))
        if keep != niv:
            alertes._conf["niveaux"] = keep
            alertes._write(alertes.CONF, alertes._conf)
