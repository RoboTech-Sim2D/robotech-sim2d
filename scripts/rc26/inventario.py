#!/usr/bin/env python3
"""
inventario.py — revisa los equipos descargados de RoboCup 2026 (liga 2D).

    python3 scripts/rc26/inventario.py            # solo revisión estática
    python3 scripts/rc26/inventario.py --probar   # + prueba de arranque real
    python3 scripts/rc26/inventario.py --probar --solo NOMBRE   # un equipo
    python3 scripts/rc26/inventario.py --probar --dir CARPETA   # revisar otra carpeta

Formatos de equipo que reconoce:
  ss2d   formato oficial del torneo desde 2022 (SS2DTR): un archivo `start`
         que lanza UN jugador:  ./start 127.0.0.1 . N   (N=1..11, 12 = coach)
  hp     start.sh estilo helios-base que acepta -h HOST -p PUERTO
  none   script que arranca a todo el equipo sin argumentos (localhost:6000)

Por cada equipo encuentra su script de arranque, si acepta -h/-p, el binario
del jugador y qué versión de glibc/libstdc++ pide. Con eso decide si corre
NATIVO en tu Ubuntu o necesita DOCKER (y qué imagen). Con --probar levanta un
rcssserver, lanza al equipo solo y cuenta cuántos jugadores se conectan.

Salidas en ~/rc/teams/rc26/:
    inventario.csv        tabla completa
    rivales_rc26.conf     equipos que arrancaron (los lee jugar.sh)
"""
import argparse
import csv
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import zipfile

DEST = os.environ.get("RC26_DIR", os.path.expanduser("~/rc/teams/rc26"))
BINS = os.path.join(DEST, "bins")
LAUNCHERS = ["start", "start.sh", "startAll", "startAll.sh", "start_all.sh", "localStartAll",
             "startlocal.sh", "start_team", "start_team.sh", "startlocal", "run.sh",
             "start-team.sh"]
# comando que arranca a un equipo SS2DTR completo (igual que localStartAll de SS2DTR)
SS2D_CMD = ("for n in $(seq 1 12); do bash ./start " + os.environ.get("RC_HOST", "127.0.0.1") + " . $n & "
            "if [ $n = 1 ]; then sleep 2; else sleep 0.3; fi; done")
IMAGES = [  # (glibc máx, glibcxx máx, imagen)
    ((2, 31), (3, 4, 28), "ubuntu:20.04"),
    ((2, 35), (3, 4, 30), "ubuntu:22.04"),
    ((2, 39), (3, 4, 33), "ubuntu:24.04"),
]

if sys.stdout.isatty():
    G, R, Y, B, W, N = "\033[32m", "\033[31m", "\033[33m", "\033[34m", "\033[1m", "\033[0m"
else:
    G = R = Y = B = W = N = ""


# ---------------------------------------------------------------- utilidades
def ver(s):
    return tuple(int(x) for x in s.split("."))


def ver_str(v):
    return ".".join(str(x) for x in v) if v else "-"


def es_elf(path):
    try:
        with open(path, "rb") as f:
            return f.read(4) == b"\x7fELF"
    except OSError:
        return False


def max_simbolo(path, prefijo):
    """Mayor versión GLIBC_x.y / GLIBCXX_x.y.z que pide un binario."""
    try:
        data = open(path, "rb").read()
    except OSError:
        return None
    vs = [ver(m.decode()) for m in re.findall(prefijo + rb"_(\d+(?:\.\d+)+)", data)]
    return max(vs) if vs else None


def sistema_glibc():
    try:
        out = subprocess.run(["ldd", "--version"], capture_output=True, text=True).stdout
        m = re.search(r"(\d+\.\d+)", out.splitlines()[0])
        return ver(m.group(1)) if m else None
    except Exception:
        return None


def sistema_glibcxx():
    for p in ("/usr/lib/x86_64-linux-gnu/libstdc++.so.6", "/usr/lib64/libstdc++.so.6"):
        if os.path.exists(p):
            return max_simbolo(os.path.realpath(p), rb"GLIBCXX")
    return None


