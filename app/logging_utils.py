import logging
import sys
from datetime import datetime


_log = logging.getLogger("sous")


def setup_logging(level: str = "INFO") -> None:
    _log.setLevel(level)
    if _log.handlers:
        return
    h = logging.StreamHandler(sys.stdout)
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s", "%H:%M:%S"))
    _log.addHandler(h)


def log_inbound(phone: str, body: str, media_count: int) -> None:
    media = f" [+{media_count} media]" if media_count else ""
    _log.info(f"📥 {_short(phone)}  {body!r}{media}")


def log_outbound(phone: str, body: str, media_url: str | None = None) -> None:
    media = f"  ▶ {media_url}" if media_url else ""
    _log.info(f"📤 {_short(phone)}  {body!r}{media}")


def log_event(msg: str) -> None:
    _log.info(f"·  {msg}")


def _short(phone: str) -> str:
    return phone[-4:].rjust(7, "·") if phone else "······"
