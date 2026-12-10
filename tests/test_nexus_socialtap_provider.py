#!/usr/bin/env python3
"""Unit tests for the nexus-intel SocialTap provider switch (no network)."""

from __future__ import annotations

import importlib.util
import io
import json
import os
import sys
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "starters" / "nexus-intel" / "scripts"
SAMPLE = json.loads((ROOT / "tests" / "fixtures" / "socialtap_posts_sample.json").read_text())


def _load(name: str):
    """Load a nexus-intel script without executing its CLI main."""
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
        assert spec and spec.loader
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod
    finally:
        sys.path.remove(str(SCRIPTS))


def _page(body: dict) -> io.BytesIO:
    return io.BytesIO(json.dumps(body).encode())


linkedin = _load("scrape_linkedin")
x = _load("scrape_x")
reddit = _load("scrape_reddit")
lib = sys.modules["_lib"]


class ProviderSwitchTests(unittest.TestCase):
    """Apify stays the default; socialtap is accepted everywhere."""

    def test_defaults_unchanged(self) -> None:
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(linkedin.linkedin_posts_provider(), "harvestapi")
            self.assertEqual(x.x_posts_provider(), "apidojo")
            self.assertEqual(reddit.reddit_threads_provider(), "trudax")

    def test_socialtap_opt_in(self) -> None:
        env = {
            "LINKEDIN_POSTS_PROVIDER": "socialtap",
            "X_POSTS_PROVIDER": "SocialTap",
            "REDDIT_THREADS_PROVIDER": " socialtap ",
        }
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(linkedin.linkedin_posts_provider(), "socialtap")
            self.assertEqual(x.x_posts_provider(), "socialtap")
            self.assertEqual(reddit.reddit_threads_provider(), "socialtap")

    def test_unknown_provider_raises(self) -> None:
        with patch.dict(os.environ, {"X_POSTS_PROVIDER": "not-a-provider"}, clear=True), self.assertRaises(ValueError):
            x.x_posts_provider()


class SocialTapRequestTests(unittest.TestCase):
    """Each connector plans one GET per source with the right query."""

    def test_linkedin_company_from_handle(self) -> None:
        source = {"id": 3, "handle": "apify", "url": None, "relevance": "competitor"}
        path, query = linkedin.actor_call_for_source(
            source, 20, provider="socialtap", since="2026-10-01"
        )
        self.assertEqual(path, "/v1/linkedin/posts")
        self.assertEqual(
            query,
            {"handle": "https://www.linkedin.com/company/apify", "limit": 20, "since": "2026-10-01"},
        )

    def test_linkedin_member_without_age_filter(self) -> None:
        source = {"id": 1, "handle": "satyanadella", "url": "https://www.linkedin.com/in/satyanadella/"}
        _, query = linkedin.actor_call_for_source(source, 30, provider="socialtap")
        self.assertEqual(query, {"handle": "https://www.linkedin.com/in/satyanadella", "limit": 30})

    def test_x(self) -> None:
        source = {"id": 7, "handle": "@example"}
        self.assertEqual(
            x.actor_call_for_source(source, 40, "2026-11-01", "2026-11-22", provider="socialtap"),
            ("/v1/x/posts", {"handle": "example", "since": "2026-11-01", "limit": 40}),
        )
        actor, payload = x.actor_call_for_source(source, 40, "2026-11-01", "2026-11-22", provider="apidojo")
        self.assertEqual(actor, "apidojo/tweet-scraper")
        self.assertEqual(payload["twitterHandles"], ["example"])

    def test_reddit_top_window_becomes_since(self) -> None:
        path, query = reddit.actor_call_for_subreddit("sales", "top", "week", 40, provider="socialtap")
        self.assertEqual(path, "/v1/reddit/subreddit_posts")
        self.assertEqual(query["url"], "https://www.reddit.com/r/sales/")
        self.assertEqual(query["sort"], "popular")
        self.assertEqual(query["limit"], 40)
        self.assertIn("since", query)

    def test_reddit_window_ignored_off_top(self) -> None:
        _, query = reddit.actor_call_for_subreddit("sales", "new", "week", 40, provider="socialtap")
        self.assertEqual(query["sort"], "newest")
        self.assertNotIn("since", query)
        _, query = reddit.actor_call_for_subreddit("sales", "top", "all", 40, provider="socialtap")
        self.assertNotIn("since", query)

    def test_reddit_trudax_payload_unchanged(self) -> None:
        actor, payload = reddit.actor_call_for_subreddit("sales", "top", "week", 40, provider="trudax")
        self.assertEqual(actor, "trudax/reddit-scraper-lite")
        self.assertEqual(payload["startUrls"], [{"url": "https://www.reddit.com/r/sales/top/?t=week"}])
        self.assertEqual(payload["maxItems"], 40)


