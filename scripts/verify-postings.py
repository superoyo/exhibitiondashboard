#!/usr/bin/env python3
"""One account, several sold postings — import, report rows, money, on a
throwaway local Postgres.

LOCAL-ONLY dev check (needs the embedded pgserver, like verify-advisor.py):

    .venv/bin/python scripts/verify-postings.py

A promotion page is often bought for several posts in one campaign, one sheet
row each, and the sheet numbers them ("โพสต์ที่ 7", "โพสต์ที่ 8"). This pins
what the report does with that: the page stays one roster row, and each
posting that has been posted becomes its own block with ITS links, ITS stats
and ITS boost budget.

Just as firmly pinned: NOTHING ELSE CHANGES. A KOL who merely appears on two
rows — a plan row and a links row, which is how most sheets look — is one job
in one block, exactly as before. Splitting on repetition alone once tore every
such report into "ครั้งที่ 1 / ครั้งที่ 2" (Kewpie, 2026-11-19). And none of
the money reaches the open report endpoint.
"""
import json
import os
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)

import pgserver  # noqa: E402
import sqlalchemy as sa  # noqa: E402

data = pathlib.Path.home() / ".local/share/kol-pgdata"
pgserver.get_server(data)
sock = str(data)
admin = sa.create_engine(f"postgresql://postgres:@/postgres?host={sock}",
                         isolation_level="AUTOCOMMIT")
with admin.connect() as conn:
    conn.exec_driver_sql("DROP DATABASE IF EXISTS posttest")
    conn.exec_driver_sql("CREATE DATABASE posttest")
os.environ["DATABASE_URL"] = f"postgresql://postgres:@/posttest?host={sock}"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
command.upgrade(Config(str(ROOT / "alembic.ini")), "head")

from fastapi.testclient import TestClient  # noqa: E402

import app.auth as auth  # noqa: E402
from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.models import ReportKol, ReportPost  # noqa: E402
from app.report_refresh import kol_links, link_vid  # noqa: E402

auth.validate_token = lambda token: token == "good"
client = TestClient(app)
H = {"Authorization": "Bearer good"}
FAILS = []


def check(name, cond, detail=""):
    print(f"  {'ok  ' if cond else 'FAIL'} {name}" + (f" — {detail}" if detail and not cond else ""))
    if not cond:
        FAILS.append(name)


eng = sa.create_engine(os.environ["DATABASE_URL"])
with eng.begin() as conn:
    conn.execute(sa.text(
        "insert into campaigns (key, name, emoji, active, view_token) "
        "values ('lb','Lion Beauty','🚿',true,'TokPOST12345')"))

FB_A = "https://www.facebook.com/788494752840719/posts/1721833052840213"
IG_A = "https://www.instagram.com/p/DegbapqoFUs/"
X_A = "https://x.com/punpromotion/status/2110635207863009754"
FB_B = "https://www.facebook.com/788494752840719/posts/1742038520819666"
IG_B = "https://www.instagram.com/p/DfoJt3jkr1n/"
FB_S = "https://www.facebook.com/salehere/posts/100200300"
TT_1 = "https://www.tiktok.com/@solo/video/7300000000000000001"
TT_2 = "https://www.tiktok.com/@solo/video/7300000000000000002"
TT_3 = "https://www.tiktok.com/@refone/video/7300000000000000003"
TT_4 = "https://www.tiktok.com/@reftwo/video/7300000000000000004"
FB_E = "https://www.facebook.com/early/posts/555000111"
FB_1 = "https://www.facebook.com/samebrand/posts/111000111"
FB_2 = "https://www.facebook.com/samebrand/posts/333000444"


def link(platform, url, handle):
    return {"platform": platform, "url": url, "handle": handle}


