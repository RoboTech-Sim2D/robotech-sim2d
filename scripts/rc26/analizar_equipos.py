#!/usr/bin/env python3
"""
analizar_equipos.py — perfil de juego de cada equipo a partir de replays (.rcg).

    python3 scripts/rc26/analizar_equipos.py                        # logs de RC26
    python3 scripts/rc26/analizar_equipos.py --dir OTRA --dir OTRA2
    python3 scripts/rc26/analizar_equipos.py --nuestros ~/rc/logs/partidos   # + RoboTech
    python3 scripts/rc26/analizar_equipos.py --max 40               # prueba rápida

Lee .rcg, .rcg.gz y un *_log.tar.gz por partido (formato de RC26) — ULG5/ULG6. Los toques se detectan con
los CONTADORES de patada/atrapada que trae cada jugador en el replay (exactos).
Coordenadas normalizadas: cada equipo siempre ataca hacia +x.

Salidas en ~/rc/teams/rc26/analisis/:
    equipos.csv     una fila por equipo (promedios por partido)
    partidos.csv    una fila por equipo y partido
    reporte.md      ranking, tabla comparativa y brechas contra RoboTech
"""
import argparse
import csv
import glob
import gzip
import io
import math
import os
import re
import sys
import tarfile
from collections import defaultdict
from multiprocessing import Pool, cpu_count

DEST = os.environ.get("RC26_DIR", os.path.expanduser("~/rc/teams/rc26"))
OUT = os.path.join(DEST, "analisis")
GOAL_X, GOAL_HALF = 52.5, 7.01

SHOW_RE = re.compile(r"^\(show (\d+)")
BALL_RE = re.compile(r"\(\(b\) ([-\d.e]+) ([-\d.e]+) ([-\d.e]+) ([-\d.e]+)\)")
PLAYER_RE = re.compile(r"^(l|r) (\d+)\) \d+ (0x[0-9a-fA-F]+|\d+) ([-\d.e]+) ([-\d.e]+)")
COUNT_RE = re.compile(r"\(c (\d+) \d+ \d+ (\d+)")          # kick … catch
TEAM_RE = re.compile(r"^\(team \d+ (\S+) (\S+)")
PM_RE = re.compile(r"^\(playmode \d+ ([a-z_]+)")


def abrir(path):
    """.rcg, .rcg.gz, o un .tar.gz por partido (así vienen los logs de RC26):
    del tar se lee el replay en streaming, sin descomprimirlo a disco."""
    if path.endswith((".tar.gz", ".tgz")):
        t = tarfile.open(path, "r:gz")
        for m in t:
            if m.isfile() and m.name.endswith((".rcg", ".rcg.gz")):
                fo = t.extractfile(m)
                if m.name.endswith(".gz"):
                    fo = gzip.GzipFile(fileobj=fo)
                return io.TextIOWrapper(fo, errors="ignore")
        raise OSError("el tar no trae .rcg")
    if path.endswith(".gz"):
        return gzip.open(path, "rt", errors="ignore")
    return open(path, errors="ignore")


def parse_show(line):
    """-> (t, (bx,by,bvx,bvy), {(side,unum): (x, y, toques, goalie)})"""
    m = SHOW_RE.match(line)
    b = BALL_RE.search(line)
    if not (m and b):
        return None
    jug = {}
    for seg in line.split(" ((")[1:]:
        pm = PLAYER_RE.match(seg)
        if not pm:
            continue
        cm = COUNT_RE.search(seg)
        toques = (int(cm.group(1)) + int(cm.group(2))) if cm else 0
        st = pm.group(3)
        estado = int(st, 16) if st.startswith("0x") else int(st)
        goalie = bool(estado & 0x8) or pm.group(2) == "1"
        jug[(pm.group(1), int(pm.group(2)))] = (float(pm.group(4)), float(pm.group(5)),
                                               toques, goalie)
    return int(m.group(1)), tuple(float(b.group(i)) for i in range(1, 5)), jug


