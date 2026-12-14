#ifndef LEDGER_NOTIFICATION_H
#define LEDGER_NOTIFICATION_H

#include "ledger/LedgerModel.h"

#include <memory>
#include <string>

// Event published by a model (from inside a command) to its listeners. Listeners only get a const model.
class LedgerNotification
{
public:
    LedgerNotification()
    {
    }

    LedgerNotification(const std::string& id, std::shared_ptr<const LedgerModel> model)
        : m_model(model)
        , m_id(id)
    {
    }

    virtual ~LedgerNotification() {}

    std::shared_ptr<const LedgerModel> GetModel() const
    {
        return m_model;
    }

    inline const std::string& GetID() const { return m_id; }

protected:
    std::shared_ptr<const LedgerModel> m_model;

    std::string m_id;
};

#endif
