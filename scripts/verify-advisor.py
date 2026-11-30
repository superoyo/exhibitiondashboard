#!/usr/bin/env python3
"""Advisor end-to-end on a throwaway local Postgres (spec v3: score /10).

LOCAL-ONLY dev check (needs the embedded pgserver, like scripts/dev_db.py):

    .venv/bin/python scripts/verify-advisor.py

Covers: the v3 scoring prompt and input assembly (sold KPIs, boost budget,
CPM from boost money, channel form, job-history medians, hidden-likes), the
run billing itself from the response's actual token usage into the advisor
cost line, storage + auth (401 without a session), and the leak checks
(no selling price on any open surface).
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
with admin.connect() as c:
    c.exec_driver_sql("DROP DATABASE IF EXISTS advtest")
    c.exec_driver_sql("CREATE DATABASE advtest")
os.environ["DATABASE_URL"] = f"postgresql://postgres:@/advtest?host={sock}"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
command.upgrade(Config(str(ROOT / "alembic.ini")), "head")

VID_LINKS = json.dumps([
    {"platform": "tiktok", "url": "https://www.tiktok.com/@vidkol/video/1",
     "handle": "vidkol"},
    {"platform": "tiktok", "url": "https://www.tiktok.com/@vidkol",
     "handle": "vidkol"},
])

eng = sa.create_engine(os.environ["DATABASE_URL"])
with eng.begin() as c:
    c.execute(sa.text(
        "insert into campaigns (key, name, emoji, active, view_token) values "
        "('dm','Dutch Mill','🥛',true,'Tok111222333'), ('old','Old','📊',true,NULL)"))
    c.execute(sa.text(
        "insert into report_kols (username, display, content_group, campaign, "
        "followers, active, sort_order, cost_thb, boost_thb, cost_note, "
        "kpi_json, links_json) "
        "values ('vidkol','Vid','Influ','dm',150000,true,0,30000,5000,NULL,:k,:v), "
        "('orgkol','Org','Influ','dm',50000,true,1,NULL,NULL,NULL,NULL,:v2), "
        "('waitkol','Wait','Influ','dm',9000,true,2,NULL,NULL,'Quota',NULL,NULL)"),
        {"k": json.dumps([{"metric": "views", "target": 100000}]), "v": VID_LINKS,
         "v2": json.dumps([{"platform": "tiktok",
                            "url": "https://www.tiktok.com/@orgkol/video/9",
                            "handle": "orgkol"}])})
    c.execute(sa.text(
        "insert into report_group_kpis (campaign, group_name, kpi_json) "
        "values ('dm','Influ',:g)"),
        {"g": json.dumps([{"metric": "views", "target": 500000}])})
    c.execute(sa.text(
        "insert into report_posts (campaign, username, platform, video_id, url, "
        "views, likes, comments, shares, saves, posted_at) values "
        "('dm','vidkol','tiktok','dm_t_1','https://www.tiktok.com/@vidkol/video/1',"
        " 63700,79,1,1,1,'2026-08-02'), "
        "('dm','vidkol','facebook','dm_f_1','https://www.facebook.com/vidkol/posts/7',"
        " 0,15000,300,1500,0,'2026-08-02'), "
        "('dm','orgkol','tiktok','dm_t_9','https://www.tiktok.com/@orgkol/video/9',"
        " 8000,90,5,3,2,'2026-08-20'), "
        "('old','vidkol','tiktok','old_t_1','https://www.tiktok.com/@vidkol/video/9',"
        " 40000,300,10,5,20,'2026-05-01'), "
        "('old','vidkol','tiktok','old_t_2','https://www.tiktok.com/@vidkol/video/8',"
        " 60000,500,20,10,30,'2026-05-08')"))
eng.dispose()

import app.auth as auth_mod  # noqa: E402
auth_mod.validate_token = lambda tok: tok == "t"

captured: dict = {}
CANNED = {"campaign_summary": "ทดสอบ", "posted_count": 2, "pending_count": 1,
          "median_er_by_platform": {"TikTok": 0.13},
          "posts": [{"handle": "@vidkol", "platform": "TikTok + Facebook",
                     "score": 5, "boost": False,
                     "reason": "คิดจาก: views 63.7K = 64% ของ KPI 100K · CPM จริง 78.49 แพงกว่าที่ขาย 50"}]}
import app.tiein as tiein_mod  # noqa: E402

# ---- fake the channel-page scrapes (ฟอร์มช่อง) ------------------------------
# Spec v3: a measurable KPI means the score stops at the KPI, so vidkol
# (views-KPI, posted TikTok+FB) must NOT be fetched at all. orgkol has no KPI
# → fetched; one returned clip is the tracked campaign post (dm_t_9) and must
# be EXCLUDED; the organic two give median views 20000, engagement 330.
import app.channel_form as chform_mod  # noqa: E402

chform_calls = {"tiktok": 0, "fb": 0}


def fake_channel_tiktok(usernames, per=10, **kw):
    chform_calls["tiktok"] += 1
    assert list(usernames) == ["orgkol"], usernames
    items = [
        {"input": "orgkol", "id": "dm_t_9", "playCount": 999999,
         "diggCount": 9, "commentCount": 9, "shareCount": 9, "collectCount": 9,
         "webVideoUrl": "https://www.tiktok.com/@orgkol/video/9"},
        {"input": "orgkol", "id": "org_1", "playCount": 30000, "diggCount": 400,
         "commentCount": 10, "shareCount": 15, "collectCount": 5,
         "webVideoUrl": "https://www.tiktok.com/@orgkol/video/501"},
        {"input": "orgkol", "id": "org_2", "playCount": 10000, "diggCount": 200,
         "commentCount": 10, "shareCount": 10, "collectCount": 10,
         "webVideoUrl": "https://www.tiktok.com/@orgkol/video/502"},
    ]
    return items, {"cost_usd": 0.037}


def fake_channel_fb(page_url, per=10, **kw):
    chform_calls["fb"] += 1
    return [], {"cost_usd": 0.001}


chform_mod.run_scrape_channel_tiktok = fake_channel_tiktok
chform_mod.run_scrape_channel_fb = fake_channel_fb


def fake_claude(content, max_tokens=1500, model=None, with_usage=False):
    captured["prompt"] = content[0]["text"]
    captured["model"] = model
    text = "```json\n" + json.dumps(CANNED, ensure_ascii=False) + "\n```"
    return (text, {"input_tokens": 8000, "output_tokens": 3000}) if with_usage else text


tiein_mod._claude = fake_claude

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402
from app.advisor import run_advisor  # noqa: E402

cl = TestClient(app)
H = {"Authorization": "Bearer t"}
fails = []


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


print("-- advisor run (spec v3: score /10) --")
out = run_advisor("dm")
check(out.get("status") == "success", f"run: {out}")
check(captured.get("model") == "claude-opus-5", f"model: {captured.get('model')}")
check("คะแนน 1–10" in captured["prompt"] and '"score": 1-10' in captured["prompt"],
      "v3 scoring prompt in use")
check("ห้ามเอา channel_recent/prior_history มาถ่วงคะแนนต่อ" in captured["prompt"],
      "KPI settles it — channel comparisons forbidden past the KPI (team rule)")
rows = json.loads(captured["prompt"].split("ข้อมูลรายคน:\n", 1)[1])
vrow = next(r for r in rows if r["handle"] == "@vidkol")
check(len(vrow["posts"]) == 2 and "ห้ามแยกรายแพลตฟอร์ม" in captured["prompt"]
      and '"TikTok + Instagram"' in captured["prompt"],
      "one entry per PERSON — platforms nest inside, prompt + few-shot agree")
check(vrow["kpis"] == [{"metric": "views", "target": 100000}],
      f"sold KPI reaches the model: {vrow['kpis']}")
check(vrow["boost_thb"] == 5000.0, "boost budget reaches the model")
# KPI is per person → the entry carries the person totals across platforms:
# views 63700+0, engagement 82 + 16800.
check(vrow["person_total_views"] == 63700
      and vrow["person_total_engagement"] == 16882,
      f"person totals on the entry: {vrow['person_total_views']}"
      f"/{vrow['person_total_engagement']}")
check("ห้ามเอาโพสต์เดียวไปหารเป้าทั้งก้อน" in captured["prompt"],
      "prompt forbids judging one post against the whole personal KPI")
check("(ฐาน" not in captured["prompt"],
      "no internal score jargon left for the model to copy (ฐาน X confused the team)")
check(vrow["cpm_sold_thb"] == 50.0 and vrow["cpm_actual_thb"] == 78.49,
      f"CPM from boost money over the person's TOTAL views: "
      f"{vrow['cpm_sold_thb']}/{vrow['cpm_actual_thb']}")
check(vrow["prior_history"] == {"posts": 2, "median_views": 50000,
                                "median_engagement": 447},
      f"channel history = medians of OUR past campaigns: {vrow['prior_history']}")

# ฟอร์มช่อง (channel form): vidkol has a measurable KPI → the score stops at
# the KPI, so no channel page is bought for them (TikTok OR Facebook). orgkol
# has no KPI → one TikTok batch, with OUR tracked clip excluded.
check(chform_calls == {"tiktok": 1, "fb": 0},
      f"channel pages bought only where the KPI can't settle it: {chform_calls}")
check(all(pp["channel_recent"] is None for pp in vrow["posts"]),
      "KPI carrier gets no channel_recent — nothing was fetched for them")
orow = next(r for r in rows if r["handle"] == "@orgkol")
check(orow["posts"][0]["channel_recent"] == {"posts": 2, "median_views": 20000,
                                             "median_engagement": 330,
                                             "median_er_pct": 1.87},
      f"no-KPI KOL gets the channel form, campaign clip excluded: "
      f"{orow['posts'][0]['channel_recent']}")

# Facebook post with no view count → graded on the engagement basis, never
# dumped into TOO_EARLY (Kirei Kirei feedback, 2026-09-01).
vtt = next(pp for pp in vrow["posts"] if pp["platform"] == "TikTok")
vfb = next(pp for pp in vrow["posts"] if pp["platform"] == "Facebook")
check(vfb["views"] == 0 and vfb["er_method"] == "followers"
      and vfb["er_pct"] == 11.2,
      f"no-views post gets follower-based ER: {vfb['er_pct']}/{vfb['er_method']}")
check(vfb["er_follow_pct"] == 11.2 and vtt["er_follow_pct"] == 0.05,
      "er_follow_pct on EVERY post — same-basis comparator across platforms")
check("ห้ามงดให้คะแนนเพียงเพราะไม่มี views" in captured["prompt"],
      "prompt forbids withholding a score just because views are hidden")

print("\n-- storage, billing, auth --")
r = cl.get("/api/report/advisor?campaign=dm", headers=H)
j = r.json()
check(r.status_code == 200 and j["is_set"]
      and j["result"]["posts"][0]["score"] == 5,
      f"stored v3 result served: {r.text[:90]}")
r = cl.get("/api/report/data", params={"campaign": "dm"})
adv = (r.json().get("cost_by_kind") or {}).get("advisor") or {}
check(adv.get("total") == 0.115 and adv.get("count") == 1,
      f"cost from real usage (8K in + 3K out on Opus = $0.115): {adv}")
cf = (r.json().get("cost_by_kind") or {}).get("chform") or {}
check(cf.get("total") == 0.037 and cf.get("count") == 1,
      f"channel-form Apify spend on its own cost line: {cf}")
recs_json = json.dumps(r.json()["records"])
check("30000" not in recs_json and '"cost' not in recs_json
      and '"boost' not in recs_json and '"kpis"' not in recs_json,
      "no money fields in open records")
check(cl.get("/api/report/advisor?campaign=dm").status_code == 401,
      "advisor without login → 401 (campaign keys are guessable)")

# The client LINK shows the sold KPIs + the stored analysis — token-addressed,
# no session needed. Price and boost are NOT on it (management, 2026-11-30).
r = cl.get("/api/view/Tok111222333/advisor")
check(r.status_code == 200 and r.json()["result"]["posts"][0]["score"] == 5,
      "client link reads the stored analysis by token")
r = cl.get("/api/view/Tok111222333/commercial")
j = r.json()
check(r.status_code == 200
      and j["kols"]["vidkol"] == {"kpis": [{"metric": "views", "target": 100000}],
                                  "postings": []}
      and "waitkol" not in j["kols"]   # its only commercial data was a Quota note
      and j["group_kpis"] == {"Influ": [{"metric": "views", "target": 500000}]},
      f"client link reads the sold KPIs by token: {r.text[:120]}")
check('"cost' not in r.text and '"boost' not in r.text
      and "30000" not in r.text and "5000.0" not in r.text and "Quota" not in r.text,
      f"client link carries no price, boost or money note: {r.text[:160]}")
check(cl.get("/api/view/WRONGTOKEN00/advisor").status_code == 404
      and cl.get("/api/view/WRONGTOKEN00/commercial").status_code == 404,
      "wrong token → 404, nothing served")

# Comment Excel export on the client link (team ask 2026-09-11) — token read
# works sessionless, the campaign-key read stays behind login, bad token 404s.
r = cl.get("/api/view/Tok111222333/comments/export")
check(r.status_code == 200 and set(r.json()) >= {"total", "truncated", "rows"},
      f"client link exports the comment spreadsheet: {r.status_code}")
check(cl.get("/api/report/comments/export", params={"campaign": "dm"}).status_code == 401
      and cl.get("/api/view/WRONGTOKEN00/comments/export").status_code == 404,
      "export by campaign key still needs login; wrong token → 404")

print("\n-- channel-form cache --")
out2 = run_advisor("dm")
check(out2.get("status") == "success"
      and chform_calls == {"tiktok": 1, "fb": 0},
      f"second run within 30 days scrapes NOTHING (cache): {chform_calls}")

from app.db import engine as app_engine  # noqa: E402
app_engine.dispose()
with admin.connect() as c:
    c.exec_driver_sql("DROP DATABASE IF EXISTS advtest")
print()
if fails:
    print(f"❌ {len(fails)} check(s) failed")
    sys.exit(1)
print("✅ all advisor checks passed")