SHEET = [
    # a page the sheet numbers as three postings: two posted, one still to come
    {"username": "punpromotion", "display": "ปันโปร", "group": "KOL", "boost_thb": 10000,
     "kpis": [{"metric": "views", "target": 100000}],
     "post_no": "โพสต์ที่ 7", "post_label": "โพสต์ที่ 7 · Falles",
     "links": [link("facebook", FB_A, "punpromotion"), link("instagram", IG_A, "punpromotion"),
               link("x", X_A + "?s=46", "punpromotion")]},
    {"username": "salehere", "display": "Sale Here", "group": "KOL", "boost_thb": 10000,
     "post_no": "โพสต์ที่ 6", "post_label": "โพสต์ที่ 6 · Falles",
     "links": [link("facebook", FB_S, "salehere")]},
    {"username": "punpromotion", "display": "ปันโปร", "group": "KOL", "boost_thb": 12000,
     "kpis": [{"metric": "views", "target": 50000}],
     "post_no": "โพสต์ที่ 8", "post_label": "โพสต์ที่ 8 · Q'Lean",
     "links": [link("facebook", FB_B, "punpromotion"), link("instagram", IG_B, "punpromotion")]},
    {"username": "punpromotion", "display": "ปันโปร", "group": "KOL",
     "post_no": "โพสต์ที่ 9", "post_label": "โพสต์ที่ 9 · Falles Herbal Shampoo", "links": []},
    # two links on ONE row
    {"username": "solo", "display": "Solo", "group": "KOL", "cost_thb": 5000,
     "links": [link("tiktok", TT_1, "solo"), link("tiktok", TT_2, "solo")]},
    # the usual sheet: a plan row with the money, and a second row with links.
    # No posting numbers anywhere — this is ONE job.
    {"username": "kewpie", "display": "KEWPIE KOL", "group": "Review", "cost_thb": 45000,
     "boost_thb": 20000, "kpis": [{"metric": "reach", "target": 600000}], "links": []},
    {"username": "kewpie", "display": "kewpie", "group": "Brief", "boost_thb": 999,
     "links": [link("tiktok", TT_3, "kewpie"), link("tiktok", TT_4, "kewpie")]},
    # numbered postings, but only one of them posted so far
    {"username": "early", "display": "Early", "group": "KOL", "boost_thb": 7000,
     "post_no": "โพสต์ที่ 1", "post_label": "โพสต์ที่ 1 · A",
     "links": [link("facebook", FB_E, "early")]},
    {"username": "early", "display": "Early", "group": "KOL",
     "post_no": "โพสต์ที่ 2", "post_label": "โพสต์ที่ 2 · B", "links": []},
    # the same brand written on both rows is not a posting number
    {"username": "samebrand", "display": "Same", "group": "KOL", "post_label": "Falles",
     "links": [link("facebook", FB_1, "samebrand")]},
    {"username": "samebrand", "display": "Same", "group": "KOL", "post_label": "Falles",
     "links": [link("facebook", FB_2, "samebrand")]},
]

print("import")
check("import needs a login",
      client.post("/api/roster/report/bulk?campaign=lb", json={"kols": SHEET}).status_code == 401)
r = client.post("/api/roster/report/bulk?campaign=lb", headers=H, json={"kols": SHEET})
check("six accounts from eleven rows", r.status_code == 200 and r.json()["count"] == 6, r.text[:200])

# What a refresh stores: one post per link, keyed by that link. X is stored
# under its canonical URL (no ?s=46), as refresh persists it.
STATS = {("punpromotion", "facebook", FB_A): 987, ("punpromotion", "instagram", IG_A): 153,
         ("punpromotion", "x", X_A): 1321, ("punpromotion", "facebook", FB_B): 444,
         ("punpromotion", "instagram", IG_B): 55, ("salehere", "facebook", FB_S): 825,
         ("solo", "tiktok", TT_1): 9000, ("solo", "tiktok", TT_2): 300,
         ("kewpie", "tiktok", TT_3): 2500, ("kewpie", "tiktok", TT_4): 80,
         ("early", "facebook", FB_E): 61,
         ("samebrand", "facebook", FB_1): 10, ("samebrand", "facebook", FB_2): 20}
with session_scope() as session:
    for (user, plat, url), likes in STATS.items():
        session.add(ReportPost(
            campaign="lb", username=user, platform=plat,
            video_id=link_vid("lb", user, plat, url), url=url,
            views=likes * 10 if plat in ("tiktok", "x") else 0, likes=likes,
            comments=1, shares=2, saves=0))

print("report rows")
resp = client.get("/api/report/data?campaign=lb")  # the OPEN endpoint
rows = resp.json()["records"]


