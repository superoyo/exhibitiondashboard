"""Apify client for the clockworks/tiktok-scraper actor.

Uses the async pattern (start run → poll → fetch dataset) rather than run-sync,
because 41 profiles take ~90s which can exceed the sync endpoint's timeout.
See brief section 6.
"""
from __future__ import annotations

import datetime as dt
import logging
import time
from typing import Any, Dict, List, Tuple

import httpx

from app import config

log = logging.getLogger("apify")

BASE = "https://api.apify.com/v2"
TERMINAL_OK = {"SUCCEEDED"}
TERMINAL_BAD = {"FAILED", "ABORTED", "TIMED-OUT", "TIMED_OUT"}


class ApifyError(RuntimeError):
    pass


def _build_input(usernames: List[str], oldest_date: str) -> Dict[str, Any]:
    """Actor input payload (brief section 6.2). All media downloads disabled to
    keep cost/time down; date filter limits to the trailing window."""
    return {
        "profiles": usernames,
        "resultsPerPage": config.RESULTS_PER_PAGE,
        "profileScrapeSections": ["videos"],
        "profileSorting": "latest",
        "excludePinnedPosts": False,
        "oldestPostDateUnified": oldest_date,
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
        "shouldDownloadSubtitles": False,
        "shouldDownloadSlideshowImages": False,
        "shouldDownloadAvatars": False,
    }


