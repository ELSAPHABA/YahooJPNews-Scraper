import asyncio
import re
from urllib.parse import parse_qs, urlsplit

from patchright.async_api import TimeoutError as BrowserTimeout

from ..models import now
from ..parser import HOST, Blocked, Incomplete, comment, count, next_link, state


def check_status(status, headers):
    if status in (401, 403, 429):
        raise Blocked(f"http_{status}", retry_after=headers.get("retry-after"))
    if status != 200:
        raise Incomplete(f"http_{status}")


def add_comment(rows, row):
    cid = row["comment_id_raw"]
    if cid in rows and rows[cid]["parent_comment_id_raw"] != row["parent_comment_id_raw"]:
        raise Incomplete("parent_conflict", comment_id=cid)
    rows.setdefault(cid, row)


async def expand(page, ident, parent, prop, expected, rows, delay):
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", prop):
        raise Incomplete("invalid_property")
    endpoint = f"{HOST}/api/comment/properties/{prop}/articles/{ident}/comments/{parent}/reply"
    button = page.locator(
        f'button[data-cl-params*="_cl_link:opnre;"][data-cl-params*="cmt_id:{parent};"]'
    )
    box = button.locator("xpath=ancestor::li[1]")
    start = 1
    seen = set()
    while start <= expected:

        def matches(r, start=start):
            u = urlsplit(r.url)
            return r.url.split("?")[0] == endpoint and parse_qs(u.query).get("start") == [str(start)]

        await asyncio.sleep(delay)
        async with page.expect_response(matches, timeout=15000) as event:
            await button.click(timeout=10000)
        response = await event.value
        check_status(response.status, response.headers)
        batch = await response.json()
        if batch["startIndex"] != start or count(batch["totalResults"]) != expected:
            raise Incomplete(
                "reply_total_changed", start=start, expected=expected, actual=batch["totalResults"]
            )
        before = len(seen)
        for offset, item in enumerate(batch["comments"]):
            row = comment(item, ident, parent, start + offset, now())
            add_comment(rows, row)
            seen.add(row["comment_id_raw"])
        if len(seen) == before:
            raise Incomplete("reply_stalled", start=start)
        start += len(batch["comments"])
        button = box.locator(
            'button[data-cl-params*="_cl_vmodule:cmtload;"][data-cl-params*="_cl_link:more;"]'
        )
    if len(seen) != expected:
        raise Incomplete("reply_mismatch", expected=expected, actual=len(seen))


async def collect(spider, url, ident):
    rows = {}
    parent_count = 0
    totals = None
    page_no = 1
    current = url
    while current:
        spider.position = {"section": "comments", "page": page_no}
        response = await spider.get(current)
        data = state(response)
        full = data["commentFull"]
        meta = data["commentArticle"]
        if (
            meta["commentArticleId"] != ident
            or full["commentGetStatus"] != "success"
            or int(data["commentParameter"]["commentPage"]) != page_no
        ):
            raise Incomplete("comment_page_error")
        counts = (
            count(full["parentOnlyCommentTotalCount"]),
            count(meta["parentAndReplyCommentTotalCount"]),
        )
        if totals is not None and totals != counts:
            raise Incomplete("comment_total_changed", expected=totals, actual=counts)
        totals = counts
        parents = []
        before = len(rows)
        for item in full["userCommentList"]:
            cid = item["commentId"]
            row = comment(item, ident, None, parent_count + 1, now())
            if cid not in rows:
                parent_count += 1
                if row["expected_replies"]:
                    parents.append((cid, item["propertyId"], row["expected_replies"]))
            add_comment(rows, row)
        if any(x.get("commentId") not in rows for x in full.get("commentatorComment") or []):
            raise Incomplete("unverified_commentator")
        if parents:
            # Scrapling logs page_action exceptions internally. Propagate the result explicitly.
            error = Incomplete("browser_action_missing")

            async def action(page, current=current, parents=parents):
                nonlocal error
                try:
                    if page.url != current:
                        raise Incomplete("comment_redirect")
                    for cid, prop, total in parents:
                        spider.position.update(section="replies", parent_id=cid)
                        await expand(page, ident, cid, prop, total, rows, spider.download_delay)
                    error = None
                except Exception as exc:  # noqa: BLE001 - re-raised outside the Scrapling callback
                    error = exc

            for attempt in range(2):
                try:
                    await spider.get(current, sid="browser", page_action=action)
                    if error:
                        raise error
                    break
                except (BrowserTimeout, TimeoutError):
                    if attempt:
                        raise
                    await asyncio.sleep(2)
        page_no += 1
        current = next_link(response, f"{url}?page={page_no}")
        if current and len(rows) == before:
            raise Incomplete("comment_stalled")
    actual = parent_count, len(rows)
    if actual != totals:
        raise Incomplete("comment_mismatch", expected=totals, actual=actual)
    return list(rows.values())