def block(user, slot):
    return [x for x in rows if x["username"] == user and x["slot"] == slot]


pun = [x for x in rows if x["username"] == "punpromotion"]
check("the page is one block per POSTED posting", sorted({x["slot"] for x in pun}) == [1, 2]
      and all(x["slot_count"] == 2 for x in pun))
check("the blocks carry no posting label — stats split, nothing else",
      "slot_label" not in resp.text and "โพสต์ที่" not in resp.text)
check("posting 1 has its own three links",
      [(x["platform"], x["likes"]) for x in block("punpromotion", 1)]
      == [("facebook", 987), ("instagram", 153), ("x", 1321)],
      str([(x["platform"], x["likes"]) for x in block("punpromotion", 1)]))
check("posting 2 shows ITS stats, not posting 1's again",
      [(x["platform"], x["likes"]) for x in block("punpromotion", 2)]
      == [("facebook", 444), ("instagram", 55)])
check("the posting still to come adds no row", len(pun) == 5)
check("the sheet's ?s=46 spelling still finds the stored X post",
      next(x for x in pun if x["platform"] == "x")["views"] == 13210)

print("everyone else is untouched")
sale = block("salehere", 1)
check("a one-row account is one unlabelled block",
      len(sale) == 1 and sale[0]["slot_count"] == 1)
kew = [x for x in rows if x["username"] == "kewpie"]
check("a KOL on two rows WITHOUT posting numbers is one job, one block",
      len(kew) == 2 and all(x["slot"] == 1 and x["slot_count"] == 1 for x in kew),
      str([(x["slot"], x["slot_count"]) for x in kew]))
check("…named by its first row", all(x["nickname"] == "KEWPIE KOL" and x["category"] == "Review"
                                     for x in kew))
check("…with the report's usual best-post-per-platform stats",
      [x["likes"] for x in kew] == [2500, 2500], str([x["likes"] for x in kew]))
solo = block("solo", 1)
check("two links on one row: one block, usual stats",
      [x["likes"] for x in solo] == [9000, 9000] and all(x["slot_count"] == 1 for x in solo))
early = [x for x in rows if x["username"] == "early"]
check("numbered postings with only ONE posted stay an ordinary block",
      len(early) == 1 and early[0]["slot_count"] == 1)
same = [x for x in rows if x["username"] == "samebrand"]
check("a repeated brand name is not a posting number",
      len(same) == 2 and all(x["slot_count"] == 1 for x in same))
blob = resp.text
# (cost_total / cost_by_kind on this payload are the Apify bill, by design)
leaked = [x for x in ("boost", "cost_thb", "cost_note", "kpi", "postings",
                      "45000", "12000", "22000", "600000") if x in blob]
check("no selling price, boost or KPI on the open endpoint", not leaked, str(leaked))

print("money per posting")
roster = {k["username"]: k for k in client.get("/api/roster/report?campaign=lb", headers=H).json()["kols"]}
p = roster["punpromotion"]
check("account total is the SUM of its postings", p["boost_thb"] == 22000.0, str(p["boost_thb"]))
check("KPI total is summed per unit", p["kpis"] == [{"metric": "views", "target": 150000}])
check("each posting keeps its own boost and KPI",
      [(x["slot"], x["boost_thb"]) for x in p["postings"]] == [(1, 10000.0), (2, 12000.0), (3, None)]
      and p["postings"][1]["kpis"] == [{"metric": "views", "target": 50000}])
check("one-row accounts carry no postings", roster["salehere"]["postings"] == []
      and roster["salehere"]["boost_thb"] == 10000.0 and roster["solo"]["cost_thb"] == 5000.0)
kw = roster["kewpie"]
check("an unnumbered two-row KOL keeps the FIRST row's money, as before",
      kw["postings"] == [] and kw["cost_thb"] == 45000.0 and kw["boost_thb"] == 20000.0
      and kw["kpis"] == [{"metric": "reach", "target": 600000}], json.dumps(kw, ensure_ascii=False)[:200])
