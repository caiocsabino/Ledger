"""Builds one game worker per (game logic version, data version) pair, and the data JSONs, at server launch.

The game's rules are LRL (<game>/logic, data, server), translated by build_models.sh into every language:

    <game>/generated/<runtime>/logic/<version>/    the rules
    <game>/generated/<runtime>/data/<id>/          the data
    <game>/generated/<runtime>/server/<version>/   the referee (the server's rules for multiplayer sessions)

runtime "cpp" compiles a binary per pair with ledger/cpp, "java" compiles the classes per pair with ledger/java,
"python" runs ledger/python/worker.py on the generated modules. Every worker speaks the same protocol (see
ledger/cpp/src/main.cpp), so the server does not care which one runs. Nothing here knows the game.
Workers are only rebuilt when one of their inputs changed."""

import concurrent.futures
import hashlib
import json
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field

RUNTIMES = ("cpp", "java", "python")
CPP_FRAMEWORK_SOURCES = ["LedgerManager.cpp", "LedgerModel.cpp", "LedgerJson.cpp", "LineSocket.cpp"]


def version_key(name):
    """1.10.0 sorts after 1.9.0; names that are not numbers sort by text."""
    parts = name.replace("_", ".").split(".")
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


@dataclass
class Catalog:
    runtime: str
    logic_versions: list          # oldest first
    data_versions: list           # oldest first
    workers: dict                 # (logic, data) -> worker command line (without --socket)
    info: dict                    # (logic, data) -> {"sessions": bool, "seats": n}
    data_dir: str                 # <data id>.json files
    errors: dict = field(default_factory=dict)  # (logic, data) -> build output

    @property
    def latest_logic(self):
        return self.logic_versions[-1]

    def has(self, logic, data):
        return (logic, data) in self.workers

    def seats(self, logic, data):
        """How many players a multiplayer session of this pair has (0: the game has no sessions)."""
        info = self.info.get((logic, data)) or {}
        return info.get("seats", 0) if info.get("sessions") else 0

    def data_json(self, data):
        with open(os.path.join(self.data_dir, data + ".json"), encoding="utf-8") as f:
            return f.read()


def _list_dirs(path):
    if not os.path.isdir(path):
        return []
    return sorted((d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))), key=version_key)


def _files(directory, extensions):
    out = []
    for root, _, names in os.walk(directory):
        out += [os.path.join(root, n) for n in names if n.endswith(extensions)]
    return sorted(out)


