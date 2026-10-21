function getZoomedRect(el) {
    return el.getBoundingClientRect();
}

/* Accent folding for client-side name filters; mirrors fold_accents in app/services/search.py. */
var FOLD_MAP = {
    'ø': 'o', 'Ø': 'O', 'ß': 'ss', 'æ': 'ae', 'Æ': 'AE', 'œ': 'oe', 'Œ': 'OE', 'ł': 'l', 'Ł': 'L',
    'đ': 'd', 'Đ': 'D', 'ð': 'd', 'Ð': 'D', 'þ': 'th', 'Þ': 'Th', 'ı': 'i'
};
function foldAccents(s) {
    if (!s) return s;
    var out = '';
    for (var ch of s.normalize('NFC')) {
        ch = FOLD_MAP[ch] || ch;
        // Kana, Hangul and Han pass through; only Latin letters and symbols fold.
        if (!/\p{L}/u.test(ch) || /\p{Script=Latin}/u.test(ch)) ch = ch.normalize('NFKD').replace(/\p{M}/gu, '');
        out += ch;
    }
    return out;
}

/* CSRF — inject X-CSRFToken header on every HTMX request */

document.body.addEventListener('htmx:configRequest', function (e) {
    var token = document.querySelector('meta[name="csrf-token"]');
    if (token) {
        e.detail.headers['X-CSRFToken'] = token.content;
    }
});

/* Rating cells: guard against failed/redirected saves.
   On a 4xx/5xx htmx skips the swap but the cell keeps its optimistic value; on a
   CSRF/session redirect the XHR follows to a full HTML page that would be swapped
   into the <td>. Block the swap, tell the user, and reload the true cell. */
document.body.addEventListener('htmx:beforeSwap', function (e) {
    var target = e.detail.target;
    if (!target || !target.id || target.id.indexOf('rating-') !== 0) return;
    if (e.detail.shouldSwap === false) return;  // already handled (e.g. guardedAjax)
    var xhr = e.detail.xhr;
    if (!xhr) return;
    var loginPage = (xhr.responseURL && xhr.responseURL.indexOf('/login') !== -1) ||
                    (xhr.responseText && xhr.responseText.indexOf('id="login-form"') !== -1);
    var fullPage = xhr.responseText && /<(!doctype|html)\b/i.test(xhr.responseText.slice(0, 200));
    if (xhr.status < 400 && !loginPage && !fullPage) return;  // genuine fragment — let it swap
    e.detail.shouldSwap = false;
    if (loginPage || xhr.status === 401 || xhr.status === 403) {
        showSessionExpiredToast();
    } else {
        showBriefToast('Failed to save — try again');
    }
    // Reload the authoritative cell, unless this failed request was already that reload.
    var reqPath = (e.detail.requestConfig && e.detail.requestConfig.path) || '';
    if (reqPath.indexOf('/rate/cell') === -1) {
        var parts = target.id.split('-');  // rating-<songId>-<userId>
        if (parts.length >= 3) {
            htmx.ajax('GET', '/rate/cell?song_id=' + parts[1] + '&user_id=' + parts[2],
                      { target: target, swap: 'outerHTML' });
        }
    }
});

/* CSRF helper for fetch calls */
function _csrfHeaders(extra) {
    var h = extra || {};
    var meta = document.querySelector('meta[name="csrf-token"]');
    if (meta) h['X-CSRFToken'] = meta.content;
    // There is no global edit-mode toggle anymore; editors edit through explicit
    // green-button modals at every viewport width. Signal the trusted editor UI so
    // edit endpoints (already role-gated) accept the request.
    if (window._canEdit) h['X-Edit-Source'] = 'editor';
    return h;
}

/* Search-as-you-type dropdown shared by every inline search box; per-site look and timing come from opts. */
function attachSearchDropdown(input, list, opts) {
    var timer = null;
    var latest = 0;
    var toggle = opts.toggleDisplay !== false;
    function show() { if (toggle) list.style.display = 'block'; }
    function hide() { if (toggle) list.style.display = 'none'; }
    function clear() { list.innerHTML = ''; hide(); }
    function message(text) {
        list.innerHTML = '';
        var m = document.createElement('div');
        m.textContent = text;
        m.style.cssText = opts.messageStyle || 'font-size:0.75rem;color:var(--text-secondary);padding:0.25rem;';
        list.appendChild(m);
        show();
    }
    function makeRow(content, style, hover, onPick) {
        var row = document.createElement('div');
        if (typeof content === 'string') row.textContent = content; else row.appendChild(content);
        row.style.cssText = style;
        var saved = {};
        row.addEventListener('mouseenter', function() {
            var h = typeof hover === 'function' ? hover() : hover;
            Object.keys(h).forEach(function(k) { saved[k] = row.style[k]; row.style[k] = h[k]; });
        });
        row.addEventListener('mouseleave', function() {
            Object.keys(saved).forEach(function(k) { row.style[k] = saved[k]; });
        });
        if (opts.selectOn === 'mousedown') {
            row.addEventListener('mousedown', function(e) { e.preventDefault(); onPick(); });
        } else {
            // Keep focus in the input so a blur-close doesn't remove the row before the click lands.
            row.addEventListener('mousedown', function(e) { e.preventDefault(); });
            row.addEventListener('click', function(e) { if (opts.stopPropagation) e.stopPropagation(); onPick(); });
        }
        return row;
    }
    function afterPick() {
        if (opts.clearOnSelect === false) return;
        input.value = '';
        clear();
    }
    function select(item) {
        opts.onSelect(item);
        afterPick();
    }
    function render(items, q) {
        if (opts.filter) items = opts.filter(items);
        list.innerHTML = '';
        if (opts.render) { opts.render(items, list, q); show(); return; }
        var canCreate = !!(opts.onCreate && q);
        if (!items.length && !canCreate) {
            if (opts.emptyMessage) message(opts.emptyMessage); else hide();
            return;
        }
        if (canCreate) {
            list.appendChild(makeRow(opts.createLabel ? opts.createLabel(q) : '+ Create "' + q + '"',
                opts.createStyle || opts.rowStyle, opts.createHover || opts.hover,
                function() { opts.onCreate(q, afterPick); }));
        }
        items.forEach(function(item) {
            list.appendChild(makeRow(opts.renderItem ? opts.renderItem(item) : item.name,
                opts.rowStyle || 'padding:0.3125rem 0.5rem;font-size:0.75rem;cursor:pointer;color:var(--text-primary);',
                opts.hover || {background: 'var(--row-alternate,#f3f4f6)'},
                function() { select(item); }));
        });
        show();
    }
    function search() {
        clearTimeout(timer);
        var q = input.value.trim();
        if (opts.skip && opts.skip(q)) return;
        if (q.length < (opts.minLength || 0)) {
            latest++;
            if (opts.minLengthMessage) message(opts.minLengthMessage); else clear();
            return;
        }
        timer = setTimeout(function() {
            // Only the newest request may render, so a slow earlier response can't overwrite it.
            var ticket = ++latest;
            function done(items) { if (ticket === latest) render(items || [], q); }
            if (opts.getItems) { opts.getItems(q, done); return; }
            fetch(opts.url(q), { headers: _csrfHeaders({ 'Accept': 'application/json' }) })
                .then(function(r) { return r.json(); })
                .then(done)
                .catch(function() { done([]); });
        }, opts.debounce || 0);
    }
    input.addEventListener('input', search);
    if (opts.searchOnFocus) input.addEventListener('focus', search);
    if (opts.closeOnBlur) input.addEventListener('blur', function() { setTimeout(hide, 200); });
    if (opts.closeOnOutsideClick) {
        document.addEventListener('click', function(e) {
            if (!input.contains(e.target) && !list.contains(e.target)) hide();
        });
    }
    return { search: search, clear: clear, select: select };
}

/* Navbar Filters menu — one panel with Country/Genre/Year sections; every change is POSTed together on close */
function _filterSections(menu) {
    return Array.from(menu.querySelectorAll('.filter-section'));
}

/* Year range: [] when the slider spans every year, so newly added years aren't excluded */
function _yearRangeValue(section) {
    var lo = parseInt(section.querySelector('.year-range-lo').value, 10);
    var hi = parseInt(section.querySelector('.year-range-hi').value, 10);
    if (lo === parseInt(section.dataset.min, 10) && hi === parseInt(section.dataset.max, 10)) return [];
    return [String(lo), String(hi)];
}

function _filterValue(section) {
    if (section.dataset.kind === 'range') return _yearRangeValue(section);
    return Array.from(section.querySelectorAll('input[type="checkbox"]:not(.filter-group):checked'))
        .map(function(cb) { return cb.value; })
        .sort();
}