view = client.get("/api/view/TokPOST12345/commercial").json()["kols"]
check("the client link gets each posting's KPI, and no money",
      [x["slot"] for x in view["punpromotion"]["postings"]] == [1, 2, 3]
      and view["punpromotion"]["postings"][1]["kpis"] == [{"metric": "views", "target": 50000}]
      and all(set(x) == {"slot", "label", "kpis"} for x in view["punpromotion"]["postings"])
      and "cost" not in json.dumps(view) and "boost" not in json.dumps(view),
      json.dumps(view["punpromotion"], ensure_ascii=False)[:200])

print("postings survive what touches the links")
with session_scope() as session:
    k = session.scalar(sa.select(ReportKol).where(ReportKol.campaign == "lb",
                                                  ReportKol.username == "punpromotion"))
    # refresh writes kol_links() back into links_json
    k.links_json = json.dumps(kol_links(k), ensure_ascii=False)
    pun_id = k.id
rows = client.get("/api/report/data?campaign=lb").json()["records"]
check("a refresh keeps the blocks apart",
      [len(block("punpromotion", n)) for n in (1, 2)] == [3, 2])

r = client.patch(f"/api/roster/report/{pun_id}", headers=H, json={"links": [
    {"url": FB_A}, {"url": IG_A}, {"url": X_A}, {"url": FB_B}, {"url": IG_B}]})
rows = client.get("/api/report/data?campaign=lb").json()["records"]
check("editing the links by hand keeps each link in its posting",
      r.status_code == 200 and [len(block("punpromotion", n)) for n in (1, 2)] == [3, 2],
      str([len(block("punpromotion", n)) for n in (1, 2)]))

print("rosters already in the database")
with eng.begin() as conn:
    conn.execute(sa.text(
        "insert into campaigns (key, name, emoji, active) values ('old','Old','📊',true)"))
    conn.execute(sa.text(
        "insert into report_kols (username, display, content_group, campaign, followers, "
        "active, sort_order, links_json, postings_json) values "
        "('merged','Merged','KOL','old',0,true,0,:two,NULL), "
        "('single','Single','KOL','old',0,true,1,:one,NULL), "
        "('v134','V134','KOL','old',0,true,2,:tagged,:unlabelled)"),
        {"two": json.dumps([link("facebook", FB_A, "merged"), link("facebook", FB_B, "merged")]),
         "one": json.dumps([link("tiktok", TT_1, "single")]),
         # what the short-lived v134 import stored for an unnumbered two-row KOL
         "tagged": json.dumps([{**link("tiktok", TT_3, "v134"), "slot": 2},
                               {**link("tiktok", TT_4, "v134"), "slot": 2}]),
         "unlabelled": json.dumps([{"slot": 1, "label": "", "cost_thb": 45000.0},
                                   {"slot": 2, "label": ""}])})
with session_scope() as session:
    for user, url, likes in (("merged", FB_A, 987), ("merged", FB_B, 444),
                             ("v134", TT_3, 2500), ("v134", TT_4, 80)):
        plat = "facebook" if "facebook" in url else "tiktok"
        session.add(ReportPost(campaign="old", username=user, platform=plat,
                               video_id=link_vid("old", user, plat, url), url=url,
                               views=0, likes=likes, comments=0, shares=0, saves=0))
    # a post stored under some older key: only findable as "its platform's post"
    session.add(ReportPost(campaign="old", username="single", platform="tiktok",
                           video_id="old_legacy_key", url="https://vt.tiktok.com/ZSabc/",
                           views=7777, likes=70, comments=0, shares=0, saves=0))
rows = client.get("/api/report/data?campaign=old").json()["records"]
merged = [x for x in rows if x["username"] == "merged"]
check("an old merged roster looks exactly as it did",
      [x["likes"] for x in merged] == [987, 987]
      and all(x["slot"] == 1 and x["slot_count"] == 1 for x in merged),
      str([x["likes"] for x in merged]))
check("a lone link still finds its platform's post",
      next(x for x in rows if x["username"] == "single")["views"] == 7777)
v134 = [x for x in rows if x["username"] == "v134"]
check("postings stored WITHOUT numbers are read as one job",
      len(v134) == 2 and all(x["slot"] == 1 and x["slot_count"] == 1 for x in v134)
      and [x["likes"] for x in v134] == [2500, 2500], str([(x["slot"], x["likes"]) for x in v134]))

