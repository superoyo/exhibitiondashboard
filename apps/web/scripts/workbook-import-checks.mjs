/**
 * Behaviour checks for the two import changes pulled in from main:
 *   4ac3f7a  skip sheets hidden inside the Excel file
 *   5be7ab0  never silently drop a row that names its account
 *
 * Kept in the repo (an earlier version of these checks lived in a temp dir and
 * was lost between sessions). Build the parser first:
 *
 *   node_modules/.bin/esbuild src/features/roster/lib/workbook.ts \
 *     --bundle --format=esm --external:xlsx --outfile=/tmp/workbook.mjs
 *   node scripts/workbook-import-checks.mjs /tmp/workbook.mjs
 */
import { strict as assert } from 'node:assert';
import * as XLSX from 'xlsx';

const bundle = process.argv[2];
if (!bundle) throw new Error('usage: node workbook-import-checks.mjs <bundled-workbook.mjs>');
const { parseWorkbook } = await import(bundle);

const parse = (wb) => parseWorkbook(XLSX, wb);

// ---- 4ac3f7a: a hidden sheet must not be imported -------------------------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['livekol', 'https://www.tiktok.com/@livekol/video/7300000000000000001'],
    ]),
    'Live',
  );
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['oldkol', 'https://www.tiktok.com/@oldkol/video/7300000000000000002'],
    ]),
    'OldCampaign',
  );
  // Mark the second sheet hidden, the way a copied-from workbook would be.
  wb.Workbook = { Sheets: [{ name: 'Live' }, { name: 'OldCampaign', Hidden: 1 }] };

  const names = parse(wb).kols.map((k) => k.username);
  assert.deepEqual(names, ['livekol'], `hidden sheet leaked: ${JSON.stringify(names)}`);
  console.log('✅ hidden sheet skipped');
}

// ---- ...but if EVERY sheet is hidden, fall back to importing them ---------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['onlykol', 'https://www.tiktok.com/@onlykol/video/7300000000000000003'],
    ]),
    'Only',
  );
  wb.Workbook = { Sheets: [{ name: 'Only', Hidden: 1 }] };

  assert.deepEqual(parse(wb).kols.map((k) => k.username), ['onlykol']);
  console.log('✅ all-hidden falls back to importing');
}

// ---- 5be7ab0: a named row whose links yield no handle is KEPT -------------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['เพจ', 'ลิงก์'],
      // FB share short link: no handle derivable, but the row names its account
      ['MyFanPage', 'https://www.facebook.com/share/p/AbCdEf/'],
      // free text too long / too many words -> must NOT become a username
      ['this is a long sentence of free text that is not an account', 'https://www.facebook.com/share/p/ZzZz/'],
      // handle-like text is used as-is
      ['clean.handle', 'https://www.facebook.com/share/p/QqQq/'],
    ]),
    'Sheet1',
  );

  const names = parse(wb).kols.map((k) => k.username);
  assert.ok(names.includes('myfanpage'), `named row dropped: ${JSON.stringify(names)}`);
  assert.ok(names.includes('clean.handle'), `handle-like row missing: ${JSON.stringify(names)}`);
  assert.ok(
    !names.some((n) => n.includes('sentence')),
    `free text became a username: ${JSON.stringify(names)}`,
  );
  console.log('✅ named row kept; long free text rejected');
}

// ---- the new 'เพจ' / 'fanpage' / 'acc' column keys are recognised ---------
{
  for (const header of ['เพจ', 'fanpage', 'acc'] ) {
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(
      wb,
      XLSX.utils.aoa_to_sheet([
        [header, 'ลิงก์'],
        ['namedacct', 'https://www.tiktok.com/@other/video/7300000000000000004'],
      ]),
      'Sheet1',
    );
    const kols = parse(wb).kols;
    assert.equal(kols[0].username, 'namedacct', `column '${header}' not used as username source`);
  }
  console.log("✅ 'เพจ' / 'fanpage' / 'acc' recognised as account columns");
}

