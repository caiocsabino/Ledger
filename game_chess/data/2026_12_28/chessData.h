#pragma once

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerModel.h"

#include <array>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

class ChessData
{

public:

bool CastleAllowed = true;
bool PawnSkipFirstTileAllowed = true;
uint32_t PointsForWin = 3;
uint32_t PointsForTie = 1;
uint32_t PointsForLoss = 0;

CPP2JSON_FIELDS(CastleAllowed, PawnSkipFirstTileAllowed, PointsForWin, PointsForTie, PointsForLoss)

};
