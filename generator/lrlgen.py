#!/usr/bin/env python3
"""lrlgen: translate an LRL rules file into C++, Java and Python sources.

usage: lrlgen.py rules.lrl [--python OUT.py] [--java OUTDIR] [--cpp OUT.h]
"""
import argparse, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from lrl_front import parse_and_check, LrlError

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("rules")
    ap.add_argument("--python"); ap.add_argument("--java"); ap.add_argument("--cpp")
    a = ap.parse_args()
    try:
        mod = parse_and_check(a.rules)
    except LrlError as ex:
        print("LRL error: %s" % ex, file=sys.stderr); return 1
    src = os.path.basename(a.rules)
    if a.python:
        import emit_python
        os.makedirs(os.path.dirname(os.path.abspath(a.python)), exist_ok=True)
        open(a.python, "w").write(emit_python.emit(mod, src))
    if a.java:
        import emit_java
        os.makedirs(a.java, exist_ok=True)
        for name, text in emit_java.emit(mod, src).items():
            path = os.path.join(a.java, name)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            open(path, "w").write(text)
    if a.cpp:
        import emit_cpp
        os.makedirs(os.path.dirname(os.path.abspath(a.cpp)), exist_ok=True)
        open(a.cpp, "w").write(emit_cpp.emit(mod, src))
    return 0

if __name__ == "__main__":
    sys.exit(main())
