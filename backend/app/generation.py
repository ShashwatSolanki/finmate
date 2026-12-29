"""Per-request progress. Direct API and CLI callers need no queue."""
import re
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from threading import Event, Lock
from uuid import UUID, uuid4

from app.agents.text_utils import answer_prose


@dataclass
class Job:
    owner: UUID
    request: object
    id: UUID = field(default_factory=uuid4)
    stage: str = "Queued"
    draft: str = ""
    verified_summary: str = ""
    result: object = None
    error: str = ""
    finished: float = 0
    cancelled: Event = field(default_factory=Event)
    lock: Lock = field(default_factory=Lock)
    committed: bool = False
    submitted: float = field(default_factory=time.monotonic)
    queue_ms: int = 0
    first_token_ms: int | None = None


current_job: ContextVar[Job | None] = ContextVar("current_job", default=None)


def checkpoint(stage):
    job = current_job.get()
    if job:
        if job.cancelled.is_set():
            raise InterruptedError()
        job.stage = stage
        job.draft = ""


def preview_verified_summary(summary):
    """Keep the calculated scenario visible while the model works on its advice."""
    job = current_job.get()
    if job:
        checkpoint("Preparing a recommendation")
        job.verified_summary = summary
        job.draft = summary


def commit_reply(db):
    job = current_job.get()
    if not job:
        db.commit()
        return
    with job.lock:
        checkpoint("Saving reply")
        db.commit()
        job.committed = True


def generation_options(tokenizer, *, selector=False):
    job = current_job.get()
    if not job:
        return {}
    from transformers import StoppingCriteriaList, TextStreamer

    if job.verified_summary and not selector:
        preview_verified_summary(job.verified_summary)
    else:
        checkpoint("Choosing account data" if selector else "Writing draft")

    class Preview(TextStreamer):
        def on_finalized_text(self, text, stream_end=False):
            if not hasattr(self, "buffer"):
                self.buffer = ""
            self.buffer += text
            prose = re.sub(r"^\s*\[AGENT:[^\]]*\]", "", self.buffer).strip()
            if not prose.startswith("["):
                job.draft = answer_prose(prose)[:3500]
                if job.draft and job.first_token_ms is None:
                    job.first_token_ms = round((time.monotonic() - job.submitted) * 1000)

    def cancelled(input_ids, scores, **kwargs):
        return job.cancelled.is_set()

    options = {"stopping_criteria": StoppingCriteriaList([cancelled])}
    if not selector and not job.verified_summary:
        options["streamer"] = Preview(tokenizer, skip_prompt=True, skip_special_tokens=True)
    return options
