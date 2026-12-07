#!/usr/bin/env python3
"""
medir_balon_parado.py — gate de P16 (saque de puerta corto) y P17 (córner en contra).

Lee los replays de una o dos tandas de tanda.py y cuenta, desde el lado de RoboTech:

  Saques de puerta NUESTROS (P16)
    corto_lateral %   el primer toque tras salir del área es del lateral 4 o 5
    repetidos %       el saque se repitió (alguien tocó el balón dentro del área)
    perdidos_10s %    a los 100 ciclos el rival está más cerca del balón que nosotros
    GA_200            goles en contra en los 200 ciclos siguientes al saque
                      (la jugada se corta en el siguiente saque de centro: gol o medio tiempo)

  Córners del RIVAL (P17)
    primer_palo_m     distancia media de nuestro jugador más cercano al primer palo,
                      justo antes del saque (más bajo = mejor)
    punto_penal_m     lo mismo para el punto penal
    GA_200            goles en contra en los 200 ciclos siguientes al córner

    python3 scripts/rc26/medir_balon_parado.py p17_off p17_on      # dos tandas
    python3 scripts/rc26/medir_balon_parado.py p16_on -v           # una, con detalle
    python3 scripts/rc26/medir_balon_parado.py ~/rc/logs/partidos/x.rcg

Las etiquetas se buscan en TANDAS_DIR (default ~/rc/logs/tandas), igual que tanda.py.
"""
import argparse
import glob
import gzip
import math
import os
import re

TANDAS = os.path.expanduser(os.environ.get("TANDAS_DIR", "~/rc/logs/tandas"))

SHOW = re.compile(r"^\(show (\d+) \(\(b\) (\S+) (\S+) (\S+) (\S+)\)")
PLAYER = re.compile(r"\(\(([lr]) (\d+)\) \S+ \S+ (\S+) (\S+)")
PM = re.compile(r"^\(playmode (\d+) (\S+)\)")
TEAM = re.compile(r"^\(team \d+ (\S+) (\S+) (\d+) (\d+)")

PITCH_HL, GOAL_HW = 52.5, 7.01
PEN_X, PEN_HW = -36.0, 20.16
NEAR_POST = (-PITCH_HL + 0.8, GOAL_HW - 0.8)       # y con el signo del lado del balón
PEN_SPOT = (-PITCH_HL + 11.0, 0.0)
VENTANA_GOL = 200


def abrir(path):
    return gzip.open(path, "rt", errors="replace") if path.endswith(".gz") else \
        open(path, errors="replace")


def leer(path):
    shows, modes, team = {}, [], None
    with abrir(path) as fh:
        for ln in fh:
            if ln.startswith("(show"):
                m = SHOW.match(ln)
                if m:
                    ball = tuple(float(v) for v in m.group(2, 3, 4, 5))
                    pl = {(s, int(u)): (float(x), float(y))
                          for s, u, x, y in PLAYER.findall(ln)}
                    shows[int(m.group(1))] = (ball, pl)
            elif ln.startswith("(playmode"):
                m = PM.match(ln)
                if m:
                    modes.append((int(m.group(1)), m.group(2)))
            elif ln.startswith("(team"):
                m = TEAM.match(ln)
                if m:
                    team = m.groups()
    return shows, modes, team


