#pragma once

#include "ledger/LedgerCommand.h"
#include "ledger/LedgerCommandRegistry.h"
#include "ledger/LedgerManager.h"
#include "ledger/LedgerPlayerModel.h"
#include "data/ChessData.h"
#include "logic/chess.h"

#include <cstdint>
#include <map>
#include <memory>
#include <string>

// one ongoing match of this player, both players keep their own copy
struct PlayerMatch
{
	uint32_t enemyUID = 0;
	uint32_t whiteStarterUID = 0;
	uint32_t plies = 0; // moves applied so far, the next move must have this ply
	std::shared_ptr<ChessModel> chess = nullptr;

	CPP2JSON_FIELDS(enemyUID, whiteStarterUID, plies, chess)
};

class PlayerModel : public LedgerPlayerModel
{
public:

	// the data the binaries load from json and give to the model
	using DataType = ChessData;

	LEDGER_JSON_METHODS()

	// the data is not part of the player state, it is set again every time the model is created or loaded
	void SetData(std::shared_ptr<const ChessData> data)
	{
		m_data = data;

		for (auto& match : m_ongoingMatches)
		{
			match.second.chess->SetData(std::make_unique<ChessData>(*m_data));
		}
	}

	uint32_t getTotalPoints() const
	{
		return m_totalPoints;
	}

	std::shared_ptr<const ChessModel> getMatch(uint32_t matchUID) const
	{
		auto it = m_ongoingMatches.find(matchUID);
		return it == m_ongoingMatches.end() ? nullptr : it->second.chess;
	}

	// each match has a unique ID that the server created
	bool initiateMatch(uint32_t matchUID, uint32_t enemyUID, uint32_t whiteStarterUID)
	{
		if (m_ongoingMatches.count(matchUID) > 0) return false;
		if (enemyUID == GetModelID()) return false;
		if (whiteStarterUID != GetModelID() && whiteStarterUID != enemyUID) return false;

		PlayerMatch match;
		match.enemyUID = enemyUID;
		match.whiteStarterUID = whiteStarterUID;
		match.chess = std::make_shared<ChessModel>();
		match.chess->SetModelID(matchUID);
		match.chess->SetData(std::make_unique<ChessData>(*m_data));

		m_ongoingMatches[matchUID] = match;

		return true;
	}

	// moves of both players are applied here: the enemy's moves arrive through the server.
	// ply is the move's position in the match (0 = white's first move), the server checks it against its own copy
	bool applyMove(uint32_t matchUID, uint32_t ply, bool whiteTurn, uint32_t moverIndex, uint32_t targetIndex, uint32_t promotionType, uint64_t timestamp)
	{
		auto it = m_ongoingMatches.find(matchUID);
		if (it == m_ongoingMatches.end()) return false;
		if (ply != it->second.plies) return false;

		auto chess = it->second.chess;

		LedgerManager matchManager;
		matchManager.InitializeWithModel(chess);

		auto command = std::make_shared<ChessMoveCommand>(matchUID, whiteTurn, moverIndex, targetIndex, promotionType);
		if (!matchManager.IssueCommand(command, timestamp)) return false;

		it->second.plies++;

		ChessModel::GameState gameState = ChessModel::GAME_ONGOING;

		if (chess->isGameFinished(gameState))
		{
			bool isWhite = it->second.whiteStarterUID == GetModelID();

			if (gameState == ChessModel::WHITE_WIN) m_totalPoints += isWhite ? m_data->PointsForWin : m_data->PointsForLoss;
			else if (gameState == ChessModel::WHITE_LOSE) m_totalPoints += isWhite ? m_data->PointsForLoss : m_data->PointsForWin;
			else m_totalPoints += m_data->PointsForTie;

			m_ongoingMatches.erase(it);
		}

		return true;
	}

private:
	CPP2JSON_BASES(LedgerPlayerModel)
	CPP2JSON_FIELDS(m_totalPoints, m_ongoingMatches)

	uint32_t m_totalPoints = 0;

	std::map<uint32_t, PlayerMatch> m_ongoingMatches = {};

