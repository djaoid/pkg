"""Actualite crypto en direct : flux CoinDesk, Cointelegraph, The Block, Decrypt (gratuits, sans cle), verifies toutes les 30 s.
Chaque titre est classe : 2 = critique (piratage, faillite, depeg, SEC, retrait de cotation...), 1 = important (ETF, regulation,
listing, grandes societes...), 0 = normal. Les titres critiques recents alimentent le feu vert crypto et les alertes Telegram.
Ca signale « ce titre peut bouger le marche », jamais « le marche va monter / baisser »."""
import json
import os
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

import actuals

FEEDS = [("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"), ("Cointelegraph", "https://cointelegraph.com/rss"),
         ("The Block", "https://www.theblock.co/rss.xml"), ("Decrypt", "https://decrypt.co/feed")]
EVERY = 30                      # secondes entre deux lectures des flux
KEEP_H, KEEP_MAX = 48, 300      # memoire des titres
CRIT_WINDOW_H = 2               # un titre critique pese sur le feu vert pendant 2 h
CRIT_RED_HOUR = 2               # 2 titres critiques en 1 h = rouge ; 1 titre critique en 2 h = orange

CRIT = re.compile(r"\b(hack(?:ed|s|ers?|ing)?|exploit(?:ed|s)?|drain(?:ed|s)?|stolen|theft|breach(?:ed)?|rug ?pull|bankrupt\w*|"
                  r"insolven\w*|collaps\w+|de-?peg\w*|loses? (?:its )?peg|halts? (?:withdrawals?|trading|deposits?)|"
                  r"suspends? (?:withdrawals?|trading|deposits?)|delist\w*|flash crash|plunges?|plummets?|"
                  r"seiz(?:ed|es|ure)|arrest(?:ed|s)?|indict\w*|frozen|freezes)\b", re.I)
CRIT_CS = re.compile(r"\b(?:SEC|DOJ|CFTC) (?:sues|charges|files|fines|probe\w*|investigat\w*)|\bSEC (?:lawsuit|complaint)")
IMPORTANT = re.compile(r"\b(etfs?|inflows?|outflows?|sec|cftc|regulat\w+|lawmakers?|congress|bill|stablecoins?|tether|usdt|usdc|"
                       r"fed|fomc|rate (?:cut|hike)|treasury|reserve|listing|lists|binance|coinbase|kraken|okx|bybit|blackrock|"
                       r"fidelity|strategy|microstrategy|saylor|upgrade|hard fork|halving|unlock\w*|whales?|liquidat\w+|"
                       r"tariffs?|ban|banned|approv\w+|rejects?|record high|all-time high|ath)\b", re.I)
COINS = {"BTC": r"\b(?:bitcoin|btc)\b", "ETH": r"\b(?:ethereum|ether|eth)\b", "SOL": r"\b(?:solana|sol)\b",
         "BNB": r"\b(?:bnb|binance coin|bnb chain)\b", "XRP": r"\b(?:xrp|ripple)\b", "DOGE": r"\b(?:dogecoin|doge)\b",
         "ADA": r"\b(?:cardano|ada)\b", "AVAX": r"\b(?:avalanche|avax)\b", "LINK": r"\b(?:chainlink|link)\b",
         "TON": r"\b(?:toncoin|ton)\b"}
COINS = {k: re.compile(v, re.I) for k, v in COINS.items()}

_dir = os.path.dirname(sys.executable if getattr(sys, "frozen", False) else os.path.abspath(__file__))
STORE = os.path.join(_dir, "crypto_news.json")
_lock = threading.Lock()
_news = []
_st = {"ok": 0.0, "err": ""}


def _load():
    try:
        with open(STORE, encoding="utf-8") as f:
            _news.extend(json.load(f))
    except Exception:
        pass


def _save():
    try:
        tmp = STORE + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(_news, f, ensure_ascii=False)
        os.replace(tmp, STORE)
    except Exception:
        pass


_load()


def classify(title):
    """2 critique, 1 important, 0 normal."""
    if CRIT.search(title) or CRIT_CS.search(title):
        return 2
    return 1 if IMPORTANT.search(title) else 0


def coins_in(title):
    return [k for k, rx in COINS.items() if rx.search(title)]


def _key(t):
    return re.sub(r"[^a-z0-9]", "", t.lower())[:70]


def _read(feed):
    name, url = feed
    return [(ts, t, name) for ts, t in actuals._one(url)]


def refresh():
    """Lit les flux et retient les nouveaux titres. -> liste des nouveaux titres."""
    with ThreadPoolExecutor(max_workers=len(FEEDS)) as ex:
        parts = list(ex.map(_read, FEEDS))
    got = [x for p in parts for x in p]
    now = time.time()
    if not got:
        _st["err"] = "aucun flux joignable"
        return []
    _st.update(ok=now, err="")
    new = []
    with _lock:
        seen = {_key(n["title"]) for n in _news}
        for ts, t, src in got:
            k = _key(t)
            if now - ts > KEEP_H * 3600 or k in seen:
                continue
            seen.add(k)
            n = dict(id=k[:40], ts=ts, title=t, src=src, lvl=classify(t), coins=coins_in(t))
            _news.append(n)
            new.append(n)
        if new:
            _news[:] = sorted((n for n in _news if now - n["ts"] <= KEEP_H * 3600), key=lambda n: -n["ts"])[:KEEP_MAX]
            _save()
    return new


def translate_pending(tr, limit=15):
    """Ajoute n['fr'] aux titres importants ou critiques d'abord ; tr = fonction de traduction."""
    with _lock:
        todo = sorted((n for n in _news if "fr" not in n), key=lambda n: (-n["lvl"], -n["ts"]))[:limit]
    for n in todo:
        n["fr"] = tr(n["title"])
    if todo:
        with _lock:
            _save()


def feed(now=None, n=18):
    """Titres recents pour l'ecran : les plus recents d'abord."""
    with _lock:
        items = sorted(_news, key=lambda x: -x["ts"])[:n]
    return [dict(id=x["id"], ts=x["ts"], title=x.get("fr") or x["title"], en=x["title"], src=x["src"], lvl=x["lvl"],
                 coins=x.get("coins", [])) for x in items]


def risk(now=None):
    """Critere du feu vert crypto : -> dict(s, detail)."""
    now = now or time.time()
    if not _st["ok"] and not _news:
        return dict(s="na", detail="Flux d'actualité crypto indisponible")
    with _lock:
        crit = sorted((n for n in _news if n["lvl"] == 2 and now - n["ts"] <= CRIT_WINDOW_H * 3600), key=lambda n: -n["ts"])
    if not crit:
        return dict(s="g", detail="Aucun titre critique dans les %d dernières heures" % CRIT_WINDOW_H)
    hour = sum(1 for n in crit if now - n["ts"] <= 3600)
    s = "r" if hour >= CRIT_RED_HOUR else "a"
    return dict(s=s, detail="%d titre(s) critique(s) en %d h : %s" % (len(crit), CRIT_WINDOW_H, (crit[0].get("fr") or crit[0]["title"])[:90]))


def run():
    """Boucle d'arriere-plan (thread daemon)."""
    while True:
        try:
            refresh()
        except Exception as e:
            _st["err"] = str(e)[:80]
        time.sleep(EVERY)