// ---- a row counter must never become the username -------------------------
// Zilk Ultra Soft (P2026-096) imported as @1..@5: a merged title row was read as
// the header, so every column key matched column A — the row counter.
{
  const posts = [
    'https://www.tiktok.com/@mypaintingg/video/7677717482460290104',
    'https://www.tiktok.com/@somm.ooo/video/7673398770523907334',
    'https://www.tiktok.com/@ying_pacharaporn/video/7672660851201716073',
  ];
  const expected = ['mypaintingg', 'somm.ooo', 'ying_pacharaporn'];

  const sheets = {
    'merged title row above the real header': [
      ['รายชื่อ KOL Zilk Ultra Soft', '', ''],
      ['ลำดับ', 'ชื่อ', 'ลิงก์โพสต์'],
      ...posts.map((u, i) => [i + 1, '', u]),
    ],
    'counter column named like an account column': [
      ['KOL No.', 'ลิงก์โพสต์'],
      ...posts.map((u, i) => [i + 1, u]),
    ],
    'counter styled 1. / #2 / 3)': [
      ['ลำดับ KOL', 'ลิงก์โพสต์'],
      ['1.', posts[0]],
      ['#2', posts[1]],
      ['3)', posts[2]],
    ],
  };

  for (const [what, aoa] of Object.entries(sheets)) {
    const wb = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(wb, XLSX.utils.aoa_to_sheet(aoa), 'Sheet1');
    const kols = parse(wb).kols;
    assert.deepEqual(
      kols.map((k) => k.username),
      expected,
      `${what}: usernames not taken from the post links`,
    );
    assert.ok(
      !kols.some((k) => /^\d+$/.test(k.display)),
      `${what}: a row number became the display name`,
    );
  }
  console.log('✅ row counters never become usernames');
}

// ---- a genuinely numeric account (FB numeric page) still survives ----------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['100063588291234', 'https://www.facebook.com/share/p/AbCdEf/'],
    ]),
    'Sheet1',
  );
  assert.deepEqual(parse(wb).kols.map((k) => k.username), ['100063588291234']);
  console.log('✅ numeric Facebook page id still accepted');
}

// ---- a profile link names the KOL even when the row has post links ---------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['ลำดับ', 'ลิงก์บัญชี', 'ลิงก์โพสต์'],
      [
        1,
        'https://www.tiktok.com/@realhandle',
        'https://www.tiktok.com/@shared.repost/video/7300000000000000009',
      ],
    ]),
    'Sheet1',
  );
  const kols = parse(wb).kols;
  assert.equal(kols[0].username, 'realhandle', 'profile link should win over the post link');
  // ...and the profile link is KEPT (after the work link), so the report can
  // link the name to the channel. It costs nothing — refresh never scrapes it.
  assert.equal(kols[0].links.length, 2, 'both links kept');
  assert.ok(
    kols[0].links[0].url.includes('/video/'),
    'work link stays first (it remains the primary)',
  );
  assert.ok(
    kols[0].links.some((l) => l.url === 'https://www.tiktok.com/@realhandle'),
    'profile link kept for the clickable name');
  console.log('✅ account link preferred over post link for the username (and kept)');
}

// ---- planner commercial columns: cost / boost / KPI ------------------------
{
  // one-column KPI: unit word and number share a cell
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์', 'ค่าตัว', 'Boost Budget', 'KPI'],
      ['kolview', 'https://www.tiktok.com/@kolview/video/7300000000000000021', '฿12,500.50', '3,000', '100K Views'],
      ['kolimp', 'https://www.tiktok.com/@kolimp/video/7300000000000000022', '45,000', '', 'Imp 500,000'],
      ['kolint', 'https://www.tiktok.com/@kolint/video/7300000000000000023', '', '1.5k', 'Interaction: 5,000'],
      ['kolnone', 'https://www.tiktok.com/@kolnone/video/7300000000000000024', '', '', ''],
    ]),
    'Sheet1',
  );
  const got = Object.fromEntries(parse(wb).kols.map((k) => [k.username, k]));
  assert.equal(got.kolview.cost_thb, 12500.5, 'baht sign + comma + decimals');
  assert.equal(got.kolview.boost_thb, 3000, '"Boost Budget" is boost, not cost');
  assert.deepEqual(
    got.kolview.kpis,
    [{ metric: 'views', target: 100000 }],
    `100K Views: ${JSON.stringify(got.kolview.kpis)}`,
  );
  assert.deepEqual(got.kolimp.kpis, [{ metric: 'impressions', target: 500000 }]);
  assert.equal(got.kolint.boost_thb, 1500, '1.5k boost');
  assert.deepEqual(got.kolint.kpis, [{ metric: 'interaction', target: 5000 }]);
  assert.equal(got.kolnone.cost_thb, null, 'empty cells stay null');
  assert.deepEqual(got.kolnone.kpis, [], 'no KPI stays empty');
  console.log('✅ cost / boost / one-column KPI parsed');
}

