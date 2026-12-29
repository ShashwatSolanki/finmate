"""Single-process inference queue. Only opaque job IDs are stored by the client."""
import asyncio
import json
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from threading import Lock
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.api.routes.chat import ChatRequest, chat_message
from app.db.models import ChatMessage, ChatSession, User
from app.db.session import SessionLocal, get_db
from app.generation import Job, checkpoint, current_job

router = APIRouter()
pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="finmate")
jobs: dict[UUID, Job] = {}
guard = Lock()
log = logging.getLogger(__name__)


def _run(job: Job):
    token = current_job.set(job)
    started = time.monotonic()
    job.queue_ms = round((started - job.submitted) * 1000)
    try:
        checkpoint("Checking records")
        with SessionLocal() as db:
            user = db.get(User, job.owner)
            if not user or not user.is_active:
                raise HTTPException(403)
            job.result = chat_message(job.request, db, user)
    except Exception as exc:
        if not job.cancelled.is_set():
            job.error = "Unable to finish this reply. Check your conversation and retry."
            log.warning("chat_job_failed id=%s type=%s", job.id, type(exc).__name__)
    finally:
        current_job.reset(token)
        job.draft = ""
        job.stage = "Stopped" if job.cancelled.is_set() else "Failed" if job.error else "Done"
        job.finished = time.monotonic()
        log.info("chat_job id=%s outcome=%s elapsed_ms=%d", job.id, job.stage, (job.finished-started)*1000)


def _prune():
    for key, job in list(jobs.items()):
        if job.finished and time.monotonic() - job.finished > 900:
            del jobs[key]


@router.post("/jobs", status_code=202)
def create_job(body: ChatRequest, current: User = Depends(get_current_user)):
    with guard:
        _prune()
        active = [j for j in jobs.values() if not j.finished]
        if len(active) >= 24 or sum(j.owner == current.id for j in active) >= 4:
            raise HTTPException(429, "The reply queue is full. Try again shortly.")
        if body.session_id and any(j.owner == current.id and j.request.session_id == body.session_id
                                   and not j.cancelled.is_set() for j in active):
            raise HTTPException(409, "A reply is already running in this chat.")
        if len(jobs) >= 128:
            del jobs[next(key for key, j in jobs.items() if j.finished)]
        job = Job(current.id, body)
        jobs[job.id] = job
        pool.submit(_run, job)
        return {"id": job.id}


def _owned(job_id, owner):
    with guard:
        _prune()
        job = jobs.get(job_id)
        if not job or job.owner != owner:
            raise HTTPException(404, "Reply unavailable. Check chat history before retrying.")
        return job


@router.get("/jobs/{job_id}")
def status(job_id: UUID, current: User = Depends(get_current_user)):
    job = _owned(job_id, current.id)
    return {"id": job.id, "stage": job.stage, "draft": job.draft, "request": job.request,
            "result": job.result, "error": job.error, "cancelled": job.cancelled.is_set()}


async def _events(job):
    """Send only changes, with a heartbeat for idle proxies."""
    previous = None
    last_frame = 0
    while True:
        frame = {"id": str(job.id), "stage": job.stage, "draft": job.draft,
                 "error": job.error, "cancelled": job.cancelled.is_set()}
        if job.result:
            frame["result"] = jsonable_encoder(job.result)
        if frame != previous or time.monotonic() - last_frame >= 10:
            yield json.dumps(frame, ensure_ascii=False) + "\n"
            previous = frame
            last_frame = time.monotonic()
        if frame.get("result") or frame["error"] or frame["cancelled"]:
            return
        await asyncio.sleep(0.10)


@router.get("/jobs/{job_id}/events")
def events(job_id: UUID, current: User = Depends(get_current_user), db: Session = Depends(get_db)):
    job = _owned(job_id, current.id)
    # Release the read transaction before waiting for inference.
    db.close()
    return StreamingResponse(_events(job), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


@router.delete("/jobs/{job_id}")
def cancel(job_id: UUID, current: User = Depends(get_current_user)):
    job = _owned(job_id, current.id)
    with job.lock:
        if not job.committed:
            job.cancelled.set()
    return {"cancelled": job.cancelled.is_set()}


@router.patch("/messages/{message_id}/feedback")
def feedback(message_id: UUID, rating: Literal["up", "down", "clear"],
             db: Session = Depends(get_db), current: User = Depends(get_current_user)):
    row = db.scalar(select(ChatMessage).join(ChatSession).where(
        ChatSession.user_id == current.id, ChatMessage.id == message_id, ChatMessage.role == "assistant"))
    if not row:
        raise HTTPException(404, "Reply not found.")
    meta = dict(row.metadata_ or {})
    meta.pop("rating", None)
    if rating != "clear":
        meta["rating"] = rating
    row.metadata_ = meta
    db.commit()
    return {"rating": rating}
