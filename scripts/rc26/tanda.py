#!/usr/bin/env python3
"""
tanda.py — juega N partidos de RoboTech contra un equipo (de RC26 o HELIOS-base)
y mide a RoboTech con las MISMAS métricas del análisis del torneo.

    # 1) sin el parche (revertido y compilado):
    python3 scripts/rc26/tanda.py --rival helios2026 --partidos 6 --etiqueta sin_P12
    # 2) con el parche (aplicado y compilado):
    python3 scripts/rc26/tanda.py --rival helios2026 --partidos 6 --etiqueta con_P12
    # 3) comparar:
    python3 scripts/rc26/tanda.py --comparar sin_P12 con_P12

    --rival TEXTO        parte del nombre (helios2026, yushan, robocin…) o "helios-base"
    --alineacion NOMBRE  oficial | bandas | msn | contraataque   (default: oficial)
    --tiempo-real        para equipos que no soportan modo rápido (synch)
    --sin-bloque         apaga P13 en NUESTROS jugadores (ROBOTECH_BLOQUE=0), sin recompilar
    --dist M             distancia balón-línea de P13 (ROBOTECH_BLOQUE_DIST, 6-25)

  Comparar P13 con el MISMO binario (P13 aplicado y compilado):
    python3 scripts/rc26/tanda.py --rival helios2026 --partidos 10 --etiqueta p13_off --sin-bloque
    python3 scripts/rc26/tanda.py --rival helios2026 --partidos 10 --etiqueta p13_on
    python3 scripts/rc26/tanda.py --comparar p13_off p13_on
    --listar             muestra los rivales disponibles

Replays en ~/rc/logs/tandas/<etiqueta>/  (cada tanda en su carpeta).
"""
import argparse
import datetime
import glob
import os
import re
import shutil
import signal
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, HERE)
from analizar_equipos import analizar, perfil  # noqa: E402

OURBIN = os.path.join(REPO, "build", "bin")
ALIN_DIR = os.path.join(REPO, "src", "formations-alineaciones")
DEST = os.environ.get("RC26_DIR", os.path.expanduser("~/rc/teams/rc26"))
CONF = os.path.join(DEST, "rivales_rc26.conf")
TANDAS = os.path.expanduser(os.environ.get("TANDAS_DIR", "~/rc/logs/tandas"))
HELIOS_BASE = os.path.expanduser("~/rc/teams/base_teams/helios-base-support-v18/src")
SS2D_CMD = ("for n in $(seq 1 12); do bash ./start 127.0.0.1 . $n & "
            "if [ $n = 1 ]; then sleep 2; else sleep 0.3; fi; done; wait")
CONT = "rc_tanda_rival"

METRICAS = [  # (columna de perfil, texto, mejor si sube: True/False/None)
    ("GF", "Goles a favor", True), ("GA", "Goles en contra", False),
    ("DG", "Diferencia de goles", True), ("posesion_%", "Posesión %", None),
    ("precision_pase_%", "Precisión de pase %", True),
    ("pases_por_posesion", "Pases por posesión", True),
    ("remates", "Remates", True), ("remates_centrales_%", "Remates centrales %", True),
    ("carril_centro_%", "Ataque por el centro %", None),
    ("tercio_rival_%", "Posesión en tercio rival %", True),
    ("linea_defensiva_x", "Altura línea defensiva (x)", None),
    ("bloque_largo_m", "Largo del bloque (m)", None),
    ("recup_campo_rival", "Recuperaciones en campo rival", None),
]


def rivales():
    out = []
    if os.path.isdir(HELIOS_BASE):
        out.append(("HELIOS-base", "native", HELIOS_BASE, "./start.sh", "hp", ""))
    if os.path.isfile(CONF):
        for ln in open(CONF):
            if ln.strip() and not ln.startswith("#"):
                p = ln.rstrip("\n").split("|")
                p += [""] * (6 - len(p))
                out.append(tuple(p[:6]))
    return out


def docker_cmd():
    if subprocess.run(["docker", "info"], capture_output=True).returncode == 0:
        return ["docker"]
    return ["sudo", "docker"]


