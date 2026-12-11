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

    /** The picture slot: the machine's photo (Photos, the default) or a
        drawing of it (Icons). Ryan, 2026-12-10: "Make it togglealbe please
        between the photo and the icon"; 2026-12-11: "images default for
        now". Photos with no photo uploaded shows the drawing, so no slot is
        ever blank. */
    const ART_DEFAULT = 'photo';
    const ART_KEY = 'lem.art';
    const GENERIC_ICON = '/static/img/machines/generic.svg';
    function artMode(v) { return v === 'icon' || v === 'photo' ? v : ART_DEFAULT; }
    function artOf(r, mode) {
        const row = r || {};
        const label = makeModel(row.profile);
        if (artMode(mode) === 'photo' && row.photo) {
            return { kind: 'photo', src: row.photo, alt: label ? 'Photo of the ' + label : 'Photo of ' + (row.title || 'the instrument') };
        }
        return { kind: 'icon', src: row.icon || GENERIC_ICON,
                 alt: label ? 'Drawing of the ' + label : 'Drawing of ' + (row.title || 'the instrument') };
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

    function photoEl(r, mode) {
        const a = artOf(r, mode);
        const box = h('div', { className: 'mod-photo is-' + a.kind });
        const img = h('img', { className: a.kind === 'icon' ? 'machine-icon' : null, src: a.src, alt: a.alt,
                               loading: 'lazy', decoding: 'async', draggable: 'false' });
        img.addEventListener('error', () => {
            // a photo that will not load: the drawing; a drawing that will
            // not load: the words for what the machine is
            if (a.kind === 'photo') {
                const d = artOf(r, 'icon');
                box.className = 'mod-photo is-icon';
                img.className = 'machine-icon';
                img.src = d.src; img.alt = d.alt;
                return;
            }
            box.classList.add('empty'); img.remove();
            box.appendChild(h('span', { className: 'mod-nophoto', text: makeModel(r.profile) || r.title || '' }));
        });
        box.appendChild(img);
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
        o: { when(iso) -> words, hover: attach the checks card (default true),
             art: 'icon' | 'photo' (default: this browser's choice) } */
    function moduleEl(r, o) {
        const opt = Object.assign({ when: (s) => s, hover: true }, o || {});
        if (!opt.art) opt.art = savedArt();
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
        const body = h('div', { className: 'mod-body' }, photoEl(r, opt.art), boxesEl(r));
        const benchWhen = b.at ? opt.when(b.at) : '';
        const note = noteText(r), whole = noteTitle(r);
        const foot = h('div', { className: 'mod-foot' },
            h('span', { className: 'mod-note', text: note, title: whole && whole !== note ? whole : null }),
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

    // ── Compact: a pill a machine ─────────────────────────────────────────
    // Ryan, 2026-12-11: "a simple pill with the name of the machine and the
    // 3 little status pills inline, so it looks like a flight list compact
    // and stacked (overall status to the left of the name in the pill)".
    // The whole pill is the link to the record; hover shows its checks.
    function pillLabel(r) {
        const rd = (r && r.readiness) || {};
        const parts = [r && r.title, rd.word, rd.off_line && rd.off_line.word];
        for (const b of (r && r.boxes) || []) parts.push(b.label + ' ' + (b.word || ''));
        return parts.filter(Boolean).join(', ');
    }
    function pillEl(r, o) {
        const opt = Object.assign({ when: (s) => s, hover: true }, o || {});
        const rd = r.readiness || {};
        const whole = noteTitle(r);
        const el = h('a', { className: 'pill irow s-' + rd.state, href: r.href, draggable: 'false',
                            'data-state': rd.state, 'data-uid': r.uid, 'data-testid': 'inst-row',
                            'data-off-line': rd.off_line ? '1' : null,
                            'aria-label': pillLabel(r), title: whole || null },
            h('span', { className: 'mod-pill pill-state s-' + rd.state, 'aria-hidden': 'true' },
                h('i', {}), rd.word || ''),
            h('span', { className: 'pill-name', 'aria-hidden': 'true', text: r.title }),
            rd.off_line ? h('span', { className: 'mod-pill pill-off s-off_line', 'aria-hidden': 'true' },
                h('i', {}), rd.off_line.word) : null,
            h('span', { className: 'pill-boxes', 'aria-hidden': 'true' }, ...(r.boxes || []).map(b =>
                h('span', { className: 'box pill-box t-' + (b.tone || 'none'), title: b.label + ': ' + (b.word || ''),
                            text: b.label }))));
        if (opt.hover && root.LEMCheckCard) {
            root.LEMCheckCard.attach(el, () => cardOf(r, opt.when), opt.when, { pin: false });
        }
        return el;
    }

    // ── the note under a module ───────────────────────────────────────────
    // Ryan, 2026-12-11, on live v5.0.0: "the QC due text is massive". The
    // readiness sentence names every owed check by its full test title (GC 1:
    // five ASTM D2887 titles, 350 characters). On a module the checks say
    // their short names (IBP, 10%), and past three only how many; the whole
    // sentence stays on hover. Anything else in the sentence is untouched.
    const OWED_WORDS = ['QC due', 'No verdict yet'];
    const NOTE_NAMES_MAX = 3;
    function noteTitle(r) {
        const rd = (r && r.readiness) || {};
        return String(rd.detail || rd.reason || '');
    }
    function joinNames(names) {
        return names.length < 2 ? (names[0] || '')
            : names.slice(0, -1).join(', ') + ' and ' + names[names.length - 1];
    }
    function noteText(r) {
        const whole = noteTitle(r);
        if (!whole || !r || !Array.isArray(r.checks)) return whole;
        return whole.split(' · ').map((part) => {
            for (const word of OWED_WORDS) {
                if (part.slice(0, word.length + 4).toLowerCase() !== (word + ' on ').toLowerCase()) continue;
                const names = r.checks.filter(c => c && c.word === word)
                    .map(c => String(c.name || c.test || '').trim()).filter(Boolean);
                if (!names.length) return part;
                return part.slice(0, word.length) + ' on '
                    + (names.length > NOTE_NAMES_MAX ? names.length + ' checks' : joinNames(names));
            }
            return part;
        }).join(' · ');
    }

    // ── the Icons / Photos switch ─────────────────────────────────────────
    // Kept per browser, as the theme is: a TV can be set once. ?art=photo
    // (or icon) on the address sets it, for a wall with no mouse. Every
    // switch on the page ([data-art-switch]) shows the one choice; a change
    // fires `lem:art` on document and the page redraws its modules.
    function store() { try { return root.localStorage; } catch (e) { return null; } }
    function savedArt() {
        const ls = store();
        let v = null;
        try { v = ls && ls.getItem(ART_KEY); } catch (e) { v = null; }
        return artMode(v);
    }
    function paintSwitches() {
        if (typeof document === 'undefined') return;
        const mode = savedArt();
        document.querySelectorAll('[data-art-switch] [data-art]').forEach(b =>
            b.setAttribute('aria-checked', b.dataset.art === mode ? 'true' : 'false'));
    }
    function setArt(mode) {
        const m = artMode(mode);
        const ls = store();
        try { if (ls) ls.setItem(ART_KEY, m); } catch (e) { /* private window: this page only */ }
        paintSwitches();
        if (typeof document !== 'undefined') document.dispatchEvent(new CustomEvent('lem:art', { detail: { art: m } }));
    }
    function bindArt() {
        if (typeof document === 'undefined' || bindArt.done) return;
        bindArt.done = true;
        try {
            const q = new URLSearchParams(root.location.search).get('art');
            if (q === 'photo' || q === 'icon') { const ls = store(); if (ls) ls.setItem(ART_KEY, q); }
        } catch (e) { /* no address to read */ }
        paintSwitches();
        document.addEventListener('click', (e) => {
            const b = e.target.closest && e.target.closest('[data-art-switch] [data-art]');
            if (!b || b.getAttribute('aria-checked') === 'true') return;
            setArt(b.dataset.art);
        });
        // arrow keys move the choice, as in any radio group
        document.addEventListener('keydown', (e) => {
            const b = e.target.closest && e.target.closest('[data-art-switch] [data-art]');
            if (!b || !['ArrowLeft', 'ArrowRight', 'ArrowUp', 'ArrowDown'].includes(e.key)) return;
            e.preventDefault();
            const all = [...b.closest('[data-art-switch]').querySelectorAll('[data-art]')];
            const next = all[(all.indexOf(b) + (e.key === 'ArrowLeft' || e.key === 'ArrowUp' ? all.length - 1 : 1)) % all.length];
            setArt(next.dataset.art);
            next.focus();
        });
    }
    if (typeof document !== 'undefined') {
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindArt);
        else bindArt();
    }

    const api = { MAX_SCALE, MIN_SCALE, GROUP_ORDER, ART_DEFAULT, noteText, noteTitle, fitGrid, scale, fmt, resultTone,
                  makeModel, serialText, groups, moduleEl, pillEl, pillLabel, cardOf, artMode, artOf, savedArt, setArt };
    root.LEMModules = api;
    if (typeof module !== 'undefined' && module && module.exports) module.exports = api;
})(typeof window !== 'undefined' ? window : globalThis);
