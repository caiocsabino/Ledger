"""Runs the game workers (C++ binaries, or the Java / Python workers) as long-lived processes and talks to them over
unix sockets (one JSON line per request). The protocol is in ledger/cpp/src/main.cpp."""

import json
import os
import queue
import socket
import subprocess
import tempfile
import threading
import time


class BinaryError(Exception):
    pass


class Worker:
    """command: the worker's command line without --socket (the catalog has one per logic and data version)."""

    def __init__(self, command, socket_path):
        self.command, self.socket_path = list(command), socket_path
        self.process = None

    def start(self):
        self.stop()
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        self.process = subprocess.Popen(self.command + ["--socket", self.socket_path], stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 30
        while not os.path.exists(self.socket_path):
            if self.process.poll() is not None:
                raise BinaryError(f"{self.command[0]} exited: {self.process.stderr.read().decode(errors='replace')}")
            if time.time() > deadline:
                raise BinaryError(f"{self.command[0]} did not open its socket")
            time.sleep(0.01)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.process = None

    def _connect(self, timeout):
        """The socket file appears when the worker binds it, a moment before it listens: a refusal right after a
        start is retried for a short while."""
        deadline = time.time() + 5
        while True:
            s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            s.settimeout(timeout)
            try:
                s.connect(self.socket_path)
                return s
            except ConnectionRefusedError:
                s.close()
                if time.time() > deadline or self.process is None or self.process.poll() is not None:
                    raise
                time.sleep(0.01)
            except BaseException:
                s.close()
                raise

    def request(self, payload, timeout=120):
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode()
        for attempt in (1, 2):  # a crashed worker is restarted once
            try:
                if self.process is None or self.process.poll() is not None:
                    self.start()
                with self._connect(timeout) as s:
                    s.sendall(line)
                    reply = b""
                    while not reply.endswith(b"\n"):
                        chunk = s.recv(1 << 20)
                        if not chunk:
                            raise BinaryError("connection closed without a reply")
                        reply += chunk
                return json.loads(reply)
            except (OSError, BinaryError, ValueError):
                if attempt == 2:
                    raise
                self.stop()


class WorkerPool:
    """`size` processes per logic and data version, started on first use. Each process handles one request at a time."""

    def __init__(self, catalog, size=2):
        self.catalog, self.size = catalog, size
        self.socket_dir = tempfile.mkdtemp(prefix="ledger-sockets-")
        self.pools, self.lock = {}, threading.Lock()

    def _pool(self, logic, data):
        with self.lock:
            if (logic, data) not in self.pools:
                command = self.catalog.workers[(logic, data)]
                q = queue.Queue()
                for i in range(self.size):
                    q.put(Worker(command, os.path.join(self.socket_dir, f"{len(self.pools)}-{i}.sock")))
                self.pools[(logic, data)] = q
            return self.pools[(logic, data)]

    def request(self, logic, data, payload):
        if not self.catalog.has(logic, data):
            raise BinaryError(f"no worker for logic {logic} and data {data}")
        pool = self._pool(logic, data)
        worker = pool.get()
        try:
            return worker.request(payload)
        finally:
            pool.put(worker)

    def new_player(self, logic, data, player_id):
        return self.request(logic, data, {"newPlayerId": player_id})

    def simulate(self, logic, data, player_model, commands, max_timestamp):
        return self.request(logic, data, {"playerModel": player_model, "commands": commands, "maxTimestamp": max_timestamp})

    def session_action(self, logic, data, session_state, session_id, seat, action):
        """Applies one action to the server's copy of a session (session_state "" for a new one)."""
        return self.request(logic, data, {"session": session_state, "sessionId": session_id, "seat": seat, "action": action})

    def info(self, logic, data):
        return self.request(logic, data, {"info": True})

    def stop(self):
        with self.lock:
            for q in self.pools.values():
                for worker in list(q.queue):
                    worker.stop()
