#!/usr/bin/env python3
"""
generar_alineaciones.py — crea alineaciones alternativas a partir de la
oficial (src/formations-dt) SIN modificarla.

    python3 scripts/generar_alineaciones.py

Salida (carpetas completas, listas para `start.sh -f CARPETA`):
    src/formations-alineaciones/bandas/        Alineación de Bandas
    src/formations-alineaciones/msn/           Tridente MSN
    src/formations-alineaciones/contraataque/  Alineación de Contraataque

Bandas y MSN cambian normal + offense (juego abierto). Contraataque cambia
además defense-formation.conf (su idea vive en la fase defensiva). El resto
(balón parado, saque inicial) se copia igual a la oficial.

Numeración del equipo (marco propio: atacamos hacia +x; y<0 = izquierda):
  1 portero | 2,3 centrales | 4 lateral izq | 5 lateral der | 6 pivote
  7 medio izq | 8 medio der | 9 extremo izq | 10 extremo der | 11 punta
"""
import os
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
SRC = os.path.join(REPO, "src", "formations-dt")
OUT = os.path.join(REPO, "src", "formations-alineaciones")
PLAY_FILES = ["normal-formation.conf", "offense-formation.conf"]

HALF_L, HALF_W = 52.5, 34.0


def clamp(v, lo, hi):
    return max(lo, min(hi, v))


def attack_weight(bx):
    """0 con el balón hondo en campo propio, 1 de medio campo hacia arriba.
    Así la alineación cambia el ATAQUE y respeta la forma defensiva."""
    return clamp((bx + 25.0) / 25.0, 0.0, 1.0)


def sgn(y):
    return -1.0 if y < 0 else 1.0


# --------------------------------------------------------------------------
# ALINEACIÓN DE BANDAS: juego por los carriles, protagonismo de extremos
# --------------------------------------------------------------------------
def bandas(unum, x, y, bx, by):
    w = attack_weight(bx)
    if unum in (9, 10):          # extremos: pegados a la cal y más altos
        y = sgn(y) * max(abs(y), abs(y) + 6.0 * w, 27.0 * w)
        x = x + 4.0 * w
    elif unum in (4, 5):         # laterales -> carrileros que doblan
        x = x + 9.0 * w
        y = sgn(y) * (abs(y) + 4.0 * w)
    elif unum in (7, 8):         # medios: al half-space (dejan la banda libre)
        y = sgn(y) * max(6.0, abs(y) - 4.0 * w)
        x = x + 2.0 * w
    elif unum == 6:              # pivote: equilibra la subida de laterales
        x = x - 1.5 * w
        y = y * (1.0 - 0.3 * w)
    elif unum == 11:             # punta: fijo al centro para recibir centros
        y = y * (1.0 - 0.5 * w)
        x = x + 1.0 * w
    return x, y


# --------------------------------------------------------------------------
# TRIDENTE MSN (Barcelona 2014-17, 4-3-3 de Luis Enrique)
#   10 = Messi: extremo derecho a pierna cambiada, se mete por dentro y baja
#   11 = Suárez: 9 referencia, el más adelantado, fija a los centrales
#    9 = Neymar: extremo izquierdo abierto y alto, encara
#    5 = Alves: lateral der. muy alto y abierto (ocupa la banda de Messi)
#    4 = Alba: lateral izq. sube, algo menos que Alves
#    8 = Rakitić: interior der., cubre la espalda de Alves
#    7 = Iniesta: interior izq. en el half-space, conecta con Neymar
#    6 = Busquets: pivote fijo, centrado
# --------------------------------------------------------------------------
# Perillas del MSN (metros, o fracción en *_center). Los valores por defecto
# reproducen la versión original; el entrenador
# (scripts/entrenar_alineacion.py) busca mejores valores y, si validan, los
# guarda en src/formations-alineaciones/msn.params.json, que este generador
# carga automáticamente.
MSN_DEFAULT = {
    "messi_in": 10.0,        # cuánto se mete Messi (10) por dentro
    "messi_min_y": 9.0,      # hasta dónde puede meterse (|y| mínimo)
    "messi_drop": 2.0,       # cuánto baja a recibir
    "suarez_push": 3.5,      # cuánto más arriba juega Suárez (11)
    "suarez_center": 0.6,    # cuánto se centra (0 = nada, 1 = al eje)
    "neymar_width": 22.0,    # anchura mínima de Neymar (9)
    "neymar_push": 3.0,      # cuánto más arriba juega Neymar
    "alves_push": 11.0,      # cuánto sube Alves (5)
    "alves_wide": 6.0,       # cuánto se abre Alves
    "alba_push": 6.0,        # cuánto sube Alba (4)
    "alba_wide": 2.0,
    "rakitic_drop": 2.0,     # Rakitić (8) un poco más atrás...
    "rakitic_cover": 4.0,    # ...y abierto para cubrir a Alves
    "iniesta_push": 2.0,     # Iniesta (7)
    "iniesta_in": 3.0,
    "busquets_drop": 1.0,    # Busquets (6)
    "busquets_center": 0.4,
}


