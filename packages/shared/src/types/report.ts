import type { Platform } from './platform.js';
import type { KolKpi, KolPosting } from './roster.js';

/**
 * One row of `GET /api/report/data` — a single KOL on a single platform, showing
 * that platform's best-performing post.
 *
 * Rows exist for EVERY active roster entry, with zeroed stats when nothing has
 * been scraped yet, so the report's structure is visible before links are added.
 * `has_data` distinguishes "genuinely zero" from "not scraped".
 */
export interface ReportRecord {
  username: string;
  /** The roster's display name. */
  nickname: string;
  platform: Platform;
  /** Server-side human label for the platform. */
  platform_label: string;
  /** Subgroup when the campaign uses two levels, else the big group. */
  category: string;
  /** Top-level group — drives the "กลุ่มใหญ่" filter. */
  biggroup: string;
  followers: number;
  views: number;
  likes: number;
  comments: number;
  shares: number;
  saves: number;
  /** ISO date (yyyy-mm-dd) or '' when unknown. */
  posted: string;
  /** The post link ('' when nothing posted yet — the influencer view's
   *  Active/Waiting split depends on this staying post-only). */
  url: string;
  /** The KOL's channel/profile page, when the planner's file supplied one —
   *  '' otherwise, and then the name simply isn't a link. */
  profile_url: string;
  thumb: string;
  avatar: string;
  has_data: boolean;
  /**
   * Which posting of this account the row belongs to. 1 of 1 for everyone
   * except a page the sheet numbers as several postings with two or more of
   * them posted — that page gets one table block per posting. Optional only
   * so a response cached from before this field still renders.
   */
  slot?: number;
  slot_count?: number;
}

export interface ReportDataResponse {
  records: ReportRecord[];
  refreshed_at: string | null;
  roster_count: number;
  /** How many records actually have scraped stats. */
  post_count: number;
  kol_count: number;
  /** Accumulated Apify spend for this campaign, in USD. */
  cost_total: number;
  cost_count: number;
  /** Spend split by which button caused it. Runs recorded before the split
   *  existed are absent here, so `cost_total` minus the sum of these is the
   *  older, unattributable spend. */
  cost_by_kind: Record<string, { total: number; count: number }>;
}

/**
 * A record with the derived engagement figures the UI needs.
 *
 * ER rules, preserved exactly from the legacy renderer:
 *  - normally engagement / views
 *  - photo posts (Facebook/Instagram) expose no view count, so fall back to
 *    engagement / followers and flag it with `erByFollowers` (rendered as `*`)
 *  - with neither basis available, `erUnavailable` is set and the UI shows an
 *    em dash — never a fabricated 0.00%
 */
export interface ReportRecordDerived extends ReportRecord {
  engagement: number;
  er: number;
  erByFollowers: boolean;
  erUnavailable: boolean;
  /** Instagram hide-like-count: the scraper reports -1. Derived rows clamp the
   *  number to 0 for every sum, and this flag lets the UI say "ซ่อน" instead
   *  of a fabricated zero. */
  likesHidden: boolean;
}

/** Metric keys the podium can rank by. */
export const REPORT_METRICS = ['views', 'engagement', 'er', 'likes', 'saves'] as const;
export type ReportMetric = (typeof REPORT_METRICS)[number];

/** Sentinel used by the podium/group filters for "no filter". */
export const FILTER_ALL = 'ทั้งหมด';

/**
 * Progress of a long-running background job (`refresh`, `profiles`, `tiein`).
 * Held in the server's process memory, so it resets if the worker restarts.
 */
export type JobStatus = 'idle' | 'running' | 'success' | 'failed';

export interface JobState {
  status: JobStatus;
  message: string;
  started_at: string | null;
  finished_at: string | null;
  kol_count: number;
  /** Posts processed — the tie-in job reports newly-found shots here. */
  posts: number;
  cost_usd: number | null;
}

// ---- Background jobs -------------------------------------------------------

/** `GET /api/jobs/active` — one entry per running or just-finished job. */
export interface ActiveJob {
  key: string;
  campaign: string;
  campaign_name: string;
  emoji: string;
  kind: 'refresh' | 'profiles' | 'tiein' | 'comments' | 'advisor';
  kind_label: string;
  status: JobStatus;
  message: string;
  started_at: string | null;
  finished_at: string | null;
  done: number;
  /** 0 when the denominator is not known yet — the UI then shows a count with
   *  no progress bar rather than inventing a percentage. */
  total: number;
  cost_usd: number | null;
}

// ---- Comment breakdown -----------------------------------------------------

/**
 * Comment classification, mirroring app/comments.py. Two axes:
 *  - `category` is WHAT the comment is about, from a fixed set, so the donut can
 *    be compared across campaigns
 *  - `theme` is free text one step finer than the category (ติดทน, ผิวนุ่ม,
 *    โปรโมชัน), which is where product-specific detail lives without needing a
 *    different category set per campaign
 *
 * There is no sentiment axis. A pos/neu/neg field existed and was removed:
 * Thai carries polarity through sarcasm and joke-complaints, and the labels were
 * not dependable enough to show a client. Direction is read from the comment
 * text, which the panel and the Excel export both show verbatim.
 */
