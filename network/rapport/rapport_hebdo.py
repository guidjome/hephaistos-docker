#!/usr/bin/env python3
"""Rapport hebdomadaire de latence LAN (Smokeping -> Telegram).

Lit les RRD Smokeping via `docker exec smokeping rrdtool fetch`, calcule les
statistiques des 7 derniers jours, compare à la semaine précédente, repère les
heures problématiques et envoie le tout sur Telegram (libellés seulement, pas d'IP).

Usage : rapport_hebdo.py [--dry-run]
"""
import math
import os
import statistics
import subprocess
import sys
import time
from collections import defaultdict
from datetime import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.join(BASE, "..", ".env")
SMOKEPING_URL = "http://127.0.0.1:8095/smokeping/smokeping.cgi"
PINGS = 20

# (catégorie, chemin RRD/cible, libellé)
TARGETS = [
    ("Infra", "Infra.LinksysPrincipal", "Linksys principal"),
    ("Infra", "Infra.Livebox", "Livebox"),
    ("Mesh", "Mesh.BorneDressing", "Sat. BorneDressing"),
    ("Clients", "Clients.NAS", "NAS Synology"),
    ("Clients", "Clients.HomeAssistant", "Home Assistant"),
    ("Clients", "Clients.MacMini", "Mac mini"),
    ("Clients", "Clients.AppleSalon", "Apple Salon"),
    ("Clients", "Clients.Sonos", "Sonos"),
    ("Clients", "Clients.HueBridge", "Pont Hue"),
]


def load_env():
    env = {}
    with open(ENV) as f:
        for line in f:
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.strip().split("=", 1)
                env[k] = v.strip("'\"")
    return env


def fetch(target, start, end, res):
    """Retourne [(ts, loss, median_ms, [pings_ms])] en ignorant les lignes vides."""
    path = "/data/" + target.replace(".", "/") + ".rrd"
    out = subprocess.run(
        ["docker", "exec", "smokeping", "rrdtool", "fetch", path, "AVERAGE",
         "-r", str(res), "-s", str(start), "-e", str(end)],
        capture_output=True, text=True, check=True, env={**os.environ, "LC_ALL": "C"},
    ).stdout.splitlines()
    names = out[0].split()
    i_loss, i_med = names.index("loss"), names.index("median")
    i_pings = [names.index(f"ping{n}") for n in range(1, PINGS + 1)]
    rows = []
    for line in out[2:]:
        ts, vals = line.split(":", 1)
        v = [float(x) for x in vals.split()]
        if math.isnan(v[i_loss]):
            continue
        med = v[i_med] * 1000 if not math.isnan(v[i_med]) else None
        pings = [v[i] * 1000 for i in i_pings if not math.isnan(v[i])]
        rows.append((int(ts), v[i_loss], med, pings))
    return rows


def pct(values, p):
    if not values:
        return None
    s = sorted(values)
    return s[min(len(s) - 1, int(round(p / 100 * (len(s) - 1))))]


def stats(rows):
    if not rows:
        return None
    meds = [r[2] for r in rows if r[2] is not None]
    pings = [p for r in rows for p in r[3]]
    loss_tot = sum(r[1] for r in rows)
    return {
        "n": len(rows),
        "loss_pct": 100 * loss_tot / (len(rows) * PINGS),
        "loss_min": sum(1 for r in rows if r[1] > 0),
        "down_min": sum(1 for r in rows if r[1] >= PINGS),
        "med": statistics.median(meds) if meds else None,
        "p95": pct(pings, 95),
        "max": max(pings) if pings else None,
    }


def bad_hours(rows, week_med):
    """Heures de la journée où ça se dégrade (pertes ou latence)."""
    by_h = defaultdict(list)
    for r in rows:
        by_h[datetime.fromtimestamp(r[0]).hour].append(r)
    flagged = []
    for h, rs in by_h.items():
        s = stats(rs)
        med_bad = s["med"] and week_med and s["med"] > max(3 * week_med, week_med + 5)
        p95_bad = s["p95"] and week_med and s["p95"] > max(4 * week_med, 10)
        if s["loss_pct"] >= 1 or med_bad or p95_bad:
            flagged.append((s["loss_pct"], s["p95"] or 0, h))
    flagged.sort(reverse=True)
    return sorted(h for _, _, h in flagged[:4])


