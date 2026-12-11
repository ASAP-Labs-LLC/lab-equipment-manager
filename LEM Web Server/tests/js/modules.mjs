// The instrument module's pure parts (static/js/modules.js), LEM v5.
//
// * FIT TO THE SCREEN. Fullscreen is the wall (Ryan, 2026-12-10): every
//   module on one screen, no scrolling, as large as the screen allows. The
//   grid is chosen from the count and the screen's shape, and the chosen
//   grid must fit: columns times cell width plus gaps never past the width,
//   rows likewise.
// * THE RANGE BAR. min, target and max ticks with a dot for the result,
//   30% of the band padded either side so a result just outside is still
//   drawn, and the dot clamped to 1..99% so a wild result sits at the edge.
// * THE RESULT BOX is filled green in spec, red out of spec, grey when the
//   result is old (QC due), and empty with no result.
import fs from 'fs';

const src = fs.readFileSync(new URL('../../static/js/modules.js', import.meta.url), 'utf8');
const root = {};
new Function('window', 'module', src)(root, undefined);
const M = root.LEMModules;

let fails = 0;
const check = (name, got, want) => {
    const ok = JSON.stringify(got) === JSON.stringify(want);
    if (!ok) { fails++; console.log('FAIL', name, '\n  got ', JSON.stringify(got), '\n  want', JSON.stringify(want)); }
};
const near = (name, got, want, tol = 0.01) => {
    if (!(Math.abs(got - want) <= tol)) { fails++; console.log('FAIL', name, got, '≠', want); }
};

// ── fit ─────────────────────────────────────────────────────────────────
function fits(name, g, n, W, H, gap) {
    check(name + ': holds every module', g.cols * g.rows >= n, true);
    check(name + ': width fits', g.cols * g.cellW + gap * (g.cols - 1) <= W + 0.5, true);
    check(name + ': height fits', g.rows * g.cellH + gap * (g.rows - 1) <= H + 0.5, true);
}
const O = { baseW: 330, baseH: 250, gap: 14 };
{
    const g = M.fitGrid(18, 1880, 940, O);
    fits('18 on a 1080p TV', g, 18, 1880, 940, 14);
    check('18 on a 1080p TV: six across', [g.cols, g.rows], [6, 3]);
    near('18 on a 1080p TV: readable scale', g.scale, 0.91, 0.02);
}
{
    const g = M.fitGrid(18, 1366, 640, O);
    fits('18 on a 1366 laptop', g, 18, 1366, 640, 14);
    check('18 on a 1366 laptop: still readable', g.scale > 0.6, true);
}
{
    const g = M.fitGrid(18, 1040, 1780, O);
    fits('18 on a portrait TV', g, 18, 1040, 1780, 14);
    check('portrait: more rows than columns', g.rows > g.cols, true);
}
{
    const g = M.fitGrid(1, 1920, 1080, O);
    check('one module: one cell', [g.cols, g.rows], [1, 1]);
    check('one module: never blown up past the cap', g.scale <= M.MAX_SCALE, true);
}
{
    // a 4K TV at 100%: the cap grows with the screen, so 13 modules fill a
    // 3840-wide wall instead of stopping at the 1080p size with half the
    // screen empty (seen 2026-12-10, scale held at 1.6 on 3840x2017)
    const g = M.fitGrid(13, 3776, 1820, Object.assign({ maxScale: M.MAX_SCALE * 3776 / 1856 }, O));
    fits('13 on a 4K TV', g, 13, 3776, 1820, 14);
    check('13 on a 4K TV: grows past the 1080p cap', g.scale > M.MAX_SCALE, true);
    const d = M.fitGrid(13, 3776, 1820, O);
    check('no maxScale given: the default cap holds', d.scale <= M.MAX_SCALE, true);
}
{
    const g = M.fitGrid(0, 1920, 1080, O);
    check('no modules: one empty cell, no NaN', [g.cols, g.rows, Number.isFinite(g.scale)], [1, 1, true]);
}
{
    const g = M.fitGrid(18, 0, 0, O);
    check('a zero-sized screen does not divide by zero', Number.isFinite(g.scale) && g.scale > 0, true);
}

