(function () {
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;')
            .replace(/'/g, '&#39;');
    }

    function fmtEur(value) {
        if (value == null || isNaN(Number(value))) return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(Number(value));
    }

    function fmtDate(value) {
        if (!value) return '—';
        var d = new Date(value);
        return isNaN(d.getTime()) ? String(value) : d.toLocaleString('el-GR');
    }

    function sources(items) {
        items = items || [];
        if (!items.length) return '';
        return '<div class="mt-3 flex flex-wrap gap-2">' + items.map(function (s) {
            var label = esc(s.label || s.source || 'Πηγή');
            var url = s.url || s.href;
            if (!url) return '<span class="text-[11px] text-slate-500">' + label + '</span>';
            try { new URL(url); } catch (e) { return ''; }
            return '<a class="text-[11px] font-medium text-violet-700 hover:underline" target="_blank" rel="noopener noreferrer" href="' + esc(url) + '">' + label + '</a>';
        }).join('') + '</div>';
    }

    function actions(kind, id) {
        return '<div class="mt-3 flex items-center gap-3 flex-wrap" data-intel-id="' + esc(id) + '" data-intel-kind="' + esc(kind) + '">' +
            '<button type="button" data-feedback="useful" class="text-[11px] font-semibold text-emerald-700 hover:underline">Χρήσιμο</button>' +
            '<button type="button" data-feedback="not" class="text-[11px] font-semibold text-rose-700 hover:underline">Όχι</button>' +
            '<select data-outcome class="text-[11px] border border-slate-200 rounded px-2 py-1 text-slate-600">' +
            '<option value="">Κατάσταση…</option>' +
            '<option value="monitor">Παρακολούθηση</option>' +
            '<option value="actioned">Το ανέλαβα</option>' +
            '<option value="won">Κερδήθηκε</option>' +
            '<option value="lost">Χάθηκε</option>' +
            '<option value="no_bid">Δεν συμμετείχα</option>' +
            '</select></div>';
    }

    function renderBrief(brief) {
        var box = document.getElementById('brief-list');
        var intro = document.getElementById('intel-intro');
        if (!box) return;
        if (!brief) {
            box.innerHTML = '<div class="text-sm text-slate-500">Το Brief δεν είναι διαθέσιμο.</div>';
            return;
        }
        var items = brief.items || [];
        var org = brief.org || {};
        if (intro) {
            intro.textContent = org.name
                ? 'Τεκμηριωμένη εικόνα για ' + org.name + ' — ευκαιρίες, λήξεις και ανταγωνισμός.'
                : 'Τεκμηριωμένη εικόνα για τον οργανισμό σου.';
        }
        if (!items.length) {
            var empty = brief.empty_state || {};
            box.innerHTML = '<div class="bg-white border border-slate-200 rounded-2xl p-5">' +
                '<div class="font-semibold text-slate-900">' + esc(empty.title || 'Το Intel Brief είναι ενεργό.') + '</div>' +
                '<div class="text-sm text-slate-600 mt-1">' + esc(empty.body || 'Δεν υπάρχει υλική αλλαγή σήμερα.') + '</div>' +
                '</div>';
            return;
        }
        box.innerHTML = items.map(function (item) {
            var links = item.action && item.action.href
                ? '<a class="text-[11px] font-semibold text-violet-700 hover:underline" href="' + esc(item.action.href) + '">' + esc(item.action.label || 'Άνοιγμα') + '</a>'
                : '';
            return '<article class="bg-white border border-slate-200 rounded-2xl p-5">' +
                '<div class="flex items-center justify-between gap-3">' +
                '<div class="text-[10px] font-bold uppercase tracking-wider text-violet-700">' + esc(item.kind || 'evidence') + '</div>' +
                '<span class="text-[10px] text-slate-400">' + esc(item.severity || '') + '</span></div>' +
                '<h3 class="font-bold text-slate-900 mt-1">' + esc(item.title || '') + '</h3>' +
                '<p class="text-sm text-slate-600 mt-1">' + esc(item.why_now || '') + '</p>' +
                sources(item.sources) +
                '<div class="mt-3 flex items-center justify-between gap-3 flex-wrap">' + links +
                '<span class="text-[10px] text-slate-400">' + esc(fmtDate(item.observed_at || item.event_at || brief.generated_at)) + '</span></div>' +
                actions('brief', item.id) + '</article>';
        }).join('');
    }

    function entityRows(card) {
        var rows = card.signal_entities || [];
        if (!rows.length) return '';
        return '<div class="mt-3 border-t border-slate-100 pt-3 space-y-2">' + rows.slice(0, 5).map(function (e) {
            var bits = [];
            if (e.market_value_eur != null) bits.push('αξία ' + fmtEur(e.market_value_eur));
            if (e.link_confidence != null) bits.push('σύνδεση ' + Math.round(Number(e.link_confidence) * 100) + '%');
            if (e.market_lead_days != null) bits.push('lead ' + e.market_lead_days + ' ημέρες');
            return '<div class="text-xs"><span class="font-medium text-slate-800">' + esc(e.name || '') + '</span>' +
                (bits.length ? ' <span class="text-slate-500">· ' + esc(bits.join(' · ')) + '</span>' : '') + '</div>';
        }).join('') + '</div>';
    }

    function renderCross(data) {
        var box = document.getElementById('cross-list');
        if (!box) return;
        if (!data) {
            box.innerHTML = '<div class="bg-white border border-slate-200 rounded-2xl p-5 text-sm text-slate-500">Το cross-domain δεν είναι διαθέσιμο.</div>';
            return;
        }
        var cards = data.cards || [];
        if (!cards.length) {
            box.innerHTML = '<div class="bg-white border border-slate-200 rounded-2xl p-5">' +
                '<div class="font-semibold text-slate-900">Καμία ζωντανή έκθεση σήμερα.</div>' +
                '<div class="text-sm text-slate-600 mt-1">Δεν υπάρχει spike με επαρκή σύνδεση στο scope σου. Αυτό είναι φυσιολογικό· δεν επινοούμε card.</div>' +
                '</div>';
            return;
        }
        box.innerHTML = cards.map(function (card) {
            var action = card.action && card.action.href
                ? '<a class="text-[11px] font-semibold text-violet-700 hover:underline" href="' + esc(card.action.href) + '">' + esc(card.action.label || 'Άνοιγμα') + '</a>'
                : '';
            var status = card.status === 'monitor' ? 'Παρακολούθηση' : 'Έκθεση';
            return '<article class="bg-white border border-slate-200 rounded-2xl p-5">' +
                '<div class="flex items-center justify-between gap-3">' +
                '<div class="text-[10px] font-bold uppercase tracking-wider text-violet-700">Cross-domain · ' + esc(status) + '</div>' +
                '<span class="text-[10px] text-slate-400">' + esc(card.confidence != null ? Math.round(Number(card.confidence) * 100) + '% σύνδεση' : '') + '</span></div>' +
                '<h3 class="font-bold text-slate-900 mt-1">' + esc(card.title || '') + '</h3>' +
                '<p class="text-sm text-slate-600 mt-1">' + esc(card.summary || '') + '</p>' +
                '<div class="text-xs text-slate-500 mt-2">' + esc(card.note || 'Deterministic exposure mapping — όχι αιτιότητα.') + '</div>' +
                sources(card.sources) + entityRows(card) +
                '<div class="mt-3 flex items-center justify-between gap-3 flex-wrap">' + action +
                '<span class="text-[10px] text-slate-400">' + esc(fmtDate(data.generated_at)) + '</span></div>' +
                actions('cross', card.card_id) + '</article>';
        }).join('');
    }

    function renderHealth(h) {
        var el = document.getElementById('intel-freshness');
        if (!el || !h) return;
        var feeds = h.feeds || {};
        var e = feeds.gdelt_events || {};
        var g = feeds.gdelt_gkg || {};
        el.textContent = 'Events ' + (e.last_age_hours != null ? e.last_age_hours + 'h' : '—') +
            ' · GKG ' + (g.last_age_hours != null ? g.last_age_hours + 'h' : '—') +
            ' · ' + (h.status === 'ok' ? 'ενημέρωση OK' : 'προσοχή');
    }

    async function sendFeedback(kind, id, useful) {
        var path = kind === 'cross' ? '/api/intel/cross-domain/feedback' : '/api/intel/brief/feedback';
        var body = kind === 'cross' ? { card_id: id, useful: useful } : { item_id: id, useful: useful };
        try { await tsApi(path, { method: 'POST', body: body }); } catch (e) { }
    }

    async function sendOutcome(kind, id, outcome) {
        if (!outcome) return;
        var path = kind === 'cross' ? '/api/intel/cross-domain/outcome' : '/api/intel/brief/outcome';
        var body = kind === 'cross' ? { card_id: id, outcome: outcome } : { item_id: id, outcome: outcome };
        try { await tsApi(path, { method: 'POST', body: body }); } catch (e) { }
    }

    async function load() {
        var error = document.getElementById('intel-error');
        try {
            var results = await Promise.all([
                tsApi('/api/intel/brief'),
                tsApi('/api/intel/cross-domain'),
                tsApi('/api/intel/cross-domain/health').catch(function () { return null; })
            ]);
            renderBrief(results[0]);
            renderCross(results[1]);
            renderHealth(results[2]);
        } catch (e) {
            if (error) {
                error.textContent = e && e.upgradeRequired
                    ? 'Το Intel είναι διαθέσιμο στο Enterprise πλάνο.'
                    : 'Το Intel δεν φόρτωσε. Δοκίμασε ξανά.';
                error.classList.remove('hidden');
            }
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        var logout = document.getElementById('intel-logout');
        if (logout) logout.addEventListener('click', function (e) {
            e.preventDefault();
            if (window.tsLogout) window.tsLogout();
        });
        document.addEventListener('click', function (e) {
            var btn = e.target.closest('[data-feedback]');
            if (!btn) return;
            var holder = btn.closest('[data-intel-id]');
            if (!holder) return;
            sendFeedback(holder.getAttribute('data-intel-kind'), holder.getAttribute('data-intel-id'),
                btn.getAttribute('data-feedback') === 'useful');
        });
        document.addEventListener('change', function (e) {
            if (!e.target.matches('[data-outcome]')) return;
            var holder = e.target.closest('[data-intel-id]');
            if (!holder) return;
            sendOutcome(holder.getAttribute('data-intel-kind'), holder.getAttribute('data-intel-id'), e.target.value);
        });
        load();
    });
})();
