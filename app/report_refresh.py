"""Refresh the report dataset on demand (the 'Refresh Data' button).

Scrapes the trailing 7-day window via Apify for ONLY the active (ticked)
report_kols, then replaces their rows in report_posts and updates follower
counts. Runs in a background task; progress is exposed via REFRESH_STATE.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import logging
import re
from typing import Any, Dict, List, Optional

import json

import httpx
from sqlalchemy import delete, select

from app import config
from app.apify_client import (
    ApifyError,
    run_scrape_fb,
    run_scrape_fb_pages,
    run_scrape_fb_reels,
    run_scrape_ig,
    run_scrape_ig_profiles,
    run_scrape_posts,
    run_scrape_profiles,
    run_scrape_x,
    run_scrape_tiktok_backup,
    run_scrape_yt,
)
from app.aggregate import _parse_posted_at, _to_int
from app.db import session_scope
from app.models import ReportKol, ReportPost

log = logging.getLogger("report_refresh")

# Apify puts the token in the request URL, so httpx error strings leak it.
# Redact before any error text reaches the UI/status.
_TOKEN_RE = re.compile(r"(token=)[^&\s'\"]+", re.I)


def _redact(exc) -> str:
    return _TOKEN_RE.sub(r"\1***", str(exc))


def video_id_of(url: Optional[str]) -> str:
    """Extract the TikTok video id from a post URL ('.../video/<id>?...')."""
    if not url or "/video/" not in url:
        return ""
    return url.rstrip("/").split("/video/")[-1].split("?")[0].strip()


def is_fb(url: Optional[str]) -> bool:
    u = (url or "").lower()
    return "facebook.com" in u or "fb.watch" in u


def platform_of(url: Optional[str]) -> str:
    """Classify a post URL into a platform key. Any real URL that isn't a known
    social platform is treated as a Website (advertorials on media sites, etc.)."""
    u = (url or "").lower()
    if not u.strip():
        return "other"
    if "tiktok.com" in u:
        return "tiktok"
    if "facebook.com" in u or "fb.watch" in u or "fb.com" in u:
        return "facebook"
    if "instagram.com" in u:
        return "instagram"
    if "youtube.com" in u or "youtu.be" in u:
        return "youtube"
    if "x.com" in u or "twitter.com" in u:
        return "x"
    if "line.me" in u:
        return "line"
    if u.startswith(("http://", "https://")) or "www." in u or "." in u:
        return "website"
    return "other"


# Generic path segments that are NOT account handles.
_FB_SKIP = {"story.php", "permalink.php", "profile.php", "watch", "reel", "share",
            "photo", "video", "groups", "events", "media", "pages", "p",
            "login", "login.php", "l.php", "sharer", "sharer.php", "home.php",
            "hashtag", "help", "privacy", "policies", "people", "public", "stories"}
_IG_SKIP = {"p", "reel", "reels", "tv", "stories", "explore", "accounts"}
_X_SKIP = {"i", "status", "home", "search", "hashtag", "intent", "login"}


def post_id_from_url(platform: str, url: Optional[str]) -> str:
    """The post's own id from its URL — the reliable key to match a scraped post
    back to the link that requested it (works even when the account handle isn't
    in the URL, e.g. IG /reel/<code>, YT /shorts/<id>, X /status/<id>)."""
    import re as _re
    u = url or ""
    if platform == "tiktok":
        m = _re.search(r"/video/(\d+)", u)
    elif platform == "instagram":
        m = _re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", u)
    elif platform == "youtube":
        m = _re.search(r"(?:shorts/|v=|youtu\.be/)([A-Za-z0-9_-]{6,})", u)
    elif platform == "x":
        m = _re.search(r"/status/(\d+)", u)
    elif platform == "facebook":
        m = _re.search(r"(?:/posts/|/videos/|/reel/|story_fbid=|/permalink/)(\d+)", u)
    else:
        m = None
    return m.group(1) if m else ""


def is_profile_link(plat: str, url: Optional[str]) -> bool:
    """True when the URL is a channel/profile page, not a specific post — those
    only identify the KOL and must never be sent to a scraper (wasted credits;
    KOLs that haven't posted yet keep a name-only roster row)."""
    u = url or ""
    if post_id_from_url(plat, u):
        return False
    if plat == "tiktok":
        return bool(re.search(r"tiktok\.com/@[^/?#\s]+/?($|[?#])", u, re.I))
    if plat == "facebook":
        return bool(handle_from_url(u)) and not re.search(
            r"(/posts/|/videos/|/reel|/watch|story_fbid=|/permalink/|/share/|fb\.watch)", u, re.I)
    if plat == "instagram":
        return bool(handle_from_url(u)) and not re.search(r"/(p|reel|reels|tv)/", u, re.I)
    if plat == "youtube":
        return bool(re.search(r"youtube\.com/(@[^/?#\s]+/?($|[?#])|channel/|c/|user/)", u, re.I))
    if plat == "x":
        return bool(handle_from_url(u)) and "/status/" not in u.lower()
    return False


def handle_from_url(url: Optional[str]) -> str:
    """Best-effort account handle from a post URL (for matching scraped posts).
    Skips generic path segments (story.php, /p/, /status, ...) that aren't handles."""
    import re as _re
    u = url or ""
    m = _re.search(r"tiktok\.com/@([^/?#\s]+)", u, _re.I)
    if m:
        return m.group(1).lower()
    m = _re.search(r"(?:facebook\.com|fb\.com)/([^/?#\s]+)", u, _re.I)
    if m and m.group(1).lower() not in _FB_SKIP:
        return m.group(1).lower()
    m = _re.search(r"instagram\.com/([^/?#\s]+)", u, _re.I)
    if m and m.group(1).lower() not in _IG_SKIP:
        return m.group(1).lower()
    m = _re.search(r"(?:x\.com|twitter\.com)/([^/?#\s]+)", u, _re.I)
    if m and m.group(1).lower() not in _X_SKIP:
        return m.group(1).lower()
    m = _re.search(r"youtube\.com/@([^/?#\s]+)", u, _re.I)
    if m:
        return m.group(1).lower()
    return ""


# FB returns HTTP 400 unless the request looks like a real browser navigation
# (Accept + Sec-Fetch-* headers) — a bare User-Agent is not enough.
_BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                   "AppleWebKit/537.36 (KHTML, like Gecko) "
                   "Chrome/125.0.0.0 Safari/537.36"),
    "Accept": ("text/html,application/xhtml+xml,application/xml;"
               "q=0.9,image/avif,image/webp,*/*;q=0.8"),
    "Accept-Language": "en-US,en;q=0.9,th;q=0.8",
    "Sec-Fetch-Dest": "document",
    "Sec-Fetch-Mode": "navigate",
    "Sec-Fetch-Site": "none",
    "Upgrade-Insecure-Requests": "1",
}


def _needs_resolve(url: Optional[str]) -> bool:
    """Short/share links whose canonical URL (with post id / page name) is hidden
    behind a redirect."""
    u = (url or "").lower()
    return ("vt.tiktok.com" in u or "vm.tiktok.com" in u or "/share/" in u
            or "fb.watch" in u or "story.php" in u or "l.facebook.com" in u)


def _is_fb_login(url: Optional[str]) -> bool:
    """A Facebook login/checkpoint wall — never a post."""
    from urllib.parse import urlsplit
    parts = urlsplit(url or "")
    host = (parts.hostname or "").lower()
    return (host == "facebook.com" or host.endswith(".facebook.com")) and bool(
        re.match(r"/(login|checkpoint)(\.php)?(/|$)", parts.path, re.I))


def _fb_post_behind_login(hops: List[str]) -> str:
    """The post a login wall was guarding: the wall names it in ?next=, and the
    redirects before it usually passed through it. "" when neither does."""
    from urllib.parse import parse_qs, parse_qsl, urlencode, urlsplit, urlunsplit
    for hop in reversed(hops):
        cand = (parse_qs(urlsplit(hop).query).get("next") or [""])[0] if _is_fb_login(hop) else hop
        parts = urlsplit(cand)
        host = (parts.hostname or "").lower()
        if not (host == "facebook.com" or host.endswith(".facebook.com")) or _is_fb_login(cand):
            continue
        if not re.search(r"/(posts|videos|reel|permalink)/|/watch|story_fbid=|fbid=", cand, re.I):
            continue
        query = [(k, v) for k, v in parse_qsl(parts.query)
                 if k not in ("rdid", "share_url", "mibextid")]
        return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), ""))
    return ""