{
  // two-column KPI: unit in one column, number in the next
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์', 'KPI หน่วยวัด', 'KPI จำนวน'],
      ['splitkol', 'https://www.tiktok.com/@splitkol/video/7300000000000000025', 'Views', '250,000'],
    ]),
    'Sheet1',
  );
  const k = parse(wb).kols[0];
  assert.deepEqual(
    k.kpis,
    [{ metric: 'views', target: 250000 }],
    `split KPI columns: ${JSON.stringify(k.kpis)}`,
  );
  console.log('✅ two-column KPI (หน่วย + จำนวน) parsed');
}

// ---- multi-KPI cells and the Reach unit -------------------------------------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์', 'KPI'],
      // one KOL sold on TWO KPIs in one cell
      ['dualkol', 'https://www.tiktok.com/@dualkol/video/7300000000000000031', '100,000 Views + 5,000 Engagement'],
      // Facebook page sold on Reach — the unit the first version did not know
      ['reachkol', 'https://www.facebook.com/reachkol/posts/123', 'Reach 500,000'],
      // slash-separated pair with thousands commas intact
      ['slashkol', 'https://www.tiktok.com/@slashkol/video/7300000000000000032', 'View 250,000 / Imp 1,000,000'],
    ]),
    'Sheet1',
  );
  const got = Object.fromEntries(parse(wb).kols.map((k) => [k.username, k]));
  assert.deepEqual(
    got.dualkol.kpis,
    [
      { metric: 'views', target: 100000 },
      { metric: 'interaction', target: 5000 },
    ],
    `dual KPI: ${JSON.stringify(got.dualkol.kpis)}`,
  );
  assert.deepEqual(
    got.reachkol.kpis,
    [{ metric: 'reach', target: 500000 }],
    `reach: ${JSON.stringify(got.reachkol.kpis)}`,
  );
  assert.deepEqual(
    got.slashkol.kpis,
    [
      { metric: 'views', target: 250000 },
      { metric: 'impressions', target: 1000000 },
    ],
    `slash pair keeps its thousands commas: ${JSON.stringify(got.slashkol.kpis)}`,
  );
  console.log('✅ multi-KPI cells and Reach parsed');
}

{
  // a sheet WITHOUT commercial columns must not invent values
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['plainkol', 'https://www.tiktok.com/@plainkol/video/7300000000000000026'],
    ]),
    'Sheet1',
  );
  const k = parse(wb).kols[0];
  assert.equal(k.cost_thb, null);
  assert.equal(k.boost_thb, null);
  assert.deepEqual(k.kpis, []);
  console.log('✅ sheets without planner columns stay clean');
}