def es_remate(bx, by, vx, vy):
    if (vx * vx + vy * vy) ** 0.5 <= 1.6 or vx <= 0.4 or bx <= 25:
        return False
    px, py, pvx, pvy, k = bx, by, vx, vy, 0
    while px < GOAL_X and k < 40 and (pvx * pvx + pvy * pvy) > 0.01:
        px += pvx; py += pvy; pvx *= 0.94; pvy *= 0.94; k += 1
    return px >= GOAL_X and abs(py) < GOAL_HALF + 4.0


def nuevo():
    return defaultdict(float)


def analizar(path):
    """Un partido -> {nombre_equipo: métricas} o None."""
    try:
        f = abrir(path)
    except OSError:
        return None
    nombres = {}
    pm = "before_kick_off"
    S = {"l": nuevo(), "r": nuevo()}
    prev_toques = {}
    ultimo = None          # (side, unum, frame, x_norm, y_norm)
    posee = None           # side con posesión
    seq_pases = 0          # pases en la posesión actual
    remate_cd = {"l": -100, "r": -100}
    balon_parado = {"l": -1000, "r": -1000}   # frame del último córner/tiro libre a favor
    pase_previo = {"l": None, "r": None}      # origen del último pase (para goles)
    frame = 0
    with f:
        for line in f:
            if line.startswith("(team") and not nombres:
                m = TEAM_RE.match(line)
                if m:
                    nombres = {"l": m.group(1), "r": m.group(2)}
                continue
            if line.startswith("(playmode"):
                m = PM_RE.match(line)
                if not m:
                    continue
                pm = m.group(1)
                for sd in ("l", "r"):
                    if pm in ("corner_kick_" + sd, "free_kick_" + sd, "indirect_free_kick_" + sd):
                        balon_parado[sd] = frame
                        if pm.startswith("corner"):
                            S[sd]["corners"] += 1
                if pm in ("goal_l", "goal_r"):
                    sd = pm[-1]
                    S[sd]["gf"] += 1
                    S["r" if sd == "l" else "l"]["ga"] += 1
                    if frame - balon_parado[sd] < 200:
                        S[sd]["goles_balon_parado"] += 1
                    pp = pase_previo[sd]
                    if pp is not None:
                        ox, oy, dx = pp
                        if ox > 30 and abs(oy) > 14:
                            S[sd]["goles_tras_centro"] += 1
                        elif ox > 30 and dx < 0:
                            S[sd]["goles_tras_pase_atras"] += 1
                continue
            if not line.startswith("(show"):
                continue
            r = parse_show(line)
            if not r:
                continue
            t, (bx, by, bvx, bvy), jug = r
            frame += 1
            # ---- toques (contadores de patada/atrapada)
            for key, (x, y, toq, _) in jug.items():
                p = prev_toques.get(key)
                prev_toques[key] = toq
                if p is None or toq <= p:
                    continue
                sd, un = key
                sg = 1.0 if sd == "l" else -1.0
                xn, yn = x * sg, y * sg
                if ultimo and frame - ultimo[2] < 60:
                    usd, uun, _, ux, uy = ultimo
                    if usd == sd and uun != un:
                        S[sd]["pases"] += 1
                        S[sd]["pase_largo_sum"] += math.hypot(xn - ux, yn - uy)
                        if xn > ux:
                            S[sd]["pases_adelante"] += 1
                        if xn - ux > 10:
                            S[sd]["pases_progresivos"] += 1
                        pase_previo[sd] = (ux, uy, xn - ux)
                        seq_pases += 1
                    elif usd != sd:
                        S[usd]["perdidas"] += 1
                        S[sd]["recuperaciones"] += 1
                        if xn > 0:
                            S[sd]["recup_campo_rival"] += 1
                if posee != sd:
                    if posee is not None:
                        S[posee]["posesiones"] += 1
                        S[posee]["pases_en_posesiones"] += seq_pases
                    seq_pases = 0
                    posee = sd
                ultimo = (sd, un, frame, xn, yn)
            if pm != "play_on":
                continue
            # ---- por frame en juego
            for sd in ("l", "r"):
                sg = 1.0 if sd == "l" else -1.0
                xb, yb = bx * sg, by * sg
                mios = [(x * sg, y * sg) for (s, _), (x, y, _, g) in jug.items() if s == sd and not g]
                if not mios:
                    continue
                if posee == sd:
                    S[sd]["frames_posesion"] += 1
                    if xb > 17:
                        S[sd]["frames_tercio_rival"] += 1
                        S[sd]["carril_" + ("izq" if yb < -12 else "der" if yb > 12 else "centro")] += 1
                    if xb > 36 and abs(yb) < 20:
                        S[sd]["frames_area_rival"] += 1
                elif posee is not None:
                    xs = sorted(p[0] for p in mios)
                    ys = [p[1] for p in mios]
                    S[sd]["frames_defensa"] += 1
                    S[sd]["linea_def_sum"] += xs[0]
                    S[sd]["bloque_largo_sum"] += xs[-1] - xs[0]
                    S[sd]["bloque_ancho_sum"] += max(ys) - min(ys)
                    if xb > 0:        # balón en campo del rival: ¿cuántos presionan?
                        S[sd]["frames_presion_alta"] += 1
                        S[sd]["presionantes_sum"] += sum(
                            1 for (x, y) in mios if math.hypot(x - xb, y - yb) < 5)
                # remates
                if frame - remate_cd[sd] > 20 and ultimo and ultimo[0] == sd and \
                        es_remate(xb, yb, bvx * sg, bvy * sg):
                    remate_cd[sd] = frame
                    S[sd]["remates"] += 1
                    ux, uy = ultimo[3], ultimo[4]
                    S[sd]["remate_dist_sum"] += math.hypot(GOAL_X - ux, uy)
                    if abs(uy) < 10:
                        S[sd]["remates_centrales"] += 1
    if not nombres or frame < 500:
        return None
    for sd in ("l", "r"):
        otro = "r" if sd == "l" else "l"
        S[sd]["partidos"] = 1
        S[sd]["frames_juego"] = S[sd]["frames_posesion"] + S[otro]["frames_posesion"]
    return {nombres["l"]: dict(S["l"]), nombres["r"]: dict(S["r"]),
            "_partido": (os.path.basename(path), nombres["l"], nombres["r"],
                         int(S["l"]["gf"]), int(S["r"]["gf"]))}


