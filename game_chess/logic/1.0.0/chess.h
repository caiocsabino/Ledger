#pragma once

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerModel.h"
#include "data/ChessData.h"

#include <array>
#include <cstdint>
#include <memory>
#include <string>
#include <vector>

class ChessModel : public LedgerModel
{
private:
using Board = std::array<uint32_t, 64>;

Board m_board = {};

public:

enum Types
{
	PAWN = 1,
	BISHOP = 2,
	ROOK = 3,
	KNIGHT = 4,
	QUEEN = 5,
	KING = 6
};

enum GameState
{
	GAME_ONGOING = 0,
	WHITE_WIN = 1,
	WHITE_LOSE = 2,
	STALE_MATE = 3,
	DRAW_INSUFFICIENT_MATERIAL = 4,
	DRAW_FIFTY_MOVES = 5,
	DRAW_REPETITION = 6,
};

void SetData(std::unique_ptr<ChessData> data)
{
	m_data = std::move(data);
}

private:

const static int NO_CELL = 64;

uint32_t totalMoves = 0;

std::unique_ptr<ChessData> m_data = nullptr;

// cell jumped over by the pawn that just moved 2 cells, NO_CELL if the last move was something else
uint32_t enPassantIndex = NO_CELL;

// used for castling, a rook that was taken also counts as moved
bool hasWhiteKingMoved = false;
bool hasWhiteLeftRookMoved = false;
bool hasWhiteRightRookMoved = false;
bool hasBlackKingMoved = false;
bool hasBlackLeftRookMoved = false;
bool hasBlackRightRookMoved = false;

// every position since the last pawn move or taken piece (including the current one), used for the draw rules
std::vector<std::string> positionHistory = {};

CPP2JSON_BASES(LedgerModel)
CPP2JSON_FIELDS(m_board, totalMoves, enPassantIndex,
	hasWhiteKingMoved, hasWhiteLeftRookMoved, hasWhiteRightRookMoved,
	hasBlackKingMoved, hasBlackLeftRookMoved, hasBlackRightRookMoved,
	positionHistory)

const static int DIVIDER = 100;

void initBoard()
{
	for (uint32_t i = 0; i < 64; ++i)
	{
		m_board[i] = 0;
	}

	m_board[indexFrom(0,0)] = ROOK; 
	m_board[indexFrom(0,1)] = KNIGHT; 
	m_board[indexFrom(0,2)] = BISHOP; 
	m_board[indexFrom(0,3)] = QUEEN; 
	m_board[indexFrom(0,4)] = KING; 
	m_board[indexFrom(0,5)] = BISHOP; 
	m_board[indexFrom(0,6)] = KNIGHT; 
	m_board[indexFrom(0,7)] = ROOK; 
	m_board[indexFrom(1,0)] = PAWN; 
	m_board[indexFrom(1,1)] = PAWN; 
	m_board[indexFrom(1,2)] = PAWN; 
	m_board[indexFrom(1,3)] = PAWN; 
	m_board[indexFrom(1,4)] = PAWN; 
	m_board[indexFrom(1,5)] = PAWN; 
	m_board[indexFrom(1,6)] = PAWN; 
	m_board[indexFrom(1,7)] = PAWN; 

	m_board[indexFrom(7,0)] = DIVIDER + ROOK; 
	m_board[indexFrom(7,1)] = DIVIDER + KNIGHT; 
	m_board[indexFrom(7,2)] = DIVIDER + BISHOP; 
	m_board[indexFrom(7,3)] = DIVIDER + QUEEN; 
	m_board[indexFrom(7,4)] = DIVIDER + KING; 
	m_board[indexFrom(7,5)] = DIVIDER + BISHOP; 
	m_board[indexFrom(7,6)] = DIVIDER + KNIGHT; 
	m_board[indexFrom(7,7)] = DIVIDER + ROOK; 
	m_board[indexFrom(6,0)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,1)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,2)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,3)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,4)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,5)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,6)] = DIVIDER + PAWN; 
	m_board[indexFrom(6,7)] = DIVIDER + PAWN; 
}

uint32_t indexFrom(uint32_t row, uint32_t col) const
{
	return row * 8 + col;
}

uint32_t rowFromIndex(uint32_t index) const
{
	return index / 8;
}

uint32_t colFromIndex(uint32_t index) const
{
	return index % 8;
}