def run_scrape(
    usernames: List[str],
    oldest_date: str,
    *,
    poll_interval: float = 10.0,
    timeout_s: float = 300.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape KOL PROFILES (trailing window) — used by the live tracker."""
    return _execute(_build_input(usernames, oldest_date),
                    poll_interval=poll_interval, timeout_s=timeout_s)


def _build_post_input(post_urls: List[str]) -> Dict[str, Any]:
    """Actor input to scrape SPECIFIC posts by URL (campaign report mode)."""
    return {
        "postURLs": post_urls,
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
        "shouldDownloadSubtitles": False,
        "shouldDownloadSlideshowImages": False,
        "shouldDownloadAvatars": False,
    }


def run_scrape_posts(
    post_urls: List[str],
    *,
    poll_interval: float = 10.0,
    timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape SPECIFIC posts by URL — used by the campaign report refresh.

    tolerate_failure=True: if one bad URL makes the whole Apify run end FAILED,
    still return whatever posts were scraped before it failed (instead of
    discarding everything). This is what keeps a single broken link from
    wiping out the rest of the roster's data."""
    return _execute(_build_post_input(post_urls),
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_tiktok_backup(
    post_urls: List[str], backup: str, *, poll_interval: float = 5.0, timeout_s: float = 120.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Read specific TikTok posts with a backup actor, one of
    config.TIKTOK_BACKUP_ACTORS (KeyError for any other name)."""
    payload: Dict[str, Any] = {"postURLs": post_urls}
    if backup == "apidojo":
        payload["location"] = "TH"  # clips may be viewable in some countries only
    return _execute(payload, actor_id=config.TIKTOK_BACKUP_ACTORS[backup],
                    poll_interval=poll_interval, timeout_s=timeout_s, tolerate_failure=True)


def run_scrape_profiles(
    usernames: List[str],
    *,
    poll_interval: float = 8.0,
    timeout_s: float = 300.0,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Lightweight profile scrape (resultsPerPage=1) to grab avatar + followers
    without needing post links. Used for the 'fetch profile pics' action."""
    payload = {
        "profiles": usernames,
        "resultsPerPage": 1,
        "profileScrapeSections": ["videos"],
        "profileSorting": "latest",
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
        "shouldDownloadSubtitles": False,
        "shouldDownloadSlideshowImages": False,
        "shouldDownloadAvatars": False,
    }
    return _execute(payload, poll_interval=poll_interval, timeout_s=timeout_s)


def run_scrape_fb(
    post_urls: List[str],
    *,
    poll_interval: float = 8.0,
    timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape specific Facebook posts by URL (campaign report — FB pages)."""
    payload = {"startUrls": [{"url": u} for u in post_urls], "resultsLimit": 1}
    return _execute(payload, actor_id=config.FB_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_comments_tiktok(
    post_urls: List[str],
    *,
    per_post: int = 0,
    poll_interval: float = 10.0,
    timeout_s: float = 600.0,
    tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Comment TEXT under specific TikTok posts.

    tolerate_failure defaults True: comment scraping runs over a whole roster,
    and one deleted or private post must not discard every other post's
    comments."""
    payload = {
        "postURLs": post_urls,
        "commentsPerPost": per_post or config.COMMENTS_PER_POST,
        # Replies are collected too — they carry real product talk (answers to
        # "ซื้อที่ไหน", follow-up complaints). They are drawn from the SAME
        # commentsPerPost budget, so the per-comment cap keeps one long thread
        # from crowding out other commenters.
        "maxRepliesPerComment": config.REPLIES_PER_COMMENT,
    }
    return _execute(payload, actor_id=config.TIKTOK_COMMENTS_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_comments_fb(
    post_urls: List[str],
    *,
    per_post: int = 0,
    poll_interval: float = 8.0,
    timeout_s: float = 600.0,
    tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Comment TEXT under specific Facebook posts.

    NOTE `resultsLimit` here is per START URL, not per run — same shape as
    run_scrape_fb above, and nested replies come out of that same budget."""
    payload = {
        "startUrls": [{"url": u} for u in post_urls],
        "resultsLimit": per_post or config.COMMENTS_PER_POST,
        # up to 3 levels of replies, drawn from the same resultsLimit budget
        "includeNestedComments": True,
    }
    return _execute(payload, actor_id=config.FB_COMMENTS_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_posts_with_video(
    post_urls: List[str],
    *,
    poll_interval: float = 10.0,
    timeout_s: float = 600.0,
    tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape specific TikTok posts WITH the video files downloaded to Apify
    storage (item['mediaUrls'] points at the stored file). Used by the tie-in
    frame extraction — noticeably more expensive than a stat scrape."""
    payload = {
        "postURLs": post_urls,
        "shouldDownloadVideos": True,
        "shouldDownloadCovers": False,
        "shouldDownloadSubtitles": False,
        "shouldDownloadSlideshowImages": False,
        "shouldDownloadAvatars": False,
    }
    return _execute(payload, poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_fb_reels(
    page_urls: List[str],
    *,
    results_limit: int = 50,
    poll_interval: float = 8.0,
    timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape recent reels of Facebook PAGES — apify/facebook-reels-scraper
    accepts only page URLs (a direct /reel/<id> URL yields nothing). The caller
    matches the wanted reel ids among the page's recent reels; this is the only
    actor that returns reel VIEW counts."""
    payload = {"startUrls": [{"url": u} for u in page_urls],
               "resultsLimit": results_limit}
    return _execute(payload, actor_id=config.FB_REEL_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_ig(
    post_urls: List[str], *, poll_interval: float = 8.0, timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape specific Instagram posts/reels by URL (best-effort)."""
    payload = {"directUrls": post_urls, "resultsType": "posts", "resultsLimit": 1,
               "addParentData": False}
    return _execute(payload, actor_id=config.IG_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_yt(
    post_urls: List[str], *, poll_interval: float = 8.0, timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape specific YouTube videos/shorts by URL (best-effort)."""
    payload = {"startUrls": [{"url": u} for u in post_urls],
               "maxResults": 1, "maxResultsShorts": 1, "downloadSubtitles": False}
    return _execute(payload, actor_id=config.YT_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_ig_profiles(
    usernames: List[str], *, poll_interval: float = 8.0, timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape Instagram PROFILES by username (followers/avatar/full name)."""
    payload = {"usernames": list(usernames)}
    return _execute(payload, actor_id=config.IG_PROFILE_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_fb_pages(
    page_urls: List[str], *, poll_interval: float = 8.0, timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape Facebook PAGES by URL (followers/likes/avatar)."""
    payload = {"startUrls": [{"url": u} for u in page_urls]}
    return _execute(payload, actor_id=config.FB_PAGES_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


# ---- Channel form ("ฟอร์มช่อง") — latest N posts from the channel page ------
# Used by app/channel_form.py to build per-channel baselines. Deliberately no
# date filter on TikTok: the date-filter add-on costs extra per clip, and
# "latest N" already says what we mean.

def run_scrape_channel_tiktok(
    usernames: List[str], per: int = 10, *, poll_interval: float = 8.0,
    timeout_s: float = 480.0, tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Latest `per` videos of each TikTok profile (batched — one run fee)."""
    payload = {
        "profiles": list(usernames),
        "resultsPerPage": per,
        "profileScrapeSections": ["videos"],
        "profileSorting": "latest",
        "excludePinnedPosts": False,
        "shouldDownloadVideos": False,
        "shouldDownloadCovers": False,
        "shouldDownloadSubtitles": False,
        "shouldDownloadSlideshowImages": False,
        "shouldDownloadAvatars": False,
    }
    return _execute(payload, poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_channel_ig(
    profile_urls: List[str], per: int = 10, *, poll_interval: float = 8.0,
    timeout_s: float = 480.0, tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Latest `per` posts of each Instagram profile (batched)."""
    payload = {"directUrls": list(profile_urls), "resultsType": "posts",
               "resultsLimit": per, "addParentData": False}
    return _execute(payload, actor_id=config.IG_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_channel_yt(
    channel_url: str, per: int = 10, *, poll_interval: float = 8.0,
    timeout_s: float = 480.0, tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Latest `per` videos of ONE YouTube channel — per channel, so the item
    →channel attribution never depends on the actor's name fields."""
    payload = {"startUrls": [{"url": channel_url}], "maxResults": per,
               "maxResultsShorts": per, "downloadSubtitles": False,
               "sortVideosBy": "NEWEST"}
    return _execute(payload, actor_id=config.YT_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_channel_fb(
    page_url: str, per: int = 10, *, poll_interval: float = 8.0,
    timeout_s: float = 480.0, tolerate_failure: bool = True,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Latest `per` posts of ONE Facebook page (same per-channel reasoning)."""
    payload = {"startUrls": [{"url": page_url}], "resultsLimit": per}
    return _execute(payload, actor_id=config.FB_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def run_scrape_x(
    post_urls: List[str], *, poll_interval: float = 8.0, timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Scrape specific X/Twitter posts by URL (best-effort)."""
    # NOTE: no "tweetLanguage" key — the actor's schema declares it a plain
    # string (not nullable), so sending null fails input validation (400).
    payload = {"startUrls": post_urls, "maxItems": len(post_urls) or 1}
    return _execute(payload, actor_id=config.X_ACTOR_ID,
                    poll_interval=poll_interval, timeout_s=timeout_s,
                    tolerate_failure=tolerate_failure)


def _execute(
    payload: Dict[str, Any],
    *,
    actor_id: str = config.APIFY_ACTOR_ID,
    poll_interval: float = 10.0,
    timeout_s: float = 300.0,
    tolerate_failure: bool = False,
) -> Tuple[List[Dict[str, Any]], Dict[str, Any]]:
    """Run the actor with the given input and return (items, run_meta).

    run_meta contains: apify_run_id, status, cost_usd, dataset_id, partial.
    Raises ApifyError on a failed/aborted/timed-out run or polling timeout —
    UNLESS tolerate_failure=True, in which case a bad terminal status still
    returns whatever dataset items were produced (meta['partial']=True), so one
    broken input URL can't discard the whole batch's good results.
    """
    from app.settings import get_apify_token

    token = config.require("APIFY_TOKEN", get_apify_token())

    with httpx.Client(timeout=60.0) as client:
        # Step 1 — start run
        start = client.post(
            f"{BASE}/acts/{actor_id}/runs",
            params={"token": token},
            json=payload,
        )
        if start.status_code >= 400:
            # Apify's response body says WHY (quota exhausted, scoped token,
            # memory limit, ...) — surface it instead of a bare status code
            try:
                detail = ((start.json().get("error") or {}).get("message")
                          or start.text[:300])
            except Exception:  # noqa: BLE001
                detail = (start.text or "")[:300]
            raise ApifyError(
                f"Apify ปฏิเสธการเริ่มงาน (HTTP {start.status_code}): {detail}")
        run = start.json()["data"]
        run_id = run["id"]
        dataset_id = run["defaultDatasetId"]
        log.info("Apify run started: run_id=%s dataset=%s", run_id, dataset_id)

        # Step 2 — poll until terminal
        deadline = time.monotonic() + timeout_s
        status = run.get("status", "READY")
        last = run
        while status not in TERMINAL_OK and status not in TERMINAL_BAD:
            if time.monotonic() > deadline:
                raise ApifyError(f"Apify run {run_id} polling timed out after {timeout_s}s (last status={status})")
            time.sleep(poll_interval)
            r = client.get(f"{BASE}/actor-runs/{run_id}", params={"token": token})
            r.raise_for_status()
            last = r.json()["data"]
            status = last.get("status")
            log.info("Apify run %s status=%s", run_id, status)

        partial = False
        if status in TERMINAL_BAD:
            if not tolerate_failure:
                raise ApifyError(f"Apify run {run_id} ended with status={status}")
            # Tolerating: keep whatever the actor produced before it failed.
            partial = True
            log.warning(
                "Apify run %s ended %s — salvaging partial dataset (tolerate_failure)",
                run_id, status,
            )

        # Step 3 — fetch dataset items (runs even for a salvaged failed run)
        items_resp = client.get(
            f"{BASE}/datasets/{dataset_id}/items",
            params={"token": token, "clean": "true"},
        )
        items_resp.raise_for_status()
        items = items_resp.json()

    cost = last.get("usageTotalUsd")
    meta = {
        "apify_run_id": run_id,
        "status": status,
        "cost_usd": float(cost) if cost is not None else None,
        "dataset_id": dataset_id,
        # downloaded media (e.g. shouldDownloadVideos) lands in the run's
        # key-value store; dataset items often DON'T link to it (mediaUrls=[])
        "kv_store_id": run.get("defaultKeyValueStoreId"),
        "partial": partial,
    }
    log.info("Apify run %s done: %d items, cost=%s, partial=%s", run_id, len(items), cost, partial)
    return items, meta


def oldest_date_for(today: dt.date, lookback_days: int = config.LOOKBACK_DAYS) -> str:
    """oldestPostDateUnified string (YYYY-MM-DD) = today - lookback_days."""
    return (today - dt.timedelta(days=lookback_days)).isoformat()