def div(a, b, k=1.0):
    return (a / b * k) if b else 0.0


def perfil(S):
    n = S.get("partidos", 0) or 1
    return {
        "partidos": int(S.get("partidos", 0)),
        "GF": div(S.get("gf", 0), n), "GA": div(S.get("ga", 0), n),
        "DG": div(S.get("gf", 0) - S.get("ga", 0), n),
        "posesion_%": div(S.get("frames_posesion", 0), S.get("frames_juego", 0), 100),
        "pases": div(S.get("pases", 0), n),
        "precision_pase_%": div(S.get("pases", 0), S.get("pases", 0) + S.get("perdidas", 0), 100),
        "largo_pase_m": div(S.get("pase_largo_sum", 0), S.get("pases", 0)),
        "pases_adelante_%": div(S.get("pases_adelante", 0), S.get("pases", 0), 100),
        "pases_progresivos": div(S.get("pases_progresivos", 0), n),
        "pases_por_posesion": div(S.get("pases_en_posesiones", 0), S.get("posesiones", 0)),
        "remates": div(S.get("remates", 0), n),
        "dist_remate_m": div(S.get("remate_dist_sum", 0), S.get("remates", 0)),
        "remates_centrales_%": div(S.get("remates_centrales", 0), S.get("remates", 0), 100),
        "conversion_%": div(S.get("gf", 0), S.get("remates", 0), 100),
        "tercio_rival_%": div(S.get("frames_tercio_rival", 0), S.get("frames_posesion", 0), 100),
        "area_rival_%": div(S.get("frames_area_rival", 0), S.get("frames_posesion", 0), 100),
        "carril_izq_%": div(S.get("carril_izq", 0), S.get("frames_tercio_rival", 0), 100),
        "carril_centro_%": div(S.get("carril_centro", 0), S.get("frames_tercio_rival", 0), 100),
        "carril_der_%": div(S.get("carril_der", 0), S.get("frames_tercio_rival", 0), 100),
        "linea_defensiva_x": div(S.get("linea_def_sum", 0), S.get("frames_defensa", 0)),
        "bloque_largo_m": div(S.get("bloque_largo_sum", 0), S.get("frames_defensa", 0)),
        "bloque_ancho_m": div(S.get("bloque_ancho_sum", 0), S.get("frames_defensa", 0)),
        "presionantes": div(S.get("presionantes_sum", 0), S.get("frames_presion_alta", 0)),
        "recup_campo_rival": div(S.get("recup_campo_rival", 0), n),
        "recuperaciones": div(S.get("recuperaciones", 0), n),
        "corners": div(S.get("corners", 0), n),
        "goles_balon_parado_%": div(S.get("goles_balon_parado", 0), S.get("gf", 0), 100),
        "goles_tras_centro_%": div(S.get("goles_tras_centro", 0), S.get("gf", 0), 100),
        "goles_tras_pase_atras_%": div(S.get("goles_tras_pase_atras", 0), S.get("gf", 0), 100),
    }


