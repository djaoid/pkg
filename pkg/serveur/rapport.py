"""Rapport journalier : resume du marche en francais simple, assemble avec tout ce que l'application sait deja
(force des devises, feu vert, calendrier, banques centrales, inflation, rotation par secteur, actualites).
Il decrit le CONTEXTE du jour et les points de vigilance : il ne predit pas la direction du marche.
Option : envoi automatique sur Telegram chaque jour ouvre (reglages « resume » et « resume_h » dans alertes_config.json)."""
import html
import time
from datetime import datetime

import alertes
import feuvert
import statistiques

CUR = feuvert.CUR
NOM = {"USD": "le dollar US", "EUR": "l'euro", "GBP": "la livre", "JPY": "le yen", "CHF": "le franc suisse",
       "AUD": "le dollar australien", "CAD": "le dollar canadien", "NZD": "le dollar néo-zélandais"}
JOURS = ["lundi", "mardi", "mercredi", "jeudi", "vendredi", "samedi", "dimanche"]
MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]
ATT = {"up": "une hausse", "down": "une baisse", "hold": "un maintien"}
RISQUE = {"AUD", "NZD", "CAD"}      # devises qui profitent de l'appetit pour le risque
REFUGE = {"JPY", "CHF", "USD"}      # devises refuges


# ------------------------------------------------------------------ petits outils
def _ts(e):
    try:
        return datetime.fromisoformat(e["date"]).timestamp()
    except Exception:
        return None


def _hm(ts):
    return datetime.fromtimestamp(ts).strftime("%H:%M")


def _titre(e):
    return e.get("ft") or e.get("title", "")


def _pct(v, d=2):
    return (("%+." + str(d) + "f %%") % v).replace(".", ",") if v is not None else "—"


def _fmt(v, d=1):
    return (("%." + str(d) + "f") % v).replace(".", ",") if v is not None else "—"


def _delai(minutes):
    m = int(round(minutes))
    if m < 60:
        return "dans %d min" % m
    h, r = divmod(m, 60)
    return "dans %d h%s" % (h, "" if r == 0 else " %02d" % r)


def _quand(ts, now):
    """« aujourd'hui 14:30 », « demain 10:00 » ou « jeudi 04/12 10:00 »."""
    d, n = datetime.fromtimestamp(ts), datetime.fromtimestamp(now)
    diff = (d.date() - n.date()).days
    jour = "aujourd'hui" if diff == 0 else "demain" if diff == 1 else "%s %s" % (JOURS[d.weekday()], d.strftime("%d/%m"))
    return "%s %s" % (jour, d.strftime("%H:%M"))


def _it(t, c="", d=""):
    return dict(t=t, c=c, d=d)


def _surprise(e):
    """+1 meilleur que prevu, -1 moins bon, 0 en ligne / indeterminable (meme logique que les alertes)."""
    ref = e.get("forecast") if alertes._num(e.get("forecast")) is not None else e.get("previous")
    try:
        return alertes._better(e.get("title", ""), e.get("actual"), ref)
    except Exception:
        return 0