function _filterSummary(section) {
    if (section.dataset.kind === 'range') {
        var r = _yearRangeValue(section);
        return !r.length ? '' : (r[0] === r[1] ? r[0] : r[0] + '–' + r[1]);
    }
    var covered = {};
    var groups = Array.from(section.querySelectorAll('.filter-group:checked'));
    groups.forEach(function(g) { g.dataset.members.split(',').forEach(function(id) { covered[id] = true; }); });
    return groups.concat(Array.from(section.querySelectorAll('input[type="checkbox"]:not(.filter-group):checked'))
        .filter(function(cb) { return !covered[cb.value]; }))
        .map(function(cb) { return cb.parentElement.querySelector('span').textContent.trim(); })
        .join(', ');
}

/* Group boxes are derived: ticking one ticks its members, and a group stays ticked only while all its members are */
function _syncFilterGroups(section, changed) {
    if (changed.classList.contains('filter-group')) {
        changed.dataset.members.split(',').forEach(function(id) {
            var cb = section.querySelector('input[type="checkbox"]:not(.filter-group)[value="' + id + '"]');
            if (cb) cb.checked = changed.checked;
        });
    }
    section.querySelectorAll('.filter-group').forEach(function(g) {
        g.checked = g.dataset.members.split(',').every(function(id) {
            var cb = section.querySelector('input[type="checkbox"]:not(.filter-group)[value="' + id + '"]');
            return cb && cb.checked;
        });
    });
}

function _updateFilterMenu(menu) {
    var summary = menu.querySelector('.filter-menu-summary');
    summary.textContent = '';
    var active = 0;
    _filterSections(menu).forEach(function(section) {
        var text = _filterSummary(section);
        if (!text) return;
        active++;
        var line = document.createElement('div');
        line.style.whiteSpace = 'nowrap';
        var name = document.createElement('span');
        name.className = 'font-semibold';
        name.textContent = section.dataset.label + ': ';
        line.appendChild(name);
        line.appendChild(document.createTextNode(text));
        summary.appendChild(line);
    });
    if (!active) summary.textContent = 'No filters active';
    menu.querySelector('.filter-menu-count').textContent = active ? ' (' + active + ')' : '';
}

function _showFilterSummary(menu) {
    if (!menu.querySelector('.filter-panel').classList.contains('hidden')) return;
    var summary = menu.querySelector('.filter-menu-summary');
    var rect = menu.querySelector('.filter-menu-trigger').getBoundingClientRect();
    summary.style.display = 'block';
    summary.style.top = rect.bottom + 2 + 'px';
    summary.style.left = '';
    summary.style.right = (window.innerWidth - rect.right) + 'px';
}

function _hideFilterSummary(menu) {
    menu.querySelector('.filter-menu-summary').style.display = 'none';
}

function toggleFilterMenu(btn) {
    var menu = btn.closest('.filter-menu');
    var panel = menu.querySelector('.filter-panel');
    var isOpen = !panel.classList.contains('hidden');
    document.querySelectorAll('.filter-menu').forEach(function(m) {
        if (m !== menu) _closeFilterMenu(m);
    });
    if (isOpen) {
        _closeFilterMenu(menu);
        return;
    }
    _hideFilterSummary(menu);
    _filterSections(menu).forEach(function(section) {
        section.dataset.initial = _filterValue(section).join(',');
    });
    panel.classList.remove('hidden');
    var rect = btn.getBoundingClientRect();
    var below = window.innerHeight - rect.bottom - 10, above = rect.top - 10;
    panel.style.maxHeight = '';
    panel.style.top = '';
    panel.style.bottom = '';
    // The mobile-menu trigger sits low on the screen, so open upward when the panel won't fit below
    if (panel.scrollHeight > below && above > below) {
        panel.style.bottom = (window.innerHeight - rect.top + 2) + 'px';
        panel.style.maxHeight = above + 'px';
    } else {
        panel.style.top = rect.bottom + 2 + 'px';
        panel.style.maxHeight = below + 'px';
    }
    panel.style.left = '';
    panel.style.right = '';
    if (rect.right - panel.offsetWidth < 0) {
        panel.style.left = rect.left + 'px';
    } else {
        panel.style.right = (window.innerWidth - rect.right) + 'px';
    }
}

function _clearSection(section) {
    if (section.dataset.kind === 'range') {
        _setYearRange(section, parseInt(section.dataset.min, 10), parseInt(section.dataset.max, 10));
    } else {
        section.querySelectorAll('input[type="checkbox"]').forEach(function(cb) { cb.checked = false; });
    }
}

function clearFilterSection(btn) {
    _clearSection(btn.closest('.filter-section'));
    _updateFilterMenu(btn.closest('.filter-menu'));
}

function clearAllFilters(btn) {
    var menu = btn.closest('.filter-menu');
    _filterSections(menu).forEach(_clearSection);
    _updateFilterMenu(menu);
}

function _closeFilterMenu(menu) {
    var panel = menu.querySelector('.filter-panel');
    if (!panel || panel.classList.contains('hidden')) return;
    panel.classList.add('hidden');
    var parts = [];
    _filterSections(menu).forEach(function(section) {
        var current = _filterValue(section);
        if (current.join(',') === (section.dataset.initial || '')) return;
        var field = encodeURIComponent(section.dataset.field);
        // Empty sentinel so the server always sees the field, even with nothing selected
        parts.push(field + '=');
        current.forEach(function(v) { parts.push(field + '=' + encodeURIComponent(v)); });
    });
    if (!parts.length) return;
    fetch('/profile/settings', {
        method: 'POST',
        headers: _csrfHeaders({'Content-Type': 'application/x-www-form-urlencoded'}),
        body: parts.join('&'),
    }).then(function() { window.location.reload(); });
}

function _setYearRange(section, lo, hi) {
    var min = parseInt(section.dataset.min, 10), max = parseInt(section.dataset.max, 10);
    lo = Math.min(Math.max(lo, min), max);
    hi = Math.min(Math.max(hi, min), max);
    var loEl = section.querySelector('.year-range-lo'), hiEl = section.querySelector('.year-range-hi');
    loEl.value = lo;
    hiEl.value = hi;
    section.querySelector('.year-range-from').value = lo;
    section.querySelector('.year-range-to').value = hi;
    var span = (max - min) || 1;
    var fill = section.querySelector('.year-range-fill');
    fill.style.left = ((lo - min) / span * 100) + '%';
    fill.style.right = ((max - hi) / span * 100) + '%';
    // Both thumbs parked at the max: the lower one must sit on top or it can never be dragged back
    loEl.style.zIndex = (lo === max) ? 3 : 1;
    hiEl.style.zIndex = 2;
    _updateFilterMenu(section.closest('.filter-menu'));
}

/* Outside click → close any open Filters menu (triggers apply) */
document.addEventListener('click', function(e) {
    if (e.target.closest('.filter-menu')) return;
    document.querySelectorAll('.filter-menu').forEach(_closeFilterMenu);
});

/* Mousewheel scroll inside filter panels — nav's overflow-x:auto forces
   overflow-y to compute as auto (CSS spec), making it a scroll container
   that swallows wheel events from fixed-position child panels. */
document.addEventListener('wheel', function(e) {
    var panel = e.target.closest('.filter-panel');
    if (!panel || panel.classList.contains('hidden')) return;
    e.preventDefault();
    var delta = e.deltaY;
    if (e.deltaMode === 1) delta *= 28;
    var list = e.target.closest('.filter-scroll');
    var el = list && list.scrollHeight > list.clientHeight ? list : panel;
    el.scrollTop += delta;
}, { passive: false });

/* Checkbox toggle inside the Filters menu updates the count + summary live */
document.addEventListener('change', function(e) {
    if (e.target.type !== 'checkbox') return;
    var menu = e.target.closest('.filter-menu');
    if (!menu) return;
    _syncFilterGroups(e.target.closest('.filter-section'), e.target);
    _updateFilterMenu(menu);
});

/* Year range: dragging a thumb pushes the other along; typed years apply once they're a full in-range year */
document.addEventListener('input', function(e) {
    var section = e.target.closest('.filter-section[data-kind="range"]');
    if (!section) return;
    var lo = parseInt(section.querySelector('.year-range-lo').value, 10);
    var hi = parseInt(section.querySelector('.year-range-hi').value, 10);
    var v = parseInt(e.target.value, 10);
    if (e.target.classList.contains('year-range-lo')) _setYearRange(section, v, Math.max(v, hi));
    else if (e.target.classList.contains('year-range-hi')) _setYearRange(section, Math.min(v, lo), v);
    else if (/^\d{4}$/.test(e.target.value) && v >= parseInt(section.dataset.min, 10) && v <= parseInt(section.dataset.max, 10)) {
        var loEl = section.querySelector('.year-range-lo'), hiEl = section.querySelector('.year-range-hi');
        if (e.target.classList.contains('year-range-from')) { loEl.value = v; if (v > hi) hiEl.value = v; }
        else { hiEl.value = v; if (v < lo) loEl.value = v; }
        _setYearRange(section, parseInt(loEl.value, 10), parseInt(hiEl.value, 10));
        e.target.value = v;
    }
});

