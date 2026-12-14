#include "ledger/MiniHttp.h"

#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>
#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <chrono>

static void setTimeouts(int fd, int seconds)
{
    timeval tv; tv.tv_sec = seconds; tv.tv_usec = 0;
    setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));
#ifdef SO_NOSIGPIPE
    int one = 1;
    setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &one, sizeof(one));
#endif
}

static bool sendAll(int fd, const std::string& data)
{
    size_t sent = 0;
    while (sent < data.size())
    {
#ifdef MSG_NOSIGNAL
        ssize_t n = ::send(fd, data.data() + sent, data.size() - sent, MSG_NOSIGNAL);
#else
        ssize_t n = ::send(fd, data.data() + sent, data.size() - sent, 0);
#endif
        if (n <= 0) { if (n < 0 && errno == EINTR) continue; return false; }
        sent += static_cast<size_t>(n);
    }
    return true;
}

static const char* reason(int status)
{
    switch (status)
    {
        case 200: return "OK"; case 400: return "Bad Request"; case 404: return "Not Found";
        case 409: return "Conflict"; case 413: return "Payload Too Large"; case 422: return "Unprocessable Entity";
        case 503: return "Service Unavailable"; default: return "Error";
    }
}

static std::string lower(std::string s) { for (auto& c : s) c = static_cast<char>(tolower(static_cast<unsigned char>(c))); return s; }

// Reads headers + body. Returns 0 on success, otherwise the HTTP status to answer with (-1 = just drop).
static int readMessage(int fd, size_t maxBody, std::string& startLine, std::string& body)
{
    std::string buf;
    char chunk[4096];
    size_t headerEnd = std::string::npos;
    while (headerEnd == std::string::npos)
    {
        ssize_t n = ::recv(fd, chunk, sizeof(chunk), 0);
        if (n <= 0) return -1;
        buf.append(chunk, static_cast<size_t>(n));
        headerEnd = buf.find("\r\n\r\n");
        if (headerEnd == std::string::npos && buf.size() > 16384) return 413;
    }

    std::string head = buf.substr(0, headerEnd);
    size_t eol = head.find("\r\n");
    startLine = head.substr(0, eol);

    size_t contentLength = 0;
    size_t pos = eol == std::string::npos ? head.size() : eol + 2;
    while (pos < head.size())
    {
        size_t next = head.find("\r\n", pos);
        std::string line = head.substr(pos, next == std::string::npos ? std::string::npos : next - pos);
        size_t colon = line.find(':');
        if (colon != std::string::npos && lower(line.substr(0, colon)) == "content-length")
        {
            const char* v = line.c_str() + colon + 1;
            while (*v == ' ') ++v;
            char* end = nullptr;
            errno = 0;
            unsigned long long parsed = std::strtoull(v, &end, 10);
            if (errno != 0 || end == v) return 400;
            if (parsed > maxBody) return 413;
            contentLength = static_cast<size_t>(parsed);
        }
        if (next == std::string::npos) break;
        pos = next + 2;
    }

    body = buf.substr(headerEnd + 4);
    while (body.size() < contentLength)
    {
        ssize_t n = ::recv(fd, chunk, sizeof(chunk), 0);
        if (n <= 0) return -1;
        body.append(chunk, static_cast<size_t>(n));
        if (body.size() > maxBody) return 413;
    }
    body.resize(contentLength);
    return 0;
}

MiniHttpServer::MiniHttpServer(Handler handler, size_t maxBodyBytes, size_t maxConnections)
    : m_handler(handler), m_maxBody(maxBodyBytes), m_maxConnections(maxConnections), m_listenFd(-1), m_port(0), m_running(false), m_active(0)
{
}

MiniHttpServer::~MiniHttpServer() { Stop(); }

bool MiniHttpServer::Start(uint16_t port, std::string& error)
{
    signal(SIGPIPE, SIG_IGN);
    m_listenFd = ::socket(AF_INET, SOCK_STREAM, 0);
    if (m_listenFd < 0) { error = "socket failed"; return false; }

    int one = 1;
    setsockopt(m_listenFd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));

    sockaddr_in addr; std::memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_addr.s_addr = htonl(INADDR_LOOPBACK); // never exposed beyond localhost
    addr.sin_port = htons(port);
    if (::bind(m_listenFd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0 || ::listen(m_listenFd, 128) != 0)
    {
        error = std::string("bind/listen failed: ") + std::strerror(errno);
        ::close(m_listenFd); m_listenFd = -1;
        return false;
    }

    socklen_t len = sizeof(addr);
    getsockname(m_listenFd, reinterpret_cast<sockaddr*>(&addr), &len);
    m_port = ntohs(addr.sin_port);

    m_running = true;
    m_acceptThread = std::thread(&MiniHttpServer::acceptLoop, this);
    return true;
}

