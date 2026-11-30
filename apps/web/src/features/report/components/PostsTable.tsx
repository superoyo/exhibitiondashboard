import { Fragment, useMemo, useState } from 'react';
import type { KolKpi, KolPosting, ReportRecordDerived } from '@kol/shared';

import { CachedImage } from '@/components/common/CachedImage';
import { PlatformIcon } from '@/components/common/PlatformBadge';
import { fmt, fmtFull } from '@/lib/format';
import type { CategoryColors } from '@/lib/colors';
import { cn } from '@/lib/utils';
import { erText } from '@/features/report/lib/metrics';
import { tierOf } from '@/features/report/lib/tier';

type SortKey = keyof Pick<
  ReportRecordDerived,
  | 'category'
  | 'username'
  | 'followers'
  | 'views'
  | 'likes'
  | 'comments'
  | 'shares'
  | 'saves'
  | 'er'
  | 'posted'
>;

/** `metric: true` = a performance number, hidden from the influencer view. */
const COLUMNS: Array<{ key: SortKey; label: string; align?: 'right'; metric?: true }> = [
  { key: 'category', label: 'หมวด' },
  { key: 'username', label: 'KOL' },
  { key: 'followers', label: 'Followers', align: 'right' },
  { key: 'views', label: 'Views', align: 'right', metric: true },
  { key: 'likes', label: '❤️ Likes', align: 'right', metric: true },
  { key: 'comments', label: '💬 Cmt', align: 'right', metric: true },
  { key: 'shares', label: '🔁 Share', align: 'right', metric: true },
  { key: 'saves', label: '🔖 Save', align: 'right', metric: true },
  { key: 'er', label: 'ER%', align: 'right', metric: true },
  { key: 'posted', label: 'โพสต์เมื่อ' },
];

/** Per-KOL commercial data, keyed by lowercase username. Logged-in views read
 *  it from the roster endpoint; /v/ client links read it token-addressed
 *  (team decision 2026-09-01: the client link shows the commercial picture).
 *  When absent (influencer list, campaign without planner data) the columns
 *  simply do not exist. */
export interface CommercialByUser {
  [username: string]: {
    cost_thb?: number | null;
    boost_thb?: number | null;
    /** "Quota"/"Package" — the word the sheet wrote where the amount goes. */
    cost_note?: string | null;
    boost_note?: string | null;
    kpis?: KolKpi[];
    /** An account listed on several sheet rows: each posting's own figures.
     *  The fields above are then the sum across them. */
    postings?: KolPosting[];
  };
}

/** A block of the table is one sold posting: the account, and which of its
 *  postings (1 of 1 for nearly everyone). */
const blockKey = (r: { username: string; slot?: number }) =>
  `${r.username.toLowerCase()}#${r.slot ?? 1}`;

/** A money cell: the amount, or the sheet's word ("Quota"/"Package") when no
 *  amount was sold — the team reads the word, not a blank. */
function MoneyCell({ amount, note }: { amount?: number | null; note?: string | null }) {
  if (amount != null) return <>{baht(amount)}</>;
  if (note)
    return (
      <span className="rounded bg-slate-100 px-1.5 py-0.5 text-[11px] font-semibold text-slate-600">
        {note}
      </span>
    );
  return null;
}

export const KPI_LABEL: Record<string, string> = {
  views: 'Views',
  impressions: 'Imp',
  interaction: 'Interaction',
  reach: 'Reach',
};

/**
 * The number a sold KPI is checked against, from public stats:
 * views→views, interaction→engagement. Impressions and Reach exist only in the
 * creator's own insights — null, and the UI says so instead of inventing one.
 */
export function kpiActual(
  metric: string | null | undefined,
  totals: { views: number; engagement: number } | undefined,
): number | null {
  if (!totals) return null;
  if (metric === 'views') return totals.views;
  if (metric === 'interaction') return totals.engagement;
  return null;
}