print("an account the sheet no longer gives a post link")
REF = "https://www.tiktok.com/@someoneelse/video/7300000000000000099"
KEEP = "https://www.tiktok.com/@keeper/video/7300000000000000088"
with eng.begin() as conn:
    conn.execute(sa.text(
        "insert into campaigns (key, name, emoji, active) values ('ad','Addr','🥗',true)"))
# first import: a reference clip from the address tab was read as this KOL's post
client.post("/api/roster/report/bulk?campaign=ad", headers=H, json={"kols": [
    {"username": "planned", "display": "Planned", "group": "Review", "cost_thb": 45000,
     "links": [link("tiktok", REF, "someoneelse")]},
    {"username": "keeper", "display": "Keeper", "group": "Review",
     "links": [link("tiktok", KEEP, "keeper")]},
    {"username": "legacy", "display": "Legacy", "group": "Review", "links": []}]})
with session_scope() as session:
    for user, vid, url, views in (
            ("planned", link_vid("ad", "planned", "tiktok", REF), REF, 5700000),
            ("keeper", link_vid("ad", "keeper", "tiktok", KEEP), KEEP, 4321),
            # stored by a profile scrape under TikTok's own id, not from a link
            ("legacy", "7300000000000000077", "https://www.tiktok.com/@legacy/video/7300000000000000077", 999)):
        session.add(ReportPost(campaign="ad", username=user, platform="tiktok", video_id=vid,
                               url=url, views=views, likes=1, comments=0, shares=0, saves=0))
views = {x["username"]: x["views"] for x in client.get("/api/report/data?campaign=ad").json()["records"]}
check("(before) the reference clip shows as the KOL's post", views["planned"] == 5700000)
# the sheet is read again, this time without the address tab's links
client.post("/api/roster/report/bulk?campaign=ad", headers=H, json={"kols": [
    {"username": "planned", "display": "Planned", "group": "Review", "cost_thb": 45000,
     "links": [link("tiktok", "https://www.tiktok.com/@planned", "planned")]},  # profile only
    {"username": "keeper", "display": "Keeper", "group": "Review",
     "links": [link("tiktok", KEEP, "keeper")]},
    {"username": "legacy", "display": "Legacy", "group": "Review", "links": []}]})
recs = client.get("/api/report/data?campaign=ad").json()["records"]
views = {x["username"]: x["views"] for x in recs}
check("its stale stats are gone once it has no post link", views["planned"] == 0
      and not next(x for x in recs if x["username"] == "planned")["has_data"], str(views))
check("a KOL that still has its link keeps its stats", views["keeper"] == 4321)
check("posts from a profile scrape are not touched", views["legacy"] == 999)

print("\n== a long group name is shortened, not a failed import ==")
LONG = "Tiktok Nano Influencer (Fol 1K+) Tiktok VDO Tie in \nเลือก 3 Account เท่านั้น"
EXACT = "ก" * 64
r = client.post("/api/roster/report/bulk?campaign=lg", headers=H, json={"kols": [
    {"username": "a1", "group": LONG, "subgroup": LONG, "links": []},
    {"username": "a2", "group": EXACT, "links": []},
    {"username": "a3", "group": "Two\nlines", "links": []}]})
check("the import succeeds", r.status_code == 200, r.text[:200])
got = {k["username"]: k for k in client.get("/api/roster/report?campaign=lg", headers=H).json()["kols"]}
check("the long name fits the column", len(got["a1"]["group"]) <= 64 and len(got["a1"]["subgroup"]) <= 64
      and got["a1"]["group"].startswith("Tiktok Nano Influencer"), got["a1"]["group"])
check("names within the limit are untouched",
      got["a2"]["group"] == EXACT and got["a3"]["group"] == "Two\nlines")

print("\n== a Facebook login wall never replaces the post link ==")
from unittest import mock  # noqa: E402

import httpx  # noqa: E402

import app.report_refresh as rr  # noqa: E402

SHARE = "https://www.facebook.com/share/r/abc123/?mibextid=x"
STORY = "https://www.facebook.com/story.php?story_fbid=111&id=222"
WALL = '<link rel="canonical" href="https://www.facebook.com/login" />'
RealClient = httpx.Client


