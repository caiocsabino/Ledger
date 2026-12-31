#ifndef LEDGER_COMMAND_H
#define LEDGER_COMMAND_H

#include "ledger/LedgerModel.h"

#include <cstdint>
#include <memory>
#include <string>

class LedgerManager;

// Base class of every command: the only way game state is allowed to change. Execute() is private
// and only LedgerManager (a friend) calls it, after validating model id, timestamp and sequence.
//
// Serialisation: a concrete command declares
//     CPP2JSON_BASES(LedgerCommand)
//     CPP2JSON_FIELDS(m_payload, ...)        (omit when the command has no payload)
//     LEDGER_JSON_METHODS()
// The header fields (m_modelID, m_timestamp, m_sequenceNumber, m_commandID) come first in the JSON.
class LedgerCommand
{
    friend class LedgerManager;

public:
    LedgerCommand()
        : m_modelID(0)
        , m_timestamp(0)
        , m_sequenceNumber(-1)
    {
    }

    LedgerCommand(uint32_t modelID, const std::string& commandID)
        : m_modelID(modelID)
        , m_commandID(commandID)
        , m_timestamp(0)
        , m_sequenceNumber(-1)
    {
    }

    virtual ~LedgerCommand() {}

    inline const std::string& GetCommandID() const { return m_commandID; }

    inline uint32_t GetModelID() const { return m_modelID; }

    inline uint64_t GetTimestamp() const { return m_timestamp; }

    // -1 until the command has been issued.
    inline int64_t GetSequenceNumber() const { return m_sequenceNumber; }

    // Canonical JSON of the command (see LEDGER_JSON_METHODS); this is what is logged and replayed.
    virtual std::string ToJson() const = 0;

protected:
    // For commands loaded from JSON: the header they were logged with (the manager checks it when issuing).
    void RestoreHeader(uint32_t modelID, uint64_t timestamp, int64_t sequenceNumber)
    {
        m_modelID = modelID;
        m_timestamp = timestamp;
        m_sequenceNumber = sequenceNumber;
    }

    uint32_t m_modelID;

    std::string m_commandID;

private:
    CPP2JSON_FIELDS(m_modelID, m_timestamp, m_sequenceNumber, m_commandID)

    virtual bool Execute(std::shared_ptr<LedgerModel> model, uint64_t timestamp, int64_t sequenceNumber) { return false; }

    inline void SetTimestamp(uint64_t timestamp) { m_timestamp = timestamp; }

    inline void SetSequenceNumber(int64_t sequenceNumber) { m_sequenceNumber = sequenceNumber; }

    uint64_t m_timestamp;

    int64_t m_sequenceNumber;
};

#endif
