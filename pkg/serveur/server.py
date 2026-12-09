"""Macro Terminal - serveur local : cours Forex en direct + force des devises."""
import json
import logging
import socket
import os
import secrets
import sys
import threading
import time
import urllib.parse
import urllib.request
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import yfinance as yf
from flask import Flask, Response, g, jsonify, request, send_from_directory

import actuals
import feuvert
import investing
import alertes
import banques
import secteurs
import inflation
import rapport
import fed
import hub
import charts
import crypto
import cryptonews
import journal
import positions
import radar
import probas
import webbrowser

BASE = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
app = Flask(__name__, static_folder=BASE, static_url_path="")
logging.getLogger("werkzeug").setLevel(logging.ERROR)  # console propre

CUR = ["USD", "EUR", "GBP", "JPY", "CHF", "AUD", "CAD", "NZD"]
# devise -> (symbole Yahoo, True si le cours est exprimé en devise pour 1 USD)
USD_PAIRS = {
    "EUR": ("EURUSD=X", False), "GBP": ("GBPUSD=X", False),
    "AUD": ("AUDUSD=X", False), "NZD": ("NZDUSD=X", False),
    "JPY": ("USDJPY=X", True), "CHF": ("USDCHF=X", True), "CAD": ("USDCAD=X", True),
}
PAIRS = ("EURUSD GBPUSD AUDUSD NZDUSD USDJPY USDCHF USDCAD EURGBP EURJPY EURCHF EURAUD EURCAD "
         "EURNZD GBPJPY GBPCHF GBPAUD GBPCAD GBPNZD AUDJPY AUDCHF AUDCAD AUDNZD NZDJPY NZDCHF "
         "NZDCAD CADJPY CADCHF CHFJPY").split()
# periode d'historique -> (profondeur Yahoo, intervalle)
SOURCE = {"TD": ("5d", "1m"), "TW": ("7d", "15m"), "8H": ("5d", "1m"), "1D": ("5d", "1m"),
          "5D": ("1mo", "15m"), "7D": ("1mo", "15m"), "1M": ("1mo", "1h")}
_cache = {}


_lock = threading.Lock()


def closes(period, interval):
    key, ttl = (period, interval), (8 if interval in ("1m", "5m") else 45)
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with _lock:  # un seul telechargement a la fois, pas de doublons
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        try:
            df = yf.download([t for t, _ in USD_PAIRS.values()], period=period, interval=interval,
                             progress=False, group_by="column")["Close"].ffill().dropna()
            df.index = df.index.tz_localize("UTC") if df.index.tz is None else df.index.tz_convert("UTC")
        except Exception:
            if hit:  # source en panne : on garde les dernieres donnees
                return hit[1]
            raise
        _cache[key] = (time.time(), df)
        return df


def usd_values(df):
    v = pd.DataFrame(index=df.index)
    v["USD"] = 1.0
    for c, (sym, inv) in USD_PAIRS.items():
        v[c] = 1 / df[sym] if inv else df[sym]
    return v


def window(v, tf):
    now = pd.Timestamp.now(tz="UTC")
    start = {"TD": now.normalize(), "TW": (now - pd.Timedelta(days=now.weekday())).normalize(),
             "8H": now - pd.Timedelta(hours=8), "1D": now - pd.Timedelta(days=1),
             "5D": now - pd.Timedelta(days=5), "7D": now - pd.Timedelta(days=7),
             "1M": now - pd.Timedelta(days=30)}[tf]
    sub = v[v.index >= start]
    return sub if len(sub) >= 2 else v.tail(120)  # marche fermé : dernières données


def last_strength(tf):
    sub = window(usd_values(closes(*SOURCE[tf])), tf)
    lg = np.log(sub.iloc[-1] / sub.iloc[0])
    tot = lg[CUR].sum()
    return {c: round(float((lg[c] - (tot - lg[c]) / 7) * 100), 3) for c in CUR}


def multi():
    """Force des devises sur plusieurs periodes (derniere valeur de chaque courbe)."""
    out = {}
    for tf in ("TD", "8H", "1D", "5D", "1M"):
        try:
            out[tf] = last_strength(tf)
        except Exception:
            pass
    return out



