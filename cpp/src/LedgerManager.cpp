#include "ledger/LedgerManager.h"
#include "ledger/LedgerCommand.h"

LedgerManager::LedgerManager()
	: m_nextID(1)
    , m_maxAcceptedTimestamp(UINT64_MAX - 1)
{
    
}

LedgerManager::~LedgerManager()
{

}

bool LedgerManager::InitializeFromSerializedString(const std::string& serializedString)
{
    
    return false;
}

LedgerManager::IssueResult LedgerManager::IssueCommandEx(std::shared_ptr<LedgerCommand> command, uint64_t timestamp, int64_t expectedSequenceNumber)
{
    // Null checks first: the model is dereferenced below.
    if (command == nullptr || m_model == nullptr)
    {
        return IssueResult::RejectedNoModel;
    }

    if (command->GetModelID() != m_model->GetModelID())
    {
        return IssueResult::RejectedModelMismatch;
    }

    if (timestamp < m_model->GetTimestamp())
    {
        return IssueResult::RejectedTimestampRegression;
    }

    if (timestamp > m_maxAcceptedTimestamp || timestamp == UINT64_MAX)
    {
        return IssueResult::RejectedTimestampTooLarge;
    }

    const int64_t sequenceNumber = static_cast<int64_t>(m_model->GetTotalCommandsExecuted());

    if (expectedSequenceNumber != -1 && expectedSequenceNumber != sequenceNumber)
    {
        return IssueResult::RejectedSequenceMismatch;
    }

    command->SetTimestamp(timestamp);
    command->SetSequenceNumber(sequenceNumber);

    bool result = command->Execute(m_model, timestamp, sequenceNumber);

    // From here on the command is part of the ledger, whether it succeeded or not.
    m_model->IncreaseCommandsExecutedCount();

    if (result)
    {
        m_model->SetTimestamp(timestamp);
    }

    return result ? IssueResult::Executed : IssueResult::Failed;
}

bool LedgerManager::IssueCommand(std::shared_ptr<LedgerCommand> command, uint64_t timestamp)
{
    return IssueCommandEx(command, timestamp) == IssueResult::Executed;
}

std::shared_ptr<const LedgerModel> LedgerManager::GetModel(unsigned int modelID) const
{
    if (m_models.count(modelID) > 0)
    {
        auto model = m_models.at(modelID);
        return model;
    }
    
    return nullptr;
}

template <class T>
std::shared_ptr<T> LedgerManager::CreateModelFromSerializedString(const std::string& serializedString)
{
	std::shared_ptr<T> model = std::make_shared<T>();
	model->Deserialize(serializedString);

	unsigned int modelID = model->GetModelID();
	if (m_models.count(modelID) == 0)
	{
		m_models[modelID] = model;

		if (modelID > m_nextID)
		{
			m_nextID = modelID + 1;
		}
		return model;
	}

	return nullptr;

}

template <class T>
std::shared_ptr<T> LedgerManager::CreateNewModel()
{
	std::shared_ptr<T> model = std::make_shared<T>();

	if (m_models.count(m_nextID) > 0)
	{
        int maxID = m_models.rbegin()->first;
		m_nextID = maxID + 1;
	}
	
	model->SetModelID(m_nextID);
	m_models[m_nextID] = model;
	m_nextID++;

	return model;
}

bool LedgerManager::ReleaseModel(std::shared_ptr<LedgerModel> model)
{
	int modelID = model->GetModelID();

	if (m_models.count(modelID) == 0)
	{
		// Fallback case, could not find model id in map, traverse it to find the object

		modelID = 0;

		for (auto entry : m_models)
		{
			if (entry.second == model)
			{
				modelID = entry.first;
				break;
			}
		}

	}

	if (modelID > 0)
	{
		m_models[modelID] = nullptr;

		m_nextID = modelID;
		return true;
	}
	

	return false;
}
