// Types only — `import type` is erased at compile time, so SheetJS itself is
// NOT pulled into this chunk. The runtime module is loaded on demand below.
import type * as XLSX from 'xlsx';
import type { BulkKol, KolKpi } from '@kol/shared';

import {
  dedupeLinks,
  handleFromUrl,
  isProfileUrl,
  looksUrl,
  NONWORK_URL,
  normalizeUrl,
  platformOf,
  urlsIn,
} from './urlHelpers';

/**
 * Excel/CSV → KOL list.
 *
 * A single cell often holds several platform links, so every URL in a row is
 * collected and classified rather than assuming one link per column.
 *
 * Grouping precedence, unchanged from the legacy parser:
 *   explicit หมวด/group column  >  sheet name (multi-sheet)  >  section-header row
 */

/**
 * Stringify one spreadsheet cell.
 *
 * `sheet_to_json` yields strings, numbers, booleans or Dates. Anything else is
 * treated as empty rather than stringified — a stray object would otherwise
 * become the literal text "[object Object]" and could be mistaken for a
 * username or a group name.
 */
function cellText(v: unknown): string {
  if (v == null) return '';
  if (typeof v === 'string') return v.trim();
  if (typeof v === 'number' || typeof v === 'boolean') return String(v);
  if (v instanceof Date) return v.toISOString();
  return '';
}

const text = cellText;
const lower = (v: unknown): string => cellText(v).toLowerCase();

/** First header column whose name contains any of `keys`. */
function pickCol(headers: string[], keys: string[]): number {
  for (let i = 0; i < headers.length; i++) {
    const h = headers[i];
    if (h && keys.some((k) => h.includes(k))) return i;
  }
  return -1;
}

const COL_USERNAME = [
  'username',
  'handle',
  'ผู้ใช้',
  'บัญชี',
  'user',
  'ไอดี',
  'ชื่อบัญชี',
  'account',
  'acc',
  'เพจ',
  'fanpage',
  'ช่อง',
  'channel',
  'kol',
  'influencer',
  'influ',
  'อินฟลู',
  'ชื่อ',
  'name',
];
const COL_GROUP = ['หมวด', 'ประเภท', 'group', 'category', 'type', 'tier', 'กลุ่ม'];
const COL_SUBGROUP = ['ย่อย', 'subgroup', 'sub'];
const COL_FOLLOWERS = ['follow', 'ติดตาม', 'fan'];
// Commercial columns from the planner's sheet. Boost is matched BEFORE cost so
// a header like "Boost Budget" cannot be eaten by the generic "budget"/"ราคา"
// cost words. KPI columns are collected (plural — some sheets split unit and
// number into two columns) and their text is parsed as one string.
const COL_BOOST = ['boost', 'บูส'];
const COL_COST = ['cost', 'ค่าตัว', 'ราคา', 'rate', 'budget', 'งบ'];
const COL_KPI = ['kpi', 'การันตี', 'เป้า', 'target', 'guarantee'];
// What the sheet calls a row's POSTING — "โพสต์ที่ 7" for Falles, "โพสต์ที่ 8"
// for Q'Lean, for a promotion page bought for several posts. The NUMBER column
// is the only thing that makes rows of one account separate postings: most
// sheets that list a KOL twice do it for other reasons (a plan row and a links
// row), and treating those as two postings tore every such report apart
// (Kewpie, 2026-11-19). The brand column only decorates the label.
const COL_POST_NO = [
  'quota',
  'โควต้า',
  'โควตา',
  'ครั้งที่',
  'โพสต์ที่',
  'โพสที่',
  'no. post',
  'episode',
];
const COL_POST_BRAND = ['brand', 'แบรนด์', 'product', 'สินค้า'];
// Columns that hold the BUYOUT deal — the term, and the link to the clip file
// the client bought to reuse ("Buyout", "Link buy out", "ไฟล์สำหรับ buy out").
// A link in one of these is a file handed over, not a post, so it is never
// imported. Team rule (2026-11-30): a link outside the post-link column is
// presumed unrelated. Only buyout is enforced by column so far — other teams
// still write real post links under "Remark", "Orther" and unnamed columns.
const COL_BUYOUT = /buy\s*-?\s*out|บายเอา|บายเอ้า/;
// What a header says when its column holds the links to the POSTS themselves:
// "Link Post", "Link", "Post", "ลิงก์โพสต์", "URL". Team rule (2026-11-30): a
// link counts as a post only when it sits in such a column — everything else in
// the row (remarks, drafts, files, reference clips) is presumed unrelated. A
// profile column ("Profile link") names the KOL but is not a post column.
const COL_POST_LINK = /link|ลิงก์|ลิงค์|ลิ้งก์|ลิ้งค์|ลิ้ง|url|post|โพสต์|โพส/;
const COL_PROFILE = /profile|โปรไฟล์|โพรไฟล์/;
// A merged header wider than this is the sheet's title banner, not a column
// group ("Link Post" over TikTok / IG / FB), and says nothing about a column.
const MAX_GROUP_SPAN = 8;

