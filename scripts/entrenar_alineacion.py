#!/usr/bin/env python3
"""
entrenar_alineacion.py — "entrena" el Tridente MSN por prueba y error.

Cada ronda genera variantes de las perillas del MSN (ver MSN_DEFAULT en
generar_alineaciones.py), juega partidos en modo rápido contra HELIOS-base,
lee los replays (.rcg) y se queda con la mejor. El rango de búsqueda se
cierra en cada ronda alrededor de la mejor variante.

Puntuación de cada partido:  diferencia de goles + 0.1 × (remates a favor − en contra)

Al final hay una VALIDACIÓN: la mejor variante y la versión actual juegan
partidos extra. Solo si la entrenada gana se adopta (se guarda en
src/formations-alineaciones/msn.params.json y se regenera la alineación).
Con pocos partidos el resultado es ruidoso: la validación evita adoptar una
"mejora" que fue suerte.

Rival (--contra):
    helios        HELIOS-base (por defecto)
    oficial       RoboTech consigo mismo con la Alineación Oficial
    bandas | msn | contraataque   RoboTech con esa alineación

Uso:
    python3 scripts/entrenar_alineacion.py            # completo (~1-2 h)
    python3 scripts/entrenar_alineacion.py --contra oficial   # MSN vs la oficial
    python3 scripts/entrenar_alineacion.py --rapido   # medio tiempo corto (~30-45 min)
    python3 scripts/entrenar_alineacion.py --restablecer   # vuelve a fábrica

Ctrl+C detiene todo y limpia procesos. Resultados en ~/rc/logs/entrenamiento/
"""
import argparse
import csv
import datetime
import json
import math
import os
import random
import re
import shutil
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import generar_alineaciones as gen  # noqa: E402

OURBIN = os.path.join(REPO, "build", "bin")
OURNAME = "RoboTech"
RIVAL_ROBOTECH = "RoboTech_B"   # nombre del rival cuando entrenamos contra nosotros
PARAMS_FILE = os.path.join(gen.OUT, "msn.params.json")

# Perillas que se entrenan (las demás quedan como estén) y su rango permitido
KNOBS = {
    "messi_in":      (4.0, 16.0),
    "messi_drop":    (0.0, 6.0),
    "suarez_push":   (0.0, 8.0),
    "neymar_width":  (16.0, 30.0),
    "alves_push":    (4.0, 16.0),
    "rakitic_cover": (0.0, 8.0),
    "busquets_drop": (-1.0, 4.0),
}
RADIO_POR_RONDA = [0.45, 0.28, 0.16]   # fracción del rango que se explora

# --------------------------------------------------------------------------
# Lectura de replays (.rcg ULG) — goles y remates de ambos lados
# --------------------------------------------------------------------------
TEAM_RE = re.compile(r"^\(team \d+ (\S+) (\S+)")
SHOW_RE = re.compile(r"^\(show (\d+)")
PM_RE = re.compile(r"^\(playmode \d+ ([a-z_]+)")
BALL_RE = re.compile(r"\(\(b\) ([-\d.]+) ([-\d.]+) ([-\d.]+) ([-\d.]+)")
GOAL_X, GOAL_HALF = 52.5, 7.01


def _es_remate(bx, by, vx, vy):
    """¿Balón rápido hacia la portería rival (+x) que entraría o rozaría?"""
    if (vx * vx + vy * vy) ** 0.5 <= 1.6 or vx <= 0.4 or bx <= 25:
        return False
    px, py, pvx, pvy, steps = bx, by, vx, vy, 0
    while px < GOAL_X and steps < 40 and (pvx * pvx + pvy * pvy) > 0.01:
        px += pvx; py += pvy; pvx *= 0.94; pvy *= 0.94; steps += 1
    return px >= GOAL_X and abs(py) < GOAL_HALF + 4.0