# ------------------------------------------------------------------ sections
def _ambiance(sect, fv):
    """Climat general : appetit pour le risque ou refuge, volatilite, dollar, taux, or, petrole, actions."""
    items, mood, phrase = [], None, None
    cl = (sect or {}).get("classes")
    if cl:
        mood = cl.get("mood")
        txt = {"on": ("Appétit pour le risque : les investisseurs ont confiance.", "g"),
               "off": ("Les investisseurs se mettent à l'abri (valeurs refuges).", "r"),
               "mix": ("Pas de direction claire : l'argent hésite.", "a")}[mood]
        phrase = txt[0]
        items.append(_it(txt[0], txt[1]))
        if cl.get("ins"):
            items.append(_it("L'argent entre dans : %s." % ", ".join(cl["ins"])))
        if cl.get("outs"):
            items.append(_it("L'argent sort de : %s." % ", ".join(cl["outs"])))
    rows = (sect or {}).get("rows") or []
    if len(rows) >= 4:
        lead, lag = rows[:2], rows[-2:]
        items.append(_it("Secteurs actions en tête : %s. En retard : %s." % (
            ", ".join("%s (%s)" % (r["name"], _pct(r["rel5"], 1)) for r in lead),
            ", ".join("%s (%s)" % (r["name"], _pct(r["rel5"], 1)) for r in lag)), d="Performance sur 5 jours face au S&P 500."))
    v = feuvert._vix["d"]
    if v:
        last = v[0]
        etat, c = ("calme", "g") if last < feuvert.VIX_AMBER else ("nerveux", "a") if last < feuvert.VIX_RED else ("tendu", "r")
        items.append(_it("Volatilité (VIX) : %s, marché %s." % (_fmt(last), etat), c,
                         "Le VIX mesure la peur sur les actions américaines : plus il est haut, plus les mouvements sont brusques."))
    for x in (fv or {}).get("ctx") or []:
        items.append(_it("%s : %s (%s)" % (x["n"], _fmt(x["p"], 2), _pct(x["c"])), "g" if x["c"] > 0 else "r" if x["c"] < 0 else "", x.get("tip", "")))
    return items, mood, phrase


def _devises(strength, fv):
    """Force des devises : classement du jour, confirmation sur la semaine, paire la plus lisible."""
    s = strength or {}
    td, d1, d5, m1 = s.get("TD"), s.get("1D"), s.get("5D"), s.get("1M")
    base = td or d1
    if not base:
        return [], [], None, None
    rk = sorted(CUR, key=lambda c: -base[c])
    top, low = rk[0], rk[-1]
    rows = [dict(cur=c, td=(td or {}).get(c), d1=(d1 or {}).get(c), d5=(d5 or {}).get(c), m1=(m1 or {}).get(c)) for c in rk]
    spread = base[top] - base[low]
    items = [_it("Aujourd'hui, %s (%s) est la devise la plus forte et %s (%s) la plus faible." % (NOM[top], top, NOM[low], low),
                 d="Force mesurée sur l'ensemble des 28 paires, depuis minuit (UTC).")]
    if d5:
        r5 = sorted(CUR, key=lambda c: -d5[c])
        if top in r5[:2] and low in r5[-2:]:
            items.append(_it("Le mouvement se confirme sur 5 jours : signal plus solide.", "g"))
        elif top in r5[-3:] or low in r5[:3]:
            items.append(_it("Mais il va à l'inverse de la semaine : possible simple rebond, signal moins fiable.", "a"))
        items.append(_it("Sur 5 jours : plus forte %s, plus faible %s." % (r5[0], r5[-1])))
    if m1:
        r1 = sorted(CUR, key=lambda c: -m1[c])
        items.append(_it("Sur 1 mois : plus forte %s, plus faible %s." % (r1[0], r1[-1])))
    if spread < feuvert.SPREAD_AMBER:
        items.append(_it("L'écart entre la plus forte et la plus faible est petit : marché sans direction nette.", "a"))
    pair = (fv or {}).get("pair")
    if pair:
        items.append(_it("Paire la plus lisible : %s/%s (%s), à titre d'information et non un conseil." % (
            pair["sym"][:3], pair["sym"][3:], "achat" if pair["dir"] == "Long" else "vente"), d="Forte contre faible, sans garantie."))
    return items, rows, top, low


