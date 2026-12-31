"""Runs the game binaries as long-lived processes and talks to them over unix sockets (one JSON line per request)."""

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
    def __init__(self, binary, data_version, data_dir, socket_path):
        self.binary, self.data_version, self.data_dir, self.socket_path = binary, data_version, data_dir, socket_path
        self.process = None

    def start(self):
        self.stop()
        if os.path.exists(self.socket_path):
            os.unlink(self.socket_path)
        self.process = subprocess.Popen(
            [self.binary, "--dataVersion", self.data_version, "--dataDir", self.data_dir, "--socket", self.socket_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        deadline = time.time() + 10
        while not os.path.exists(self.socket_path):
            if self.process.poll() is not None:
                raise BinaryError(f"{self.binary} exited: {self.process.stderr.read().decode(errors='replace')}")
            if time.time() > deadline:
                raise BinaryError(f"{self.binary} did not open its socket")
            time.sleep(0.01)

    def stop(self):
        if self.process and self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        self.process = None

    def request(self, payload, timeout=120):
        line = (json.dumps(payload, separators=(",", ":")) + "\n").encode()
        for attempt in (1, 2):  # a crashed binary is restarted once
            try:
                if self.process is None or self.process.poll() is not None:
                    self.start()
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.settimeout(timeout)
                    s.connect(self.socket_path)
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
    """`size` processes per binary, started on first use. Each process handles one request at a time."""

    def __init__(self, catalog, size=2):
        self.catalog, self.size = catalog, size
        self.socket_dir = tempfile.mkdtemp(prefix="ledger-sockets-")
        self.pools, self.lock = {}, threading.Lock()

    def _pool(self, logic, data):
        with self.lock:
            if (logic, data) not in self.pools:
                binary = self.catalog.binaries[(logic, data)]
                q = queue.Queue()
                for i in range(self.size):
                    path = os.path.join(self.socket_dir, f"{len(self.pools)}-{i}.sock")
                    q.put(Worker(binary, data, self.catalog.data_dir, path))
                self.pools[(logic, data)] = q
            return self.pools[(logic, data)]

    def request(self, logic, data, payload):
        if not self.catalog.has(logic, data):
            raise BinaryError(f"no binary for logic {logic} and data {data}")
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

    def match_move(self, logic, data, match_state, match_id, command, timestamp):
        return self.request(logic, data, {"match": match_state, "matchId": match_id, "command": command, "timestamp": timestamp})

    def stop(self):
        with self.lock:
            for q in self.pools.values():
                for worker in list(q.queue):
                    worker.stop()