def expandir_anidados(root):
    """Algunos paquetes traen un .tar.gz/.zip por equipo: los descomprime al lado."""
    n = 0
    for d, _, files in os.walk(root):
        for f in files:
            p = os.path.join(d, f)
            base = None
            for ext in (".tar.gz", ".tgz", ".tar.xz", ".tar", ".zip"):
                if f.endswith(ext):
                    base = f[: -len(ext)]
                    break
            if not base:
                continue
            out = os.path.join(d, base)
            marca = os.path.join(d, "." + f + ".extraido")
            if os.path.exists(marca):
                continue
            os.makedirs(out, exist_ok=True)
            try:
                if f.endswith(".zip"):
                    with zipfile.ZipFile(p) as z:
                        z.extractall(out)
                else:
                    with tarfile.open(p) as t:
                        try:
                            t.extractall(out, filter="data")
                        except TypeError:          # Python < 3.12
                            t.extractall(out)
                open(marca, "w").close()
                n += 1
            except Exception as e:
                print(f"  {Y}! no pude abrir {f}: {e}{N}")
    return n


def buscar_equipos(root):
    """Un equipo = carpeta con script de arranque (la más alta si hay anidadas)."""
    hallados = []
    for d, dirs, files in os.walk(root):
        dirs[:] = [x for x in dirs if not x.startswith(".")]
        launch = [f for f in LAUNCHERS if f in files]
        if not launch:
            continue
        if launch[0] == "start" and len(launch) > 1:
            estilo, _ = analizar_launcher(os.path.join(d, "start"))
            if estilo != "ss2d":
                launch = launch[1:]
        # evitar contar subcarpetas de un equipo ya encontrado
        if any(d.startswith(h["dir"] + os.sep) for h in hallados):
            continue
        hallados.append({"dir": d, "launcher": launch[0]})
    return hallados


def nombre_equipo(team_dir, root):
    rel = os.path.relpath(team_dir, root).split(os.sep)
    # quita niveles genéricos (bins_seeding_..., src, bin, team...)
    genericos = {"src", "bin", "bins", "team", "teams", "release", "build", "."}
    cand = [x for x in rel if x.lower() not in genericos and not x.startswith("bins_")]
    nom = cand[-1] if cand else rel[-1]
    return re.sub(r"[^A-Za-z0-9_.-]", "_", nom)


def analizar_launcher(path):
    try:
        txt = open(path, errors="ignore").read()
    except OSError:
        txt = ""
    if os.path.basename(path) == "start" and re.search(r"\$\{?3\}?", txt):
        m = re.search(r"(?:teamname|TEAM_NAME|team_name|teamName|-t)\s*=?\s*['\"]?([A-Za-z][\w-]+)", txt)
        return "ss2d", (m.group(1) if m else "")
    acepta_hp = bool(re.search(r"(-h\)|--host|getopts[^\n]*h:|\$1.*host|-h\s*\|)", txt))
    m = re.search(r"^\s*(?:teamname|TEAM_NAME|team_name|teamName)\s*=\s*['\"]?([^'\"\s]+)",
                  txt, re.M)
    return ("hp" if acepta_hp else "none"), (m.group(1) if m else "")


def binario_jugador(team_dir):
    elfs = []
    for d, _, files in os.walk(team_dir):
        for f in files:
            p = os.path.join(d, f)
            if os.path.isfile(p) and not f.endswith(".so") and ".so." not in f and es_elf(p):
                elfs.append(p)
    if not elfs:
        return None
    jugadores = [p for p in elfs if "player" in os.path.basename(p).lower()]
    return max(jugadores or elfs, key=lambda p: os.path.getsize(p))


def libs_faltantes(binario, team_dir):
    libdirs = {team_dir}
    for d, _, files in os.walk(team_dir):
        if any(f.endswith(".so") or ".so." in f for f in files):
            libdirs.add(d)
    env = dict(os.environ)
    env["LD_LIBRARY_PATH"] = ":".join(sorted(libdirs)) + ":" + env.get("LD_LIBRARY_PATH", "")
    try:
        out = subprocess.run(["ldd", binario], capture_output=True, text=True,
                             env=env, timeout=20).stdout
    except Exception:
        return ["(ldd falló)"]
    return [ln.split("=>")[0].strip() for ln in out.splitlines() if "not found" in ln]