def _resolve_link(url: str) -> str:
    """Follow the redirect of a short/share link to its canonical URL. FB share
    links dead-end at a login wall, so also dig the real post URL out of the
    page's og:url / canonical meta tags (FB embeds them for link previews)."""
    try:
        from app.netguard import is_public_http_url
        if not is_public_http_url(url):  # SSRF guard for team-entered links
            return url
        import httpx as _httpx
        with _httpx.Client(follow_redirects=True, timeout=12,
                           headers=_BROWSER_HEADERS) as c:
            r = c.get(url)
            final = str(r.url) or url
            low = final.lower()
            if "/share/" not in low and "login" not in low and "checkpoint" not in low:
                return final
            html = r.text or ""
            for pat in (r'rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']',
                        r'property=["\']og:url["\'][^>]*content=["\']([^"\']+)["\']',
                        r'"canonical_url":"([^"]+)"'):
                m = re.search(pat, html, re.I)
                if m:
                    cand = m.group(1).replace("\\/", "/").replace("&amp;", "&")
                    if ("facebook.com" in cand and "/share/" not in cand
                            and not _is_fb_login(cand)):  # the wall's own canonical
                        return cand
            if _is_fb_login(final):
                # keep the team's link over the wall: it still opens for people
                return _fb_post_behind_login([str(h.url) for h in r.history] + [final]) or url
            return final
    except Exception:  # noqa: BLE001 — keep the original url on any failure
        return url


def _is_share_link(url: Optional[str]) -> bool:
    """A link from an app's Share button: a token that redirects to the post.
    (story.php needs resolving too, but its post is in the query string.)"""
    u = (url or "").lower()
    return _needs_resolve(u) and "story.php" not in u and "l.facebook.com" not in u


def _is_real_post_link(url: Optional[str]) -> bool:
    """Names one post by itself — safe to keep in place of a share link."""
    u = url or ""
    plat = platform_of(u)
    if _is_share_link(u) or _is_fb_login(u) or is_profile_link(plat, u):
        return False
    return bool(post_id_from_url(plat, u)
                or re.search(r"(facebook|tiktok)\.com/.*(/posts/|/videos/|/photo)", u, re.I))


def known_post_links(campaign: str) -> Dict[str, str]:
    """{share link: the post it leads to}, as earlier refreshes found them. Kept
    apart from the roster because every sheet sync replaces the roster, and the
    sheet still has the share link."""
    from app.settings import get_setting
    try:
        found = json.loads(get_setting(f"post_links:{campaign}") or "{}")
        return found if isinstance(found, dict) else {}
    except ValueError:
        return {}


def real_post_link(url: str, known: Dict[str, str]) -> str:
    """The post behind a share link when it is known, else the link itself."""
    return known.get(_url_key(url), url) if _is_share_link(url) else url


def _remember_post_links(campaign: str, pairs) -> None:
    """Store (share link, real link) pairs found by a refresh."""
    known = known_post_links(campaign)
    fresh = {_url_key(share): real for share, real in pairs
             if _is_share_link(share) and _is_real_post_link(real)
             and platform_of(share) == platform_of(real)}
    if any(known.get(k) != v for k, v in fresh.items()):
        from app.settings import set_setting
        set_setting(f"post_links:{campaign}", json.dumps({**known, **fresh}, ensure_ascii=False))


def kol_links(k) -> list:
    """All (platform,url,handle) links for a KOL — from links_json, else the
    single url column (pre-multiplatform data)."""
    raw = getattr(k, "links_json", None)
    if raw:
        try:
            out = []
            seen = set()
            for ln in json.loads(raw):
                url = (ln.get("url") or "").strip()
                if not url:
                    continue
                plat = ln.get("platform") or platform_of(url)
                # Dedupe by (platform, post id) — the same post often appears
                # twice in a sheet with different tracking query strings, which
                # duplicated every row/stat in the report.
                key = (plat, post_id_from_url(plat, url)
                       or url.split("?")[0].rstrip("/").lower())
                if key in seen:
                    continue
                seen.add(key)
                d = {
                    "platform": plat,
                    "url": url,
                    "handle": (ln.get("handle") or handle_from_url(url) or k.username).lower(),
                }
                # per-link follower count (filled by refresh from the FB-page /
                # IG-profile scrape) — carried through so the report can show
                # each platform's own audience size
                if _to_int(ln.get("followers")):
                    d["followers"] = _to_int(ln.get("followers"))
                # which sold posting the link belongs to, for an account the
                # sheet lists on several rows (ReportKol.postings_json). Must
                # survive here: refresh writes these dicts back to links_json.
                if _to_int(ln.get("slot")):
                    d["slot"] = _to_int(ln.get("slot"))
                out.append(d)
            if out:
                return out
        except Exception:  # noqa: BLE001 — malformed json falls back to url
            pass
    if k.url:
        return [{"platform": platform_of(k.url), "url": k.url,
                 "handle": (handle_from_url(k.url) or k.username).lower()}]
    return []


def link_vid(campaign: str, username: str, plat: str, url: Optional[str]) -> str:
    """report_posts.video_id for one roster link — the key a refresh stores a
    link's post under, and so the key that finds it again."""
    vkey = hashlib.md5((username + "|" + (url or "")).encode()).hexdigest()
    return f"{campaign}_{plat}_{vkey}"[:64]


def _url_key(url: Optional[str]) -> str:
    return (url or "").split("?")[0].split("#")[0].rstrip("/").lower()


class PostMatcher:
    """The stored posts of a campaign, looked up for a roster link.

    `best` is the rule the report has always used: the best post per (account,
    platform), shown on that account's link for the platform. `for_link` is
    exact — the post of THAT link — and is used only inside an account whose
    sheet rows are separate postings (see posting_blocks): there the page
    really has two Facebook posts, and best-of-platform would repeat one of
    them on both.
    """

    def __init__(self, campaign: str, posts) -> None:
        self.campaign = campaign
        self.by_vid: dict = {}
        self.by_id: dict = {}
        self.by_url: dict = {}
        self.best: dict = {}
        for p in posts:
            user = (p.username or "").lower()
            plat = p.platform or "tiktok"
            self.by_vid[p.video_id] = p
            pid = post_id_from_url(plat, p.url)
            if pid:
                self.by_id.setdefault((user, plat, pid), p)
            if p.url:
                self.by_url.setdefault((user, plat, _url_key(p.url)), p)
            if (user, plat) not in self.best or p.views > self.best[(user, plat)].views:
                self.best[(user, plat)] = p

    def best_of(self, username: str, plat: str):
        return self.best.get(((username or "").lower(), plat))

    def for_link(self, username: str, link: dict):
        """By the key a refresh stored the link under, then the post's own id,
        then URL — a re-import brings back the sheet's spelling of the URL
        until the next refresh."""
        user = (username or "").lower()
        plat = link.get("platform") or "other"
        url = link.get("url") or ""
        found = self.by_vid.get(link_vid(self.campaign, user, plat, url))
        if not found:
            pid = post_id_from_url(plat, url)
            found = self.by_id.get((user, plat, pid)) if pid else None
        if not found and url:
            found = self.by_url.get((user, plat, _url_key(url)))
        return found


def kol_postings(k) -> list:
    """The sold postings of an account, in sheet order — [] for almost every
    account.

    Only a sheet that NUMBERS the postings makes them ("โพสต์ที่ 7",
    "โพสต์ที่ 8"): at least two labelled, all labels different. A KOL listed
    twice for any other reason — a plan row and a links row — is one job.
    """
    raw = getattr(k, "postings_json", None)
    if not raw:
        return []
    try:
        out = []
        for item in json.loads(raw):
            slot = _to_int(item.get("slot"))
            if slot:
                out.append({**item, "slot": slot,
                            "label": str(item.get("label") or "").strip()})
    except Exception:  # noqa: BLE001 — malformed json = an ordinary account
        return []
    named = [p["label"].lower() for p in out if p["label"]]
    return out if len(named) >= 2 and len(set(named)) == len(named) else []


def posting_blocks(k, links: list) -> list:
    """[(slot, label, links)] for the postings of an account that have a post
    link — but only when there are two or more. Anything less (the usual
    account; a page whose second posting is still to come) is [] and the
    caller treats the account exactly as it always has."""
    postings = kol_postings(k)
    if not postings:
        return []
    known = {p["slot"] for p in postings}
    blocks = []
    for p in postings:
        mine = [ln for ln in links
                if (ln.get("slot") if ln.get("slot") in known else postings[0]["slot"]) == p["slot"]]
        if mine:
            blocks.append((p["slot"], p["label"], mine))
    return blocks if len(blocks) >= 2 else []


def _txt(v) -> str:
    """Coerce an actor text field to a plain string. Some FB item shapes (video
    share links) return message/caption as {'text': ..., 'ranges': [...]} dicts —
    slicing those crashed the whole refresh (unhashable type: 'slice')."""
    if isinstance(v, dict):
        v = v.get("text") or v.get("value") or ""
    if isinstance(v, (list, tuple)):
        v = " ".join(str(x) for x in v if x)
    return v if isinstance(v, str) else ("" if v is None else str(v))


