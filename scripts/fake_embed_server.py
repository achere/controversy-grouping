#!/usr/bin/env python3
"""DEV-ONLY deterministic OpenAI-compatible embeddings endpoint.
Same input text -> same unit vector, so exact-duplicate controversies cluster."""
import hashlib
import json
import os
import random
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

DIM = int(os.environ.get("EMBED_DIMENSIONS", "1536"))


def vector_for(text: str):
    seed = int.from_bytes(hashlib.sha256(text.encode()).digest()[:8], "big")
    rng = random.Random(seed)
    v = [rng.gauss(0, 1) for _ in range(DIM)]
    norm = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / norm for x in v]


class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        inputs = payload.get("input", [])
        if isinstance(inputs, str):
            inputs = [inputs]
        data = [{"object": "embedding", "index": i, "embedding": vector_for(t)}
                for i, t in enumerate(inputs)]
        body = json.dumps({"object": "list", "data": data,
                           "model": payload.get("model", "fake")}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8080"))
    print(f"fake embedding server on :{port} (dim={DIM})")
    ThreadingHTTPServer(("", port), Handler).serve_forever()
