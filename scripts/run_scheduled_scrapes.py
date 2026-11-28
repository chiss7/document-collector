"""Run Dspace and then journals when the configured schedule matches."""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, text

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

import run_scrape_job
from app.db.session import AsyncSessionLocal, engine
from app.models.scrape_job import ScrapeJob

ACTIVE_STATUSES = ("queued", "running")
SCRAPE_LOCK_KEY = 814201
SOURCES = ("dspace", "oai")


def _enabled() -> bool:
    raw = os.environ.get("SCRAPE_SCHEDULE_ENABLED", "false").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _manual() -> bool:
    return os.environ.get("GITHUB_EVENT_NAME", "").strip() == "workflow_dispatch"


def _local_now():
    name = os.environ.get("SCRAPE_TIMEZONE", "America/Guayaquil").strip() or "America/Guayaquil"
    try:
        zone = ZoneInfo(name)
    except ZoneInfoNotFoundError:
        print(f"[SCHEDULE] zona horaria desconocida: {name}", file=sys.stderr)
        return None
    return datetime.now(zone)


def _due(now) -> bool:
    raw_hour = os.environ.get("SCRAPE_HOUR", "6").strip()
    try:
        hour = int(raw_hour)
    except ValueError:
        print(f"[SCHEDULE] SCRAPE_HOUR inválida: {raw_hour}", file=sys.stderr)
        return False
    if hour < 0 or hour > 23 or now.hour != hour:
        if hour < 0 or hour > 23:
            print(f"[SCHEDULE] SCRAPE_HOUR fuera de rango: {raw_hour}", file=sys.stderr)
        return False

    frequency = os.environ.get("SCRAPE_FREQUENCY", "daily").strip().lower() or "daily"
    if frequency == "daily":
        return True
    if frequency == "weekly":
        raw_day = os.environ.get("SCRAPE_WEEKDAY", "1").strip()
        try:
            weekday = int(raw_day)
        except ValueError:
            print(f"[SCHEDULE] SCRAPE_WEEKDAY inválido: {raw_day}", file=sys.stderr)
            return False
        if weekday < 1 or weekday > 7:
            print(f"[SCHEDULE] SCRAPE_WEEKDAY fuera de rango: {raw_day}", file=sys.stderr)
            return False
        return now.isoweekday() == weekday
    if frequency == "monthly":
        raw_day = os.environ.get("SCRAPE_MONTHDAY", "1").strip()
        try:
            monthday = int(raw_day)
        except ValueError:
            print(f"[SCHEDULE] SCRAPE_MONTHDAY inválido: {raw_day}", file=sys.stderr)
            return False
        if monthday < 1 or monthday > 28:
            print(f"[SCHEDULE] SCRAPE_MONTHDAY fuera de rango: {raw_day}", file=sys.stderr)
            return False
        return now.day == monthday

    print(f"[SCHEDULE] SCRAPE_FREQUENCY desconocida: {frequency}", file=sys.stderr)
    return False


async def claim_source(source: str) -> uuid.UUID | None:
    now = datetime.now(timezone.utc)
    async with AsyncSessionLocal() as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:key AS bigint))"),
            {"key": SCRAPE_LOCK_KEY},
        )
        existing = await session.scalar(
            select(ScrapeJob.id)
            .where(ScrapeJob.status.in_(ACTIVE_STATUSES))
            .limit(1)
        )
        if existing is not None:
            return None
        job = ScrapeJob(
            id=uuid.uuid4(),
            source=source,
            method="regex",
            status="queued",
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        await session.commit()
        return job.id


async def run_source(source: str) -> int:
    job_id = await claim_source(source)
    if job_id is None:
        print(f"[SCHEDULE] hay una extracción en curso; se omite {source}")
        return 0
    os.environ["JOB_ID"] = str(job_id)
    os.environ["SOURCE"] = source
    print(f"[SCHEDULE] inicia {source} job={job_id}")
    return await run_scrape_job.run()


async def main() -> int:
    try:
        if not _manual():
            if not _enabled():
                print("[SCHEDULE] apagado")
                return 0
            now = _local_now()
            if now is None or not _due(now):
                print("[SCHEDULE] no corresponde este horario")
                return 0

        failed = False
        for source in SOURCES:
            code = await run_source(source)
            failed = failed or code != 0
        return 1 if failed else 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
