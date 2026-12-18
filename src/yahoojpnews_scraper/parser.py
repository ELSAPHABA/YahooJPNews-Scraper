"""Parse public Yahoo!ニュース pages without evaluating their scripts."""

import json
import re
from datetime import UTC, datetime
from urllib.parse import urljoin, urlsplit

from scrapling import Selector

HOST = "https://news.yahoo.co.jp"
ARTICLE = re.compile(r"/(?:expert/)?articles/([a-zA-Z0-9_-]+)")
SITE = "yahoojpnews"


class Incomplete(ValueError):
    def __init__(self, reason, **details):
        self.details = details
        super().__init__(reason)


class Blocked(Incomplete):
    pass


def article_url(value):
    u = urlsplit(value)
    if u.scheme != "https" or u.netloc != "news.yahoo.co.jp" or not ARTICLE.fullmatch(u.path):
        raise ValueError("invalid article URL")
    return HOST + u.path


def key(url):
    return SITE, "news", article_url(url).rsplit("/", 1)[1]


def state(response):
    title = response.css("title::text").get("") or ""
    if re.search(
        r"captcha|just a moment|access denied|ログイン - Yahoo|不正なアクセス", title, re.IGNORECASE
    ):
        raise Blocked("access_required")
    for script in response.css("script::text").getall():
        match = re.match(r"\s*window\.__PRELOADED_STATE__\s*=\s*", script)
        if match:
            return json.JSONDecoder().raw_decode(str(script), match.end())[0]
    raise Incomplete("missing_initial_state")


def count(value):
    if type(value) is not int or value < 0:
        raise Incomplete("invalid_count")
    return value


def require_text(value):
    if not isinstance(value, str) or not value.strip():
        raise Incomplete("missing_text")
    return value


def timestamp(value):
    if value is None:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        raise Incomplete("timezone_missing")
    return dt.astimezone(UTC).isoformat()


def search_batch(batch, start, targets):
    total = count(batch["totalResults"])
    if batch.get("isError") or batch["startIndex"] != start:
        raise Incomplete("search_position", start=start)
    before = len(targets)
    for item in batch["contents"]:
        if not item.get("contentId") and not item.get("permalink") and item.get("viewType") == 1:
            continue
        url = article_url(item["permalink"])
        ident = key(url)[2]
        if ident != item["contentId"]:
            raise Incomplete("search_id_mismatch")
        targets.setdefault(
            ident, {"url": url, "source_order": len(targets) + 1, "service_id": item.get("serviceId")}
        )
    gained = len(targets) - before
    if batch.get("isLimit") or batch.get("isFeedLimit") or start + count(batch["itemsPerPage"]) > total:
        return None
    following = batch.get("start" if start == 1 else "nextStart")
    if not gained or type(following) is not int or following <= start:
        raise Incomplete("search_stalled", start=start)
    return following


def text_blocks(root, selector):
    blocks = [node.get_all_text(separator="", strip=False).strip() for node in root.css(selector)]
    return require_text("\n\n".join(filter(None, blocks)))


def body(response, article):
    if "paragraphs" not in article:
        html = re.sub(r"<br\s*/?>", "\n", require_text(article["body"]), flags=re.IGNORECASE)
        return text_blocks(Selector(html), "p, h2, h3, h4, li:not(:has(p)), blockquote:not(:has(p))")
    parts = []
    for paragraph in article["paragraphs"]:
        if paragraph.get("head"):
            parts.append(paragraph["head"])
        for block in paragraph["textDetails"]:
            if any("text" not in item for item in block["paragraphItems"]):
                return text_blocks(response, "#uamods h2, #uamods p.yjSlinkDirectlink")
            parts.append("".join(item["text"] for item in block["paragraphItems"]))
    return require_text("\n\n".join(filter(None, parts)))


def article_header(response, data, ident):
    article = data.get("articleDetail") or data["expertArticle"]
    if article["contentId"] != ident or article.get("paid") or article.get("currentPage", 1) != 1:
        raise Incomplete("unsupported_article")
    if "expertArticle" in data:
        metadata = next(
            (
                item
                for raw in response.css('script[type="application/ld+json"]::text').getall()
                if (item := json.loads(raw)).get("@type") == "NewsArticle"
            ),
            {},
        )
        title = article["title"]["text"]
        published = (
            metadata.get("datePublished") or response.css('meta[name="pubdate"]::attr(content)').get()
        )
        updated = metadata.get("dateModified")
        permission = article["comment"]["permission"]
    else:
        title = article["headline"]
        published = article["createDateTime"]
        updated = article.get("updateDateTime")
        permission = article["commentPermission"]
        if permission and not article.get("isCommentVisible"):
            raise Incomplete("comments_not_visible")
    reaction = data["articleReaction"]
    if reaction.get("isArticleReactionError"):
        raise Incomplete("reaction_error")
    reactions = {
        name + "_count": count(reaction["articleReactions"][name])
        for name in ("info", "clear", "newpov")
    }
    if type(permission) is not bool:
        raise Incomplete("unknown_comment_status")
    return {
        "title": require_text(title),
        "created_at": timestamp(require_text(published)),
        "updated_at": timestamp(updated),
        "reactions": reactions,
        "comment_status": "open" if permission else "disabled",
    }


def comment(item, ident, parent, order, observed):
    if item["commentArticleId"] != ident or item.get("isBlocked") or item.get("isVisible") is False:
        raise Incomplete("comment_inaccessible")
    cid = require_text(item["commentId"])
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", cid):
        raise Incomplete("invalid_comment_id")
    raw = item.get("postDate")
    absolute = timestamp(raw) if raw and re.match(r"^\d{4}-\d\d-\d\dT", raw) else None
    return {
        "comment_id_raw": cid,
        "parent_comment_id_raw": parent,
        "depth": int(parent is not None),
        "source_order": order,
        "content": require_text(item["text"]),
        "created_at_raw": raw,
        "created_at": absolute,
        "scraped_at": observed,
        "reply_to": item.get("replyTo"),
        "expected_replies": count(item["reply"]["totalResults"]) if parent is None else None,
        "reactions": {
            k + "_count": count(item[k + "Count"]) for k in ("empathy", "insight", "negative")
        },
    }


def next_link(response, expected):
    for link in response.css("a[href]"):
        if link.get_all_text().strip() == "次へ":
            url = urljoin(response.url, link.attrib["href"])
            if url == expected:
                return url
    return None
