/* modules.js: the instrument module (LEM v5, Ryan's whiteboard, 2026-12-10).

   Every instrument is a module: its name, who made it and its serial number,
   the state pill, a photo of the machine, and three boxes (QC, PM, CAL).
   Hover shows its checks as range bars (checkcard.js); a click keeps them
   open. The Instruments list, the Fullscreen wall (/wall) and the floor's
   wall all draw a module with this one function, so they cannot drift apart.

   The words and tones of the boxes are the server's (ui_instruments.boxes):
   this file only draws them. Pure parts first (node-tested in
   tests/js/modules.mjs), then the DOM builder. Every string goes in through
   textContent. */
(function (root) {
    'use strict';

    // ── pure ──────────────────────────────────────────────────────────────

    /** The largest a module is drawn on the wall, so one instrument on a TV
        is big, not absurd. */
    const MAX_SCALE = 1.6;
    const MIN_SCALE = 0.3;
    const GROUP_ORDER = ['not_ok', 'ok_but', 'cant_tell', 'no_qc', 'ok'];

    /** Columns and rows for n modules on a W x H area: the grid whose cells
        let a base-sized module grow the most, every cell inside the area.
        o.maxScale lifts the cap (the wall passes one that grows with the
        screen, so a 4K TV is filled rather than stopped at 1080p's size). */
    function fitGrid(n, W, H, o) {
        const opt = Object.assign({ baseW: 330, baseH: 250, gap: 14, maxScale: MAX_SCALE }, o || {});
        const cap = Number.isFinite(opt.maxScale) && opt.maxScale > 0 ? opt.maxScale : MAX_SCALE;
        const count = Math.max(1, Math.floor(n || 0));
        let best = null;
        for (let cols = 1; cols <= count; cols++) {
            const rows = Math.ceil(count / cols);
            const cellW = (W - opt.gap * (cols - 1)) / cols;
            const cellH = (H - opt.gap * (rows - 1)) / rows;
            if (!(cellW > 0 && cellH > 0)) continue;
            const s = Math.min(cellW / opt.baseW, cellH / opt.baseH);
            if (!best || s > best.raw + 1e-9) best = { cols, rows, cellW, cellH, raw: s };
        }
        if (!best) return { cols: 1, rows: count, cellW: 0, cellH: 0, scale: MIN_SCALE };
        return { cols: best.cols, rows: best.rows, cellW: best.cellW, cellH: best.cellH,
                 scale: Math.max(MIN_SCALE, Math.min(cap, best.raw)) };
    }

    function num(v) {
        if (v === null || v === undefined || v === '') return null;
        const n = Number(v);
        return Number.isFinite(n) ? n : null;
    }

    /** Where min, target, max and the result sit on a 0-100 bar: the band
        padded by 30% of its width either side, the dot held inside 1..99. */
    function scale(lo, t, hi, v) {
        const a0 = num(lo), b0 = num(hi);
        if (a0 === null || b0 === null || !(b0 > a0)) return null;
        const pad = (b0 - a0) * 0.3;
        const a = a0 - pad, b = b0 + pad;
        const p = (x) => Math.max(1, Math.min(99, (x - a) / (b - a) * 100));
        const tt = num(t), vv = num(v);
        return { lo: p(a0), hi: p(b0), t: tt === null ? null : p(tt), v: vv === null ? null : p(vv) };
    }

    /** A number as the lab writes it: at most four places, no float noise,
        a real minus sign. Not a number is no text. */
    function fmt(v) {
        const n = num(v);
        if (n === null) return '';
        return String(Number(n.toFixed(4))).replace('-', '−');
    }

    /** The result box's fill: green in spec, red out, grey for an old result
        (QC due), empty with none. */
    function resultTone(c) {
        if (num(c && c.value) === null) return 'none';
        if (c.key === 'out') return 'bad';
        if (c.key === 'in') return 'good';
        return 'muted';
    }

    function makeModel(p) {
        return [p && p.manufacturer, p && p.model].map(s => String(s || '').trim()).filter(Boolean).join(' ');
    }
    function serialText(p) {
        const s = String((p && p.serial_number) || '').trim();
        return s ? 'S/N ' + s : 'No serial number yet';
    }

    /** Rows grouped by their state word, worst first (one heading per word:
        No data holds both "can't tell" and "no QC"). */
    function groups(rows) {
        const by = new Map();
        for (const r of rows || []) {
            const rd = r.readiness || {};
            if (!by.has(rd.word)) by.set(rd.word, { word: rd.word, state: rd.state, glyph: rd.glyph, rows: [] });
            by.get(rd.word).rows.push(r);
        }
        const rank = (g) => { const i = GROUP_ORDER.indexOf(g.state); return i < 0 ? 99 : i; };
        return [...by.values()].sort((a, b) => rank(a) - rank(b));
    }

    // ── the module ───────────────────────────────────────────────────────

    function h(tag, props, ...kids) {
        const el = document.createElement(tag);
        for (const [k, v] of Object.entries(props || {})) {
            if (v === null || v === undefined || v === false) continue;
            if (k === 'className') el.className = v;
            else if (k === 'text') el.textContent = String(v);
            else el.setAttribute(k, v === true ? '' : String(v));
        }
        for (const c of kids.flat()) {
            if (c === null || c === undefined || c === false) continue;
            el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
        }
        return el;
    }

    function photoEl(r) {
        const p = r.profile || {};
        const label = makeModel(p);
        const box = h('div', { className: 'mod-photo' + (r.photo ? '' : ' empty') });
        const none = h('span', { className: 'mod-nophoto', text: label || 'No photo yet' });
        if (r.photo) {
            const img = h('img', { src: r.photo, alt: label ? 'Photo of the ' + label : 'Photo of ' + r.title,
                                   loading: 'lazy', decoding: 'async', draggable: 'false' });
            // a photo that will not load says what the machine is instead
            img.addEventListener('error', () => { box.classList.add('empty'); img.remove(); box.appendChild(none); });
            box.appendChild(img);
        } else {
            box.appendChild(none);
        }
        return box;
    }

    function boxesEl(r) {
        const list = r.boxes || [];
        return h('dl', { className: 'mod-boxes' }, ...list.map(b => h('div', { className: 'mod-box' },
            h('dt', { text: b.label }),
            h('dd', { className: 'box t-' + (b.tone || 'none'), title: b.detail || null, text: b.word }))));
    }

    /** What the hover card shows for a module: every check, the record link. */
    function cardOf(r, when) {
        const lq = r.last_qc || {};
        return { title: r.title, word: (r.readiness || {}).word, glyph: (r.readiness || {}).glyph,
                 checks: r.checks || [], href: r.href,
                 note: lq.assigned ? 'No check has a result yet.' : 'No QC standard is assigned. Assign one on the record.',
                 foot: lq.at ? 'Last QC ' + when(lq.at) : '' };
    }

    /** The module for one instrument row of /api/ui/instruments.
        o: { when(iso) -> words, hover: attach the checks card (default true) } */
    function moduleEl(r, o) {
        const opt = Object.assign({ when: (s) => s, hover: true }, o || {});
        const rd = r.readiness || {};
        const p = r.profile || {};
        const lq = r.last_qc || {};
        const b = r.bench || {};
        const mm = makeModel(p);
        const serial = String(p.serial_number || '').trim();
        const top = h('div', { className: 'mod-top' },
            h('div', { className: 'mod-id' },
                h('a', { className: 'iname mod-name', href: r.href, draggable: 'false', text: r.title }),
                h('div', { className: 'mod-make' },
                    mm ? h('span', { className: 'mod-model', text: mm }) : null,
                    h('span', { className: 'mod-serial' + (serial ? '' : ' none'), text: serialText(p) }))),
            h('div', { className: 'mod-pills' },
                h('span', { className: 'mod-pill s-' + rd.state }, h('i', { 'aria-hidden': 'true' }), rd.word || ''),
                rd.off_line ? h('span', { className: 'mod-pill s-off_line', title: rd.off_line.reason || null },
                    h('i', { 'aria-hidden': 'true' }), rd.off_line.word) : null));
        const body = h('div', { className: 'mod-body' }, photoEl(r), boxesEl(r));
        const benchWhen = b.at ? opt.when(b.at) : '';
        const foot = h('div', { className: 'mod-foot' },
            h('span', { className: 'mod-note', text: rd.detail || rd.reason || '' }),
            h('span', { className: 'mod-when', text: lq.at ? 'Last QC ' + opt.when(lq.at)
                : (b.word || '') + (benchWhen ? ' ' + benchWhen : '') }));
        const el = h('article', { className: 'mod irow s-' + rd.state, 'data-state': rd.state, 'data-uid': r.uid,
                                  'data-off-line': rd.off_line ? '1' : null, 'data-testid': 'inst-row',
                                  'aria-label': r.title + ', ' + (rd.word || '') },
            top, body, foot);
        if (opt.hover && root.LEMCheckCard) {
            root.LEMCheckCard.attach(el, () => cardOf(r, opt.when), opt.when, { pin: true });
        }
        return el;
    }

    const api = { MAX_SCALE, MIN_SCALE, GROUP_ORDER, fitGrid, scale, fmt, resultTone,
                  makeModel, serialText, groups, moduleEl, cardOf };
    root.LEMModules = api;
    if (typeof module !== 'undefined' && module && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
