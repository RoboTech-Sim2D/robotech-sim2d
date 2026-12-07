#!/usr/bin/env python3
"""
parchar_librcsc.py — agrega a los headers de librcsc los 3 métodos inline que
pide el denoiser (ver docs/PARCHES_LIBRCSC.md). Solo toca headers, no hay que
recompilar librcsc. Es idempotente: si un método ya existe, no lo duplica.
Deja copia .bak de cada archivo que modifica.

Uso:  python3 scripts/parchar_librcsc.py ~/rc/tools/include
"""
import os
import re
import shutil
import sys

PATCHES = [
    {
        "file": "rcsc/player/player_agent.h",
        "anchor": r"WorldModel\s*&\s*world\s*\(\s*\)\s*const",
        "exists": "world_not_const",
        "code": (
            "\n"
            "    /*!\n"
            "      \\brief RoboTech denoiser: acceso mutable al world model\n"
            "    */\n"
            "    WorldModel & world_not_const()\n"
            "      {\n"
            "          return M_worldmodel;\n"
            "      }\n"
        ),
    },
    {
        "file": "rcsc/player/world_model.h",
        "anchor": r"PlayerObject::Cont\s*&\s*teammatesFromSelf\s*\(\s*\)\s*const",
        "exists": "mutableTeammatesFromSelf",
        "code": (
            "\n"
            "    //! RoboTech denoiser: listas mutables para corrección de posiciones\n"
            "    PlayerObject::Cont & mutableTeammatesFromSelf() { return M_teammates_from_self; }\n"
            "    //! RoboTech denoiser: listas mutables para corrección de posiciones\n"
            "    PlayerObject::Cont & mutableOpponentsFromSelf() { return M_opponents_from_self; }\n"
        ),
    },
    {
        "file": "rcsc/player/abstract_player_object.h",
        "anchor": r"Vector2D\s*&\s*pos\s*\(\s*\)\s*const",
        "exists": "denoiserOverridePos",
        "code": (
            "\n"
            "    //! RoboTech denoiser: sobrescribe la posición estimada\n"
            "    void denoiserOverridePos( const Vector2D & corrected )\n"
            "      {\n"
            "          M_pos = corrected;\n"
            "      }\n"
        ),
    },
]


def end_of_member(text, start):
    """Índice justo después del cuerpo { ... } del método que empieza en start."""
    i = text.index("{", start)
    depth = 0
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                nl = text.find("\n", i)
                return len(text) if nl < 0 else nl + 1
        i += 1
    raise ValueError("llave sin cerrar")


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    inc = os.path.expanduser(sys.argv[1])
    ok = True
    for p in PATCHES:
        path = os.path.join(inc, p["file"])
        if not os.path.isfile(path):
            print(f"✘ No existe {path}")
            ok = False
            continue
        text = open(path, encoding="utf-8", errors="surrogateescape").read()
        if p["exists"] in text:
            print(f"= {p['file']}: ya tenía {p['exists']} (sin cambios)")
            continue
        m = re.search(p["anchor"], text)
        if not m:
            print(f"✘ {p['file']}: no encontré dónde insertar ({p['anchor']})")
            ok = False
            continue
        cut = end_of_member(text, m.end())
        shutil.copy2(path, path + ".bak")
        text = text[:cut] + p["code"] + text[cut:]
        open(path, "w", encoding="utf-8", errors="surrogateescape").write(text)
        print(f"✔ {p['file']}: agregado {p['exists']} (respaldo en .bak)")
    print()
    print("Listo. Ahora recompila (inciso h)." if ok else "Hubo problemas: mándale captura a Claude.")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