def _first_num(it: dict, keys) -> int:
    """First non-zero numeric value across candidate field names. Sums a dict
    value (e.g. a reactions breakdown {like:.., love:..}). Robust to the many
    field names different Apify actors use for the same metric."""
    for k in keys:
        v = it.get(k)
        if isinstance(v, dict):
            s = sum(_to_int(x) for x in v.values())
            if s:
                return s
        elif v not in (None, "", 0, "0"):
            n = _to_int(v)
            if n:
                return n
    return 0


_IG_VIEWS = ["videoViewCount", "videoPlayCount", "viewCount", "playCount", "igPlayCount",
             "viewsCount", "views", "video_play_count", "video_view_count",
             "ig_play_count", "reelPlayCount", "playsCount", "videoViews"]
_IG_LIKES = ["likesCount", "likeCount", "likes"]
_IG_CMTS = ["commentsCount", "commentCount", "comments"]


def _parse_ig_items(items):
    posts = []
    for it in items:
        handle = (it.get("ownerUsername") or "").strip().lower()
        vid = str(it.get("shortCode") or it.get("id") or "")  # shortCode = URL key
        if not vid:
            continue
        sc = it.get("shortCode")
        posts.append({
            "username": handle, "video_id": vid,
            "url": it.get("url") or (f"https://www.instagram.com/p/{sc}/" if sc else None),
            "caption": _txt(it.get("caption"))[:2000] or None,
            "cover_url": it.get("displayUrl") or it.get("thumbnailUrl"), "avatar_url": None,
            "posted_at": _parse_posted_at(it.get("timestamp")),
            "views": _first_num(it, _IG_VIEWS), "likes": _first_num(it, _IG_LIKES),
            "comments": _first_num(it, _IG_CMTS), "shares": 0,
            "saves": _first_num(it, ["savesCount", "saveCount"]),
        })
    return posts


_YT_VIEWS = ["viewCount", "views", "numberOfViews", "viewCountInt"]
_YT_LIKES = ["likes", "likeCount", "numberOfLikes"]
_YT_CMTS = ["commentsCount", "commentCount", "numberOfComments"]


def _parse_yt_items(items):
    posts = []
    for it in items:
        handle = (it.get("channelName") or it.get("channelUsername") or "").strip().lstrip("@").lower()
        vid = str(it.get("id") or it.get("videoId") or "")
        if not vid:
            continue
        posts.append({
            "username": handle, "video_id": vid, "url": it.get("url"),
            "caption": _txt(it.get("title"))[:2000] or None,
            "cover_url": it.get("thumbnailUrl") or it.get("thumbnail"), "avatar_url": None,
            "posted_at": _parse_posted_at(it.get("date") or it.get("uploadDate")),
            "views": _first_num(it, _YT_VIEWS), "likes": _first_num(it, _YT_LIKES),
            "comments": _first_num(it, _YT_CMTS), "shares": 0, "saves": 0,
        })
    return posts


def _yt_actor_url(url: str) -> str:
    """Shorts go to the actor as the same video's plain watch link."""
    vid = post_id_from_url("youtube", url)
    return f"https://www.youtube.com/watch?v={vid}" if vid and "/shorts/" in url.lower() else url


def _yt_html_stats(url: str) -> Optional[dict]:
    """Views/likes from a video's own public page (free), for videos the actor
    returned nothing for. Comments are not in that HTML. None on any miss."""
    vid = post_id_from_url("youtube", url)
    if not vid:
        return None
    try:
        r = httpx.get(f"https://www.youtube.com/watch?v={vid}",
                      headers=_BROWSER_HEADERS, timeout=15, follow_redirects=True)
        if r.status_code != 200:
            return None
        html = r.text or ""
    except Exception:  # noqa: BLE001
        return None
    start = html.find('"videoDetails":{"videoId":"%s"' % vid)
    if start < 0:  # removed, private, or a block page
        return None
    details = html[start:]
    views = re.search(r'"viewCount":"(\d+)"', details)
    if not views:
        return None
    title = re.search(r'"title":("(?:[^"\\]|\\.)*")', details)
    likes = re.search(r'"likeCount":"(\d+)"', html)
    posted = re.search(r'"publishDate":"([^"]+)"', html)
    owner = re.search(r'"ownerProfileUrl":"[^"]*/@([^"/]+)"', html)
    return {
        "username": owner.group(1).lower() if owner else "", "video_id": vid, "url": url,
        "caption": json.loads(title.group(1))[:2000] if title else None,
        "cover_url": f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg", "avatar_url": None,
        "posted_at": _parse_posted_at(posted.group(1)) if posted else None,
        "views": int(views.group(1)), "likes": int(likes.group(1)) if likes else 0,
        "comments": 0, "shares": 0, "saves": 0,
    }


def _parse_x_items(items):
    posts = []
    for it in items:
        au = it.get("author") or {}
        handle = (au.get("userName") or it.get("username") or "").strip().lstrip("@").lower()
        vid = str(it.get("id") or it.get("id_str") or "")
        if not vid:
            continue
        posts.append({
            "username": handle, "video_id": vid,
            "url": it.get("url") or it.get("twitterUrl"),
            "caption": _txt(it.get("text") or it.get("fullText"))[:2000] or None,
            "cover_url": None, "avatar_url": au.get("profilePicture"),
            "posted_at": _parse_posted_at(it.get("createdAt")),
            "views": _first_num(it, ["viewCount", "views", "viewsCount"]),
            "likes": _first_num(it, ["likeCount", "favoriteCount", "likes"]),
            "comments": _first_num(it, ["replyCount", "replies", "commentCount"]),
            "shares": _first_num(it, ["retweetCount", "retweets", "shareCount", "quoteCount"]),
            "saves": _first_num(it, ["bookmarkCount", "bookmarks"]),
        })
    return posts


def _fb_cover_url(it: dict, user: dict) -> Optional[str]:
    """The post's own IMAGE, wherever the FB actor put it (photo posts, albums
    and videos all use different shapes). Must be an actual image file (fbcdn/
    scontent) — facebook.com PAGE links (media[].url points at the photo
    viewer page, not the file) are rejected. Profile pic only as last resort."""
    def _is_img(v) -> bool:
        if not (isinstance(v, str) and v.startswith("http")):
            return False
        # page/permalink URLs live on facebook.com — real images are on the CDN
        return "facebook.com/" not in v.split("//", 1)[-1].split("?")[0]

    def pick(v):
        if _is_img(v):
            return v
        if isinstance(v, dict):
            for kk in ("thumbnail", "thumbnailUrl", "uri", "src", "photo_image",
                       "image", "preferred_thumbnail", "url"):
                r = pick(v.get(kk))
                if r:
                    return r
        return None

    for key in ("thumbnailUrl", "previewImage", "fullPicture", "full_picture",
                "imageUrl", "photoUrl", "image", "picture", "photo"):
        r = pick(it.get(key))
        if r:
            return r
    media = it.get("media")
    if isinstance(media, list):
        for m in media:
            r = pick(m)
            if r:
                return r
    atts = it.get("attachments")
    if isinstance(atts, list):
        for a in atts:
            r = pick(a)
            if r:
                return r
    elif isinstance(atts, dict):
        r = pick(atts)
        if r:
            return r
    return (user or {}).get("profilePic")


def _is_fb_reel(url: Optional[str]) -> bool:
    u = (url or "").lower()
    return ("facebook.com" in u or "fb.com" in u) and ("/reel/" in u or "/reels/" in u)


def _fb_reel_in_item(it: dict) -> str:
    """The reel an actor item is about, when it names exactly one."""
    text = json.dumps(it, default=str)
    ids = set(re.findall(r"facebook\.com/reel/(\d+)", text))
    return f"https://www.facebook.com/reel/{ids.pop()}/" if len(ids) == 1 else ""


def _fb_reel_behind(url: str) -> str:
    """The reel a story/video link opens as, from its public page. "" if none."""
    try:
        from app.netguard import is_public_http_url
        if not is_public_http_url(url):
            return ""
        r = httpx.get(url, headers=_BROWSER_HEADERS, timeout=15, follow_redirects=True)
        page = str(r.url)
        for pat in (r'rel=["\']canonical["\'][^>]*href=["\']([^"\']+)["\']',
                    r'property=["\']og:url["\'][^>]*content=["\']([^"\']+)["\']'):
            m = re.search(pat, r.text or "", re.I)
            page += " " + (m.group(1) if m else "")
    except Exception:  # noqa: BLE001
        return ""
    m = re.search(r"facebook\.com/reel/(\d+)", page)
    return f"https://www.facebook.com/reel/{m.group(1)}/" if m else ""


def _reduced_num(s) -> int:
    """'668' / '1.2K' / '3.4M' -> int (FB's share_count_reduced strings)."""
    t = str(s or "").strip().replace(",", "")
    m = re.match(r"^([\d.]+)\s*([KMB]?)$", t, re.I)
    if not m:
        return 0
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}[m.group(2).upper()]
    try:
        return int(float(m.group(1)) * mult)
    except ValueError:
        return 0