# ------------------------------------------------------------------ acces depuis le telephone (meme Wi-Fi)
_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
MOB_FILE = os.path.join(_dir, "mobile.json")
_mob = {"on": False, "code": ""}
try:
    with open(MOB_FILE, encoding="utf-8") as _f:
        _mob.update(json.load(_f))
except Exception:
    pass
_bound_on = _mob["on"]  # etat au demarrage : changer de mode demande un redemarrage
LOCAL = ("127.0.0.1", "::1")


def _mob_save():
    try:
        with open(MOB_FILE, "w", encoding="utf-8") as f:
            json.dump(_mob, f)
    except Exception:
        pass


def lan_ip():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("10.255.255.255", 1))  # aucun paquet envoye : sert juste a trouver l'adresse du reseau local
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


LOGIN = ("<meta name=viewport content='width=device-width,initial-scale=1'><body style='background:#09090a;color:#ececef;font:16px system-ui;"
         "display:grid;place-items:center;height:100vh;margin:0'><form><p><b>Macro Terminal</b><br>Code d'accès :</p>"
         "<input name=k autofocus style='font:20px system-ui;padding:8px;width:100%;box-sizing:border-box'>"
         "<p><button style='font:16px system-ui;padding:8px 18px'>Entrer</button></p></form>")


@app.before_request
def guard():
    """Depuis un autre appareil : acces seulement si active, avec le code ; jamais les reglages sensibles."""
    if request.remote_addr in LOCAL:
        return None
    if not _mob["on"] or request.path.startswith(("/api/alertes", "/api/mobile", "/api/rapport/envoyer")):
        return Response("Accès refusé", 403)
    k = request.args.get("k") or request.cookies.get("mtk")
    if k and secrets.compare_digest(str(k), _mob["code"]):
        g.setk = _mob["code"]
        return None
    return Response(LOGIN, 401)


# Reglages tactiles pour telephone / tablette, ajoutes a chaque page : pas de zoom automatique dans les champs (iOS),
# cibles tactiles assez grandes, texte qui ne change pas de taille en paysage.
MOBILE_CSS = (b"<style>html{-webkit-text-size-adjust:100%;-webkit-tap-highlight-color:transparent}"
              b"button,a,summary,select{touch-action:manipulation}"
              b"@media(max-width:900px){input,select,textarea{font-size:16px!important}}"
              b"@media(pointer:coarse){button,.btn,select{min-height:38px}input[type=checkbox],input[type=radio]{min-width:20px;min-height:20px}}"
              b"</style>")


@app.after_request
def keep(resp):
    if resp.mimetype == "text/html" and resp.status_code == 200:
        resp.direct_passthrough = False
        resp.set_data(resp.get_data().replace(b"</head>", MOBILE_CSS + b"</head>", 1))
    if getattr(g, "setk", None):
        resp.set_cookie("mtk", g.setk, max_age=90 * 86400, httponly=True, samesite="Lax")
    return resp


@app.route("/api/mobile", methods=["GET", "POST"])
def api_mobile():
    """Reglage de l'acces telephone (uniquement depuis le PC)."""
    if request.method == "POST":
        d = request.get_json(silent=True) or {}
        if "on" in d:
            _mob["on"] = bool(d["on"])
        if d.get("renew") or (_mob["on"] and not _mob["code"]):
            _mob["code"] = secrets.token_urlsafe(6)
        _mob_save()
    url = "http://%s:5000/?k=%s" % (lan_ip(), _mob["code"])
    qr = ""
    if _mob["on"] and _mob["code"]:
        try:
            import segno
            qr = segno.make(url, error="m").svg_inline(scale=5, dark="#ececef", light="#111113", border=2)
        except Exception:
            qr = ""
    return jsonify(on=_mob["on"], code=_mob["code"], url=url if _mob["on"] else "", qr=qr, restart=_mob["on"] != _bound_on)

_cal = {"t": 0, "d": [], "retry": 0, "src": "", "ff_t": 0, "ff": []}