/* Leaving a typed year box snaps it back to the slider (clamped, or reverted if left blank/partial) */
document.addEventListener('change', function(e) {
    if (!e.target.classList.contains('year-range-from') && !e.target.classList.contains('year-range-to')) return;
    var section = e.target.closest('.filter-section');
    var lo = parseInt(section.querySelector('.year-range-lo').value, 10);
    var hi = parseInt(section.querySelector('.year-range-hi').value, 10);
    var v = parseInt(e.target.value, 10);
    if (/^\d{4}$/.test(e.target.value)) {
        if (e.target.classList.contains('year-range-from')) { lo = v; hi = Math.max(hi, v); }
        else { hi = v; lo = Math.min(lo, v); }
    }
    _setYearRange(section, lo, hi);
});

/* Enter in a year box applies the filters */
document.addEventListener('keydown', function(e) {
    if (e.key !== 'Enter') return;
    if (!e.target.classList.contains('year-range-from') && !e.target.classList.contains('year-range-to')) return;
    e.preventDefault();
    e.target.dispatchEvent(new Event('change', { bubbles: true }));
    _closeFilterMenu(e.target.closest('.filter-menu'));
});

/* Initial count/summary + slider fill on page load */
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('.filter-menu').forEach(function(menu) {
        var range = menu.querySelector('.filter-section[data-kind="range"]');
        if (range) _setYearRange(range, parseInt(range.querySelector('.year-range-lo').value, 10), parseInt(range.querySelector('.year-range-hi').value, 10));
        _updateFilterMenu(menu);
    });
});

/* Hover background — reads hex from --hover-bg CSS variable and applies 0.2 opacity */
function _hoverBg() {
    var hex = getComputedStyle(document.documentElement).getPropertyValue('--hover-bg').trim();
    if (!hex || hex.length < 7) return 'rgba(128,128,128,0.2)';
    var r = parseInt(hex.slice(1, 3), 16);
    var g = parseInt(hex.slice(3, 5), 16);
    var b = parseInt(hex.slice(5, 7), 16);
    return 'rgba(' + r + ',' + g + ',' + b + ',0.2)';
}

/* Draggable popover utility — desktop only */
var _popoverDrag = { active: false, popover: null, handle: null, startX: 0, startY: 0, origLeft: 0, origTop: 0 };

function _makeDraggable(popover, handle) {
    if (window.innerWidth <= 768) return;
    handle.style.cursor = 'grab';
    handle.addEventListener('mousedown', function(e) {
        if (e.target.tagName === 'INPUT' || e.target.tagName === 'TEXTAREA' || e.target.tagName === 'BUTTON' || e.target.tagName === 'SELECT') return;
        var rect = popover.getBoundingClientRect();
        var left = rect.left;
        var top = rect.top;
        popover.style.transform = 'none';
        popover.style.left = left + 'px';
        popover.style.top = top + 'px';
        _popoverDrag.active = true;
        _popoverDrag.popover = popover;
        _popoverDrag.handle = handle;
        _popoverDrag.startX = e.clientX;
        _popoverDrag.startY = e.clientY;
        _popoverDrag.origLeft = left;
        _popoverDrag.origTop = top;
        handle.style.cursor = 'grabbing';
        e.preventDefault();
    });
}

document.addEventListener('mousemove', function(e) {
    if (!_popoverDrag.active) return;
    _popoverDrag.popover.style.left = (_popoverDrag.origLeft + e.clientX - _popoverDrag.startX) + 'px';
    _popoverDrag.popover.style.top = (_popoverDrag.origTop + e.clientY - _popoverDrag.startY) + 'px';
});

document.addEventListener('mouseup', function() {
    if (!_popoverDrag.active) return;
    _popoverDrag.active = false;
    if (_popoverDrag.handle) _popoverDrag.handle.style.cursor = 'grab';
});

/* Toast notifications */

let sessionExpiredToastActive = false;

function showSessionExpiredToast() {
    if (sessionExpiredToastActive) return;
    sessionExpiredToastActive = true;
    var toast = document.createElement('div');
    toast.textContent = 'Session expired \u2014 please log in again';
    toast.style.cssText = [
        'position:fixed',
        'bottom:1.5rem',
        'left:50%',
        'transform:translateX(-50%)',
        'background:#1f2937',
        'color:#fff',
        'padding:0.625rem 1.25rem',
        'border-radius:0.375rem',
        'font-size:0.875rem',
        'z-index:9999',
        'box-shadow:0 0.125rem 0.5rem rgba(0,0,0,0.3)',
        'pointer-events:none',
    ].join(';');
    document.body.appendChild(toast);
    setTimeout(function () { toast.remove(); sessionExpiredToastActive = false; }, 3000);
}

function showBriefToast(message, duration, bg, fg) {
    var toast = document.createElement('div');
    toast.textContent = message;
    toast.style.cssText = [
        'position:fixed',
        'bottom:1.5rem',
        'left:50%',
        'transform:translateX(-50%)',
        'background:' + (bg || '#1f2937'),
        'color:' + (fg || '#fff'),
        'padding:0.625rem 1.25rem',
        'border-radius:0.375rem',
        'font-size:0.875rem',
        'font-weight:500',
        'z-index:9999',
        'box-shadow:0 0.25rem 0.75rem rgba(0,0,0,0.35)',
        'pointer-events:none',
        // Wrap long messages instead of stretching off-screen.
        'max-width:min(90vw, 24rem)',
        'text-align:center',
        'line-height:1.4',
    ].join(';');
    document.body.appendChild(toast);
    setTimeout(function () { toast.remove(); }, duration || 3000);
}

// Alias used throughout edit popovers
var showToast = showBriefToast;

/* Shared misc-artist creation for every "add misc artist" UI; without a countryId it asks for one, since the server requires it. */
var _miscArtistCountries = null;
function createMiscArtist(name, countryId, onCreated) {
    name = (name || '').trim();
    if (!name) return;
    if (countryId === null || countryId === undefined || isNaN(countryId)) {
        var pick = function(countries) {
            showMobilePicker({ title: 'Country for "' + name + '"', mode: 'select',
                options: countries.map(function(c) { return { id: c.id, label: c.name }; }),
                onSelect: function(c) { createMiscArtist(name, c.id, onCreated); } });
        };
        if (_miscArtistCountries) { pick(_miscArtistCountries); return; }
        fetch('/lookups/countries', { headers: { 'Accept': 'application/json' } })
            .then(function(r) { return r.ok ? r.json() : []; })
            .then(function(rows) { _miscArtistCountries = rows; pick(rows); })
            .catch(function() { showToast('Could not load countries'); });
        return;
    }
    fetch('/misc/add-misc-artist', {
        method: 'POST',
        headers: _csrfHeaders({ 'Content-Type': 'application/json' }),
        body: JSON.stringify({ name: name, country_id: countryId }),
    }).then(function(r) {
        if (!r.ok) throw new Error('failed');
        return r.json();
    }).then(onCreated).catch(function() { showToast('Could not create misc artist'); });
}

/* Generic confirm modal — non-destructive confirmations with a callback */
var _genericConfirmCallback = null;

function showConfirm(title, msg, onConfirm, btnLabel) {
    var modal = document.getElementById('generic-confirm-modal');
    if (!modal) { if (window.confirm(title + '\n\n' + msg) && onConfirm) onConfirm(); return; }
    _genericConfirmCallback = onConfirm || null;
    document.getElementById('generic-confirm-title').textContent = title;
    document.getElementById('generic-confirm-msg').textContent = msg || '';
    document.getElementById('generic-confirm-btn').textContent = btnLabel || 'Confirm';
    modal.style.display = 'flex';
}

/* Edit mode swaps in fresh rows instead of reloading, so the selection and open sections survive. */
function reloadOrRefresh() {
    if (window._editMode && typeof window._emRefresh === 'function') window._emRefresh();
    else window.location.reload();
}

/* Styled stand-in for onsubmit="return confirm(...)": ask first, then submit for real. */
function confirmSubmit(form, title, msg, btnLabel) {
    if (form.dataset.confirmed) return true;
    showConfirm(title, msg, function() { form.dataset.confirmed = '1'; form.submit(); }, btnLabel);
    return false;
}

document.addEventListener('DOMContentLoaded', function() {
    var modal = document.getElementById('generic-confirm-modal');
    if (!modal) return;
    document.getElementById('generic-confirm-cancel').addEventListener('click', function() {
        modal.style.display = 'none';
        _genericConfirmCallback = null;
    });
    document.getElementById('generic-confirm-btn').addEventListener('click', function() {
        modal.style.display = 'none';
        var cb = _genericConfirmCallback;
        _genericConfirmCallback = null;
        if (cb) cb();
    });
});

