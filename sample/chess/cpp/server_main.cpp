// C++ chess ledger server.  usage: chess_server [--port 8080] [--allow-cheats]
#include <chrono>
#include <csignal>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <thread>
#include "chess_gen.h"
#include "lrl_sync.h"

int main(int argc, char** argv) {
    uint16_t port = 8080; lrl::Policy p;
    for (int i = 1; i < argc; i++) {
        if (!strcmp(argv[i], "--port") && i + 1 < argc) port = (uint16_t)atoi(argv[++i]);
        else if (!strcmp(argv[i], "--allow-cheats")) p.allowCheats = true;
        else { fprintf(stderr, "usage: chess_server [--port 8080] [--allow-cheats]\n"); return 2; }
    }
    signal(SIGPIPE, SIG_IGN);
    lrl::Server<chess::Game> server(p);
    MiniHttpServer http([&](const HttpRequest& r) { return server.handle(r); }, p.maxBody + 4096);
    std::string err;
    if (!http.Start(port, err)) { fprintf(stderr, "cannot listen: %s\n", err.c_str()); return 1; }
    printf("c++ chess server listening on %d\n", port); fflush(stdout);
    for (;;) std::this_thread::sleep_for(std::chrono::seconds(3600));
}