export type CommentCategory =
  'EFFECT' | 'SENSORY' | 'PRICE' | 'WHERE' | 'INTENT' | 'QUESTION' | 'ISSUE' | 'OFFTOPIC' | 'SPAM';

export interface CommentCategoryCount {
  code: CommentCategory;
  label: string;
  count: number;
  pct: number;
}

/** One filter chip over the preview list: a topic and how many sit behind it. */
export interface CommentTopicCount {
  code: CommentCategory;
  label: string;
  count: number;
}

export interface CommentPreviewItem {
  id: number;
  text: string;
  author: string | null;
  platform: string;
  /** Whose post it sits under — the card shows this, not just the commenter. */
  kol: string;
  /** Link to the post the comment was written under. Resolved at read time from
   *  the posts table, so it works for comments stored before this existed.
   *  Null when the post row is gone (roster edited after the scrape). */
  post_url: string | null;
  category: CommentCategory | null;
  label: string | null;
  theme: string | null;
  likes: number;
  posted_at: string | null;
}

/** `GET /api/report/comments` */
export interface CommentSummary {
  total: number;
  /** Scraped but not yet classified — shown rather than hidden, so the
   *  percentages are never quietly computed over a subset. */
  unclassified: number;
  /** How many of the total are replies rather than top-level comments. */
  replies: number;
  /** Replies a KOL wrote under their own post. Counted in `total` but excluded
   *  from `product_total` and the preview — a creator answering "อร่อยจริง ๆ"
   *  is advertising, not audience voice. */
  creator_replies: number;
  by_platform: Record<string, number>;
  categories: CommentCategoryCount[];
  /** Comments that touch the product, excluding the creators' own replies —
   *  the same set the preview list pages through. */
  product_total: number;
  /** Per-topic counts over that same set, so a chip's number always matches the
   *  page it opens. */
  by_topic: CommentTopicCount[];
  themes: { theme: string; count: number }[];
}

/** `GET /api/report/comments/list` */
export interface CommentListResponse {
  total: number;
  offset: number;
  limit: number;
  items: CommentPreviewItem[];
}

/** One row of the Excel export — every stored comment, nothing filtered out. */
export interface CommentExportRow {
  kol: string;
  platform: string;
  post_url: string | null;
  author: string | null;
  text: string;
  is_reply: boolean;
  category: CommentCategory | null;
  label: string | null;
  theme: string | null;
  likes: number;
  posted_at: string | null;
}

/** `GET /api/report/comments/export` */
export interface CommentExportResponse {
  total: number;
  /** True when the campaign holds more comments than one export can carry. */
  truncated: boolean;
  rows: CommentExportRow[];
}

// ---- Performance advisor ----------------------------------------------------

export interface AdvisorPost {
  handle: string;
  /** ONE entry per KOL (2026-09-02): a multi-platform person shows all their
   *  channels here as a combined label, e.g. "TikTok + Instagram". */
  platform: string;
  /** Score out of 10, anchored to the sold KPI — spec v3 (2026-09-02),
   *  replacing the 4-grade labels at the team's request. `null` means the
   *  post is under 3 days old and not judged yet ("รอประเมิน"). Absent on
   *  results stored by spec v2 — the panel then asks for a re-run. */
  score: number | null;
  /** Passes the boost gate (ER ≥1.2× median, save+share ≥15%, ≤7 days). */
  boost: boolean;
  /** ONE "คิดจาก: …" line naming the factors — CPM figures allowed, raw
   *  price/boost sums never. */
  reason: string;
}

export interface AdvisorResult {
  campaign_summary: string;
  posted_count: number;
  pending_count: number;
  median_er_by_platform: Record<string, number>;
  /** Absent on results stored by the v1 spec — the panel asks for a re-run.
   *  (v2-format entries exist too: their posts carry `grade`, no `score`.) */
  posts?: AdvisorPost[];
}

/** `GET /api/report/advisor` — the STORED analysis; running is a separate press. */
export interface AdvisorState {
  is_set: boolean;
  generated_at?: string;
  model?: string;
  result?: AdvisorResult;
}

/**
 * `GET /api/view/:token/commercial` — sold KPI / price / boost per KOL plus the
 * group KPIs, for the client link. Token-addressed like the comment reads (the
 * campaign-key endpoints stay clean of money); team decision of 2026-09-01 that
 * the client link shows the full commercial picture.
 */
export interface ViewCommercialResponse {
  kols: Record<
    string,
    {
      /** Never sent on a client link since 2026-11-30 (management decision):
       *  price and boost stay on the logged-in roster reads. Optional so the
       *  page's one commercial map can hold either source. */
      cost_thb?: number | null;
      boost_thb?: number | null;
      /** "Quota"/"Package" money cells — a word shown where the amount would be. */
      cost_note?: string | null;
      boost_note?: string | null;
      kpis: KolKpi[];
      /** Per-posting figures for an account listed on several sheet rows. */
      postings?: KolPosting[];
    }
  >;
  group_kpis: Record<string, KolKpi[]>;
}

/** `GET /api/report/packshot` */
export interface PackshotState {
  is_set: boolean;
  /** data: URI thumbnail, present only when one is set. */
  preview?: string;
}

/** `POST /api/report/packshot` */
export interface PackshotSaveResult {
  /** Clips that previously found no tie-in and are now eligible to retry. */
  unlocked?: number;
}
