"""Loopback HTTP fixture shared by the monitor qualification tests."""
from collections import Counter
from contextlib import contextmanager
import http.server
import json
import threading
import time

ALLOWED = {"eth_chainId", "eth_getBlockByNumber", "eth_getLogs", "eth_getBlockReceipts"}
TOKEN = "SYNTHETIC_credential_DO_NOT_LOG"


class RecordingChain:
    fault = None

    def __init__(self):
        self.requests = Counter()
        self.errors = []


class Server(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    disable_nagle_algorithm = True

    def log_message(self, *_):
        pass

    def do_POST(self):
        chain = self.server.chain
        try:
            request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            method = request["method"]
            chain.requests[method] += 1
            assert method in ALLOWED, method
            if chain.fault == "disconnect":
                self.close_connection = True
                return
            if chain.fault == "timeout":
                self.close_connection = True
                time.sleep(0.25)
                return
            if chain.fault == "rate":
                self.send_error(429)
                return
            envelope = dict(id=request["id"], jsonrpc="2.0")
            if chain.fault == "unsupported":
                envelope["error"] = dict(code=-32601, message=TOKEN)
            elif chain.fault == "null":
                envelope["result"] = None
            else:
                envelope["result"] = chain.result(method, request["params"])
            response = json.dumps(envelope).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(response)))
            self.end_headers()
            self.wfile.write(response)
        except Exception as error:
            chain.errors.append(str(error))
            self.send_error(400)


@contextmanager
def serve(chain):
    if not __debug__:
        raise RuntimeError("Enable Python assertions for the trial")
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), Server) as server:
        server.chain = chain
        worker = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05})
        worker.start()
        try:
            yield server
        finally:
            server.shutdown()
            worker.join()
            assert not chain.errors, chain.errors