def elegir_imagen(glibc, glibcxx):
    for g, gx, img in IMAGES:
        if (glibc is None or glibc <= g) and (glibcxx is None or glibcxx <= gx):
            return img
    return "?"


# ---------------------------------------------------------------- prueba real
def docker_cmd():
    if not shutil.which("docker"):
        return None
    if subprocess.run(["docker", "info"], capture_output=True).returncode == 0:
        return ["docker"]
    if subprocess.run(["sudo", "-n", "docker", "info"], capture_output=True).returncode == 0:
        return ["sudo", "docker"]
    return ["sudo", "docker"]  # pedirá contraseña


CONN_RE = re.compile(r"A new \(v\d+\) player \((\S+) (\d+)\) connected")


def probar(eq, srv, dock, espera):
    """Levanta un servidor, lanza al equipo solo y cuenta jugadores conectados."""
    subprocess.run(["pkill", "-x", "rcssserver"], capture_output=True)
    time.sleep(0.5)
    log = os.path.join(DEST, ".probe_server.out")
    s = subprocess.Popen([srv, "server::synch_mode=false", "server::game_logging=false",
                          "server::text_logging=false", "server::auto_mode=false"],
                         stdout=open(log, "w"), stderr=subprocess.STDOUT)
    time.sleep(2)
    args = ["-h", "localhost", "-p", "6000"] if eq["argstyle"] == "hp" else []
    if eq["argstyle"] == "ss2d":
        cmd_txt = SS2D_CMD
    else:
        cmd_txt = "bash ./%s %s" % (eq["launcher"], " ".join(args))
    grupo = None
    nombre_cont = "rc26_probe"
    try:
        if eq["modo"] == "nativo":
            p = subprocess.Popen(["bash", "-c", cmd_txt], cwd=eq["dir"],
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
            grupo = p.pid
        elif dock and eq["imagen"] != "?":
            subprocess.run(dock + ["rm", "-f", nombre_cont], capture_output=True)
            subprocess.run(dock + ["run", "-d", "--rm", "--name", nombre_cont,
                                   "--network", "host", "-v", eq["dir"] + ":/team", "-w", "/team",
                                   eq["imagen"], "bash", "-c",
                                   "%s; sleep %d" % (cmd_txt, espera + 5)],
                           capture_output=True, timeout=300)
        else:
            return 0, "sin docker"
        time.sleep(espera)
    finally:
        if grupo:
            try:
                os.killpg(grupo, 15)
            except Exception:
                pass
        if eq["modo"] != "nativo" and dock:
            subprocess.run(dock + ["rm", "-f", nombre_cont], capture_output=True)
        s.terminate()
        try:
            s.wait(timeout=5)
        except Exception:
            s.kill()
    txt = open(log, errors="ignore").read()
    unums = {m.group(2) for m in CONN_RE.finditer(txt)}
    nombres = {m.group(1) for m in CONN_RE.finditer(txt)}
    return len(unums), ",".join(sorted(nombres))


# ---------------------------------------------------------------- principal
def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--probar", action="store_true", help="prueba de arranque real")
    ap.add_argument("--solo", help="solo el equipo con este nombre (contiene)")
    ap.add_argument("--espera", type=int, default=12, help="segundos de espera al probar")
    ap.add_argument("--dir", action="append", default=[],
                    help="carpeta extra a revisar (se puede repetir)")
    ap.add_argument("--solo-docker", action="store_true",
                    help="probar solo los equipos que necesitan docker (suma a la lista actual)")
    ap.add_argument("--forzar-docker", action="store_true",
                    help="probar todos en docker aunque puedan correr nativos")
    a = ap.parse_args()

    raices = [os.path.abspath(os.path.expanduser(d)) for d in a.dir]
    if os.path.isdir(BINS):
        raices.insert(0, BINS)
    raices = [r for r in raices if os.path.isdir(r)]
    if not raices:
        print(f"{R}✘ No hay nada que revisar. Descarga con scripts/rc26/descargar.sh o usa --dir CARPETA{N}")
        return 1
    for r in raices:
        print(f"{B}» Revisando {r}{N}")
        n = expandir_anidados(r)
        if n:
            print(f"  {n} paquete(s) descomprimidos (incluye anidados)")
        # una segunda pasada atrapa paquetes que venían dentro de paquetes
        n2 = expandir_anidados(r)
        if n2:
            print(f"  {n2} paquete(s) más del segundo nivel")

    sg, sgx = sistema_glibc(), sistema_glibcxx()
    if os.environ.get("RC26_SIMULAR_GLIBC"):        # solo para pruebas
        sg = ver(os.environ["RC26_SIMULAR_GLIBC"]); sgx = (3, 4, 28)
    print(f"  Tu sistema: glibc {ver_str(sg)}, libstdc++ GLIBCXX {ver_str(sgx)}")

    # un mismo equipo puede venir en varias rondas: nos quedamos con la ronda más tardía
    equipos = {}
    for r in raices:
        for raiz in sorted(os.listdir(r)):
            rdir = os.path.join(r, raiz)
            if not os.path.isdir(rdir):
                continue
            # nombre con año: HELIOS_SS2D_RC2019_R4_BIN → HELIOS2019_R4 (si no, las
            # versiones de distintos años se pisan: adentro todas se llaman "helios")
            for h in buscar_equipos(rdir):
                m = None
                for parte in os.path.relpath(h["dir"], r).split(os.sep):
                    m = re.match(r"(.+?)_SS2D_RC(\d{4})_([A-Za-z0-9]+)_BIN", parte)
                    if m:
                        break
                if m:
                    nom = "%s%s_%s" % (m.group(1), m.group(2), m.group(3))
                else:
                    nom = nombre_equipo(h["dir"], rdir)
                    if nom.lower() in {"bin", "src"}:
                        nom = raiz
                    if any(p_.startswith("bins_") for p_ in
                           os.path.relpath(h["dir"], r).split(os.sep)):  # torneo 2026 (Drive)
                        nom += "_RC26"
                h["nombre"], h["paquete"] = nom, raiz
                equipos[nom.lower()] = h
    if a.solo:
        equipos = {k: v for k, v in equipos.items() if a.solo.lower() in k}
    parcial = bool(a.solo) or a.solo_docker
    if not equipos:
        print(f"{R}✘ No encontré equipos (ningún start.sh/startAll).{N}")
        print("  Mira la estructura con:  find ~/rc/teams/rc26/bins -maxdepth 3 | head -50")
        return 1

    for eq in equipos.values():
        eq["argstyle"], eq["teamname"] = analizar_launcher(os.path.join(eq["dir"], eq["launcher"]))
        b = binario_jugador(eq["dir"])
        eq["binario"] = os.path.relpath(b, eq["dir"]) if b else ""
        eq["glibc"] = max_simbolo(b, rb"GLIBC") if b else None
        eq["glibcxx"] = max_simbolo(b, rb"GLIBCXX") if b else None
        falt = libs_faltantes(b, eq["dir"]) if b else ["(sin binario)"]
        eq["faltan"] = " ".join(falt)
        nativo_ok = (b and not falt
                     and (eq["glibc"] is None or sg is None or eq["glibc"] <= sg)
                     and (eq["glibcxx"] is None or sgx is None or eq["glibcxx"] <= sgx))
        eq["imagen"] = elegir_imagen(eq["glibc"], eq["glibcxx"])
        eq["modo"] = "nativo" if (nativo_ok and not a.forzar_docker) else "docker"
        eq["jugadores"], eq["nombre_srv"] = "", ""
    if a.solo_docker:
        equipos = {k: v for k, v in equipos.items() if v["modo"] == "docker"}
        print(f"  Solo docker: {len(equipos)} equipo(s)")

    if a.probar:
        srv = os.environ.get("RCSS_SERVER") or shutil.which("rcssserver")
        if not srv:
            print(f"{R}✘ No encuentro rcssserver para probar.{N}"); return 1
        if subprocess.run(["pgrep", "-x", "rcssserver"], capture_output=True).returncode == 0:
            print(f"{R}✘ Hay un rcssserver corriendo; apágalo (jugar.sh → j).{N}"); return 1
        dock = docker_cmd()
        if any(e["modo"] == "docker" for e in equipos.values()) and not dock:
            print(f"{Y}⚠ Sin docker: los equipos que lo necesitan no se probarán.{N}")
        print(f"\n{B}» Prueba de arranque ({a.espera}s por equipo){N}")
        for eq in sorted(equipos.values(), key=lambda e: e["nombre"].lower()):
            print(f"  {eq['nombre']:<22} ({eq['modo']}{'' if eq['modo']=='nativo' else ', ' + eq['imagen']}) … ",
                  end="", flush=True)
            j, nombres = probar(eq, srv, dock, a.espera)
            eq["jugadores"], eq["nombre_srv"] = j, nombres
            col = G if j >= 11 else (Y if j > 0 else R)
            print(f"{col}{j} jugadores{N}" + (f"  ({nombres})" if nombres else ""))

    # ---- tabla
    print(f"\n{W}{'Equipo':<22} {'Modo':<7} {'Imagen':<13} {'glibc':<6} {'Formato':<7} Jugadores  Nota{N}")
    filas = sorted(equipos.values(), key=lambda e: e["nombre"].lower())
    for e in filas:
        nota = ("faltan: " + e["faltan"]) if e["faltan"] else ""
        jug = str(e["jugadores"]) if e["jugadores"] != "" else "-"
        print(f"{e['nombre']:<22} {e['modo']:<7} {e['imagen'] if e['modo']=='docker' else '-':<13} "
              f"{ver_str(e['glibc']):<6} {e['argstyle']:<7} {jug:<10} {nota[:60]}")

    os.makedirs(DEST, exist_ok=True)
    csv_path = os.path.join(DEST, "inventario_docker.csv" if a.solo_docker else "inventario.csv")
    with open(csv_path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["equipo", "paquete", "dir", "launcher", "argstyle", "teamname_script",
                    "binario", "glibc", "glibcxx", "faltan", "modo", "imagen",
                    "jugadores_conectados", "nombre_en_servidor"])
        for e in filas:
            w.writerow([e["nombre"], e["paquete"], e["dir"], e["launcher"], e["argstyle"],
                        e["teamname"], e["binario"], ver_str(e["glibc"]), ver_str(e["glibcxx"]),
                        e["faltan"], e["modo"], e["imagen"], e["jugadores"], e["nombre_srv"]])

    if a.probar:
        ok = [e for e in filas if isinstance(e["jugadores"], int) and e["jugadores"] >= 11]
        conf = os.path.join(DEST, "rivales_rc26.conf")
        # con --solo / --solo-docker se CONSERVAN los rivales que no se volvieron a probar
        previos = []
        if parcial and os.path.isfile(conf):
            probados = {e["nombre"] for e in filas}
            for ln in open(conf):
                if ln.strip() and not ln.startswith("#") and ln.split("|")[0] not in probados:
                    previos.append(ln.rstrip("\n"))
        with open(conf, "w") as fh:
            fh.write("# Generado por scripts/rc26/inventario.py --probar. Lo lee jugar.sh.\n")
            fh.write("# nombre|runtime|dir|launcher|argstyle|imagen\n")
            for ln in previos:
                fh.write(ln + "\n")
            for e in ok:
                rt = "native" if e["modo"] == "nativo" else "docker"
                fh.write("%s|%s|%s|./%s|%s|%s\n" % (e["nombre"], rt, e["dir"], e["launcher"],
                                                     e["argstyle"], e["imagen"]))
        print(f"\n{G}✔ {len(ok)} de {len(filas)} equipos arrancaron con 11 jugadores.{N}"
              + (f" (más {len(previos)} que ya estaban en la lista)" if previos else ""))
        print("  Quedaron como rivales en jugar.sh (inciso a).")
        malos_docker = [e for e in filas if e["modo"] == "docker" and e["jugadores"] == 0]
        if malos_docker and len(malos_docker) == sum(1 for e in filas if e["modo"] == "docker"):
            print(f"{Y}⚠ Ningún equipo en docker conectó. Con Docker Desktop, la red 'host' del contenedor"
                  f" no es la de tu Ubuntu de WSL.{N}")
            print("  Opciones: instalar Docker dentro de WSL (sudo apt install docker.io), o activar la")
            print("  red 'host' en los ajustes de Docker Desktop si tu versión la ofrece. Avísale a Claude.")
    print(f"\nTabla completa: {csv_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
