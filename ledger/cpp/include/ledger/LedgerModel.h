#ifndef LEDGER_MODEL_H
#define LEDGER_MODEL_H

#include "ledger/LedgerJson.h"
#include "ledger/LedgerNotificationListener.h"

#include <cstdint>
#include <memory>
#include <string>
#include <vector>

class LedgerManager;
class LedgerNotification;

// Base class of every game model. Game state may only change inside LedgerCommand::Execute(), which
// only LedgerManager calls; clients and visuals hold std::shared_ptr<const Model> and use const methods.
//
// Serialisation: a concrete model declares
//     CPP2JSON_BASES(LedgerModel)
//     CPP2JSON_FIELDS(m_a, m_b, ...)
//     LEDGER_JSON_METHODS()
// The ledger header fields (m_modelID, m_timestamp, m_totalCommandsExecuted) come first in the JSON.
class LedgerModel
{
    friend class LedgerManager;

public:
    LedgerModel()
        : m_modelID(0)
        , m_timestamp(0)
        , m_totalCommandsExecuted(0)
    {
    }

    virtual ~LedgerModel() {}

    inline unsigned int GetModelID() const { return m_modelID; }

    // It is ok to be public because clients should only have access to const.
    inline void SetModelID(unsigned int modelID) { m_modelID = modelID; }
    virtual void SetTimestamp(uint64_t timestamp) { m_timestamp = timestamp; }

    inline uint64_t GetTimestamp() const { return m_timestamp; }

    void IncreaseCommandsExecutedCount() { m_totalCommandsExecuted++; }

    uint64_t GetTotalCommandsExecuted() const { return m_totalCommandsExecuted; }

    // Canonical JSON of the whole model (see LEDGER_JSON_METHODS). Used for hashing and replay checks.
    virtual std::string ToJson() const = 0;

    void AddListener(LedgerNotificationListener* listener) const;

    // Returns the removed listener, or nullptr if it was not registered.
    LedgerNotificationListener* RemoveListener(LedgerNotificationListener* listener) const;

    void ClearListeners() const;

protected:
    // For models loaded from JSON (generated code): the ledger header they were saved with.
    void RestoreLedger(uint32_t modelID, uint64_t timestamp, uint64_t totalCommandsExecuted)
    {
        m_modelID = modelID;
        m_timestamp = timestamp;
        m_totalCommandsExecuted = totalCommandsExecuted;
    }

    // The canonical JSON of the ledger header, without the closing brace: generated models append their fields.
    std::string LedgerJsonPrefix() const
    {
        return "{\"m_modelID\":" + std::to_string(m_modelID) + ",\"m_timestamp\":" + std::to_string(m_timestamp) +
               ",\"m_totalCommandsExecuted\":" + std::to_string(m_totalCommandsExecuted);
    }

    void NotifyClients(const std::string& notificationID, std::shared_ptr<const LedgerNotification> notification);

    mutable std::vector<LedgerNotificationListener*> m_listeners;

private:
    CPP2JSON_FIELDS(m_modelID, m_timestamp, m_totalCommandsExecuted)

    uint32_t m_modelID;

    uint64_t m_timestamp;

    uint64_t m_totalCommandsExecuted;
};

#endif