/* Copy a link to a page anchor (song or album) to the clipboard */
function copyAnchorLink(event, anchorId) {
    if (event) { event.stopPropagation(); event.preventDefault(); }
    var base = window.location.href.split('#')[0].split('?')[0];
    var songMatch = anchorId.match(/^song-(\d+)$/);
    // ?song= is the misc-page reveal param; on artist pages it's spurious, so only add it on /misc.
    var onMisc = window.location.pathname === '/misc';
    var url = (songMatch && onMisc) ? base + '?song=' + songMatch[1] + '#' + anchorId : base + '#' + anchorId;
    function fallback() {
        var ta = document.createElement('textarea');
        ta.value = url;
        ta.style.position = 'fixed';
        ta.style.left = '-624.9375rem';
        document.body.appendChild(ta);
        ta.select();
        try { document.execCommand('copy'); showToast('Link copied'); }
        catch (e) { showToast('Copy failed'); }
        document.body.removeChild(ta);
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
        navigator.clipboard.writeText(url).then(function () { showToast('Link copied'); }).catch(fallback);
    } else {
        fallback();
    }
}

/* Search section collapse — persists across searches within the session */
function _getSearchCollapsed() {
    try { return JSON.parse(sessionStorage.getItem('search-collapse')) || {}; } catch(e) { return {}; }
}
function _applySearchCollapse() {
    var state = _getSearchCollapsed();
    document.querySelectorAll('.search-section-body').forEach(function(body) {
        var section = body.dataset.section;
        var arrow = document.querySelector('.search-section-arrow[data-section="' + section + '"]');
        if (state[section]) {
            body.style.display = 'none';
            if (arrow) arrow.style.transform = 'rotate(-90deg)';
        }
    });
}
document.addEventListener('click', function(e) {
    var header = e.target.closest('.search-section-header');
    if (!header) return;
    var section = header.dataset.section;
    var body = document.querySelector('.search-section-body[data-section="' + section + '"]');
    var arrow = header.querySelector('.search-section-arrow');
    if (!body) return;
    var state = _getSearchCollapsed();
    if (body.style.display === 'none') {
        body.style.display = '';
        if (arrow) arrow.style.transform = '';
        delete state[section];
    } else {
        body.style.display = 'none';
        if (arrow) arrow.style.transform = 'rotate(-90deg)';
        state[section] = 1;
    }
    sessionStorage.setItem('search-collapse', JSON.stringify(state));
});

/* Global search — overlay with debounced input, dropdown results */

function openSearchOverlay() {
    var overlay = document.getElementById('search-overlay');
    var input = document.getElementById('global-search');
    var trigger = document.getElementById('search-trigger');
    if (overlay && trigger) {
        var rect = getZoomedRect(trigger);
        // Align right edge with trigger button, but don't go off left edge
        var left = rect.right - 320;
        if (left < 8) left = 8;
        overlay.style.left = left + 'px';
        overlay.style.top = '';
        overlay.style.bottom = '';
        overlay.style.display = 'block';
        var viewH = window.innerHeight;
        if (rect.bottom + 4 + overlay.offsetHeight + 30 > viewH) {
            overlay.style.top = Math.max(0, viewH - overlay.offsetHeight - 30) + 'px';
        } else {
            overlay.style.top = (rect.bottom + 4) + 'px';
        }
        if (input) input.focus();
    }
}

function closeSearchOverlay() {
    var overlay = document.getElementById('search-overlay');
    var input = document.getElementById('global-search');
    var results = document.getElementById('search-results');
    if (overlay) overlay.style.display = 'none';
    if (results) { results.style.display = 'none'; results.innerHTML = ''; }
    if (input) { input.value = ''; input.blur(); }
    var cb = document.getElementById('search-show-hidden');
    if (cb) cb.checked = cb.defaultChecked;
}

(function () {
    var searchTimer = null;
    var searchInput = document.getElementById('global-search');
    var searchResults = document.getElementById('search-results');
    var searchOverlay = document.getElementById('search-overlay');

    if (!searchInput || !searchResults) return;

    searchInput.addEventListener('input', function () {
        clearTimeout(searchTimer);
        var q = searchInput.value.trim();
        if (q.length < 2) {
            searchResults.innerHTML = q.length === 1
                ? '<div style="padding: 0.625rem 0.875rem; font-size: 0.8125rem; color: var(--text-secondary);">Type at least 2 characters to search</div>'
                : '';
            searchResults.style.display = q.length === 1 ? 'block' : 'none';
            return;
        }
        searchTimer = setTimeout(function () {
            var showHidden = document.getElementById('search-show-hidden');
            var url = '/search?q=' + encodeURIComponent(q);
            if (showHidden && showHidden.checked) url += '&show_hidden=1';
            fetch(url)
                .then(function (r) {
                    if (!r.ok) { throw new Error('server error'); }
                    return r.text();
                })
                .then(function (html) {
                    searchResults.innerHTML = html;
                    searchResults.style.display = 'block';
                    _applySearchCollapse();
                })
                .catch(function () {
                    searchResults.innerHTML = '<p class="text-red-400 p-4">Search unavailable \u2014 try again</p>';
                    searchResults.style.display = 'block';
                });
        }, 300);
    });

    var showHiddenCb = document.getElementById('search-show-hidden');
    if (showHiddenCb) {
        showHiddenCb.addEventListener('change', function () {
            searchInput.dispatchEvent(new Event('input'));
        });
    }

    function getVisibleItems() {
        return Array.prototype.slice.call(
            searchResults.querySelectorAll('.search-section-body:not([style*="display: none"]) .search-result-item')
        );
    }

    function getVisibleSections() {
        return Array.prototype.slice.call(
            searchResults.querySelectorAll('.search-section-body:not([style*="display: none"])')
        );
    }

    function clearActive() {
        var prev = searchResults.querySelector('.search-result-item.search-active');
        if (prev) prev.classList.remove('search-active');
    }

    function setActive(el) {
        clearActive();
        if (el) {
            el.classList.add('search-active');
            el.scrollIntoView({ block: 'nearest' });
        }
    }

    function moveVertical(dir) {
        var items = getVisibleItems();
        if (!items.length) return;
        var cur = searchResults.querySelector('.search-result-item.search-active');
        var idx = cur ? items.indexOf(cur) : -1;
        var next = idx + dir;
        if (next < 0) next = items.length - 1;
        if (next >= items.length) next = 0;
        setActive(items[next]);
    }

    function moveBin(dir) {
        var sections = getVisibleSections();
        if (!sections.length) return;
        var cur = searchResults.querySelector('.search-result-item.search-active');
        var curSection = cur ? cur.closest('.search-section-body') : null;
        var secIdx = curSection ? sections.indexOf(curSection) : -1;
        var nextSec = secIdx + dir;
        if (nextSec < 0) nextSec = sections.length - 1;
        if (nextSec >= sections.length) nextSec = 0;
        var first = sections[nextSec].querySelector('.search-result-item');
        if (first) setActive(first);
    }

    searchInput.addEventListener('keydown', function (e) {
        if (e.key === 'Escape') {
            e.preventDefault();
            closeSearchOverlay();
            return;
        }
        var k = e.key;
        var active = searchResults.querySelector('.search-result-item.search-active');
        if (k === 'ArrowDown') { e.preventDefault(); moveVertical(1); return; }
        if (k === 'ArrowUp') { e.preventDefault(); moveVertical(-1); return; }
        // Left/Right move the text caret until a result is highlighted, then they jump sections.
        if (k === 'ArrowRight' && active) { e.preventDefault(); moveBin(1); return; }
        if (k === 'ArrowLeft' && active) { e.preventDefault(); moveBin(-1); return; }
        if (k === 'Enter' && active) { e.preventDefault(); window.location.href = active.href; }
    });

    document.addEventListener('click', function (e) {
        if (searchOverlay && searchOverlay.style.display !== 'none') {
            var trigger = document.getElementById('search-trigger');
            if (!searchOverlay.contains(e.target) && e.target !== trigger && !trigger.contains(e.target)) {
                closeSearchOverlay();
            }
        }
    });
})();

/* Artist stats — toggle between % complete and # remaining columns */
function switchStatMode(val) {
    var show = val === 'pct' ? 'col-set1' : 'col-set2';
    var hide = val === 'pct' ? 'col-set2' : 'col-set1';
    document.querySelectorAll('.' + show).forEach(function (el) { el.classList.remove('hidden'); el.style.display = ''; });
    document.querySelectorAll('.' + hide).forEach(function (el) { el.classList.add('hidden'); el.style.display = ''; });
    document.cookie = 'stat_mode=' + val + '; path=/; max-age=31536000; SameSite=Lax';
}