def _forexfactory():
    out = []
    for w in ("thisweek", "nextweek"):
        try:
            rq = urllib.request.Request("https://nfs.faireconomy.media/ff_calendar_%s.json" % w,
                                        headers={"User-Agent": "Mozilla/5.0"})
            out += json.load(urllib.request.urlopen(rq, timeout=10))
        except Exception:
            pass
    return out


def calendar():
    """Calendrier economique : Investing.com (tous les evenements, rafraichi toutes les 20 s) ;
    Forex Factory en secours si Investing est injoignable."""
    if _cal["d"] and time.time() - _cal["t"] < 20:
        return _cal["d"]
    if time.time() < _cal["retry"]:  # echec recent : on ne re-sollicite pas la source a chaque boucle
        return _cal["d"]
    try:
        out, src = investing.fetch(), "investing"
    except Exception:
        out, src = [], ""
    if not out:  # secours : Forex Factory (cache 10 min)
        if time.time() - _cal["ff_t"] > 600 or not _cal["ff"]:
            ff = _forexfactory()
            if ff:
                _cal.update(ff=ff, ff_t=time.time())
        out, src = _cal["ff"], "forexfactory"
    if out:
        _cal.update(t=time.time(), d=out, src=src)
    else:
        _cal["retry"] = time.time() + 60
    return _cal["d"]


_corr = {"t": 0, "d": None}


@app.route("/api/corr")
def api_corr():
    """Correlation des rendements (1 mois, 1 h) entre les 28 paires."""
    if _corr["d"] is None or time.time() - _corr["t"] > 300:
        try:
            v = usd_values(closes(*SOURCE["1M"]))
            px = pd.DataFrame({p: v[p[:3]] / v[p[3:]] for p in PAIRS})
            _corr.update(t=time.time(), d=np.log(px).diff().dropna().corr().fillna(0).round(2).to_dict())
        except Exception as e:
            return jsonify(error=str(e)), 502
    return jsonify(_corr["d"])


_news = {"t": 0, "r": []}


def news_records(refresh=False):
    """Valeurs « actual » lues dans les titres d'actualite (rafraichies en arriere-plan toutes les 25 s)."""
    if refresh and time.time() - _news["t"] > 25:
        try:
            hl = actuals.fetch_headlines()
            _news.update(t=time.time(), r=actuals.collect(actuals.remember(hl)))
            feuvert.ingest(hl)  # retient les infos importantes (geopolitique, macro)
        except Exception:
            _news["t"] = time.time()
    return _news["r"]



_trc = {}


def translate(text):
    """Traduction automatique vers le francais (endpoint gratuit de Google Traduction)."""
    url = "https://translate.googleapis.com/translate_a/single?client=gtx&sl=auto&tl=fr&dt=t&q=" + urllib.parse.quote(text)
    rq = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    data = json.load(urllib.request.urlopen(rq, timeout=10))
    return "".join(s[0] for s in data[0] if s and s[0]).strip()


def translator():
    """Traduit en arriere-plan les titres du calendrier et les infos du feu vert."""
    while True:
        try:
            titres = {e.get("title") for e in _cal["d"]} | {r.get("name") for r in _news["r"]}  # calendrier + annonces vues dans l'actualite
            for t in [t for t in titres if t and t not in _trc][:30]:
                _trc[t] = translate(t)
            feuvert.translate_pending(translate)
            cryptonews.translate_pending(translate)
        except Exception:
            time.sleep(60)  # service injoignable : on reessaie plus tard
        time.sleep(8)


def data_age():
    """Minutes depuis la derniere bougie de 1 min chargee (None si rien)."""
    hit = _cache.get(SOURCE["1D"])
    return max(0.0, (time.time() - hit[1].index[-1].timestamp()) / 60) if hit else None


def cal_fr():
    return [dict(e, title=_trc.get(e.get("title"), e.get("title"))) for e in _cal["d"]]


def cal_full():
    """Calendrier + « Actuel » + titres en francais (meme resultat que /api/calendar)."""
    d = _cal["d"]
    try:
        d = actuals.attach(d, news_records(), extras=_cal["src"] != "investing")
    except Exception:
        pass
    return [dict(e, ft=_trc[e["title"]]) if e.get("title") in _trc else e for e in d]