/**
 * "12,500", "฿12,500.50", "100K", "1.2m" → number. null when no digits.
 * K/M suffixes appear constantly in planner KPI cells ("100K views").
 */
function parseAmount(raw: string): number | null {
  const m = /([0-9][0-9,]*(?:\.[0-9]+)?)\s*([kKmM]?)/.exec(raw.replace(/[฿$]/g, ''));
  if (!m?.[1]) return null;
  const base = Number.parseFloat(m[1].replace(/,/g, ''));
  if (!Number.isFinite(base)) return null;
  const mul = m[2]?.toLowerCase() === 'k' ? 1_000 : m[2]?.toLowerCase() === 'm' ? 1_000_000 : 1;
  return base * mul;
}

/** The unit vocabulary the planner team actually sells on. */
function kpiMetricOf(fragment: string): string {
  const low = fragment.toLowerCase();
  if (/reach|รีช|เข้าถึง/.test(low)) return 'reach';
  if (/imp|อิม/.test(low)) return 'impressions';
  if (/inter|eng|ปฏิสัมพันธ์|เอนเกจ/.test(low)) return 'interaction';
  if (/view|วิว|ยอดชม/.test(low)) return 'views';
  return '';
}

/**
 * KPI cell text → list of {metric, target}. A LIST, because one KOL can be
 * sold on two KPIs at once — "100K Views + 5,000 Engagement". The text is
 * split on the separators planner sheets actually use (/ + , และ newlines)
 * and each fragment read as "unit word + number"; a fragment with a number
 * but an unrecognised word keeps the number with metric '' rather than being
 * dropped. Units seen so far: Views · Impressions · Interaction/Engagement ·
 * Reach (the last two verifiable only from the creator's own insights).
 */
function parseKpis(raw: string): { metric: string; target: number }[] {
  const out: { metric: string; target: number }[] = [];
  // A comma is a LIST separator only when what follows is not a digit —
  // otherwise it is the thousands separator inside "250,000".
  for (const fragment of raw.split(/[/+\n·]|และ|,(?=\s*\D)/)) {
    const target = parseAmount(fragment);
    if (target === null || target <= 0) continue;
    const metric = kpiMetricOf(fragment);
    if (out.some((k) => k.metric === metric)) continue; // same unit twice = noise
    out.push({ metric, target });
  }
  return out;
}

/** Words that leak in as a "username" when a header row is mistaken for data. */
const HEADER_WORDS = new Set([
  'name',
  'ชื่อ',
  'username',
  'user',
  'kol',
  'influencer',
  'influ',
  'link',
  'ลิงก์',
  'no',
  'ลำดับ',
  'account',
  'ช่อง',
  'channel',
  'handle',
  'id',
]);

/**
 * A running-number cell — "1", "2.", "#3", "1.1" — is the sheet's row counter,
 * never an account. Bounded to 4 digits so a numeric Facebook page id
 * (100063588291234) is still allowed through as a handle.
 */
const INDEX_LIKE = /^#?\d{1,4}(\.\d{1,3})?\s*[.)]?$/;

