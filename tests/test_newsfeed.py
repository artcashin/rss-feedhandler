"""The pool as OpenBB's documented newsfeed widget: a bare list of
{title, date, author, excerpt, body}, all strings, date ISO 8601."""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from rss_ticker.api import create_app
from rss_ticker.broadcast import Broadcaster
from rss_ticker.config import Config
from rss_ticker.newsfeed import EXCERPT_CHARS, excerpt_of, newsfeed_item, plain_text
from rss_ticker.store import NewArticle, Store

DOCUMENTED = {"title", "date", "author", "excerpt", "body"}


@pytest.fixture
def store():
    s = Store(":memory:")
    yield s
    s.close()


@pytest.fixture
def client(store):
    return TestClient(create_app(Config(), store, Broadcaster(store)))


def add(store, url, name, articles):
    fid = store.upsert_feed(url, name=name, now=0)
    store.insert_articles(fid, articles, now=10_000)
    return fid


def test_items_are_the_documented_five_string_fields_newest_first(client, store):
    add(store, "https://wire.example/rss", "Example Wire", [
        NewArticle("a", "Older", "https://wire.example/a", "<p>First &amp; <b>foremost</b>.</p>", 1000, "A. Writer"),
        NewArticle("b", "Newer", "https://wire.example/b", None, 2000),
    ])
    items = client.get("/api/newsfeed").json()
    assert isinstance(items, list)
    assert [i["title"] for i in items] == ["Newer", "Older"]
    for item in items:
        assert set(item) == DOCUMENTED
        assert all(isinstance(v, str) for v in item.values())
        # ISO 8601, and it says which zone.
        assert datetime.fromisoformat(item["date"].replace("Z", "+00:00")).tzinfo is not None
    older = items[1]
    assert older["date"] == "1970-01-01T00:16:40Z"
    assert older["author"] == "A. Writer"
    assert older["excerpt"] == "First & foremost."
    assert older["body"] == "First & foremost.\n\n[Read at Example Wire](https://wire.example/a)"


def test_the_feed_names_the_author_and_the_link_is_the_body_when_there_is_no_summary(client, store):
    add(store, "https://wire.example/rss", "Example Wire", [NewArticle("b", "Newer", "https://wire.example/b", None, 2000)])
    (item,) = client.get("/api/newsfeed").json()
    assert item["author"] == "Example Wire"
    assert item["excerpt"] == ""
    assert item["body"] == "[Read at Example Wire](https://wire.example/b)"


def test_an_undated_article_takes_the_time_it_was_first_seen(client, store):
    add(store, "https://wire.example/rss", "W", [NewArticle("u", "Undated", None, "text", None)])
    (item,) = client.get("/api/newsfeed").json()
    assert item["date"] == "1970-01-01T02:46:40Z"  # now=10_000 at insert
    assert item["body"] == "text"


def test_only_an_http_address_becomes_a_link_and_it_cannot_reshape_the_markdown():
    from rss_ticker.store import Article

    def article(link, summary="s"):
        return Article(1, 1, "g", "T", link, summary, None, 5, 5, 5, 5)

    assert newsfeed_item(article("javascript:alert(1)"), "W")["body"] == "s"
    assert newsfeed_item(article("ftp://x.example/a"), "W")["body"] == "s"
    assert newsfeed_item(article("not a url"), "W")["body"] == "s"
    body = newsfeed_item(article("https://x.example/a b)(c"), "W [x]")["body"]
    assert body == "s\n\n[Read at W \\[x\\]](https://x.example/a%20b%29%28c)"
    # No feed name: the host stands in.
    assert newsfeed_item(article("https://x.example/a"), None)["body"].endswith("[Read at x.example](https://x.example/a)")


def test_feed_text_cannot_open_a_link_an_image_or_html_in_the_body():
    from rss_ticker.store import Article

    hostile = "See [here](javascript:alert(1)) &lt;img src=x onerror=y&gt; and ![i](http://t.example/p.gif)"
    item = newsfeed_item(Article(1, 1, "g", "T", None, hostile, None, 5, 5, 5, 5), "W")
    assert item["body"] == "See \\[here\\](javascript:alert(1)) &lt;img src=x onerror=y> and !\\[i\\](http://t.example/p.gif)"
    # The excerpt is a plain string, not markdown: it is the text as read.
    assert item["excerpt"].startswith("See [here](javascript:alert(1)) <img src=x")


def test_summaries_become_text_and_long_ones_are_cut_on_a_word():
    assert plain_text("<p>One</p><p>two<br>three</p><script>x()</script><style>p{}</style>") == "One two three"
    # Decoded once: a summary escaped twice stays escaped once.
    assert plain_text("Fish &amp;amp; chips &lt;b&gt;") == "Fish &amp; chips <b>"
    assert plain_text(None) == "" and plain_text("") == ""
    long = " ".join(["word"] * 200)
    cut = excerpt_of(long)
    assert len(cut) <= EXCERPT_CHARS + 1 and cut.endswith("word…")
    assert excerpt_of("short") == "short"


def test_one_feed_can_be_asked_for_and_the_options_list_every_feed(client, store):
    wire = add(store, "https://wire.example/rss", "Wire", [NewArticle(f"w{i}", f"wire {i}", None, None, 5000 + i) for i in range(60)])
    quiet = add(store, "https://quiet.example/feed", None, [NewArticle("q", "Weekly note", None, None, 5)])
    assert client.get("/api/newsfeed/feeds").json() == [
        {"label": "All feeds", "value": ""},
        {"label": "Wire", "value": str(wire)},
        {"label": "https://quiet.example/feed", "value": str(quiet)},
    ]
    assert [i["title"] for i in client.get("/api/newsfeed", params={"feed": str(quiet)}).json()] == ["Weekly note"]
    # The widget's first option sends an empty value: every feed.
    assert len(client.get("/api/newsfeed", params={"feed": ""}).json()) == 50
    assert len(client.get("/api/newsfeed", params={"limit": 5}).json()) == 5
    assert client.get("/api/newsfeed", params={"feed": "abc"}).status_code == 400
    assert client.get("/api/newsfeed", params={"feed": "0"}).status_code == 400
    assert client.get("/api/newsfeed", params={"limit": 0}).status_code == 422
    assert client.get("/api/newsfeed", params={"feed": "999"}).json() == []


def test_an_empty_pool_is_an_empty_list(client):
    assert client.get("/api/newsfeed").json() == []


def test_the_manifest_publishes_the_widget_whether_or_not_live_tv_is_configured(client):
    widget = client.get("/widgets.json").json()["rss_news"]
    assert widget["type"] == "newsfeed"
    assert widget["endpoint"] == "/api/newsfeed"
    # No dataKey: the documented endpoint returns the list itself.
    assert "data" not in widget
    feed, limit = widget["params"]
    assert (feed["paramName"], feed["type"], feed["optionsEndpoint"], feed["value"]) == ("feed", "endpoint", "/api/newsfeed/feeds", "")
    assert (limit["paramName"], limit["value"]) == ("limit", 50)
