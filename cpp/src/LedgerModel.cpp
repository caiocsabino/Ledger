#include "ledger/LedgerModel.h"
#include "ledger/LedgerNotification.h"

#include <algorithm>

void LedgerModel::NotifyClients(const std::string& notificationID, std::shared_ptr<const LedgerNotification> notification)
{
    // Iterate over a copy: a listener may add or remove listeners from inside its callback.
    const std::vector<LedgerNotificationListener*> listeners = m_listeners;
    for (LedgerNotificationListener* listener : listeners)
    {
        listener->OnLedgerEvent(notificationID, notification);
    }
}

void LedgerModel::AddListener(LedgerNotificationListener* listener) const
{
    if (listener == nullptr)
    {
        return;
    }

    auto findIt = std::find(m_listeners.begin(), m_listeners.end(), listener);

    if (findIt == m_listeners.end())
    {
        m_listeners.push_back(listener);
    }
}

LedgerNotificationListener* LedgerModel::RemoveListener(LedgerNotificationListener* listener) const
{
    auto findIt = std::find(m_listeners.begin(), m_listeners.end(), listener);

    if (findIt == m_listeners.end())
    {
        return nullptr;
    }

    LedgerNotificationListener* foundListener = *findIt;

    m_listeners.erase(findIt);

    return foundListener;
}

void LedgerModel::ClearListeners() const
{
    m_listeners.clear();
}