def _annonces(events, now):
    """Chiffres publies aujourd'hui (avec verdict) et annonces des 36 prochaines heures."""
    mid = datetime.fromtimestamp(now).replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
    pub, fut, net = [], [], {}
    for e in events or []:
        if e.get("country") not in CUR or e.get("impact") not in ("High", "Medium"):
            continue
        ts = _ts(e)
        if ts is None:
            continue
        if e.get("actual") and mid <= ts <= now + 600:
            pub.append((ts, e))
            if e.get("impact") == "High":
                net[e["country"]] = net.get(e["country"], 0) + _surprise(e)
        elif not e.get("actual") and now < ts <= now + 36 * 3600 and e.get("impact") == "High":
            fut.append((ts, e))
    pub.sort(key=lambda x: -x[0])
    fut.sort(key=lambda x: x[0])
    out_pub = []
    for ts, e in pub[:10]:
        q = _surprise(e)
        out_pub.append(_it("%s  %s  %s : %s (prévu %s, préc. %s) %s" % (
            _hm(ts), e["country"], _titre(e), e["actual"], e.get("forecast") or "—", e.get("previous") or "—",
            "▲ mieux que prévu" if q > 0 else "▼ moins bien que prévu" if q < 0 else "= en ligne"),
            "g" if q > 0 else "r" if q < 0 else "", "Impact élevé" if e.get("impact") == "High" else ""))
    out_fut = [_it("%s  %s  %s (prévu %s, préc. %s) · %s" % (
        _quand(ts, now), e["country"], _titre(e), e.get("forecast") or "—", e.get("previous") or "—", _delai((ts - now) / 60)),
        "", "") for ts, e in fut[:8]]
    bil = [_it("%s : les chiffres majeurs du jour sont globalement %s que prévu (solde %+d) → %s." % (
        c, "meilleurs" if v > 0 else "moins bons", v, "plutôt favorable à la devise" if v > 0 else "plutôt défavorable à la devise"),
        "g" if v > 0 else "r") for c, v in sorted(net.items(), key=lambda x: -abs(x[1])) if v]
    return out_pub, out_fut, bil, [x for x in fut]


def _flux(sect):
    """Direction du flux d'argent : actions / crypto / devises a risque face a or / obligations / dollar, puis rotation des secteurs.
    Estimation par les prix et les volumes (pas les flux reels des fonds)."""
    cl = (sect or {}).get("classes")
    if not cl or not cl.get("items"):
        return [], [], None
    its = sorted(cl["items"], key=lambda c: -c["z"])
    mood = cl.get("mood")
    ins, outs = [c["name"] for c in its if c["status"] == "in"], [c["name"] for c in reversed(its) if c["status"] == "out"]
    head = {"on": "Direction : l'argent va plutôt vers les actifs à risque (actions, crypto, devises à risque).",
            "off": "Direction : l'argent va plutôt vers les valeurs refuges (or, obligations, dollar).",
            "mix": "Direction : pas de direction nette, l'argent hésite entre risque et refuge."}[mood]
    items = [_it(head, {"on": "g", "off": "r", "mix": "a"}[mood],
                 "Entre : %s. Sort : %s." % (", ".join(ins) or "personne", ", ".join(outs) or "personne"))]
    for c in its:
        verbe = {"in": "l'argent entre", "out": "l'argent sort", "flat": "stable"}[c["status"]]
        items.append(_it("%s (%s) : %s · %s sur 5 jours" % (c["name"], c["sub"], verbe, _pct(c["p5"], 1)),
                         d="Plus l'actif bouge par rapport à son habitude, plus la barre est longue (score %s)." % _fmt(c["z"], 1)))
    rows = (sect or {}).get("rows") or []
    if len(rows) >= 4:
        gap = sect.get("gap", 0.0)
        style = "offensifs (tech, conso, finance…)" if gap >= 0.3 else "défensifs (santé, services publics…)" if gap <= -0.3 else None
        ent = [r["name"] for r in rows if r["status"] == "in"][:3]
        sor = [r["name"] for r in reversed(rows) if r["status"] == "out"][:3]
        txt = "Dans les actions, l'argent privilégie les secteurs %s." % style if style else "Dans les actions, pas de préférence nette entre secteurs offensifs et défensifs."
        items.append(_it(txt, "g" if gap >= 0.3 else "r" if gap <= -0.3 else "a",
                         "Secteurs qui reçoivent : %s. Secteurs qui perdent : %s." % (", ".join(ent) or "aucun", ", ".join(sor) or "aucun")))
    bars = [dict(n=c["name"], z=c["z"], st=c["status"], p5=c["p5"], kind=c["kind"]) for c in its]
    return items, bars, mood


