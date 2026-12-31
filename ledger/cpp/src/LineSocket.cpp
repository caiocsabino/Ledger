#include "LineSocket.h"

#include <csignal>
#include <cstring>
#include <sys/socket.h>
#include <sys/un.h>
#include <unistd.h>

static const size_t MAX_REQUEST_BYTES = 64 * 1024 * 1024;

static bool readLine(int fd, std::string& line)
{
    char buffer[65536];
    while (line.size() < MAX_REQUEST_BYTES)
    {
        ssize_t n = read(fd, buffer, sizeof(buffer));
        if (n <= 0) return false;
        line.append(buffer, static_cast<size_t>(n));
        size_t end = line.find('\n');
        if (end != std::string::npos)
        {
            line.resize(end);
            return true;
        }
    }
    return false;
}

static void writeAll(int fd, const std::string& data)
{
    size_t sent = 0;
    while (sent < data.size())
    {
        ssize_t n = write(fd, data.data() + sent, data.size() - sent);
        if (n <= 0) return;
        sent += static_cast<size_t>(n);
    }
}

std::string ServeUnixSocket(const std::string& path, const std::function<std::string(const std::string&)>& handler)
{
    signal(SIGPIPE, SIG_IGN); // a client that hangs up must not kill the binary

    sockaddr_un address = {};
    address.sun_family = AF_UNIX;
    if (path.size() >= sizeof(address.sun_path)) return "socket path too long";
    std::strncpy(address.sun_path, path.c_str(), sizeof(address.sun_path) - 1);

    int server = socket(AF_UNIX, SOCK_STREAM, 0);
    if (server < 0) return "socket() failed";

    unlink(path.c_str());
    if (bind(server, reinterpret_cast<sockaddr*>(&address), sizeof(address)) != 0) return "bind() failed for " + path;
    if (listen(server, 64) != 0) return "listen() failed";

    while (true)
    {
        int client = accept(server, nullptr, nullptr);
        if (client < 0) continue;

        std::string request;
        if (readLine(client, request))
        {
            writeAll(client, handler(request) + "\n");
        }
        close(client);
    }
}
