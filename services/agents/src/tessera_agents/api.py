"""What our own code (not Claude) reads from and writes to the ledger API."""
import json
import urllib.request


class LedgerClient:
    def __init__(self, url: str):
        self.url = url.rstrip("/")

    def get(self, path: str):
        return self._send(urllib.request.Request(self.url + path))

    def post(self, path: str, body: dict):
        data = json.dumps(body).encode()
        return self._send(urllib.request.Request(self.url + path, data, {"Content-Type": "application/json"}))

    def _send(self, request):
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.load(response)


def wrap_untrusted(text: str, source: str) -> str:
    """Same marking as the MCP servers: escaping `<` means the text cannot close the tag early."""
    safe = text.replace("&", "&amp;").replace("<", "&lt;")
    name = "".join(c if c.isalnum() or c in "_.:-" else "_" for c in source)
    return f'<untrusted_document source="{name}">{safe}</untrusted_document>'
