# Must raise AttributeError: clients only get the read-only view.
import os, sys
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(here, "..", "..", "..", "..", "python")); sys.path.insert(0, os.path.join(here, "..", "..", "build", "python"))
import chess_gen as g
from ledger import LedgerManager
m = g.create_model(1, 1000); mgr = LedgerManager(); mgr.initialize_with_model(m)
view = mgr.get_model()
try:
    view.playMove(0, 0)
except AttributeError:
    print("python: view has no mutators (ok)"); sys.exit(0)
print("python: MUTATOR REACHABLE"); sys.exit(1)
