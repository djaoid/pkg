"""Calendrier economique Investing.com (tous les evenements, « Actuel » en direct).
Lit le calendrier du site et renvoie des evenements au format de l'application :
dict(title, country, impact, date ISO, forecast, previous, actual, asrc='investing')."""
import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

# devise suivie -> identifiant de pays Investing (EUR = zone euro + Allemagne, France, Italie, Espagne)
COUNTRIES = {"USD": 5, "EUR": 72, "GBP": 4, "JPY": 35, "CHF": 12, "AUD": 25, "CAD": 6, "NZD": 43, "CNY": 37}
EXTRA_EUR = [17, 22, 10, 26]
TZ_ID = 55          # fuseau demande a Investing : GMT
TZ_OFFSET_H = 0     # si les heures affichees sont decalees, mets ici le decalage en heures (ex. 1 ou -1)
AJAX = "https://www.investing.com/economic-calendar/Service/getCalendarFilteredData"
WIDGET = "https://sslecal2.investing.com/"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
      "Chrome/124.0 Safari/537.36")
IMP = {1: "Low", 2: "Medium", 3: "High"}
ROW = re.compile(r"<tr[^>]*id=\"?eventRowId_(\d+)\"?[^>]*>(.*?)</tr>", re.S | re.I)
PERIOD = re.compile(r"\s*\((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec|q[1-4]|h[12])\)", re.I)


def _txt(s):
    s = html.unescape(re.sub(r"<[^>]+>", " ", s or "")).replace("\xa0", " ")
    s = re.sub(r"\s+", " ", s).strip()
    return "" if s in ("-", "\u2014") else s


def _cell(row, cls):
    m = re.search(r"<td[^>]*class=\"[^\"]*\b%s\b[^\"]*\"[^>]*>(.*?)</td>" % cls, row, re.S | re.I)
    return _txt(m.group(1)) if m else ""


def parse(page):
    """HTML Investing -> liste d'evenements."""
    out = []
    for m in ROW.finditer(page):
        row = m.group(0)
        raw = re.search(r"(?:data-event-datetime|event_timestamp)=\"(\d{4})[/-](\d\d)[/-](\d\d)[ T](\d\d):(\d\d)", row)
        if not raw:
            continue
        y, mo, d, h, mi = (int(x) for x in raw.groups())
        dt = datetime(y, mo, d, h, mi, tzinfo=timezone.utc) - timedelta(hours=TZ_OFFSET_H)
        cur = re.search(r"flagCur[^>]*>(.*?)</td>", row, re.S)
        cur = (re.findall(r"\b[A-Z]{3}\b", _txt(cur.group(1))) or [""])[-1] if cur else ""
        if cur in ("DEM", "FRF", "ITL", "ESP"):
            cur = "EUR"
        k = re.search(r"bull(\d)", row)
        n = int(k.group(1)) if k else 1
        t = re.search(r"<td[^>]*class=\"[^\"]*\bevent\b[^\"]*\"[^>]*>(.*?)</td>", row, re.S | re.I)
        title = PERIOD.sub("", _txt(t.group(1))).strip() if t else ""
        if not (cur and title):
            continue
        out.append(dict(title=title, country=cur, impact=IMP.get(min(n, 3), "Low"), date=dt.astimezone().isoformat(),
                        actual=_cell(row, "act"), forecast=_cell(row, "fore"), previous=_cell(row, "prev"),
                        asrc="investing", iid=m.group(1)))
    return out


def _get(url, post=None):
    hdr = {"User-Agent": UA, "Accept-Language": "en-US,en;q=0.9", "Referer": "https://www.investing.com/economic-calendar/",
           "X-Requested-With": "XMLHttpRequest", "Origin": "https://www.investing.com"}
    if post:
        hdr["Content-Type"] = "application/x-www-form-urlencoded"
    return urllib.request.urlopen(urllib.request.Request(url, data=post, headers=hdr), timeout=12).read().decode("utf-8", "replace")


def fetch(days_back=1, days_fwd=9):
    """Calendrier d'hier a +9 jours. Leve une exception si Investing refuse ou change de format."""
    ids = list(COUNTRIES.values()) + EXTRA_EUR
    today = datetime.now(timezone.utc).date()
    form = [("country[]", c) for c in ids] + [("importance[]", i) for i in (1, 2, 3)] + [
        ("dateFrom", (today - timedelta(days=days_back)).isoformat()), ("dateTo", (today + timedelta(days=days_fwd)).isoformat()),
        ("timeZone", TZ_ID), ("currentTab", "custom"), ("submitFilters", 1), ("limit_from", 0)]
    err = None
    try:  # 1) service du site (hier -> +9 jours)
        ev = parse(json.loads(_get(AJAX, urllib.parse.urlencode(form).encode())).get("data", ""))
        if ev:
            return ev
    except Exception as e:
        err = e
    try:  # 2) page du widget (semaine en cours)
        q = urllib.parse.urlencode({"importance": "1,2,3", "countries": ",".join(map(str, ids)), "calType": "week",
                                    "timeZone": TZ_ID, "lang": 1,
                                    "columns": "exc_flags,exc_currency,exc_importance,exc_actual,exc_forecast,exc_previous"})
        ev = parse(_get(WIDGET + "?" + q))
        if ev:
            return ev
    except Exception as e:
        err = err or e
    raise RuntimeError("Investing.com injoignable ou format inconnu : %s" % err)