function toggleHideUnrated(hide) {
    document.querySelectorAll('.unrated-cell').forEach(function(cell) {
        if (hide) {
            if (!cell.dataset.origText) cell.dataset.origText = cell.textContent.trim();
            cell.style.backgroundColor = '';
            cell.style.color = '';
            cell.textContent = '';
        } else {
            if (cell.dataset.origBg) cell.style.backgroundColor = cell.dataset.origBg;
            cell.style.color = 'var(--unrated-text)';
            cell.textContent = cell.dataset.origText || '';
        }
    });
    document.cookie = 'hide_unrated=' + (hide ? '1' : '0') + '; path=/; max-age=31536000; SameSite=Lax';
}

(function () {
    var sel = document.getElementById('stat-mode');
    if (!sel) return;
    var match = document.cookie.match(/(?:^|;\s*)stat_mode=([^;]+)/);
    if (match && match[1] !== sel.value) {
        sel.value = match[1];
        switchStatMode(match[1]);
    }
    // Restore hide-unrated state
    var cb = document.getElementById('hide-unrated');
    var hideMatch = document.cookie.match(/(?:^|;\s*)hide_unrated=([^;]+)/);
    if (cb && hideMatch && hideMatch[1] === '1') {
        cb.checked = true;
        toggleHideUnrated(true);
    }
})();

/* Artist navbar — convert vertical wheel scroll to horizontal + center active */
(function () {
    var nav = document.querySelector('.artist-nav');
    if (!nav) return;
    nav.addEventListener('wheel', function (e) {
        var menu = document.getElementById('artist-menu');
        if (menu && menu.contains(e.target)) return;
        if (e.deltaY === 0) return;
        e.preventDefault();
        nav.scrollLeft += e.deltaY;
    }, { passive: false });
    // Scroll active artist to center on page load
    var active = nav.querySelector('a[style*="font-weight: bold"]');
    if (active) {
        nav.scrollLeft = active.offsetLeft - nav.offsetWidth / 2 + active.offsetWidth / 2;
    }
})();

/* Hamburger artist menu — toggle, outside-click, Escape */

function escapeHtml(str) {
    var div = document.createElement('div');
    div.appendChild(document.createTextNode(str));
    return div.innerHTML;
}

function toggleArtistMenu() {
    var menu = document.getElementById('artist-menu');
    if (!menu) return;
    menu.style.display = menu.style.display === 'none' ? 'block' : 'none';
}

function closeArtistMenu() {
    var menu = document.getElementById('artist-menu');
    if (menu) {
        menu.style.display = 'none';
        // Clear silent search state
        var highlighted = menu.querySelector('.artist-menu-item[style*="outline"]');
        if (highlighted) highlighted.style.outline = '';
    }
}

document.addEventListener('click', function (e) {
    var menu = document.getElementById('artist-menu');
    var btn = document.getElementById('hamburger-btn');
    if (!menu || menu.style.display === 'none') return;
    if (!menu.contains(e.target) && e.target !== btn && !btn.contains(e.target)) {
        closeArtistMenu();
    }
});

// Reusable drag-to-scroll
// opts.pageMode: scroll window instead of el.scrollLeft
// opts.xOnly: only scroll horizontally
// opts.allowLinks: allow drag to start on <a> elements (click suppressed if dragged)
var _activeDrag = null;
function _initDragScroll(el, opts) {
    var pageMode = opts && opts.pageMode;
    var xOnly = opts && opts.xOnly;
    var allowLinks = opts && opts.allowLinks;
    var state = { dragging: false, startX: 0, startY: 0, savedX: 0, savedY: 0, moved: false };

    el.addEventListener('mousedown', function(e) {
        if (e.button !== 0 || _activeDrag) return;
        if (e.target.closest('input, textarea, select, [contenteditable]')) return;
        if (!allowLinks && e.target.closest('a, button, [onclick]')) return;
        state.dragging = true;
        state.moved = false;
        state.startX = e.clientX;
        state.startY = e.clientY;
        state.savedX = pageMode ? window.scrollX : el.scrollLeft;
        state.savedY = pageMode ? window.scrollY : 0;
        _activeDrag = state;
        document.body.style.cursor = 'grabbing';
        document.body.style.userSelect = 'none';
        e.preventDefault();
    });

    document.addEventListener('mousemove', function(e) {
        if (_activeDrag !== state || !state.dragging) return;
        var dx = e.clientX - state.startX;
        var dy = e.clientY - state.startY;
        if (!state.moved && Math.abs(dx) < 4 && Math.abs(dy) < 4) return;
        state.moved = true;
        if (pageMode) {
            window.scrollTo(state.savedX - dx, xOnly ? window.scrollY : state.savedY - dy);
        } else {
            el.scrollLeft = state.savedX - dx;
        }
    });

    document.addEventListener('mouseup', function() {
        if (_activeDrag !== state || !state.dragging) return;
        state.dragging = false;
        _activeDrag = null;
        document.body.style.cursor = '';
        document.body.style.userSelect = '';
        if (state.moved) {
            el.addEventListener('click', function suppress(e) {
                e.preventDefault();
                e.stopPropagation();
                el.removeEventListener('click', suppress, true);
            }, true);
        }
    });

    window.addEventListener('blur', function() {
        if (_activeDrag === state && state.dragging) {
            state.dragging = false;
            _activeDrag = null;
            document.body.style.cursor = '';
            document.body.style.userSelect = '';
        }
    });
}

// Artist bottom nav: drag to scroll its own scrollLeft
(function() {
    var nav = document.querySelector('.artist-nav');
    if (nav) _initDragScroll(nav, { allowLinks: true });
})();

// Top navbar: drag to scroll its own scrollLeft
(function() {
    var topNav = document.querySelector('nav');
    if (topNav) _initDragScroll(topNav, { allowLinks: true });
})();

// Silent search in artist hamburger menu
(function() {
    var _searchBuf = '';
    var _searchTimer = null;
    var _lastHighlight = null;

    document.addEventListener('keydown', function(e) {
        var menu = document.getElementById('artist-menu');
        if (!menu || menu.style.display === 'none') return;
        // Ignore if user is typing in an input/textarea/select
        var tag = (e.target.tagName || '').toLowerCase();
        if (tag === 'input' || tag === 'textarea' || tag === 'select') return;
        // Only single printable characters
        if (e.key.length !== 1 || e.ctrlKey || e.metaKey || e.altKey) return;

        e.preventDefault();
        _searchBuf += foldAccents(e.key).toLowerCase();
        clearTimeout(_searchTimer);
        _searchTimer = setTimeout(function() { _searchBuf = ''; }, 800);

        // Find first matching artist link
        var items = menu.querySelectorAll('.artist-menu-item');
        var match = null;
        for (var i = 0; i < items.length; i++) {
            if (foldAccents(items[i].textContent.trim()).toLowerCase().indexOf(_searchBuf) === 0) {
                match = items[i];
                break;
            }
        }
        if (match) {
            // Remove previous highlight
            if (_lastHighlight) _lastHighlight.style.outline = '';
            // Scroll into view and highlight
            match.scrollIntoView({ block: 'nearest' });
            match.style.outline = '0.125rem solid var(--navbar-active, #fff)';
            _lastHighlight = match;
        }
    });
})();

/* Format UTC dates to local 12h time for changelog and similar elements */
function formatUtcDates(root) {
    (root || document).querySelectorAll('.changelog-date').forEach(function(td) {
        var utc = td.dataset.utc;
        if (!utc) return;
        // Treat designator-less timestamps (e.g. trigger-written
        // "2026-06-22T13:15:28") as UTC; without a 'Z'/offset the browser
        // would parse them as local time and skip the timezone conversion.
        if (/\d{2}:\d{2}/.test(utc) && !/[zZ]|[+-]\d{2}:?\d{2}$/.test(utc)) {
            utc = utc + 'Z';
        }
        var d = new Date(utc);
        if (isNaN(d)) return;
        var pad = function(n) { return n < 10 ? '0' + n : n; };
        var h = d.getHours();
        var ampm = h >= 12 ? 'PM' : 'AM';
        h = h % 12 || 12;
        td.textContent = d.getFullYear() + '-' + pad(d.getMonth() + 1) + '-' + pad(d.getDate())
            + '  ' + pad(h) + ':' + pad(d.getMinutes()) + ' ' + ampm;
    });
}
formatUtcDates();

/* Date formatting helpers */

/**
 * Apply yyyy-mm-dd auto-formatting to a text input.
 * Strips non-digits, auto-inserts hyphens, caps at 10 chars.
 */
