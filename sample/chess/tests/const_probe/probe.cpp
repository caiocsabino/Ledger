// Must NOT compile: a client only holds shared_ptr<const ChessModel>; mutators are private/non-const.
#include "chess_gen.h"
void probe(std::shared_ptr<const chess::ChessModel> v) { v->playMove(0, 0); }