@app.route("/api/calendar")
def api_calendar():
    if not _cal["d"]:  # cache rempli en arriere-plan : la route ne bloque jamais
        return jsonify(error="calendrier en cours de chargement"), 502
    return jsonify(cal_full())


@app.route("/api/banques")
def api_banques():
    """Banques centrales : taux, prochaine reunion, mouvement attendu, discours, ton."""
    try:
        return jsonify(banques.build(cal_full()))
    except Exception as e:
        return jsonify(error=str(e)), 502


def fv_data():
    def safe(f):
        try:
            return f()
        except Exception:
            return None
    return feuvert.evaluate(cal_fr(), safe(lambda: last_strength("1D")), safe(lambda: last_strength("TD")), PAIRS, age=data_age())


_rap = {"t": 0, "d": None}


def rapport_data():
    """Rapport journalier (cache 30 s) : assemble tout ce que l'application sait deja."""
    if _rap["d"] and time.time() - _rap["t"] < 30:
        return _rap["d"]

    def safe(f):
        try:
            return f()
        except Exception:
            return None
    ev = safe(cal_full) or []
    d = rapport.build(ev, safe(multi), safe(fv_data), safe(secteurs.get), safe(lambda: banques.build(ev)),
                      safe(lambda: inflation.build(ev)), fed=safe(fed.report))
    if d["ready"]:  # on ne garde pas en cache un rapport incomplet (prix pas encore charges)
        _rap.update(t=time.time(), d=d)
    return d


@app.route("/api/rapport")
def api_rapport():
    """Rapport du jour : climat des marches, devises, annonces, banques centrales, inflation, points de vigilance."""
    try:
        return jsonify(rapport_data())
    except Exception as e:
        return jsonify(error=str(e)), 502


@app.route("/api/rapport/envoyer", methods=["POST"])
def api_rapport_envoyer():
    """Envoie le rapport sur Telegram tout de suite (bouton de test)."""
    ok, msg = alertes.send(rapport.to_telegram(rapport_data()))
    return jsonify(ok=ok, msg=msg)


@app.route("/api/secteurs")
def api_secteurs():
    """Rotation par secteur (cache rempli en arriere-plan)."""
    d = secteurs.get()
    return jsonify(d) if d else (jsonify(error="secteurs en cours de chargement"), 502)


@app.route("/api/inflation")
def api_inflation():
    """Inflation US (FRED) + prochaine publication CPI du calendrier."""
    try:
        try:
            ev = cal_full()
        except Exception:
            ev = []
        d = inflation.build(ev)
    except Exception as e:
        return jsonify(error=str(e)), 502
    return jsonify(d) if d else (jsonify(error="inflation en cours de chargement"), 502)


@app.route("/api/feuvert")
def api_feuvert():
    """Indicateur feu vert / orange / rouge (macro + geopolitique + volatilite + tendance + session)."""
    try:
        return jsonify(fv_data())
    except Exception as e:
        return jsonify(error=str(e)), 502


def price(sym):
    """Dernier prix d'une paire Forex (pour les alertes de niveau) ; None si inconnue."""
    sym = sym.upper()
    if sym not in PAIRS:
        return crypto.price(sym)  # sinon : crypto (BTC, ETHUSDT...)
    day = usd_values(closes(*SOURCE["1D"]))
    return round(float(day[sym[:3]].iloc[-1] / day[sym[3:]].iloc[-1]), 3 if sym[3:] == "JPY" else 5)


@app.route("/api/alertes", methods=["GET", "POST"])
def api_alertes():
    if request.method == "POST":
        alertes.update(request.get_json(silent=True) or {})
    return jsonify(alertes.public())


@app.route("/api/alertes/test", methods=["POST"])
def api_alertes_test():
    ok, msg = alertes.send("✅ <b>Macro Terminal</b> : les alertes Telegram fonctionnent.")
    return jsonify(ok=ok, msg=msg)


@app.route("/api/alertes/detect", methods=["POST"])
def api_alertes_detect():
    ok, msg = alertes.detect_chat()
    return jsonify(ok=ok, msg=msg)


