import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from scrapling.engines.toolbelt.custom import Response
from scrapling.spiders import SessionManager

from yahoojpnews_scraper import JobConfig, resume_job, retry_parser_failures, run_job
from yahoojpnews_scraper.outputs.local import LocalCheckpoints, encode, lines, post_key
from yahoojpnews_scraper.parser import HOST, Incomplete, article_url, search_batch
from yahoojpnews_scraper.processor import export, normalize
from yahoojpnews_scraper.spider.comments import add_comment, expand

URL = HOST + "/articles/abc"
CONFIG = JobConfig(job_id="test", urls=[URL], download_delay=0)


def page(i):
    return {
        "articleDetail": {
            "contentId": "abc",
            "currentPage": i,
            "maxPage": 2,
            "headline": "記事",
            "createDateTime": "2026-12-17T09:50:00.000Z",
            "commentPermission": True,
            "isCommentVisible": True,
            "paragraphs": [
                {"head": "H" + str(i), "textDetails": [{"paragraphItems": [{"text": "本文"}]}]}
            ],
        },
        "articleReaction": {"articleReactions": {"info": 36, "clear": 93, "newpov": 48}},
        "commentShort": {"commentUrl": "/articles/abc/comments"},
    }


def item(n):
    return {
        "commentId": str(n),
        "commentArticleId": "abc",
        "text": "a\nb",
        "postDate": "6時間前",
        "empathyCount": 0,
        "insightCount": 2,
        "negativeCount": 3,
        "reply": {"totalResults": 0},
    }


def comments(i):
    return {
        "commentParameter": {"commentPage": str(i)},
        "commentFull": {
            "commentGetStatus": "success",
            "parentOnlyCommentTotalCount": 75,
            "userCommentList": [item(n) for n in range((i - 1) * 10, min(i * 10, 75))],
        },
        "commentArticle": {"commentArticleId": "abc", "parentAndReplyCommentTotalCount": 75},
    }


@pytest.fixture
def pages(monkeypatch):
    pages = {URL: page(1), URL + "?page=2": page(2)}
    for i in range(1, 9):
        pages[URL + "/comments" + (f"?page={i}" if i > 1 else "")] = comments(i)

    async def fetch(self, request):
        obj = pages[request.url]
        status = obj if isinstance(obj, int) else 200
        html = b"<script>window.__PRELOADED_STATE__ = " + encode(obj) + b";</script>"
        if isinstance(obj, dict) and obj.get("pubdate"):
            html += f'<meta name="pubdate" content="{obj["pubdate"]}">'.encode()
        if status == 200:
            n = int(request.url.partition("?page=")[2] or 1)
            if n < (8 if "comments" in request.url else 2):
                html += f'<a href="?page={n + 1}">次へ</a>'.encode()
        response = Response(request.url, html, status, "", {}, {"retry-after": "15"}, {})
        response.request = request
        return response

    monkeypatch.setattr(SessionManager, "fetch", fetch)
    return pages


def test_local_export(tmp_path, pages):
    report = run_job(CONFIG, tmp_path)
    assert report["parent_count"] == 75 and report["stored_count"] == 1
    assert LocalCheckpoints(tmp_path).load("test").completed_keys == {("yahoojpnews", "news", "abc")}
    p = next(tmp_path.glob("outputs/test/*/job_*.jsonl"))
    [record] = lines(p)
    assert record["content"]["text"] == "H1\n\n本文\n\nH2\n\n本文"
    assert record["comments"][0]["created_at"] is None
    frames = normalize([p])
    assert frames["summary"].select("info_count", "parent_count", "reply_count").row(0) == (36, 75, 0)
    assert str(frames["posts"]["published_time_jst"][0]) == "18:50:00"
    assert export(tmp_path, "test", "jsonl")["comments"]["rows"] == 75
    with pytest.raises(ValueError, match="duplicate"):
        normalize([p, p])
    with pytest.raises(ValueError):
        resume_job("test", tmp_path)


def test_search_job_and_partial_resume(tmp_path, pages):
    data = {
        "totalResults": 2,
        "startIndex": 1,
        "itemsPerPage": 1,
        "isLimit": True,
        "contents": [{"permalink": URL, "contentId": "abc", "serviceId": "news"}],
    }
    pages[HOST + "/search?p=test"] = {"search": data}
    report = run_job(JobConfig(job_id="q", keyword="test", download_delay=0), tmp_path)
    assert report["status"] == "stopped" and report["stored_count"] == 1
    data["totalResults"] = 1
    resumed = resume_job("q", tmp_path)
    assert resumed["search"]["status"] == "complete" and resumed["stored_count"] == 0
    assert export(tmp_path, "q", "parquet")["posts"]["rows"] == 1