// ── the range bar ───────────────────────────────────────────────────────
{
    const s = M.scale(148.15, 155.01, 161.87, null);
    near('IBP: min sits a pad in', s.lo, 18.75);
    near('IBP: max sits a pad from the end', s.hi, 81.25);
    near('IBP: target in the middle', s.t, 50, 0.1);
    check('no result: no dot', s.v, null);
}
{
    const s = M.scale(1, 1.5, 2, 1.5);
    near('a result at target is at target', s.v, s.t);
}
check('a wild result is held at the edge', M.scale(1, 1.5, 2, 99).v, 99);
check('a wild low result is held at the other edge', M.scale(1, 1.5, 2, -99).v, 1);
check('no band: nothing to draw', M.scale(2, 2, 2, 2), null);
check('a band given backwards: nothing to draw', M.scale(3, 2, 1, 2), null);
check('a missing number: nothing to draw', M.scale(null, 2, 3, 2), null);
{
    const s = M.scale(1, null, 2, 1.2);
    check('no target: no target tick', s.t, null);
}

// ── numbers ─────────────────────────────────────────────────────────────
check('a negative uses a real minus', M.fmt(-18.3), '−18.3');
check('four places at most', M.fmt(2.63751), '2.6375');
check('float noise is dropped', M.fmt(154.01999999999998), '154.02');
check('no number is no text', M.fmt(null), '');
check('text that is not a number is no text', M.fmt('abc'), '');
check('a numeric string is a number', M.fmt('57.0'), '57');

// ── the result box ──────────────────────────────────────────────────────
check('in spec is green', M.resultTone({ key: 'in', value: 1.5 }), 'good');
check('out of spec is red', M.resultTone({ key: 'out', value: 3 }), 'bad');
check('an old result (QC due) is grey', M.resultTone({ key: 'due', value: 1.5 }), 'muted');
check('no result is empty', M.resultTone({ key: 'none', value: null }), 'none');

// ── who made it ─────────────────────────────────────────────────────────
check('make and model', M.makeModel({ manufacturer: 'Agilent', model: '6890' }), 'Agilent 6890');
check('model alone', M.makeModel({ manufacturer: '', model: 'OptiMPP' }), 'OptiMPP');
check('nothing recorded', M.makeModel({}), '');
check('a serial', M.serialText({ serial_number: '12-345-6789' }), 'S/N 12-345-6789');
check('no serial yet', M.serialText({ serial_number: '' }), 'No serial number yet');
check('no profile at all', M.serialText(null), 'No serial number yet');

// ── the groups, worst first ─────────────────────────────────────────────
{
    const rows = [{ uid: 'a', readiness: { state: 'ok', word: 'Ready' } },
                  { uid: 'b', readiness: { state: 'not_ok', word: 'Stop' } },
                  { uid: 'c', readiness: { state: 'cant_tell', word: 'No data' } },
                  { uid: 'd', readiness: { state: 'no_qc', word: 'No data' } },
                  { uid: 'e', readiness: { state: 'ok_but', word: 'Attention' } }];
    const g = M.groups(rows);
    check('groups by the word, worst first', g.map(x => x.word), ['Stop', 'Attention', 'No data', 'Ready']);
    check('No data holds both of its states', g[2].rows.map(r => r.uid), ['c', 'd']);
}

// ── the picture: Icons or Photos (Ryan, 2026-12-10: "Make it togglealbe
//    please between the photo and the icon") ─────────────────────────────
{
    const gc = { uid: 'gc-1', title: 'GC 1', profile: { manufacturer: 'Agilent', model: '6890' },
                 photo: '/instruments/gc-1/photo?v=abc', icon: '/static/img/machines/agilent-6890.svg' };
    const bare = { uid: 'p-1', title: 'Pensky 1', profile: {}, photo: null, icon: '/static/img/machines/generic.svg' };
    // Ryan, 2026-12-11, shipping v5.0.0: "images default for now"
    check('Photos is the default', M.ART_DEFAULT, 'photo');
    check('Icons: the drawing, even with a photo', M.artOf(gc, 'icon'),
          { kind: 'icon', src: '/static/img/machines/agilent-6890.svg', alt: 'Drawing of the Agilent 6890' });
    check('Photos: the photo', M.artOf(gc, 'photo'),
          { kind: 'photo', src: '/instruments/gc-1/photo?v=abc', alt: 'Photo of the Agilent 6890' });
    check('Photos with no photo: the drawing, never a blank slot', M.artOf(bare, 'photo'),
          { kind: 'icon', src: '/static/img/machines/generic.svg', alt: 'Drawing of Pensky 1' });
    check('a row from an older server (no icon): the plain drawing', M.artOf({ title: 'X' }, 'icon').src,
          '/static/img/machines/generic.svg');
    check('a mode it does not know is Photos', M.artOf(gc, 'banana').kind, 'photo');
    check('nor does it blank a machine with no photo', M.artOf(bare, 'banana').kind, 'icon');
    check('the saved choice: photo', M.artMode('photo'), 'photo');
    check('the saved choice: icon', M.artMode('icon'), 'icon');
    check('nothing saved, or junk: Photos', [M.artMode(null), M.artMode(''), M.artMode('3d')], ['photo', 'photo', 'photo']);
}

