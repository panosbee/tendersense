/* TenderSense — Contract Rooms (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    const NEXT_STAGE = {
        active: 'expiring',
        modified: 'active',
        expiring: 'renewed',
    };
    const STAGE_LABEL = {
        active: 'Ενεργή', modified: 'Τροποποιημένη', expiring: 'Λήγει',
        renewed: 'Ανανεώθηκε', ended: 'Έληξε',
    };

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function fmtDate(iso) {
        if (!iso) return '—';
        try { return new Date(iso).toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit', year: 'numeric' }); }
        catch (e) { return '—'; }
    }
    function fmtEuro(v) {
        if (v == null) return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }
    function statusClass(status) {
        if (status === 'active' || status === 'renewed') return 'bg-emerald-100 text-emerald-800';
        if (status === 'ended') return 'bg-rose-100 text-rose-800';
        if (status === 'expiring') return 'bg-orange-100 text-orange-800';
        return 'bg-amber-100 text-amber-800';
    }

    let rooms = [];
    let selectedId = null;

    async function load() {
        el('cr-error').textContent = '';
        try {
            const data = await tsApi('/api/contract-rooms');
            rooms = data.items || [];
            renderList();
        } catch (e) {
            const errEl = el('cr-error');
            if (errEl) errEl.textContent = e.message || 'Αποτυχία φόρτωσης';
            const emptyEl = el('cr-list-empty');
            if (emptyEl) {
                emptyEl.style.display = '';
                emptyEl.textContent = 'Σφάλμα φόρτωσης.';
            }
        }
    }

    function renderList() {
        const box = el('cr-list');
        const emptyEl = el('cr-list-empty');
        box.innerHTML = '';
        if (!rooms.length) {
            if (emptyEl) {
                emptyEl.style.display = '';
                emptyEl.textContent = 'Καμία σύμβαση ακόμα — μετέτρεψε ένα κερδισμένο Bid Room.';
            }
            return;
        }
        if (emptyEl) emptyEl.style.display = 'none';
        rooms.forEach(function (r) {
            const div = document.createElement('div');
            div.className = 'card cursor-pointer hover:border-emerald-400'
                + (r.id === selectedId ? ' ring-2 ring-emerald-500' : '');
            const paid = (r.payments || []).reduce(function (s, p) { return s + (p.amount_eur || 0); }, 0);
            div.innerHTML =
                '<div class="font-semibold text-slate-900 text-sm leading-snug">' + esc(r.title) + '</div>'
                + '<div class="text-xs text-slate-500 mt-1">' + esc(r.authority_name) + '</div>'
                + '<div class="flex items-center justify-between mt-2 text-xs">'
                + '<span class="status-badge ' + statusClass(r.status) + '">' + (STAGE_LABEL[r.status] || r.status) + '</span>'
                + '<span class="text-slate-400">' + fmtEuro(r.value_eur) + '</span></div>'
                + '<div class="text-xs text-slate-500 mt-1">Πληρωμές: <b>' + fmtEuro(paid) + '</b> · '
                + 'υποχρεώσεις: ' + (r.obligations || []).length + '</div>';
            div.addEventListener('click', function () { selectedId = r.id; renderList(); renderDetail(); });
            box.appendChild(div);
        });
    }

    function renderDetail() {
        const r = rooms.find(function (x) { return x.id === selectedId; });
        const box = el('cr-detail');
        if (!r) { box.innerHTML = '<p class="text-sm text-slate-400">Επίλεξε σύμβαση.</p>'; return; }
        const next = NEXT_STAGE[r.status];

        const obligationsHtml = (r.obligations || []).map(function (o) {
            return '<label class="flex items-start gap-2 text-sm py-1.5 cursor-pointer">'
                + '<input type="checkbox" data-ob="' + o.id + '" ' + (o.done ? 'checked' : '')
                + (r.status === 'active' || r.status === 'modified' ? '' : ' disabled')
                + ' class="mt-0.5 accent-emerald-600">'
                + '<span class="' + (o.done ? 'line-through text-slate-400' : 'text-slate-800') + '">' + esc(o.title) + '</span>'
                + '<span class="text-xs text-slate-400 ml-auto shrink-0">' + fmtDate(o.due_at) + '</span></label>';
        }).join('');

        const paymentsHtml = (r.payments || []).map(function (p) {
            return '<div class="flex justify-between text-sm py-1">'
                + '<span class="text-slate-700">' + (p.invoice_no ? esc(p.invoice_no) + ' · ' : '') + fmtDate(p.paid_at) + '</span>'
                + '<b class="text-emerald-700">' + fmtEuro(p.amount_eur) + '</b></div>';
        }).join('');

        const guaranteesHtml = (r.guarantees || []).map(function (g) {
            return '<div class="flex justify-between text-xs py-1">'
                + '<span class="text-slate-700">' + esc(g.type) + ' · έως ' + fmtDate(g.expires_at) + '</span>'
                + '<b>' + fmtEuro(g.amount_eur) + '</b></div>';
        }).join('');

        box.innerHTML =
            '<div class="flex items-start justify-between gap-3">'
            + '<div><h2 class="text-lg font-bold text-slate-900">' + esc(r.title) + '</h2>'
            + '<div class="text-sm text-slate-500">' + esc(r.authority_name) + ' · ' + fmtEuro(r.value_eur)
            + (r.margin_pct != null ? ' · περιθώριο ' + r.margin_pct + '%' : '')
            + ' · υπογραφή ' + fmtDate(r.signed_at) + '</div></div>'
            + '<span class="status-badge ' + statusClass(r.status) + '">' + (STAGE_LABEL[r.status] || r.status) + '</span></div>'
            + '<div class="mt-4 grid grid-cols-2 gap-4">'
            + '<div><div class="text-xs font-semibold text-slate-500 uppercase">Υποχρεώσεις</div><div class="mt-1">'
            + (obligationsHtml || '<p class="text-xs text-slate-400">—</p>') + '</div></div>'
            + '<div><div class="text-xs font-semibold text-slate-500 uppercase">Πληρωμές</div><div class="mt-1">'
            + (paymentsHtml || '<p class="text-xs text-slate-400">—</p>') + '</div>'
            + '<div class="mt-2"><div class="text-xs font-semibold text-slate-500 uppercase">Εγγυητικές</div><div class="mt-1">'
            + (guaranteesHtml || '<p class="text-xs text-slate-400">—</p>') + '</div></div></div></div>'
            + (next
                ? '<button id="cr-next" class="mt-4 w-full bg-emerald-700 hover:bg-emerald-800 text-white py-2 rounded-lg text-sm font-semibold">'
                  + '▶ ' + (STAGE_LABEL[next] || next) + '</button>'
                : '<p class="mt-4 text-xs text-slate-400 text-center">Ο κύκλος της σύμβασης έκλεισε.</p>');

        box.querySelectorAll('input[data-ob]').forEach(function (input) {
            input.addEventListener('change', async function () {
                try {
                    const updated = await tsApi('/api/contract-rooms/' + r.id + '/obligations', {
                        method: 'PATCH',
                        body: JSON.stringify({ obligation_id: input.getAttribute('data-ob'), done: input.checked }),
                    });
                    const idx = rooms.findIndex(function (x) { return x.id === r.id; });
                    rooms[idx] = updated;
                    renderDetail();
                } catch (e) {
                    el('cr-error').textContent = e.message || 'Αποτυχία';
                    input.checked = !input.checked;
                }
            });
        });
        const nextBtn = el('cr-next');
        if (nextBtn) {
            nextBtn.addEventListener('click', async function () {
                try {
                    const updated = await tsApi('/api/contract-rooms/' + r.id + '/transition', {
                        method: 'POST',
                        body: JSON.stringify({ to_stage: next }),
                    });
                    const idx = rooms.findIndex(function (x) { return x.id === r.id; });
                    rooms[idx] = updated;
                    renderList();
                    renderDetail();
                } catch (e) {
                    el('cr-error').textContent = e.message || 'Αποτυχία μετάβασης';
                }
            });
        }
    }

    async function loadWonBidRooms() {
        const select = el('cr-new-bid');
        select.innerHTML =
            '<option value="">Φόρτωση κερδισμένων Bid Rooms…</option>';
        try {
            const data = await tsApi('/api/bid-rooms');
            const won = (data.items || []).filter(function (b) {
                return b.status === 'won';
            });
            if (!won.length) {
                select.innerHTML =
                    '<option value="">— Δεν υπάρχουν κερδισμένα Bid Rooms —</option>';
                return;
            }
            select.innerHTML = '<option value="">— Επίλεξε Bid Room —</option>';
            won.forEach(function (b) {
                const option = document.createElement('option');
                option.value = b.id;
                const title = b.title || 'Χωρίς τίτλο';
                const authority = b.authority_name ? ' — ' + b.authority_name : '';
                option.textContent = title + authority +
                    ' (…' + String(b.id).slice(-6) + ')';
                select.appendChild(option);
            });
        } catch (e) {
            select.innerHTML = '<option value="">Αποτυχία φόρτωσης</option>';
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('cr-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('cr-new-btn').addEventListener('click', function () {
            const form = el('cr-new-form');
            form.classList.toggle('hidden');
            if (!form.classList.contains('hidden')) loadWonBidRooms();
        });
        el('cr-create-btn').addEventListener('click', async function () {
            const bidId = el('cr-new-bid').value;
            const msg = el('cr-new-msg');
            msg.className = 'text-xs mt-2';
            if (!bidId) {
                msg.textContent = 'Επίλεξε κερδισμένο Bid Room από τη λίστα.';
                msg.className += ' text-rose-600';
                return;
            }
            try {
                await tsApi('/api/contract-rooms', {
                    method: 'POST',
                    body: JSON.stringify({ bid_room_id: bidId }),
                });
                await load();
                msg.textContent = 'Μετατράπηκε ✓';
                msg.className += ' text-emerald-600';
            } catch (e) {
                msg.textContent = e.message || 'Αποτυχία';
                msg.className += ' text-rose-600';
            }
        });
        load();
    });
})();
