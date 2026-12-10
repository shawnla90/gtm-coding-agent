#!/usr/bin/env python3
"""
scrape_reddit.py — Pull recent threads from tracked subreddits.

Uses the Apify actor `trudax/reddit-scraper-lite` to fetch top threads from
each source with platform='reddit' and status='active'. Inserts into
reddit_threads. Opt into SocialTap's `/v1/reddit/subreddit_posts` with
`REDDIT_THREADS_PROVIDER=socialtap` and `SOCIALTAP_API_KEY` (same SQLite writes).

Usage:
  python3 scripts/scrape_reddit.py                      # all active subreddits
  python3 scripts/scrape_reddit.py --subreddit LocalLLaMA  # single subreddit
  python3 scripts/scrape_reddit.py --window week        # day|week|month|year|all
  python3 scripts/scrape_reddit.py --max-items 50       # per subreddit
  python3 scripts/scrape_reddit.py --dry-run            # plan only
  REDDIT_THREADS_PROVIDER=socialtap python3 scripts/scrape_reddit.py
"""

from __future__ import annotations

import argparse
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import urlparse

from _lib import (
    fetch_socialtap_posts,
    finish_scrape_run,
    get_apify_token,  # noqa: F401
    get_db,
    get_provider,
    get_socialtap_key,
    run_apify_actor,
    start_scrape_run,
)

ACTOR_REDDIT = "trudax/reddit-scraper-lite"
SOCIALTAP_POSTS = "/v1/reddit/subreddit_posts"
VALID_WINDOWS = {"hour", "day", "week", "month", "year", "all"}
VALID_PROVIDERS = ("trudax", "socialtap")

# SocialTap's sort names, and how far back each --window reaches.
SOCIALTAP_SORTS = {"top": "popular", "new": "newest", "hot": "hot", "rising": "rising"}
WINDOW_SPANS = {
    "hour": timedelta(hours=1),
    "day": timedelta(days=1),
    "week": timedelta(days=7),
    "month": timedelta(days=30),
    "year": timedelta(days=365),
}


def reddit_threads_provider() -> str:
    """Return the configured Reddit threads provider (default trudax).

    Set ``REDDIT_THREADS_PROVIDER=socialtap`` to call SocialTap instead of
    ``trudax/reddit-scraper-lite``. Unknown values raise.
    """
    return get_provider("REDDIT_THREADS_PROVIDER", VALID_PROVIDERS)


def actor_call_for_subreddit(
    sub: str,
    sort: str,
    window: str,
    max_items: int,
    provider: str | None = None,
) -> tuple[str, dict]:
    """Return ``(actor_id, input_payload)`` for one subreddit.

    socialtap returns ``(path, query)`` for one GET. Like Reddit's ``?t=``,
    the window only applies to top, through ``since``.
    """
    provider = provider or reddit_threads_provider()
    if provider == "socialtap":
        query = {
            "url": f"https://www.reddit.com/r/{sub}/",
            "sort": SOCIALTAP_SORTS[sort],
            "limit": max_items,
        }
        if sort == "top" and window in WINDOW_SPANS:
            since = datetime.now(timezone.utc) - WINDOW_SPANS[window]
            query["since"] = since.strftime("%Y-%m-%dT%H:%M:%SZ")
        return SOCIALTAP_POSTS, query
    return (
        ACTOR_REDDIT,
        {
            "startUrls": [{"url": f"https://www.reddit.com/r/{sub}/{sort}/?t={window}"}],
            "maxItems": max_items,
            "scrollTimeout": 40,
            "includeNSFW": False,
            "skipComments": True,
            "searchPosts": True,
            "searchComments": False,
            "searchCommunities": False,
            "searchUsers": False,
        },
    )


