/* TenderSense OS — Developers page: API keys, webhooks, modules. */
(function () {
    'use strict';

    var KEY_SCOPES = ['read:events', 'read:projects', 'write:feedback',
        'write:actions'];
    var EVENTS = ['event.created', 'tender.published', 'contract.expiring',
        'approval.requested', 'payment.recorded', 'authority.feedback',
        'stage_transition', 'typed_action_proposal', 'payment',
        'contract_payment', 'bid_transition', 'contract_transition'];

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s).replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    // ── API KEYS ──────────────────────────────────────────────
    async function loadKeys() {
        try {
            var data = await tsApi('/api/v1/keys');
            var items = data.items || [];
            var box = el('dev-keys-list');
            if (!items.length) {
                box.innerHTML = '<p class="text-sm text-slate-400">Κανένα κλειδί ακόμα. Δημιουργήστε το πρώτο για να συνδέσετε το σύστημά σας.</p>';
                return;
            }
            box.innerHTML = items.map(function (k) {
                var revoked = !!k.revoked_at;
                return '<div class="flex items-center justify-between border border-slate-200 rounded-lg px-3 py-2">' +
                    '<div><span class="font-mono text-xs text-slate-700">' + esc(k.name || '') + '</span>' +
                    ' <span class="text-[11px] text-slate-400">(' + esc(k.key_prefix || '') + '… · ' +
                    (k.scopes || []).map(esc).join(', ') + ')</span>' +
                    (revoked ? ' <span class="text-[11px] px-1.5 py-0.5 rounded bg-rose-50 text-rose-600">ανακλημένο</span>' : '') +
                    '</div>' +
                    (revoked ? '' :
                        '<button data-revoke="' + esc(k.id) + '" class="dev-key-revoke text-xs text-rose-600 hover:underline">Ανάκληση</button>') +
                    '</div>';
            }).join('');
            box.querySelectorAll('.dev-key-revoke').forEach(function (b) {
                b.addEventListener('click', async function () {
                    if (!confirm('Ανάκληση κλειδιού; Τα συστήματα που το χρησιμοποιούν θα χάσουν πρόσβαση.')) return;
                    try {
                        await tsApi('/api/v1/keys/' + b.getAttribute('data-revoke'), { method: 'DELETE' });
                        loadKeys();
                    } catch (e) { alert(e.message); }
                });
            });
        } catch (e) {
            var msg = e.message || '';
            if (/403|forbidden|domain|οργανισμ/i.test(msg)) {
                msg = 'Τα API keys είναι διαθέσιμα μέσω του domain του οργανισμού σας.';
            }
            el('dev-keys-list').innerHTML = '<p class="text-sm text-slate-500">' + esc(msg) + '</p>';
        }
    }

    function bindKeyForm() {
        el('dev-key-new').addEventListener('click', function () {
            el('dev-key-form').classList.toggle('hidden');
        });
        el('dev-key-submit').addEventListener('click', async function () {
            var name = (el('dev-key-name').value || '').trim();
            var scopes = Array.prototype.map.call(
                document.querySelectorAll('.dev-key-scope:checked'),
                function (c) { return c.value; });
            var msg = el('dev-key-msg');
            if (!name || !scopes.length) {
                msg.textContent = 'Χρειάζεται όνομα και τουλάχιστον ένα scope.';
                msg.className = 'text-xs mt-2 text-rose-600';
                return;
            }
            try {
                var res = await tsApi('/api/v1/keys', { method: 'POST', body: { name: name, scopes: scopes } });
                el('dev-key-secret-value').textContent = res.secret || '';
                el('dev-key-secret').classList.remove('hidden');
                msg.textContent = 'Το κλειδί δημιουργήθηκε.';
                msg.className = 'text-xs mt-2 text-emerald-600';
                el('dev-key-name').value = '';
                loadKeys();
            } catch (e) {
                msg.textContent = e.message;
                msg.className = 'text-xs mt-2 text-rose-600';
            }
        });
    }

    // ── WEBHOOKS ─────────────────────────────────────────────
    function renderWhEvents() {
        el('dev-wh-events').innerHTML = EVENTS.map(function (e) {
            return '<label class="flex items-center gap-1"><input type="checkbox" class="dev-wh-event" value="' +
                e + '"> <code>' + e + '</code></label>';
        }).join('');
    }

    async function loadWebhooks() {
        try {
            var data = await tsApi('/api/v1/webhooks');
            var items = data.items || [];
            var box = el('dev-wh-list');
            if (!items.length) {
                box.innerHTML = '<p class="text-sm text-slate-400">Κανένα webhook. Καταχωρήστε URL για να λαμβάνετε γεγονότα αυτόματα.</p>';
                return;
            }
            box.innerHTML = items.map(function (w) {
                return '<div class="flex items-center justify-between border border-slate-200 rounded-lg px-3 py-2">' +
                    '<div class="min-w-0"><span class="font-mono text-xs text-slate-700 break-all">' + esc(w.url || '') + '</span>' +
                    '<div class="text-[11px] text-slate-400">' + (w.events || []).map(esc).join(', ') + '</div></div>' +
                    '<button data-del="' + esc(w.id) + '" class="dev-wh-del text-xs text-rose-600 hover:underline flex-none ml-2">Διαγραφή</button>' +
                    '</div>';
            }).join('');
            box.querySelectorAll('.dev-wh-del').forEach(function (b) {
                b.addEventListener('click', async function () {
                    if (!confirm('Διαγραφή webhook;')) return;
                    try {
                        await tsApi('/api/v1/webhooks/' + b.getAttribute('data-del'), { method: 'DELETE' });
                        loadWebhooks();
                    } catch (e) { alert(e.message); }
                });
            });
        } catch (e) {
            el('dev-wh-list').innerHTML = '<p class="text-sm text-rose-600">' + esc(e.message) + '</p>';
        }
    }

    function bindWhForm() {
        el('dev-wh-new').addEventListener('click', function () {
            el('dev-wh-form').classList.toggle('hidden');
        });
        el('dev-wh-submit').addEventListener('click', async function () {
            var url = (el('dev-wh-url').value || '').trim();
            var events = Array.prototype.map.call(
                document.querySelectorAll('.dev-wh-event:checked'),
                function (c) { return c.value; });
            var msg = el('dev-wh-msg');
            if (!url || !events.length) {
                msg.textContent = 'Χρειάζεται https URL και τουλάχιστον ένα συμβάν.';
                msg.className = 'text-xs mt-2 text-rose-600';
                return;
            }
            try {
                var res = await tsApi('/api/v1/webhooks', { method: 'POST', body: { url: url, events: events } });
                msg.textContent = 'Καταχωρήθηκε. Secret (μία φορά): ' + (res.secret || '');
                msg.className = 'text-xs mt-2 text-emerald-700 break-all';
                loadWebhooks();
            } catch (e) {
                msg.textContent = e.message;
                msg.className = 'text-xs mt-2 text-rose-600';
            }
        });
    }

    // ── MODULES ──────────────────────────────────────────────
    async function loadModules() {
        try {
            var data = await tsApi('/api/v1/modules');
            var items = data.items || [];
            var box = el('dev-mod-list');
            if (!items.length) {
                box.innerHTML = '<p class="text-sm text-slate-400">Κανένα module ακόμα.</p>';
                return;
            }
            box.innerHTML = items.map(function (m) {
                return '<div class="border border-slate-200 rounded-lg px-3 py-2">' +
                    '<div class="font-semibold text-sm text-slate-800">🧩 ' + esc(m.name || '') +
                    ' <span class="font-mono text-[11px] text-slate-400">' + esc(m.slug || '') + '</span></div>' +
                    '<div class="text-[11px] text-slate-500">' + esc(m.description || '') +
                    ' · ABI ' + esc(m.action_protocol_version || '') + '</div></div>';
            }).join('');
        } catch (e) {
            el('dev-mod-list').innerHTML = '<p class="text-sm text-rose-600">' + esc(e.message) + '</p>';
        }
    }

    function bindModuleForm() {
        el('dev-mod-submit').addEventListener('click', async function () {
            var raw = el('dev-mod-manifest').value || '';
            var msg = el('dev-mod-msg');
            var manifest;
            try {
                manifest = JSON.parse(raw);
            } catch (e) {
                msg.textContent = 'Το manifest δεν είναι έγκυρο JSON.';
                msg.className = 'text-xs mt-2 text-rose-600';
                return;
            }
            try {
                await tsApi('/api/v1/modules', { method: 'POST', body: manifest });
                msg.textContent = 'Το module καταχωρήθηκε στο marketplace.';
                msg.className = 'text-xs mt-2 text-emerald-600';
                loadModules();
            } catch (e) {
                msg.textContent = e.message;
                msg.className = 'text-xs mt-2 text-rose-600';
            }
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        renderWhEvents();
        bindKeyForm();
        bindWhForm();
        bindModuleForm();
        var lo = el('dev-logout');
        if (lo) lo.addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            window.location.href = '/';
        });
        loadKeys();
        loadWebhooks();
        loadModules();
    });
})();