def fmt_hours(hours):
    if not hours:
        return ""
    # regroupe les heures consécutives en plages
    ranges, start, prev = [], hours[0], hours[0]
    for h in hours[1:] + [None]:
        if h is not None and h == prev + 1:
            prev = h
            continue
        ranges.append(f"{start}h–{prev + 1}h")
        if h is not None:
            start = prev = h
    return ", ".join(ranges)


def f(v, nd=1):
    return "  n/a" if v is None else f"{v:5.{nd}f}"


def build():
    now = int(time.time())
    week = 7 * 86400
    lines, worst = [], (0, None, None)
    cat_prev = None
    for cat, target, label in TARGETS:
        try:
            cur_rows = fetch(target, now - week, now, 60)
            prev_rows = fetch(target, now - 2 * week, now - week, 300)
        except subprocess.CalledProcessError:
            lines.append(f"  {label:<18} (pas de données)")
            continue
        cur, prev = stats(cur_rows), stats(prev_rows)
        if cat != cat_prev:
            lines.append(cat)
            cat_prev = cat
        if not cur:
            lines.append(f"  {label:<18} (pas de données)")
            continue
        warn = (cur["loss_pct"] >= 0.5
                or (cur["p95"] and cur["med"] and cur["p95"] > max(4 * cur["med"], 10)))
        trend = ""
        if prev and prev["med"] and cur["med"]:
            if cur["med"] > prev["med"] * 1.5 and cur["med"] - prev["med"] > 2:
                trend, warn = " ↑lat", True
            elif cur["loss_pct"] - prev["loss_pct"] >= 0.5:
                trend, warn = " ↑perte", True
        mark = "⚠" if warn else " "
        lines.append(
            f"{mark} {label:<18}{f(cur['med'])} {f(cur['p95'])} {f(cur['max'], 0)}"
            f" {cur['loss_pct']:5.2f}%{trend}"
        )
        extra = []
        if cur["down_min"]:
            extra.append(f"injoignable {cur['down_min']} min")
        if warn:
            hrs = fmt_hours(bad_hours(cur_rows, cur["med"]))
            if hrs:
                extra.append(f"heures : {hrs}")
        if extra:
            lines.append(f"    ↳ {' · '.join(extra)}")
        score = cur["loss_pct"] * 10 + (cur["p95"] or 0) / max(cur["med"] or 1, 0.1)
        if warn and score > worst[0]:
            worst = (score, target, label)

    d1 = datetime.fromtimestamp(now - week).strftime("%d/%m")
    d2 = datetime.fromtimestamp(now).strftime("%d/%m")
    header = f"📊 <b>Réseau maison — semaine du {d1} au {d2}</b>"
    table = ["                    méd   p95   max  perte",
             "                    (ms)  (ms)  (ms)", *lines]
    legend = "⚠ = à surveiller · ↑ = dégradé vs semaine précédente"
    if not worst[1]:
        legend += "\n✅ Rien d'anormal cette semaine."
    body = header + "\n<pre>" + html_escape("\n".join(table)) + "</pre>\n" + legend
    return body, worst


def html_escape(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def tg(env, method, form, files=None):
    args = ["curl", "-s", "-m", "30", "-o", "/dev/null", "-w", "%{http_code}", "-K", "-"]
    for k, v in form.items():
        args += ["--form-string", f"{k}={v}"]
    for k, v in (files or {}).items():
        args += ["-F", f"{k}=@{v}"]
    cfg = f'url = "https://api.telegram.org/bot{env["TELEGRAM_BOT_TOKEN"]}/{method}"\n'
    code = subprocess.run(args, input=cfg, capture_output=True, text=True).stdout
    if code != "200":
        print(f"Telegram {method} : HTTP {code}", file=sys.stderr)
        sys.exit(1)


def main():
    dry = "--dry-run" in sys.argv
    body, (_, worst_target, worst_label) = build()
    if dry:
        print(body)
        print("graphique joint :", worst_label or "aucun")
        return
    env = load_env()
    chat = env["TELEGRAM_CHAT_ID"]
    tg(env, "sendMessage", {"chat_id": chat, "text": body, "parse_mode": "HTML"})
    if worst_target:
        png = os.path.join(BASE, "graph.png")
        url = f"{SMOKEPING_URL}?displaymode=a;start=now-7d;end=now;target={worst_target}"
        subprocess.run(["curl", "-s", "-m", "60", "-o", png, url], check=True)
        tg(env, "sendPhoto", {"chat_id": chat, "caption": f"{worst_label} — 7 derniers jours"},
           {"photo": png})


if __name__ == "__main__":
    main()