class SocialTapMappingTests(unittest.TestCase):
    """Posts map onto the fields each ingest loop already reads."""

    def test_linkedin(self) -> None:
        post, repost = SAMPLE["linkedin"]["data"]
        item = linkedin.item_from_socialtap(post)
        self.assertEqual(item["id"], "7400000000000000001")
        self.assertEqual(item["linkedinUrl"], post["url"])
        self.assertEqual(item["content"], post["text"])
        self.assertEqual(item["postedAt"], "2026-11-10T18:09:34Z")
        self.assertEqual(item["engagement"], {"likes": 562, "comments": 36, "shares": 12, "views": None})
        self.assertEqual(item["author"], {"pictureUrl": "https://example.com/example-co.jpg"})
        # The reposted post's author is someone else: no avatar for the source.
        self.assertNotIn("author", linkedin.item_from_socialtap(repost))

    def test_x(self) -> None:
        post, repost = SAMPLE["x"]["data"]
        item = x.item_from_socialtap(post)
        self.assertEqual(item["createdAt"], "2026-11-09T16:45:44+00:00")
        self.assertEqual(
            (item["likeCount"], item["replyCount"], item["retweetCount"], item["viewCount"]),
            (29, 4, 3, 1200),
        )
        self.assertFalse(item["isRetweet"])
        self.assertTrue(x.item_from_socialtap(repost)["isRetweet"])

    def test_reddit(self) -> None:
        (post,) = SAMPLE["reddit"]["data"]
        item = reddit.item_from_socialtap(post)
        self.assertEqual(item["id"], "t3_abc123")
        self.assertEqual(item["permalink"], "/r/sales/comments/abc123/sample_thread/")
        self.assertEqual(item["username"], "example_user")
        self.assertEqual(item["body"], "Thread body.")
        self.assertEqual((item["score"], item["numComments"]), (57, 14))
        self.assertEqual(item["createdAt"], "2026-11-02T15:18:53Z")


class FetchSocialTapPostsTests(unittest.TestCase):
    """The shared client pages with the cursor and stops at the limit."""

    def setUp(self) -> None:
        env = patch.dict(os.environ, {"SOCIALTAP_API_KEY": "test-key"})
        env.start()
        self.addCleanup(env.stop)

    def test_follows_cursor_until_limit(self) -> None:
        first = SAMPLE["x"]
        second = {"data": [dict(first["data"][0], id="3")], "page": {"has_more": True, "next_cursor": "c3"}}
        requests = []

        def urlopen(req, timeout):
            requests.append(req)
            return _page(first if len(requests) == 1 else second)

        with patch.object(lib.urllib.request, "urlopen", side_effect=urlopen):
            items = lib.fetch_socialtap_posts("/v1/x/posts", {"handle": "example", "limit": 3})

        self.assertEqual([i["id"] for i in items], ["2000000000000000001", "2000000000000000002", "3"])
        self.assertEqual(len(requests), 2)
        self.assertEqual(requests[0].get_header("X-api-key"), "test-key")
        second_query = parse_qs(urlparse(requests[1].full_url).query)
        self.assertEqual(second_query, {"handle": ["example"], "limit": ["1"], "cursor": ["c2"]})

    def test_error_returns_none(self) -> None:
        body = io.BytesIO(json.dumps({"error": {"code": "not_found", "message": "No such account"}}).encode())
        err = urllib.error.HTTPError("https://socialtap.dev/v1/x/posts", 404, "Not Found", {}, body)
        with patch.object(lib.urllib.request, "urlopen", side_effect=err):
            self.assertIsNone(lib.fetch_socialtap_posts("/v1/x/posts", {"handle": "nobody", "limit": 5}))


if __name__ == "__main__":
    unittest.main()
