import asyncio
import json
from urllib.parse import urlencode, urljoin

from scrapling.fetchers import AsyncStealthySession, FetcherSession
from scrapling.spiders import Request, Spider

from ..models import now
from ..parser import (
    HOST,
    SITE,
    Incomplete,
    article_header,
    body,
    count,
    key,
    next_link,
    search_batch,
    state,
)
from .comments import Blocked, check_status, collect


class YahooSpider(Spider):
    name = "yahoojpnews"
    allowed_domains = ("news.yahoo.co.jp",)
    concurrent_requests = 1
    logging_level = "CRITICAL"

    def __init__(self, job, crawldir):
        self.job = job
        self.cp = job.cp
        self.config = self.cp.job_config
        self.download_delay = self.config.download_delay
        self.position = {}
        self.fatal = None
        super().__init__(crawldir=crawldir, interval=300)

    def configure_sessions(self, manager):
        manager.add(
            "http",
            FetcherSession(impersonate="chrome", follow_redirects=False, timeout=30, retries=3),
            default=True,
        )
        manager.add(
            "browser",
            AsyncStealthySession(headless=True, network_idle=False, timeout=30000, retries=1),
            lazy=True,
        )

    async def is_blocked(self, response):
        # Handle rate limits once, without the Spider engine's automatic requeue.
        return False

    async def get(self, url, sid="http", **kwargs):
        for attempt in range(3):
            await asyncio.sleep(self.download_delay * (2**attempt))
            response = await self._session_manager.fetch(Request(url, sid=sid, **kwargs))
            if response.status < 500 or attempt == 2 or sid == "browser":
                break
        check_status(response.status, response.headers)
        if response.url != url:
            raise Incomplete("unexpected_redirect")
        return response

    async def search(self):
        keyword = self.config.keyword
        url = HOST + "/search?" + urlencode({"p": keyword})
        start = 1
        targets = {}
        info = self.cp.search = {"status": "partial"}
        try:
            while start:
                self.position = {"section": "search", "start": start}
                r = await self.get(url)
                batch = state(r)["search"] if start == 1 else json.loads(r.body)
                info.setdefault("total_first", batch["totalResults"])
                info["total_last"] = batch["totalResults"]
                start = search_batch(batch, start, targets)
                if info["total_first"] != info["total_last"]:
                    info["changed"] = True
                if start:
                    url = (
                        HOST
                        + "/api/public/search-feed?"
                        + urlencode(
                            {
                                "start": start,
                                "query": keyword,
                                "categories": "",
                                "qrw": "true",
                                "results": 50,
                                "ei": "utf-8",
                                "source": "other",
                            }
                        )
                    )
            if info.get("changed") or len(targets) != info["total_last"]:
                raise Incomplete("search_mismatch", expected=info["total_last"], actual=len(targets))
            info["status"] = "complete"
        except Exception as exc:  # noqa: BLE001 - preserve partial discovery on fetch or parser failure
            self.failure(url, exc, "search")
        finally:
            info["discovered"] = len(targets)
            self.cp.pending.update(targets)

    async def start_requests(self):
        if self.config.keyword:
            await self.search()
        else:
            for i, url in enumerate(self.config.urls, 1):
                self.cp.pending[key(url)[2]] = {"url": url, "source_order": i, "service_id": None}
        self.job.save()
        if not self.cp.reason:
            for target in self.cp.pending.values():
                if key(target["url"]) not in self.cp.completed_keys:
                    yield Request(target["url"])

    async def on_start(self, resuming=False):
        self.timer = None
        if self.config.storage == "s3_compatible":
            self.timer = asyncio.get_running_loop().call_later(30, self.flush_segments)
        if resuming:
            # Interrupted in-flight requests may be absent from the saved queue.
            queue = self._engine.scheduler
            waiting = {req.url for req in queue.snapshot()[0]}
            for target in self.cp.pending.values():
                url = target["url"]
                if url not in waiting and key(url) not in self.cp.completed_keys:
                    await queue.enqueue(Request(url, sid="http", dont_filter=True))

    def flush_segments(self):
        try:
            keys = self.job.output.flush()
            if keys:
                self.cp.completed_keys.update(keys)
                self.job.save()
            self.timer = asyncio.get_running_loop().call_later(30, self.flush_segments)
        except Exception as exc:  # noqa: BLE001 - propagate storage errors after Spider shutdown
            self.fatal = exc
            self.pause()

    async def on_close(self):
        if self.cp.search.get("status") == "partial" and not self.cp.reason:
            self.cp.reason = "error"
        if self.timer:
            self.timer.cancel()

    async def article(self, response, target):
        url = target["url"]
        ident = key(url)[2]
        data = state(response)
        detail = data.get("articleDetail") or data["expertArticle"]
        result = article_header(response, data, ident)
        pages = count(detail.get("maxPage", 1))
        if not pages:
            raise Incomplete("no_pages")
        parts = [body(response, detail)]
        for i in range(2, pages + 1):
            self.position = {"section": "article", "page": i}
            following = next_link(response, f"{url}?page={i}")
            if not following:
                raise Incomplete("missing_next_page")
            response = await self.get(following)
            page = state(response)["articleDetail"]
            if page["contentId"] != ident or page["currentPage"] != i or page["maxPage"] != pages:
                raise Incomplete("article_page_mismatch")
            parts.append(body(response, page))
        comments = []
        enabled = result["comment_status"] == "open"
        if enabled:
            comment_url = urljoin(HOST, data["commentShort"]["commentUrl"])
            if comment_url != url + "/comments":
                raise Incomplete("invalid_comments_url")
            comments = await collect(self, comment_url, ident)
        return dict(
            schema_version="yahoojpnews.post.v1",
            site_id=SITE,
            board_id="news",
            document_id_raw=ident,
            canonical_url=url,
            source_order=target["source_order"],
            service_id=target["service_id"],
            job_id=self.cp.job_id,
            run_id=self.cp.active_run_id,
            keyword=self.config.keyword,
            content={"text": "\n\n".join(parts)},
            comments=comments,
            comment_count=len(comments) if enabled else None,
            scraped_at=now(),
            **result,
        )

    async def parse(self, response):
        url = response.request.url
        ident = key(url)[2]
        if key(url) in self.cp.completed_keys:
            return
        self.position = {"section": "article", "page": 1}
        try:
            if response.status in (404, 410):
                self.job.report["unavailable_count"] += 1
                self.job.fail(url, "unavailable", "post", self.position, False)
                return
            if response.status >= 500:
                response = await self.get(url)
            check_status(response.status, response.headers)
            if response.url != url:
                raise Incomplete("article_redirect")
            item = await self.article(response, self.cp.pending[ident])
        except Exception as exc:  # noqa: BLE001 - isolate failed articles for retry
            self.failure(url, exc)
            return
        try:
            self.job.store(item)
        except Exception as exc:  # noqa: BLE001 - propagate storage errors after Spider shutdown
            self.fatal = exc
            self.pause()
            return
        yield None

    def failure(self, url, exc, stage="post"):
        blocked = isinstance(exc, Blocked)
        if blocked:
            self.cp.reason = "blocked"
            self.pause()
        details = self.position | getattr(exc, "details", {})
        self.job.fail(
            url,
            str(exc) if isinstance(exc, Incomplete) else type(exc).__name__,
            stage,
            details,
            not blocked,
        )

    async def on_error(self, request, error):
        self.position = {"section": "article", "page": 1}
        self.failure(request.url, error)
