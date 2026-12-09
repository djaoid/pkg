"""Rotation par secteur : ou va l'argent dans la bourse americaine ?
Les flux reels des fonds ne sont pas gratuits en direct : on les estime comme les traders, avec la force relative
des 11 secteurs (ETF SPDR) face au S&P 500, confirmee par le volume echange (volume des 5 derniers jours / moyenne 20 jours)."""
import threading
import time

SECTORS = [("XLK", "Technologie", "o"), ("XLC", "Communication", "o"), ("XLY", "Conso. discrétionnaire", "o"),
           ("XLF", "Finance", "o"), ("XLI", "Industrie", "o"), ("XLB", "Matériaux", "o"), ("XLE", "Énergie", "o"),
           ("XLV", "Santé", "d"), ("XLP", "Conso. de base", "d"), ("XLU", "Services publics", "d"), ("XLRE", "Immobilier", "d")]
BENCH = "SPY"
SEUIL = 0.4          # score (en points de %) au-dessus duquel un secteur est « entrées » / « sorties »
VOL_OK = 1.05        # volume recent / moyenne : au-dessus, le mouvement est confirme
EVERY = 300          # secondes entre deux mises a jour

_d = {"d": None}
_lock = threading.Lock()


def _pct(c, n):
    return float(c.iloc[-1] / c.iloc[-1 - n] - 1) * 100 if len(c) > n else None


def refresh():
    import yfinance as yf
    syms = [s for s, _, _ in SECTORS] + [BENCH]
    df = yf.download(syms, period="4mo", interval="1d", progress=False, group_by="column", auto_adjust=True)
    close, vol = df["Close"].ffill(), df["Volume"]
    spy = close[BENCH].dropna()
    b5, b20 = _pct(spy, 5), _pct(spy, 20)
    rows = []
    for sym, name, grp in SECTORS:
        c, v = close[sym].dropna(), vol[sym].dropna()
        p1, p5, p20 = _pct(c, 1), _pct(c, 5), _pct(c, 20)
        if None in (p1, p5, p20) or len(v) < 21:
            continue
        vr = float(v.iloc[-5:].mean() / v.iloc[-21:-1].mean()) if v.iloc[-21:-1].mean() else 1.0
        rel5, rel20 = p5 - b5, p20 - b20
        score = (0.6 * rel5 + 0.4 * rel20) * min(1.5, max(0.7, vr))
        st = "in" if score >= SEUIL else "out" if score <= -SEUIL else "flat"
        rows.append(dict(sym=sym, name=name, grp=grp, p1=round(p1, 2), p5=round(p5, 2), p20=round(p20, 2),
                         rel5=round(rel5, 2), rel20=round(rel20, 2), vol=round(vr, 2), score=round(score, 2),
                         status=st, confirmed=vr >= VOL_OK))
    if not rows:
        raise RuntimeError("aucune donnée de secteur")
    rows.sort(key=lambda r: -r["score"])
    off = [r["rel5"] for r in rows if r["grp"] == "o"]
    dfn = [r["rel5"] for r in rows if r["grp"] == "d"]
    gap = (sum(off) / len(off) - sum(dfn) / len(dfn)) if off and dfn else 0.0
    mood = "on" if gap >= 0.3 else "off" if gap <= -0.3 else "mix"
    try:
        cls = classes()
    except Exception:
        cls = None
    with _lock:
        _d["d"] = dict(classes=cls, rows=rows, bench=dict(sym=BENCH, p1=round(_pct(spy, 1), 2), p5=round(b5, 2), p20=round(b20, 2)),
                       gap=round(gap, 2), mood=mood, updated=time.time())


# ------------------------------------------------------------------ vue simple : actions / crypto / forex / refuges
RISK = [("actions", "Actions", "S&P 500", ["SPY"]), ("crypto", "Crypto", "Bitcoin + Ethereum", ["BTC-USD", "ETH-USD"]),
        ("forex", "Devises à risque", "AUD/JPY", ["AUDJPY=X"])]
SAFE = [("or", "Or", "valeur refuge", ["GC=F"]), ("obl", "Obligations", "bons du Trésor US", ["TLT"]),
        ("usd", "Dollar", "USD", ["DX-Y.NYB"])]
Z_IN = 0.5           # mouvement (en « ecarts normaux ») au-dessus duquel l'argent « entre » / « sort »


def _z(c):
    """Mouvement sur 5 jours compare a la nervosite habituelle de l'actif -> comparable entre bitcoin et obligations."""
    c = c.dropna()
    if len(c) < 30:
        return None
    r = c.pct_change().dropna().iloc[-60:]
    sd = float(r.std())
    p5, p1 = _pct(c, 5), _pct(c, 1)
    return (p5 / 100 / (sd * 5 ** 0.5), p5, p1) if sd else None


def classes():
    import yfinance as yf
    allsym = sorted({t for g in RISK + SAFE for t in g[3]})
    close = yf.download(allsym, period="4mo", interval="1d", progress=False, group_by="column", auto_adjust=True)["Close"].ffill()
    out = []
    for kind, groups in (("risk", RISK), ("safe", SAFE)):
        for key, name, sub, syms in groups:
            zs = [x for x in (_z(close[t]) for t in syms if t in close) if x]
            if not zs:
                continue
            z = sum(x[0] for x in zs) / len(zs)
            st = "in" if z >= Z_IN else "out" if z <= -Z_IN else "flat"
            out.append(dict(key=key, name=name, sub=sub, kind=kind, z=round(z, 2), status=st,
                            p5=round(sum(x[1] for x in zs) / len(zs), 2), p1=round(sum(x[2] for x in zs) / len(zs), 2)))
    risk = [c["z"] for c in out if c["kind"] == "risk"]
    safe = [c["z"] for c in out if c["key"] in ("or", "obl")]
    gap = (sum(risk) / len(risk) - sum(safe) / len(safe)) if risk and safe else 0.0
    mood = "on" if gap >= 0.4 else "off" if gap <= -0.4 else "mix"
    ins = [c["name"] for c in sorted(out, key=lambda c: -c["z"]) if c["status"] == "in"][:3]
    outs = [c["name"] for c in sorted(out, key=lambda c: c["z"]) if c["status"] == "out"][:3]
    return dict(items=out, mood=mood, gap=round(gap, 2), ins=ins, outs=outs)


def get():
    with _lock:
        return _d["d"]


def run():
    """Boucle d'arriere-plan (thread daemon)."""
    while True:
        try:
            refresh()
        except Exception:
            pass
        time.sleep(EVERY if _d["d"] else 30)
