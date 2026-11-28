"""Run a queued scrape job outside the Vercel request."""

import asyncio
import os
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.db.session import AsyncSessionLocal, engine
from app.models.scrape_job import ScrapeJob
from app.services.dspace_service import fetch_and_save_ia_publications
from app.services.oai_service import fetch_and_save_oai_publications


def _now() -> datetime:
    return datetime.now(timezone.utc)


async def update_job(job_id: uuid.UUID, **fields) -> str:
    async with AsyncSessionLocal() as session:
        job = await session.get(ScrapeJob, job_id)
        if job is None:
            raise RuntimeError(f"Scrape job {job_id} no existe")
        for key, value in fields.items():
            setattr(job, key, value)
        job.updated_at = _now()
        method = job.method or "regex"
        await session.commit()
        return method


async def run() -> int:
    raw_id = os.environ.get("JOB_ID", "").strip()
    source = os.environ.get("SOURCE", "").strip().lower()
    if not raw_id or not source:
        print("JOB_ID y SOURCE son obligatorios", file=sys.stderr)
        return 1

    try:
        job_id = uuid.UUID(raw_id)
    except ValueError:
        print(f"JOB_ID inválido: {raw_id}", file=sys.stderr)
        return 1

    try:
        method = await update_job(job_id, status="running", error=None)
        async with AsyncSessionLocal() as session:
            async with session.begin():
                if source == "dspace":
                    saved = await fetch_and_save_ia_publications(
                        session, classifier_method=method
                    )
                elif source == "oai":
                    saved = await fetch_and_save_oai_publications(
                        session, classifier_method=method
                    )
                else:
                    raise RuntimeError(f"Fuente desconocida: {source}")
        await update_job(job_id, status="ok", saved=int(saved or 0), error=None)
        print(f"[SCRAPE] ok source={source} saved={int(saved or 0)}")
        return 0
    except Exception as exc:
        message = f"{type(exc).__name__}: {exc}"
        print(f"[SCRAPE] FAILED: {message}", file=sys.stderr)
        try:
            await update_job(job_id, status="error", error=message[:4000])
        except Exception as update_exc:
            print(
                f"[SCRAPE] no se pudo marcar el job como error: {update_exc}",
                file=sys.stderr,
            )
        return 1


async def main() -> int:
    try:
        return await run()
    finally:
        await engine.dispose()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