def resolve(routes):
    """_resolve_link(SHARE) against canned (status, location, body) answers."""
    def handler(req):
        for prefix, (code, loc, body) in routes.items():
            if str(req.url).startswith(prefix):
                return httpx.Response(code, headers={"location": loc} if loc else {}, text=body)
        return httpx.Response(404)
    with mock.patch("httpx.Client", lambda **kw: RealClient(
            transport=httpx.MockTransport(handler), **kw)), \
            mock.patch("app.netguard.is_public_http_url", lambda u: True):
        return rr._resolve_link(SHARE)


FB = "https://www.facebook.com"
NEXT = FB + "/login/?next=https%3A%2F%2Fwww.facebook.com%2Fstory.php%3Fstory_fbid%3D111%26id%3D222%26rdid%3Dz"
got = resolve({FB + "/share": (302, NEXT, ""), FB + "/login": (200, "", WALL)})
check("the wall's ?next= gives the post", got == STORY, got)
got = resolve({FB + "/share": (302, STORY + "&rdid=z", ""), FB + "/story": (302, FB + "/login/", ""),
               FB + "/login": (200, "", WALL)})
check("else the redirect before the wall does", got == STORY, got)
got = resolve({FB + "/share": (302, FB + "/login/", ""), FB + "/login": (200, "", WALL)})
check("else the team's own link is kept", got == SHARE, got)
got = resolve({FB + "/share": (302, FB + "/page/posts/9", ""), FB + "/page": (200, "", "")})
check("a link that opens resolves as before", got == FB + "/page/posts/9", got)
got = resolve({FB + "/share": (200, "", '<link rel="canonical" href="https://www.facebook.com/reel/5/" />')})
check("a share page's canonical is still used", got == FB + "/reel/5/", got)

print("\n== YouTube: the video page fills in what the actor misses ==")
SHORT = "https://www.youtube.com/shorts/abcDEF12345?feature=share"
check("a short is sent as its watch link", rr._yt_actor_url(SHORT) == "https://www.youtube.com/watch?v=abcDEF12345")
check("other links are sent unchanged", rr._yt_actor_url("https://youtu.be/abcDEF12345") == "https://youtu.be/abcDEF12345")
PAGE = ('{"videoDetails":{"videoId":"abcDEF12345","title":"A \\"b\\"","viewCount":"1311"},'
        '"likeCount":"21","publishDate":"2026-12-21T03:07:30-08:00",'
        '"ownerProfileUrl":"http://www.youtube.com/@Someone"}')
with mock.patch.object(rr.httpx, "get", lambda *a, **k: httpx.Response(200, text=PAGE)):
    y = rr._yt_html_stats(SHORT) or {}
check("views, likes, title and owner are read", (y.get("views"), y.get("likes"), y.get("caption"), y.get("username"))
      == (1311, 21, 'A "b"', "someone"), str(y))
with mock.patch.object(rr.httpx, "get", lambda *a, **k: httpx.Response(200, text="<html>sorry</html>")):
    check("a block page gives nothing, not zeros", rr._yt_html_stats(SHORT) is None)

print("\n== the backup TikTok actors: one link at a time ==")
import app.apify_client as ac  # noqa: E402

CLIP = "https://www.tiktok.com/@x/video/123"
ran = []


def fake_execute(payload, *, actor_id=None, **kw):
    ran.append((actor_id, payload.get("postURLs")))
    return [{"id": "123"}], {"status": "SUCCEEDED", "partial": False, "cost_usd": 0.001}


with mock.patch.object(ac, "_execute", fake_execute):
    def inspect(**q):
        return client.get("/api/scrape/inspect", headers=H, params={"url": CLIP, **q}).status_code
    check("a named backup runs its own actor", inspect(backup="harshmaur") == 200
          and ran == [("harshmaur~tiktok-scraper", [CLIP])], str(ran))
    ran.clear()
    check("any other name is refused and runs nothing", inspect(backup="someone~else") == 400 and not ran)
    check("no backup asked: the usual actor", inspect() == 200 and ran == [(None, [CLIP])], str(ran))
    ran.clear()
    check("it needs a login", client.get("/api/scrape/inspect", params={
        "url": CLIP, "backup": "harshmaur"}).status_code == 401 and not ran)