void MiniHttpServer::Stop()
{
    if (!m_running.exchange(false)) return;
    ::shutdown(m_listenFd, SHUT_RDWR);
    ::close(m_listenFd);
    if (m_acceptThread.joinable()) m_acceptThread.join();
    while (m_active.load() > 0) std::this_thread::sleep_for(std::chrono::milliseconds(5));
}

void MiniHttpServer::acceptLoop()
{
    while (m_running)
    {
        int fd = ::accept(m_listenFd, nullptr, nullptr);
        if (fd < 0) { if (!m_running) break; continue; }

        if (m_active.load() >= m_maxConnections)
        {
            sendAll(fd, "HTTP/1.1 503 Service Unavailable\r\nContent-Length: 0\r\nConnection: close\r\n\r\n");
            ::close(fd);
            continue;
        }

        m_active++;
        std::thread([this, fd]() { handleConnection(fd); ::close(fd); m_active--; }).detach();
    }
}

void MiniHttpServer::handleConnection(int fd)
{
    setTimeouts(fd, 5);
    int one = 1;
    setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));

    std::string startLine, body;
    HttpResponse response;
    int rc = readMessage(fd, m_maxBody, startLine, body);
    if (rc < 0) return;

    if (rc != 0) { response.status = rc; response.body = "{\"error\":\"bad request\"}"; }
    else
    {
        HttpRequest req;
        size_t s1 = startLine.find(' ');
        size_t s2 = s1 == std::string::npos ? std::string::npos : startLine.find(' ', s1 + 1);
        if (s1 == std::string::npos || s2 == std::string::npos) { response.status = 400; response.body = "{\"error\":\"bad request line\"}"; }
        else
        {
            req.method = startLine.substr(0, s1);
            req.path = startLine.substr(s1 + 1, s2 - s1 - 1);
            req.body = body;
            try { response = m_handler(req); }
            catch (const std::exception& e) { response.status = 500; response.body = std::string("{\"error\":\"internal: ") + e.what() + "\"}"; }
            catch (...) { response.status = 500; response.body = "{\"error\":\"internal\"}"; }
        }
    }

    std::string out = "HTTP/1.1 " + std::to_string(response.status) + " " + reason(response.status) +
                      "\r\nContent-Type: application/json\r\nContent-Length: " + std::to_string(response.body.size()) +
                      "\r\nConnection: close\r\n\r\n" + response.body;
    sendAll(fd, out);
}

HttpClientResult HttpRequestSync(const std::string& host, uint16_t port, const std::string& method, const std::string& path, const std::string& body)
{
    HttpClientResult result;
    int fd = ::socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) { result.error = "socket failed"; return result; }
    setTimeouts(fd, 30);

    sockaddr_in addr; std::memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons(port);
    if (inet_pton(AF_INET, host.c_str(), &addr.sin_addr) != 1) { ::close(fd); result.error = "bad host"; return result; }
    if (::connect(fd, reinterpret_cast<sockaddr*>(&addr), sizeof(addr)) != 0)
    {
        result.error = std::string("connect failed: ") + std::strerror(errno);
        ::close(fd);
        return result;
    }

    std::string req = method + " " + path + " HTTP/1.1\r\nHost: " + host + "\r\nContent-Type: application/json\r\nContent-Length: " +
                      std::to_string(body.size()) + "\r\nConnection: close\r\n\r\n" + body;
    if (!sendAll(fd, req)) { result.error = "send failed"; ::close(fd); return result; }

    std::string statusLine, respBody;
    int rc = readMessage(fd, 64u << 20, statusLine, respBody);
    ::close(fd);
    if (rc != 0) { result.error = "bad response"; return result; }

    size_t sp = statusLine.find(' ');
    result.status = sp == std::string::npos ? 0 : std::atoi(statusLine.c_str() + sp + 1);
    result.body = respBody;
    result.ok = true;
    return result;
}