def test_expert_article(tmp_path, pages):
    url = HOST + "/expert/articles/abc"
    pages[url] = {
        "expertArticle": {
            "contentId": "abc",
            "title": {"text": "専門家"},
            "body": "<p>A<br>B</p>",
            "comment": {"permission": False},
        },
        "articleReaction": page(1)["articleReaction"],
    }
    report = run_job(JobConfig(urls=[url], download_delay=0), tmp_path)
    assert report["stored_count"] == 0  # Missing absolute publication date
    assert report["failure_count"] == 1
    pages[url]["pubdate"] = "2026-12-17T10:01:35+09:00"
    report = run_job(JobConfig(urls=[url], download_delay=0), tmp_path)
    assert report["stored_count"] == 1
    [record] = lines(next(p for p in tmp_path.glob("outputs/*/*/job_*.jsonl") if p.stat().st_size))
    assert record["created_at"] == "2026-12-17T01:01:35+00:00"
    assert record["content"]["text"] == "A\nB"


def test_no_comments(tmp_path, pages):
    pages[URL]["articleDetail"]["commentPermission"] = False
    run_job(CONFIG, tmp_path)
    p = next(tmp_path.glob("outputs/test/*/job_*.jsonl"))
    frames = normalize([p])
    assert frames["summary"]["parent_count"][0] is None
    assert frames["comments"].height == 0
    assert normalize([])["comments"].schema == frames["comments"].schema


def test_rate_limit_resume(tmp_path, pages):
    pages[URL] = 429
    report = run_job(CONFIG, tmp_path)
    assert report["status"] == "stopped" and report["retry_after"] == "15"
    pages[URL] = page(1)
    resumed = resume_job("test", tmp_path)
    assert resumed["stored_count"] == 1 and report["run_id"] != resumed["run_id"]
    assert len(list(tmp_path.glob("outputs/test/*/job_*.jsonl"))) == 2


def test_failure_retry(tmp_path, pages):
    pages[URL + "/comments"]["commentArticle"]["parentAndReplyCommentTotalCount"] = 90
    report = run_job(CONFIG, tmp_path)
    assert report["stored_count"] == 0 and report["failure_count"] == 1
    failure = next(tmp_path.glob("outputs/test/*/failures.jsonl"))
    pages[URL + "/comments"] = comments(1)
    assert retry_parser_failures(failure, output_path=tmp_path, download_delay=0)["stored_count"] == 1


def test_recover_after_storage_error(tmp_path, pages, monkeypatch):
    with monkeypatch.context() as m:
        from yahoojpnews_scraper.outputs.local import LocalOutput

        original = LocalOutput.store

        def interrupt(self, record):
            original(self, record)
            raise OSError("disk")

        m.setattr(LocalOutput, "store", interrupt)
        with pytest.raises(OSError):
            run_job(CONFIG, tmp_path)
    assert resume_job("test", tmp_path)["stored_count"] == 0
    assert len([post_key(r) for p in tmp_path.glob("outputs/test/*/job_*.jsonl") for r in lines(p)]) == 1


def test_search():
    targets = {}
    for start in range(1, 695, 50):
        size = min(50, 695 - start)
        rows = [
            {
                "contentId": str(n),
                "permalink": HOST + ("/expert" if n > 486 else "") + "/articles/" + str(n),
            }
            for n in range(start, start + size)
        ]
        if start == 1:
            rows.extend([{"viewType": 1}] * 10)
        next_start = search_batch(
            {
                "totalResults": 694,
                "startIndex": start,
                "itemsPerPage": size,
                "contents": rows,
                "start": 51,
                "nextStart": start + size,
                "isLimit": start == 651,
            },
            start,
            targets,
        )
        assert next_start == (start + 50 if start < 651 else None)
    assert len(targets) == 694 and sum("/expert/" in v["url"] for v in targets.values()) == 208
    with pytest.raises(Incomplete):
        search_batch(
            {"totalResults": 100, "startIndex": 51, "itemsPerPage": 10, "contents": [], "nextStart": 51},
            51,
            targets,
        )


@pytest.mark.parametrize(
    "url",
    [
        "https://news.yahoo.co.jp.evil/articles/x",
        "http://news.yahoo.co.jp/articles/x",
        URL + "/comments",
        HOST + "/articles/..",
        HOST + "@example.org/articles/x",
    ],
)
def test_invalid_url(url):
    with pytest.raises(ValueError):
        article_url(url)


def test_reply_pagination():
    starts = []

    class Page:
        def locator(self, *args):
            return self

        async def click(self, **kwargs):
            pass

        @asynccontextmanager
        async def expect_response(self, matches, **kwargs):
            start = 1 + 10 * len(starts)
            starts.append(start)
            url = (
                f"{HOST}/api/comment/properties/news_user/articles/abc/comments/root/reply?start={start}"
            )

            async def data():
                return {
                    "startIndex": start,
                    "totalResults": 35,
                    "comments": [item(i) for i in range(start, min(36, start + 10))],
                }

            async def event():
                r = SimpleNamespace(url=url, status=200, headers={}, json=data)
                assert matches(r)
                return r

            yield SimpleNamespace(value=event())

    rows = {}
    asyncio.run(expand(Page(), "abc", "root", "news_user", 35, rows, 0))
    assert starts == [1, 11, 21, 31] and len(rows) == 35
    assert all(x["depth"] == 1 and x["parent_comment_id_raw"] == "root" for x in rows.values())
    with pytest.raises(Incomplete):
        add_comment(rows, {"comment_id_raw": "1", "parent_comment_id_raw": "other"})