@app.route("/api/fed/segment", methods=["POST"])
def api_fed_segment():
    """Texte reconnu par la voix (anglais) -> phrases traduites en francais, notees, gardees pour le rapport."""
    d = request.get_json(silent=True) or {}
    new = fed.add(str(d.get("text", ""))[:2000], str(d.get("who", "Fed")), translate)
    if new:
        _rap["t"] = 0  # le rapport prend en compte la nouvelle phrase
    return jsonify(added=new)


@app.route("/api/fed/session")
def api_fed_session():
    return jsonify(fed.session())


@app.route("/api/fed/reset", methods=["POST"])
def api_fed_reset():
    fed.reset()
    _rap["t"] = 0
    return jsonify(ok=True)


# ------------------------------------------------------------------ Hub « Gains crypto » (page /hub)
@app.route("/hub")
def hub_page():
    return send_from_directory(BASE, "hub.html")


@app.route("/api/hub", methods=["GET", "POST"])
def api_hub():
    if request.method == "POST":
        ok, msg = hub.apply(request.get_json(silent=True) or {})
        if not ok:
            return jsonify(error=msg), 400
    return jsonify(hub.state())


@app.route("/hub.webmanifest")
def hub_manifest():
    return jsonify(name="Gains crypto", short_name="Gains", start_url="/hub", display="standalone", background_color="#09090a",
                   theme_color="#09090a", icons=[dict(src="/hub-icon.svg", sizes="any", type="image/svg+xml")])


@app.route("/hub-icon.svg")
def hub_icon():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#09090a"/>'
           '<circle cx="32" cy="32" r="20" fill="#ee7424"/><text x="32" y="41" font-size="26" text-anchor="middle" fill="#16100a" font-family="Arial" font-weight="700">$</text></svg>')
    return Response(svg, mimetype="image/svg+xml")


@app.route("/favicon.ico")
def favicon():
    return "", 204


@app.route("/")
def home():
    return send_from_directory(BASE, "crypto.html")


@app.route("/forex")
def forex_page():
    return send_from_directory(BASE, "index.html")


@app.route("/journal")
def journal_page():
    return send_from_directory(BASE, "journal.html")


@app.route("/radar")
def radar_page():
    return send_from_directory(BASE, "radar.html")


@app.route("/journal-icon.svg")
def journal_icon():
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="#09090a"/>'
           '<path d="M12 46 L24 32 L34 40 L52 18" fill="none" stroke="#ee7424" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/></svg>')
    return Response(svg, mimetype="image/svg+xml")


_cr = {"t": 0, "d": None}


def get_crypto():
    """Etat crypto (cache 5 s) : feu vert crypto, marche, derives, actualite."""
    if _cr["d"] is not None and time.time() - _cr["t"] < 5:
        return _cr["d"]
    d = crypto.evaluate(cal_full())
    _cr.update(t=time.time(), d=d)
    return d


@app.route("/api/crypto")
def api_crypto():
    try:
        return jsonify(get_crypto())
    except Exception as e:
        return jsonify(error=str(e)), 502


@app.route("/api/journal", methods=["GET", "POST"])
def api_journal():
    if request.method == "POST":
        ok, msg = journal.apply(request.get_json(silent=True) or {})
        if not ok:
            return jsonify(error=msg), 400
    return jsonify(journal.state())


@app.route("/api/positions", methods=["GET", "POST"])
def api_positions():
    if request.method == "POST":
        ok, msg = positions.apply(request.get_json(silent=True) or {})
        if not ok:
            return jsonify(error=msg), 400
    return jsonify(positions.state())


@app.route("/api/radar")
def api_radar():
    return jsonify(radar.state())


@app.route("/api/radar/suivre", methods=["POST"])
def api_radar_suivre():
    ok, msg = radar.apply(request.get_json(silent=True) or {})
    if not ok:
        return jsonify(error=msg), 400
    return jsonify(ok=True)


@app.route("/taux")
def taux_page():
    return send_from_directory(BASE, "probas.html")


@app.route("/api/probas")
def api_probas():
    try:
        return jsonify(probas.build(cal_full()))
    except Exception as e:
        return jsonify(error=str(e)), 502