class Tanda:
    def __init__(self, srv, rival, half, synch, outdir, alin, env_nuestro=None):
        self.srv, self.rival, self.half, self.synch = srv, rival, half, synch
        self.outdir, self.alin = outdir, alin
        self.env_nuestro = env_nuestro or {}
        self.grupos, self.server, self.dock = [], None, None

    def _sesion(self, cwd, cmd, env=None, log=None):
        e = dict(os.environ)
        e.update(env or {})
        out = open(log, "w") if log else subprocess.DEVNULL
        p = subprocess.Popen(["bash", "-c", cmd], cwd=cwd, stdout=out,
                             stderr=subprocess.STDOUT if log else subprocess.DEVNULL,
                             start_new_session=True, env=e)
        self.grupos.append(p.pid)

    def lanzar_nuestro(self):
        args = "-h localhost -p 6000 -t RoboTech"
        if self.alin != "oficial":
            args += " -f '%s'" % os.path.join(ALIN_DIR, self.alin)
        self._sesion(OURBIN, "./start.sh " + args, env=self.env_nuestro,
                     log=os.path.join(self.outdir, "robotech.log"))

    def lanzar_rival(self):
        nombre, rt, d, launch, estilo, img = self.rival
        if estilo == "ss2d":
            cmd = SS2D_CMD
        elif estilo == "hp":
            cmd = "bash %s -h localhost -p 6000" % launch
        else:
            cmd = "bash %s" % launch
        if rt == "docker":
            self.dock = self.dock or docker_cmd()
            subprocess.run(self.dock + ["rm", "-f", CONT], capture_output=True)
            subprocess.run(self.dock + ["run", "-d", "--rm", "--name", CONT, "--network", "host",
                                        "-v", d + ":/team", "-w", "/team", img or "ubuntu:22.04",
                                        "bash", "-c", cmd + "; sleep 1200"],
                           capture_output=True)
        else:
            self._sesion(d, cmd)

    def limpiar(self):
        for g in self.grupos:
            try:
                os.killpg(g, signal.SIGTERM)
            except (ProcessLookupError, PermissionError):
                pass
        self.grupos = []
        if self.dock:
            subprocess.run(self.dock + ["rm", "-f", CONT], capture_output=True)
        if self.server and self.server.poll() is None:
            self.server.kill()
        self.server = None
        time.sleep(1)

    def jugar(self, tag, robotech_izq):
        os.makedirs(self.outdir, exist_ok=True)
        log = open(os.path.join(self.outdir, tag + ".out"), "w")
        self.server = subprocess.Popen(
            [self.srv, "server::auto_mode=true",
             "server::synch_mode=%s" % ("true" if self.synch else "false"),
             "server::half_time=%d" % self.half, "server::nr_normal_halfs=2",
             "server::nr_extra_halfs=0", "server::penalty_shoot_outs=false",
             "server::game_logging=true", "server::text_logging=false",
             "server::game_log_dir='%s'" % self.outdir, "server::game_log_fixed=true",
             "server::game_log_fixed_name='%s'" % tag, "server::game_log_compression=0"],
            stdout=log, stderr=subprocess.STDOUT)
        time.sleep(2)
        orden = [self.lanzar_nuestro, self.lanzar_rival]
        if not robotech_izq:
            orden.reverse()
        for f in orden:
            f()
            time.sleep(3)          # los SS2DTR tardan ~5 s en conectar a los 12
        try:
            self.server.wait(timeout=self.half * 2 * (1 if self.synch else 0.12) + 900)
        except subprocess.TimeoutExpired:
            pass
        self.limpiar()
        log.close()
        rcg = os.path.join(self.outdir, tag + ".rcg")
        return analizar(rcg) if os.path.isfile(rcg) else None


def acumular(resultados):
    tot = {}
    for r in resultados:
        for eq, S in r.items():
            if eq.startswith("_") or not eq.lower().startswith("robotech"):
                continue
            for k, v in S.items():
                tot[k] = tot.get(k, 0) + v
    return perfil(tot) if tot else None


def perfil_de_carpeta(d):
    res = []
    for f in sorted(glob.glob(os.path.join(d, "*.rcg"))):
        r = analizar(f)
        if r:
            res.append(r)
    return acumular(res), len(res)