def _fb_reel_html_stats(url: str) -> Optional[dict]:
    """Scrape a PUBLIC Facebook reel page for reactions/comments/shares plus
    cover/caption/owner-page-id — the reels ACTOR only takes page URLs, and the
    posts actor returns zeros for reels, so the reel's own HTML is the only
    per-link source. FB hides reel VIEW counts from logged-out web; the caller
    tops views up from the reels actor (page mode). Returns None on any miss."""
    vid = post_id_from_url("facebook", url)
    if not vid:
        return None
    try:
        from app.netguard import is_public_http_url
        if not is_public_http_url(url):
            return None
        r = httpx.get(url, headers=_BROWSER_HEADERS, timeout=15, follow_redirects=True)
        if r.status_code != 200:
            return None
        html = r.text or ""
    except Exception:  # noqa: BLE001
        return None
    if vid not in html:
        return None

    # the reel page preloads NEIGHBOURING reels too, each with its own feedback
    # entity — attribute counts by finding the feedback id nearest our video id
    fid = None
    for m in re.finditer(re.escape(vid), html):
        w = html[max(0, m.start() - 2500): m.start() + 2500]
        f = re.search(r'"id":"(ZmVlZGJhY2s6[A-Za-z0-9+/=]+)"', w)
        if f:
            fid = f.group(1)
            break
    likes = comments = shares = 0
    if fid:
        for m in re.finditer(re.escape(fid), html):
            w = html[max(0, m.start() - 1500): m.start() + 1500]
            r1 = re.search(r'"likers":\{"count":(\d+)\}', w)
            r2 = re.search(r'"total_comment_count":(\d+)', w)
            r3 = re.search(r'"share_count_reduced":"([^"]*)"', w)
            if r1:
                likes = max(likes, int(r1.group(1)))
            if r2:
                comments = max(comments, int(r2.group(1)))
            if r3:
                shares = max(shares, _reduced_num(r3.group(1)))
    owner = cover = posted = None
    for m in re.finditer(re.escape(vid), html):
        w = html[max(0, m.start() - 2500): m.start() + 2500]
        if not owner:
            o = re.search(r'content_owner_id_new\\?":\\?"(\d+)', w)
            owner = o.group(1) if o else None
        if not cover:
            c = re.search(r'"first_frame_thumbnail":"([^"]+)"', w)
            cover = c.group(1).replace("\\/", "/") if c else None
        if not posted:
            t = re.search(r'"(?:creation_time|publish_time)":(\d{9,11})', w)
            posted = t.group(1) if t else None
        if owner and cover and posted:
            break
    if not cover:
        c = re.search(r'property="og:image"\s+content="([^"]+)"', html)
        cover = c.group(1).replace("&amp;", "&") if c else None
    cap = re.search(r'property="og:description"\s+content="([^"]+)"', html)
    caption = None
    if cap:
        import html as _h
        caption = _h.unescape(cap.group(1))[:2000]
    if not (fid or owner):  # page didn't contain this reel's data at all
        return None
    return {
        "username": owner or "", "video_id": vid, "url": url,
        "caption": caption, "cover_url": cover, "avatar_url": None,
        "posted_at": _parse_posted_at(posted),  # unix epoch (or None)
        "views": 0, "likes": likes, "comments": comments, "shares": shares,
        "saves": 0, "_owner": owner,
    }


_FB_REEL_VIEWS = ["viewsCount", "playCount", "playCountRounded", "play_count",
                  "videoViewCount", "playsCount", "views", "plays", "videoPlayCount"]


def _parse_fb_reel_items(items):
    """Parse the Facebook REELS actor output → (posts, profile). Field names
    are probed tolerantly (actor versions differ); views ARE available here."""
    posts, profile = [], {}
    for it in items:
        user = it.get("user") or it.get("author") or {}
        page = (it.get("pageName") or it.get("pageUsername")
                or it.get("profileName") or user.get("name") or "").strip().lower()
        if page:
            profile[page] = {"followers": _first_num(it, ["pageLikes", "pageFollowers", "followers"]),
                             "nick": user.get("name") or it.get("pageName") or it.get("profileName")}
        pid = str(it.get("postId") or it.get("post_id") or it.get("videoId")
                  or it.get("video_id") or it.get("id") or "")
        url = (it.get("url") or it.get("facebookUrl") or it.get("topLevelUrl")
               or it.get("topLevelReelUrl") or it.get("shareable_url") or "")
        # prefer the id embedded in the reel URL — that's what roster links
        # (facebook.com/reel/<id>) are matched by
        rid = post_id_from_url("facebook", url) or pid
        posts.append({
            "username": page,
            "video_id": rid or url[:64] or page or "fbreel",
            "url": url or None,
            "caption": (it.get("text") or it.get("description") or it.get("title") or "")[:2000] or None,
            "cover_url": _fb_cover_url(it, user if isinstance(user, dict) else {}),
            "avatar_url": (user.get("profilePic") or user.get("profilePicture")
                           if isinstance(user, dict) else None),
            "posted_at": _parse_posted_at(it.get("time") or it.get("timestamp")
                                          or it.get("createdAt")),
            "views": _first_num(it, _FB_REEL_VIEWS),
            "likes": _first_num(it, _FB_LIKES),
            "comments": _first_num(it, _FB_CMTS),
            "shares": _first_num(it, _FB_SHARES),
            "saves": 0,
        })
    return posts, profile


# Facebook field names vary a lot across actor versions — try every plausible one.
_FB_VIEWS = ["viewsCount", "videoViewCount", "viewCount", "videoViewsCount", "playCount",
             "videoPlayCount", "views", "videoViews", "videoView"]
_FB_LIKES = ["likes", "likesCount", "reactionsCount", "reactionCount", "reactions",
             "reactionLikeCount", "totalReactionsCount"]
_FB_CMTS = ["comments", "commentsCount", "commentCount"]
_FB_SHARES = ["shares", "sharesCount", "shareCount", "reshareCount"]


def _parse_fb_items(items):
    """Parse Facebook actor items → (posts, profile). Pulls every metric the
    actor exposes (views only for videos; reactions/comments/shares otherwise).
    Matched to the roster by pageName / post id."""
    posts, profile = [], {}
    for it in items:
        try:
            if it.get("error"):  # actor placeholder ("no_items" / private post)
                continue
            page = _txt(it.get("pageName") or it.get("pageUsername")).strip().lower()
            user = it.get("user") or {}
            cover = _fb_cover_url(it, user)
            if page:  # only pages can be matched by handle; keep pageless posts too
                profile[page] = {"followers": _first_num(it, ["pageLikes", "pageFollowers", "followers"]),
                                 "nick": user.get("name") or it.get("pageName")}
            # video-share links come back in a raw GraphQL-ish shape: post id in
            # post_id, caption in message.text, unix creation_time, no metrics
            pid = str(it.get("postId") or it.get("post_id") or "")
            fb_url = _txt(it.get("facebookUrl") or it.get("url"))
            posts.append({
                "caption": _txt(it.get("text") or it.get("message") or it.get("postText")
                                or it.get("content"))[:2000] or None,
                "username": page,
                # raw post id so it matches post_id_from_url('facebook', url) in the
                # index; fall back to the post URL (unique per post) then page name,
                # so two id-less posts never collapse into one index slot
                "video_id": pid or fb_url[:64] or page or "fb",
                "url": fb_url or None,
                "cover_url": cover,
                "avatar_url": user.get("profilePic"),
                "posted_at": _parse_posted_at(it.get("time") or it.get("timestamp")
                                              or it.get("creation_time")),
                "views": _first_num(it, _FB_VIEWS),
                "likes": _first_num(it, _FB_LIKES),
                "comments": _first_num(it, _FB_CMTS),
                "shares": _first_num(it, _FB_SHARES),
                "_reel": _fb_reel_in_item(it),
                "saves": 0,
            })
        except Exception as exc:  # noqa: BLE001 — one odd item must never kill the batch
            log.warning("Skipping unparsable FB item: %s", exc)
    return posts, profile

# Single-worker in-memory progress for the UI to poll.
def _new_state() -> Dict[str, Any]:
    return {"status": "idle", "message": "", "started_at": None,
            "finished_at": None, "kol_count": 0, "posts": 0, "cost_usd": None,
            # denominator for the progress bar. 0 = not known yet, which the UI
            # shows as a count with no bar rather than a made-up percentage.
            "total": 0}


# Per-campaign in-memory progress (single worker). 'pao' kept as the default
# key so the legacy no-arg endpoints keep working.
REFRESH_STATES: Dict[str, Dict[str, Any]] = {
    "pao": _new_state(),
    "sahagroup": _new_state(),
    "sahagroup2027": _new_state(),
}


def state_for(campaign: str) -> Dict[str, Any]:
    return REFRESH_STATES.setdefault(campaign, _new_state())


# Backwards-compatible alias (PAO).
REFRESH_STATE = REFRESH_STATES["pao"]


def _today() -> dt.date:
    return dt.datetime.now(config.TZ).date()