	std::shared_ptr<const ChessData> m_data = nullptr;
};

class PlayerInitiateMatchCommand : public LedgerCommand
{
public:

	inline static const std::string COMMAND_ID = "PlayerInitiateMatchCommand";

	// used when loading the command from json
	PlayerInitiateMatchCommand()
		: PlayerInitiateMatchCommand(0, 0, 0, 0)
	{
	}

	PlayerInitiateMatchCommand(uint32_t modelID, uint32_t matchUID, uint32_t enemyUID, uint32_t whiteStarterUID)
		: LedgerCommand(modelID, COMMAND_ID)
		, m_matchUID(matchUID)
		, m_enemyUID(enemyUID)
		, m_whiteStarterUID(whiteStarterUID)
	{
	}

	LEDGER_JSON_METHODS()

private:
	CPP2JSON_BASES(LedgerCommand)
	CPP2JSON_FIELDS(m_matchUID, m_enemyUID, m_whiteStarterUID)

	bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
	{
		auto playerModel = std::dynamic_pointer_cast<PlayerModel>(model);
		if (playerModel == nullptr) return false;

		return playerModel->initiateMatch(m_matchUID, m_enemyUID, m_whiteStarterUID);
	}

	uint32_t m_matchUID;
	uint32_t m_enemyUID;
	uint32_t m_whiteStarterUID;
};

LEDGER_REGISTER_COMMAND(PlayerInitiateMatchCommand)

class ApplyMoveToMatchCommand : public LedgerCommand
{
public:

	inline static const std::string COMMAND_ID = "ApplyMoveToMatchCommand";

	// used when loading the command from json
	ApplyMoveToMatchCommand()
		: ApplyMoveToMatchCommand(0, 0, 0, true, 0, 0)
	{
	}

	ApplyMoveToMatchCommand(uint32_t modelID, uint32_t matchUID, uint32_t ply, bool whiteTurn, uint32_t moverIndex, uint32_t targetIndex, uint32_t promotionType = ChessModel::QUEEN)
		: LedgerCommand(modelID, COMMAND_ID)
		, m_matchUID(matchUID)
		, m_ply(ply)
		, m_whiteTurn(whiteTurn)
		, m_moverIndex(moverIndex)
		, m_targetIndex(targetIndex)
		, m_promotionType(promotionType)
	{
	}

	LEDGER_JSON_METHODS()

private:
	CPP2JSON_BASES(LedgerCommand)
	CPP2JSON_FIELDS(m_matchUID, m_ply, m_whiteTurn, m_moverIndex, m_targetIndex, m_promotionType)

	bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) override
	{
		auto playerModel = std::dynamic_pointer_cast<PlayerModel>(model);
		if (playerModel == nullptr) return false;

		return playerModel->applyMove(m_matchUID, m_ply, m_whiteTurn, m_moverIndex, m_targetIndex, m_promotionType, timestamp);
	}

	uint32_t m_matchUID;
	uint32_t m_ply;
	bool m_whiteTurn;
	uint32_t m_moverIndex;
	uint32_t m_targetIndex;
	uint32_t m_promotionType;
};

LEDGER_REGISTER_COMMAND(ApplyMoveToMatchCommand)

// The server keeps its own copy of every match and applies each posted move to it before the enemy receives it.
// main.cpp only needs these to do that ("match" socket requests).
struct MatchReferee
{
	using Model = ChessModel;
	using MoveCommand = ChessMoveCommand;

	static void SetData(Model& match, const ChessData& data)
	{
		match.SetData(std::make_unique<ChessData>(data));
	}

	// "ongoing", "white" (white won), "black" (black won) or "draw"
	static std::string Result(const Model& match)
	{
		ChessModel::GameState gameState = ChessModel::GAME_ONGOING;

		if (!match.isGameFinished(gameState)) return "ongoing";
		if (gameState == ChessModel::WHITE_WIN) return "white";
		if (gameState == ChessModel::WHITE_LOSE) return "black";

		return "draw";
	}
};