// ---- merged cells: how planner sheets actually carry group data -------------
// Excel keeps a merged range's value in the top-left cell only. Pao Win Wash
// showed the failure: the Micro package's "7M Imp" KPI merged across the group
// landed on the first member as a PERSONAL target; merged boost cells lost
// their value for every row but the first.
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['username', 'ลิงก์', 'ค่าตัว', 'Boost', 'KPI'],
    // Macro: own KPI per row, boost merged across the two rows (rows 1-2)
    ['macro1', 'https://www.tiktok.com/@macro1/video/7300000000000000041', '55,500', '20,000', '800K Reach'],
    ['macro2', 'https://www.tiktok.com/@macro2/video/7300000000000000042', '47,100', '', '800K Reach'],
    // Micro package: cost AND KPI merged across the whole group (rows 3-5) —
    // the Pao Win Wash shape: one pack budget, one pack target.
    ['micro1', 'https://www.tiktok.com/@micro1/video/7300000000000000043', '245,000', '', '7M Imp'],
    ['micro2', 'https://www.tiktok.com/@micro2/video/7300000000000000044', '', '', ''],
    ['micro3', 'https://www.tiktok.com/@micro3/video/7300000000000000045', '', '', ''],
  ]);
  ws['!merges'] = [
    { s: { r: 1, c: 3 }, e: { r: 2, c: 3 } }, // boost D2:D3 (vertical)
    { s: { r: 3, c: 2 }, e: { r: 5, c: 2 } }, // cost C4:C6 (vertical, whole pack)
    { s: { r: 3, c: 4 }, e: { r: 5, c: 4 } }, // KPI E4:E6 (vertical, whole group)
  ];
  // groups via section headers are absent here — single sheet, no group column,
  // so everyone lands in 'KOL'; the merged KPI becomes THAT group's total.
  XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');

  const parsed = parse(wb);
  const got = Object.fromEntries(parsed.kols.map((k) => [k.username, k]));
  // Merged money is the range's TOTAL, split evenly — ฿245,000 over a
  // 10-person pack is not ฿245,000 per head (Pao Win Wash, 2026-09-02).
  assert.equal(got.macro1.boost_thb, 10000, 'merged boost splits: 20,000 over 2 = 10,000');
  assert.equal(got.macro2.boost_thb, 10000, 'merged boost splits on every row');
  assert.equal(got.macro1.cost_thb, 55500, 'per-row cost stays personal');
  for (const u of ['micro1', 'micro2', 'micro3']) {
    assert.equal(
      got[u].cost_thb,
      81666.67,
      `${u} gets the pack cost divided: ${got[u].cost_thb}`,
    );
  }
  assert.deepEqual(
    got.macro1.kpis,
    [{ metric: 'reach', target: 800000 }],
    'per-row KPI stays personal and undivided',
  );
  // Team decision: a KPI merged across N rows is a shared total, split evenly —
  // 7,000,000 imp over 3 people = 2,333,333 each.
  for (const u of ['micro1', 'micro2', 'micro3']) {
    assert.deepEqual(
      got[u].kpis,
      [{ metric: 'impressions', target: 2333333 }],
      `${u} gets the divided share: ${JSON.stringify(got[u].kpis)}`,
    );
  }
  console.log('✅ vertical merges spread; shared KPI and shared money split per person');
}

// ---- "Quota"/"Package" money cells (Pao Win Wash, 2026-09-18) ---------------
// The sheet writes a WORD where a money figure would be: "Quota" = the client
// spends a pre-bought posting quota; "Package" = sold as a bundle. The word
// must import as a note (shown verbatim), never as a silent blank — and a
// merged "Package" cell must land on every member of the pack.
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['username', 'ลิงก์', 'ค่าตัว', 'Boost', 'KPI'],
    ['quotakol', 'https://www.tiktok.com/@quotakol/video/7300000000000000051', 'Quota', '20,000', '800K Reach'],
    ['packkol1', 'https://www.tiktok.com/@packkol1/video/7300000000000000052', 'Package', '245,000', '7M Imp'],
    ['packkol2', 'https://www.tiktok.com/@packkol2/video/7300000000000000053', '', '', ''],
  ]);
  ws['!merges'] = [
    { s: { r: 2, c: 2 }, e: { r: 3, c: 2 } }, // cost C3:C4 = "Package" (text)
    { s: { r: 2, c: 3 }, e: { r: 3, c: 3 } }, // boost D3:D4 = 245,000 (number)
  ];
  XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');

  const parsed = parse(wb);
  const got = Object.fromEntries(parsed.kols.map((k) => [k.username, k]));
  assert.equal(got.quotakol.cost_thb, null, 'Quota cell carries no amount');
  assert.equal(got.quotakol.cost_note, 'Quota', 'Quota kept as the note');
  assert.equal(got.quotakol.boost_thb, 20000, 'a number beside a Quota stays a number');
  for (const u of ['packkol1', 'packkol2']) {
    assert.equal(got[u].cost_note, 'Package', `${u} carries the merged Package note`);
    assert.equal(got[u].cost_thb, null, `${u} gets no invented pack price`);
    assert.equal(got[u].boost_thb, 122500, `${u} still splits the merged numeric boost`);
  }
  console.log('✅ Quota/Package money cells import as notes, merges included');
}