/**
 * Words that mark a cell as a real COLUMN HEADER. Header detection scores rows
 * by how many cells match one of these, because "first row with 2+ filled
 * cells" broke on the Pao Win Wash Proof sheet: its decorative top row held
 * " Tiktok Micro Influencer" + "เลือก 10 Account" — two filled cells — and once
 * that row was taken as the header, every column (Boost Budget, Kpi) went
 * unfound for the whole sheet.
 */
/**
 * The word a money cell carries INSTEAD of a number, canonicalised. The two
 * the sales team actually writes (Pao Win Wash, 2026-09-18): "Quota" — the
 * client spends a posting quota bought earlier, nothing new is charged — and
 * "Package" — sold as a bundle with no per-head price. Anything else stays
 * null: free text in a money column is noise, not a price label.
 */
function moneyNote(raw: string): string | null {
  if (/quota|โควต้า|โควตา/i.test(raw)) return 'Quota';
  if (/package|แพ็กเกจ|แพ็คเกจ/i.test(raw)) return 'Package';
  return null;
}

const HEADER_HINTS = [
  ...COL_USERNAME,
  ...COL_GROUP,
  ...COL_SUBGROUP,
  ...COL_FOLLOWERS,
  ...COL_BOOST,
  ...COL_COST,
  ...COL_KPI,
  'link',
  'ลิงก์',
  'period',
  'sow',
  'สถานะ',
];

const SOCIAL = /(tiktok\.com|facebook\.com|fb\.watch|instagram\.com|youtu|x\.com|twitter\.com)/i;

/**
 * Sheet NAMES that mean "the team's shipping notes" whatever the tab holds. The
 * address tab is where the team keeps delivery details and, often, reference
 * clips to show the KOL — and those reference links were being imported as
 * the KOL's posts, other creators' stats and all (Kewpie, 2026-11-19). A tab
 * named like this is skipped outright. Narrower than ADDRESS_WORDS on purpose:
 * "tracking" in a NAME is as likely to be the post-tracking sheet.
 */
const ADDRESS_SHEET_NAMES = ['address', 'addr', 'ที่อยู่', 'จัดส่ง', 'ส่งของ'];

/** Sheet/column words that mark a shipping-address tab rather than campaign work. */
const ADDRESS_WORDS = [
  'address',
  'addr',
  'ที่อยู่',
  'จัดส่ง',
  'ส่งของ',
  'shipping',
  'delivery',
  'ไปรษณีย์',
  'พัสดุ',
  'tracking',
  'ผู้รับ',
  'เบอร์',
  'โทร',
  'ของรางวัล',
  'เลขที่บ้าน',
];

/** The SheetJS module, passed in so it can be loaded on demand. */
type XlsxModule = typeof import('xlsx');

export interface ParsedWorkbook {
  kols: BulkKol[];
  /** Per-sheet header summary, shown when nothing could be parsed. */
  debug: string;
  /** Sheets skipped as non-work (e.g. address tabs). */
  skipped: string[];
}

/**
 * Excel keeps a merged cell's value in its TOP-LEFT cell only — every other
 * cell in the range reads as empty, even though the sheet visibly shows the
 * value beside every row. Planner sheets lean on this constantly: a boost
 * budget merged down a package, a KPI merged across a whole group.
 *
 * This copies each VERTICAL merge's value down its rows so parsing sees what
 * the sheet shows. Horizontal merges are deliberately left alone — the classic
 * merged campaign-title row spans columns, and propagating it would put text
 * in several cells and get the title row mistaken for the header again (the
 * exact bug that once imported usernames as 1,2,3,4,5).
 *
 * Returns a merge id per affected cell ("row:col" -> "col@top"), so the caller
 * can tell "this KPI cell is shared with other rows" — and WHICH rows share it
 * — from "this row has its own KPI".
 */
