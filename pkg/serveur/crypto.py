"""Marche crypto 24h/24 : feu vert crypto, pouls du marche, force relative face au BTC, rotation par categorie,
derives (funding, open interest) et correlations avec les autres marches.
Sources gratuites et sans cle : Binance (prix, funding, open interest), CoinGecko (dominance, categories),
alternative.me (Fear & Greed), Yahoo (Nasdaq, dollar, or). Si une source tombe, le bloc concerne dit « indisponible ».
Le feu vert reutilise la macro, la geopolitique et le VIX de feuvert.py : seuls les criteres propres a la crypto sont nouveaux.
Tous les seuils sont reglables ci-dessous. Ca ne predit pas le marche : ca filtre les moments dangereux ou illisibles."""
import json
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import cryptonews
import feuvert

# ------------------------------------------------------------------ REGLAGES
COINS = ["BTC", "ETH", "SOL", "BNB", "XRP", "DOGE", "ADA", "AVAX", "LINK", "TON"]   # modifie cette liste selon tes cryptos
CATS = [("artificial-intelligence", "IA"), ("meme-token", "Mèmes"), ("layer-1", "Layer 1"),
        ("decentralized-finance-defi", "DeFi"), ("layer-2", "Layer 2")]
FUND_AMBER, FUND_RED = 0.03, 0.06        # funding BTC/ETH par 8 h, en % (|valeur|)
FNG_AMBER, FNG_RED = (20, 80), (10, 90)  # Fear & Greed : extremes
VOL_AMBER, VOL_RED = 6.0, 10.0           # ecart haut/bas du BTC sur 24 h, en %
TREND_FLAT = 1.5                         # BTC a moins de 1,5 % de sa moyenne 50 jours = pas de direction
FRESH_AMBER, FRESH_RED = 120, 600        # secondes : age des prix
GARDE = dict(max_r=2.0, max_trades=3, max_losses=3)  # garde-fous du jour : perte max (en R), trades max, pertes de suite
ATR_MULT = 1.5                           # stop suggere = prix -/+ 1,5 x ATR (14 jours)

_lock = threading.Lock()
_s = dict(spot={}, kl={}, ohlc={}, hvol=None, fund={}, oi={}, fng=None, glob=None, cats={}, corr=None, ts={}, err={})
_hist = []  # (heure, prix BTC) toutes les ~30 s : sert a mesurer le mouvement sur 1 h


def _get(url):
    rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(rq, timeout=12))


def _put(key, val):
    with _lock:
        _s[key] = val
        _s["ts"][key] = time.time()


# ------------------------------------------------------------------ recuperation (arriere-plan)
def _spot():
    syms = [c + "USDT" for c in COINS]
    tk = _get("https://api.binance.com/api/v3/ticker/24hr?symbols=" + urllib.parse.quote(json.dumps(syms, separators=(",", ":"))))
    _put("spot", {t["symbol"][:-4]: dict(p=float(t["lastPrice"]), c24=float(t["priceChangePercent"]),
                                          hi=float(t["highPrice"]), lo=float(t["lowPrice"])) for t in tk})
    for t in tk:
        if t["symbol"] == "BTCUSDT":
            with _lock:
                if not _hist or time.time() - _hist[-1][0] >= 30:   # un point toutes les 30 s suffit pour mesurer 1 h
                    _hist.append((time.time(), float(t["lastPrice"])))
                    del _hist[:-500]


def _klines():
    out, oh = {}, {}
    for c in COINS:
        try:
            k = _get("https://api.binance.com/api/v3/klines?symbol=%sUSDT&interval=1d&limit=210" % c)
            out[c] = [float(x[4]) for x in k]
            oh[c] = [(float(x[2]), float(x[3]), float(x[4])) for x in k]   # haut, bas, cloture
        except Exception:
            pass
    if not out:
        raise RuntimeError("aucune bougie")
    _put("kl", out)
    _put("ohlc", oh)