def analizar_rcg(path):
    """-> dict(gf, ga, rf, ra) o None si el replay no sirve."""
    side = None
    gf = ga = rf = ra = 0
    play_on = False
    last_f = last_a = -100
    with open(path, errors="ignore") as f:
        for line in f:
            if side is None:
                m = TEAM_RE.match(line)
                if m:
                    # nombre EXACTO: en el auto-entrenamiento el rival
                    # se llama RoboTech_B, que también empieza con RoboTech
                    side = "r" if m.group(2) == OURNAME else "l"
                continue
            if line.startswith("(playmode"):
                m = PM_RE.match(line)
                if m:
                    pm = m.group(1)
                    play_on = (pm == "play_on")
                    if pm == "goal_" + side:
                        gf += 1
                    elif pm in ("goal_l", "goal_r"):
                        ga += 1
                continue
            if not (play_on and line.startswith("(show")):
                continue
            sm = SHOW_RE.match(line); bm = BALL_RE.search(line)
            if not (sm and bm):
                continue
            t = int(sm.group(1))
            sgn = 1.0 if side == "l" else -1.0
            bx, by, vx, vy = (float(bm.group(i)) * sgn for i in range(1, 5))
            if t - last_f > 20 and _es_remate(bx, by, vx, vy):
                rf += 1; last_f = t
            if t - last_a > 20 and _es_remate(-bx, -by, -vx, -vy):
                ra += 1; last_a = t
    if side is None:
        return None
    return {"gf": gf, "ga": ga, "rf": rf, "ra": ra}


def puntuar(r):
    return (r["gf"] - r["ga"]) + 0.1 * (r["rf"] - r["ra"])