// ── the module's note is short (Ryan, 2026-12-11, on live v5.0.0: "the QC
//    due text is massive"). GC 1's note named all five D2887 checks by their
//    full ASTM titles: 350 characters under a 290px module.
{
    const astm = (n) => 'ASTM D2887/D86 - Distillation in Petroleum Products, ' + n;
    const chk = (name, word) => ({ name, test: astm(name), word, key: word === 'QC due' ? 'due' : 'none' });
    const gc = {
        title: 'Agilent GC 1',
        readiness: { state: 'ok_but',
            detail: 'QC due on ' + ['10% Recovery', '50% Recovery', '90% Recovery', 'FBP'].map(astm).join(', ') + ' and ' + astm('IBP'),
            reason: 'QC due: ' + ['10% Recovery', '50% Recovery', '90% Recovery', 'FBP', 'IBP'].map(astm).join(', ') },
        checks: ['IBP', '10%', '50%', '90%', 'FBP'].map(n => chk(n, 'QC due')),
    };
    check('five owed checks: a count, not five ASTM titles', M.noteText(gc), 'QC due on 5 checks');
    check('the whole sentence is kept for the hover', M.noteTitle(gc), gc.readiness.detail);
    const two = { readiness: { detail: 'QC due on ' + astm('IBP') + ' and ' + astm('FBP') },
                  checks: [chk('IBP', 'QC due'), chk('FBP', 'QC due'), chk('50%', 'Pass')] };
    check('a few owed checks: their short names', M.noteText(two), 'QC due on IBP and FBP');
    const mixed = { readiness: { detail: 'QC due on Density · no verdict yet on Vapour, Flash and Cloud and Pour · PM overdue since 3 Dec' },
                    checks: [chk('Density', 'QC due'), chk('Vapour', 'No verdict yet'), chk('Flash', 'No verdict yet'),
                             chk('Cloud', 'No verdict yet'), chk('Pour', 'No verdict yet')] };
    check('each word keeps its own checks, and the rest of the sentence stays',
          M.noteText(mixed), 'QC due on Density · no verdict yet on 4 checks · PM overdue since 3 Dec');
    const first = { readiness: { detail: 'No verdict yet on ' + astm('IBP') }, checks: [chk('IBP', 'No verdict yet')] };
    check('No verdict yet, first: capital kept', M.noteText(first), 'No verdict yet on IBP');
    const other = { readiness: { detail: 'Out of spec on Flash Point (63.9, 58.1 to 62.3)' }, checks: [] };
    check('a note that is not about owed QC is left alone', M.noteText(other), other.readiness.detail);
    check('no detail: the reason', M.noteText({ readiness: { reason: 'Bench stopped' } }), 'Bench stopped');
    check('an older server (no checks): the sentence unchanged', M.noteText({ readiness: { detail: 'QC due on Density' } }), 'QC due on Density');
    check('nothing at all: empty', M.noteText({}), '');
}

// ── Compact: one pill a machine (Ryan, 2026-12-11: "a simple pill with the
//    name of the machine and the 3 little status pills inline, so it looks
//    like a flight list compact and stacked (overall status to the left of
//    the name in the pill)") ─────────────────────────────────────────────
{
    const r = { title: 'Agilent GC 1', readiness: { state: 'ok_but', word: 'Attention' },
                boxes: [{ label: 'QC', word: 'Due', tone: 'warn' }, { label: 'PM', word: 'Not set', tone: 'none' },
                        { label: 'CAL', word: 'Not set', tone: 'none' }] };
    check('a pill says what its colours say', M.pillLabel(r), 'Agilent GC 1, Attention, QC Due, PM Not set, CAL Not set');
    check('off line rides beside the state',
          M.pillLabel(Object.assign({}, r, { readiness: { state: 'ok', word: 'Ready', off_line: { word: 'Off line' } }, boxes: [] })),
          'Agilent GC 1, Ready, Off line');
    check('an older answer (no boxes): name and state', M.pillLabel({ title: 'X', readiness: { word: 'Stop' } }), 'X, Stop');
}

if (fails) { console.log(fails + ' failed'); process.exit(1); }
console.log('modules.mjs: all passed');
