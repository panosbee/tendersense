/* TenderSense OS — Module Marketplace (vanilla JS) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    async function load() {
        el('m-error').textContent = '';
        const box = el('m-list');
        try {
            // Δημόσιο endpoint — plain fetch (όχι tsApi που κάνει auth-redirect)
            const r = await fetch('/api/v1/modules');
            if (!r.ok) throw new Error('HTTP ' + r.status);
            const data = await r.json();
            const items = data.items || [];
            if (!items.length) {
                box.innerHTML = '<p class="text-sm text-slate-400">Κανένα module ακόμα — το οικοσύστημα ξεκινάει τώρα.</p>';
                return;
            }
            box.innerHTML = items.map(function (m) {
                return '<div class="bg-white border border-slate-200 rounded-xl p-4">'
                    + '<div class="flex items-start justify-between gap-2">'
                    + '<div><div class="font-semibold text-slate-900">' + esc(m.name) + '</div>'
                    + '<div class="text-xs font-mono text-slate-400">' + esc(m.slug) + ' · v' + esc(m.version) + '</div></div>'
                    + '<span class="text-[10px] bg-violet-50 text-violet-700 border border-violet-200 rounded px-1.5 py-0.5 font-semibold">ABI ' + esc(m.action_protocol_version) + '</span></div>'
                    + (m.description ? '<p class="text-sm text-slate-600 mt-2">' + esc(m.description) + '</p>' : '')
                    + '<div class="mt-2 flex flex-wrap gap-1">'
                    + (m.actions || []).slice(0, 4).map(function (a) {
                        return '<span class="text-[10px] bg-slate-100 rounded px-1.5 py-0.5 font-mono">' + esc(a.action) + '</span>';
                    }).join('')
                    + '</div>'
                    + '<div class="text-[11px] text-slate-400 mt-2">by ' + esc(m.author || 'partner') + '</div>'
                    + '</div>';
            }).join('');
        } catch (e) {
            box.innerHTML = '';
            el('m-error').textContent = e.message || 'Αποτυχία φόρτωσης modules';
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('m-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('m-new-btn').addEventListener('click', function () {
            el('m-new-form').classList.toggle('hidden');
        });
        el('m-submit-btn').addEventListener('click', async function () {
            const msg = el('m-new-msg');
            msg.className = 'text-xs mt-2';
            let manifest;
            try {
                manifest = JSON.parse(el('m-manifest').value);
            } catch (e) {
                msg.textContent = 'Άκυρο JSON';
                msg.className += ' text-rose-600';
                return;
            }
            try {
                await tsApi('/api/v1/modules', {
                    method: 'POST',
                    body: JSON.stringify(manifest),
                });
                msg.textContent = 'Καταχωρήθηκε ✓';
                msg.className += ' text-emerald-600';
                el('m-manifest').value = '';
                await load();
            } catch (e) {
                msg.textContent = e.message || 'Αποτυχία';
                msg.className += ' text-rose-600';
            }
        });
        load();
    });
})();