ETIQUETAS = [  # (columna, texto, mayor es mejor? None = estilo)
    ("DG", "Dif. de goles/partido", True),
    ("posesion_%", "Posesión %", None),
    ("precision_pase_%", "Precisión de pase %", True),
    ("pases_por_posesion", "Pases por posesión", None),
    ("pases_progresivos", "Pases progresivos/partido", True),
    ("remates", "Remates/partido", True),
    ("dist_remate_m", "Distancia media de remate (m)", False),
    ("remates_centrales_%", "Remates centrales %", True),
    ("conversion_%", "Conversión %", True),
    ("tercio_rival_%", "Posesión en tercio rival %", True),
    ("carril_centro_%", "Ataque por el centro %", None),
    ("linea_defensiva_x", "Altura línea defensiva (x)", None),
    ("bloque_largo_m", "Largo del bloque (m)", None),
    ("presionantes", "Jugadores presionando (<5 m)", None),
    ("recup_campo_rival", "Recuperaciones en campo rival", True),
    ("goles_balon_parado_%", "Goles de balón parado %", None),
    ("goles_tras_centro_%", "Goles tras centro %", None),
]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", action="append", default=[])
    ap.add_argument("--nuestros", action="append", default=[],
                    help="carpetas con replays de RoboTech para compararlo")
    ap.add_argument("--max", type=int, default=0, help="máximo de replays (prueba)")
    ap.add_argument("--salida", help="subcarpeta de analisis/ (default: torneo o nombre de --dir)")
    ap.add_argument("--min-partidos", type=int, default=3,
                    help="mínimo de partidos para salir en el reporte")
    a = ap.parse_args()

    global OUT
    dirs = a.dir or [os.path.join(DEST, "logs")]
    # con --dir propio no se pisa el reporte del torneo: analisis/<nombre>/
    if a.salida:
        OUT = os.path.join(OUT, a.salida)
    elif a.dir:
        OUT = os.path.join(OUT, os.path.basename(os.path.normpath(os.path.expanduser(a.dir[0]))))
    archivos = []
    for d in dirs + a.nuestros:
        d = os.path.expanduser(d)
        archivos += glob.glob(os.path.join(d, "**", "*.rcg"), recursive=True)
        archivos += glob.glob(os.path.join(d, "**", "*.rcg.gz"), recursive=True)
        archivos += glob.glob(os.path.join(d, "**", "*_log.tar.gz"), recursive=True)
    archivos = sorted(set(archivos))
    if a.max:
        archivos = archivos[: a.max]
    if not archivos:
        print("✘ No encontré replays (.rcg / .rcg.gz / *_log.tar.gz) en: " + ", ".join(dirs))
        print("  Bájalos con:  bash scripts/rc26/descargar.sh logs")
        return 1
    print("» %d replays, %d procesos…" % (len(archivos), cpu_count()))

    tot = defaultdict(lambda: defaultdict(float))
    filas_partidos = []
    validos = 0
    with Pool(max(1, cpu_count() - 1)) as pool:
        for i, res in enumerate(pool.imap_unordered(analizar, archivos, chunksize=2), 1):
            if i % 25 == 0 or i == len(archivos):
                print("  %d/%d" % (i, len(archivos)), flush=True)
            if not res:
                continue
            validos += 1
            info = res.pop("_partido")
            for eq, S in res.items():
                for k, v in S.items():
                    tot[eq][k] += v
                p = perfil(S)
                filas_partidos.append([info[0], eq] + [round(p[k], 2) for k in p])
    if not validos:
        print("✘ Ningún replay se pudo leer. ¿Formato distinto? Mándale a Claude la salida de:")
        print("  head -c 600 '%s'" % archivos[0])
        return 1

    os.makedirs(OUT, exist_ok=True)
    perf = {eq: perfil(S) for eq, S in tot.items()}
    cols = list(next(iter(perf.values())).keys())
    with open(os.path.join(OUT, "equipos.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["equipo"] + cols)
        for eq in sorted(perf, key=lambda e: -perf[e]["DG"]):
            w.writerow([eq] + [round(perf[eq][c], 2) for c in cols])
    with open(os.path.join(OUT, "partidos.csv"), "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["replay", "equipo"] + cols)
        w.writerows(filas_partidos)

    # ---- reporte
    nuestros = [e for e in perf if e.lower().startswith("robotech")]
    validos_eq = [e for e in perf if perf[e]["partidos"] >= a.min_partidos]
    ranking = sorted(validos_eq, key=lambda e: -perf[e]["DG"])   # incluye a RoboTech (⭐)
    top = [e for e in ranking if e not in nuestros][:4]
    L = ["# Perfil de juego de los equipos (%d replays)\n" % validos,
         "Cada métrica es promedio por partido; coordenadas como si cada equipo atacara hacia +x.\n",
         "## Ranking por diferencia de goles\n",
         "| # | Equipo | PJ | GF | GA | DG | Posesión % | Remates |",
         "|---|---|---|---|---|---|---|---|"]
    for i, e in enumerate(ranking, 1):
        p = perf[e]
        L.append("| %d | %s | %d | %.2f | %.2f | %+.2f | %.0f | %.1f |" % (
            i, ("⭐ " + e) if e in nuestros else e, p["partidos"], p["GF"], p["GA"], p["DG"], p["posesion_%"], p["remates"]))
    comp = top + nuestros
    if comp:
        L += ["\n## Comparación: los 4 mejores" + (" vs RoboTech" if nuestros else "") + "\n",
              "| Métrica | " + " | ".join(comp) + " |",
              "|---|" + "---|" * len(comp)]
        for col, txt, _ in ETIQUETAS:
            L.append("| %s | %s |" % (txt, " | ".join("%.1f" % perf[e][col] for e in comp)))
    if nuestros and top:
        rt = perf[nuestros[0]]
        L += ["\n## Mayores brechas: promedio de los 4 mejores vs RoboTech\n",
              "| Métrica | Top 4 | RoboTech | Diferencia |", "|---|---|---|---|"]
        brechas = []
        for col, txt, mejor in ETIQUETAS:
            m = sum(perf[e][col] for e in top) / len(top)
            ref = abs(m) if abs(m) > 1e-6 else 1.0
            brechas.append((abs(m - rt[col]) / ref, txt, m, rt[col]))
        for _, txt, m, v in sorted(brechas, reverse=True)[:10]:
            L.append("| %s | %.1f | %.1f | %+.1f |" % (txt, m, v, v - m))
    with open(os.path.join(OUT, "reporte.md"), "w") as fh:
        fh.write("\n".join(L) + "\n")
    print("\n".join(L[:12 + min(len(ranking), 12)]))
    print("\n✔ Reporte completo: %s" % os.path.join(OUT, "reporte.md"))
    print("  Tablas: equipos.csv y partidos.csv en %s" % OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
