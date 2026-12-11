/* wall_modules.js: the modules wall (LEM v5). Every instrument as a module,
   all of them on one screen, scaled to fit it.

   Two doors, one view: /wall on a TV (wall.js mounts it and ticks it), and
   Fullscreen on Instruments (instruments.js opens the same view over the
   page and ticks it while it is open). The module is LEMModules.moduleEl,
   the list's own, laid out the same way (photo, then the QC / PM / CAL
   boxes stacked on its right) and scaled by one number from
   LEMModules.fitGrid, so nothing scrolls and nothing is cut.

   The rules it shares with the floor wall (wall_floor.js, wall_logic.js):
     * the stale rule: no answer for 90 s and the headline says so and the
       modules dim; a snapshot the server calls stale says when it is from
     * the data has a deadline: a request that never answers is a failed
       read, never a wall saying "Live" on frozen data
     * GETs only, ever: a wall is open forever (A.7)
   The DOM is rebuilt only when what it shows changed, so a card somebody
   is reading is not torn down by the next poll. */
(function () {
    'use strict';
    const L = window.LEMWallLogic;
    const MOD = window.LEMModules;
    const REFRESH_MS = 30000;
    const GLYPH_FOR_TONE = { stop: 'error', ok: 'final', warn: 'half' };
    const BASE = { baseW: 330, baseH: 250, gap: 14 };

    function h(tag, attrs, ...kids) {
        const el = document.createElement(tag);
        for (const [k, v] of Object.entries(attrs || {})) {
            if (v === null || v === undefined || v === false) continue;
            if (k === 'className') el.className = v;
            else if (k === 'text') el.textContent = String(v);
            else el.setAttribute(k, String(v));
        }
        for (const c of kids.flat()) if (c !== null && c !== undefined && c !== false) el.appendChild(c instanceof Node ? c : document.createTextNode(String(c)));
        return el;
    }

    function mount(section, kiosk) {
        const $ = (id) => section.querySelector('#' + id);
        let data = null;
        try { data = JSON.parse($('wall-modules-data').textContent); } catch (_e) { data = null; }
        let loadedMs = Date.now();
        let tz = (data && data.lab_tz) || null;
        let shown = !section.hidden;
        let lastKind = '';
        let lastRefresh = Date.now();
        let inFlight = false;
        let dataOkMs = Date.now();
        let dataFailing = false;
        let asked = 0, askedAt = null, ctl = null;
        let drawnSig = '';

        const when = (iso) => L.when(iso, tz, Date.now(), data && data.server_now);

        function liveNow(now) {
            const st = window.LEMLive ? window.LEMLive.status() : { last_ok_at: 0 };
            const heard = dataFailing ? Math.min(st.last_ok_at || 0, dataOkMs) : (st.last_ok_at || dataOkMs);
            return L.liveState({ loadedMs: dataFailing ? Math.min(loadedMs, dataOkMs) : loadedMs, lastOkMs: heard, nowMs: now, tz,
                                 snapshotStale: !!(data && data.stale), builtAt: data && data.built_at,
                                 serverNow: data && data.server_now });
        }
        function drawHead(live) {
            const w = (data && data.wall) || {};
            const lost = live.kind !== 'live';
            $('wm-headline-text').textContent = lost ? live.headline : (w.headline || '');
            $('wm-sub').textContent = live.kind === 'lost'
                ? 'This wall has not heard from LEM since then. What it shows is as it was, and may be wrong now.'
                : live.kind === 'record'
                    ? 'LabCore is not answering, so the record has not refreshed. What this shows is as it was then.'
                    : (w.sub || '');
            $('wm-tone').className = 'glyph ' + (lost ? 'dashed' : (GLYPH_FOR_TONE[w.tone] || 'dashed'));
            section.classList.toggle('is-stale', live.dim);
            $('wm-dot').setAttribute('data-state', live.kind === 'live' ? 'fresh' : 'stale');
            $('wm-live').textContent = live.footer;
        }
        function drawCounts() {
            const w = (data && data.wall) || {};
            const ul = $('wm-counts');
            ul.hidden = !(w.counts || []).length;
            ul.replaceChildren(...(w.counts || []).map(c => h('li', { className: 'wc s-' + c.state },
                h('b', { className: 'wc-n', text: c.n }), h('span', { className: 'wc-w', text: c.word }))));
            const b = w.benches;
            $('wm-fleet').textContent = b ? b.checking_in + ' of ' + b.total + ' benches checking in' : '';
        }
        function rows() {
            const list = (data && data.instruments) || [];
            return MOD.groups(list).flatMap(g => g.rows);
        }
        /** Lay the grid out for the space it has, and (re)draw the modules
            only when what they show changed. */
        function drawGrid(force) {
            const grid = $('wm-grid');
            const list = rows();
            const cs = getComputedStyle(grid);
            const W = grid.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight);
            const H = grid.clientHeight - parseFloat(cs.paddingTop) - parseFloat(cs.paddingBottom);
            // the 1080p cap, grown with the screen: a 4K TV at 100% is filled
            const fit = MOD.fitGrid(list.length, W, H,
                Object.assign({ maxScale: MOD.MAX_SCALE * Math.max(1, W / 1856) }, BASE));
            const sig = JSON.stringify([MOD.savedArt(), list.map(r => [r.uid, r.title, r.readiness, r.boxes, r.profile,
                                                      r.photo, r.icon, r.checks, r.last_qc, r.bench]),
                                        fit.cols, fit.rows, Math.round(fit.scale * 1000)]);
            $('wm-empty').hidden = list.length > 0;
            grid.style.setProperty('--cols', String(fit.cols));
            grid.style.setProperty('--rows', String(fit.rows));
            grid.style.setProperty('--mod-s', fit.scale.toFixed(3));
            if (!force && sig === drawnSig) return;
            drawnSig = sig;
            grid.replaceChildren(...list.map(r => MOD.moduleEl(r, { when })));
        }

        function refresh() {
            if (inFlight) return;
            inFlight = true;
            lastRefresh = Date.now();
            const ticket = ++asked;
            askedAt = Date.now();
            ctl = typeof AbortController === 'function' ? new AbortController() : null;
            const get = window.LEMLive ? window.LEMLive.bgFetch.bind(window.LEMLive) : window.fetch.bind(window);
            get('/api/ui/wall/floor', { cache: 'no-store', headers: { Accept: 'application/json' },
                                        signal: ctl ? ctl.signal : undefined })
                .then(r => { if (ticket !== asked) throw new Error('abandoned'); if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
                .then(d => {
                    if (ticket !== asked) return;
                    data = d;
                    dataOkMs = Date.now();
                    dataFailing = false;
                    if (d.lab_tz) tz = d.lab_tz;
                    render();
                })
                .catch(() => {
                    if (ticket !== asked) return;
                    dataFailing = true;
                    lastRefresh = Date.now() - REFRESH_MS + 10000;
                })
                .then(() => { if (ticket === asked) { inFlight = false; askedAt = null; } });
        }
        function abandonOverdue(now) {
            if (!inFlight || !L.overdue(askedAt, now)) return;
            asked++;
            if (ctl) { try { ctl.abort(); } catch (_e) { /* already settled */ } }
            ctl = null;
            inFlight = false;
            askedAt = null;
            dataFailing = true;
            lastRefresh = now - REFRESH_MS + 10000;
        }

        function render() {
            if (!shown) return;
            const now = Date.now();
            const live = liveNow(now);
            lastKind = live.kind;
            drawHead(live);
            drawCounts();
            drawGrid(false);
            $('wm-clock').textContent = L.clock(now, tz);
        }
        function tick(now) {
            if (!shown) return;
            const live = liveNow(now);
            if (live.kind !== lastKind) { lastKind = live.kind; drawHead(live); }
            else $('wm-live').textContent = live.footer;
            $('wm-clock').textContent = L.clock(now, tz);
            abandonOverdue(now);
            if (now - lastRefresh > REFRESH_MS) refresh();
        }

        // Icons / Photos changed (this switch or the list's): redraw now
        document.addEventListener('lem:art', () => { if (shown) drawGrid(true); });

        let resizeT = null;
        window.addEventListener('resize', () => {
            if (!shown) return;
            clearTimeout(resizeT);
            resizeT = setTimeout(() => drawGrid(false), 120);
        });
        if (window.LEMLive) {
            window.LEMLive.subscribe((u) => {
                if (u.lab_tz) tz = u.lab_tz;
                if (shown && (u.reset || (u.machines && u.machines.length) || (u.kinds && u.kinds.length))) refresh();
            });
        }
        render();
        return {
            name: 'modules', section, tick, refresh,
            show() {
                shown = true;
                section.hidden = false;
                loadedMs = Date.now();
                drawnSig = '';
                render();
                refresh();
            },
            hide() { shown = false; section.hidden = true; if (window.LEMCheckCard) window.LEMCheckCard.hide(); },
        };
    }

    window.LEMWallModules = { mount };
})();