def make_tridente(P):
    def tridente(unum, x, y, bx, by):
        w = attack_weight(bx)
        if unum == 10:               # Messi: hacia dentro y un poco atrás
            if y > 0:
                y = y - P["messi_in"] * w
                if y > 0:            # (si cruza el eje, puede seguir por dentro)
                    y = max(y, P["messi_min_y"] * w)
            x = x - P["messi_drop"] * w
        elif unum == 11:             # Suárez: más arriba y centrado
            x = x + P["suarez_push"] * w
            y = y * (1.0 - P["suarez_center"] * w)
        elif unum == 9:              # Neymar: abierto y alto
            if y < 0:
                y = -max(abs(y), P["neymar_width"] * w + abs(y) * (1.0 - w))
            x = x + P["neymar_push"] * w
        elif unum == 5:              # Alves: muy alto y abierto
            x = x + P["alves_push"] * w
            y = abs(y) + P["alves_wide"] * w if y > 0 else y + P["alves_wide"] * w
        elif unum == 4:              # Alba: sube
            x = x + P["alba_push"] * w
            y = y - P["alba_wide"] * w if y < 0 else y
        elif unum == 8:              # Rakitić: cubre a Alves
            x = x - P["rakitic_drop"] * w
            y = y + P["rakitic_cover"] * w
        elif unum == 7:              # Iniesta: half-space izquierdo
            x = x + P["iniesta_push"] * w
            y = y + P["iniesta_in"] * w if y < 0 else y
        elif unum == 6:              # Busquets: ancla central
            x = x - P["busquets_drop"] * w
            y = y * (1.0 - P["busquets_center"] * w)
        return x, y
    return tridente


def msn_params():
    """Perillas vigentes: las entrenadas si existen, si no las de fábrica."""
    import json
    P = dict(MSN_DEFAULT)
    path = os.path.join(OUT, "msn.params.json")
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as fh:
            P.update(json.load(fh))
    return P


# --------------------------------------------------------------------------
# ALINEACIÓN DE CONTRAATAQUE: bloque bajo y compacto + 3 salidas arriba
#   Defensas y medios se repliegan y cierran el centro; los extremos NO
#   bajan del todo (quedan como salida a la espalda del rival) y el punta
#   se queda siempre arriba. Al recuperar, hay a quién lanzar en largo.
# --------------------------------------------------------------------------
def contraataque(unum, x, y, bx, by):
    w = attack_weight(bx)
    d = 1.0 - 0.5 * w            # repliegue fuerte sin balón, menor en ataque
    if unum in (2, 3):           # centrales: más abajo
        x = x - 5.0 * d
    elif unum in (4, 5):         # laterales: abajo y cerrando por dentro
        x = x - 6.0 * d
        y = sgn(y) * max(abs(y) - 3.0 * d, 8.0)
    elif unum == 6:              # pivote: delante de los centrales
        x = x - 5.0 * d
        y = y * 0.7
    elif unum in (7, 8):         # medios: compactos y cerrados
        x = x - 6.0 * d
        y = y * (1.0 - 0.25 * d)
    elif unum in (9, 10):        # extremos: salida rápida, no bajan de -2
        x = max(x, -2.0)
        y = sgn(y) * max(abs(y), 20.0)
    elif unum == 11:             # punta: siempre arriba
        x = max(x + 2.0, 5.0)
        y = y * 0.6
    return x, y


# nombre de carpeta -> (fábrica de la función, archivos que cambia)
ALINEACIONES = {
    "bandas": (lambda P=None: bandas, PLAY_FILES),
    "msn": (lambda P=None: make_tridente(P or msn_params()), PLAY_FILES),
    "contraataque": (lambda P=None: contraataque,
                     PLAY_FILES + ["defense-formation.conf"]),
}


