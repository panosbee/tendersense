/* Watchlist («Ακολουθώ») — items + feed κινήσεων (vanilla JS, χωρίς deps) */
(function () {
    'use strict';

    var KIND_LABEL = { authority: 'Φορέας', company: 'Εταιρεία', cpv: 'CPV' };
    var SOURCE_LABEL = { tender: 'Διαγωνισμός', signal: 'Σήμα', edge: 'Σχέση γράφου' };
    var SOURCE_ICON = { tender: '📋', signal: '📡', edge: '⛓️' };

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function fmtDate(iso) {
        if (!iso) return '';
        var d = new Date(iso);
        if (isNaN(d.getTime())) return '';
        return d.toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: '2-digit' }) +
            ' ' + d.toLocaleTimeString('el-GR', { hour: '2-digit', minute: '2-digit' });
    }

    function showError(msg) {
        var el = document.getElementById('wl-error');
        el.textContent = msg;
        el.classList.remove('hidden');
        setTimeout(function () { el.classList.add('hidden'); }, 6000);
    }

    function renderItems(data) {
        var host = document.getElementById('wl-items');
        var count = document.getElementById('wl-count');
        var items = (data && data.items) || [];
        count.textContent = items.length ? '(' + items.length + '/' + (data.max_items || 50) + ')' : '';
        if (!items.length) {
            host.innerHTML = '<div class="text-slate-400 text-sm py-3 bg-white border border-dashed border-slate-200 rounded-xl text-center">' +
                'Δεν ακολουθείς ακόμη κάτι. Πρόσθεσε έναν φορέα, μια εταιρεία ή ένα CPV πάνω ☝️</div>';
            return;
        }
        host.innerHTML = items.map(function (it) {
            return '<div class="wl-card bg-white border border-slate-200 rounded-xl px-4 py-3 flex items-center gap-3">' +
                '<span class="text-xs font-semibold bg-slate-100 text-slate-600 rounded-full px-2 py-0.5 flex-none">' +
                esc(KIND_LABEL[it.kind] || it.kind) + '</span>' +
                '<span class="font-medium text-slate-800 truncate">' + esc(it.label) + '</span>' +
                '<span class="text-xs text-slate-400 truncate hidden sm:inline">' + esc(it.key) + '</span>' +
                '<span class="text-xs text-slate-400 ml-auto flex-none" title="Από πότε">' +
                esc(fmtDate(it.created_at)) + '</span>' +
                '<button type="button" data-del="' + esc(it.id) + '" title="Σταμάτα να το ακολουθείς" ' +
                'class="text-slate-300 hover:text-rose-600 text-lg leading-none flex-none">×</button>' +
                '</div>';
        }).join('');
        host.querySelectorAll('button[data-del]').forEach(function (b) {
            b.addEventListener('click', function () { removeItem(b.getAttribute('data-del')); });
        });
    }

    function renderFeed(data) {
        var host = document.getElementById('wl-feed');
        var chip = document.getElementById('wl-unread-chip');
        var unread = (data && data.unread) || 0;
        if (unread > 0) {
            chip.textContent = unread + ' νέα';
            chip.classList.remove('hidden');
        } else {
            chip.classList.add('hidden');
        }
        var items = (data && data.items) || [];
        if (!items.length) {
            host.innerHTML = '<div class="text-slate-400 text-sm py-3 bg-white border border-dashed border-slate-200 rounded-xl text-center">' +
                'Καμία κίνηση ακόμη. Μόλις κάτι κινηθεί γύρω από ό,τι ακολουθείς, θα εμφανιστεί εδώ.</div>';
            return;
        }
        host.innerHTML = items.map(function (e) {
            var when = e.ts || e.created_at;
            var url = e.url || '#';
            var sub = e.subtitle ? '<div class="text-xs text-slate-500 mt-0.5 truncate">' + esc(e.subtitle) + '</div>' : '';
            return '<div class="wl-card bg-white border border-slate-200 rounded-xl px-4 py-3 flex gap-3' +
                (e.read ? '' : ' border-l-4 border-l-indigo-500') + '">' +
                '<span class="text-lg flex-none" title="' + esc(SOURCE_LABEL[e.source] || e.source) + '">' +
                (SOURCE_ICON[e.source] || '•') + '</span>' +
                '<div class="min-w-0 flex-1">' +
                '<a href="' + esc(url) + '" class="font-medium text-slate-800 hover:text-indigo-700 block truncate" title="' + esc(e.title) + '">' +
                esc(e.title || '(χωρίς τίτλο)') + '</a>' + sub +
                '<div class="text-[11px] text-slate-400 mt-1 flex gap-2 items-center flex-wrap">' +
                '<span>' + esc(SOURCE_LABEL[e.source] || e.source) + ' · ' + esc(fmtDate(when)) + '</span>' +
                '</div></div>' +
                (!e.read
                    ? '<button type="button" data-read="' + esc(e.id) + '" title="Σήμανε ως διαβασμένο" ' +
                      'class="text-slate-300 hover:text-indigo-600 text-sm flex-none self-start">✓</button>'
                    : '') +
                '</div>';
        }).join('');
        host.querySelectorAll('button[data-read]').forEach(function (b) {
            b.addEventListener('click', function () { markRead([b.getAttribute('data-read')]); });
        });
        // Μόλις τα δει, σβήνει το sidebar badge στην επόμενη φόρτιση — εδώ
        // ενημερώνουμε το cache ώστε το badge να πέσει ΑΜΕΣΑ.
        try {
            var cached = JSON.parse(sessionStorage.getItem('ts_nav_badges') || 'null');
            if (cached && cached.data) {
                cached.data.watchlist_unread = unread;
                sessionStorage.setItem('ts_nav_badges', JSON.stringify(cached));
            }
        } catch (err) { /* ignore */ }
    }

    function loadItems() {
        tsApi('/api/watchlist').then(renderItems).catch(function (e) { showError(e.message); });
    }

    function loadFeed() {
        var unreadOnly = document.getElementById('wl-unread-only').checked;
        var q = '/api/watchlist/feed?limit=50' + (unreadOnly ? '&unread_only=true' : '');
        tsApi(q).then(renderFeed).catch(function (e) { showError(e.message); });
    }

    function addItem(kind, name) {
        var btn = document.getElementById('wl-add-btn');
        btn.disabled = true;
        tsApi('/api/watchlist', { method: 'POST', body: { kind: kind, name: name } })
            .then(function (res) {
                document.getElementById('wl-name').value = '';
                loadItems();
                loadFeed();
                if (res && res.item && res.item.label) {
                    var t = document.createElement('div');
                    t.className = 'fixed bottom-5 left-1/2 -translate-x-1/2 bg-slate-900 text-white text-sm rounded-lg px-4 py-2 z-50';
                    t.textContent = res.created ? 'Ακολουθείς: ' + res.item.label : 'Το ακολουθούσες ήδη: ' + res.item.label;
                    document.body.appendChild(t);
                    setTimeout(function () { t.remove(); }, 3500);
                }
            })
            .catch(function (e) { showError(e.message); })
            .finally(function () { btn.disabled = false; });
    }

    function removeItem(id) {
        tsApi('/api/watchlist/' + encodeURIComponent(id), { method: 'DELETE' })
            .then(function () { loadItems(); loadFeed(); })
            .catch(function (e) { showError(e.message); });
    }

    function markRead(ids) {
        tsApi('/api/watchlist/feed/read', { method: 'POST', body: { ids: ids } })
            .then(function () { loadFeed(); })
            .catch(function (e) { showError(e.message); });
    }

    document.getElementById('wl-add-form').addEventListener('submit', function (e) {
        e.preventDefault();
        var name = document.getElementById('wl-name').value.trim();
        if (name.length < 3) { showError('Γράψε τουλάχιστον 3 χαρακτήρες.'); return; }
        addItem(document.getElementById('wl-kind').value, name);
    });
    document.getElementById('wl-unread-only').addEventListener('change', loadFeed);
    document.getElementById('wl-read-all').addEventListener('click', function () {
        tsApi('/api/watchlist/feed/read', { method: 'POST', body: { all: true } })
            .then(function () { loadFeed(); })
            .catch(function (e) { showError(e.message); });
    });

    loadItems();
    loadFeed();
})();