// ---- a REAL merged title row must still not become the header ---------------
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['รายชื่อ KOL Pao Win Wash', '', ''],
    ['ลำดับ', 'ชื่อ', 'ลิงก์โพสต์'],
    [1, '', 'https://www.tiktok.com/@merged.title/video/7300000000000000046'],
  ]);
  ws['!merges'] = [{ s: { r: 0, c: 0 }, e: { r: 0, c: 2 } }]; // horizontal title merge
  XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');
  const kols = parse(wb).kols;
  assert.deepEqual(
    kols.map((k) => k.username),
    ['merged.title'],
    `horizontal merge leaked into the header: ${JSON.stringify(kols.map((k) => k.username))}`,
  );
  console.log('✅ horizontal title merges stay inert');
}

// ---- the Proof-sheet shape: decorative 2-cell row above the real header -----
// The real Pao Win Wash "Micro Package (Proof)" sheet opens with
// " Tiktok Micro Influencer..." + "เลือก 10 Account" — two filled cells. Header
// detection by cell COUNT took that as the header and lost every column.
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    [' Tiktok Micro Influencer จำนวน 10 คน', '', '', 'เลือก 10 Account ', ''],
    ['No', 'name', 'Link', 'sow', 'Boost Budget', 'Kpi', 'Period '],
    ['1', '', 'https://www.tiktok.com/@proof1', 'SOW : Tiktok Content', '24500', '7,000,000 imp.', 'W1-W3 Oct'],
    ['2', '', 'https://www.tiktok.com/@proof2', 'SOW : Tiktok Content', '24500', '', 'W1-W3 Oct'],
  ]);
  ws['!merges'] = [
    { s: { r: 0, c: 0 }, e: { r: 0, c: 2 } }, // decorative banner (horizontal)
    { s: { r: 2, c: 5 }, e: { r: 3, c: 5 } }, // Kpi merged down the group
  ];
  XLSX.utils.book_append_sheet(wb, ws, 'Micro Package (Proof) ');
  const got = Object.fromEntries(parse(wb).kols.map((k) => [k.username, k]));
  assert.deepEqual(Object.keys(got).sort(), ['proof1', 'proof2'], 'both rows imported');
  assert.equal(got.proof1.boost_thb, 24500, 'Boost Budget column found despite the banner row');
  assert.equal(got.proof2.boost_thb, 24500, 'boost on every row');
  for (const u of ['proof1', 'proof2']) {
    assert.deepEqual(
      got[u].kpis,
      [{ metric: 'impressions', target: 3500000 }],
      `${u}: shared 7M split by 2 = 3.5M each`,
    );
  }
  console.log('✅ Proof-sheet banner row no longer eats the header');
}

// ---- 2026-11-19: one page, several sold postings --------------------------
// Lion Beauty promotion pages: the same page sits on several rows, one per
// bought post, and the Quota column numbers them. Every row must come out as
// its own entry carrying that number — it is the ONLY thing that lets the
// server treat same-account rows as separate postings.
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['Lot', 'Page', 'Link', 'Quota', 'Brand', 'Post', 'ค่าบูส'],
    ['Lot 1', 'Pun Pro', 'https://www.facebook.com/punpromotion', 'โพสต์ที่ 7', 'Falles', 'https://www.facebook.com/788494752840719/posts/1721833052840213', 10000],
    ['', 'Sale Here', 'https://www.facebook.com/salehere', 'โพสต์ที่ 6', 'Falles', 'https://www.facebook.com/salehere/posts/100200300', 10000],
    ['Lot 2', 'Pun Pro', 'https://www.facebook.com/punpromotion', 'โพสต์ที่ 8', "Q'Lean", 'https://www.facebook.com/788494752840719/posts/1742038520819666', 10000],
    ['Lot 3', 'Pun Pro', 'https://www.facebook.com/punpromotion', 'โพสต์ที่ 9', 'Falles Herbal\nShampoo', '', ''],
  ]);
  XLSX.utils.book_append_sheet(wb, ws, 'Sheet1');
  const kols = parse(wb).kols;
  assert.deepEqual(
    kols.map((k) => [k.username, k.post_no]),
    [
      ['punpromotion', 'โพสต์ที่ 7'],
      ['salehere', 'โพสต์ที่ 6'],
      ['punpromotion', 'โพสต์ที่ 8'],
      ['punpromotion', 'โพสต์ที่ 9'],
    ],
    'one entry per row, numbered from the Quota column',
  );
  assert.deepEqual(
    kols.map((k) => k.boost_thb),
    [10000, 10000, 10000, null],
    'each posting keeps its own boost budget',
  );
  console.log('✅ repeat rows of one page keep their posting label');
}
{
  // A sheet with no such columns must not invent a label.
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ลิงก์'],
      ['plainkol', 'https://www.tiktok.com/@plainkol/video/7300000000000000009'],
    ]),
    'Plain',
  );
  assert.equal(parse(wb).kols[0].post_no, undefined, 'no number column, no posting number');
  console.log('✅ sheets without a posting-number column carry none');
}
{
  // A Brand/Product column alone must never number the rows: plenty of sheets
  // list a KOL on two rows with a brand beside each, and those are ONE job.
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'Brand', 'ค่าตัว', 'ลิงก์'],
      ['twice', 'Kewpie', 45000, ''],
      ['twice', 'Kewpie', '', 'https://www.tiktok.com/@twice/video/7300000000000000010'],
    ]),
    'Plan',
  );
  const kols = parse(wb).kols;
  assert.deepEqual(
    kols.map((k) => [k.username, k.post_no, k.post_label]),
    [
      ['twice', undefined, undefined],
      ['twice', undefined, undefined],
    ],
    'a brand column is not a posting number',
  );
  console.log('✅ a brand column alone never marks separate postings');
}

