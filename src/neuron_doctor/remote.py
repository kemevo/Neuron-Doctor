"""Answers from a running Neuron Doctor web API instead of a local database.

The MCP server and ``neuron-doctor ask`` use this when there is no recorded data
on the machine, so an agent or a miner can start with one command against the
public site. Standard library only, read-only GET requests, one at a time.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from . import __version__

PUBLIC_SITE = "https://neurondoctor.mmcpro22.xyz"


class RemoteError(RuntimeError):
    """The site answered with an error, or could not be reached."""


class Remote:
    def __init__(self, base_url: str = PUBLIC_SITE, timeout: float = 30.0) -> None:
        url = base_url.rstrip("/")
        if not url.startswith(("https://", "http://")):
            raise ValueError("the API address must start with https:// or http://")
        self.base = url
        self.timeout = timeout

    def get(self, path: str, **params: Any) -> Any:
        query = {k: v for k, v in params.items() if v is not None}
        url = self.base + path + ("?" + urllib.parse.urlencode(query) if query else "")
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", "User-Agent": f"neuron-doctor/{__version__}"})
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r:
                return json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read().decode("utf-8")).get("detail")
            except (ValueError, AttributeError):
                detail = None
            raise RemoteError(f"{self.base} answered {e.code}: {detail or e.reason}") from None
        except (urllib.error.URLError, TimeoutError) as e:
            raise RemoteError(f"cannot reach {self.base}: {getattr(e, 'reason', e)}") from None

    @staticmethod
    def _hk(hotkey: str) -> str:
        return urllib.parse.quote(hotkey, safe="")

    def subnets(self) -> list[dict]:
        return self.get("/api/subnets")

    def find_hotkey(self, hotkey: str) -> list[dict]:
        return self.get(f"/api/find/{self._hk(hotkey)}")

    def diagnosis(self, netuid: int, hotkey: str, block: int | None = None) -> dict:
        return self.get(f"/api/diagnosis/{int(netuid)}/{self._hk(hotkey)}", block=block)

    def eviction_line(self, netuid: int, top: int = 10) -> dict:
        return self.get(f"/api/line/{int(netuid)}", top=top)

    def survival(self, netuid: int, hotkey: str, change: float = 0.0) -> dict:
        return self.get(f"/api/survival/{int(netuid)}/{self._hk(hotkey)}", change=change or None)

    def validator_xray(self, netuid: int, hotkey: str) -> dict:
        return self.get(f"/api/xray/{int(netuid)}/{self._hk(hotkey)}")

    def timeline(self, netuid: int, hotkey: str) -> dict:
        return self.get(f"/api/timeline/{int(netuid)}/{self._hk(hotkey)}")

    def ondemand(self, netuid: int, hotkey: str | None = None) -> dict:
        return self.get(f"/api/ondemand/{int(netuid)}", hotkey=hotkey)