# --------------------------------------------------------------------------
# Partidos
# --------------------------------------------------------------------------
class Partidos:
    def __init__(self, srv, rival, half, outdir):
        """rival = (cwd, args) del comando que lanza al equipo contrario."""
        self.srv, self.rival, self.half, self.outdir = srv, rival, half, outdir
        self.grupos = []
        self.server = None
        self.duraciones = []

    def _lanzar(self, cwd, args):
        p = subprocess.Popen(args, cwd=cwd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        self.grupos.append(p.pid)
        p.wait(timeout=30)

    def limpiar(self):
        for pg in self.grupos:
            try:
                os.killpg(pg, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        self.grupos = []
        if self.server and self.server.poll() is None:
            self.server.kill()
        self.server = None
        time.sleep(1)

    def jugar(self, form_dir, tag, robotech_izq):
        os.makedirs(self.outdir, exist_ok=True)
        log = open(os.path.join(self.outdir, tag + ".out"), "w")
        t0 = time.time()
        self.server = subprocess.Popen(
            [self.srv, "server::auto_mode=true", "server::synch_mode=true",
             "server::half_time=%d" % self.half, "server::nr_normal_halfs=2",
             "server::nr_extra_halfs=0", "server::penalty_shoot_outs=false",
             "server::game_logging=true", "server::text_logging=false",
             "server::game_log_dir='%s'" % self.outdir,
             "server::game_log_fixed=true",
             "server::game_log_fixed_name='%s'" % tag,
             "server::game_log_compression=0"],
            stdout=log, stderr=subprocess.STDOUT)
        time.sleep(2)
        nuestro = (OURBIN, ["./start.sh", "-h", "localhost", "-p", "6000",
                            "-t", OURNAME, "-f", form_dir])
        rival = self.rival
        orden = [nuestro, rival] if robotech_izq else [rival, nuestro]
        for cwd, args in orden:
            self._lanzar(cwd, args)
            time.sleep(1)
        try:
            self.server.wait(timeout=max(600, self.half * 6))
        except subprocess.TimeoutExpired:
            pass
        self.limpiar()
        log.close()
        self.duraciones.append(time.time() - t0)
        rcg = os.path.join(self.outdir, tag + ".rcg")
        return analizar_rcg(rcg) if os.path.isfile(rcg) else None

    def eta(self, restantes):
        if not self.duraciones:
            return "?"
        s = restantes * (sum(self.duraciones) / len(self.duraciones))
        return str(datetime.timedelta(seconds=int(s)))


# --------------------------------------------------------------------------
# Búsqueda
# --------------------------------------------------------------------------
def variar(centro, radio, rng):
    v = dict(centro)
    for k, (lo, hi) in KNOBS.items():
        span = (hi - lo) * radio
        v[k] = round(min(hi, max(lo, centro[k] + rng.uniform(-span, span))), 2)
    return v


def describir(P):
    return " ".join("%s=%.1f" % (k, P[k]) for k in KNOBS)


class Candidato:
    def __init__(self, nombre, params):
        self.nombre, self.params, self.res = nombre, params, []

    def media(self):
        return sum(puntuar(r) for r in self.res) / len(self.res) if self.res else -1e9

    def resumen(self):
        n = max(1, len(self.res))
        return ("%-10s n=%-3d puntos=%+.2f  GF=%.2f GA=%.2f remates=%.1f/%.1f" % (
            self.nombre, len(self.res), self.media(),
            sum(r["gf"] for r in self.res) / n, sum(r["ga"] for r in self.res) / n,
            sum(r["rf"] for r in self.res) / n, sum(r["ra"] for r in self.res) / n))


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rapido", action="store_true",
                    help="partidos de medio tiempo 150 y menos variantes")
    ap.add_argument("--rondas", type=int, default=3)
    ap.add_argument("--variantes", type=int, default=None)
    ap.add_argument("--partidos", type=int, default=None)
    ap.add_argument("--validacion", type=int, default=10)
    ap.add_argument("--contra", default="helios",
                    choices=["helios", "oficial", "bandas", "msn", "contraataque"],
                    help="rival: HELIOS-base o RoboTech con una de sus alineaciones")
    ap.add_argument("--rival-dir", default=os.path.expanduser(
        "~/rc/teams/base_teams/helios-base-support-v18/src"),
                    help="carpeta de HELIOS-base (solo con --contra helios)")
    ap.add_argument("--semilla", type=int, default=None)
    ap.add_argument("--restablecer", action="store_true",
                    help="borra las perillas entrenadas y vuelve a fábrica")
    a = ap.parse_args()

    if a.restablecer:
        if os.path.isfile(PARAMS_FILE):
            shutil.copy2(PARAMS_FILE, PARAMS_FILE + ".bak")
            os.remove(PARAMS_FILE)
        gen.build_alineacion("msn", os.path.join(gen.OUT, "msn"))
        print("✔ Tridente MSN restablecido a fábrica (respaldo en msn.params.json.bak)")
        return 0

    half = 150 if a.rapido else 300
    variantes = a.variantes or (6 if a.rapido else 8)
    partidos = a.partidos or (3 if a.rapido else 4)
    rondas = max(1, min(a.rondas, len(RADIO_POR_RONDA)))

    srv = os.environ.get("RCSS_SERVER") or shutil.which("rcssserver")
    if not srv:
        print("✘ No encuentro rcssserver"); return 1
    if not os.access(os.path.join(OURBIN, "start.sh"), os.X_OK):
        print("✘ Falta build/bin/start.sh: compila primero"); return 1
    base_args = ["./start.sh", "-h", "localhost", "-p", "6000"]
    if a.contra == "helios":
        if not os.access(os.path.join(a.rival_dir, "sample_player"), os.X_OK):
            print("✘ El rival no está compilado en", a.rival_dir); return 1
        rival = (a.rival_dir, base_args)
        rival_txt = "HELIOS-base"
    else:
        rival_args = base_args + ["-t", RIVAL_ROBOTECH]
        if a.contra != "oficial":
            rdir = os.path.join(gen.OUT, a.contra)
            if not os.path.isdir(rdir):
                gen.build_alineacion(a.contra, rdir)
            rival_args += ["-f", rdir]
        rival = (OURBIN, rival_args)
        rival_txt = "RoboTech_B con %s" % {
            "oficial": "la Alineación Oficial", "bandas": "la Alineación de Bandas",
            "msn": "el Tridente MSN actual (espejo)",
            "contraataque": "la Alineación de Contraataque"}[a.contra]
    if subprocess.run(["pgrep", "-x", "rcssserver"],
                      stdout=subprocess.DEVNULL).returncode == 0:
        print("✘ Hay un rcssserver corriendo. Apágalo (jugar.sh → j) y vuelve a intentar.")
        return 1

    stamp = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    root = os.path.expanduser("~/rc/logs/entrenamiento/msn_vs_%s_%s" % (a.contra, stamp))
    os.makedirs(root, exist_ok=True)
    rng = random.Random(a.semilla)
    pj = Partidos(srv, rival, half, os.path.join(root, "replays"))

    def salir(*_):
        print("\n» Detenido. Limpiando procesos…")
        pj.limpiar()
        sys.exit(130)
    signal.signal(signal.SIGINT, salir)
    signal.signal(signal.SIGTERM, salir)

    actual = gen.msn_params()
    base = Candidato("actual", dict(actual))
    total = rondas * (variantes + 1) * partidos + 2 * a.validacion
    hechos = 0

    csv_path = os.path.join(root, "resultados.csv")
    fcsv = open(csv_path, "w", newline="")
    wcsv = csv.writer(fcsv)
    wcsv.writerow(["fase", "candidato", "partido", "lado", "gf", "ga",
                   "remates_f", "remates_c", "puntos", "params"])

    fallos_seguidos = [0]

    def evaluar(c, n, fase):
        nonlocal hechos
        d = os.path.join(root, "variantes", c.nombre)
        if not os.path.isdir(d):
            gen.build_alineacion("msn", d, c.params)
        objetivo = len(c.res) + n
        intentos = 0
        while len(c.res) < objetivo and intentos < n * 2:
            intentos += 1
            izq = (len(c.res) % 2 == 0)
            tag = "%s_%s_m%d" % (fase, c.nombre, len(c.res) + 1)
            r = pj.jugar(d, tag, izq)
            hechos += 1
            if r is None:
                fallos_seguidos[0] += 1
                print("   ! partido inválido (%s): se repite" % tag)
                if fallos_seguidos[0] >= 3:
                    print("\n✘ 3 partidos seguidos sin replay válido. Revisa el log del "
                          "servidor:\n  " + os.path.join(pj.outdir, tag + ".out"))
                    pj.limpiar()
                    sys.exit(2)
                continue
            fallos_seguidos[0] = 0
            c.res.append(r)
            wcsv.writerow([fase, c.nombre, len(c.res), "izq" if izq else "der",
                           r["gf"], r["ga"], r["rf"], r["ra"],
                           round(puntuar(r), 2), json.dumps(c.params)])
            fcsv.flush()
            print("   %s %d/%d  %d-%d  remates %d-%d   [faltan ~%s]" % (
                c.nombre, len(c.res), objetivo,
                r["gf"], r["ga"], r["rf"], r["ra"], pj.eta(total - hechos)))

    print("════ Entrenamiento Tridente MSN vs %s ════" % rival_txt)
    print("Modo: %s  | %d rondas × %d variantes × %d partidos + validación %d×2" % (
        "rápido (medio tiempo 150)" if a.rapido else "completo",
        rondas, variantes, partidos, a.validacion))
    print("Total ≈ %d partidos. Resultados en %s" % (total, root))
    print("Ctrl+C para detener.\n")

    centro = Candidato("r0_centro", dict(actual))
    todos = []
    for rd in range(rondas):
        radio = RADIO_POR_RONDA[rd]
        cands = [centro] + [Candidato("r%d_v%d" % (rd + 1, i + 1),
                                      variar(centro.params, radio, rng))
                            for i in range(variantes)]
        print("── Ronda %d/%d (radio %.0f%% del rango) ──" % (rd + 1, rondas, radio * 100))
        for c in cands:
            print(" » %s: %s" % (c.nombre, describir(c.params)))
            evaluar(c, partidos, "r%d" % (rd + 1))
        todos.extend(c for c in cands if c not in todos)
        cands.sort(key=lambda c: c.media(), reverse=True)
        print("   Ranking ronda %d:" % (rd + 1))
        for c in cands[:3]:
            print("     " + c.resumen())
        centro = cands[0]

    mejor = max(todos, key=lambda c: c.media())
    print("\n── Validación: mejor (%s) vs actual, %d partidos cada uno ──" % (
        mejor.nombre, a.validacion))
    val_mejor = Candidato("val_mejor", mejor.params)
    evaluar(val_mejor, a.validacion, "val")
    evaluar(base, a.validacion, "val")
    fcsv.close()

    adoptar = (val_mejor.media() > base.media()
               and mejor.params != actual)
    lineas = [
        "Entrenamiento Tridente MSN vs %s — %s" % (rival_txt, stamp),
        "Rival: " + rival_txt,
        "",
        "Validación:",
        "  " + val_mejor.resumen(),
        "  " + base.resumen(),
        "",
        "Perillas de la mejor: " + describir(mejor.params),
        "Perillas actuales:    " + describir(actual),
        "",
    ]
    if adoptar:
        os.makedirs(gen.OUT, exist_ok=True)
        if os.path.isfile(PARAMS_FILE):
            shutil.copy2(PARAMS_FILE, PARAMS_FILE + ".bak")
        with open(PARAMS_FILE, "w", encoding="utf-8") as fh:
            json.dump({k: mejor.params[k] for k in KNOBS}, fh, indent=2)
        gen.build_alineacion("msn", os.path.join(gen.OUT, "msn"))
        lineas.append("✔ ADOPTADA: el Tridente MSN ahora usa estas perillas.")
        lineas.append("  Para volver atrás: python3 scripts/entrenar_alineacion.py --restablecer")
    else:
        lineas.append("= NO adoptada: en la validación no superó a la versión actual.")
        lineas.append("  El Tridente MSN se queda como estaba.")
    texto = "\n".join(lineas)
    with open(os.path.join(root, "resumen.txt"), "w", encoding="utf-8") as fh:
        fh.write(texto + "\n")
    print("\n" + texto)
    print("\nDetalle partido por partido: " + csv_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