def _hvol():
    """Amplitude moyenne du BTC par tranche de 2 h (UTC) sur 14 jours : a quelles heures ca bouge vraiment."""
    k = _get("https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1h&limit=336")
    acc = [[] for _ in range(12)]
    for x in k:
        h = datetime.fromtimestamp(x[0] / 1000, timezone.utc).hour
        acc[h // 2].append((float(x[2]) - float(x[3])) / float(x[3]) * 100)
    if not any(acc):
        raise RuntimeError("aucune bougie 1 h")
    _put("hvol", [round(sum(a) / len(a), 2) if a else 0.0 for a in acc])


def _fund():
    d = _get("https://fapi.binance.com/fapi/v1/premiumIndex")
    _put("fund", {x["symbol"][:-4]: float(x["lastFundingRate"]) * 100 for x in d
                  if x["symbol"].endswith("USDT") and x["symbol"][:-4] in COINS})


def _oi():
    out = {}
    for c in COINS:
        try:
            h = _get("https://fapi.binance.com/futures/data/openInterestHist?symbol=%sUSDT&period=1h&limit=25" % c)
            if len(h) >= 2:
                out[c] = (float(h[-1]["sumOpenInterestValue"]) / float(h[0]["sumOpenInterestValue"]) - 1) * 100
        except Exception:
            pass
    if not out:
        raise RuntimeError("aucun open interest")
    _put("oi", out)


def _fng():
    d = _get("https://api.alternative.me/fng/?limit=1")["data"][0]
    _put("fng", dict(v=int(d["value"]), label=d.get("value_classification", "")))


def _glob():
    d = _get("https://api.coingecko.com/api/v3/global")["data"]
    _put("glob", dict(dom=float(d["market_cap_percentage"]["btc"]), chg=float(d["market_cap_change_percentage_24h_usd"])))


def _cats():
    ids = dict(CATS)
    out = {ids[x["id"]]: float(x["market_cap_change_24h"]) for x in _get("https://api.coingecko.com/api/v3/coins/categories")
           if x.get("id") in ids and x.get("market_cap_change_24h") is not None}
    if not out:
        raise RuntimeError("aucune categorie")
    _put("cats", out)


def _corr():
    import yfinance as yf
    df = yf.download(["BTC-USD", "^IXIC", "DX-Y.NYB", "GC=F"], period="4mo", interval="1d", progress=False, group_by="column")["Close"]
    r = df.dropna().pct_change().dropna().iloc[-30:].corr()["BTC-USD"]
    _put("corr", [dict(n=n, v=round(float(r[s]), 2)) for n, s in (("Nasdaq", "^IXIC"), ("Dollar (DXY)", "DX-Y.NYB"), ("Or", "GC=F"))])


JOBS = [("spot", _spot, 5), ("kl", _klines, 300), ("fund", _fund, 5), ("oi", _oi, 60), ("fng", _fng, 600),
        ("glob", _glob, 300), ("cats", _cats, 300), ("corr", _corr, 1800), ("hvol", _hvol, 3600)]


def _loop(name, fn, every):
    """Une source = un fil : une source lente ou en panne ne retarde jamais les autres."""
    while True:
        t0 = time.time()
        try:
            fn()
            _s["err"].pop(name, None)
        except Exception as e:
            _s["err"][name] = str(e)[:80]
        time.sleep(max(1.0, every - (time.time() - t0)))


def run():
    """Demarre les sources en arriere-plan (fils daemon) et reste en vie."""
    for name, fn, every in JOBS:
        threading.Thread(target=_loop, args=(name, fn, every), daemon=True).start()
    while True:
        time.sleep(3600)


# ------------------------------------------------------------------ prix pour les alertes
def price(sym):
    """Dernier prix d'une crypto (« BTC », « BTCUSDT », « BTC/USDT »...) ; None si inconnue."""
    s = str(sym).upper().replace("/", "").replace("-", "")
    s = s[:-4] if s.endswith("USDT") else s
    with _lock:
        v = _s["spot"].get(s)
    return v["p"] if v else None


# ------------------------------------------------------------------ criteres du feu vert crypto
def _c(i, name, s, detail):
    return dict(id=i, name=name, s=s, detail=detail)


def _criteria(events, now, d):
    out = []
    usd = [e for e in events or [] if e.get("country") == "USD"]
    cal = feuvert._calendar(usd, now)[0]
    out.append(_c("cal", "Annonces US", cal["s"], cal["detail"]))
    g = feuvert._geo(now)
    out.append(_c("geo", "Géopolitique", g["s"], g["detail"]))
    v = feuvert._volat()
    out.append(_c("vix", "Volatilité des actions (VIX)", v["s"], v["detail"]))
    n = cryptonews.risk(now)
    out.append(_c("news", "Actualités crypto", n["s"], n["detail"]))
    b = d["spot"].get("BTC")
    if b and b["lo"]:
        rng = (b["hi"] - b["lo"]) / b["lo"] * 100
        s = "r" if rng >= VOL_RED else "a" if rng >= VOL_AMBER else "g"
        out.append(_c("vol", "Volatilité BTC", s, "Écart haut/bas sur 24 h : %.1f %%" % rng))
    else:
        out.append(_c("vol", "Volatilité BTC", "na", "Donnée indisponible"))
    cl = d["kl"].get("BTC")
    if b and cl and len(cl) >= 50:
        ma = sum(cl[-50:]) / 50
        dist = (b["p"] / ma - 1) * 100
        if abs(dist) < TREND_FLAT:
            out.append(_c("trend", "Tendance BTC", "a", "Pas de direction : BTC colle à sa moyenne 50 jours (%+.1f %%)" % dist))
        else:
            out.append(_c("trend", "Tendance BTC", "g", "BTC %s sa moyenne 50 jours (%+.1f %%)" % ("au-dessus de" if dist > 0 else "sous", dist)))
    else:
        out.append(_c("trend", "Tendance BTC", "na", "Donnée indisponible"))
    fs = [(abs(d["fund"][c]), d["fund"][c], c) for c in ("BTC", "ETH") if c in d["fund"]]
    if fs:
        a, f, c = max(fs)
        s = "r" if a >= FUND_RED else "a" if a >= FUND_AMBER else "g"
        det = "Funding %s %+.3f %%" % (c, f) + (" : marché chargé en %s" % ("longs" if f > 0 else "shorts") if s != "g" else " : levier normal")
        out.append(_c("fund", "Levier (funding)", s, det))
    else:
        out.append(_c("fund", "Levier (funding)", "na", "Donnée indisponible"))
    f = d["fng"]
    if f:
        x = f["v"]
        s = "r" if x >= FNG_RED[1] or x <= FNG_RED[0] else "a" if x >= FNG_AMBER[1] or x <= FNG_AMBER[0] else "g"
        out.append(_c("fng", "Sentiment (Fear & Greed)", s, "%d : %s" % (x, f["label"])))
    else:
        out.append(_c("fng", "Sentiment (Fear & Greed)", "na", "Donnée indisponible"))
    wd = datetime.fromtimestamp(now, timezone.utc).weekday()
    out.append(_c("liq", "Liquidité", "a" if wd >= 5 else "g",
                  "Week-end : liquidité plus faible, mouvements plus brusques" if wd >= 5 else "Semaine : liquidité normale"))
    ts = d["ts"].get("spot")
    if ts is None:
        out.append(_c("dat", "Données de prix", "na", "Prix pas encore chargés"))
    else:
        age = now - ts
        s = "g" if age <= FRESH_AMBER else "a" if age <= FRESH_RED else "r"
        out.append(_c("dat", "Données de prix", s, "Derniers prix il y a %d s" % age + ("" if s == "g" else " : ne trade pas sur des prix en retard")))
    return out


def _levels(d):
    """Par crypto : ATR 14 j, plus haut / plus bas de la veille et de la semaine, moyennes 20/50/200 j, stops suggeres."""
    out = []
    for c in COINS:
        o, s, cl = d["ohlc"].get(c), d["spot"].get(c), d["kl"].get(c, [])
        if not o or not s or len(o) < 16:
            continue
        tr = []
        for i in range(-15, -1):   # 14 bougies completes (la derniere, en cours, est exclue)
            h, l, _ = o[i]
            pc = o[i - 1][2]
            tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        atr = sum(tr) / len(tr)
        p = s["p"]
        r = (lambda x: None if x is None else round(x, 4 if p < 10 else 2))
        ma = lambda n: sum(cl[-n:]) / n if len(cl) >= n else None
        out.append(dict(sym=c, p=r(p), atr=r(atr), atr_pct=round(atr / p * 100, 2), hi=r(o[-2][0]), lo=r(o[-2][1]),
                        whi=r(max(x[0] for x in o[-8:-1])), wlo=r(min(x[1] for x in o[-8:-1])),
                        ma20=r(ma(20)), ma50=r(ma(50)), ma200=r(ma(200)),
                        stop_long=r(p - ATR_MULT * atr), stop_short=r(p + ATR_MULT * atr)))
    return out


def _move1h(hist, now):
    """Variation du BTC sur ~1 h (None tant qu'on n'a pas 30 min d'historique)."""
    old = [x for x in hist if now - x[0] <= 3600]
    if not old or now - old[0][0] < 1800:
        return None
    return dict(pct=round((hist[-1][1] / old[0][1] - 1) * 100, 2), min=int((now - old[0][0]) / 60))


def evaluate(events, now=None):
    now = now or time.time()
    with _lock:
        d = dict(spot=dict(_s["spot"]), kl=dict(_s["kl"]), fund=dict(_s["fund"]), oi=dict(_s["oi"]), fng=_s["fng"], glob=_s["glob"],
                 cats=dict(_s["cats"]), corr=_s["corr"], ts=dict(_s["ts"]), err=dict(_s["err"]), ohlc=dict(_s["ohlc"]), hvol=_s["hvol"])
        hist = list(_hist)
    crit = _criteria(events, now, d)
    sev = {"g": 0, "a": 1, "r": 2}
    act = [c for c in crit if c["s"] in sev]
    v = max((c["s"] for c in act), key=lambda s: sev[s], default="a")
    why = ", ".join(c["name"] for c in act if c["s"] == v and v != "g")
    if v == "g" and sum(c["s"] == "na" for c in crit if c["id"] in ("vol", "trend", "fund", "fng", "dat")) >= 2:
        v, why = "a", "données crypto incomplètes"  # jamais de feu vert sans les prix et le levier
    label, sub = {"g": ("FEU VERT", "Conditions réunies : tu peux chercher un setup."),
                  "a": ("PRUDENCE", "À surveiller : " + why), "r": ("PAS LE MOMENT", "Bloquant : " + why)}[v]
    spot, kl = d["spot"], d["kl"]
    b7 = (kl["BTC"][-1] / kl["BTC"][-8] - 1) * 100 if len(kl.get("BTC", [])) >= 8 else None
    strength = []
    for c in COINS:
        s = spot.get(c)
        if not s:
            continue
        c7 = (kl[c][-1] / kl[c][-8] - 1) * 100 if len(kl.get(c, [])) >= 8 else None
        strength.append(dict(sym=c, p=s["p"], c24=round(s["c24"], 2), c7=round(c7, 2) if c7 is not None else None,
                             rel=round(c7 - b7, 2) if c7 is not None and b7 is not None and c != "BTC" else None))
    strength.sort(key=lambda r: -(r["rel"] if r["rel"] is not None else -999))
    eth, btc = spot.get("ETH"), spot.get("BTC")
    market = dict(dom=d["glob"]["dom"] if d["glob"] else None, mcap=d["glob"]["chg"] if d["glob"] else None, fng=d["fng"],
                  btc=dict(p=btc["p"], c24=btc["c24"]) if btc else None,
                  ethbtc=dict(r=eth["p"] / btc["p"], c24=((1 + eth["c24"] / 100) / (1 + btc["c24"] / 100) - 1) * 100) if eth and btc else None)
    deriv = [dict(sym=c, funding=round(d["fund"][c], 4) if c in d["fund"] else None, oi=round(d["oi"][c], 1) if c in d["oi"] else None)
             for c in COINS if c in d["fund"] or c in d["oi"]]
    evs = []
    for e in events or []:
        if e.get("impact") != "High" or e.get("country") not in ("USD", "JPY", "EUR", "GBP"):
            continue
        try:
            ts = datetime.fromisoformat(e["date"]).timestamp()
        except Exception:
            continue
        if ts >= now - 3600:
            evs.append(dict(ts=ts, cur=e["country"], title=e.get("ft") or e.get("title", ""), forecast=e.get("forecast") or "",
                            previous=e.get("previous") or "", actual=e.get("actual") or ""))
    evs.sort(key=lambda x: x["ts"])
    levels = _levels(d)
    bl = next((x for x in levels if x["sym"] == "BTC"), None)
    alerts = dict(ma50=None if not bl or bl["ma50"] is None else "above" if bl["p"] >= bl["ma50"] else "below",
                  lo=bool(bl and bl["p"] < bl["lo"]), hi=bool(bl and bl["p"] > bl["hi"]))
    return dict(verdict=v, label=label, sub=sub, criteria=crit, market=market, strength=strength,
                levels=levels, hvol=d["hvol"], move=_move1h(hist, now), alerts=alerts, garde=GARDE,
                news=cryptonews.feed(now), atr_mult=ATR_MULT,
                cats=sorted(([k, round(x, 2)] for k, x in d["cats"].items()), key=lambda r: -r[1]), deriv=deriv, corr=d["corr"],
                events=evs[:6], errors=d["err"], updated=now)
