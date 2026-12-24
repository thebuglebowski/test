"""Local mock of the KVNO Arztsuche API for end-to-end tests.

Serves:
  POST /api/api/places      -> paginated personList + totalCount
  GET  /api/api/person/{id} -> profile with taetigkeiten
"""
from __future__ import annotations

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

TOTAL = 25  # 3 pages of 10


def person(i: int) -> dict:
    return {
        "id": 1000 + i,
        "vorname": f"Vorname{i}",
        "nachname": f"Nachname{i}",
        "strasse": f"Musterstrasse {i}",
        "hausnummer": str(i),
        "plz": "40210",
        "ort": "Düsseldorf",
        "leistungsortId": None if i % 3 == 0 else 500 + i,
        "fachgebiete": [{"name": f"Fach {i % 4}"}],
    }


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/api/api/person/"):
            pid = self.path.rstrip("/").rsplit("/", 1)[-1]
            idx = int(pid) - 1000
            return self._send({
                "personId": pid,
                "vorname": f"Vorname{idx}",
                "nachname": f"Nachname{idx}",
                "taetigkeiten": [{
                    "taetigkeitAnLeistungsorten": [{
                        "leistungsortId": None if idx % 3 == 0 else 500 + idx,
                        "strasse": f"Musterstrasse {idx}", "hausnummer": str(idx),
                        "plz": "40210", "ort": "Düsseldorf",
                    }],
                    "fachgebiet": f"Fach {idx % 4}",
                }],
            })
        self._send({"error": "not found"}, 404)

    def do_POST(self):
        if self.path.startswith("/api/api/places"):
            length = int(self.headers.get("Content-Length", 0))
            req = json.loads(self.rfile.read(length) or b"{}")
            page = int(req.get("page", 1))
            page_size = int(req.get("pageSize", 10))
            start = (page - 1) * page_size
            items = [person(i) for i in range(start, min(start + page_size, TOTAL))]
            return self._send({"totalCount": TOTAL, "personList": items})
        self._send({"error": "not found"}, 404)


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8099), H).serve_forever()
