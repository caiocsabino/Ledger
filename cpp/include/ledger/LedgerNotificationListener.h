#ifndef LEDGER_NOTIFICATION_LISTENER_H
#define LEDGER_NOTIFICATION_LISTENER_H

#include <memory>
#include <string>

class LedgerNotification;

class LedgerNotificationListener
{
public:
    LedgerNotificationListener()
    {
    }

    virtual ~LedgerNotificationListener() {}

    virtual void OnLedgerEvent(const std::string& ledgerEventID, std::shared_ptr<const LedgerNotification> notification) = 0;
};

#endif
