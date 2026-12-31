#!/usr/bin/env python3
"""Translates a game's LRL rules into C++, Java and/or Python.

usage: build_models.py --pathToGameLogic <game folder> [--cpp] [--java] [--python] [--check]

A game folder holds
    logic/<version>/*.lrl    the rules of each game logic version (one player model, maybe a session model, commands)
    data/<id>/*.lrl          the values of each data version (one 'data' declaration)
    server/<version>/*.lrl   the server's rules of each logic version (the referee; only the server builds them)

and gets
    generated/<language>/logic/<version>/   generated/<language>/data/<id>/   generated/<language>/server/<version>/

Every logic version is checked with every data version (and its server rules): a pair that does not check is
reported and the server will not offer it. Without a language it only checks. Run by build_models.sh.
"""
import argparse, os, shutil, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lrl_front import check_unit, LrlError  # noqa: E402

LANGUAGES = ("cpp", "java", "python")


def version_key(name):
    parts = name.replace("_", ".").split(".")
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


def lrl_files(folder):
    if not os.path.isdir(folder):
        return []
    return [os.path.join(folder, f) for f in sorted(os.listdir(folder)) if f.endswith(".lrl")]


def versions(folder):
    if not os.path.isdir(folder):
        return []
    return sorted((d for d in os.listdir(folder) if lrl_files(os.path.join(folder, d))), key=version_key)


def emitter(language):
    if language == "cpp":
        import emit_cpp as module
    elif language == "java":
        import emit_java as module
    else:
        import emit_python as module
    return module


def write_tree(root, files):
    """Replaces root with exactly these files (generated folders hold nothing else)."""
    shutil.rmtree(root, ignore_errors=True)
    for path, text in files.items():
        full = os.path.join(root, path)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        with open(full, "w", encoding="utf-8") as f:
            f.write(text)


def check_game(game, log=print):
    """{(logic, data): module or error text}, with the logic and data versions, oldest first."""
    logics, datas = versions(os.path.join(game, "logic")), versions(os.path.join(game, "data"))
    if not logics or not datas:
        raise LrlError(f"{game} needs at least one logic/<version> and one data/<id> folder with .lrl files")
    units = {}
    for logic in logics:
        for data in datas:
            try:
                units[(logic, data)] = check_unit(lrl_files(os.path.join(game, "logic", logic)), lrl_files(os.path.join(game, "data", data)),
                                                  lrl_files(os.path.join(game, "server", logic)))
            except LrlError as e:
                units[(logic, data)] = str(e)
                log(f"[lrl] logic {logic} + data {data}: {e}")
    names = {u.name for u in units.values() if not isinstance(u, str)}
    if len(names) > 1:
        raise LrlError(f"every file of a game must declare the same module, found {sorted(names)}")
    return logics, datas, units


def generate(game, languages, log=print):
    logics, datas, units = check_game(game, log)
    ok = {pair: u for pair, u in units.items() if not isinstance(u, str)}
    for language in languages:
        emit = emitter(language).emit
        out = os.path.join(game, "generated", language)
        for kind in ("logic", "data", "server"):
            shutil.rmtree(os.path.join(out, kind), ignore_errors=True)
        # the logic and server code of a version is the same with any data (it only reads data().field), and the
        # data code is the same with any logic: each is written from one pair that checks
        for logic in logics:
            pair = next(((l, d) for (l, d) in ok if l == logic), None)
            if pair is None:
                continue
            files = emit(ok[pair], f"{os.path.basename(os.path.normpath(game))} logic {logic}")
            write_tree(os.path.join(out, "logic", logic), files["logic"])
            write_tree(os.path.join(out, "server", logic), files["server"])
        for data in datas:
            pair = next(((l, d) for (l, d) in reversed(list(ok)) if d == data), None)
            if pair is None:
                continue
            files = emit(ok[pair], f"{os.path.basename(os.path.normpath(game))} data {data}")
            write_tree(os.path.join(out, "data", data), files["data"])
        log(f"[lrl] {language}: logic {logics} x data {datas} -> {out}")
    bad = sorted(pair for pair, u in units.items() if isinstance(u, str))
    if bad:
        log(f"[lrl] {len(bad)} pairs do not check and are left out: {bad}")
    return units


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--pathToGameLogic", required=True, help="the game folder (with logic/, data/ and server/)")
    for language in LANGUAGES:
        ap.add_argument("--" + language, action="store_true", help=f"generate {language} into <game>/generated/{language}")
    ap.add_argument("--all", action="store_true", help="every language")
    a = ap.parse_args()
    languages = [l for l in LANGUAGES if a.all or getattr(a, l)]
    try:
        units = generate(a.pathToGameLogic, languages) if languages else check_game(a.pathToGameLogic)[2]
    except LrlError as e:
        print(f"LRL error: {e}", file=sys.stderr)
        return 1
    if all(isinstance(u, str) for u in units.values()):
        print("LRL error: no logic and data pair checks", file=sys.stderr)
        return 1
    if not languages:
        print(f"[lrl] {sum(not isinstance(u, str) for u in units.values())} of {len(units)} pairs check")
    return 0


if __name__ == "__main__":
    sys.exit(main())