function _setupDateGuide(input, pattern) {
    /**
     * Add a persistent format guide behind a date input.
     * Uses a wrapper span that inherits the input's layout properties.
     */
    var wrapper = document.createElement('span');
    wrapper.style.cssText = 'position:relative; display:inline-block;';
    // Inherit width from input if set, otherwise use flex
    var inputWidth = input.style.width;
    if (inputWidth) {
        wrapper.style.width = inputWidth;
        input.style.width = '100%';
    }
    // Inherit flex properties
    var inputFlex = input.style.flex;
    if (inputFlex) {
        wrapper.style.flex = inputFlex;
        input.style.flex = '';
    }
    if (input.classList.contains('flex-1')) {
        input.classList.remove('flex-1');
        wrapper.style.flex = '1';
    }

    var guide = document.createElement('input');
    guide.type = 'text';
    guide.value = pattern;
    guide.disabled = true;
    guide.tabIndex = -1;
    guide.style.cssText = 'position:absolute; left:0; top:0; width:100%; height:100%; box-sizing:border-box; pointer-events:none; background:transparent !important; border:transparent; color:var(--text-secondary); opacity:0.4; margin:0;';

    if (input.parentNode) {
        input.parentNode.insertBefore(wrapper, input);
        wrapper.appendChild(guide);
        wrapper.appendChild(input);
    } else {
        wrapper.appendChild(guide);
        wrapper.appendChild(input);
        input._dateWrapper = wrapper;
    }

    // Clone exact box model from real input after layout
    function syncGuide() {
        // A hidden input (e.g. inside a closed modal) measures 0 tall; wait until it's shown.
        if (!input.offsetHeight) return;
        var cs = getComputedStyle(input);
        guide.style.padding = cs.padding;
        guide.style.font = cs.font;
        guide.style.letterSpacing = cs.letterSpacing;
        guide.style.borderWidth = cs.borderWidth;
        guide.style.borderStyle = 'solid';
        guide.style.borderColor = 'transparent';
        // Match the input's own height, not the wrapper's — the wrapper also
        // contains the input's bottom margin, which would make a height:100%
        // guide taller and (since inputs vertically center text) push the
        // pattern below the real placeholder.
        guide.style.height = input.offsetHeight + 'px';
    }
    requestAnimationFrame(syncGuide);
    if (window.ResizeObserver) new ResizeObserver(syncGuide).observe(input);

    function updateGuide() {
        var v = input.value;
        if (!v) { guide.value = pattern; return; }
        var visible = '';
        for (var i = 0; i < pattern.length; i++) {
            visible += i < v.length ? ' ' : pattern[i];
        }
        guide.value = visible;
    }

    return updateGuide;
}

// True only for a real YYYY-MM-DD calendar date (rejects 2023-13-40, 2021-02-30, etc.)
function isRealDate(str) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(str)) return false;
    var parts = str.split('-');
    var y = +parts[0], m = +parts[1], d = +parts[2];
    var dt = new Date(y, m - 1, d);
    return dt.getFullYear() === y && dt.getMonth() === m - 1 && dt.getDate() === d;
}

function applyDateFormat(input) {
    if (input._dateFormatApplied) return;
    input._dateFormatApplied = true;
    input.type = 'text';
    // The guide overlay already shows the yyyy-mm-dd format; a placeholder too
    // renders it twice. Clear it (also drops any template-set placeholder).
    input.placeholder = '';
    input.maxLength = 10;
    input.setAttribute('inputmode', 'numeric');
    input.style.fontFamily = 'monospace';

    var updateGuide = _setupDateGuide(input, 'yyyy-mm-dd');

    // The field is modelled as up to 8 digits; the dashes are structural and
    // can never be typed, deleted, selected past, or landed on — every edit is
    // expressed in digit-space, so `.value` stays a clean YYYY-MM-DD string.
    function fmt(d) {
        var s = d.slice(0, 4);
        if (d.length > 4) s += '-' + d.slice(4, 6);
        if (d.length > 6) s += '-' + d.slice(6, 8);
        return s;
    }
    // How many digits sit to the left of char offset `off` in `value`.
    function digIdxAt(value, off) {
        return (value.slice(0, off).match(/[0-9]/g) || []).length;
    }
    // Char offset for a caret sitting after `k` digits, glued to the right of
    // any dash that follows so the next keystroke lands in the next group.
    function caretChar(F, k) {
        if (k <= 0) return 0;
        var seen = 0;
        for (var i = 0; i < F.length; i++) {
            if (/[0-9]/.test(F[i])) {
                seen++;
                if (seen === k) {
                    var off = i + 1;
                    if (F[off] === '-') off++;
                    return off;
                }
            }
        }
        return F.length;
    }
    function commit(d, caretDigits) {
        d = d.replace(/[^0-9]/g, '').slice(0, 8);
        var F = fmt(d);
        input.value = F;
        input.style.borderColor = '';
        var c = caretChar(F, Math.max(0, Math.min(caretDigits, d.length)));
        try { input.setSelectionRange(c, c); } catch (e) {}
        updateGuide();
    }

    input.addEventListener('beforeinput', function(e) {
        var t = e.inputType || '';
        var val = this.value;
        var ds = digIdxAt(val, this.selectionStart);
        var de = digIdxAt(val, this.selectionEnd);
        var digits = val.replace(/[^0-9]/g, '');
        var isDelete = t.indexOf('delete') === 0;
        var isInsert = t.indexOf('insert') === 0 || (!isDelete && e.data != null);

        if (isInsert) {
            e.preventDefault();
            var text = e.data;
            if (text == null && e.dataTransfer) text = e.dataTransfer.getData('text');
            text = (text || '').replace(/[^0-9]/g, '');
            commit(digits.slice(0, ds) + text + digits.slice(de), ds + text.length);
        } else if (isDelete) {
            e.preventDefault();
            if (ds !== de) {
                commit(digits.slice(0, ds) + digits.slice(de), ds);
            } else if (t.indexOf('Forward') >= 0) {
                commit(digits.slice(0, ds) + digits.slice(ds + 1), ds);
            } else {
                commit(digits.slice(0, Math.max(0, ds - 1)) + digits.slice(ds), Math.max(0, ds - 1));
            }
        }
    });

    // Keep caret movement in digit-space so arrows/Home/End hop over the dashes.
    input.addEventListener('keydown', function(e) {
        if (e.metaKey || e.ctrlKey || e.altKey || e.shiftKey) return;
        var val = this.value;
        if (e.key === 'ArrowLeft' && this.selectionStart === this.selectionEnd) {
            e.preventDefault();
            var k = digIdxAt(val, this.selectionStart);
            var c = caretChar(val, Math.max(0, k - 1));
            this.setSelectionRange(c, c);
        } else if (e.key === 'ArrowRight' && this.selectionStart === this.selectionEnd) {
            e.preventDefault();
            var k2 = digIdxAt(val, this.selectionStart);
            var len = val.replace(/[^0-9]/g, '').length;
            var c2 = caretChar(val, Math.min(len, k2 + 1));
            this.setSelectionRange(c2, c2);
        } else if (e.key === 'Home') {
            e.preventDefault();
            this.setSelectionRange(0, 0);
        } else if (e.key === 'End') {
            e.preventDefault();
            this.setSelectionRange(val.length, val.length);
        }
    });

    // Fallback for programmatic value sets (other code does
    // `el.value = '2023-06-13'; el.dispatchEvent(new Event('input'))`) and any
    // path that bypasses beforeinput — reformat idempotently.
    input.addEventListener('input', function() {
        var val = this.value;
        var f = fmt(val.replace(/[^0-9]/g, '').slice(0, 8));
        if (f !== val) {
            var k = digIdxAt(val, this.selectionStart);
            this.value = f;
            var c = caretChar(f, Math.min(k, f.replace(/[^0-9]/g, '').length));
            try { this.setSelectionRange(c, c); } catch (e) {}
        }
        this.style.borderColor = '';
        updateGuide();
    });

    updateGuide();
}

/**
 * Apply yyyy-mm-dd hh:mm auto-formatting to a text input.
 */
function applyDateTimeFormat(input) {
    if (input._dateFormatApplied) return;
    input._dateFormatApplied = true;
    input.type = 'text';
    // Guide overlay already shows the format; a placeholder too renders it twice.
    input.placeholder = '';
    input.maxLength = 16;
    input.style.fontFamily = 'monospace';

    var updateGuide = _setupDateGuide(input, 'YYYY-MM-DD HH:MM');

    input.addEventListener('input', function() {
        var raw = this.value;
        var pos = this.selectionStart;

        // Only auto-format when typing at the end (new input, not mid-edit)
        if (pos < raw.length) { updateGuide(); return; }

        var digitsBefore = (raw.slice(0, pos).match(/[0-9]/g) || []).length;
        var v = raw.replace(/[^0-9]/g, '');
        if (v.length > 4) v = v.slice(0, 4) + '-' + v.slice(4);
        if (v.length > 7) v = v.slice(0, 7) + '-' + v.slice(7);
        if (v.length > 10) v = v.slice(0, 10) + ' ' + v.slice(10);
        if (v.length > 13) v = v.slice(0, 13) + ':' + v.slice(13);
        if (v.length > 16) v = v.slice(0, 16);
        this.value = v;
        var newPos = 0;
        var count = 0;
        while (newPos < v.length && count < digitsBefore) {
            if (/[0-9]/.test(v[newPos])) count++;
            newPos++;
        }
        this.setSelectionRange(newPos, newPos);
        updateGuide();
    });

    updateGuide();
}

