"""Tiny client for bot_hook.gd (newline-delimited JSON over 127.0.0.1:47777)."""
import json
import socket
import time

PORT = 47777


class HookClient:
    def __init__(self, host="127.0.0.1", port=PORT, timeout=10.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                self.sock = socket.create_connection((host, port), timeout=2)
                break
            except OSError as e:          # game not up yet
                last = e
                time.sleep(0.5)
        else:
            raise ConnectionError(f"could not connect to hook on {host}:{port}: {last}")
        self.sock.setblocking(False)
        self.buf = b""
        self.state = {}          # latest "state" event
        self.hello = None
        self.queue = []          # events received but not yet consumed

    def _pump(self):
        try:
            while True:
                chunk = self.sock.recv(65536)
                if not chunk:
                    raise ConnectionError("hook closed the connection")
                self.buf += chunk
        except BlockingIOError:
            pass

    def _ingest(self):
        self._pump()
        while b"\n" in self.buf:
            line, self.buf = self.buf.split(b"\n", 1)
            if not line.strip():
                continue
            ev = json.loads(line)
            if ev.get("ev") == "state":
                self.state = ev
            elif ev.get("ev") == "hello":
                self.hello = ev
            self.queue.append(ev)

    def events(self):
        """Return (and consume) every pending event, oldest first."""
        self._ingest()
        out, self.queue = self.queue, []
        return out

    def wait(self, pred, timeout=10.0, poll=0.02):
        """Wait for the first event satisfying pred(ev) and consume only that one.
        Everything else stays queued for later calls."""
        end = time.time() + timeout
        while True:
            self._ingest()
            for i, ev in enumerate(self.queue):
                if pred(ev):
                    return self.queue.pop(i)
            if time.time() >= end:
                return None
            time.sleep(poll)

    def send(self, **cmd):
        self.sock.sendall((json.dumps(cmd) + "\n").encode())

    def click(self, entry, timeout=5.0):
        self.send(cmd="click", id=entry["id"])
        return self.wait(lambda e: e.get("ev") == "click_result" and e.get("id") == entry["id"], timeout)

    def clickable(self, alias=None, item=None, side=None):
        """Currently clickable entries from the latest state, optionally filtered."""
        out = []
        for c in self.state.get("click", []):
            if c.get("invalid"):
                continue
            if alias is not None and c["alias"] != alias:
                continue
            if item is not None and c["item"] != item:
                continue
            if side is not None and c["side"] != side:
                continue
            out.append(c)
        return out
