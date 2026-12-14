#ifndef LEDGER_MANAGER_H
#define LEDGER_MANAGER_H

#include "ledger/LedgerModel.h"
#include <map>

class LedgerCommand;

class LedgerManager
{
public:
    LedgerManager();

    ~LedgerManager();
    
    void InitializeWithModel(std::shared_ptr<LedgerModel> model)
    {
        m_model = model;
    }
    
    const std::shared_ptr<const LedgerModel> GetModel() const
    {
        return m_model;
    }
    
    inline uint64_t GetCurrentTimestamp() const { return 0; }

    bool InitializeFromSerializedString(const std::string& serializedString);

    // Outcome of issuing a command. Only Executed and Failed consume a sequence number
    // (the command ran and must be logged/replayed); every Rejected* outcome leaves the model
    // completely untouched (no sequence number, no timestamp change) and must NOT be logged.
    enum class IssueResult
    {
        Executed,                   // ran, returned true
        Failed,                     // ran, returned false (still consumed a sequence number)
        RejectedNoModel,            // manager has no model / command is null
        RejectedModelMismatch,      // command->GetModelID() != model->GetModelID()
        RejectedTimestampRegression,// timestamp < model timestamp
        RejectedTimestampTooLarge,  // timestamp > GetMaxAcceptedTimestamp()
        RejectedSequenceMismatch    // caller expected a different sequence number
    };

    static bool ConsumesSequenceNumber(IssueResult result)
    {
        return result == IssueResult::Executed || result == IssueResult::Failed;
    }

    // expectedSequenceNumber: pass the number the command claims to have (e.g. from a client log);
    // anything but -1 must equal the model's executed-command count or the command is rejected.
    IssueResult IssueCommandEx(std::shared_ptr<LedgerCommand> command, uint64_t timestamp, int64_t expectedSequenceNumber = -1);

    // Same as IssueCommandEx, returns true only when the command executed successfully.
    bool IssueCommand(std::shared_ptr<LedgerCommand> command, uint64_t timestamp);

    // Upper bound for accepted timestamps. UINT64_MAX is never accepted (it would freeze the model
    // forever). Servers should set this to "their clock + allowed skew" before issuing commands.
    void SetMaxAcceptedTimestamp(uint64_t maxTimestamp) { m_maxAcceptedTimestamp = maxTimestamp; }
    uint64_t GetMaxAcceptedTimestamp() const { return m_maxAcceptedTimestamp; }
    
    void DEBUG_AddModel(std::shared_ptr<LedgerModel> model, unsigned int id)
    {
        m_models[id] = model;
    }
    
    std::shared_ptr<const LedgerModel> GetModel(unsigned int modelID) const;
    
private:

	template <class T>
    std::shared_ptr<T> CreateModelFromSerializedString(const std::string& serializedString);

    template <class T>
    std::shared_ptr<T> CreateNewModel();

	bool ReleaseModel(std::shared_ptr<LedgerModel> model);

    unsigned int m_nextID;
    uint64_t m_maxAcceptedTimestamp;
	std::map<unsigned int, std::shared_ptr<LedgerModel>> m_models;
    
    std::shared_ptr<LedgerModel> m_model;
    
};

#endif