// Auto-apply to all date/datetime inputs
document.addEventListener('DOMContentLoaded', function() {
    document.querySelectorAll('[data-date-format]').forEach(applyDateFormat);
    document.querySelectorAll('[data-datetime-format]').forEach(applyDateTimeFormat);
});

/* HTMX after-settle handlers */
document.addEventListener('htmx:afterSettle', function(e) {
    var root = e.detail.target || e.detail.elt;
    root.querySelectorAll('[data-date-format]').forEach(applyDateFormat);
    root.querySelectorAll('[data-datetime-format]').forEach(applyDateTimeFormat);
    formatUtcDates(root);

    // Update artist navbar active indicator after HTMX navigation
    var header = root.querySelector('[data-current-artist-id]');
    if (header) {
        var activeId = header.dataset.currentArtistId;
        document.querySelectorAll('[data-artist-id]').forEach(function(link) {
            if (link.dataset.artistId === activeId) {
                link.style.fontWeight = 'bold';
                link.style.borderBottom = '0.125rem solid var(--artist-button-text)';
            } else {
                link.style.fontWeight = '';
                link.style.borderBottom = '';
            }
        });
        // Re-apply the saved rated/unrated filter after artist navigation
        if (typeof _applyArtistRatingFilter === 'function') _applyArtistRatingFilter();
    }

    // Restore album/subunit collapse state after content swap
    if (typeof _restoreCollapseState === 'function') _restoreCollapseState();
});

// Force repaint on row after HTMX outerHTML swap to fix collapsed borders
document.addEventListener('htmx:afterSettle', function(e) {
    var elt = e.detail.elt;
    if (!elt) return;
    var cell = (elt.id && elt.id.startsWith('rating-')) ? elt
             : elt.querySelector('[id^="rating-"]');
    if (cell) {
        var row = cell.closest('tr');
        if (row && row.style.display !== 'none') {
            row.style.display = 'none'; row.offsetHeight; row.style.display = '';
        }
    }
});

/* Navigation and highlighting */

function navigateToCell(cell, direction) {
    const row = cell.parentElement;
    const colIndex = Array.from(row.children).indexOf(cell);

    if (direction === 'up' || direction === 'down') {
        let targetRow = direction === 'down' ? row.nextElementSibling : row.previousElementSibling;
        while (targetRow) {
            const targetCell = targetRow.children[colIndex];
            if (targetCell && targetCell.getAttribute('onclick')) {
                highlightRow(targetRow, true);
                targetCell.click();
                return;
            }
            targetRow = direction === 'down' ? targetRow.nextElementSibling : targetRow.previousElementSibling;
        }
    } else {
        let sibling = direction === 'right' ? cell.nextElementSibling : cell.previousElementSibling;
        while (sibling) {
            if (sibling.getAttribute('onclick')) {
                highlightRow(sibling.closest('tr'), true);
                sibling.click();
                return;
            }
            sibling = direction === 'right' ? sibling.nextElementSibling : sibling.previousElementSibling;
        }
    }
}

function highlightRow(tr, fast) {
    if (!tr || tr.tagName !== 'TR') return;
    var cls = fast ? 'highlight-glow-fast' : 'highlight-glow';
    tr.classList.remove('highlight-glow', 'highlight-glow-fast');
    void tr.offsetWidth;
    tr.classList.add(cls);
    tr.addEventListener('animationend', function() {
        tr.classList.remove(cls);
    }, { once: true });
}

// Highlight row when navigating via hash fragment (search jump)
(function() {
    function highlightHash() {
        var hash = location.hash;
        if (!hash) return;
        var el = document.getElementById(hash.slice(1));
        var songMatch = hash.match(/^#song-(\d+)$/);
        if (!el) {
            // Filtered out server-side: reload asking the artist page to include this song.
            if (songMatch && location.pathname.indexOf('/artists/') === 0) {
                var params = new URLSearchParams(location.search);
                if (params.get('song') !== songMatch[1]) {
                    params.set('song', songMatch[1]);
                    location.replace(location.pathname + '?' + params.toString() + hash);
                }
            }
            return;
        }
        if (typeof _applyArtistRatingFilter === 'function') _applyArtistRatingFilter();
        // Expand collapsed parent sections so the element is visible
        if (el.style.display === 'none') {
            // Expand child section if song is inside one
            var childClass = Array.from(el.classList).find(function(c) { return c.indexOf('child-row-') === 0; });
            if (childClass) {
                var childId = childClass.replace('child-row-', '');
                if (typeof _expandRows === 'function') _expandRows('child-row', childId);
                var state = (typeof _getCollapsed === 'function') ? _getCollapsed() : {};
                delete state['child-' + childId];
                if (typeof _saveCollapsed === 'function') _saveCollapsed(state);
            }
            // Expand album section if song is inside one
            var albumClass = Array.from(el.classList).find(function(c) { return c.indexOf('album-row-') === 0; });
            if (albumClass) {
                var albumId = albumClass.replace('album-row-', '');
                if (typeof _expandRows === 'function') _expandRows('album-row', albumId);
                var state2 = (typeof _getCollapsed === 'function') ? _getCollapsed() : {};
                delete state2['album-' + albumId];
                if (typeof _saveCollapsed === 'function') _saveCollapsed(state2);
            }
        }
        el.scrollIntoView({ block: 'center', behavior: 'smooth' });
        highlightRow(el);
    }
    // Run once the DOM is parsed — deferred so it fires after the inline
    // collapse-state restore (also a DOMContentLoaded handler), which can hide the
    // target row. Don't gate this on `load`: on mobile that event waits on slow
    // album-art images and can effectively never fire, leaving hash links from
    // search unable to expand/scroll to their song. `load` stays as a late backstop.
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', function() { setTimeout(highlightHash, 0); });
    } else {
        setTimeout(highlightHash, 0);
    }
    window.addEventListener('load', highlightHash);
    window.addEventListener('hashchange', highlightHash);
})();

// Re-stripe visible table rows to maintain alternating background
function restripeTable(table) {
    if (!table) return;
    table.querySelectorAll('tbody tr').forEach(function (row, i) {
        row.style.backgroundColor = i % 2 === 1 ? 'var(--row-alternate)' : '';
    });
}

// Subunit expand/collapse toggle on stats pages
document.addEventListener('click', function (e) {
    const btn = e.target.closest('.expand-btn');
    if (!btn) return;
    e.stopPropagation();
    const artistId = btn.dataset.artistId;
    if (btn.dataset.expanded === 'true') {
        document.querySelectorAll('[data-subunit-for="' + artistId + '"]').forEach(function (row) {
            row.remove();
        });
        btn.dataset.expanded = 'false';
        btn.classList.remove('expanded');
        restripeTable(btn.closest('table'));
    } else {
        fetch(btn.dataset.url)
            .then(function (r) { return r.text(); })
            .then(function (html) {
                btn.closest('tr').insertAdjacentHTML('afterend', html);
                btn.dataset.expanded = 'true';
                btn.classList.add('expanded');
                restripeTable(btn.closest('table'));
                var sel = document.getElementById('stat-mode');
                if (sel) switchStatMode(sel.value);
            });
    }
});

function handleSubscribeToggle(cb, artistId) {
    if (cb.checked) {
        fetch('/artist/' + artistId + '/unrated-count')
            .then(function(r) { return r.json(); })
            .then(function(data) {
                if (data.unrated === 0) {
                    doSubscribe(cb, artistId);
                } else {
                    showSubscribeConfirm(cb, artistId, data);
                }
            })
            .catch(function() { doSubscribe(cb, artistId); });
    } else {
        doSubscribe(cb, artistId);
    }
}

function doSubscribe(cb, artistId) {
    fetch('/artist/' + artistId + '/subscribe', {method: 'POST', headers: _csrfHeaders()})
        .then(function(r) { if (!r.ok) cb.checked = !cb.checked; });
}

// Shows the slim artist bar once the full artist header has scrolled under the navbar (desktop only).
(function() {
    var raf = 0;
    function update() {
        raf = 0;
        var hdr = document.getElementById('artist-header');
        var nav = document.querySelector('body > nav');
        var stuck = !!(hdr && document.getElementById('artist-slim-bar') && window.innerWidth > 768 &&
            hdr.getBoundingClientRect().bottom < (nav ? nav.offsetHeight : 0));
        document.body.classList.toggle('artist-bar-stuck', stuck);
    }
    function schedule() { if (!raf) raf = requestAnimationFrame(update); }
    window.addEventListener('scroll', schedule, {passive: true});
    window.addEventListener('resize', schedule);
    document.addEventListener('htmx:afterSwap', schedule);
    document.addEventListener('DOMContentLoaded', schedule);
})();

