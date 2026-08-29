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
    """Deterministic unit vector for `text`.

    Surrounding whitespace is stripped so a fixture row with an empty body
    ("spill\n\n") matches the bare token ("spill") named inside a mix.

    A mix expression — "0.87*spill|MIX|0.49*bonus" — returns the normalized
    weighted sum of its parts' vectors, which is how the incremental fixture
    expresses near-duplicates rather than only exact duplicates. Weights are
    floats and default to 1. See scripts/bridge_geometry.py.
    """
    text = text.strip()
    if "|MIX|" in text:
        acc = [0.0] * DIM
        for part in text.split("|MIX|"):
            weight, _, token = part.strip().partition("*")
            if not token:
                weight, token = "1", weight
            v = vector_for(token)
            w = float(weight)
            for i in range(DIM):
                acc[i] += w * v[i]
        norm = sum(x * x for x in acc) ** 0.5 or 1.0
        return [x / norm for x in acc]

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
