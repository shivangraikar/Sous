"""Daily 9am freshness sweep: nag users about pantry items going off soon."""

from __future__ import annotations

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger

from . import memory, messaging
from .config import get_settings
from .logging_utils import log_event


_scheduler: AsyncIOScheduler | None = None


def start() -> None:
    global _scheduler
    if _scheduler:
        return
    s = get_settings()
    sched = AsyncIOScheduler(timezone=s.tz)
    sched.add_job(freshness_sweep, CronTrigger(hour=9, minute=0))
    sched.start()
    _scheduler = sched
    log_event(f"scheduler: started (daily freshness sweep @ 9:00 {s.tz})")


def shutdown() -> None:
    global _scheduler
    if _scheduler:
        _scheduler.shutdown(wait=False)
        _scheduler = None


async def freshness_sweep() -> None:
    log_event("scheduler: freshness sweep firing")
    try:
        phones = memory.all_user_phones()
    except Exception as e:
        log_event(f"scheduler: failed to list users: {e!r}")
        return

    for phone in phones:
        try:
            expiring = await memory.expiring_soon(phone, within_days=3)
        except Exception as e:
            log_event(f"scheduler: expiring_soon({phone[-4:]}) failed: {e!r}")
            continue
        if not expiring:
            continue
        item = expiring[0]
        days = max(1, _days_until(item.get("est_expiry", "")))
        try:
            await messaging.send_text(
                phone,
                f"⚠️ Your {item.get('name')} is going off in {days} day{'s' if days != 1 else ''}. "
                "Want a quick recipe?",
            )
        except Exception as e:
            log_event(f"scheduler: send to {phone[-4:]} failed: {e!r}")


def _days_until(iso: str) -> int:
    from datetime import datetime, timezone
    try:
        exp = datetime.fromisoformat(iso)
    except ValueError:
        return 1
    delta = exp - datetime.now(timezone.utc)
    return max(0, delta.days)