function spreadVerticalMerges(
  xlsx: XlsxModule,
  sheet: XLSX.WorkSheet,
  rows: unknown[][],
): Record<string, string> {
  const spans: Record<string, string> = {};
  try {
    const origin = xlsx.utils.decode_range(sheet['!ref'] ?? 'A1').s;
    for (const m of sheet['!merges'] ?? []) {
      if (m.s.c !== m.e.c || m.e.r <= m.s.r) continue; // vertical, >1 row only
      const col = m.s.c - origin.c;
      const top = m.s.r - origin.r;
      const value = rows[top]?.[col];
      if (!text(value)) continue;
      for (let r = top; r <= m.e.r - origin.r; r++) {
        const target = rows[r];
        if (target) {
          target[col] = value;
          spans[`${r}:${col}`] = `${col}@${top}`;
        }
      }
    }
  } catch {
    // Malformed merge metadata — plain per-cell parsing still works.
  }
  return spans;
}

/**
 * Each column's header as the sheet SHOWS it — the header row plus up to two
 * rows above it, with merged group headers spread over the columns they span.
 * "Link Post" merged across three platform columns labels all three; a plain
 * read of the header row would see the label on the first and nothing on the
 * rest. Used only to decide which columns hold post links: the `headers` array
 * the other column picks rely on is left exactly as it was.
 */
function columnLabels(
  xlsx: XlsxModule,
  sheet: XLSX.WorkSheet,
  rows: unknown[][],
  headerIndex: number,
): string[] {
  const top = Math.max(0, headerIndex - 2);
  let width = 0;
  for (let r = top; r <= headerIndex; r++) width = Math.max(width, rows[r]?.length ?? 0);
  const band: string[][] = [];
  for (let r = top; r <= headerIndex; r++) {
    band.push(Array.from({ length: width }, (_, c) => lower(rows[r]?.[c])));
  }
  try {
    const origin = xlsx.utils.decode_range(sheet['!ref'] ?? 'A1').s;
    for (const m of sheet['!merges'] ?? []) {
      const r0 = m.s.r - origin.r;
      const r1 = m.e.r - origin.r;
      const c0 = m.s.c - origin.c;
      const c1 = m.e.c - origin.c;
      if (r1 < top || r0 > headerIndex || r0 < 0 || c0 < 0) continue;
      if (c1 - c0 + 1 > MAX_GROUP_SPAN) continue;
      const value = lower(rows[r0]?.[c0]);
      if (!value) continue;
      for (let r = Math.max(r0, top); r <= Math.min(r1, headerIndex); r++) {
        const line = band[r - top];
        if (!line) continue;
        for (let c = c0; c <= c1 && c < width; c++) if (!line[c]) line[c] = value;
      }
    }
  } catch {
    // Malformed merge metadata — the header row's own cells still label.
  }
  return Array.from({ length: width }, (_, c) =>
    band
      .map((line) => line[c] ?? '')
      .filter((v) => v && !looksUrl(v))
      .join(' '),
  );
}

/**
 * Cell hyperlinks, keyed by row index. Teams often hyperlink the KOL's *name*
 * to their profile page, so this is sometimes the only place a username appears.
 */
function collectHyperlinks(
  xlsx: XlsxModule,
  sheet: XLSX.WorkSheet,
): Record<number, { col: number; url: string }[]> {
  const hyper: Record<number, { col: number; url: string }[]> = {};
  try {
    const range = xlsx.utils.decode_range(sheet['!ref'] ?? 'A1');
    for (let r = range.s.r; r <= range.e.r; r++) {
      for (let c = range.s.c; c <= range.e.c; c++) {
        const cell = sheet[xlsx.utils.encode_cell({ r, c })] as XLSX.CellObject | undefined;
        const target = cell?.l?.Target;
        if (target && /^https?:/i.test(target)) {
          const key = r - range.s.r;
          (hyper[key] ??= []).push({ col: c - range.s.c, url: target });
        }
      }
    }
  } catch {
    // A malformed !ref just means no hyperlink data; row text still parses.
  }
  return hyper;
}

/**
 * Sheets hidden inside the file are almost always leftovers from an old campaign
 * the team copied the file from, so they are never imported.
 *
 * Falls back to every sheet when they are ALL hidden — otherwise such a file
 * would import as empty with no explanation.
 */
