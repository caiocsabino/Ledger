// Ledger sandbox server: replays client command batches on its own copy of the model and logs
// whether the state it reaches equals the state the client reported.
//   usage: sandbox_server [--port 8080] [--quiet] [--allow-cheats] [--max-skew SECONDS]

#include "SandboxService.h"
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <thread>

static volatile std::sig_atomic_t g_stop = 0;
static void onSignal(int) { g_stop = 1; }

int main(int argc, char** argv)
{
    uint16_t port = 8080;
    bool quiet = false;
    sandbox::Policy policy;

    for (int i = 1; i < argc; ++i)
    {
        if (!std::strcmp(argv[i], "--port") && i + 1 < argc) port = static_cast<uint16_t>(std::atoi(argv[++i]));
        else if (!std::strcmp(argv[i], "--quiet")) quiet = true;
        else if (!std::strcmp(argv[i], "--allow-cheats")) policy.allowCheatCommands = true;
        else if (!std::strcmp(argv[i], "--max-skew") && i + 1 < argc) policy.maxFutureSkewSeconds = std::strtoull(argv[++i], nullptr, 10);
        else { std::fprintf(stderr, "unknown argument %s\n", argv[i]); return 2; }
    }

    std::mutex logMutex;
    sandbox::SandboxService service(
        policy,
        []() { return static_cast<uint64_t>(std::chrono::duration_cast<std::chrono::seconds>(std::chrono::system_clock::now().time_since_epoch()).count()); },
        [&](const std::string& line) { if (quiet) return; std::lock_guard<std::mutex> lock(logMutex); std::printf("%s\n", line.c_str()); std::fflush(stdout); });

    MiniHttpServer server([&](const HttpRequest& r) { return service.Handle(r); });
    std::string error;
    if (!server.Start(port, error)) { std::fprintf(stderr, "failed to start: %s\n", error.c_str()); return 1; }

    std::signal(SIGINT, onSignal);
    std::signal(SIGTERM, onSignal);
    std::printf("sandbox server listening on http://127.0.0.1:%u (plain HTTP, loopback only)\n", server.Port());
    std::fflush(stdout);

    while (!g_stop) std::this_thread::sleep_for(std::chrono::milliseconds(100));

    server.Stop();
    std::printf("\nsummary: %llu checkpoints matched, %llu mismatched, %llu batches rejected\n",
                (unsigned long long)service.TotalMatched(), (unsigned long long)service.TotalMismatched(), (unsigned long long)service.TotalRejected());
    return service.TotalMismatched() == 0 ? 0 : 1;
}
