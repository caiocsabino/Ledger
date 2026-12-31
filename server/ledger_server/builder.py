"""Builds one game binary per (game logic version, data version) pair and the data JSONs, at server launch.

    <game>/logic/<version>/   player.h, chess.h, ...   (included as logic/...)
    <game>/data/<id>/         one header with the data class (included as data/<DataClass>.h)

Binaries are only rebuilt when one of their inputs changed."""

import concurrent.futures
import hashlib
import os
import shutil
import subprocess
from dataclasses import dataclass, field

FRAMEWORK_SOURCES = ["LedgerManager.cpp", "LedgerModel.cpp", "LedgerJson.cpp", "LineSocket.cpp"]


def version_key(name):
    """1.10.0 sorts after 1.9.0; names that are not numbers sort by text."""
    parts = name.replace("_", ".").split(".")
    return tuple((0, int(p), "") if p.isdigit() else (1, 0, p) for p in parts)


@dataclass
class Catalog:
    logic_versions: list          # oldest first
    data_versions: list           # oldest first
    binaries: dict                # (logic, data) -> path
    data_dir: str                 # <data id>.json files
    errors: dict = field(default_factory=dict)  # (logic, data) -> compiler output

    @property
    def latest_logic(self):
        return self.logic_versions[-1]

    def has(self, logic, data):
        return (logic, data) in self.binaries

    def data_json(self, data):
        with open(os.path.join(self.data_dir, data + ".json"), encoding="utf-8") as f:
            return f.read()


def _list_dirs(path):
    return sorted((d for d in os.listdir(path) if os.path.isdir(os.path.join(path, d))), key=version_key)


def _hash_files(paths, extra=""):
    digest = hashlib.sha256(extra.encode())
    for path in sorted(paths):
        digest.update(path.encode())
        with open(path, "rb") as f:
            digest.update(f.read())
    return digest.hexdigest()


def _headers(directory):
    return [os.path.join(directory, f) for f in sorted(os.listdir(directory)) if f.endswith((".h", ".hpp"))]


def _data_header(data_dir):
    headers = _headers(data_dir)
    if len(headers) != 1:
        raise RuntimeError(f"{data_dir} must contain exactly one header, found {len(headers)}")
    return headers[0]


def build(repo_root, game_dir, build_dir, cxx="c++", flags=("-std=c++17", "-O2"), jobs=None, log=print):
    cpp = os.path.join(repo_root, "cpp")
    includes = [os.path.join(cpp, "include"), os.path.join(cpp, "src"), os.path.join(repo_root, "externals", "cpp2json")]
    cpp2json_header = os.path.join(repo_root, "externals", "cpp2json", "cpp2json.h")
    if not os.path.exists(cpp2json_header):
        raise RuntimeError("externals/cpp2json/cpp2json.h is missing: run git submodule update --init")
    framework_inputs = _headers(os.path.join(cpp, "include", "ledger")) + _headers(os.path.join(cpp, "src")) + \
        [os.path.join(cpp, "src", "main.cpp"), cpp2json_header] + [os.path.join(cpp, "src", s) for s in FRAMEWORK_SOURCES]

    logic_versions = _list_dirs(os.path.join(game_dir, "logic"))
    data_versions = _list_dirs(os.path.join(game_dir, "data"))
    if not logic_versions or not data_versions:
        raise RuntimeError(f"{game_dir} needs at least one logic/<version> and one data/<id> folder")

    game = os.path.basename(os.path.normpath(game_dir))
    bin_dir, obj_dir, stage_root, data_out = (os.path.join(build_dir, d) for d in ("bin", "obj", "stage", "data"))
    for d in (bin_dir, obj_dir, stage_root, data_out):
        os.makedirs(d, exist_ok=True)
    include_flags = [f"-I{p}" for p in includes]

    def run(cmd):
        done = subprocess.run(cmd, capture_output=True, text=True)
        return done.returncode == 0, done.stdout + done.stderr

    # framework objects are the same for every binary: compile them once
    objects = []
    for source in FRAMEWORK_SOURCES:
        obj = os.path.join(obj_dir, source.replace(".cpp", ".o"))
        stamp = _hash_files(framework_inputs, cxx + " ".join(flags))
        if not (os.path.exists(obj) and _read(obj + ".hash") == stamp):
            ok, out = run([cxx, *flags, *include_flags, "-c", os.path.join(cpp, "src", source), "-o", obj])
            if not ok:
                raise RuntimeError(f"cannot compile {source}:\n{out}")
            _write(obj + ".hash", stamp)
        objects.append(obj)

    def build_one(logic, data):
        logic_dir = os.path.join(game_dir, "logic", logic)
        data_header = _data_header(os.path.join(game_dir, "data", data))
        stage = os.path.join(stage_root, f"{logic}__{data}")
        shutil.rmtree(stage, ignore_errors=True)
        shutil.copytree(logic_dir, os.path.join(stage, "logic"))
        os.makedirs(os.path.join(stage, "data"))
        # the logic includes the data header by its class name, for example data/ChessData.h
        data_name = os.path.basename(data_header)
        shutil.copy(data_header, os.path.join(stage, "data", data_name[0].upper() + data_name[1:]))

        binary = os.path.join(bin_dir, f"{game}_{logic}_{data}")
        stamp = _hash_files(framework_inputs + _headers(logic_dir) + [data_header], cxx + " ".join(flags) + logic + data)
        if os.path.exists(binary) and _read(binary + ".hash") == stamp:
            return logic, data, binary, None
        cmd = [cxx, *flags, f'-DLOGIC_VERSION="{logic}"', f'-DDATA_VERSION="{data}"', f"-I{stage}", *include_flags,
               os.path.join(cpp, "src", "main.cpp"), *objects, "-o", binary]
        ok, out = run(cmd)
        if not ok:
            return logic, data, None, out
        _write(binary + ".hash", stamp)
        return logic, data, binary, None

    binaries, errors = {}, {}
    pairs = [(l, d) for l in logic_versions for d in data_versions]
    with concurrent.futures.ThreadPoolExecutor(jobs or os.cpu_count() or 2) as pool:
        for logic, data, binary, error in pool.map(lambda p: build_one(*p), pairs):
            if binary:
                binaries[(logic, data)] = binary
            else:
                errors[(logic, data)] = error
                log(f"[build] {logic} + {data} does not compile, it will not be available:\n{error}")

    # the data JSON is made from the data header's defaults by any binary built with it
    for data in data_versions:
        binary = next((b for (l, d), b in binaries.items() if d == data), None)
        if binary is None:
            continue
        ok, out = run([binary, "--dumpData"])
        if not ok:
            raise RuntimeError(f"cannot create the JSON of data {data}: {out}")
        _write(os.path.join(data_out, data + ".json"), out.strip())

    log(f"[build] {len(binaries)} binaries for logic {logic_versions} x data {data_versions}")
    return Catalog(logic_versions, data_versions, binaries, data_out, errors)


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def _write(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