def _banques(banks, events, now):
    items = []
    for b in (banks or {}).get("banks", []):
        n = b.get("next")
        proche = n and n["ts"] - now <= 10 * 86400
        if not (proche or b.get("tone") != "neutral"):
            continue
        p = ["%s : taux %s" % (b["bank"], ("%.2f %%" % b["rate"]).replace(".", ",") if b.get("rate") is not None else "inconnu")]
        if n:
            p.append("prochaine décision %s" % _quand(n["ts"], now))
            if b.get("expected"):
                p.append("le marché attend %s" % ATT[b["expected"]])
        if b.get("tone") != "neutral":
            p.append("ton récent %s" % ("hawkish (favorable à la devise)" if b["tone"] == "hawk" else "dovish (défavorable à la devise)"))
        items.append(_it(" · ".join(p), "g" if b.get("tone") == "hawk" else "r" if b.get("tone") == "dove" else ""))
    for t in (banks or {}).get("talks", []):
        if now - 3600 <= t["ts"] <= now + 48 * 3600:
            items.append(_it("Discours / réunion : %s %s %s" % (_quand(t["ts"], now), t["cur"], t["title"]), "a"))
    return items


def _inflation(infl):
    if not infl:
        return []
    s, items = infl.get("series", {}), []
    for k, nom in (("cpi", "Inflation CPI US"), ("core", "CPI de base"), ("corepce", "PCE de base (indicateur préféré de la Fed)")):
        x = s.get(k)
        if x:
            L = x["last"]
            items.append(_it("%s : %s sur un an (mois précédent %s)." % (nom, _pct(L["v"]).replace("+", ""), _pct(L["prev"]).replace("+", ""))))
    b5 = s.get("be5")
    if b5:
        items.append(_it("Anticipations d'inflation du marché à 5 ans : %s." % _pct(b5["last"]["v"]).replace("+", ""),
                         d="Ce que les investisseurs pensent de l'inflation future."))
    n = infl.get("next")
    if n:
        items.append(_it("Prochain CPI US : %s (prévu %s, préc. %s)." % (_quand(n["ts"], time.time()), n.get("forecast") or "—", n.get("previous") or "—")))
    if infl.get("read"):
        items.append(_it(infl["read"]))
    return items


def _vigilance(fv, fut, now):
    items = []
    for c in (fv or {}).get("criteria", []):
        if c["s"] in ("a", "r"):
            items.append(_it("%s : %s" % (c["name"], c["detail"]), c["s"]))
    for ts, e in fut[:4]:
        if ts - now <= 24 * 3600:
            items.append(_it("Évite d'ouvrir une position entre %s et %s (%s %s)." % (
                _hm(ts - feuvert.EVT_RED_BEFORE * 60), _hm(ts + feuvert.EVT_RED_AFTER * 60), e["country"], _titre(e)), "a",
                "Autour d'une annonce majeure, les prix bougent vite et les spreads s'élargissent."))
    return items


def _actus(fv):
    out = []
    for n in (fv or {}).get("news", []):
        if n.get("tag") in ("geo", "macro"):
            out.append(_it("%s  %s" % (_hm(n["ts"]), n.get("fr") or n["title"]), "r" if n.get("tag") == "geo" and n.get("w", 0) >= 3 else ""))
        if len(out) >= 6:
            break
    return out


def _lecture(mood, top, low, strength):
    """Croise le climat (risque / refuge) avec la devise la plus forte : coherent ou contradictoire ?"""
    if not mood or not top or mood == "mix":
        return []
    fav = RISQUE if mood == "on" else REFUGE
    base = (strength or {}).get("TD") or (strength or {}).get("1D")
    if not base:
        return []
    rk = sorted(CUR, key=lambda c: -base[c])
    forts, faibles = set(rk[:2]), set(rk[-2:])
    nom = "devises à risque (AUD, NZD, CAD)" if mood == "on" else "devises refuges (JPY, CHF, USD)"
    if forts & fav and not (faibles & fav):
        return [_it("Les %s sont bien parmi les plus fortes : le forex confirme le climat des marchés." % nom, "g")]
    if faibles & fav and not (forts & fav):
        return [_it("Les %s sont parmi les plus faibles alors que le climat les favorise : signal contradictoire, prudence." % nom, "a")]
    return [_it("Les %s ne se démarquent pas encore : le forex ne confirme pas (encore) le climat des marchés." % nom)]