@app.route("/api/data")
def data():
    tf = request.args.get("tf", "TD")
    if tf not in SOURCE:
        tf = "TD"
    try:
        sub = window(usd_values(closes(*SOURCE[tf])), tf)
        st = max(1, len(sub) // 600)  # max ~600 points : JSON leger, rafraichissement rapide
        sub = pd.concat([sub.iloc[:-1:st], sub.iloc[-1:]])
        logs = np.log(sub / sub.iloc[0])
        total = logs[CUR].sum(axis=1)
        series = {c: [round(x, 4) for x in ((logs[c] - (total - logs[c]) / 7) * 100)] for c in CUR}
        day = window(usd_values(closes(*SOURCE["1D"])), "1D")
        try:
            wk = window(usd_values(closes(*SOURCE["5D"])), "5D")
        except Exception:
            wk = None
        pairs = {}
        for p in PAIRS:
            b, q = p[:3], p[3:]
            px = day[b] / day[q]
            pairs[p] = {"p": round(float(px.iloc[-1]), 3 if q == "JPY" else 5),
                        "c": round(float(px.iloc[-1] / px.iloc[0] - 1) * 100, 3),
                        "r": round(float(px.max() / px.min() - 1) * 100, 3),
                        "w": (round(float((wk[b].iloc[-1] / wk[q].iloc[-1]) / (wk[b].iloc[0] / wk[q].iloc[0]) - 1) * 100, 3)
                              if wk is not None else None)}
        return jsonify(t=[int(i.timestamp() * 1000) for i in sub.index], series=series, pairs=pairs, multi=multi(),
                       updated=datetime.now(timezone.utc).isoformat())
    except Exception as e:  # source indisponible
        return jsonify(error=str(e)), 502


def prefetch():
    """Boucles d'arriere-plan independantes : les prix lents ne bloquent plus calendrier, actus et feu vert."""
    def prices():
        while True:
            for s in set(SOURCE.values()):
                try:
                    closes(*s)
                except Exception:
                    pass
            time.sleep(6)
    threading.Thread(target=prices, daemon=True).start()

    def every(fn, secs):
        last = [0.0]

        def run():
            if time.time() - last[0] >= secs:
                last[0] = time.time()
                fn()
        return run
    while True:
        for fn in (calendar, lambda: news_records(True), every(feuvert.refresh_vix, 60), every(feuvert.refresh_ctx, 120)):
            try:
                fn()
            except Exception:
                pass
        time.sleep(6)


# ------------------------------------------------------------------ Charts (page /charts) : bougies, tracés, plans de trade
@app.route("/charts")
def charts_page():
    return send_from_directory(BASE, "charts.html")


@app.route("/api/charts/symbols")
def api_charts_symbols():
    return jsonify(charts.symbols())


@app.route("/api/charts/candles")
def api_charts_candles():
    try:
        sym, tf = request.args.get("sym", "EURUSD"), request.args.get("tf", "H1")
        return jsonify(sym=sym, tf=tf, candles=charts.candles(sym, tf))
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=str(e)), 502


@app.route("/api/charts/info")
def api_charts_info():
    try:
        return jsonify(charts.info(request.args.get("sym", "EURUSD")))
    except Exception as e:
        return jsonify(error=str(e)), 400


@app.route("/api/charts/plan", methods=["GET", "POST"])
def api_charts_plan():
    """Tracés et note d'un actif. A l'enregistrement, les alertes d'entrée (cloche) sont synchronisées avec Telegram."""
    if request.method == "POST":
        d = request.get_json(silent=True, force=True) or {}
        sym = str(d.get("sym", ""))
        if not charts.set_plan(sym, d.get("drawings"), d.get("note")):
            return jsonify(error="Plan invalide."), 400
        try:
            charts.sync_alerts(sym, d.get("drawings") or [], price)
        except Exception:
            pass
        return jsonify(ok=True)
    return jsonify(charts.get_plan(request.args.get("sym", "")))


# ------------------------------------------------------------------ Faucets : sites ouverts dans des fenetres flottantes
FAUCETS = {
    "faucetcrypto": ("FaucetCrypto", "https://faucetcrypto.com/dashboard/ptc"),
    "rollercoin": ("RollerCoin", "https://rollercoin.com"),
    "rewardjoy": ("RewardJoy", "https://www.rewardjoy.com/dashboard/ads_surf"),
    "simplebits": ("SimpleBits", "https://simplebits.io/dashboard"),
    "dutchy": ("DutchyCorp", "https://autofaucet.dutchycorp.space/login.php"),
    "cointiply": ("Cointiply", "https://cointiply.com"),
}
_wins = {}


