"""Central configuration — reads environment variables (12-factor).

Secrets (APIFY_TOKEN, ADMIN_KEY) live ONLY in the environment / .env file,
never in source control.
"""
from __future__ import annotations

import os
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

# Load .env for local dev. On Railway the variables are injected directly,
# so the missing-file case is harmless.
load_dotenv()


def _normalize_db_url(url: str) -> str:
    """Railway / Heroku hand out 'postgres://...'. SQLAlchemy 2.x wants
    'postgresql://...' (psycopg2 driver). Normalize so either form works."""
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    return url


APIFY_TOKEN: str = os.getenv("APIFY_TOKEN", "")
DATABASE_URL: str = _normalize_db_url(os.getenv("DATABASE_URL", ""))
ADMIN_KEY: str = os.getenv("ADMIN_KEY", "")
ALERT_WEBHOOK_URL: str = os.getenv("ALERT_WEBHOOK_URL", "")

# Campaign timezone. All "run dates" are computed in this zone so that the
# 05:00 Asia/Bangkok cron lands on the correct calendar day.
TZ_NAME: str = os.getenv("TZ", "Asia/Bangkok")
TZ = ZoneInfo(TZ_NAME)

# Apify actor + tuning knobs (kept here so they are easy to find / change).
APIFY_ACTOR_ID: str = "clockworks~tiktok-scraper"
# Stand-ins for when that actor calls a public clip "not found". A refresh uses
# TIKTOK_BACKUP; /scrape/inspect can try any of them on one link.
TIKTOK_BACKUP: str = "apidojo"
TIKTOK_BACKUP_ACTORS: dict = {
    "harshmaur": "harshmaur~tiktok-scraper",
    "apidojo": "apidojo~tiktok-scraper-api",
}
FB_ACTOR_ID: str = "apify~facebook-posts-scraper"  # campaign report Facebook posts
# Facebook REELS need their own actor — the posts scraper has no view counts
FB_REEL_ACTOR_ID: str = os.getenv("FB_REEL_ACTOR_ID", "apify~facebook-reels-scraper")
# Extra-platform actors (multi-platform report). Override via env if a different
# actor works better. Best-effort — parsing degrades gracefully if they change.
IG_ACTOR_ID: str = os.getenv("IG_ACTOR_ID", "apify~instagram-scraper")
YT_ACTOR_ID: str = os.getenv("YT_ACTOR_ID", "streamers~youtube-scraper")
X_ACTOR_ID: str = os.getenv("X_ACTOR_ID", "apidojo~tweet-scraper")
# Profile/page-level scrapers — fill follower counts that post items lack
# (FB pages + IG accounts), so ER-by-followers works for photo posts.
IG_PROFILE_ACTOR_ID: str = os.getenv("IG_PROFILE_ACTOR_ID", "apify~instagram-profile-scraper")
FB_PAGES_ACTOR_ID: str = os.getenv("FB_PAGES_ACTOR_ID", "apify~facebook-pages-scraper")
# Comment scrapers — these read the TEXT under a post, which the post scrapers
# above never return (they only carry a comment COUNT). Both are pay-per-result,
# so a cap is a ceiling and not a bill: a post with 12 comments costs 12.
#   TikTok   $0.50 / 1,000 comments
#   Facebook $1.40 / 1,000 comments
TIKTOK_COMMENTS_ACTOR_ID: str = os.getenv(
    "TIKTOK_COMMENTS_ACTOR_ID", "clockworks~tiktok-comments-scraper")
FB_COMMENTS_ACTOR_ID: str = os.getenv(
    "FB_COMMENTS_ACTOR_ID", "apify~facebook-comments-scraper")
# Ceiling per post. Comment counts are long-tailed — a handful of posts carry
# most of the volume — so this caps the bill without changing the picture for
# the many small posts. 200 → 500 in 2026-08 at the team's request: at 200 a
# viral post kept only its top slice, and 500 comments is still ~$0.25-0.70 of
# Apify spend on the one post that carries them.
COMMENTS_PER_POST: int = int(os.getenv("COMMENTS_PER_POST", "500"))
# Replies per top-level comment. They count against COMMENTS_PER_POST, so this
# is a spread control, not an extra allowance: without a per-comment cap one
# viral thread can eat a post's whole budget and crowd out every other comment.
REPLIES_PER_COMMENT: int = int(os.getenv("REPLIES_PER_COMMENT", "5"))
# Model that classifies comments. Its OWN variable, not TIEIN_MODEL: the tie-in
# picker runs a couple of dozen images per clip, while this runs over every
# comment in a campaign, so raising the tie-in model for a sharper frame must
# not silently multiply the classification bill. Haiku is a good fit here — the
# job is short-text labelling against a fixed taxonomy, not fine visual work.
COMMENT_MODEL: str = os.getenv("COMMENT_MODEL", "claude-haiku-4-5")
RESULTS_PER_PAGE: int = 20
LOOKBACK_DAYS: int = 7  # oldestPostDateUnified = today - LOOKBACK_DAYS

# Content-group brand colors (kept in sync with the frontend).
GROUP_COLORS = {
    "Fashion": "#6366f1",
    "Food": "#f59e0b",
    "Beauty": "#ec4899",
    "Household Items": "#10b981",
}


def require(name: str, value: str) -> str:
    """Fail fast with a clear message when a required secret is missing."""
    if not value:
        raise RuntimeError(
            f"Missing required environment variable: {name}. "
            f"Set it in .env (local) or Railway → Variables."
        )
    return value