def _hash_files(paths, extra=""):
    digest = hashlib.sha256(extra.encode())
    for path in sorted(paths):
        digest.update(path.encode())
        with open(path, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()


def _run(cmd):
    done = subprocess.run(cmd, capture_output=True, text=True)
    return done.returncode == 0, done.stdout + done.stderr


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


class _Cpp:
    """A binary per pair: ledger/cpp/src/main.cpp with the generated headers staged as logic/, data/ and server/."""

    def __init__(self, repo_root, sources, build_dir, cxx, flags):
        self.cpp = os.path.join(repo_root, "ledger", "cpp")
        self.sources, self.cxx, self.flags = sources, cxx, list(flags)
        cpp2json = os.path.join(repo_root, "externals", "cpp2json", "cpp2json.h")
        if not os.path.exists(cpp2json):
            raise RuntimeError("externals/cpp2json/cpp2json.h is missing: run git submodule update --init")
        self.includes = [f"-I{p}" for p in (os.path.join(self.cpp, "include"), os.path.join(self.cpp, "src"), os.path.dirname(cpp2json))]
        self.framework = _files(os.path.join(self.cpp, "include"), (".h",)) + _files(os.path.join(self.cpp, "src"), (".h", ".cpp")) + [cpp2json]
        self.bin_dir, self.obj_dir, self.stage_root = (os.path.join(build_dir, d) for d in ("bin", "obj", "stage"))
        for d in (self.bin_dir, self.obj_dir, self.stage_root):
            os.makedirs(d, exist_ok=True)
        # the framework objects are the same for every binary: compile them once
        self.objects = []
        stamp = _hash_files(self.framework, cxx + " ".join(flags))
        for source in CPP_FRAMEWORK_SOURCES:
            obj = os.path.join(self.obj_dir, source.replace(".cpp", ".o"))
            if not (os.path.exists(obj) and _read(obj + ".hash") == stamp):
                ok, out = _run([cxx, *flags, *self.includes, "-c", os.path.join(self.cpp, "src", source), "-o", obj])
                if not ok:
                    raise RuntimeError(f"cannot compile {source}:\n{out}")
                _write(obj + ".hash", stamp)
            self.objects.append(obj)

    def build(self, game, logic, data, data_dir):
        dirs = {kind: os.path.join(self.sources, kind, version) for kind, version in (("logic", logic), ("data", data), ("server", logic))}
        binary = os.path.join(self.bin_dir, f"{game}_{logic}_{data}")
        inputs = [f for d in dirs.values() for f in _files(d, (".h",))]
        stamp = _hash_files(self.framework + inputs, self.cxx + " ".join(self.flags) + logic + data)
        if not (os.path.exists(binary) and _read(binary + ".hash") == stamp):
            stage = os.path.join(self.stage_root, f"{logic}__{data}")
            shutil.rmtree(stage, ignore_errors=True)
            for kind, folder in dirs.items():
                shutil.copytree(folder, os.path.join(stage, kind)) if os.path.isdir(folder) else os.makedirs(os.path.join(stage, kind))
            ok, out = _run([self.cxx, *self.flags, f'-DLOGIC_VERSION="{logic}"', f'-DDATA_VERSION="{data}"', f"-I{stage}", *self.includes,
                            os.path.join(self.cpp, "src", "main.cpp"), *self.objects, "-o", binary])
            if not ok:
                return None, out
            _write(binary + ".hash", stamp)
        return [binary, "--dataVersion", data, "--dataDir", data_dir], None


class _Java:
    """The classes of a pair: ledger/java/src with the generated Java of the logic, data and server rules."""

    def __init__(self, repo_root, sources, build_dir, javac="javac", java="java"):
        self.runtime = os.path.join(repo_root, "ledger", "java", "src")
        self.sources, self.javac, self.java = sources, javac, java
        self.classes_root = os.path.join(build_dir, "java")
        os.makedirs(self.classes_root, exist_ok=True)

    def build(self, game, logic, data, data_dir):
        dirs = [os.path.join(self.sources, "logic", logic), os.path.join(self.sources, "data", data), os.path.join(self.sources, "server", logic)]
        sources = _files(self.runtime, (".java",)) + [f for d in dirs for f in _files(d, (".java",))]
        classes = os.path.join(self.classes_root, f"{game}_{logic}_{data}")
        stamp = _hash_files(sources, self.javac + logic + data)
        if not (os.path.isdir(classes) and _read(classes + ".hash") == stamp):
            shutil.rmtree(classes, ignore_errors=True)
            ok, out = _run([self.javac, "-nowarn", "-encoding", "UTF-8", "-d", classes, *sources])
            if not ok:
                return None, out
            _write(classes + ".hash", stamp)
        return [self.java, "-XX:+UseSerialGC", "-XX:TieredStopAtLevel=1", "-cp", classes, "ledger.Worker",
                "--logicVersion", logic, "--dataVersion", data, "--dataDir", data_dir], None


class _Python:
    """ledger/python/worker.py on the generated modules (nothing to compile)."""

    def __init__(self, repo_root, sources, python=None):
        self.worker = os.path.join(repo_root, "ledger", "python", "worker.py")
        self.sources, self.python = sources, python or sys.executable

    def build(self, game, logic, data, data_dir):
        folders = []
        for kind, version in (("logic", logic), ("data", data), ("server", logic)):
            folders += [f"--{kind}", os.path.join(self.sources, kind, version)]
        return [self.python, self.worker, *folders, "--logicVersion", logic, "--dataVersion", data, "--dataDir", data_dir], None


def build(repo_root, game_dir, build_dir, runtime="cpp", cxx="c++", flags=("-std=c++17", "-O2"), jobs=None, log=print):
    if runtime not in RUNTIMES:
        raise RuntimeError(f"unknown runtime {runtime}: expected one of {RUNTIMES}")
    sources = os.path.join(game_dir, "generated", runtime)
    logic_versions = _list_dirs(os.path.join(sources, "logic"))
    data_versions = _list_dirs(os.path.join(sources, "data"))
    if not logic_versions or not data_versions:
        raise RuntimeError(f"{sources} needs at least one logic/<version> and one data/<id> folder: "
                           f"run ./build_models.sh --pathToGameLogic {game_dir} --{runtime}")

    game = os.path.basename(os.path.normpath(game_dir)).removeprefix("game_")
    build_dir = os.path.join(build_dir, runtime)
    data_out = os.path.join(build_dir, "data")
    os.makedirs(data_out, exist_ok=True)
    if runtime == "cpp":
        builder = _Cpp(repo_root, sources, build_dir, cxx, flags)
    elif runtime == "java":
        builder = _Java(repo_root, sources, build_dir)
    else:
        builder = _Python(repo_root, sources)

    workers, errors = {}, {}
    pairs = [(l, d) for l in logic_versions for d in data_versions]
    with concurrent.futures.ThreadPoolExecutor(jobs or os.cpu_count() or 2) as pool:
        for (logic, data), (command, error) in zip(pairs, pool.map(lambda p: builder.build(game, p[0], p[1], data_out), pairs)):
            if command:
                workers[(logic, data)] = command
            else:
                errors[(logic, data)] = error
                log(f"[build] {logic} + {data} does not build, it will not be available:\n{error}")

    def describe(pair):
        """The worker's --info, and the data JSON made from the data's defaults (--dumpData)."""
        command = workers[pair]
        ok, info = _run(command + ["--info"])
        ok_data, data_json = _run(command + ["--dumpData"])
        return pair, (json.loads(info) if ok else None), (data_json.strip() if ok_data else None), info if not ok else data_json

    info = {}
    with concurrent.futures.ThreadPoolExecutor(jobs or os.cpu_count() or 2) as pool:
        for pair, pair_info, data_json, output in pool.map(describe, list(workers)):
            if pair_info is None or data_json is None:
                errors[pair] = output
                del workers[pair]
                log(f"[build] the worker of {pair[0]} + {pair[1]} does not start, it will not be available:\n{output}")
                continue
            info[pair] = pair_info
            _write(os.path.join(data_out, pair[1] + ".json"), data_json)

    log(f"[build] {len(workers)} {runtime} workers for logic {logic_versions} x data {data_versions}")
    return Catalog(runtime, logic_versions, data_versions, workers, info, data_out, errors)