print("\n== a refresh asks the backup only for TikToks the main actor missed ==")
TT = "https://www.tiktok.com/@{}/video/{}"
asked, main_runs = [], []
backup_down = False


def fake_main(urls, **kw):
    main_runs.append(list(urls))
    out = [{"error": "Post not found or private.", "url": u} for u in urls if "/video/700" not in u]
    out += [{"id": "7001", "input": "m1", "playCount": 50, "diggCount": 5, "webVideoUrl": TT.format("m1", 7001),
             "authorMeta": {"name": "m1", "fans": 900}} for u in urls if "/video/7001" in u]
    return out, {"cost_usd": 0.004}


def fake_backup(urls, backup, **kw):
    asked.append((backup, sorted(urls)))
    if backup_down:
        raise rr.ApifyError("down")
    return [{"id": "8001", "title": "t", "views": 1000, "likes": 10, "comments": 1, "shares": 2, "bookmarks": 3,
             "channel": {"username": "M2"}, "postPage": TT.format("m2", 8001),
             "uploadedAtFormatted": "2026-12-01T10:00:00.000Z", "video": {"cover": "https://x/c.jpg"}},
            {"id": "8002", "views": 0, "likes": 0},                  # an empty row
            {"id": "9999", "views": 777, "likes": 7}], {"cost_usd": 0.003}  # someone else's clip


def tt_refresh():
    asked.clear(), main_runs.clear()
    with mock.patch.object(rr, "run_scrape_posts", fake_main), \
            mock.patch.object(rr, "run_scrape_tiktok_backup", fake_backup), \
            mock.patch.object(rr, "_cache_campaign_images", lambda *a, **k: 0):
        rr.refresh_report("tb")
    return {x["username"]: x for x in client.get("/api/report/data?campaign=tb").json()["records"]}


client.post("/api/roster/report/bulk?campaign=tb", headers=H, json={"kols": [
    {"username": "m1", "group": "G", "links": [link("tiktok", TT.format("m1", 7001), "m1")]},
    {"username": "m2", "group": "G", "links": [link("tiktok", TT.format("m2", 8001) + "?_r=1", "m2")]},
    {"username": "m3", "group": "G", "links": [link("tiktok", TT.format("m3", 8002), "m3")]}]})
got = tt_refresh()
check("only the missed clips are asked for, once",
      asked == [("apidojo", [TT.format("m2", 8001), TT.format("m3", 8002)])], str(asked))
check("the main actor's clip is unchanged", (got["m1"]["views"], got["m1"]["followers"]) == (50, 900))
check("a missed clip gets the backup's numbers", [got["m2"][f] for f in (
    "views", "likes", "comments", "shares", "saves", "posted")] == [1000, 10, 1, 2, 3, "2026-12-01"], str(got["m2"]))
check("an empty backup row stays 'no data'", not got["m3"]["has_data"] and got["m3"]["views"] == 0)
backup_down = True
got = tt_refresh()
check("a backup failure costs nothing already known",
      rr.state_for("tb")["status"] == "success" and got["m1"]["views"] == 50 and got["m2"]["views"] == 1000)
sent = []
with mock.patch.object(ac, "_execute", lambda payload, **kw: sent.append((kw["actor_id"], payload)) or ([], {})):
    ac.run_scrape_tiktok_backup(["u"], "apidojo")
check("the backup looks from Thailand", sent == [("apidojo~tiktok-scraper-api", {"postURLs": ["u"], "location": "TH"})])

print("\n== a share link becomes the real post link, and stays that way ==")
SH = "https://www.facebook.com/share/r/tok1/?mibextid=x"
SH2 = "https://www.facebook.com/share/p/tok2/"
SH3 = "https://www.facebook.com/share/p/tok3/"
VID = "https://www.facebook.com/story.php?story_fbid=111&id=222"
PHOTO = "https://www.facebook.com/page2/posts/333"
REEL = "https://www.facebook.com/reel/999/"
SHEET = {"kols": [
    {"username": "r1", "group": "G", "links": [link("facebook", SH, "")]},
    {"username": "r2", "group": "G", "links": [link("facebook", SH2, "")]},
    {"username": "r3", "group": "G", "links": [link("facebook", SH3, "")]}]}