def _cache_campaign_images(campaign: str, st: Optional[Dict[str, Any]] = None) -> int:
    """Pull every cover/avatar the campaign points at into ImageCache, NOW.

    The scrape stores URLs, not pixels — and TikTok/Facebook CDN links are
    signed to die within about a day. A deck built later than that got black
    boxes where the covers used to be (the DNA report, 2026-08-20). So the
    bytes are fetched in the same run that obtained the URLs, the one moment
    they are guaranteed to work. Already-cached URLs are skipped, so re-runs
    cost nothing; failures are skipped too — one dead link must not stop the
    other ninety-nine.

    Returns how many images were newly stored.
    """
    import hashlib as _hl

    from app.models import ImageCache
    from app.pptx_report import _image_bytes

    saved = 0
    with session_scope() as session:
        urls: List[str] = []
        for p in session.scalars(select(ReportPost).where(
                ReportPost.campaign == campaign)).all():
            urls.extend(u for u in (p.cover_url, p.avatar_url) if u)
        for k in session.scalars(select(ReportKol).where(
                ReportKol.campaign == campaign)).all():
            if k.avatar_url:
                urls.append(k.avatar_url)
        urls = list(dict.fromkeys(urls))
        for i, u in enumerate(urls, 1):
            h = _hl.sha256(u.encode("utf-8")).hexdigest()[:40]
            row = session.get(ImageCache, h)
            if row and row.data:
                continue
            if _image_bytes(session, u) is not None:  # downloads AND stores
                saved += 1
            if st is not None and i % 10 == 0:
                st.update(message=f"เก็บรูปลงคลังถาวร… {i}/{len(urls)} รูป")
    return saved


def _parse_report_items(items: List[Dict[str, Any]]):
    """Return (posts, profile) where profile maps username -> {followers, nick}."""
    posts: List[Dict[str, Any]] = []
    profile: Dict[str, Dict[str, Any]] = {}
    for it in items:
        author = it.get("authorMeta") or {}
        username = (it.get("input") or author.get("name") or "").strip().lower()
        if username:
            p = profile.setdefault(username, {"followers": 0, "nick": ""})
            if author.get("fans") is not None:
                p["followers"] = _to_int(author.get("fans"))
            if author.get("nickName"):
                p["nick"] = author.get("nickName")

        video_id = it.get("id")
        if not video_id:
            continue
        posts.append({
            "username": username,
            "video_id": str(video_id),
            "url": it.get("webVideoUrl"),
            "caption": _txt(it.get("text"))[:2000] or None,
            "cover_url": (it.get("videoMeta") or {}).get("coverUrl"),
            "avatar_url": author.get("avatar") or author.get("originalAvatarUrl"),
            "posted_at": _parse_posted_at(it.get("createTimeISO")),
            "views": _to_int(it.get("playCount")),
            "likes": _to_int(it.get("diggCount")),
            "comments": _to_int(it.get("commentCount")),
            "shares": _to_int(it.get("shareCount")),
            "saves": _to_int(it.get("collectCount")),
        })
    return posts, profile


def _parse_tiktok_backup_items(items) -> List[Dict[str, Any]]:
    """Posts from the backup actor (config.TIKTOK_BACKUP), in the main parser's
    shape. A row with no numbers is a miss, never a real zero."""
    posts = []
    for it in items:
        ch = it.get("channel") or {}
        post = {
            "username": _txt(ch.get("username")).strip().lower(),
            "video_id": str(it.get("id") or ""),
            "url": it.get("postPage"),
            "caption": _txt(it.get("title"))[:2000] or None,
            "cover_url": (it.get("video") or {}).get("cover"),
            "avatar_url": ch.get("avatar"),
            "posted_at": _parse_posted_at(it.get("uploadedAtFormatted")),
            "views": _to_int(it.get("views")),
            "likes": _to_int(it.get("likes")),
            "comments": _to_int(it.get("comments")),
            "shares": _to_int(it.get("shares")),
            "saves": _to_int(it.get("bookmarks")),
        }
        if post["video_id"] and (post["views"] or post["likes"]):
            posts.append(post)
    return posts


def _scrape_and_apply_profiles(campaign: str, handles) -> dict:
    """Scrape TikTok profiles for `handles` and write avatar/followers/display
    onto the campaign's active ReportKol rows. Returns {done, cost}.
    Shared by the standalone profile fetch and the merged Refresh Data flow."""
    handles = list(handles)
    if not handles:
        return {"done": 0, "cost": 0.0}
    items, meta = run_scrape_profiles(handles)
    prof: Dict[str, Dict] = {}
    for it in items:
        a = it.get("authorMeta") or {}
        name = (it.get("input") or a.get("name") or "").strip().lower()
        if not name:
            continue
        d = prof.setdefault(name, {})
        av = a.get("avatar") or a.get("originalAvatarUrl")
        if av:
            d["avatar"] = av
        if a.get("fans") is not None:
            d["fans"] = _to_int(a.get("fans"))
        if a.get("nickName"):
            d["nick"] = a.get("nickName")

    done = 0
    with session_scope() as session:
        for k in session.scalars(select(ReportKol).where(
                ReportKol.active.is_(True), ReportKol.campaign == campaign)).all():
            p = prof.get(k.username.lower())
            if not p:
                continue
            if p.get("avatar"):
                k.avatar_url = p["avatar"]; done += 1
            if p.get("fans"):
                k.followers = p["fans"]
            if p.get("nick") and (not k.display or k.display == k.username):
                k.display = p["nick"]
    return {"done": done, "cost": meta.get("cost_usd") or 0.0}


def fetch_profiles(campaign: str = "sahagroup") -> dict:
    """Scrape TikTok PROFILES of the active roster (no post links needed) to
    fill avatar + followers + display. Progress in state_for('pf:'+campaign)."""
    st = state_for("pf:" + campaign)
    st.update(status="running", message="กำลังดึงรูปโปรไฟล์จาก Apify…",
              started_at=dt.datetime.now(config.TZ).isoformat(), finished_at=None,
              posts=0, cost_usd=None)
    try:
        with session_scope() as session:
            kols = session.scalars(select(ReportKol).where(
                ReportKol.active.is_(True), ReportKol.campaign == campaign)).all()
            # profiles = TikTok handles only (skip Facebook pages), and only
            # KOLs with at least one real WORK link — never scrape someone who
            # hasn't posted yet (roster-only rows waste Apify credits)
            def _has_work(k) -> bool:
                return any(not is_profile_link(ln["platform"], ln["url"])
                           for ln in kol_links(k))
            usernames = [k.username.strip().lower() for k in kols
                         if k.content_group != "Facebook" and not is_fb(k.url)
                         and _has_work(k)]
        st["kol_count"] = len(usernames)
        if not usernames:
            st.update(status="failed", message="ไม่มี KOL TikTok ที่ active",
                      finished_at=dt.datetime.now(config.TZ).isoformat())
            return {"status": "skipped"}

        log.info("Profiles[%s]: scraping %d profiles", campaign, len(usernames))
        res = _scrape_and_apply_profiles(campaign, usernames)
        done = res["done"]
        cost = res["cost"]
        try:
            from app.settings import add_cost
            add_cost(campaign, cost, kind="profiles")
        except Exception:  # noqa: BLE001
            pass
        # Same expiring-CDN-link problem as post covers: store the avatar bytes
        # while the fresh URLs still resolve.
        try:
            st.update(message="กำลังเก็บรูปโปรไฟล์ลงคลังถาวร…")
            _cache_campaign_images(campaign, st)
        except Exception as exc:  # noqa: BLE001
            log.warning("avatar caching failed (%s): %s", campaign, _redact(exc))
        st.update(status="success", message=f"ดึงรูปโปรไฟล์แล้ว {done}/{len(usernames)} ราย",
                  finished_at=dt.datetime.now(config.TZ).isoformat(),
                  posts=done, cost_usd=round(cost, 4) if cost else None)
        log.info("Profiles[%s] done: %d/%d, cost=%s", campaign, done, len(usernames), cost)
        return {"status": "success", "done": done}
    except (ApifyError, httpx.HTTPError) as exc:
        log.error("Profiles[%s] failed: %s", campaign, exc)
        st.update(status="failed", message=f"ดึงรูปโปรไฟล์ล้มเหลว: {_redact(exc)}",
                  finished_at=dt.datetime.now(config.TZ).isoformat())
        return {"status": "failed", "error": _redact(exc)}
    except Exception as exc:  # noqa: BLE001
        log.exception("Profiles[%s] crashed", campaign)
        st.update(status="failed", message=f"ผิดพลาด: {_redact(exc)}",
                  finished_at=dt.datetime.now(config.TZ).isoformat())
        return {"status": "failed", "error": _redact(exc)}


_PLATFORM_LABELS = {"tiktok": "TikTok", "facebook": "Facebook", "instagram": "Instagram",
                    "youtube": "YouTube", "x": "X", "line": "LINE", "website": "Website",
                    "other": "ลิงก์"}