def _discours(fed):
    """Ton du discours entendu en direct et phrases importantes (pour la conclusion)."""
    if not fed or not fed.get("n"):
        return []
    t = {"hawk": ("plutôt hawkish (restrictif : favorable à la devise)", "g"), "dove": ("plutôt dovish (accommodant : défavorable à la devise)", "r"),
         "neutral": ("sans orientation nette", "")}[fed["tone"]]
    items = [_it("Discours suivi en direct (%s) : %d phrases entendues, ton %s." % (fed["who"], fed["n"], t[0]), t[1])]
    for k in fed.get("key", []):
        lab = {"hawk": "hawkish", "dove": "dovish"}.get(k.get("tone"), "")
        items.append(_it("%s à %s : « %s »" % (k.get("who", fed["who"]), _hm(k["ts"]), k.get("fr") or k["en"]),
                         "g" if k.get("tone") == "hawk" else "r" if k.get("tone") == "dove" else "a",
                         ("Original : " + k["en"]) + ((" · " + lab) if lab else "")))
    return items


def _conclusion(fv, mood, top, low, lect, fut, now, flux=None, fed=None):
    """Synthese en quelques phrases : climat, devises, posture a adopter, prochaine annonce. Contexte, pas prevision."""
    items = []
    clim = {"on": "Le climat est à l'appétit pour le risque", "off": "Le climat est à la prudence (refuge)",
            "mix": "Le climat est partagé, sans direction claire"}.get(mood)
    if clim:
        items.append(_it(clim + ".", {"on": "g", "off": "r", "mix": "a"}[mood]))
    if flux:
        items.append(_it(flux[0]["t"], flux[0]["c"]))
    if top and low:
        conf = lect[0]["c"] if lect else ""
        suite = (" et le forex le confirme" if conf == "g" else " mais le forex le contredit" if conf == "a" else "")
        items.append(_it("Côté devises, %s domine et %s est la plus faible%s." % (top, low, suite)))
    v = (fv or {}).get("verdict")
    if v == "g":
        items.append(_it("Posture : les conditions sont réunies pour chercher un setup, avec une taille de position et un stop définis à l'avance.", "g"))
    elif v == "a":
        items.append(_it("Posture : prudence. Réduis la taille ou attends une meilleure lisibilité (%s)." % (fv.get("why") or "voir « À surveiller »"), "a"))
    elif v == "r":
        items.append(_it("Posture : pas le moment de trader (%s). Mieux vaut rester à l'écart." % (fv.get("why") or "conditions défavorables"), "r"))
    items += _discours(fed)
    if fut:
        ts, e = fut[0]
        items.append(_it("Prochain rendez-vous : %s %s, %s." % (e["country"], _titre(e), _quand(ts, now)), "a"))
    if items:
        items.append(_it("En résumé : ce sont des repères pour décider avec discipline, pas une prévision de ce que le marché va faire."))
    return items