def item_from_socialtap(post: dict) -> dict:
    """Map a SocialTap post onto the trudax fields the ingest loop reads."""
    reddit = (post.get("platform_specific") or {}).get("reddit") or {}
    return {
        "id": post["id"],
        "title": post.get("title") or "",
        "url": post["url"],
        "permalink": urlparse(post["url"]).path,
        "username": (post.get("author") or {}).get("username"),
        "body": post.get("text") or "",
        "score": reddit.get("score"),
        "numComments": (post.get("metrics") or {}).get("comment_count"),
        "createdAt": post.get("published_at"),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--subreddit")
    parser.add_argument("--window", default="week", choices=sorted(VALID_WINDOWS))
    parser.add_argument("--sort", default="top", choices=["top", "new", "hot", "rising"])
    parser.add_argument("--max-items", type=int, default=40)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    conn = get_db()
    conditions = ["platform = 'reddit'", "status = 'active'", "handle IS NOT NULL"]
    params: list = []
    if args.subreddit:
        conditions.append("handle = ?")
        params.append(args.subreddit)
    where = " AND ".join(conditions)

    subs = [
        dict(r)
        for r in conn.execute(
            f"SELECT id, handle, name FROM sources WHERE {where} ORDER BY handle",
            params,
        ).fetchall()
    ]

    if not subs:
        print("No matching subreddit sources found.")
        return 0

    provider = reddit_threads_provider()
    print(f"Found {len(subs)} subreddits (provider={provider}):")
    for s in subs:
        print(f"  [{s['id']:3}] r/{s['handle']}")

    if args.dry_run:
        for s in subs:
            actor, payload = actor_call_for_subreddit(
                s["handle"], args.sort, args.window, args.max_items, provider=provider
            )
            print(f"  would call {actor} with {payload}")
        print("\n(dry-run — no Apify calls made)")
        return 0

    if provider == "socialtap":
        get_socialtap_key()
    else:
        get_apify_token()
    run_id = start_scrape_run(
        conn,
        name="reddit-threads",
        target=",".join(s["handle"] for s in subs),
        platforms="reddit",
    )

    total_ingested = 0
    for s in subs:
        sub = s["handle"]
        print(f"\n── r/{sub} ({args.sort}, t={args.window}) ──")
        actor, payload = actor_call_for_subreddit(
            sub, args.sort, args.window, args.max_items, provider=provider
        )
        if provider == "socialtap":
            items = fetch_socialtap_posts(actor, payload)
            if items:
                items = [item_from_socialtap(p) for p in items if not p.get("is_nsfw")]
        else:
            items = run_apify_actor(actor, payload, timeout=600)
        if items is None:
            continue
        if not items:
            print("  (no threads returned)")
            continue

        added = 0
        for item in items:
            # Filter to post rows only; the actor also emits community + user metadata rows
            data_type = str(item.get("dataType") or "").lower()
            if data_type not in ("post", "", "thread"):
                continue
            external_id = str(
                item.get("id") or item.get("postId") or item.get("parsedId") or ""
            )
            title = (item.get("title") or "").strip()
            if not title:
                continue
            thread_url = (
                item.get("url")
                or item.get("postUrl")
                or (f"https://www.reddit.com{item.get('permalink')}" if item.get("permalink") else "")
            )
            permalink = item.get("permalink")
            author = item.get("username") or item.get("author")
            body = (item.get("body") or item.get("text") or "").strip()
            score = int(item.get("upVotes") or item.get("score") or 0)
            num_comments = int(item.get("numberOfComments") or item.get("numComments") or 0)
            created = item.get("createdAt") or item.get("created") or item.get("createdAtFormatted")
            if isinstance(created, (int, float)):
                created = datetime.utcfromtimestamp(created).strftime("%Y-%m-%dT%H:%M:%S+00:00")

            thread_eid = external_id or f"{sub}-{title[:60]}"
            try:
                cur = conn.execute(
                    """INSERT OR IGNORE INTO reddit_threads
                       (external_id, subreddit, title, url, permalink, author, body,
                        score, num_comments, created_utc, scrape_run_id)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        thread_eid,
                        sub,
                        title,
                        thread_url or permalink or "",
                        permalink,
                        author,
                        body,
                        score,
                        num_comments,
                        created,
                        run_id,
                    ),
                )
                if cur.rowcount > 0:
                    added += 1
                # Also insert into content_items so analyze_content.py picks it up.
                # This is how Reddit threads flow into the signal extraction pipeline.
                # Combine title + body so the analyzer has the full post context.
                composite_body = (title + "\n\n" + body).strip() if body else title
                conn.execute(
                    """INSERT OR IGNORE INTO content_items
                       (source_id, platform, external_id, url, content_type,
                        title, body, published_at,
                        engagement_likes, engagement_comments, engagement_shares, engagement_views,
                        scrape_run_id)
                       VALUES (?, 'reddit', ?, ?, 'thread', ?, ?, ?, ?, ?, 0, 0, ?)""",
                    (
                        s["id"],
                        f"reddit-{thread_eid}",
                        thread_url or permalink or "",
                        title,
                        composite_body,
                        created,
                        score,
                        num_comments,
                        run_id,
                    ),
                )
            except Exception as e:
                print(f"  ✗ insert failed: {e}")
        conn.commit()
        total_ingested += added
        print(f"  ✓ {added} threads added")

    finish_scrape_run(conn, run_id, items_ingested=total_ingested)
    print(f"\nDone. {total_ingested} total threads ingested across {len(subs)} subreddits.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