def refresh_report(campaign: str = "pao") -> dict:
    """Refresh one campaign across ALL platforms each KOL posted on. For every
    KOL link we scrape the matching platform (TikTok/Facebook full; Instagram/
    YouTube/X best-effort) and store one report_posts row per platform, so stats
    stay separated. Never raises — records the outcome in state_for(campaign)."""
    st = state_for(campaign)
    st.update(status="running", message="กำลังดึงข้อมูลจาก Apify…",
              started_at=dt.datetime.now(config.TZ).isoformat(), finished_at=None,
              posts=0, cost_usd=None)
    try:
        with session_scope() as session:
            kols = session.scalars(select(ReportKol).where(
                ReportKol.active.is_(True), ReportKol.campaign == campaign)).all()
            roster = [(k.username.strip().lower(), kol_links(k)) for k in kols]
        st["kol_count"] = len(roster)
        if not roster:
            st.update(status="failed",
                      message="ยังไม่มี KOL ที่ติ๊ก active ในแคมเปญนี้ — เพิ่มในหน้าแก้ไข KOL ก่อน",
                      finished_at=dt.datetime.now(config.TZ).isoformat())
            return {"status": "skipped", "reason": "no active KOLs"}

        # Resolve short/share links to their canonical URL so post-id / page-name
        # matching works (FB share links, vt.tiktok.com, fb.watch, story.php).
        st.update(message="กำลังตรวจลิงก์…")
        known_links = known_post_links(campaign)
        shared = []  # (link dict, the share link the team gave)
        for _u, links in roster:
            for ln in links:
                if _is_share_link(ln["url"]):
                    shared.append((ln, ln["url"]))
                    ln["url"] = real_post_link(ln["url"], known_links)
                if _needs_resolve(ln["url"]):
                    final = _resolve_link(ln["url"])
                    if final and final != ln["url"]:
                        ln["url"] = final
                        ln["platform"] = platform_of(final)
                        h = handle_from_url(final)
                        if h:
                            ln["handle"] = h

        cost = 0.0
        partial = False
        scrape_errors: List[str] = []
        profile: Dict[str, Dict] = {}          # tiktok/fb: handle -> {followers,nick}
        index: Dict[str, Dict[str, Dict]] = {}  # platform -> {"id":{}, "handle":{}}
        SCRAPEABLE = ("tiktok", "facebook", "instagram", "youtube", "x")

        backup_tried = set()  # TikTok ids already asked of the backup actor

        def _tiktok_backup(urls: list, posts: list):
            """(posts, cost) for the clips the main actor did not return, from
            the backup actor. Each clip is asked for once; a backup failure
            leaves the main results as they are."""
            have = {p["video_id"] for p in posts}
            missing = {}
            for u in urls:
                vid = post_id_from_url("tiktok", u)
                if vid and vid not in have and vid not in backup_tried:
                    missing[vid] = u.split("?")[0]
            if not missing:
                return [], 0.0
            backup_tried.update(missing)
            try:
                items, meta = run_scrape_tiktok_backup(list(missing.values()), config.TIKTOK_BACKUP)
                found = [p for p in _parse_tiktok_backup_items(items) if p["video_id"] in missing]
            except Exception as exc:  # noqa: BLE001
                log.warning("Refresh[%s] TikTok backup failed: %s", campaign, _redact(exc))
                return [], 0.0
            log.info("Refresh[%s] TikTok backup: %d of %d", campaign, len(found), len(missing))
            return found, meta.get("cost_usd") or 0.0

        def _scrape_platform(plat: str, urls: list):
            """Run the right actor + parser → (posts, meta, profile_dict)."""
            if plat == "tiktok":
                items, meta = run_scrape_posts(urls, tolerate_failure=True)
                posts, pr = _parse_report_items(items)
                extra, extra_cost = _tiktok_backup(urls, posts)
                if extra_cost:
                    meta = {**meta, "cost_usd": (meta.get("cost_usd") or 0.0) + extra_cost}
                return posts + extra, meta, pr
            if plat == "facebook":
                # Reels: the posts scraper returns zeros for them and the reels
                # actor only takes PAGE urls — so each reel's own public HTML is
                # scraped for reactions/comments/shares (free), then the reels
                # actor sweeps the owner pages to top up VIEW counts.
                reels = [u for u in urls if _is_fb_reel(u)]
                normal = [u for u in urls if u not in reels]
                posts, pr = [], {}
                cost_sum, part = 0.0, False
                if normal:
                    items, meta = run_scrape_fb(normal, tolerate_failure=True)
                    p2, pr2 = _parse_fb_items(items)
                    posts += p2; pr.update(pr2)
                    cost_sum += meta.get("cost_usd") or 0.0
                    part = part or bool(meta.get("partial"))
                # A reel shared as a story/video link comes back from the posts
                # actor with no numbers at all — read it as the reel it is.
                hidden = []  # (link, its empty post, reel url)
                for u in normal:
                    pid = post_id_from_url("facebook", u)
                    empty = next((p for p in posts if pid and p["video_id"] == pid),
                                 posts[0] if len(normal) == 1 and len(posts) == 1 else None)
                    if (not empty or "/posts/" in u or "/photo" in u
                            or any(empty.get(f) for f in ("views", "likes", "comments", "shares"))):
                        continue
                    reel = empty.get("_reel") or _fb_reel_behind(u)
                    if reel:
                        hidden.append((u, empty, reel))
                reels = list(dict.fromkeys(reels + [reel for _u, _p, reel in hidden]))
                if reels:
                    html_posts, owner_pages = [], {}
                    # each reel page is a 2-3MB fetch — do them concurrently
                    from concurrent.futures import ThreadPoolExecutor as _TPE
                    with _TPE(max_workers=min(4, len(reels))) as _p:
                        reel_stats = list(_p.map(_fb_reel_html_stats, reels))
                    for u, hp in zip(reels, reel_stats):
                        if hp:
                            owner = hp.pop("_owner", None)
                            html_posts.append(hp)
                            if owner:
                                owner_pages[owner] = f"https://www.facebook.com/{owner}"
                        else:
                            log.warning("FB reel HTML stats failed for %s", u)
                    # the page sweep (only source of reel VIEW counts) is the
                    # slowest+priciest actor here — run it at most once/24h;
                    # carried-over stats keep yesterday's views in between
                    sweep_ok = True
                    try:
                        from app.settings import get_setting
                        lastw = get_setting(f"fbreels_ts:{campaign}")
                        if lastw:
                            age = dt.datetime.now(config.TZ) - dt.datetime.fromisoformat(lastw)
                            sweep_ok = age.total_seconds() >= 86400
                    except Exception:  # noqa: BLE001
                        pass
                    if owner_pages and sweep_ok:
                        try:
                            items, meta = run_scrape_fb_reels(
                                list(owner_pages.values()), tolerate_failure=True)
                            cost_sum += meta.get("cost_usd") or 0.0
                            part = part or bool(meta.get("partial"))
                            rposts, pr2 = _parse_fb_reel_items(items)
                            pr.update(pr2)
                            by_id = {p["video_id"]: p for p in rposts if p.get("video_id")}
                            for hp in html_posts:  # merge views/covers per reel
                                mp = by_id.get(hp["video_id"])
                                if not mp:
                                    continue
                                if mp.get("views"):
                                    hp["views"] = mp["views"]
                                for k2 in ("cover_url", "caption", "posted_at", "avatar_url"):
                                    if not hp.get(k2) and mp.get(k2):
                                        hp[k2] = mp[k2]
                                for k2 in ("likes", "comments", "shares"):
                                    hp[k2] = max(hp[k2], mp.get(k2) or 0)
                            # reels whose HTML fetch failed but that the page
                            # sweep found anyway
                            have = {p["video_id"] for p in html_posts}
                            for u in reels:
                                rid = post_id_from_url("facebook", u)
                                if rid and rid not in have and rid in by_id:
                                    mp = dict(by_id[rid])
                                    mp["url"] = mp.get("url") or u
                                    html_posts.append(mp)
                            from app.settings import set_setting
                            set_setting(f"fbreels_ts:{campaign}",
                                        dt.datetime.now(config.TZ).isoformat())
                        except (ApifyError, httpx.HTTPError) as exc:
                            log.error("FB reels page sweep failed: %s", exc)
                    posts += html_posts
                    for u, empty, reel in hidden:
                        hit = next((p for p in html_posts
                                    if p["video_id"] == post_id_from_url("facebook", reel)), None)
                        if hit:  # answer for the link that was asked about
                            posts = [p for p in posts if p is not empty]
                            posts.append({**hit, "username": empty["username"] or hit["username"],
                                          "video_id": empty["video_id"], "url": reel, "_real_url": reel})
                return posts, {"cost_usd": cost_sum or None, "partial": part}, pr
            if plat == "instagram":
                items, meta = run_scrape_ig(urls, tolerate_failure=True); return _parse_ig_items(items), meta, {}
            if plat == "youtube":
                items, meta = run_scrape_yt([_yt_actor_url(u) for u in urls], tolerate_failure=True)
                posts = _parse_yt_items(items)
                have = {p["video_id"] for p in posts}
                for u in urls:
                    if post_id_from_url("youtube", u) not in have:
                        hp = _yt_html_stats(u)
                        if hp:
                            posts.append(hp)
                return posts, meta, {}
            if plat == "x":
                items, meta = run_scrape_x(urls, tolerate_failure=True); return _parse_x_items(items), meta, {}
            return [], {}, {}

        def _absorb(plat, posts, meta, pr):
            nonlocal cost, partial
            profile.update(pr or {})
            if meta.get("cost_usd"):
                cost += meta["cost_usd"]
            if meta.get("partial"):
                partial = True
            slot = index.setdefault(plat, {"id": {}, "handle": {}})
            for p in posts:
                vid = str(p.get("video_id") or "")
                if vid and (vid not in slot["id"] or p["views"] > slot["id"][vid]["views"]):
                    slot["id"][vid] = p
                h = (p.get("username") or "").lower()
                if h and (h not in slot["handle"] or p["views"] > slot["handle"][h]["views"]):
                    slot["handle"][h] = p

        def _url_key(plat, url):
            """A reliable match key from the URL (post id, or a handle that is IN
            the URL). Empty → 'unkeyable' (e.g. a FB share link) → must be
            scraped on its own and associated directly."""
            return post_id_from_url(plat, url) or handle_from_url(url)

        # batch-scrape the keyable links per platform (cheap, matched by id/handle)
        # — profile/channel links (KOLs who haven't posted yet) are never scraped
        skipped_profiles = 0
        keyable_urls: Dict[str, list] = {}
        for uname, links in roster:
            for ln in links:
                plat = ln["platform"]
                if plat not in SCRAPEABLE:
                    continue
                if is_profile_link(plat, ln["url"]):
                    skipped_profiles += 1
                    continue
                if _url_key(plat, ln["url"]):
                    bucket = keyable_urls.setdefault(plat, [])
                    if ln["url"] not in bucket:
                        bucket.append(ln["url"])

        # all platforms scrape CONCURRENTLY — each Apify run spends ~30-60s
        # mostly booting/polling, so running them in series just adds up.
        # Results are absorbed on the main thread (shared dicts stay safe).
        if keyable_urls:
            st.update(message=f"กำลังดึงข้อมูล {len(keyable_urls)} แพลตฟอร์มพร้อมกัน…")
            from concurrent.futures import ThreadPoolExecutor
            with ThreadPoolExecutor(max_workers=min(5, len(keyable_urls))) as pool:
                futures = {plat: pool.submit(_scrape_platform, plat, urls)
                           for plat, urls in keyable_urls.items()}
            for plat, fut in futures.items():
                try:
                    _absorb(plat, *fut.result())
                except (ApifyError, httpx.HTTPError) as exc:
                    log.error("Refresh[%s] %s batch failed: %s", campaign, plat, exc)
                    scrape_errors.append(f"{_PLATFORM_LABELS.get(plat, plat)}: {_redact(exc)}")

        rows = []
        refreshed_users = set()
        plat_counts: Dict[str, int] = {}

        def _add_row(uname, plat, post, ln):
            rows.append((uname, plat, post, ln))  # ln = the roster link dict
            refreshed_users.add(uname)
            plat_counts[plat] = plat_counts.get(plat, 0) + 1

        # match every scrapeable link against the batch results; anything still
        # unmatched (FB share links, page-name mismatch, ...) is scraped alone
        need_single = []
        for uname, links in roster:
            for ln in links:
                plat = ln["platform"]
                if plat not in SCRAPEABLE or is_profile_link(plat, ln["url"]):
                    continue  # profile links are name-only — never scraped
                slot = index.get(plat) or {"id": {}, "handle": {}}
                pid = post_id_from_url(plat, ln["url"])
                post = (slot["id"].get(pid) if pid else None) or slot["handle"].get(handle_from_url(ln["url"]))
                if post:
                    _add_row(uname, plat, post, ln)
                    if post.get("_real_url"):
                        ln["url"] = post["_real_url"]
                else:
                    need_single.append((uname, ln))

        MAX_SINGLE = 300
        if len(need_single) > MAX_SINGLE:  # surface truncation, never drop silently
            scrape_errors.append(
                f"ลิงก์เจาะจงเกิน {MAX_SINGLE} รายการ — ข้ามไป {len(need_single) - MAX_SINGLE} ลิงก์")
        if need_single:
            st.update(message=f"กำลังดึงลิงก์แบบเจาะจง {min(len(need_single), MAX_SINGLE)} รายการ…")

        def _scrape_single(pair):
            """Runs in a worker thread; results merged on the main thread."""
            uname, ln = pair
            try:
                return uname, ln, *_scrape_platform(ln["platform"], [ln["url"]]), None
            except (ApifyError, httpx.HTTPError) as exc:
                return uname, ln, [], {}, {}, exc

        from concurrent.futures import ThreadPoolExecutor
        single_results = []
        if need_single:
            with ThreadPoolExecutor(max_workers=5) as pool:
                single_results = list(pool.map(_scrape_single, need_single[:MAX_SINGLE]))
        for uname, ln, posts, meta, pr, err in single_results:
            plat = ln["platform"]
            if err is not None:
                log.error("Refresh[%s] %s single failed: %s", campaign, plat, err)
                scrape_errors.append(f"{_PLATFORM_LABELS.get(plat, plat)}: {_redact(err)}")
                continue
            profile.update(pr or {})
            if meta.get("cost_usd"):
                cost += meta["cost_usd"]
            if posts:
                best = max(posts, key=lambda p: (p.get("views", 0) + p.get("likes", 0)))
                _add_row(uname, plat, best, ln)
                canon = best.get("url")  # persist canonical URL → keyable next time
                if canon:
                    ln["url"] = canon
                    ln["platform"] = platform_of(canon)
                    h = handle_from_url(canon)
                    if h:
                        ln["handle"] = h

        # FB pages / IG accounts don't expose follower counts on post items —
        # scrape the pages/profiles themselves so ER-by-followers works for
        # photo posts. Only the handles that actually posted are scraped.
        # Follower counts barely move within a day, so this pass runs at most
        # once per 24h — repeat refreshes skip it (numbers persist on the rows).
        ig_handles = sorted({(post.get("username") or "").lower()
                             for _u, plat, post, _l in rows if plat == "instagram"} - {""})
        fb_pages: Dict[str, str] = {}
        for _u, plat, post, ln in rows:
            if plat != "facebook":
                continue
            h = handle_from_url(ln["url"]) or (post.get("username") or "").lower()
            if h and h not in fb_pages:
                fb_pages[h] = f"https://www.facebook.com/{h}"
        skip_followers = False
        if ig_handles or fb_pages:
            try:
                from app.settings import get_setting
                last_f = get_setting(f"followers_ts:{campaign}")
                if last_f:
                    age = dt.datetime.now(config.TZ) - dt.datetime.fromisoformat(last_f)
                    skip_followers = age.total_seconds() < 86400
            except Exception:  # noqa: BLE001 — a bad timestamp just re-fetches
                pass
        if skip_followers:
            log.info("Refresh[%s]: follower pass skipped (fetched <24h ago)", campaign)
            ig_handles, fb_pages = [], {}
        if ig_handles:
            try:
                st.update(message=f"กำลังดึง followers โปรไฟล์ Instagram {len(ig_handles)} บัญชี…")
                items, meta = run_scrape_ig_profiles(ig_handles, tolerate_failure=True)
                if meta.get("cost_usd"):
                    cost += meta["cost_usd"]
                for it in items:
                    h = (it.get("username") or "").lower()
                    if not h:
                        continue
                    d = profile.setdefault(h, {})
                    f = _first_num(it, ["followersCount", "followers"])
                    if f:
                        d["followers"] = f
                    if it.get("fullName") and not d.get("nick"):
                        d["nick"] = it.get("fullName")
                    av = it.get("profilePicUrlHD") or it.get("profilePicUrl")
                    if av and not d.get("avatar"):
                        d["avatar"] = av
            except (ApifyError, httpx.HTTPError) as exc:
                log.error("Refresh[%s] IG profiles failed: %s", campaign, exc)
                scrape_errors.append(f"IG followers: {_redact(exc)}")
        if fb_pages:
            try:
                st.update(message=f"กำลังดึง followers เพจ Facebook {len(fb_pages)} เพจ…")
                items, meta = run_scrape_fb_pages(list(fb_pages.values()), tolerate_failure=True)
                if meta.get("cost_usd"):
                    cost += meta["cost_usd"]
                for it in items:
                    h = (handle_from_url(it.get("pageUrl") or it.get("facebookUrl")
                                         or it.get("url") or "")
                         or (it.get("pageName") or "").strip().lower())
                    if not h:
                        continue
                    f = _first_num(it, ["followers", "followersCount", "followerCount", "likes"])
                    av = it.get("profilePictureUrl") or it.get("profilePhoto") or it.get("pageLogo")
                    for key in {h, (it.get("pageName") or "").strip().lower()} - {""}:
                        d = profile.setdefault(key, {})
                        if f:
                            d["followers"] = f
                        if it.get("title") and not d.get("nick"):
                            d["nick"] = it.get("title")
                        if av and not d.get("avatar"):
                            d["avatar"] = av
            except (ApifyError, httpx.HTTPError) as exc:
                log.error("Refresh[%s] FB pages failed: %s", campaign, exc)
                scrape_errors.append(f"FB followers: {_redact(exc)}")
        if ig_handles or fb_pages:  # a follower pass actually ran — stamp it
            try:
                from app.settings import set_setting
                set_setting(f"followers_ts:{campaign}",
                            dt.datetime.now(config.TZ).isoformat())
            except Exception:  # noqa: BLE001
                pass

        # per-KOL followers / nick / avatar aggregated from the matched posts;
        # each link also remembers its own platform's follower count
        followers_by_user, nick_by_user, avatar_by_user = {}, {}, {}
        for uname, plat, post, ln in rows:
            pr = (profile.get((post.get("username") or "").lower())
                  or profile.get(handle_from_url(ln["url"]) or "")
                  or profile.get((ln.get("handle") or "").lower()))
            if pr:
                if pr.get("followers"):
                    followers_by_user.setdefault(uname, pr["followers"])
                    ln["followers"] = pr["followers"]
                if pr.get("nick"):
                    nick_by_user.setdefault(uname, pr["nick"])
                if pr.get("avatar"):
                    avatar_by_user.setdefault(uname, pr["avatar"])
            if post.get("avatar_url"):
                avatar_by_user.setdefault(uname, post["avatar_url"])

        with session_scope() as session:
            # snapshot the existing rows FIRST — a transient scrape miss must
            # never wipe stats we already had, and tie-in shots (paid for
            # once) must survive the delete+recreate below
            old_rows: Dict[str, dict] = {}
            for p in session.scalars(select(ReportPost).where(
                    ReportPost.campaign == campaign)).all():
                old_rows[p.video_id] = {
                    "views": p.views or 0, "likes": p.likes or 0,
                    "comments": p.comments or 0, "shares": p.shares or 0,
                    "saves": p.saves or 0, "cover_url": p.cover_url,
                    "caption": p.caption, "posted_at": p.posted_at,
                    "tiein_hash": p.tiein_hash,
                }
            if refreshed_users:
                session.execute(delete(ReportPost).where(
                    ReportPost.campaign == campaign, ReportPost.username.in_(refreshed_users)))
            seen_vids = set()
            for uname, plat, post, ln in rows:
                link_url = ln["url"]
                # unique per (campaign, platform, KOL, link) — avoids collisions
                # when a post has no real id (e.g. FB posts fall back to a hash)
                vid = link_vid(campaign, uname, plat, link_url or post.get("video_id") or "")
                if vid in seen_vids:  # same KOL pasted the same link twice — skip dup
                    continue
                seen_vids.add(vid)
                old = old_rows.get(vid) or {}
                for f in ("views", "likes", "comments", "shares", "saves"):
                    if not post.get(f) and old.get(f):
                        post[f] = old[f]  # keep yesterday's number over a fresh 0
                for f in ("cover_url", "caption", "posted_at"):
                    if not post.get(f) and old.get(f):
                        post[f] = old[f]
                session.add(ReportPost(
                    campaign=campaign, username=uname, platform=plat,
                    video_id=vid,
                    url=post.get("url") or link_url, cover_url=post.get("cover_url"),
                    caption=post.get("caption"),
                    avatar_url=post.get("avatar_url"), posted_at=post.get("posted_at"),
                    views=post["views"], likes=post["likes"], comments=post["comments"],
                    shares=post["shares"], saves=post["saves"],
                    tiein_hash=old.get("tiein_hash"),
                ))
            kmap = {u: links for u, links in roster}
            for k in session.scalars(select(ReportKol).where(ReportKol.campaign == campaign)).all():
                u = k.username.lower()
                links_now = kmap.get(u)
                if links_now:  # persist resolved canonical URLs so next refresh is fast
                    k.links_json = json.dumps(links_now, ensure_ascii=False)
                if followers_by_user.get(u):
                    k.followers = followers_by_user[u]
                if nick_by_user.get(u) and (not k.display or k.display == k.username):
                    k.display = nick_by_user[u]
                if avatar_by_user.get(u):
                    k.avatar_url = avatar_by_user[u]

        try:  # so the next sheet sync keeps the real link, not the share link
            _remember_post_links(campaign, [(share, ln["url"]) for ln, share in shared])
        except Exception as exc:  # noqa: BLE001 — never fail a finished refresh
            log.warning("Refresh[%s]: could not store post links: %s", campaign, exc)

        scrape_errors = list(dict.fromkeys(scrape_errors))  # dedup repeats
        n_posts = len(rows)
        if scrape_errors and n_posts == 0:
            joined = " · ".join(scrape_errors)
            if "401" in joined:
                fail_msg = ("⚠️ Apify token ใช้ไม่ได้/หมดอายุ (401) — ไปที่เมนู Apify Token "
                            "(หน้า Home) ใส่ token ใหม่แล้วลอง Refresh อีกครั้ง")
            else:
                fail_msg = "ดึงข้อมูลไม่สำเร็จ: " + joined
            st.update(status="failed", message=fail_msg,
                      finished_at=dt.datetime.now(config.TZ).isoformat())
            return {"status": "failed", "errors": scrape_errors}

        # The cover/avatar links just stored die within about a day — fetch the
        # actual bytes now, while they work, so a deck built weeks later still
        # has its images. Free (plain downloads), and must never fail the run.
        cached_imgs = 0
        if n_posts:
            st.update(message="กำลังเก็บรูปปก/รูปโปรไฟล์ลงคลังถาวร…")
            try:
                cached_imgs = _cache_campaign_images(campaign, st)
            except Exception as exc:  # noqa: BLE001
                log.warning("image caching failed (%s): %s", campaign, _redact(exc))

        breakdown = " · ".join(f"{_PLATFORM_LABELS.get(p, p)} {c}"
                               for p, c in plat_counts.items()) or "—"
        # platforms that returned data but matched 0 posts → likely actor field
        # mismatch or unresolvable link (surfaced so it can be tuned)
        unmatched = [_PLATFORM_LABELS.get(p, p) for p, s in index.items()
                     if s.get("id") and plat_counts.get(p, 0) == 0]
        msg = f"อัปเดต {n_posts} โพสต์ จาก {len(refreshed_users)}/{len(roster)} KOL · {breakdown}"
        if skipped_profiles:
            msg += f" · ข้าม {skipped_profiles} ลิงก์โปรไฟล์ (ยังไม่มีลิงก์งาน — ไม่เปลือง Apify)"
        if skip_followers:
            msg += " · ใช้ followers ชุดเดิม (ดึงล่าสุดไม่เกิน 24 ชม.)"
        if cached_imgs:
            msg += f" · เก็บรูปถาวร {cached_imgs} รูป"
        if unmatched:
            msg += " · จับคู่ไม่ได้: " + ", ".join(unmatched)
        if partial:
            msg += " ⚠️ บางลิงก์ล้มเหลวบางส่วน แต่เก็บข้อมูลที่ดึงได้แล้ว"
        if scrape_errors:
            msg += " · " + " · ".join(scrape_errors)
        try:
            from app.settings import add_cost
            add_cost(campaign, cost, kind="refresh")
        except Exception as exc:  # noqa: BLE001 — cost tracking must not break refresh
            log.warning("add_cost failed: %s", exc)
        st.update(status="success", message=msg,
                  finished_at=dt.datetime.now(config.TZ).isoformat(),
                  posts=n_posts, cost_usd=round(cost, 4) if cost else None)
        log.info("Refresh[%s] done: %d posts, %s, cost=%s", campaign, n_posts, breakdown, cost)
        return {"status": "success", "posts": n_posts, "cost_usd": round(cost, 4) if cost else None}

    except (ApifyError, httpx.HTTPError) as exc:
        log.error("Refresh[%s] failed: %s", campaign, exc)
        st.update(status="failed", message=f"ดึงข้อมูลล้มเหลว: {_redact(exc)}",
                  finished_at=dt.datetime.now(config.TZ).isoformat())
        return {"status": "failed", "error": _redact(exc)}
    except Exception as exc:  # noqa: BLE001
        log.exception("Refresh[%s] crashed", campaign)
        st.update(status="failed", message=f"ผิดพลาด: {_redact(exc)}",
                  finished_at=dt.datetime.now(config.TZ).isoformat())
        return {"status": "failed", "error": _redact(exc)}