# ------------------------------------------------------------------ rapport
def build(events, strength, fv, sect, banks, infl, now=None, fed=None):
    now = now or time.time()
    d = datetime.fromtimestamp(now)
    date = "%s %d %s %d" % (JOURS[d.weekday()].capitalize(), d.day, MOIS[d.month - 1], d.year)
    amb, mood, mphrase = _ambiance(sect, fv)
    dev, rows, top, low = _devises(strength, fv)
    pub, fut_items, bil, fut = _annonces(events, now)
    banq, inf, vig, act = _banques(banks, events, now), _inflation(infl), _vigilance(fv, fut, now), _actus(fv)
    lect = _lecture(mood, top, low, strength)
    flux, bars, _m = _flux(sect)

    # --- bandeau : verdict du feu vert + climat
    if fv:
        head = dict(t=fv["label"], c=fv["verdict"], s=fv["sub"])
    else:
        head = dict(t="Rapport du jour", c="a", s="Données de marché en cours de chargement…")
    keys = []
    if mphrase:
        keys.append(_it(mphrase, {"on": "g", "off": "r", "mix": "a"}[mood]))
    if flux:
        keys.append(_it(flux[0]["t"], flux[0]["c"]))
    if top and low:
        keys.append(_it("Devises : %s fort, %s faible aujourd'hui." % (top, low)))
    if fut:
        ts, e = fut[0]
        keys.append(_it("Prochaine annonce majeure : %s %s, %s." % (e["country"], _titre(e), _quand(ts, now)), "a"))
    for c in (fv or {}).get("criteria", []):
        if c["id"] == "geo" and c["s"] != "g":
            keys.append(_it("Tension géopolitique : %s" % c["detail"], c["s"]))
    if fv and fv["verdict"] != "g":
        keys.append(_it("Feu vert : %s" % fv["sub"], fv["verdict"]))

    secs = [dict(id="key", title="À retenir", items=keys),
            dict(id="flux", title="Où va l'argent (direction du flux)", items=flux, bars=bars,
                 note="Estimation : mouvement des prix sur 5 jours comparé à la nervosité habituelle de chaque actif, confirmé par les volumes. Ce ne sont pas les flux réels des fonds."),
            dict(id="amb", title="Climat des marchés", items=amb + lect),
            dict(id="dev", title="Les devises", items=dev + bil, rows=rows),
            dict(id="pub", title="Chiffres publiés aujourd'hui", items=pub, note="▲ meilleur que prévu : en général favorable à la devise. ▼ moins bon : défavorable."),
            dict(id="fut", title="Annonces à venir (36 h)", items=fut_items),
            dict(id="ban", title="Banques centrales", items=banq),
            dict(id="inf", title="Inflation US", items=inf),
            dict(id="act", title="Actualités qui comptent", items=act),
            dict(id="vig", title="À surveiller", items=vig),
            dict(id="con", title="Conclusion", items=_conclusion(fv, mood, top, low, lect, fut, now, flux, fed))]
    secs[1:1] = statistiques.sections(events, now)
    secs = [s for s in secs if s["items"]]
    return dict(date=date, ts=now, head=head, sections=secs, ready=bool(fv and strength),
                note="Ce rapport décrit le contexte du moment à partir des données de l'application. Ce n'est ni une prévision ni un conseil en investissement.")


# ------------------------------------------------------------------ Telegram
def to_telegram(r):
    e = lambda x: html.escape(x, quote=False)
    out = ["📰 <b>Rapport du jour</b> · %s" % e(r["date"]), "%s <b>%s</b>\n%s" % (
        {"g": "🟢", "a": "🟠", "r": "🔴"}.get(r["head"]["c"], "⚪"), e(r["head"]["t"]), e(r["head"]["s"]))]
    for s in r["sections"]:
        if s["id"] in ("key", "stats", "flux", "dev", "fut", "vig", "con"):
            out.append("\n<b>%s</b>" % e(s["title"]))
            out += ["• " + e(i["t"]) for i in s["items"][:(10 if s["id"] == "con" else 4 if s["id"] == "flux" else 5)]]
    out.append("\n<i>Contexte du moment, pas un conseil.</i>")
    return "\n".join(out)[:4000]


def run_daily(get_report):
    """Boucle d'arriere-plan (thread daemon) : envoie le rapport une fois par jour ouvre, a l'heure choisie."""
    while True:
        try:
            c = alertes._conf
            now = datetime.now()
            day = now.strftime("%Y-%m-%d")
            if (c.get("resume") and c.get("token") and c.get("chat_id") and now.weekday() < 5
                    and now.hour >= int(c.get("resume_h", 8)) and alertes._st.get("rapport_day") != day):
                r = get_report()
                if r and r.get("ready"):
                    ok, _ = alertes.send(to_telegram(r))
                    if ok:
                        with alertes._lock:
                            alertes._st["rapport_day"] = day
                            alertes._write(alertes.STATE, alertes._st)
        except Exception:
            pass
        time.sleep(60)
