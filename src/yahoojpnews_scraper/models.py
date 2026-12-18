from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .parser import article_url


def now():
    return datetime.now(UTC).isoformat()


class JobConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    job_id: str = Field(default_factory=lambda: uuid4().hex, pattern=r"^[a-zA-Z0-9_-]{1,100}$")
    keyword: str | None = Field(None, min_length=1)
    urls: list[str] = Field(default_factory=list)
    download_delay: float = Field(1.0, ge=0, allow_inf_nan=False)
    storage: Literal["local", "s3_compatible"] = "local"

    @model_validator(mode="after")
    def validate_source(self):
        if bool(self.keyword) == bool(self.urls):
            raise ValueError("provide either keyword or URL")
        self.urls = list(dict.fromkeys(article_url(url) for url in self.urls))
        return self


class Checkpoint(BaseModel):
    schema_version: Literal["yahoojpnews.checkpoint.v1"] = "yahoojpnews.checkpoint.v1"
    job_config: JobConfig
    job_id: str
    updated_at: str = Field(default_factory=now)
    status: Literal["running", "stopped", "completed"] = "running"
    reason: str | None = None
    completed_keys: set[tuple[str, str, str]] = Field(default_factory=set)
    active_run_id: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]+$")
    staging_ref: str | None = None
    crawl_state_ref: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]+$")
    run_started_at: str | None = None
    search: dict = Field(default_factory=dict)
    pending: dict[str, dict] = Field(default_factory=dict)
