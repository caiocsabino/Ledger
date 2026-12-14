// Must NOT compile: clients only see ChessModelView, which has no mutators.
import chess.Chess;
class Probe { static void probe(Chess.ChessModelView v) { v.playMove(0, 0); } }
