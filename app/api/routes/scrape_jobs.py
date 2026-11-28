import uuid
from datetime import datetime, timezone
from typing import Literal, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select, text

from app.core.config import settings
from app.core.security import require_admin
from app.db.session import AsyncSessionLocal
from app.models.scrape_job import ScrapeJob

router = APIRouter(prefix="/load", tags=["Scrape Jobs"])

ACTIVE_STATUSES = ("queued", "running")
SCRAPE_LOCK_KEY = 814201
BUSY_DETAIL = "Ya hay una extracción en curso. Espera a que termine antes de iniciar otra."


class StartScrapeJobRequest(BaseModel):
    source: Literal["dspace", "oai"]
    method: str = "regex"


class ScrapeJobResponse(BaseModel):
    id: uuid.UUID
    source: str
    status: str
    saved: Optional[int] = None
    error: Optional[str] = None
    created_at: datetime
    updated_at: datetime


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _to_response(job: ScrapeJob) -> ScrapeJobResponse:
    return ScrapeJobResponse(
        id=job.id,
        source=job.source,
        status=job.status,
        saved=job.saved,
        error=job.error,
        created_at=job.created_at,
        updated_at=job.updated_at,
    )


def _scrape_target() -> str:
    target = (settings.SCRAPE_TARGET or "production").strip().lower()
    if target not in {"production", "development"}:
        return "production"
    return target


async def dispatch_scrape_workflow(job_id: uuid.UUID, source: str) -> None:
    token = settings.GITHUB_DISPATCH_TOKEN
    repository = settings.GITHUB_REPOSITORY
    if not token or not repository:
        raise RuntimeError(
            "GITHUB_DISPATCH_TOKEN y GITHUB_REPOSITORY son obligatorios para disparar el scrape"
        )

    url = (
        f"https://api.github.com/repos/{repository}"
        "/actions/workflows/scrape.yml/dispatches"
    )
    async with httpx.AsyncClient(timeout=20.0) as client:
        response = await client.post(
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
            },
            json={
                "ref": settings.GITHUB_REF,
                "inputs": {
                    "job_id": str(job_id),
                    "source": source,
                    "target": _scrape_target(),
                },
            },
        )

    if response.status_code != 204:
        detail = response.text[:500]
        raise RuntimeError(f"GitHub dispatch respondió {response.status_code}: {detail}")


async def _mark_dispatch_error(job_id: uuid.UUID, message: str) -> ScrapeJob:
    async with AsyncSessionLocal() as session:
        job = await session.get(ScrapeJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Scrape job not found")
        job.status = "error"
        job.error = message[:4000]
        job.updated_at = _now()
        await session.commit()
        await session.refresh(job)
        return job


@router.post("/jobs", response_model=ScrapeJobResponse)
async def start_scrape_job(
    body: StartScrapeJobRequest,
    current_user: dict = Depends(require_admin),
):
    method = (body.method or "regex").lower()
    async with AsyncSessionLocal() as session:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(CAST(:key AS bigint))"),
            {"key": SCRAPE_LOCK_KEY},
        )
        existing = await session.scalar(
            select(ScrapeJob)
            .where(ScrapeJob.status.in_(ACTIVE_STATUSES))
            .order_by(ScrapeJob.created_at.desc())
            .limit(1)
        )
        if existing is not None:
            if existing.source != body.source:
                raise HTTPException(status_code=409, detail=BUSY_DETAIL)
            return _to_response(existing)

        now = _now()
        job = ScrapeJob(
            id=uuid.uuid4(),
            source=body.source,
            method=method,
            status="queued",
            created_at=now,
            updated_at=now,
        )
        session.add(job)
        await session.commit()
        await session.refresh(job)
        job_id = job.id
        source = job.source

    try:
        await dispatch_scrape_workflow(job_id, source)
    except Exception as exc:
        job = await _mark_dispatch_error(job_id, str(exc))
        return _to_response(job)

    async with AsyncSessionLocal() as session:
        job = await session.get(ScrapeJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Scrape job not found")
        return _to_response(job)


@router.get("/jobs", response_model=list[ScrapeJobResponse])
async def list_scrape_jobs(
    limit: int = Query(default=8, ge=1, le=20),
    current_user: dict = Depends(require_admin),
):
    async with AsyncSessionLocal() as session:
        result = await session.scalars(
            select(ScrapeJob).order_by(ScrapeJob.created_at.desc()).limit(limit)
        )
        return [_to_response(job) for job in result.all()]


@router.get("/jobs/{job_id}", response_model=ScrapeJobResponse)
async def get_scrape_job(
    job_id: uuid.UUID,
    current_user: dict = Depends(require_admin),
):
    async with AsyncSessionLocal() as session:
        job = await session.get(ScrapeJob, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="Scrape job not found")
        return _to_response(job)