// Build a Spotify playlist of every unrated song currently on the page, in the
// exact top-to-bottom order the rows are rendered (data-my-rated="0" = unrated).
function createArtistPlaylist(artistId, btn) {
    var rows = document.querySelectorAll('tr[data-song-id][data-my-rated="0"]');
    var ids = [];
    var seen = {};
    rows.forEach(function(row) {
        var sid = row.getAttribute('data-song-id');
        if (sid && !seen[sid]) { seen[sid] = true; ids.push(sid); }
    });
    if (!ids.length) { showToast('No unrated songs to add.'); return; }
    if (btn) { btn.disabled = true; }
    fetch('/artist/' + artistId + '/create-playlist',
          {method: 'POST', headers: _csrfJson(), body: JSON.stringify({song_ids: ids})})
        .then(function(r) { return r.json().then(function(d) { return {ok: r.ok, data: d}; }); })
        .then(function(res) {
            var d = res.data || {};
            if (!res.ok || d.error) {
                if (d.error === 'not_connected') {
                    showConfirm(
                        'Connect Spotify',
                        'You need to log in with Spotify (OAuth) before creating playlists. Connect your account on your profile page.',
                        function() { window.location = '/profile'; },
                        'Go to profile');
                } else if (d.error === 'no_tracks') {
                    showToast('No unrated songs have a Spotify link.');
                } else {
                    showToast('Could not create playlist: ' + (d.error || 'please try again.'));
                }
                return;
            }
            var msg = 'Playlist created (' + d.added + ' song' + (d.added === 1 ? '' : 's');
            if (d.skipped) { msg += ', ' + d.skipped + ' skipped — no Spotify link'; }
            msg += ')';
            showToast(msg);
            // Open in the Spotify desktop app (like song/album links) when the
            // user's "open in app" preference is on; else a web tab.
            if (d.open_in_app && d.app_uri) {
                window.location.href = d.app_uri;
            } else if (d.url) {
                window.open(d.url, '_blank', 'noopener');
            }
        })
        .catch(function() { showToast('Could not create playlist. Try again.'); })
        .finally(function() { if (btn) { btn.disabled = false; } });
}

function showSubscribeConfirm(cb, artistId, data) {
    var existing = document.getElementById('subscribe-confirm-modal');
    if (existing) existing.remove();

    var overlay = document.createElement('div');
    overlay.id = 'subscribe-confirm-modal';
    overlay.className = 'fixed inset-0 flex items-center justify-center';
    overlay.style.cssText = 'background:rgba(0,0,0,0.5);z-index:100;';
    overlay.onclick = function(e) {
        if (e.target === overlay) { cb.checked = false; overlay.remove(); }
    };

    var box = document.createElement('div');
    box.className = 'bg-secondary-bg border border-border rounded-lg p-6';
    box.style.cssText = 'width:23.75rem;max-width:90vw;';

    var title = document.createElement('h3');
    title.className = 'text-lg font-bold mb-2 text-primary-text';
    title.textContent = 'Subscribe';

    var msg = document.createElement('p');
    msg.className = 'text-sm mb-4 text-secondary-text';
    msg.style.whiteSpace = 'pre-line';
    msg.textContent = 'You have ' + data.unrated + ' unrated song' + (data.unrated !== 1 ? 's' : '') + ' out of ' + data.total + ' (with current filters).\nAre you sure you want to subscribe?';

    var btnRow = document.createElement('div');
    btnRow.className = 'flex gap-3 justify-end';

    var cancelBtn = document.createElement('button');
    cancelBtn.className = 'px-4 py-2 rounded text-sm text-primary-text';
    cancelBtn.style.backgroundColor = 'var(--button-secondary)';
    cancelBtn.textContent = 'Cancel';
    cancelBtn.onclick = function() { cb.checked = false; overlay.remove(); };

    var confirmBtn = document.createElement('button');
    confirmBtn.className = 'px-4 py-2 rounded text-sm text-white';
    confirmBtn.style.backgroundColor = 'var(--link, #2563EB)';
    confirmBtn.textContent = 'Subscribe';
    confirmBtn.onclick = function() { overlay.remove(); doSubscribe(cb, artistId); };

    btnRow.appendChild(cancelBtn);
    btnRow.appendChild(confirmBtn);
    box.appendChild(title);
    box.appendChild(msg);
    box.appendChild(btnRow);
    overlay.appendChild(box);
    document.body.appendChild(overlay);
    confirmBtn.focus();

    overlay.addEventListener('keydown', function(e) {
        if (e.key === 'Enter') { e.preventDefault(); confirmBtn.click(); }
        else if (e.key === 'Escape') { e.preventDefault(); cancelBtn.click(); }
    });
}

/* Replace a UTC ISO "(until ...Z)" in a rate-limit message with the viewer's
   local time. Falls back to the original (UTC) string if parsing fails, so a
   server message is always readable even before this runs. */
function localizeCooldown(s) {
    if (!s) return s;
    return String(s).replace(
        /until (\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?Z)/g,
        function (_m, iso) {
            var d = new Date(iso);
            if (isNaN(d.getTime())) return 'until ' + iso;
            return 'until ' + d.toLocaleTimeString([], {hour: 'numeric', minute: '2-digit'});
        });
}

/* Pull-to-refresh (mobile) — reloads only if released while still pulled past the threshold */
(function() {
    var THRESHOLD = 70;   // px of (damped) pull needed to refresh
    var MAX_PULL = 110;
    var startY = null, startX = null, pull = 0, tracking = false, decided = false, indicator = null;

    function isMobileTouch() { return window.innerWidth <= 768; }

    // On mobile the page is a fixed shell and #main-content is the scroll region.
    function scroller() { return document.getElementById('main-content'); }

    // Only pulls that start in the scroll region, outside any scrolled panel or overlay inside it.
    function blockedTarget(el) {
        var main = scroller();
        if (!main || !main.contains(el)) return true;
        for (; el && el !== main; el = el.parentElement) {
            if (el.scrollTop > 0) return true;
            if (getComputedStyle(el).position === 'fixed') return true;
        }
        return false;
    }

    function ensureIndicator() {
        if (indicator) return indicator;
        indicator = document.createElement('div');
        indicator.className = 'fixed z-40 flex items-center justify-center rounded-full w-9 h-9 border border-border bg-secondary-bg text-primary-text pointer-events-none';
        indicator.style.cssText = 'left:50%; top:3.25rem; margin-left:-1.125rem; opacity:0; transform:translateY(-3rem);';
        indicator.innerHTML = '<span style="display:inline-block; font-size:1.125rem; line-height:1;">&#8595;</span>';
        document.body.appendChild(indicator);
        return indicator;
    }

    function render(animate) {
        var ind = ensureIndicator();
        var arrow = ind.firstChild;
        ind.style.transition = animate ? 'transform 0.2s ease, opacity 0.2s ease' : 'none';
        ind.style.transform = 'translateY(' + (pull - 48) / 16 + 'rem)';
        ind.style.opacity = Math.min(pull / THRESHOLD, 1);
        arrow.style.transition = 'transform 0.15s ease';
        arrow.style.transform = pull >= THRESHOLD ? 'rotate(180deg)' : 'none';
    }

    function reset() {
        tracking = false; decided = false; startY = startX = null;
        if (pull > 0) { pull = 0; render(true); }
    }

    document.addEventListener('touchstart', function(e) {
        if (!isMobileTouch() || e.touches.length !== 1 || blockedTarget(e.target) || scroller().scrollTop > 0) return;
        startY = e.touches[0].clientY;
        startX = e.touches[0].clientX;
        tracking = true; decided = false; pull = 0;
    }, {passive: true});

    document.addEventListener('touchmove', function(e) {
        if (!tracking) return;
        var dy = e.touches[0].clientY - startY;
        var dx = e.touches[0].clientX - startX;
        if (!decided) {
            if (dx === 0 && dy === 0) return;
            // Decide on the first move: later moves stop being cancelable once the browser starts scrolling.
            if (Math.abs(dx) > Math.abs(dy) || dy <= 0) { reset(); return; }
            decided = true;
        }
        if (scroller().scrollTop > 0) { reset(); return; }
        if (e.cancelable) e.preventDefault();
        pull = Math.min(Math.max(dy, 0) * 0.5, MAX_PULL);
        render(false);
    }, {passive: false});

    function release() {
        if (!tracking) return;
        if (decided && pull >= THRESHOLD) {
            var ind = ensureIndicator();
            ind.firstChild.style.transform = 'none';
            ind.firstChild.innerHTML = '&#8635;';
            ind.firstChild.classList.add('animate-spin');
            tracking = false;
            location.reload();
            return;
        }
        reset();
    }
    document.addEventListener('touchend', release);
    document.addEventListener('touchcancel', function() { reset(); });
})();