looked_up = []


def fake_resolve(url):
    looked_up.append(url)
    return {SH: VID, SH2: PHOTO}.get(url, url)


def fake_fb(urls, **kw):
    out = []
    if any("111" in u for u in urls):  # a reel: the posts actor has no numbers
        out.append({"postId": "111", "url": VID})
    if any("333" in u for u in urls):
        out.append({"postId": "333", "url": PHOTO, "pageName": "page2", "likes": 12})
    return out, {"cost_usd": 0.0}


def fake_reel(url):
    return {"username": "222", "video_id": "999", "url": REEL, "caption": None, "cover_url": None,
            "avatar_url": None, "posted_at": None, "views": 0, "likes": 72, "comments": 0,
            "shares": 1, "saves": 0, "_owner": "222"} if "999" in url else None


def fb_refresh():
    with mock.patch.object(rr, "_resolve_link", fake_resolve), \
            mock.patch.object(rr, "run_scrape_fb", fake_fb), \
            mock.patch.object(rr, "_fb_reel_behind", lambda u: REEL if "111" in u else ""), \
            mock.patch.object(rr, "_fb_reel_html_stats", fake_reel), \
            mock.patch.object(rr, "run_scrape_fb_reels", lambda *a, **k: ([], {})), \
            mock.patch.object(rr, "run_scrape_fb_pages", lambda *a, **k: ([], {})), \
            mock.patch.object(rr, "_cache_campaign_images", lambda *a, **k: 0):
        rr.refresh_report("sl")


def stored():
    kols = client.get("/api/roster/report?campaign=sl", headers=H).json()["kols"]
    return {k["username"]: k["links"][0]["url"] for k in kols}


def shown():
    return {x["username"]: x for x in client.get("/api/report/data?campaign=sl").json()["records"]}


client.post("/api/roster/report/bulk?campaign=sl", headers=H, json=SHEET)
check("(before) the roster has the sheet's share links", stored()["r1"] == SH)
fb_refresh()
WANT = {"r1": REEL, "r2": PHOTO, "r3": SH3}
check("refresh stores the real links; an unopened one is kept", stored() == WANT, str(stored()))
got = shown()
check("the reel has its numbers, not zeros", (got["r1"]["likes"], got["r1"]["shares"]) == (72, 1), str(got["r1"]))
check("an ordinary post is read as before", got["r2"]["likes"] == 12)
client.post("/api/roster/report/bulk?campaign=sl", headers=H, json=SHEET)
check("syncing the same sheet again keeps the real links", stored() == WANT, str(stored()))
check("and the stats stay on them", shown()["r1"]["likes"] == 72 and shown()["r2"]["likes"] == 12)
looked_up.clear()
fb_refresh()
check("a known share link is not looked up again", SH not in looked_up and SH2 not in looked_up, str(looked_up))
check("the second refresh gives the same report", stored() == WANT and shown()["r1"]["likes"] == 72)
NEW = "https://www.facebook.com/page2/posts/444"
SHEET["kols"][1]["links"] = [link("facebook", NEW, "")]
client.post("/api/roster/report/bulk?campaign=sl", headers=H, json=SHEET)
check("a corrected link in the sheet wins", stored()["r2"] == NEW)
client.post("/api/roster/report/bulk?campaign=other", headers=H, json={"kols": [
    {"username": "z", "group": "G", "links": [link("facebook", SH, "")]}]})
check("another campaign is not affected", client.get(
    "/api/roster/report?campaign=other", headers=H).json()["kols"][0]["links"][0]["url"] == SH)
check("a login page or a profile is never remembered",
      not rr._is_real_post_link("https://www.facebook.com/login")
      and not rr._is_real_post_link("https://www.facebook.com/somepage"))

print()
if FAILS:
    print(f"FAIL: {len(FAILS)} check(s) failed")
    for f in FAILS:
        print("  -", f)
    sys.exit(1)
print("OK: all posting checks passed")
