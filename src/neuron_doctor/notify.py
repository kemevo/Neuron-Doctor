"""Where alerts go: Telegram, or the log when no channel is configured."""

from __future__ import annotations

import logging
from typing import Protocol

log = logging.getLogger(__name__)
# The request URL carries the bot token; never let the HTTP client log it.
for _name in ("httpx", "httpcore"):
    logging.getLogger(_name).setLevel(logging.WARNING)

TELEGRAM_MAX = 4000  # Telegram's limit is 4096 characters per message


class Notifier(Protocol):
    def send(self, text: str) -> bool: ...


class LogNotifier:
    """Dry run: writes alerts to the log instead of sending them."""

    def __init__(self) -> None:
        self.sent: list[str] = []

    def send(self, text: str) -> bool:
        self.sent.append(text)
        log.info("ALERT\n%s", text)
        return True


class TelegramNotifier:
    def __init__(self, token: str, chat_id: str, *, client=None, timeout: float = 10.0):
        if not token or not chat_id:
            raise ValueError("Telegram needs both a bot token and a chat id")
        import httpx  # noqa: PLC0415 (optional dependency)

        self._url = f"https://api.telegram.org/bot{token}/sendMessage"
        self._chat_id = chat_id
        self._client = client or httpx.Client(timeout=timeout)

    def send(self, text: str) -> bool:
        ok = True
        for chunk in _chunks(text, TELEGRAM_MAX):
            try:
                resp = self._client.post(
                    self._url,
                    json={"chat_id": self._chat_id, "text": chunk,
                          "disable_web_page_preview": True},
                )
                if resp.status_code != 200:
                    # Never log the URL: it contains the bot token.
                    log.warning("telegram send failed: HTTP %s", resp.status_code)
                    ok = False
            except Exception as exc:  # noqa: BLE001
                log.warning("telegram send failed: %s", type(exc).__name__)
                ok = False
        return ok


def _chunks(text: str, size: int) -> list[str]:
    if len(text) <= size:
        return [text]
    out, cur = [], ""
    for line in text.splitlines(keepends=True):
        if len(cur) + len(line) > size and cur:
            out.append(cur)
            cur = ""
        cur += line
    if cur:
        out.append(cur)
    return out