# --------------------------------------------------------------------------
# Formación del SAQUE INICIAL de cada alineación (before-kick-off*.conf).
# Es lo primero que se ve en el monitor: cada alineación se reconoce de un
# vistazo. Todo en campo propio (x<0) y el 11 fuera del círculo central
# cuando saca el rival; en nuestro saque el 11 se pone junto al balón.
# --------------------------------------------------------------------------
KICKOFF = {
    # Bandas: extremos pegados a la cal, laterales altos, medios cerrados
    "bandas": {
        1: (-42, 0), 2: (-15, -6), 3: (-15, 6), 4: (-9, -27), 5: (-9, 27),
        6: (-13, 0), 7: (-8, -9), 8: (-8, 9), 9: (-2, -31), 10: (-2, 31),
        11: (-10, 0)},
    # MSN: Messi (10) por dentro, Neymar (9) abierto, Alves (5) arriba,
    # Rakitić (8) cubriendo a Alves, Busquets (6) ancla, Suárez (11) de 9
    "msn": {
        1: (-42, 0), 2: (-16, -6), 3: (-16, 6), 4: (-12, -22), 5: (-6, 28),
        6: (-14, 0), 7: (-8, -10), 8: (-11, 15), 9: (-2, -24), 10: (-6, 10),
        11: (-10, 0)},
    # Contraataque: bloque bajo (defensa y medios en 2 líneas cerca del área)
    # y 3 salidas arriba
    "contraataque": {
        1: (-44, 0), 2: (-30, -5), 3: (-30, 5), 4: (-29, -18), 5: (-29, 18),
        6: (-24, 0), 7: (-22, -9), 8: (-22, 9), 9: (-3, -22), 10: (-3, 22),
        11: (-10, 0)},
}


def write_kickoff(dst_dir, name):
    import json
    pos = KICKOFF[name]
    for fname, our in (("before-kick-off.conf", False),
                       ("before-kick-off-our.conf", True)):
        path = os.path.join(dst_dir, fname)
        with open(path, encoding="utf-8") as fh:
            data = json.loads(fh.read())
        sample = data["data"][0]
        for unum, (x, y) in pos.items():
            if our and unum == 11:
                x, y = -2, 0           # en nuestro saque, el 11 al balón
            sample[str(unum)] = {"x": float(x), "y": float(y)}
        with open(path, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def transform_file(text, fn):
    out = []
    bx = by = 0.0
    in_samples = False
    for line in text.splitlines():
        s = line.strip()
        if s.startswith("Begin Samples"):
            in_samples = True
        elif s.startswith("End Samples"):
            in_samples = False
        elif in_samples and s.startswith("Ball"):
            _, bx, by = s.split()
            bx, by = float(bx), float(by)
        elif in_samples and s and s[0].isdigit():
            parts = s.split()
            if len(parts) == 3:
                unum = int(parts[0])
                x, y = float(parts[1]), float(parts[2])
                if unum != 1:
                    x, y = fn(unum, x, y, bx, by)
                    x = clamp(x, -HALF_L + 1.0, HALF_L - 1.0)
                    y = clamp(y, -HALF_W + 1.0, HALF_W - 1.0)
                line = "%d %.2f %.2f" % (unum, x, y)
        out.append(line)
    return "\n".join(out) + "\n"


def build_alineacion(name, dst, params=None):
    """Escribe la alineación `name` completa en `dst` (carpeta para -f)."""
    factory, files = ALINEACIONES[name]
    fn = factory(params)
    # sobrescribe archivo por archivo (no borra nada)
    shutil.copytree(SRC, dst, dirs_exist_ok=True)
    for f in files:
        p = os.path.join(dst, f)
        with open(p, encoding="utf-8", newline="") as fh:
            text = fh.read().replace("\r\n", "\n")
        with open(p, "w", encoding="utf-8", newline="\n") as fh:
            fh.write(transform_file(text, fn))
    write_kickoff(dst, name)


def main():
    import argparse
    import json
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--solo", choices=sorted(ALINEACIONES),
                    help="genera solo esta alineación")
    ap.add_argument("--params", help="JSON con perillas (solo msn)")
    ap.add_argument("--dest", help="carpeta destino (con --solo)")
    a = ap.parse_args()
    if not os.path.isdir(SRC):
        print("No encuentro", SRC)
        return 1
    params = None
    if a.params:
        with open(a.params, encoding="utf-8") as fh:
            params = dict(MSN_DEFAULT)
            params.update(json.load(fh))
    names = [a.solo] if a.solo else list(ALINEACIONES)
    for name in names:
        dst = a.dest if (a.dest and a.solo) else os.path.join(OUT, name)
        build_alineacion(name, dst, params if name == "msn" else None)
        extra = ""
        if name == "msn" and params is None and \
                os.path.isfile(os.path.join(OUT, "msn.params.json")):
            extra = "  (con perillas ENTRENADAS)"
        print("✔", name, "->", dst + extra)
    return 0


if __name__ == "__main__":
    sys.exit(main())