// moves the piece and, if it is an en passant, also removes the pawn that was overtaken
void movePiece(Board& board, uint32_t moverIndex, uint32_t targetIndex) const
{
	bool isPawn = board[moverIndex] == PAWN || board[moverIndex] == DIVIDER + PAWN;
	bool isChangingCol = colFromIndex(moverIndex) != colFromIndex(targetIndex);

	if (isPawn && isChangingCol && board[targetIndex] == 0)
	{
		board[indexFrom(rowFromIndex(moverIndex), colFromIndex(targetIndex))] = 0;
	}

	board[targetIndex] = board[moverIndex];
	board[moverIndex] = 0;
}

// en passant only makes a position different if a pawn can really do it
bool isEnPassantPossible() const
{
	if (enPassantIndex == NO_CELL || !m_data->PawnSkipFirstTileAllowed) return false;

	bool whiteTurn = totalMoves % 2 == 0;

	for (const auto& position : getPositions(whiteTurn, m_board))
	{
		if (m_board[position] != PAWN && m_board[position] != DIVIDER + PAWN) continue;
		if (!isPossibleToReachIncludingTaking(position, enPassantIndex, whiteTurn, m_board)) continue;

		auto newBoard = m_board;
		movePiece(newBoard, position, enPassantIndex);

		if (!isKingInCheck(whiteTurn, newBoard)) return true;
	}

	return false;
}

// 2 positions are the same if the pieces, the turn, the castling rights and the en passant are the same
std::string getPositionKey() const
{
	const std::string whitePieces = ".PBRNQK";
	const std::string blackPieces = ".pbrnqk";

	std::string key = "";

	for (uint32_t i = 0; i < 64; ++i)
	{
		key += m_board[i] > DIVIDER ? blackPieces[m_board[i] - DIVIDER] : whitePieces[m_board[i]];
	}

	key += totalMoves % 2 == 0 ? " w " : " b ";

	if (!hasWhiteKingMoved && !hasWhiteRightRookMoved) key += "K";
	if (!hasWhiteKingMoved && !hasWhiteLeftRookMoved) key += "Q";
	if (!hasBlackKingMoved && !hasBlackRightRookMoved) key += "k";
	if (!hasBlackKingMoved && !hasBlackLeftRookMoved) key += "q";

	if (isEnPassantPossible()) key += " " + std::to_string(enPassantIndex);

	return key;
}

// true if no sequence of moves can end in checkmate: only kings, plus 1 knight or bishops that are all on the same cell color
bool isMaterialInsufficient() const
{
	uint32_t knights = 0;
	uint32_t lightBishops = 0;
	uint32_t darkBishops = 0;

	for (uint32_t i = 0; i < 64; ++i)
	{
		uint32_t type = m_board[i] > DIVIDER ? m_board[i] - DIVIDER : m_board[i];

		if (type == PAWN || type == ROOK || type == QUEEN) return false;

		bool isLightCell = (rowFromIndex(i) + colFromIndex(i)) % 2 == 1;

		if (type == KNIGHT) knights++;
		if (type == BISHOP && isLightCell) lightBishops++;
		if (type == BISHOP && !isLightCell) darkBishops++;
	}

	if (knights > 0) return knights == 1 && lightBishops == 0 && darkBishops == 0;

	return lightBishops == 0 || darkBishops == 0;
}

// the draws that can happen while there are still legal moves, GAME_ONGOING if there is none
GameState getDrawState() const
{
	if (isMaterialInsufficient()) return DRAW_INSUFFICIENT_MATERIAL;

	// 50 moves of each player without a pawn move or a taken piece (the first position is the one before them)
	if (positionHistory.size() > 100) return DRAW_FIFTY_MOVES;

	uint32_t repetitions = 0;

	for (const auto& position : positionHistory)
	{
		if (position == positionHistory.back()) repetitions++;
	}

	return repetitions >= 3 ? DRAW_REPETITION : GAME_ONGOING;
}

public:

ChessModel()
{
	initBoard();
	positionHistory.push_back(getPositionKey());
}

bool isWhitePlaying() const
{
	return totalMoves % 2 == 0;
}

LEDGER_JSON_METHODS()