def comparar(a, b):
    pa, na = perfil_de_carpeta(os.path.join(TANDAS, a))
    pb, nb = perfil_de_carpeta(os.path.join(TANDAS, b))
    if not pa or not pb:
        print("✘ Falta alguna tanda (o no tiene partidos válidos): %s=%d, %s=%d" % (a, na, b, nb))
        return 1
    print("RoboTech — %s (%d partidos) vs %s (%d partidos)\n" % (a, na, b, nb))
    print("%-32s %10s %10s %10s" % ("Métrica", a[:10], b[:10], "cambio"))
    for col, txt, mejor in METRICAS:
        d = pb[col] - pa[col]
        marca = ""
        if mejor is not None and abs(d) > 1e-9:
            marca = "  ✔" if (d > 0) == mejor else "  ✘"
        print("%-32s %10.2f %10.2f %+10.2f%s" % (txt, pa[col], pb[col], d, marca))
    print("\nCon pocos partidos hay mucho ruido: fíjate sobre todo en GA/DG y en las métricas"
          " que el parche debía mover (P12: bloque y línea).")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rival")
    ap.add_argument("--partidos", type=int, default=6)
    ap.add_argument("--etiqueta")
    ap.add_argument("--alineacion", default="oficial",
                    choices=["oficial", "bandas", "msn", "contraataque"])
    ap.add_argument("--half", type=int, default=300)
    ap.add_argument("--tiempo-real", action="store_true")
    ap.add_argument("--sin-bloque", action="store_true")
    ap.add_argument("--dist", type=float)
    ap.add_argument("--listar", action="store_true")
    ap.add_argument("--comparar", nargs=2, metavar=("TANDA_A", "TANDA_B"))
    a = ap.parse_args()

    if a.comparar:
        return comparar(*a.comparar)
    todos = rivales()
    if a.listar or not a.rival:
        print("Rivales disponibles:")
        for r in todos:
            print("  %-26s %s, %s" % (r[0], r[1], r[4]))
        if not a.rival:
            print("\nUsa --rival TEXTO (parte del nombre).")
        return 0

    cand = [r for r in todos if a.rival.lower() in r[0].lower()]
    if not cand:
        print("✘ Ningún rival coincide con '%s'. Usa --listar." % a.rival); return 1
    if len(cand) > 1:
        exacto = [r for r in cand if r[0].lower() == a.rival.lower()]
        if len(exacto) == 1:
            cand = exacto
        else:
            print("Varios rivales coinciden; sé más específico:")
            for r in cand:
                print("  " + r[0])
            return 1
    rival = cand[0]
    srv = os.environ.get("RCSS_SERVER") or shutil.which("rcssserver")
    if not srv:
        print("✘ No encuentro rcssserver"); return 1
    if not os.access(os.path.join(OURBIN, "start.sh"), os.X_OK):
        print("✘ Falta build/bin/start.sh: compila primero"); return 1
    if a.alineacion != "oficial" and not os.path.isdir(os.path.join(ALIN_DIR, a.alineacion)):
        print("✘ Falta la alineación: python3 scripts/generar_alineaciones.py"); return 1
    if subprocess.run(["pgrep", "-x", "rcssserver"], capture_output=True).returncode == 0:
        print("✘ Hay un rcssserver corriendo (jugar.sh → j)."); return 1

    etiqueta = a.etiqueta or datetime.datetime.now().strftime("tanda_%Y%m%d_%H%M")
    outdir = os.path.join(TANDAS, etiqueta)
    env = {}
    if a.sin_bloque:
        env["ROBOTECH_BLOQUE"] = "0"
    if a.dist:
        env["ROBOTECH_BLOQUE_DIST"] = "%g" % a.dist
    t = Tanda(srv, rival, a.half, not a.tiempo_real, outdir, a.alineacion, env)

    def salir(*_):
        print("\n» Detenido. Limpiando…"); t.limpiar(); sys.exit(130)
    signal.signal(signal.SIGINT, salir)
    signal.signal(signal.SIGTERM, salir)

    print("════ Tanda '%s': RoboTech (%s) vs %s — %d partidos ════" % (
        etiqueta, a.alineacion, rival[0], a.partidos))
    if env:
        print("  entorno de RoboTech: " + " ".join("%s=%s" % kv for kv in env.items()))
    res, fallos = [], 0
    previos = len(glob.glob(os.path.join(outdir, "*.rcg")))
    for i in range(previos + 1, previos + a.partidos + 1):
        izq = (i % 2 == 1)
        r = t.jugar("m%02d_%s" % (i, re.sub(r"\W", "", rival[0])), izq)
        if not r:
            fallos += 1
            print("  partido %d: ✘ sin replay válido" % i)
            if fallos >= 3 and not res:
                print("✘ 3 fallos seguidos. Si el rival es de Docker, revisa que Docker funcione;"
                      " si no, prueba --tiempo-real.")
                return 2
            continue
        nos = [e for e in r if e.lower().startswith("robotech")]
        otro = [e for e in r if not e.startswith("_") and e not in nos]
        if nos and otro:
            print("  partido %d (%s): RoboTech %d - %d %s" % (
                i, "izq" if izq else "der", r[nos[0]].get("gf", 0), r[otro[0]].get("gf", 0),
                otro[0]))
        res.append(r)
    p, n = perfil_de_carpeta(outdir)
    if p:
        print("\nRoboTech en la tanda '%s' (%d partidos en la carpeta):" % (etiqueta, n))
        for col, txt, _ in METRICAS:
            print("  %-32s %8.2f" % (txt, p[col]))
    try:
        estado = sorted(set(l.strip() for l in open(os.path.join(outdir, "robotech.log"))
                            if "P13 bloque" in l))
        if estado:
            print("\n" + "; ".join(estado))
        else:
            print("\n(el binario no trae P13: no se imprimió su estado)")
    except OSError:
        pass
    print("\nReplays: " + outdir)
    print("Para comparar con otra tanda:  python3 scripts/rc26/tanda.py --comparar OTRA %s" % etiqueta)
    return 0


if __name__ == "__main__":
    sys.exit(main())
