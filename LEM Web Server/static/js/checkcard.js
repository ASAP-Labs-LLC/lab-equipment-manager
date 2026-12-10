/* checkcard.js: one instrument's checks, each result against its band, in a
   card that opens on hover, focus or tap (2026-10-07; range bars, v5).

   Ryan (2026-10-07): "I want to look at the machine on the grid and see the
   status, what the result was and the target range". His whiteboard
   (2026-12-10) drew how: MIN —|— TARGET —|— MAX and the result in a box,
   coloured. So each check is a row: its name and unit, a bar with the
   band, ticks at min, target and max with their numbers under them, a dot
   at the result, and the result in a box filled green in spec, red out,
   grey when old (QC due), empty when there is none.

   `attach(el, get, when, {pin: true})` (the modules): hover shows it, a
   click keeps it open until a second click, a click elsewhere or Escape.
   Without `pin` (the map's bays) a tap toggles it as before.

   The maths is LEMModules' (modules.js, node-tested): load it first. Every
   string goes in through textContent. GETs nothing. */
(function (root) {
    'use strict';
    const M = () => root.LEMModules;

    function h(tag, cls, text) {
        const n = document.createElement(tag);
        if (cls) n.className = cls;
        if (text !== undefined && text !== null) n.textContent = String(text);
        return n;
    }
    const unit = (u) => (u === 'C' ? '°C' : u === 'F' ? '°F' : (u || ''));
    const pct = (x) => (Math.round(x * 100) / 100) + '%';   // a CSS position, not a reading

    /** Kept for the map's callers: where a value sits on the old 25% scale. */
    function place(v, lo, hi) {
        const span = hi - lo || Math.abs(hi) || 1;
        const a = lo - span * 0.25, b = hi + span * 0.25;
        return Math.max(2, Math.min(98, 100 * (v - a) / (b - a)));
    }

    function at(el, left) { el.style.left = pct(left); return el; }

    function row(c, when) {
        const L = M();
        const tone = L.resultTone(c);
        const r = h('div', 'cc-row cc-' + (c.key || 'none'));
        const u = unit(c.units);
        const name = h('div', 'cc-name', c.name);
        const sub = [u, c.at && when ? when(c.at) : ''].filter(Boolean).join(' · ');
        if (sub) name.append(h('span', 'cc-units', sub));
        r.append(name);
        const s = L.scale(c.low, c.expected, c.high, c.value);
        const v = L.fmt(c.value);
        const said = [c.name, v ? v + (u ? ' ' + u : '') : (c.word || 'no result'),
                      tone === 'bad' ? 'out of spec' : tone === 'good' ? 'in spec' : (c.word || '')];
        if (s) {
            const sc = h('div', 'cc-scale');
            sc.setAttribute('aria-hidden', 'true');
            sc.append(h('i', 'cc-track'));
            const band = at(h('i', 'cc-band'), s.lo);
            band.style.width = pct(s.hi - s.lo);
            sc.append(band, at(h('i', 'cc-tick lo'), s.lo), at(h('i', 'cc-tick hi'), s.hi),
                      at(h('span', 'cc-num lo', L.fmt(c.low)), s.lo),
                      at(h('span', 'cc-num hi', L.fmt(c.high)), s.hi));
            if (s.t !== null) sc.append(at(h('i', 'cc-tick tgt'), s.t), at(h('span', 'cc-num tgt', L.fmt(c.expected)), s.t));
            if (s.v !== null) sc.append(at(h('i', 'cc-dot t-' + tone), s.v));
            r.append(sc);
            said.push('band ' + L.fmt(c.low) + ' to ' + L.fmt(c.high) + (s.t !== null ? ', target ' + L.fmt(c.expected) : ''));
        } else {
            r.append(h('div', 'cc-scale cc-noband', 'No band published'));
        }
        r.append(h('div', 'cc-result t-' + tone, v || 'none'));
        const sr = h('span', 'visually-hidden', said.filter(Boolean).join(', '));
        r.append(sr);
        return r;
    }

    let pop = null, owner = null, pinned = false, leaveT = null;
    function ensure() {
        if (pop) return pop;
        pop = h('div', 'checkcard');
        pop.id = 'checkcard';
        pop.setAttribute('role', 'tooltip');
        pop.hidden = true;
        document.body.appendChild(pop);
        document.addEventListener('click', (e) => {
            if (owner && !owner.contains(e.target) && !pop.contains(e.target)) hide();
        });
        document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hide(); });
        window.addEventListener('scroll', () => { if (pinned && owner) position(); else hide(); }, { passive: true, capture: true });
        window.addEventListener('resize', () => { if (owner) position(); });
        pop.addEventListener('pointerenter', () => clearTimeout(leaveT));
        pop.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse' && !pinned) later(); });
        return pop;
    }
    function hide() {
        clearTimeout(leaveT);
        if (!pop) return;
        pop.hidden = true;
        if (owner) { owner.removeAttribute('aria-describedby'); owner.classList.remove('cc-open', 'cc-pinned'); }
        owner = null;
        pinned = false;
    }
    function later() { clearTimeout(leaveT); leaveT = setTimeout(hide, 140); }
    function position() {
        if (!owner || !pop) return;
        const r = owner.getBoundingClientRect();
        const vw = document.documentElement.clientWidth || window.innerWidth;
        pop.style.width = Math.min(vw - 24, Math.max(460, r.width)) + 'px';
        const pw = pop.offsetWidth, ph = pop.offsetHeight;
        const x = Math.min(vw - pw - 12, Math.max(12, r.left));
        let y = r.bottom + 8;
        if (y + ph > window.innerHeight - 8) y = Math.max(8, r.top - ph - 8);
        pop.style.left = x + 'px';
        pop.style.top = y + 'px';
    }
    /** Open the card for `el`: {title, word, glyph, checks, note, href, foot}. */
    function show(el, o, when) {
        ensure();
        clearTimeout(leaveT);
        if (owner && owner !== el) { owner.classList.remove('cc-open', 'cc-pinned'); pinned = false; }
        owner = el;
        pop.replaceChildren();
        const head = h('div', 'cc-head');
        if (o.glyph) { const g = h('span', 'glyph ' + o.glyph); g.setAttribute('aria-hidden', 'true'); head.append(g); }
        head.append(h('b', '', (o.title || '') + (o.checks && o.checks.length ? ': QC checks' : '')),
                    h('span', 'cc-word', o.word || ''));
        pop.append(head);
        const list = o.checks || [];
        if (!list.length) pop.append(h('div', 'cc-l2', o.note || 'No QC assigned'));
        for (const c of list) pop.append(row(c, when));
        if (o.href || o.foot || pinned) {
            const foot = h('div', 'cc-foot');
            foot.append(h('span', 'cc-when', pinned ? 'Kept open. Click the module again to close.' : (o.foot || '')));
            if (o.href) { const a = h('a', 'link', 'Open the record'); a.href = o.href; foot.append(a); }
            pop.append(foot);
        }
        pop.classList.toggle('pinned', pinned);
        pop.hidden = false;
        el.setAttribute('aria-describedby', 'checkcard');
        el.classList.add('cc-open');
        el.classList.toggle('cc-pinned', pinned);
        position();
    }
    /** Hover and focus open it. With {pin: true} a click keeps it open (a
        second click closes it); without, a tap toggles it (a phone has no
        hover). A click on a link inside `el` still follows the link. */
    function attach(el, get, when, opts) {
        const pin = !!(opts && opts.pin);
        el.__lemcc = { get, when };
        let viaPointer = false;
        el.addEventListener('pointerenter', (e) => {
            if (e.pointerType !== 'mouse') return;
            clearTimeout(leaveT);
            if (!pinned || owner === el) { if (!(pinned && owner === el)) show(el, get(), when); }
        });
        el.addEventListener('pointerleave', (e) => { if (e.pointerType === 'mouse' && owner === el && !pinned) later(); });
        el.addEventListener('pointerdown', () => { viaPointer = true; });
        el.addEventListener('focusin', () => { if (!viaPointer && !pinned) show(el, get(), when); viaPointer = false; });
        el.addEventListener('focusout', (e) => {
            if (owner === el && !pinned && !(e.relatedTarget && (el.contains(e.relatedTarget) || (pop && pop.contains(e.relatedTarget))))) hide();
        });
        el.addEventListener('click', (e) => {
            if (e.target.closest && e.target.closest('a')) return;
            e.preventDefault();
            e.stopPropagation();
            const open = owner === el && pop && !pop.hidden;
            if (pin) {
                if (open && pinned) { hide(); return; }
                pinned = true;
                show(el, get(), when);
            } else if (open) hide(); else show(el, get(), when);
        });
    }

    /** After a page redraws its modules: keep a kept-open card open on the
        element that replaced its owner (same instrument), or close it. */
    function carry(find) {
        if (!owner || document.documentElement.contains(owner)) return;
        const wasPinned = pinned;
        const uid = owner.getAttribute('data-uid');
        const next = uid ? find(uid) : null;
        hide();
        if (wasPinned && next && next.__lemcc) {
            pinned = true;
            show(next, next.__lemcc.get(), next.__lemcc.when);
        }
    }

    root.LEMCheckCard = { attach, show, hide, place, carry, isPinned: () => pinned };
})(typeof window !== 'undefined' ? window : globalThis);
