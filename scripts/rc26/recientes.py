#!/usr/bin/env python3
"""
recientes.py — deja en jugar.sh solo la versión MÁS RECIENTE de cada equipo.

    python3 scripts/rc26/recientes.py              # la más reciente que FUNCIONA
    python3 scripts/rc26/recientes.py --solo-rc26  # solo equipos de RoboCup 2026
    python3 scripts/rc26/recientes.py --deshacer   # vuelve a la lista completa

"Familia" = el equipo sin año ni fase: HELIOS2019_R4, HELIOS2021_D3 y
helios2025_RC26 son la familia "helios". Prioridad: RC26 (2026) > año más
alto > fase más tardía (D4 > D3, R4 > R3).

Lee rivales_rc26.conf (solo equipos que arrancaron) y los inventarios CSV para
avisar qué equipos tienen versión 2026 que todavía no arranca (Docker).
La lista completa queda respaldada en rivales_rc26.todos.conf.
"""
import argparse
import csv
import os
import re
import shutil
import sys

DEST = os.environ.get("RC26_DIR", os.path.expanduser("~/rc/teams/rc26"))
CONF = os.path.join(DEST, "rivales_rc26.conf")
TODOS = os.path.join(DEST, "rivales_rc26.todos.conf")


def familia(nombre):
    n = nombre.lower()
    n = re.sub(r"_rc26$", "", n)
    n = re.sub(r"_(d|r)\d+$", "", n)          # fase del torneo
    n = re.sub(r"_?(19|20)\d\d", "", n)        # año
    n = re.sub(r"(ss2d|bin|team|2d)$", "", n)
    n = re.sub(r"[^a-z]", "", n)
    return n or nombre.lower()


def antiguedad(nombre):
    """(año, fase) para ordenar: más alto = más reciente."""
    n = nombre.lower()
    if n.endswith("_rc26"):
        return (2026, 9)
    y = re.search(r"(19|20)(\d\d)", n)
    anio = int(y.group(0)) if y else 0
    f = re.search(r"_(?:d|r)(\d+)$", n)
    return (anio, int(f.group(1)) if f else 0)


def leer_conf(path):
    filas = []
    for ln in open(path):
        if ln.strip() and not ln.startswith("#"):
            filas.append(ln.rstrip("\n"))
    return filas


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--solo-rc26", action="store_true")
    ap.add_argument("--deshacer", action="store_true")
    a = ap.parse_args()

    if a.deshacer:
        if not os.path.isfile(TODOS):
            print("No hay respaldo de la lista completa."); return 1
        shutil.copy2(TODOS, CONF)
        print("✔ Lista completa restaurada (%d rivales)." % len(leer_conf(CONF)))
        return 0

    if not os.path.isfile(CONF):
        print("✘ No existe %s. Corre primero inventario.py --probar" % CONF); return 1
    # respaldo = unión de todo lo que alguna vez arrancó (incluye lo que el
    # inventario haya agregado después, p. ej. con --solo-docker)
    union = {}
    for f in (leer_conf(TODOS) if os.path.isfile(TODOS) else []) + leer_conf(CONF):
        union[f.split("|")[0]] = f
    filas = list(union.values())
    with open(TODOS, "w") as fh:
        fh.write("# Todos los rivales que arrancaron (respaldo de recientes.py)\n")
        for f in filas:
            fh.write(f + "\n")

    mejores = {}
    for f in filas:
        nom = f.split("|")[0]
        fam = familia(nom)
        if fam not in mejores or antiguedad(nom) > antiguedad(mejores[fam].split("|")[0]):
            mejores[fam] = f
    elegidos = sorted(mejores.values(), key=lambda f: familia(f.split("|")[0]))
    if a.solo_rc26:
        elegidos = [f for f in elegidos if f.split("|")[0].lower().endswith("_rc26")]

    # equipos 2026 que existen pero aún no arrancan
    sin_arrancar = []
    for csvf in ("inventario.csv", "inventario_docker.csv"):
        p = os.path.join(DEST, csvf)
        if os.path.isfile(p):
            for r in csv.DictReader(open(p)):
                if r["equipo"].lower().endswith("_rc26") and \
                        not any(f.split("|")[0] == r["equipo"] for f in elegidos):
                    sin_arrancar.append("%s (%s, %s jugadores)" % (
                        r["equipo"], r["modo"], r["jugadores_conectados"] or "?"))

    with open(CONF, "w") as fh:
        fh.write("# Versión más reciente por equipo (scripts/rc26/recientes.py).\n")
        fh.write("# Lista completa en rivales_rc26.todos.conf  (--deshacer para volver)\n")
        for f in elegidos:
            fh.write(f + "\n")

    print("%-14s %-24s %s" % ("Familia", "Versión elegida", "Formato"))
    for f in elegidos:
        p = f.split("|")
        print("%-14s %-24s %s" % (familia(p[0]), p[0], p[4] if len(p) > 4 else "?"))
    print("\n✔ %d rivales (de %d). Respaldo de todos: %s" % (len(elegidos), len(filas), TODOS))
    if sin_arrancar:
        print("\n⚠ Versiones 2026 que todavía NO arrancan (necesitan Docker funcionando):")
        for s in sorted(set(sin_arrancar)):
            print("   - " + s)
        print("  Cuando Docker funcione:  inventario.py --probar --solo-docker --dir …  "
              "y vuelve a correr este script.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