bool canMove(uint32_t moverIndex, uint32_t targetIndex) const
{
	if (moverIndex >= 64 || targetIndex >= 64) return false;

	GameState gameState = GAME_ONGOING;
	if (isGameFinished(gameState)) return false;

	bool whiteTurn = totalMoves % 2 == 0;
	bool whiteMoving = m_board[moverIndex] < DIVIDER;

	if ((whiteTurn && !whiteMoving) || (!whiteTurn && whiteMoving)) return false;

	bool isTargetEmpty = m_board[targetIndex] == 0;
	bool isTargetOccupiedByEnemy = whiteTurn ? m_board[targetIndex] >= DIVIDER : m_board[targetIndex] < DIVIDER;

	if (!isTargetEmpty && !isTargetOccupiedByEnemy) return false;
	
	if (!isPossibleToReachIncludingTaking(moverIndex, targetIndex, whiteTurn, m_board)) return false;
	
	uint32_t moverType = whiteTurn ? m_board[moverIndex] : m_board[moverIndex] - DIVIDER ; 

	auto newBoard = m_board;

	movePiece(newBoard, moverIndex, targetIndex);

	bool doesPlayerGetInCheckAfterMove = isKingInCheck(whiteTurn, newBoard);

	return !doesPlayerGetInCheckAfterMove;
}

std::vector<int32_t> getPossibleNewPositions(uint32_t candidateIndex, bool isWhiteTurn, const Board& board) const
{
	std::vector<int32_t> positions = {};

	for (uint32_t i = 0; i < 64; i++)
	{
		if (isPossibleToReachIncludingTaking(candidateIndex, i, isWhiteTurn, board)) positions.push_back(i);
	}

	return positions;
}

std::vector<int32_t> getPositions(bool isWhiteTurn, const Board& board) const
{
	std::vector<int32_t> positions = {};


	for (uint32_t i = 0; i < 64; i++)
	{
		if (isWhiteTurn && board[i] > 0 && board[i] < DIVIDER)
		{
			positions.push_back(i);
		}
		else if (!isWhiteTurn && board[i] > DIVIDER)
		{
			positions.push_back(i);
		}
	}

	return positions;
}

