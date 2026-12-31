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

bool CastleAllowed = false;
bool PawnSkipFirstTileAllowed = false;
uint32_t PointsForWin = 5;
uint32_t PointsForTie = 3;
uint32_t PointsForLoss = 1;

CPP2JSON_FIELDS(CastleAllowed, PawnSkipFirstTileAllowed, PointsForWin, PointsForTie, PointsForLoss)

};