// ---- 2026-11-19: the address tab is the team's notes, links and all ---------
// Kewpie: the "Address" tab holds delivery details plus reference clips for
// the KOL (other creators' TikToks). It has social links, so the old rule —
// skip an address tab only when it has NO social link — imported those clips
// as the KOL's posts.
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['Influencer', 'Group', 'Link', 'ค่าตัว'],
      ['pimsook.s', 'Review', 'https://www.tiktok.com/@pimsook.s', 116000],
    ]),
    'TimelinePost Link',
  );
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['Influencer', 'สูตร', 'ที่อยู่', 'Menu', 'ส่งของ'],
      ['pimsook.s', 'Review', '99/9 กรุงเทพฯ', 'เมนูตัวอย่าง https://www.tiktok.com/@myhealthydish/video/7325259491908308255', true],
    ]),
    'Address',
  );
  const out = parse(wb);
  assert.deepEqual(out.skipped, ['Address'], 'the address tab is skipped and reported');
  assert.deepEqual(
    out.kols.map((k) => [k.username, k.group, k.links.map((l) => l.url)]),
    [['pimsook.s', 'Review', ['https://www.tiktok.com/@pimsook.s']]],
    'only the work sheet is imported — no reference clip',
  );
  console.log('✅ a tab named Address is skipped even when it holds social links');
}
{
  // An address COLUMN on the work sheet must not make the work sheet vanish.
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'ที่อยู่', 'ลิงก์'],
      ['shipkol', '1/1 เชียงใหม่', 'https://www.tiktok.com/@shipkol/video/7300000000000000011'],
    ]),
    'KOL List',
  );
  const out = parse(wb);
  assert.deepEqual(out.skipped, [], 'nothing skipped');
  assert.equal(out.kols[0].username, 'shipkol', 'a sheet with an address column still imports');
  console.log('✅ an address column alone does not hide the work sheet');
}