// used to see if a check is in place
bool isPossibleToReachIncludingTaking(uint32_t moverIndex, uint32_t targetIndex, bool isWhiteTurn, const Board& board) const
{
	if (moverIndex == targetIndex) return false;
	uint32_t moverType = isWhiteTurn ? board[moverIndex] : board[moverIndex] - DIVIDER ; 

	if (moverType == PAWN)
	{
		uint32_t row = rowFromIndex(moverIndex);
		uint32_t col = colFromIndex(moverIndex);


		if (isWhiteTurn)
		{
			bool canMoveOneCel = (targetIndex == moverIndex + 8) && board[moverIndex+8] == 0;
			bool canMoveTwoCels = m_data->PawnSkipFirstTileAllowed && row == 1 && (targetIndex == moverIndex + 16) && board[moverIndex+8] == 0 && board[moverIndex+16] == 0;
			bool canOvertakeLeft = col > 0 && (targetIndex == moverIndex + 7) && board[moverIndex+7] > DIVIDER;
			bool canOvertakeRight = col < 7 && (targetIndex == moverIndex + 9) && board[moverIndex+9] > DIVIDER;
			bool canEnPassantLeft = row == 4 && col > 0 && (targetIndex == moverIndex + 7) && targetIndex == enPassantIndex && board[targetIndex] == 0;
			bool canEnPassantRight = row == 4 && col < 7 && (targetIndex == moverIndex + 9) && targetIndex == enPassantIndex && board[targetIndex] == 0;
			return canMoveOneCel || canMoveTwoCels || canOvertakeLeft || canOvertakeRight || canEnPassantLeft || canEnPassantRight;
		}
		else
		{
			bool canMoveOneCel = (targetIndex == moverIndex - 8) && board[moverIndex-8] == 0;
			bool canMoveTwoCels = m_data->PawnSkipFirstTileAllowed && row == 6 && (targetIndex == moverIndex - 16) && board[moverIndex-8] == 0 && board[moverIndex-16] == 0;
			bool canOvertakeLeft = col < 7 && (targetIndex == moverIndex - 7) && board[moverIndex-7] > 0 && board[moverIndex-7] < DIVIDER;
			bool canOvertakeRight = col > 0 && (targetIndex == moverIndex - 9) && board[moverIndex-9] > 0 && board[moverIndex-9] < DIVIDER;
			bool canEnPassantLeft = row == 3 && col < 7 && (targetIndex == moverIndex - 7) && targetIndex == enPassantIndex && board[targetIndex] == 0;
			bool canEnPassantRight = row == 3 && col > 0 && (targetIndex == moverIndex - 9) && targetIndex == enPassantIndex && board[targetIndex] == 0;
			return canMoveOneCel || canMoveTwoCels || canOvertakeLeft || canOvertakeRight || canEnPassantLeft || canEnPassantRight;
		}
	}
	else if (moverType == BISHOP)
	{
		int32_t startRow = rowFromIndex(moverIndex);
		int32_t startCol = colFromIndex(moverIndex);

		bool rowDirection = (int32_t)rowFromIndex(targetIndex) > startRow;
		bool colDirection = (int32_t)colFromIndex(targetIndex) > startCol;

		int32_t currentRow = startRow;
		int32_t currentCol = startCol;
		
		while (true)
		{
			int32_t newRow = currentRow + (rowDirection ? 1 : -1);
			int32_t newCol = currentCol + (colDirection ? 1 : -1);

			if (newRow < 0 || newCol < 0 || newRow >= 8 || newCol >= 8) return false;

			uint32_t newIndex = indexFrom(newRow, newCol);

			currentRow = newRow;
			currentCol = newCol;

			if (newIndex == targetIndex) 
			{
				if (isWhiteTurn && (board[newIndex] > DIVIDER || board[newIndex] == 0))
				{
					return true;
				}
				else if (!isWhiteTurn && board[newIndex] < DIVIDER)
				{
					return true;
				}
			}
			else
			{
				if (board[newIndex] > 0) return false;
			}
		}
	}
	else if (moverType == ROOK)
	{
		int32_t currentRow = rowFromIndex(moverIndex);
		int32_t currentCol = colFromIndex(moverIndex);
		int32_t targetRow = rowFromIndex(targetIndex);
		int32_t targetCol = colFromIndex(targetIndex);

		if (currentRow != targetRow && currentCol != targetCol) return false;

		int32_t rowStep = targetRow == currentRow ? 0 : (targetRow > currentRow ? 1 : -1);
		int32_t colStep = targetCol == currentCol ? 0 : (targetCol > currentCol ? 1 : -1);

		while (true)
		{
			currentRow += rowStep;
			currentCol += colStep;
			uint32_t newIndex = indexFrom(currentRow, currentCol);

			if (newIndex == targetIndex)
			{
				return isWhiteTurn ? (board[newIndex] > DIVIDER || board[newIndex] == 0) : board[newIndex] < DIVIDER;
			}

			if (board[newIndex] > 0) return false;
		}
	}
	else if (moverType == KNIGHT)
	{
		int32_t rowDiff = (int32_t)rowFromIndex(targetIndex) - (int32_t)rowFromIndex(moverIndex);
		int32_t colDiff = (int32_t)colFromIndex(targetIndex) - (int32_t)colFromIndex(moverIndex);

		// 2 cells in one axis and 1 in the other
		if (rowDiff * rowDiff + colDiff * colDiff != 5) return false;

		return isWhiteTurn ? (board[targetIndex] > DIVIDER || board[targetIndex] == 0) : board[targetIndex] < DIVIDER;
	}
	else if (moverType == QUEEN)
	{
		int32_t currentRow = rowFromIndex(moverIndex);
		int32_t currentCol = colFromIndex(moverIndex);
		int32_t rowDiff = (int32_t)rowFromIndex(targetIndex) - currentRow;
		int32_t colDiff = (int32_t)colFromIndex(targetIndex) - currentCol;

		bool isStraight = rowDiff == 0 || colDiff == 0;
		bool isDiagonal = rowDiff == colDiff || rowDiff == -colDiff;

		if (!isStraight && !isDiagonal) return false;

		int32_t rowStep = rowDiff == 0 ? 0 : (rowDiff > 0 ? 1 : -1);
		int32_t colStep = colDiff == 0 ? 0 : (colDiff > 0 ? 1 : -1);

		while (true)
		{
			currentRow += rowStep;
			currentCol += colStep;
			uint32_t newIndex = indexFrom(currentRow, currentCol);

			if (newIndex == targetIndex)
			{
				return isWhiteTurn ? (board[newIndex] > DIVIDER || board[newIndex] == 0) : board[newIndex] < DIVIDER;
			}

			if (board[newIndex] > 0) return false;
		}
	}
	else if (moverType == KING)
	{
		int32_t rowDiff = (int32_t)rowFromIndex(targetIndex) - (int32_t)rowFromIndex(moverIndex);
		int32_t colDiff = (int32_t)colFromIndex(targetIndex) - (int32_t)colFromIndex(moverIndex);

		// castle: 2 cells sideways from the start cell, towards a rook in its corner, with nothing in between
		int32_t startRow = isWhiteTurn ? 0 : 7;
		int32_t startCol = 4;
		bool isOnStartCell = moverIndex == indexFrom(startRow, startCol);

		if (m_data->CastleAllowed && isOnStartCell && rowDiff == 0 && (colDiff == 2 || colDiff == -2))
		{
			int32_t colStep = colDiff > 0 ? 1 : -1;
			int32_t rookCol = colDiff > 0 ? 7 : 0;
			uint32_t ownRook = isWhiteTurn ? ROOK : DIVIDER + ROOK;

			bool hasKingMoved = isWhiteTurn ? hasWhiteKingMoved : hasBlackKingMoved;
			bool hasLeftRookMoved = isWhiteTurn ? hasWhiteLeftRookMoved : hasBlackLeftRookMoved;
			bool hasRightRookMoved = isWhiteTurn ? hasWhiteRightRookMoved : hasBlackRightRookMoved;

			if (hasKingMoved || (colDiff > 0 ? hasRightRookMoved : hasLeftRookMoved)) return false;

			if (board[indexFrom(startRow, rookCol)] != ownRook) return false;

			for (int32_t col = startCol + colStep; col != rookCol; col += colStep)
			{
				if (board[indexFrom(startRow, col)] > 0) return false;
			}

			// not allowed while in check or passing through an attacked cell (canMove checks the cell where it lands)
			if (isKingInCheck(isWhiteTurn, board)) return false;

			auto newBoard = board;
			movePiece(newBoard, moverIndex, indexFrom(startRow, startCol + colStep));

			if (isKingInCheck(isWhiteTurn, newBoard)) return false;

			return true;
		}

		// 1 cell in any direction
		if (rowDiff < -1 || rowDiff > 1 || colDiff < -1 || colDiff > 1) return false;

		return isWhiteTurn ? (board[targetIndex] > DIVIDER || board[targetIndex] == 0) : board[targetIndex] < DIVIDER;
	}

	return false;
}

