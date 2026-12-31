#ifndef LINE_SOCKET_H
#define LINE_SOCKET_H

#include <functional>
#include <string>

// Serves requests on a unix domain socket: each connection sends one line (a JSON request) and receives one
// line back (the JSON reply), then the connection is closed. Requests are handled one at a time.
// Returns only on a setup error (with a message), otherwise it serves forever.
std::string ServeUnixSocket(const std::string& path, const std::function<std::string(const std::string&)>& handler);

#endif