// ---- buyout clips are files, not posts (Richesse, 2026-11-30) --------------
{
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['Influencer', 'Platform', 'Link', 'ค่าตัว', 'Buyout', 'Link buy out', 'Post Date', 'Link Post'],
    [
      'mhoroattt', 'Tiktok', 'https://www.tiktok.com/@mhoroattt', 26250, '2 Months',
      'https://drive.google.com/file/d/1bGVj5fO3W3l8IgVT/view?usp=sharing', '22 Oct',
      'https://www.tiktok.com/@mhoroattt/video/7300000000000000021',
    ],
    [
      // a buyout clip hosted somewhere that is NOT a known file host, and
      // written as a cell hyperlink rather than as text
      'chaladgin', 'Tiktok', 'https://www.tiktok.com/@chaladgin', 34650, 'ซื้อขาด',
      'ไฟล์คลิป', '5 Nov',
      'TT : https://www.tiktok.com/@chaladgin/video/7300000000000000022 Web : https://www.punpro.com/p/12345',
    ],
  ]);
  ws.F3.l = { Target: 'https://files.example.com/buyout/chaladgin.mp4' };
  XLSX.utils.book_append_sheet(wb, ws, 'Timeline');
  const out = parse(wb);
  assert.deepEqual(
    out.kols.map((k) => [k.username, k.links.map((l) => `${l.platform} ${l.url}`)]),
    [
      [
        'mhoroattt',
        [
          'tiktok https://www.tiktok.com/@mhoroattt/video/7300000000000000021',
          'tiktok https://www.tiktok.com/@mhoroattt',
        ],
      ],
      [
        'chaladgin',
        [
          'tiktok https://www.tiktok.com/@chaladgin/video/7300000000000000022',
          'website https://www.punpro.com/p/12345',
          'tiktok https://www.tiktok.com/@chaladgin',
        ],
      ],
    ],
    'buyout links are dropped; the post, the article and the profile stay',
  );
  console.log('✅ links in a buyout column are not imported; a real article in the post column is');
}
// ---- only the post-link column holds posts (team rule, 2026-11-30) ---------
{
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['Influencer', 'Profile link', 'Draft 1', 'Link Post', 'Remark'],
      [
        'postkol',
        'https://www.tiktok.com/@postkol',
        'https://www.tiktok.com/@postkol/video/7300000000000000031',
        'https://www.tiktok.com/@postkol/video/7300000000000000032 https://www.punpro.com/p/777',
        'ดูตัวอย่าง https://www.tiktok.com/@someoneelse/video/7300000000000000033',
      ],
      // a row whose only link sits outside the post column is still a KOL —
      // it just has no post yet
      ['waitkol', '', 'https://www.tiktok.com/@waitkol/video/7300000000000000034', '', ''],
    ]),
    'Timeline',
  );
  const out = parse(wb);
  assert.deepEqual(
    out.kols.map((k) => [k.username, k.links.map((l) => l.url)]),
    [
      [
        'postkol',
        [
          'https://www.tiktok.com/@postkol/video/7300000000000000032',
          'https://www.punpro.com/p/777',
          'https://www.tiktok.com/@postkol',
        ],
      ],
      ['waitkol', []],
    ],
    'only Link Post links are posts; the profile still rides along; the KOL row stays',
  );
  console.log('✅ only links in the post-link column are imported as posts');
}
{
  // "Link Post" merged over three platform columns labels all three.
  const wb = XLSX.utils.book_new();
  const ws = XLSX.utils.aoa_to_sheet([
    ['No', 'Name', 'Link Post', '', '', 'Remark'],
    ['', '', 'TikTok', 'IG', 'FB', ''],
    [
      1,
      'mergekol',
      'https://www.tiktok.com/@mergekol/video/7300000000000000041',
      'https://www.instagram.com/reel/Cmerge00001/',
      'https://www.facebook.com/mergekol/posts/123456789',
      'https://www.tiktok.com/@refclip/video/7300000000000000042',
    ],
  ]);
  ws['!merges'] = [{ s: { r: 0, c: 2 }, e: { r: 0, c: 4 } }];
  XLSX.utils.book_append_sheet(wb, ws, 'Timeline');
  const out = parse(wb);
  assert.deepEqual(
    out.kols.map((k) => [k.username, k.links.map((l) => l.platform)]),
    [['mergekol', ['tiktok', 'instagram', 'facebook']]],
    'all three columns under the merged header count; the remark does not',
  );
  console.log('✅ a merged "Link Post" header covers every column under it');
}
{
  // No column is named as the post-link column: every link counts, as before.
  const wb = XLSX.utils.book_new();
  XLSX.utils.book_append_sheet(
    wb,
    XLSX.utils.aoa_to_sheet([
      ['username', 'TikTok', 'Facebook'],
      [
        'platkol',
        'https://www.tiktok.com/@platkol/video/7300000000000000051',
        'https://www.facebook.com/platkol/posts/987654321',
      ],
    ]),
    'KOL List',
  );
  const out = parse(wb);
  assert.deepEqual(
    out.kols[0].links.map((l) => l.platform),
    ['tiktok', 'facebook'],
    'platform-named columns alone keep the old behaviour',
  );
  console.log('✅ a sheet that names no post-link column imports every link, as before');
}

console.log('\n✅ all import-behaviour checks passed');