// promotionType is only used when a pawn reaches the last row
bool applyMove(uint32_t moverIndex, uint32_t targetIndex, uint32_t promotionType = QUEEN)
{
	if (!canMove(moverIndex, targetIndex)) return false;

	bool isPawn = m_board[moverIndex] == PAWN || m_board[moverIndex] == DIVIDER + PAWN;
	bool isPromotion = isPawn && (rowFromIndex(targetIndex) == 0 || rowFromIndex(targetIndex) == 7);
	bool isValidPromotionType = promotionType == BISHOP || promotionType == ROOK || promotionType == KNIGHT || promotionType == QUEEN;

	if (isPromotion && !isValidPromotionType) return false;

	bool isTaking = m_board[targetIndex] != 0;

	movePiece(m_board, moverIndex, targetIndex);

	// castle: canMove already validated it, a king only moves 2 cells sideways when castling
	uint32_t movedPiece = m_board[targetIndex];
	bool isKing = movedPiece == KING || movedPiece == DIVIDER + KING;
	int32_t colDiff = (int32_t)colFromIndex(targetIndex) - (int32_t)colFromIndex(moverIndex);

	if (isKing && (colDiff == 2 || colDiff == -2))
	{
		uint32_t row = rowFromIndex(moverIndex);
		uint32_t rookIndex = indexFrom(row, colDiff > 0 ? 7 : 0);
		uint32_t newRookIndex = indexFrom(row, colDiff > 0 ? 5 : 3);

		m_board[newRookIndex] = m_board[rookIndex];
		m_board[rookIndex] = 0;
	}

	if (isPromotion)
	{
		m_board[targetIndex] = movedPiece > DIVIDER ? DIVIDER + promotionType : promotionType;
	}

	// any move from or to a corner means that its original rook moved or was taken
	if (moverIndex == indexFrom(0,4)) hasWhiteKingMoved = true;
	if (moverIndex == indexFrom(0,0) || targetIndex == indexFrom(0,0)) hasWhiteLeftRookMoved = true;
	if (moverIndex == indexFrom(0,7) || targetIndex == indexFrom(0,7)) hasWhiteRightRookMoved = true;
	if (moverIndex == indexFrom(7,4)) hasBlackKingMoved = true;
	if (moverIndex == indexFrom(7,0) || targetIndex == indexFrom(7,0)) hasBlackLeftRookMoved = true;
	if (moverIndex == indexFrom(7,7) || targetIndex == indexFrom(7,7)) hasBlackRightRookMoved = true;

	bool isPawnMovingTwoCels = isPawn && (targetIndex == moverIndex + 16 || moverIndex == targetIndex + 16);
	enPassantIndex = isPawnMovingTwoCels ? (moverIndex + targetIndex) / 2 : NO_CELL;

	totalMoves++;

	// no earlier position can happen again after a pawn move or a taken piece
	if (isPawn || isTaking) positionHistory.clear();

	positionHistory.push_back(getPositionKey());

	return true;
}