/** One KPI rendered as "เป้า unit · %" — shared row/group appearance. */
export function KpiLine({
  kpi,
  totals,
}: {
  kpi: KolKpi;
  totals: { views: number; engagement: number } | undefined;
}) {
  const unit = KPI_LABEL[kpi.metric] ?? kpi.metric ?? '';
  const actual = kpiActual(kpi.metric, totals);
  const pct = actual !== null && kpi.target > 0 ? Math.round((100 * actual) / kpi.target) : null;
  return (
    <span className="whitespace-nowrap">
      {fmt(kpi.target)} {unit}
      {pct !== null ? (
        <span className={cn('ml-1 font-semibold', pct >= 100 ? 'text-state-ok' : 'text-amber-600')}>
          {pct >= 100 ? '✅' : ''} {pct}%
        </span>
      ) : (
        <span className="ml-1 text-[10px] text-muted-foreground">(วัดจากหลังบ้าน)</span>
      )}
    </span>
  );
}

/** "12,500" → "12.5K"-style money, but exact — the team quotes these numbers. */
const baht = (n: number) => `฿${n.toLocaleString(undefined, { maximumFractionDigits: 2 })}`;

/** One KOL's stored Performance Analysis score, keyed by lowercase username —
 *  shown as a chip under the name so the team reads score and stats together
 *  instead of scrolling between the table and the panel (2026-09-04). */
export interface ScoreByUser {
  [username: string]: { score: number | null; boost: boolean; reason: string };
}

function scoreChipClass(score: number | null): string {
  if (typeof score !== 'number') return 'bg-slate-100 text-slate-600';
  if (score >= 8) return 'bg-emerald-100 text-emerald-900';
  if (score >= 5) return 'bg-amber-100 text-amber-900';
  return 'bg-orange-100 text-orange-900';
}