class Api:
    """Appele depuis l'interface (window.pywebview.api). Chaque site = vraie fenetre de navigateur :
    connexion, captchas, publicites et bouton Reclamer fonctionnent comme dans un navigateur."""

    def open_site(self, key, on_top=False, n=0):
        import webview
        if key not in FAUCETS:
            return False
        w = _wins.get(key)
        if w is not None:
            try:
                w.restore()
                w.show()
                w.on_top = bool(on_top)
                return True
            except Exception:
                _wins.pop(key, None)
        name, url = FAUCETS[key]
        w = webview.create_window("Faucet - " + name, url, width=1100, height=780, x=80 + 36 * n, y=60 + 36 * n,
                                  on_top=bool(on_top), background_color="#09090a")
        _wins[key] = w
        w.events.closed += lambda k=key: _wins.pop(k, None)
        return True

    def open_all(self, on_top=False):
        for i, k in enumerate(FAUCETS):
            self.open_site(k, on_top, i)
        return True

    def close_all(self):
        for k, w in list(_wins.items()):
            try:
                w.destroy()
            except Exception:
                pass
            _wins.pop(k, None)
        return True

    def open_browser(self, url):
        """Ouvre une adresse du terminal dans le navigateur du PC (la reconnaissance vocale y fonctionne)."""
        if str(url).startswith("http://localhost:5000"):
            webbrowser.open(url)
            return True
        return False

    def opened(self):
        return list(_wins)


def port_busy():
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", 5000)) == 0


def wait_ready(timeout=25):
    end = time.time() + timeout
    while time.time() < end and not port_busy():
        time.sleep(0.15)


def serve():
    threading.Thread(target=prefetch, daemon=True).start()
    threading.Thread(target=translator, daemon=True).start()
    threading.Thread(target=secteurs.run, daemon=True).start()
    threading.Thread(target=lambda: [(inflation.refresh(), time.sleep(inflation.EVERY if inflation.get() else 60)) for _ in iter(int, 1)], daemon=True).start()
    threading.Thread(target=alertes.run, args=(cal_full, fv_data, price, get_crypto), daemon=True).start()
    threading.Thread(target=crypto.run, daemon=True).start()
    threading.Thread(target=cryptonews.run, daemon=True).start()
    threading.Thread(target=positions.run, args=(get_crypto,), daemon=True).start()
    threading.Thread(target=radar.run, args=(fv_data, get_crypto, cal_full), daemon=True).start()
    threading.Thread(target=lambda: [(probas.refresh(), time.sleep(60)) for _ in iter(int, 1)], daemon=True).start()
    threading.Thread(target=rapport.run_daily, args=(rapport_data,), daemon=True).start()
    threading.Thread(target=hub.run, daemon=True).start()
    if _mob["on"]:
        print("Acces telephone : http://%s:5000/?k=%s" % (lan_ip(), _mob["code"]))
    app.run(host="0.0.0.0" if _mob["on"] else "127.0.0.1", port=5000, threaded=True)


if __name__ == "__main__":
    try:
        import webview  # fenetre d'application native
    except ImportError:
        webview = None
    running = port_busy()  # deja lance : on ouvre seulement une fenetre
    if "--fond" in sys.argv:  # sans fenetre : les alertes Telegram continuent en arriere-plan
        if not running:
            serve()
        sys.exit()
    if webview:
        if not running:
            threading.Thread(target=serve, daemon=True).start()
        wait_ready()
        webview.create_window("Macro Terminal", "http://localhost:5000", width=1600, height=950,
                              background_color="#09090a", js_api=Api())
        try:  # private_mode=False : les connexions aux sites (cookies) sont gardees entre deux lancements
            webview.start(private_mode=False, storage_path=os.path.join(
                os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__)), "webview_data"))
        except TypeError:
            webview.start()
    elif not running:
        serve()
