#!/usr/bin/env python3
"""Python chess ledger server.  usage: server_main.py [--port 8082] [--allow-cheats]"""
import argparse, os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "build", "python"))
import chess_gen
from sync import Server, Policy
from service import make_http_server

ap = argparse.ArgumentParser()
ap.add_argument("--port", type=int, default=8082)
ap.add_argument("--allow-cheats", action="store_true")
a = ap.parse_args()
srv = make_http_server(Server(chess_gen, Policy(allow_cheats=a.allow_cheats)), a.port)
print("python chess server listening on %d" % a.port, flush=True)
try:
    srv.serve_forever()
except KeyboardInterrupt:
    pass
