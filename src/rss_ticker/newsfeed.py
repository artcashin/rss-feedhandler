"""The pool as an OpenBB `newsfeed` widget.

OpenBB documents a newsfeed endpoint as a bare JSON list of items with five
string fields -- title, date (ISO 8601), author, excerpt, body (markdown) --
and nothing else (docs.openbb.co/workspace/developers/widget-types/newsfeed).
`/api/news` and `/ws/news` are this server's own wire and stay as they are;
this module is the same articles in the documented shape, for any client that
follows it.

The contract has no field for the article's address, so the address goes where
a client will show it: a markdown link at the end of the body.
"""

from __future__ import annotations

from datetime import datetime, timezone
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit

from .store import Article

# A preview, not the article. Cut on a word where one is near.
EXCERPT_CHARS = 280

# Markup whose text is not prose.
_SKIPPED = {"script", "style"}
# Tags that end a run of text: without a space here "one</p><p>two" reads "onetwo".
_BREAKING = {"p", "br", "div", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "blockquote"}


class _Text(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag, attrs):
        if tag in _SKIPPED:
            self._skipping += 1
        elif tag in _BREAKING:
            self.parts.append(" ")

    def handle_endtag(self, tag):
        if tag in _SKIPPED:
            self._skipping = max(0, self._skipping - 1)
        elif tag in _BREAKING:
            self.parts.append(" ")

    def handle_data(self, data):
        if not self._skipping:
            self.parts.append(data)


def plain_text(summary: str | None) -> str:
    """A feed summary as one line of text. Feeds send HTML, entities or both."""
    if not summary:
        return ""
    parser = _Text()
    try:
        parser.feed(summary)
        parser.close()
    except Exception:  # html.parser is lenient, but a summary is hostile input
        return ""
    # Entities are decoded once, by the parser. A summary that was escaped
    # twice stays escaped once: text that names a tag must not become one.
    return " ".join("".join(parser.parts).split())


def excerpt_of(text: str, limit: int = EXCERPT_CHARS) -> str:
    if len(text) <= limit:
        return text
    cut = text[:limit]
    space = cut.rfind(" ")
    if space >= limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;:-") + "…"


def iso_date(seconds: int) -> str:
    return datetime.fromtimestamp(seconds, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _link_target(link: str | None) -> str | None:
    """The address as a markdown link target, or None if it is not http(s).

    A feed's link is whatever the feed said. Only http and https reach a
    reader, and the characters that would end or reshape a markdown link are
    percent-encoded rather than trusted.
    """
    if not link:
        return None
    try:
        parts = urlsplit(link.strip())
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    return quote(link.strip(), safe=":/?#[]@!$&'*+,;=%~-._")


def _prose(text: str) -> str:
    """Feed text as markdown that says only what it says.

    The body is markdown and the text is whatever a feed sent, so the
    characters that would open a link, an image or raw HTML are escaped: a
    summary reading `[x](javascript:...)` or `<img ...>` is shown, not obeyed.
    """
    return _label(text).replace("<", "&lt;")


def _label(text: str) -> str:
    """Text safe inside a markdown link's brackets."""
    return text.replace("\\", "\\\\").replace("[", "\\[").replace("]", "\\]")


def newsfeed_item(article: Article, feed_name: str | None) -> dict:
    text = plain_text(article.summary)
    author = (article.author or "").strip() or (feed_name or "").strip()
    target = _link_target(article.link)
    prose = _prose(text)
    body = prose
    if target is not None:
        where = _label((feed_name or "").strip() or urlsplit(target).hostname or "the source")
        body = f"{prose}\n\n[Read at {where}]({target})" if prose else f"[Read at {where}]({target})"
    return {
        "title": article.title,
        # The article's own time where the feed gave one; else when it was first seen.
        "date": iso_date(article.published_at if article.published_at is not None else article.sort_at),
        "author": author,
        "excerpt": excerpt_of(text),
        "body": body,
    }


def newsfeed_widget() -> dict:
    """The manifest entry. Always published: the pool exists whether or not Live TV is configured."""
    return {
        "name": "RSS news",
        "description": (
            "Headlines from the feeds this server is polling, newest first. "
            "A feed is polled while a live News card subscribes to it."
        ),
        "category": "News",
        "type": "newsfeed",
        "endpoint": "/api/newsfeed",
        "gridData": {"w": 20, "h": 16},
        "source": ["RSS"],
        "params": [
            {
                "paramName": "feed",
                "type": "endpoint",
                "label": "Feed",
                "optionsEndpoint": "/api/newsfeed/feeds",
                "value": "",
                "optional": True,
            },
            {
                "paramName": "limit",
                "type": "number",
                "label": "Headlines",
                "value": 50,
                "optional": True,
            },
        ],
    }
