#ifndef MINI_HTTP_H
#define MINI_HTTP_H

// Tiny blocking HTTP/1.1 server + client over POSIX sockets (loopback only, no TLS).

#include <atomic>
#include <functional>
#include <map>
#include <mutex>
#include <string>
#include <thread>
#include <cstdint>

struct HttpRequest
{
    std::string method, path, body;
};

struct HttpResponse
{
    int status = 200;
    std::string body;
};

class MiniHttpServer
{
public:
    typedef std::function<HttpResponse(const HttpRequest&)> Handler;

    MiniHttpServer(Handler handler, size_t maxBodyBytes = 4 << 20, size_t maxConnections = 256);
    ~MiniHttpServer();

    bool Start(uint16_t port, std::string& error); // port 0 = pick a free one
    void Stop();
    uint16_t Port() const { return m_port; }

private:
    void acceptLoop();
    void handleConnection(int fd);

    Handler m_handler;
    size_t m_maxBody, m_maxConnections;
    int m_listenFd;
    uint16_t m_port;
    std::atomic<bool> m_running;
    std::atomic<size_t> m_active;
    std::thread m_acceptThread;
};

struct HttpClientResult
{
    bool ok = false;
    int status = 0;
    std::string body, error;
};

HttpClientResult HttpRequestSync(const std::string& host, uint16_t port, const std::string& method, const std::string& path, const std::string& body);

#endif
