/* Admin — audited impersonation UI (admin token in localStorage). */
(function () {
    'use strict';

    var state = { user: null, token: null, host: null, busy: false };

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function status(msg, ok) {
        var e = el('imp-status');
        if (!e) return;
        e.textContent = msg || '';
        e.className = 'text-sm rounded-lg p-3 ' + (ok
            ? 'bg-emerald-50 border border-emerald-200 text-emerald-800'
            : 'bg-rose-50 border border-rose-200 text-rose-800');
        if (msg) e.classList.remove('hidden'); else e.classList.add('hidden');
    }

    async function loadMe() {
        try {
            var me = await tsApi('/api/auth/me');
            if (!me || !me.is_admin) { window.location.href = '/'; return false; }
            return true;
        } catch (e) {
            if (e && e.upgradeRequired) return false;
            window.location.href = '/';
            return false;
        }
    }

    async function search() {
        var q = (el('imp-q').value || '').trim();
        var host = el('imp-users');
        host.innerHTML = '<div class="text-slate-400">Αναζήτηση…</div>';
        try {
            var d = await tsApi('/api/admin/users?limit=20&q=' + encodeURIComponent(q));
            var items = d.items || [];
            if (!items.length) {
                host.innerHTML = '<div class="text-slate-400">Κανένας χρήστης.</div>';
                return;
            }
            host.innerHTML = '<div class="overflow-x-auto"><table class="w-full text-sm">' +
                '<thead class="bg-slate-100 text-xs uppercase text-slate-600"><tr>' +
                '<th class="text-left px-2 py-1.5">Email</th><th class="text-left px-2 py-1.5">Εταιρεία</th>' +
                '<th class="text-left px-2 py-1.5">Plan</th><th class="text-left px-2 py-1.5">ID</th>' +
                '<th class="text-right px-2 py-1.5"></th></tr></thead><tbody>' +
                items.map(function (u) {
                    var id = String(u._id || u.id || '');
                    return '<tr class="border-b border-slate-100">' +
                        '<td class="px-2 py-1.5">' + esc(u.email) + '</td>' +
                        '<td class="px-2 py-1.5">' + esc(u.company_name || '—') + '</td>' +
                        '<td class="px-2 py-1.5">' + esc(u.plan || '—') + '</td>' +
                        '<td class="px-2 py-1.5 font-mono text-[10px]">' + esc(id) + '</td>' +
                        '<td class="px-2 py-1.5 text-right"><button type="button" data-imp-user="' + esc(id) + '" ' +
                        'data-imp-email="' + esc(u.email || '') + '" ' +
                        'class="text-xs bg-indigo-600 text-white font-semibold px-2 py-1 rounded">Επιλογή</button></td>' +
                        '</tr>';
                }).join('') + '</tbody></table></div>';
        } catch (e) {
            host.innerHTML = '<div class="text-rose-600">' + esc(e.message || 'Σφάλμα') + '</div>';
        }
    }

    function selectUser(id, email) {
        state.user = { id: id, email: email };
        el('imp-selected').innerHTML = 'Επιλεγμένος: <b>' + esc(email) + '</b> ' +
            '<span class="text-[11px] text-slate-400">(' + esc(id) + ')</span>';
        updateCreate();
    }

    function updateCreate() {
        var r = (el('imp-reason').value || '').trim();
        el('imp-create').disabled = !(state.user && r.length >= 10) || state.busy;
    }

    async function createImpersonation() {
        if (!state.user || state.busy) return;
        var reason = (el('imp-reason').value || '').trim();
        if (reason.length < 10) { status('Το reason πρέπει να έχει ≥10 χαρακτήρες.', false); return; }
        state.busy = true;
        updateCreate();
        status('');
        try {
            var d = await tsApi('/api/admin/impersonate/' + encodeURIComponent(state.user.id), {
                method: 'POST', body: { reason: reason },
            });
            state.token = d.access_token;
            state.host = (d.target && d.target.host) || null;
            el('imp-token').value = d.access_token;
            var meta = 'Target: ' + ((d.target && d.target.email) || '—') +
                ' · Λήγει σε ' + d.expires_in + 's · Audit: ' + d.imp_id;
            if (state.host) meta += ' · Host: ' + state.host;
            el('imp-result-meta').textContent = meta;
            el('imp-result').classList.remove('hidden');
            var open = el('imp-open-host');
            if (state.host) {
                open.href = 'https://' + state.host;
                open.classList.remove('hidden');
            } else {
                open.classList.add('hidden');
            }
            status('Το impersonation δημιουργήθηκε. Αντέγραψε το token ΤΩΡΑ — δεν ξαναεμφανίζεται.', true);
            await loadList();
        } catch (e) {
            status(e.message || 'Αποτυχία impersonation', false);
        } finally {
            state.busy = false;
            updateCreate();
        }
    }

    async function copyToken() {
        if (!state.token) return;
        try {
            await navigator.clipboard.writeText(state.token);
            status('Token αντιγράφηκε. Χρησιμοποίησέ το μόνο στο target host.', true);
        } catch (e) {
            status('Copy απέτυχε — αντίγραψε χειροκίνητα από το πεδίο.', false);
        }
    }

    async function copyCommand() {
        if (!state.token) return;
        var cmd = "localStorage.setItem('ts_token', " + JSON.stringify(state.token) + "); location.reload();";
        try {
            await navigator.clipboard.writeText(cmd);
            status('Το setItem command αντιγράφηκε. Επικόλλησέ το στο Console του target host.', true);
        } catch (e) {
            status('Copy απέτυχε — αντίγραψε χειροκίνητα.', false);
        }
    }

    async function loadList() {
        var host = el('imp-list');
        try {
            var d = await tsApi('/api/admin/impersonations?limit=50');
            var items = d.items || [];
            if (!items.length) {
                host.innerHTML = '<div class="text-slate-400">Καμία ενέργεια ακόμα.</div>';
                return;
            }
            host.innerHTML = items.map(function (x) {
                var badge = x.revoked
                    ? '<span class="text-rose-600 font-semibold">revoked</span>'
                    : '<span class="text-emerald-700 font-semibold">active/expired</span>';
                return '<div class="border border-slate-200 rounded-lg p-2 flex items-start justify-between gap-2">' +
                    '<div class="min-w-0"><div class="text-sm"><b>' + esc(x.target_email || '—') + '</b> · ' + badge + '</div>' +
                    '<div class="text-[11px] text-slate-500">' + esc(x.reason || '') + '</div>' +
                    '<div class="text-[10px] text-slate-400">' + esc(x.created_at || '') +
                    ' · admin ' + esc(String(x.admin_id || '').slice(-6)) +
                    ' · first use: ' + esc(x.first_used_at || '—') + '</div></div>' +
                    (x.revoked ? '' : '<button type="button" data-imp-revoke="' + esc(x.imp_id) + '" ' +
                        'class="shrink-0 text-xs text-rose-600 border border-rose-200 rounded px-2 py-1">Revoke</button>') +
                    '</div>';
            }).join('');
        } catch (e) {
            host.innerHTML = '<div class="text-rose-600">' + esc(e.message || 'Σφάλμα') + '</div>';
        }
    }

    async function revoke(impId) {
        if (!impId || !confirm('Ανάκληση impersonation; Το token θα γίνει invalid αμέσως.')) return;
        try {
            await tsApi('/api/admin/impersonations/' + encodeURIComponent(impId) + '/revoke', { method: 'POST' });
            await loadList();
        } catch (e) {
            status(e.message || 'Αποτυχία ανάκλησης', false);
        }
    }

    function bind() {
        el('imp-search').addEventListener('click', search);
        el('imp-q').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); search(); }
        });
        el('imp-reason').addEventListener('input', updateCreate);
        el('imp-create').addEventListener('click', createImpersonation);
        el('imp-copy').addEventListener('click', copyToken);
        el('imp-copy-cmd').addEventListener('click', copyCommand);
        el('imp-refresh').addEventListener('click', loadList);
        el('imp-users').addEventListener('click', function (e) {
            var b = e.target.closest('[data-imp-user]');
            if (b) selectUser(b.getAttribute('data-imp-user'), b.getAttribute('data-imp-email'));
        });
        el('imp-list').addEventListener('click', function (e) {
            var b = e.target.closest('[data-imp-revoke]');
            if (b) revoke(b.getAttribute('data-imp-revoke'));
        });
        el('imp-logout').addEventListener('click', function () {
            if (window.tsLogout) window.tsLogout();
        });
    }

    document.addEventListener('DOMContentLoaded', async function () {
        if (!(await loadMe())) return;
        bind();
        await loadList();
    });
})();