export function PostsTable({
  rows,
  colors,
  hideMetrics = false,
  commercial,
  hideMoney = false,
  scores,
}: {
  rows: ReportRecordDerived[];
  colors: CategoryColors;
  /**
   * Influencer view: drop views/likes/comments/shares/saves/ER. An influencer
   * seeing everyone else's numbers is a different (client) report.
   */
  hideMetrics?: boolean;
  /** Sold KPIs (and, on the logged-in team view, price and boost). */
  commercial?: CommercialByUser;
  /**
   * Client-facing views: no ค่าตัว / บูส columns, whatever the data holds.
   * Management decision 2026-11-30 — a client link is shown to other brands.
   * The KPI ที่ขาย column stays.
   */
  hideMoney?: boolean;
  /** Stored advisor scores — absent on the influencer list and before a run. */
  scores?: ScoreByUser;
}) {
  // Sorting by views is meaningless when the column is hidden.
  const [sortKey, setSortKey] = useState<SortKey>(hideMetrics ? 'category' : 'views');
  const [ascending, setAscending] = useState(false);

  const columns = hideMetrics ? COLUMNS.filter((c) => !c.metric) : COLUMNS;
  const showKpi = Boolean(commercial);
  const showMoney = showKpi && !hideMoney;

  // A KPI target is sold per POSTING, but rows are per platform — so
  // achievement compares the target against the SUM of that posting's rows,
  // shown once for the block. views→views, interaction→engagement; impressions
  // have no public counterpart and show the target with no achieved figure.
  const blockTotals = useMemo(() => {
    const t: Record<string, { views: number; engagement: number }> = {};
    if (!commercial) return t;
    for (const r of rows) {
      const k = (t[blockKey(r)] ??= { views: 0, engagement: 0 });
      k.views += r.views;
      k.engagement += r.engagement;
    }
    return t;
  }, [rows, commercial]);

  /** The money/KPI of the block a row opens: the posting's own figures when
   *  the account is shown as several postings, else the account's. */
  function commercialOf(row: ReportRecordDerived) {
    const person = commercial?.[row.username.toLowerCase()];
    if ((row.slot_count ?? 1) <= 1) return person;
    return person?.postings?.find((p) => p.slot === row.slot) ?? person;
  }

  function kpiCell(row: ReportRecordDerived) {
    const kpis = commercialOf(row)?.kpis ?? [];
    if (!kpis.length) return <span className="text-muted-foreground">—</span>;
    const totals = blockTotals[blockKey(row)];
    // One line per sold KPI — a KOL can carry Views AND Engagement at once.
    return (
      <span className="inline-flex flex-col gap-0.5">
        {kpis.map((k) => (
          <KpiLine key={k.metric + k.target} kpi={k} totals={totals} />
        ))}
      </span>
    );
  }

  // One KOL = one visual block (team feedback, Shokubutsu 2026-09-01): a KOL
  // posting on several platforms used to scatter across the table — the TikTok
  // row ranked high while the same person's Facebook/YouTube rows sank to the
  // zero-views bottom, and the money/KPI columns repeated on each row as if
  // billed per platform. Rows are grouped by person; name, หมวด, ค่าตัว, บูส
  // and KPI render once per group, stats stay one line per platform.
  //
  // A page the sheet NUMBERS as several postings ("โพสต์ที่ 7", "โพสต์ที่ 8")
  // and that has posted two or more of them is one block per posting (team,
  // Lion Beauty 2026-11-19). Only then: the server marks those rows with a
  // slot, and everyone else is slot 1 of 1 — one block per person, as above.
  // The blocks carry no "posting N" label: the team asked for the stats to be
  // split and nothing else.
  const groups = useMemo(() => {
    const order: string[] = [];
    const by = new Map<string, ReportRecordDerived[]>();
    for (const r of rows) {
      const k = blockKey(r);
      const list = by.get(k);
      if (list) list.push(r);
      else {
        by.set(k, [r]);
        order.push(k);
      }
    }
    // Within a group: best-performing platform first, zero rows last.
    return order.map((k) => {
      const members = [...(by.get(k) ?? [])].sort(
        (a, b) => b.views - a.views || a.platform_label.localeCompare(b.platform_label),
      );
      return { key: k, rows: members };
    });
  }, [rows]);

  // Sorting orders GROUPS: additive metrics by the person's sum across
  // platforms, followers/ER by their best platform, date by the latest post —
  // so a multi-platform KOL holds one position instead of three.
  const sortedGroups = useMemo(() => {
    const value = (g: { rows: ReportRecordDerived[] }): string | number => {
      const first = g.rows[0];
      if (!first) return '';
      if (sortKey === 'category' || sortKey === 'username') return first[sortKey];
      if (sortKey === 'posted') return g.rows.reduce((m, r) => (r.posted > m ? r.posted : m), '');
      if (sortKey === 'followers' || sortKey === 'er')
        return Math.max(...g.rows.map((r) => Number(r[sortKey]) || 0));
      return g.rows.reduce((s, r) => s + (Number(r[sortKey]) || 0), 0);
    };
    return [...groups].sort((a, b) => {
      const x = value(a);
      const y = value(b);
      if (typeof x === 'string' || typeof y === 'string') {
        // localeCompare so Thai category/KOL names order correctly.
        return ascending ? String(x).localeCompare(String(y)) : String(y).localeCompare(String(x));
      }
      return ascending ? Number(x) - Number(y) : Number(y) - Number(x);
    });
  }, [groups, sortKey, ascending]);

  function toggleSort(key: SortKey) {
    if (key === sortKey) setAscending((a) => !a);
    else {
      setSortKey(key);
      setAscending(false);
    }
  }

  return (
    <div className="overflow-x-auto">
      <table className="w-full text-sm">
        <thead>
          <tr className="border-b border-border text-left text-muted-foreground">
            {/* Commercial columns leftmost, per the team's layout. Not sortable
                — they come from the roster, not the record the sorter reads. */}
            {showMoney && (
              <>
                <th className="whitespace-nowrap py-2 pr-3 text-right font-normal">ค่าตัว</th>
                <th className="whitespace-nowrap py-2 pr-3 text-right font-normal">บูส</th>
              </>
            )}
            {columns.map((col) => (
              <Fragment key={col.key}>
                {/* Platform icons live in their own slim column so every row's
                    icon lines up vertically — parked next to the name they
                    drifted with the name's length (team, 2026-09-07). */}
                {col.key === 'followers' && (
                  <th aria-label="ช่องทาง / ลิงก์โพสต์" className="py-2 pr-2 font-normal" />
                )}
                <th
                  onClick={() => toggleSort(col.key)}
                  aria-sort={
                    sortKey === col.key ? (ascending ? 'ascending' : 'descending') : 'none'
                  }
                  className={cn(
                    'cursor-pointer select-none whitespace-nowrap py-2 pr-3 font-normal',
                    col.align === 'right' && 'text-right',
                  )}
                >
                  {col.label}
                  {sortKey === col.key && (ascending ? ' ▲' : ' ▼')}
                </th>
              </Fragment>
            ))}
            {showKpi && <th className="whitespace-nowrap py-2 pr-3 font-normal">KPI ที่ขาย</th>}
          </tr>
        </thead>
        <tbody>
          {sortedGroups.length === 0 && (
            <tr>
              <td
                colSpan={columns.length + 1 + (showMoney ? 2 : 0) + (showKpi ? 1 : 0)}
                className="py-3 text-muted-foreground"
              >
                — ไม่มี (ทุกคนมี link แล้ว) —
              </td>
            </tr>
          )}
          {sortedGroups.map((g) =>
            g.rows.map((row, i) => {
              const span = g.rows.length;
              const first = i === 0;
              const last = i === span - 1;
              // The one-per-person cells read from the whole group: the top
              // platform's avatar, the first profile link the planner supplied.
              const avatar = g.rows.find((r) => r.avatar)?.avatar ?? '';
              const profileUrl = g.rows.find((r) => r.profile_url)?.profile_url ?? '';
              return (
                <tr
                  key={`${blockKey(row)}-${row.platform}-${row.url}`}
                  className={cn(
                    'hover:bg-black/5',
                    // Lighter line between a person's own platforms, full line
                    // between people — the block reads as one KOL.
                    last ? 'border-b border-border' : 'border-b border-border/40',
                  )}
                >
                  {showMoney &&
                    first &&
                    (() => {
                      const c = commercialOf(row);
                      return (
                        <>
                          <td
                            rowSpan={span}
                            className="whitespace-nowrap py-2 pr-3 text-right tabular-nums"
                          >
                            <MoneyCell amount={c?.cost_thb} note={c?.cost_note} />
                          </td>
                          <td
                            rowSpan={span}
                            className="whitespace-nowrap py-2 pr-3 text-right tabular-nums"
                          >
                            <MoneyCell amount={c?.boost_thb} note={c?.boost_note} />
                          </td>
                        </>
                      );
                    })()}
                  {first && (
                    <td rowSpan={span} className="py-2 pr-3">
                      <span className="chip" style={{ background: colors.colorOf(row.category) }}>
                        {row.category}
                      </span>
                    </td>
                  )}
                  {first && (
                    <td rowSpan={span} className="pr-3 font-medium">
                      <span className="inline-flex items-center gap-2">
                        {/* Advisor score LEADS the cell, before the avatar
                            (team, 2026-09-07 — stacked under the name it
                            looked messy). A fixed-width slot even when this
                            KOL has no score yet, so avatars stay aligned. */}
                        {scores
                          ? (() => {
                              const s = scores[row.username.toLowerCase()];
                              if (!s)
                                return <span aria-hidden="true" className="min-w-11 flex-none" />;
                              return (
                                <span
                                  title={s.reason}
                                  className={`inline-flex min-w-11 flex-none items-center justify-center gap-0.5 rounded px-1 py-0.5 text-[11px] font-bold tabular-nums ${scoreChipClass(s.score)}`}
                                >
                                  {typeof s.score === 'number' ? `${s.score}/10` : 'รอ'}
                                  {s.boost ? '🚀' : ''}
                                </span>
                              );
                            })()
                          : null}
                        <CachedImage
                          src={avatar}
                          className="size-10 flex-none rounded-full bg-slate-200 object-cover"
                        />
                        {(() => {
                          // The sheet's own name column leads; the derived
                          // @handle drops to a small second line when it says
                          // something different (team, 2026-11-13). Rows whose
                          // display IS the handle look exactly as before.
                          const display = (row.nickname ?? '').trim();
                          const primary = display || `@${row.username}`;
                          const showHandle =
                            Boolean(display) &&
                            display.replace(/^@/, '').toLowerCase() !== row.username.toLowerCase();
                          return (
                            <span className="inline-flex min-w-0 flex-col">
                              {profileUrl ? (
                                // The channel page, straight from the planner's
                                // file. Rows without one aren't links — no
                                // guessed URLs.
                                <a
                                  href={profileUrl}
                                  target="_blank"
                                  rel="noopener noreferrer"
                                  className="hover:underline"
                                >
                                  {primary} ↗
                                </a>
                              ) : (
                                <span>{primary}</span>
                              )}
                              {showHandle ? (
                                <span className="text-[11px] font-normal text-muted-foreground">
                                  @{row.username}
                                </span>
                              ) : null}
                            </span>
                          );
                        })()}
                      </span>
                    </td>
                  )}
                  {/* Every stat line's platform icon in its own slim column,
                      so the icons align vertically no matter the name length
                      or row grouping (team, 2026-09-07). The icon IS the post
                      link when one exists — the ลิงก์ column was cut for it. */}
                  <td className="py-1.5 pr-2">
                    <PlatformIcon
                      platform={row.platform}
                      label={row.platform_label}
                      href={row.url || undefined}
                    />
                  </td>
                  {/* Tier under the count it derives from — no extra column. Absent
                      (not "KOC") when followers are unknown; see tierOf(). */}
                  <td className="whitespace-nowrap pr-3 text-right">
                    {fmt(row.followers)}
                    {(() => {
                      const tier = tierOf(row.followers);
                      return tier ? (
                        <span
                          className={`ml-1.5 rounded px-1.5 py-0.5 text-[10px] font-semibold ${tier.chip}`}
                        >
                          {tier.label}
                        </span>
                      ) : null;
                    })()}
                  </td>
                  {!hideMetrics && (
                    <>
                      <td className="pr-3 text-right font-semibold">{fmtFull(row.views)}</td>
                      <td className="pr-3 text-right">
                        {row.likesHidden ? (
                          <span
                            className="text-xs text-muted-foreground"
                            title="Instagram ซ่อนยอดไลก์ของโพสต์นี้ (ครีเอเตอร์เปิด hide like count)"
                          >
                            Hide
                          </span>
                        ) : (
                          fmtFull(row.likes)
                        )}
                      </td>
                      <td className="pr-3 text-right">{fmtFull(row.comments)}</td>
                      <td className="pr-3 text-right">{fmtFull(row.shares)}</td>
                      <td className="pr-3 text-right">{fmtFull(row.saves)}</td>
                      <td className="pr-3 text-right">{erText(row)}</td>
                    </>
                  )}
                  <td className="pr-3 text-muted-foreground">{row.posted || ''}</td>
                  {showKpi && first && (
                    <td rowSpan={span} className="pr-3 text-xs">
                      {kpiCell(row)}
                    </td>
                  )}
                </tr>
              );
            }),
          )}
        </tbody>
      </table>
    </div>
  );
}