def partido(path, nombre, verbose):
    shows, modes, team = leer(path)
    if not team or not shows:
        return None
    if team[0].lower().startswith(nombre):
        nos = "l"
    elif team[1].lower().startswith(nombre):
        nos = "r"
    else:
        return None
    ellos = "r" if nos == "l" else "l"
    fx = 1.0 if nos == "l" else -1.0          # coordenadas desde nuestro punto de vista

    def jug(c, s, u):
        p = shows.get(c, (None, {}))[1].get((s, u))
        return (fx * p[0], fx * p[1]) if p else None

    def bal(c):
        b = shows.get(c)
        return (fx * b[0][0], fx * b[0][1]) if b else None

    def mas_cerca(c, lado, pt, unums=range(1, 12)):
        best = None
        for u in unums:
            p = jug(c, lado, u)
            if p:
                d = math.hypot(p[0] - pt[0], p[1] - pt[1])
                if best is None or d < best[0]:
                    best = (d, u)
        return best

    goles_contra = [c for c, m in modes if m == "goal_" + ellos]
    # Un saque de centro (tras un gol o al empezar el 2º tiempo) corta la jugada: sin esto,
    # un saque justo antes del medio tiempo se "comía" el gol del rival tras su saque inicial.
    cortes = [c for c, m in modes if m.startswith("kick_off") or m in ("before_kick_off", "time_over")]

    def fin_jugada(c):
        nxt = [k for k in cortes if k > c]
        return min(c + VENTANA_GOL, nxt[0]) if nxt else c + VENTANA_GOL

    def gol_despues(c):
        f = fin_jugada(c)
        return any(c <= g <= f for g in goles_contra)

    r = {"partidos": 1, "GA": int(team[3] if nos == "l" else team[2]),
         "gk": 0, "gk_corto": 0, "gk_repetido": 0, "gk_perdido": 0, "gk_con_dato": 0, "gk_ga": 0,
         "ck": 0, "ck_post_m": 0.0, "ck_pen_m": 0.0, "ck_con_dato": 0, "ck_ga": 0}

    # ---- P16: nuestros saques de puerta
    for i, (c0, m) in enumerate(modes):
        if m != "goal_kick_" + nos:
            continue
        if i > 0 and modes[i - 1][1] == m:
            continue
        r["gk"] += 1
        c1 = modes[i + 1][0] if i + 1 < len(modes) else c0 + 200
        sig = modes[i + 1][1] if i + 1 < len(modes) else "-"
        recv = None                       # primer jugador que toca el balón fuera del área
        for c in range(c1, c1 + 60):
            b = bal(c)
            if not b:
                continue
            best = None
            for lado in (nos, ellos):
                x = mas_cerca(c, lado, b)
                if x and x[0] < 1.2 and (best is None or x[0] < best[0]):
                    best = (x[0], lado, x[1])
            if best:
                recv = best[1:]
                break
        if sig == "goal_kick_" + nos:
            tipo = "repetido"
            r["gk_repetido"] += 1
        elif recv and recv[0] == nos and recv[1] in (4, 5):
            tipo = "corto al lateral %d" % recv[1]
            r["gk_corto"] += 1
        else:
            tipo = "otro (%s)" % ("%s%d" % recv if recv else "nadie cerca")
        b = bal(c1 + 100) if c1 + 100 <= fin_jugada(c0) else None
        pos = None
        if b:
            dn, de = mas_cerca(c1 + 100, nos, b), mas_cerca(c1 + 100, ellos, b)
            if dn and de:
                pos = "nuestro" if dn[0] < de[0] else "rival"
                r["gk_con_dato"] += 1
                r["gk_perdido"] += pos == "rival"
        ga = gol_despues(c0)
        r["gk_ga"] += ga
        if verbose:
            print("  saque puerta c%-5d -> %-22s a los 10 s: %-7s%s" % (
                c0, tipo, pos or "?", "  ** GOL EN CONTRA **" if ga else ""))

    # ---- P17: córners del rival
    for i, (c0, m) in enumerate(modes):
        if m != "corner_kick_" + ellos:
            continue
        r["ck"] += 1
        c1 = modes[i + 1][0] if i + 1 < len(modes) else c0 + 100
        c = max(c0 + 1, c1 - 1)                     # justo antes del saque
        b = bal(c)
        ga = gol_despues(c0)
        r["ck_ga"] += ga
        if not b:
            continue
        s = -1.0 if b[1] < 0 else 1.0
        post = mas_cerca(c, nos, (NEAR_POST[0], s * NEAR_POST[1]), range(2, 12))
        pen = mas_cerca(c, nos, PEN_SPOT, range(2, 12))
        if post and pen:
            r["ck_con_dato"] += 1
            r["ck_post_m"] += post[0]
            r["ck_pen_m"] += pen[0]
            if verbose:
                print("  córner rival c%-5d primer palo #%d a %.1f m | punto penal #%d a %.1f m%s" % (
                    c0, post[1], post[0], pen[1], pen[0], "  ** GOL EN CONTRA **" if ga else ""))
    return r


def tanda(arg, nombre, verbose):
    if os.path.isfile(arg):
        files = [arg]
    else:
        d = arg if os.path.isdir(arg) else os.path.join(TANDAS, arg)
        files = sorted(glob.glob(os.path.join(d, "*.rcg")) + glob.glob(os.path.join(d, "*.rcg.gz")))
    tot = {}
    for f in files:
        if verbose:
            print("%s" % os.path.basename(f))
        r = partido(f, nombre, verbose)
        if r:
            for k, v in r.items():
                tot[k] = tot.get(k, 0) + v
    return tot


def pct(a, b):
    return 100.0 * a / b if b else float("nan")


def filas(t):
    n = t.get("partidos", 0)
    return [
        ("Partidos", n, None),
        ("Goles en contra / partido", t["GA"] / n if n else float("nan"), False),
        ("-- Saques de puerta nuestros / partido", t["gk"] / n if n else float("nan"), None),
        ("   corto al lateral %", pct(t["gk_corto"], t["gk"]), True),
        ("   repetidos %", pct(t["gk_repetido"], t["gk"]), False),
        ("   balón rival a los 10 s %", pct(t["gk_perdido"], t["gk_con_dato"]), False),
        ("   goles en contra ≤200 ciclos", t["gk_ga"], False),
        ("-- Córners del rival / partido", t["ck"] / n if n else float("nan"), None),
        ("   más cercano al primer palo (m)", t["ck_post_m"] / t["ck_con_dato"]
         if t["ck_con_dato"] else float("nan"), False),
        ("   más cercano al punto penal (m)", t["ck_pen_m"] / t["ck_con_dato"]
         if t["ck_con_dato"] else float("nan"), False),
        ("   goles en contra ≤200 ciclos", t["ck_ga"], False),
    ]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("tandas", nargs="+", help="1 o 2 etiquetas de tanda, carpetas o .rcg")
    ap.add_argument("--equipo", default="robotech", help="inicio del nombre de nuestro equipo")
    ap.add_argument("-v", "--verbose", action="store_true", help="detalle por saque/córner")
    a = ap.parse_args()
    nombre = a.equipo.lower()
    res = [(x, tanda(x, nombre, a.verbose)) for x in a.tandas[:2]]
    for x, t in res:
        if not t.get("partidos"):
            raise SystemExit("Sin partidos de %s en %s" % (a.equipo, x))
    cols = [filas(t) for _, t in res]
    print()
    print("%-40s" % "" + "".join("%14s" % os.path.basename(x.rstrip("/"))[:13] for x, _ in res))
    for i, (txt, _, mejor) in enumerate(cols[0]):
        vals = [c[i][1] for c in cols]
        linea = "%-40s" % txt + "".join("%14.2f" % v if isinstance(v, float) else "%14d" % v
                                         for v in vals)
        if len(vals) == 2 and mejor is not None and vals[0] == vals[0] and vals[1] == vals[1] \
                and vals[0] != vals[1]:
            linea += "   %s" % ("mejor" if (vals[1] > vals[0]) == mejor else "peor")
        print(linea)


if __name__ == "__main__":
    main()