bool isKingInCheck(bool isWhiteTurn, const Board& board) const
{
	auto positions = getPositions(isWhiteTurn, board);
	auto enemyPositions = getPositions(!isWhiteTurn, board);

	for (const auto& pos : positions)
	{
		uint32_t type = board[pos];

		if ((!isWhiteTurn && type == DIVIDER + KING) || (isWhiteTurn && type == KING))
		{
			for (const auto& enemyPos : enemyPositions)
			{
				if (isPossibleToReachIncludingTaking(enemyPos, pos, !isWhiteTurn, board))
				{
					return true;
				}
			}
		}
	}

	return false;
}

bool isGameFinished(GameState& outWinner) const //outWinner = true means white wins
{
	bool whiteTurn = totalMoves % 2 == 0;

	auto positions = getPositions(whiteTurn, m_board);

	for (const auto& position : positions)
	{
		auto possibleNewPositions = getPossibleNewPositions(position, whiteTurn, m_board);
		bool isKing = m_board[position] == KING || m_board[position] == DIVIDER + KING;

		for (const auto& possibleNewPosition : possibleNewPositions)
		{
			// castle: skipped, it is never the only legal move (the king could also move just 1 cell that way)
			int32_t colDiff = (int32_t)colFromIndex(possibleNewPosition) - (int32_t)colFromIndex(position);
			if (isKing && (colDiff == 2 || colDiff == -2)) continue;

			// every move is tried on a fresh copy of the board
			auto newBoard = m_board;

			movePiece(newBoard, position, possibleNewPosition);

			if (!isKingInCheck(whiteTurn, newBoard))
			{
				outWinner = getDrawState();
				return outWinner != GAME_ONGOING;
			}
		}
	}

	// no legal move left: checkmate if the king is in check, stalemate if not
	if (isKingInCheck(whiteTurn, m_board))
	{
		outWinner = whiteTurn ? WHITE_LOSE : WHITE_WIN;
	}
	else
	{
		outWinner = STALE_MATE;
	}

	return true;
}

};

class ChessMoveCommand : public LedgerCommand
{
public:

	inline static const std::string COMMAND_ID = "ChessMoveCommand";

	// used when loading the command from json
	ChessMoveCommand()
		: ChessMoveCommand(0, true, 0, 0)
	{
	}

	ChessMoveCommand(uint32_t modelID, bool whiteTurn, uint32_t moverIndex, uint32_t targetIndex, uint32_t promotionType = ChessModel::QUEEN)
		: LedgerCommand(modelID, COMMAND_ID)
		, m_whiteTurn(whiteTurn)
		, m_moverIndex(moverIndex)
		, m_targetIndex(targetIndex)
		, m_promotionType(promotionType)
	{
	}

	LEDGER_JSON_METHODS()

private:
	CPP2JSON_BASES(LedgerCommand)
	CPP2JSON_FIELDS(m_whiteTurn, m_moverIndex, m_targetIndex, m_promotionType)

	bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
	{
		auto chessModel = std::dynamic_pointer_cast<ChessModel>(model);
		if (chessModel == nullptr || chessModel->isWhitePlaying() != m_whiteTurn) return false;

		return chessModel->applyMove(m_moverIndex, m_targetIndex, m_promotionType);
	}

	bool m_whiteTurn;
	uint32_t m_moverIndex;
	uint32_t m_targetIndex;
	uint32_t m_promotionType;
};
