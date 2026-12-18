from uuid import uuid4

from ..models import Checkpoint, JobConfig, now
from ..outputs.local import LocalCheckpoints, append, encode, lines, post_key
from ..parser import article_url, key
from ..spider.yahoo import YahooSpider


class Job:
    def __init__(self, checkpoints, cp):
        self.cp = cp
        self.checkpoints = checkpoints
        self.report = {
            "job_id": cp.job_id,
            "collected_count": 0,
            "stored_count": 0,
            "failure_count": 0,
            "unavailable_count": 0,
            "parent_count": 0,
            "reply_count": 0,
            "output_refs": [],
        }

    def save(self):
        self.cp.updated_at = now()
        self.checkpoints.save(self.cp)

    def store(self, item):
        self.report["collected_count"] += 1
        committed = self.output.store(item)
        self.cp.completed_keys.update(committed)
        for c in item["comments"]:
            self.report["reply_count" if c["depth"] else "parent_count"] += 1
        if committed:
            self.save()

    def fail(self, url, reason, stage, details, retryable):
        self.report["failure_count"] += 1
        if "retry_after" in details:
            self.report["retry_after"] = details["retry_after"]
        record = {
            "schema_version": "yahoojpnews.failure.v1",
            "job_id": self.cp.job_id,
            "stage": stage,
            "reason": reason,
            "retryable": retryable,
            "url": url,
            "post_key": key(url) if stage == "post" else None,
            "safe_message": reason,
            "details": details,
            "created_at": now(),
        }
        append(self.output.failures, encode(record))

    def run(self):
        cp = self.cp
        if cp.active_run_id:
            old = self.checkpoints.output(cp)
            cp.completed_keys.update(old.recover())
            old.finalize()
            cp.active_run_id = cp.staging_ref = None
            self.save()
        previous = len(cp.completed_keys)
        cp.active_run_id = "run-" + uuid4().hex
        cp.reason = None
        cp.status = "running"
        cp.updated_at = cp.run_started_at = now()
        self.output = self.checkpoints.output(cp)
        cp.staging_ref = str(self.output.raw)
        if not cp.crawl_state_ref or cp.search.get("status") == "partial":
            cp.crawl_state_ref = cp.active_run_id
        crawl = self.checkpoints.base / ".crawl" / cp.job_id / cp.crawl_state_ref
        self.save()
        try:
            spider = YahooSpider(self, crawl)
            result = spider.start()
            if spider.fatal:
                raise spider.fatal
            if result.paused and not cp.reason:
                cp.reason = "manual_stop"
            committed, ref = self.output.finalize()
            cp.completed_keys.update(committed)
            cp.status = "stopped" if cp.reason else "completed"
            self.report.update(
                schema_version="yahoojpnews.job_report.v1",
                status=cp.status,
                reason=cp.reason,
                search=cp.search,
                run_id=cp.active_run_id,
                started_at=self.output.started,
                finished_at=now(),
                stored_count=len(cp.completed_keys) - previous,
                output_refs=[ref],
            )
            self.output.report(self.report)
        except BaseException:
            cp.status = "stopped"
            cp.reason = "error"
            self.save()
            raise
        cp.active_run_id = cp.staging_ref = None
        if cp.status == "completed":
            cp.pending.clear()
            cp.crawl_state_ref = None
        self.save()
        return self.report


def run_job(config: JobConfig, output_path=".", *, store=None):
    store = store or LocalCheckpoints(output_path)
    if store.load(config.job_id):
        raise ValueError("job already exists, use resume or a new job ID")
    return Job(store, Checkpoint(job_config=config, job_id=config.job_id)).run()


def resume_job(job_id=None, output_path=".", *, store=None):
    store = store or LocalCheckpoints(output_path)
    cp = store.load(job_id)
    if not cp or cp.status == "completed":
        raise ValueError("missing or completed checkpoint")
    if cp.job_id != cp.job_config.job_id or (job_id and cp.job_id != job_id):
        raise ValueError("invalid checkpoint ID")
    for ident, target in cp.pending.items():
        if key(target["url"])[2] != ident:
            raise ValueError("invalid checkpoint URL")
    return Job(store, cp).run()


def retry_parser_failures(
    failure_path, existing_success_path=None, output_path=".", *, store=None, **options
):
    existing = (
        {post_key(item) for item in lines(existing_success_path)} if existing_success_path else set()
    )
    urls = [
        article_url(item["url"])
        for item in lines(failure_path)
        if item["stage"] == "post" and item["retryable"] is True and key(item["url"]) not in existing
    ]
    if not urls:
        raise ValueError("no retryable posts")
    return run_job(JobConfig(urls=urls, **options), output_path, store=store)