function visibleSheetNames(wb: XLSX.WorkBook): string[] {
  const meta = wb.Workbook?.Sheets ?? [];
  const hidden = new Set(
    meta
      .filter((sheet) => sheet?.Hidden)
      .map((sheet) => sheet.name)
      .filter((name): name is string => Boolean(name)),
  );
  const visible = wb.SheetNames.filter((name) => !hidden.has(name));
  return visible.length ? visible : wb.SheetNames;
}

export function parseWorkbook(xlsx: XlsxModule, wb: XLSX.WorkBook): ParsedWorkbook {
  const kols: BulkKol[] = [];
  // KPI cells merged across several rows: the value is a shared TOTAL. Team
  // decision (Pao Win Wash): split it evenly across the rows that share it,
  // as each person's own target — collected here, divided once the sheet's
  // member count is known.
  const shared: Record<string, { kpis: KolKpi[]; kolIdx: number[] }> = {};
  // Money merged down rows is the same deal: ฿245,000 boost merged over a
  // 10-person package is the PACK's budget, not ฿245,000 per head (Pao Win
  // Wash, 2026-09-02) — and a fee merged across a channel's EP1–EP3 rows is
  // one hire, not three. Cost and boost tracked separately because their
  // merges can span different row ranges in the same sheet.
  const sharedCost: Record<string, { amount: number; kolIdx: number[] }> = {};
  const sharedBoost: Record<string, { amount: number; kolIdx: number[] }> = {};
  const debug: string[] = [];
  const skipped: string[] = [];
  const sheetNames = visibleSheetNames(wb);
  const multiSheet = sheetNames.length > 1;

  for (const sheetName of sheetNames) {
    const sheet = wb.Sheets[sheetName];
    if (!sheet) continue;

    const rows = xlsx.utils.sheet_to_json<unknown[]>(sheet, {
      header: 1,
      blankrows: true,
      defval: '',
    });
    if (!rows.length) continue;

    const hyper = collectHyperlinks(xlsx, sheet);
    const mergeSpans = spreadVerticalMerges(xlsx, sheet, rows);

    // Header = within the first rows (up to the first row that carries a URL —
    // that one is data), the row whose cells match the MOST header words, two
    // matches minimum. Scoring, not position: title rows above the header can
    // hold header-ish words too (" Tiktok Micro Influencer" + "เลือก 10
    // Account" scores 2), but the real header row outsc scores them (No · name ·
    // Link · Boost Budget · Kpi · Period ≈ 6). Falls back to the old shape
    // rules (first row with 2+ filled cells, else first content) for sheets
    // with unrecognised header names.
    let headerIndex = -1;
    let bestScore = 0;
    for (let i = 0; i < Math.min(rows.length, 10); i++) {
      const cells = (rows[i] ?? []).map(lower);
      if (cells.some((c) => looksUrl(c))) break; // reached data
      const score = cells.filter((c) => c && HEADER_HINTS.some((k) => c.includes(k))).length;
      if (score >= 2 && score > bestScore) {
        headerIndex = i;
        bestScore = score;
      }
    }
    if (headerIndex < 0) {
      let firstFilled = -1;
      for (let i = 0; i < rows.length; i++) {
        const count = (rows[i] ?? []).filter((c) => text(c)).length;
        if (count >= 1 && firstFilled < 0) firstFilled = i;
        if (count >= 2) {
          headerIndex = i;
          break;
        }
      }
      if (headerIndex < 0) headerIndex = Math.max(firstFilled, 0);
    }
    const headerRow = rows[headerIndex] ?? [];
    const headers = headerRow.map(lower);
    debug.push(`“${sheetName}” [${headers.filter(Boolean).join(', ')}]`);

    // Skip address-style sheets: a tab NAMED as the address list, always; and
    // a tab with an address-ish name or header that has no social link at all.
    const hasSocial = rows.some((r) => (r ?? []).some((c) => SOCIAL.test(text(c))));
    const meta = `${lower(sheetName)} ${headers.join(' ')}`;
    const namedAddress = ADDRESS_SHEET_NAMES.some((k) => lower(sheetName).includes(k));
    if (namedAddress || (!hasSocial && ADDRESS_WORDS.some((k) => meta.includes(k)))) {
      skipped.push(sheetName);
      continue;
    }

    const cUser = pickCol(headers, COL_USERNAME);
    const cGroup = pickCol(headers, COL_GROUP);
    const cSub = pickCol(headers, COL_SUBGROUP);
    const cFollowers = pickCol(headers, COL_FOLLOWERS);
    // boost first, then cost among the REMAINING headers — "Boost Budget"
    // contains the cost word "budget" and must not become the cost column
    const cBoost = pickCol(headers, COL_BOOST);
    const cCost = headers.findIndex(
      (h, i) => i !== cBoost && Boolean(h) && COL_COST.some((k) => h.includes(k)),
    );
    // every KPI-ish column — sheets that split unit and number use two
    const kpiCols = headers.flatMap((h, i) => (h && COL_KPI.some((k) => h.includes(k)) ? [i] : []));
    // posting-label columns, among the headers nothing above has claimed
    const claimed = new Set([cUser, cGroup, cSub, cFollowers, cBoost, cCost, ...kpiCols]);
    const pickFree = (keys: string[]) =>
      headers.findIndex((h, i) => !claimed.has(i) && Boolean(h) && keys.some((k) => h.includes(k)));
    const cPostNo = pickFree(COL_POST_NO);
    const cPostBrand = pickFree(COL_POST_BRAND);

    // buyout columns: their links are clip files, never posts
    const labels = columnLabels(xlsx, sheet, rows, headerIndex);
    const buyoutCols = new Set(labels.flatMap((l, i) => (l && COL_BUYOUT.test(l) ? [i] : [])));
    // the columns that hold POST links. When the sheet names none (a bare list,
    // or columns named only by platform) every column counts, as it always did.
    const postCols = new Set(
      labels.flatMap((l, i) =>
        l && COL_POST_LINK.test(l) && !COL_PROFILE.test(l) && !buyoutCols.has(i) ? [i] : [],
      ),
    );

    // A "header" row that already contains links/@handles IS data.
    const headerIsData = headerRow.some((c) => looksUrl(cellText(c)) || /^@[\w.]+$/.test(text(c)));

    let section = ''; // last-seen section-header text, for single-sheet grouping

    for (let i = headerIsData ? headerIndex : headerIndex + 1; i < rows.length; i++) {
      const row = rows[i] ?? [];
      const filled = row.filter((c) => text(c));
      if (!filled.length) continue;

      // Every link in the row with the column it came from: cell text first,
      // in column order, then cell hyperlinks — the order the roster's primary
      // link has always been picked in.
      const found: { col: number; url: string }[] = [];
      row.forEach((c, ci) => {
        if (buyoutCols.has(ci)) return;
        for (const url of urlsIn(text(c))) found.push({ col: ci, url });
      });
      for (const h of hyper[i] ?? []) {
        if (buyoutCols.has(h.col)) continue;
        const url = normalizeUrl(h.url.trim());
        if (!NONWORK_URL.test(url)) found.push({ col: h.col, url });
      }
      const urls = [...new Set(found.map((f) => f.url))];

      // A short text-only row with no links is a section/category header.
      if (!urls.length && !multiSheet && cGroup < 0 && filled.length <= 2) {
        const label = filled.map(text).find((v) => v && !/^\d+$/.test(v) && !/^#/.test(v));
        if (label) section = label;
        continue;
      }

      const profileUrls = urls.filter(isProfileUrl);
      // every non-profile link in the row, wherever it sits — only ever used
      // to NAME the row and to tell a real row from a blank one
      const anyWorkUrls = urls.filter((u) => !isProfileUrl(u));
      // the row's POSTS: the non-profile links in the post-link column(s)
      const workUrls = postCols.size
        ? [...new Set(found.filter((f) => postCols.has(f.col)).map((f) => f.url))].filter(
            (u) => !isProfileUrl(u),
          )
        : anyWorkUrls;

      // Username, in descending order of reliability.
      const colRaw = cUser >= 0 ? text(row[cUser]) : '';
      // A picked column holding the row counter tells us nothing about the
      // account, so treat it as empty and let the links name the KOL instead.
      const colIsIndex = INDEX_LIKE.test(colRaw.replace(/^@/, ''));
      let colName = colIsIndex ? '' : colRaw.replace(/^@/, '');
      if (/https?:|\//.test(colName)) colName = handleFromUrl(colName);

      // Handle-like column text IS the username; free text is display-only.
      let username = /^[\w.]{2,}$/.test(colName) ? colName : '';

      // A row that names its account but whose links yield no handle (e.g. a
      // Facebook share short link) is kept under the written name rather than
      // silently dropped. Bounded so a sentence of free text can't become a
      // username.
      if (
        !username &&
        colName &&
        colName.length <= 40 &&
        colName.split(/\s+/).length <= 5 &&
        !HEADER_WORDS.has(colName.toLowerCase())
      ) {
        username = colName;
      }

      if (!username) {
        const at = filled.map(text).find((v) => /^@[\w.]+$/.test(v));
        if (at) username = at.slice(1);
      }
      if (!username && profileUrls.length) username = handleFromUrl(profileUrls[0] ?? '');
      if (!username && anyWorkUrls.length) {
        const preferred =
          anyWorkUrls.find((u) => platformOf(u) === 'tiktok') ?? anyWorkUrls[0] ?? '';
        username = handleFromUrl(preferred);
      }
      if (!username && !anyWorkUrls.length) continue; // nothing usable in this row

      // A header row leaking through: a header word with no post link.
      if (!anyWorkUrls.length && HEADER_WORDS.has(username.toLowerCase())) continue;

      const columnGroup = cGroup >= 0 ? text(row[cGroup]) : '';
      const group = columnGroup || (multiSheet ? text(sheetName) || 'KOL' : section || 'KOL');

      let followers = 0;
      if (cFollowers >= 0) {
        const parsed = Number.parseInt(text(row[cFollowers]).replace(/[^0-9]/g, ''), 10);
        if (!Number.isNaN(parsed)) followers = parsed;
      }

      // Commercial columns, when the sheet has them. KPI cells are joined into
      // one string first, so "หน่วย: Views" + "จำนวน: 100,000" in two columns
      // parses the same as "100,000 Views" in one.
      let cost = cCost >= 0 ? parseAmount(text(row[cCost])) : null;
      let boost = cBoost >= 0 ? parseAmount(text(row[cBoost])) : null;
      // A money cell holding a WORD instead of a number: "Quota" (client
      // spends a pre-bought posting quota) or "Package" (sold as a bundle).
      // Kept verbatim and shown where the amount would be (team, 2026-09-18).
      // Only when no amount parsed — "Package 245,000" stays a number. A
      // merged text cell was already copied down its rows, so a pack-wide
      // "Package" lands on every member without any splitting.
      const costNote = cost == null && cCost >= 0 ? moneyNote(text(row[cCost])) : null;
      const boostNote = boost == null && cBoost >= 0 ? moneyNote(text(row[cBoost])) : null;
      // A money cell merged down 2+ rows is a TOTAL shared by those rows —
      // park it in the pool and split after the loop, like the KPIs below.
      const costMergeId = cCost >= 0 ? mergeSpans[`${i}:${cCost}`] : undefined;
      const boostMergeId = cBoost >= 0 ? mergeSpans[`${i}:${cBoost}`] : undefined;
      let costKey: string | null = null;
      let boostKey: string | null = null;
      if (costMergeId && cost != null) {
        costKey = `${sheetName}|${costMergeId}`;
        sharedCost[costKey] ??= { amount: cost, kolIdx: [] };
        cost = null;
      }
      if (boostMergeId && boost != null) {
        boostKey = `${sheetName}|${boostMergeId}`;
        sharedBoost[boostKey] ??= { amount: boost, kolIdx: [] };
        boost = null;
      }
      // A KPI cell merged down 2+ rows is a TOTAL shared by those rows.
      const mergeId = kpiCols.map((i2) => mergeSpans[`${i}:${i2}`]).find(Boolean);
      const kpiText = kpiCols.length ? kpiCols.map((i2) => text(row[i2])).join(' ') : '';
      let kpis: KolKpi[] = [];
      let sharedKey: string | null = null;
      if (kpiText.trim()) {
        const parsedKpis = parseKpis(kpiText);
        if (mergeId) {
          sharedKey = `${sheetName}|${mergeId}`;
          if (parsedKpis.length && !shared[sharedKey]) {
            shared[sharedKey] = { kpis: parsedKpis, kolIdx: [] };
          }
        } else {
          kpis = parsedKpis;
        }
      }

      const postNo = cPostNo >= 0 ? text(row[cPostNo]).replace(/\s+/g, ' ').slice(0, 40) : '';
      const postBrand = cPostBrand >= 0 ? text(row[cPostBrand]).replace(/\s+/g, ' ') : '';

      kols.push({
        username: username.toLowerCase(),
        display: (colIsIndex ? '' : colRaw) || username,
        group,
        subgroup: cSub >= 0 ? text(row[cSub]) : '',
        // Profile links ride along AFTER work links: they cost nothing (the
        // refresh skips them for scraping) and they are the only way the
        // report can link a name to its channel. Work links first, so the
        // roster's primary link stays the post when both exist.
        links: dedupeLinks([...workUrls, ...profileUrls]),
        followers,
        cost_thb: cost,
        boost_thb: boost,
        cost_note: costNote ?? undefined,
        boost_note: boostNote ?? undefined,
        kpis,
        post_no: postNo || undefined,
        post_label: postNo
          ? [postNo, postBrand].filter(Boolean).join(' · ').slice(0, 80)
          : undefined,
      });
      const pool = sharedKey ? shared[sharedKey] : undefined;
      if (pool) pool.kolIdx.push(kols.length - 1);
      if (costKey) sharedCost[costKey]?.kolIdx.push(kols.length - 1);
      if (boostKey) sharedBoost[boostKey]?.kolIdx.push(kols.length - 1);
    }
  }

  // Split each shared KPI total evenly across the people who share it:
  // "7,000,000 imp." merged over 10 rows -> 700,000 imp. per person. Divided by
  // the people actually IMPORTED from those rows, so a dropped junk row cannot
  // silently inflate everyone else's share.
  for (const { kpis: totals, kolIdx } of Object.values(shared)) {
    if (!kolIdx.length) continue;
    const each = totals.map((k) => ({
      metric: k.metric,
      target: Math.max(1, Math.round(k.target / kolIdx.length)),
    }));
    for (const idx of kolIdx) {
      const k = kols[idx];
      if (k && !(k.kpis ?? []).length) k.kpis = each;
    }
  }

  // Same even split for merged money — by the people actually imported from
  // the merge's rows, mirroring the KPI rule above.
  const splitMoney = (
    pools: Record<string, { amount: number; kolIdx: number[] }>,
    field: 'cost_thb' | 'boost_thb',
  ) => {
    for (const { amount, kolIdx } of Object.values(pools)) {
      if (!kolIdx.length) continue;
      const each = Math.round((amount / kolIdx.length) * 100) / 100;
      for (const idx of kolIdx) {
        const k = kols[idx];
        if (k && k[field] == null) k[field] = each;
      }
    }
  };
  splitMoney(sharedCost, 'cost_thb');
  splitMoney(sharedBoost, 'boost_thb');

  return { kols, debug: debug.join('  ·  '), skipped };
}

/**
 * SheetJS is ~120 kB gzipped and only needed the moment someone actually
 * imports a file, so it is loaded on demand rather than bundled into the page.
 */
async function loadXlsx(): Promise<XlsxModule> {
  return import('xlsx');
}

/** Read + parse an uploaded Excel/CSV file. */
export async function parseSpreadsheetFile(file: File): Promise<ParsedWorkbook> {
  const xlsx = await loadXlsx();
  return parseWorkbook(xlsx, xlsx.read(await file.arrayBuffer(), { type: 'array' }));
}

/** Read + parse raw spreadsheet bytes from the sheet-fetch proxy. */
export async function parseSpreadsheetBytes(bytes: ArrayBuffer): Promise<ParsedWorkbook> {
  const xlsx = await loadXlsx();
  return parseWorkbook(xlsx, xlsx.read(bytes, { type: 'array' }));
}
