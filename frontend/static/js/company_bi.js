/* Company BI — funnel, forward pipeline, deadline radar, matcher fit.
   Καθαρό vanilla JS + ECharts· όλα τα νούμερα από /api/company-bi/summary. */
(function () {
    'use strict';

    var charts = [];

    function fmtEur(v) {
        if (v == null) return '—';
        return new Intl.NumberFormat('el-GR', {
            style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
        }).format(v);
    }

    function pct(x) {
        return x == null ? '—' : Math.round(x * 100) + '%';
    }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function set(id, text) {
        var el = document.getElementById(id);
        if (el) el.textContent = text;
    }

    function initChart(id, option) {
        var el = document.getElementById(id);
        if (!el || !window.echarts) return;
        var chart = window.echarts.init(el);
        chart.setOption(option);
        charts.push(chart);
    }

    function render(data) {
        var f = data.funnel || {};
        var fit = data.matcher_fit || {};
        var pipe = data.pipeline || {};

        document.getElementById('cb-loading').classList.add('hidden');
        document.getElementById('cb-content').classList.remove('hidden');
        if (!f.total) document.getElementById('cb-empty-note').classList.remove('hidden');

        set('kpi-interest', pct(f.interest_rate));
        set('kpi-interest-sub', (f.total || 0) + ' προτάσεις · ' + (f.engaged || 0) + ' με ενέργεια');
        set('kpi-submitted', String(f.submitted == null ? '—' : f.submitted));
        set('kpi-submitted-sub', f.submit_rate != null ? pct(f.submit_rate) + ' όσων ασχολήθηκαν' : '—');
        set('kpi-win', pct(f.win_rate));
        set('kpi-win-sub', (f.won || 0) + ' νίκες · ' + (f.lost || 0) + ' ήττες');
        set('kpi-response', data.response_days_median == null ? '—' : String(data.response_days_median));
        set('kpi-expected', pipe.expected_value_eur ? fmtEur(pipe.expected_value_eur) : '—');
        set('kpi-expected-sub', (pipe.basis === 'history'
            ? 'από το ιστορικό σου · '
            : 'priors (λίγο ιστορικό) · ')
            + 'υποβολή ' + pct(pipe.submit_probability) + ' · νίκη ' + pct(pipe.win_probability));
        set('cb-pipeline-sub', (pipe.open_count || 0) + ' ανοιχτές ευκαιρίες σε ενδιαφέρον/draft');

        initChart('chart-funnel', {
            tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
            grid: { left: 95, right: 30, top: 10, bottom: 20 },
            xAxis: { type: 'value' },
            yAxis: {
                type: 'category',
                data: ['Νίκες', 'Υποβολές', 'Ενέργεια', 'Προτάσεις'],
                axisLabel: { fontSize: 11 },
            },
            series: [{
                type: 'bar', barWidth: 22,
                itemStyle: { color: '#6366f1', borderRadius: [0, 6, 6, 0] },
                label: { show: true, position: 'right' },
                data: [f.won || 0, f.submitted || 0, f.engaged || 0, f.total || 0],
            }],
        });

        var t = data.trend || [];
        initChart('chart-trend', {
            tooltip: { trigger: 'axis' },
            legend: { bottom: 0, textStyle: { fontSize: 11 } },
            grid: { left: 40, right: 20, top: 20, bottom: 45 },
            xAxis: {
                type: 'category',
                data: t.map(function (r) { return r.month.slice(5) + '/' + r.month.slice(2, 4); }),
            },
            yAxis: { type: 'value' },
            series: [
                { name: 'Προτάσεις', type: 'line', smooth: true, itemStyle: { color: '#94a3b8' },
                  data: t.map(function (r) { return r.total; }) },
                { name: 'Ενέργεια', type: 'line', smooth: true, itemStyle: { color: '#6366f1' },
                  data: t.map(function (r) { return r.engaged; }) },
                { name: 'Υποβολές', type: 'line', smooth: true, itemStyle: { color: '#8b5cf6' },
                  data: t.map(function (r) { return r.submitted; }) },
                { name: 'Νίκες', type: 'line', smooth: true, itemStyle: { color: '#059669' },
                  data: t.map(function (r) { return r.won; }) },
            ],
        });

        var byMonth = {};
        (pipe.items || []).forEach(function (it) {
            if (!it.deadline) return;
            var key = it.deadline.slice(0, 7);
            byMonth[key] = (byMonth[key] || 0) + (it.expected_eur || 0);
        });
        var months = Object.keys(byMonth).sort();
        initChart('chart-pipeline', {
            tooltip: {
                trigger: 'axis',
                formatter: function (p) { return p[0].name + '<br>' + fmtEur(p[0].value); },
            },
            grid: { left: 65, right: 20, top: 10, bottom: 30 },
            xAxis: { type: 'category', data: months },
            yAxis: {
                type: 'value',
                axisLabel: {
                    formatter: function (v) { return v >= 1000 ? (v / 1000) + 'k' : v; },
                },
            },
            series: [{
                type: 'bar',
                data: months.map(function (m) { return byMonth[m]; }),
                itemStyle: { color: '#6366f1', borderRadius: [6, 6, 0, 0] },
            }],
        });

        var list = document.getElementById('cb-pipeline-list');
        list.innerHTML = (pipe.items || []).slice(0, 8).map(function (it) {
            return '<a href="/tenders/' + encodeURIComponent(it.tender_id || '') + '" ' +
                'class="flex items-center justify-between gap-3 border border-slate-100 hover:border-indigo-200 rounded-lg px-3 py-2">' +
                '<div class="min-w-0"><div class="text-sm text-slate-800 truncate">' + esc(it.title || '—') + '</div>' +
                '<div class="text-xs text-slate-400">' + esc(it.authority || '') +
                (it.deadline ? ' · λήξη ' + it.deadline.slice(0, 10) : '') + '</div></div>' +
                '<div class="text-right flex-none"><div class="text-sm font-semibold text-indigo-700">' +
                (it.expected_eur ? fmtEur(it.expected_eur) : '—') + '</div>' +
                '<div class="text-xs text-slate-400">' + (it.value_eur ? 'αξία ' + fmtEur(it.value_eur) : '') +
                '</div></div></a>';
        }).join('') || '<div class="text-sm text-slate-400">Καμία ανοιχτή ευκαιρία.</div>';

        var now = Date.now();
        var soon = (pipe.items || []).filter(function (it) {
            if (!it.deadline) return false;
            var d = new Date(it.deadline).getTime();
            return d >= now && d <= now + 30 * 86400000;
        }).sort(function (a, b) { return a.deadline.localeCompare(b.deadline); });
        document.getElementById('cb-deadlines').innerHTML = soon.map(function (it) {
            var days = Math.ceil((new Date(it.deadline).getTime() - now) / 86400000);
            var cls = days <= 7 ? 'bg-rose-100 text-rose-700'
                : (days <= 14 ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700');
            return '<div class="flex items-center justify-between gap-3 text-sm">' +
                '<div class="min-w-0"><div class="truncate text-slate-700">' + esc(it.title || '') + '</div>' +
                '<div class="text-xs text-slate-400">' + it.deadline.slice(0, 10) + '</div></div>' +
                '<span class="flex-none text-xs font-bold px-2 py-0.5 rounded-full ' + cls + '">' +
                days + ' ημ.</span></div>';
        }).join('') || '<div class="text-sm text-slate-400">Καμία λήξη στο επόμενο 30ήμερο.</div>';

        set('fit-pos', fit.avg_score_engaged != null ? Math.round(fit.avg_score_engaged * 100) + '%' : '—');
        set('fit-neg', fit.avg_score_dismissed != null ? Math.round(fit.avg_score_dismissed * 100) + '%' : '—');
        set('fit-agree', fit.gate_agreement != null ? pct(fit.gate_agreement) : '—');
        set('fit-basis', fit.basis ? ('βάση: ' + fit.basis + ' αποφάσεις') : 'βάση: —');
    }

    function renderAwards(a) {
        if (!a || !a.found) {
            if (a && a.reason === 'no_vat') {
                document.getElementById('cb-needs-vat').classList.remove('hidden');
            }
            if (a && a.reason === 'no_contracts') {
                var vatEl = document.getElementById('cb-no-contracts-vat');
                if (vatEl) vatEl.textContent = a.vat || '';
                document.getElementById('cb-no-contracts').classList.remove('hidden');
            }
            return;
        }
        document.getElementById('cb-awards').classList.remove('hidden');
        set('cb-awards-sub', a.total_contracts + ' συμβάσεις · ΑΦΜ ' + a.vat);
        set('kpi-awards-value', fmtEur(a.total_value_eur));
        set('kpi-awards-discount', a.own_discount_avg != null
            ? 'μέση έκπτωση ' + pct(a.own_discount_avg) : '');

        var years = a.by_year || [];
        initChart('chart-awards-year', {
            tooltip: {
                trigger: 'axis',
                formatter: function (p) {
                    var r = years[p[0].dataIndex] || {};
                    return r.year + '<br>' + fmtEur(r.value_eur) + '<br>' + r.count + ' συμβάσεις';
                },
            },
            grid: { left: 65, right: 20, top: 10, bottom: 30 },
            xAxis: { type: 'category', data: years.map(function (r) { return r.year; }) },
            yAxis: {
                type: 'value',
                axisLabel: { formatter: function (v) { return v >= 1000 ? (v / 1000) + 'k' : v; } },
            },
            series: [{
                type: 'bar', data: years.map(function (r) { return r.value_eur; }),
                itemStyle: { color: '#059669', borderRadius: [6, 6, 0, 0] },
            }],
        });

        var bars = [];
        if (a.own_discount_avg != null) bars.push({ name: 'Εσύ', value: a.own_discount_avg, color: '#059669' });
        if (a.market_p25 != null) bars.push({ name: 'Αγορά p25', value: a.market_p25, color: '#c7d2fe' });
        if (a.market_p50 != null) bars.push({ name: 'Αγορά p50', value: a.market_p50, color: '#818cf8' });
        if (a.market_p75 != null) bars.push({ name: 'Αγορά p75', value: a.market_p75, color: '#6366f1' });
        initChart('chart-discount', {
            tooltip: {
                trigger: 'axis',
                formatter: function (p) { return p[0].name + ': ' + pct(p[0].value); },
            },
            grid: { left: 80, right: 40, top: 10, bottom: 20 },
            xAxis: {
                type: 'value',
                axisLabel: { formatter: function (v) { return Math.round(v * 100) + '%'; } },
            },
            yAxis: { type: 'category', data: bars.map(function (b) { return b.name; }), axisLabel: { fontSize: 11 } },
            series: [{
                type: 'bar', barWidth: 18,
                data: bars.map(function (b) {
                    return { value: b.value, itemStyle: { color: b.color, borderRadius: [0, 6, 6, 0] } };
                }),
                label: { show: true, position: 'right', formatter: function (p) { return pct(p.value); } },
            }],
        });
        set('cb-discount-note', a.market_discount_sample
            ? ('δείγμα αγοράς: ' + a.market_discount_sample + ' συμβάσεις στα top CPV σου')
            : '');

        document.getElementById('cb-awards-authorities').innerHTML =
            (a.top_authorities || []).map(function (x) {
                return '<div class="flex items-center justify-between gap-3">' +
                    '<span class="truncate text-slate-700">' + esc(x.name) + '</span>' +
                    '<span class="flex-none text-slate-500">' + x.contracts + ' · ' +
                    fmtEur(x.value_eur) + '</span></div>';
            }).join('') || '<div class="text-slate-400">—</div>';

        document.getElementById('cb-competitors').innerHTML =
            (a.competitors || []).map(function (c) {
                var share = c.share != null ? pct(c.share) : '';
                return '<div class="flex items-center justify-between gap-3">' +
                    '<span class="truncate text-slate-700">' + esc(c.name) + '</span>' +
                    '<span class="flex-none text-slate-500">' + c.contracts + ' · ' +
                    fmtEur(c.value_eur) + (share ? ' · ' + share : '') + '</span></div>';
            }).join('') || '<div class="text-slate-400">—</div>';

        var renewals = a.renewals || [];
        if (renewals.length) {
            document.getElementById('cb-renewals-card').classList.remove('hidden');
            document.getElementById('cb-renewals').innerHTML = renewals.map(function (r) {
                var days = r.days_left;
                var cls = days <= 90 ? 'bg-rose-100 text-rose-700'
                    : (days <= 180 ? 'bg-amber-100 text-amber-700' : 'bg-emerald-100 text-emerald-700');
                return '<div class="flex items-center justify-between gap-3 text-sm">' +
                    '<div class="min-w-0"><div class="truncate text-slate-700">' + esc(r.title || '') + '</div>' +
                    '<div class="text-xs text-slate-400">' + esc(r.authority || '') +
                    ' · λήξη ' + String(r.end_date).slice(0, 10) + ' · ' + fmtEur(r.value_eur) +
                    '</div></div>' +
                    '<span class="flex-none text-xs font-bold px-2 py-0.5 rounded-full ' + cls + '">' +
                    days + ' ημ.</span></div>';
            }).join('');
        }
    }

    function renderConsultant(p) {
        document.getElementById('cb-consultant').classList.remove('hidden');
        var cards = p.cards || [];
        document.getElementById('cb-consultant-cards').innerHTML = cards.map(function (c) {
            return '<div class="border border-slate-200 rounded-xl p-3.5 space-y-1.5">' +
                '<div class="font-semibold text-slate-900 text-sm">' + esc(c.title) + '</div>' +
                '<div class="text-sm text-slate-700">' + esc(c.finding) + '</div>' +
                '<div class="text-sm text-indigo-700 font-medium">→ ' + esc(c.action) + '</div>' +
                (c.evidence ? '<div class="text-[11px] text-slate-400">τεκμήριο: ' + esc(c.evidence) + '</div>' : '') +
                '</div>';
        }).join('') || '<div class="text-sm text-slate-400">Δεν υπάρχει ακόμη ανάλυση — πάτησε «Ανάλυση τώρα».</div>';

        var needs = p.needs_data || [];
        var needsEl = document.getElementById('cb-consultant-needs');
        if (needs.length) {
            needsEl.classList.remove('hidden');
            needsEl.innerHTML = '<b>Για πιο στοχευμένη ανάλυση, συμπλήρωσε:</b>' +
                '<ul class="list-disc ml-5 mt-1">' +
                needs.map(function (n) { return '<li>' + esc(n) + '</li>'; }).join('') +
                '</ul>';
        }
        set('cb-consultant-meta', p.generated_at
            ? ('τελευταία ανάλυση: ' + String(p.generated_at).slice(0, 16).replace('T', ' ')
               + (p.stale ? ' — είναι παλιά, κάνε ανανέωση' : ''))
            : '');
    }

    async function refreshConsultant() {
        var btn = document.getElementById('cb-consultant-btn');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Ανάλυση… (~20″)';
        try {
            var p = await tsApi('/api/company-bi/consultant/refresh', { method: 'POST' });
            renderConsultant(p);
        } catch (e) {
            if (!e.upgradeRequired) alert(e.message || 'Σφάλμα ανάλυσης.');
        } finally {
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    function renderPortfolio(pf) {
        document.getElementById('cb-portfolio').classList.remove('hidden');
        set('kpi-pf-pipeline', pf.pipeline_value_eur ? fmtEur(pf.pipeline_value_eur) : '—');
        set('kpi-pf-expected', pf.expected_eur ? fmtEur(pf.expected_eur) : '—');
        set('kpi-pf-gross', pf.expected_gross_eur ? fmtEur(pf.expected_gross_eur) : '—');
        set('kpi-pf-open', String(pf.open_count || 0));
        var marginNote = pf.margin_pct != null
            ? ('· εκτιμ. μικτό κέρδος @ ' + pf.margin_pct + '% (' +
               (pf.margin_source === 'user' ? 'δικές σου τιμές' : 'defaults κλάδου') + ')')
            : '';
        set('cb-pf-sub', 'Σύνολα και εκθέσεις ανοιχτού pipeline ' + marginNote);

        var sectors = pf.sector_exposure || [];
        initChart('chart-pf-sector', {
            tooltip: {
                trigger: 'item',
                formatter: function (p) { return p.name + ': ' + fmtEur(p.value); },
            },
            series: [{
                type: 'pie', radius: ['45%', '70%'],
                itemStyle: { borderRadius: 6, borderColor: '#fff', borderWidth: 2 },
                label: { fontSize: 11 },
                data: sectors.map(function (s) { return { name: s.name, value: s.value_eur }; }),
            }],
        });

        var buyers = (pf.buyer_exposure || []).slice(0, 6);
        initChart('chart-pf-buyer', {
            tooltip: { trigger: 'axis' },
            grid: { left: 115, right: 20, top: 10, bottom: 20 },
            xAxis: {
                type: 'value',
                axisLabel: { formatter: function (v) { return v >= 1000 ? (v / 1000) + 'k' : v; } },
            },
            yAxis: {
                type: 'category',
                data: buyers.map(function (b) {
                    return b.name.length > 24 ? b.name.slice(0, 24) + '…' : b.name;
                }),
                axisLabel: { fontSize: 10 },
            },
            series: [{
                type: 'bar', barWidth: 14,
                data: buyers.map(function (b) { return b.value_eur; }),
                itemStyle: { color: '#8b5cf6', borderRadius: [0, 6, 6, 0] },
            }],
        });

        var trend = pf.trend || [];
        if (trend.length >= 2) {
            initChart('chart-pf-trend', {
                tooltip: {
                    trigger: 'axis',
                    formatter: function (p) { return p[0].axisValue + '<br>' + fmtEur(p[0].value); },
                },
                grid: { left: 65, right: 20, top: 10, bottom: 30 },
                xAxis: {
                    type: 'category',
                    data: trend.map(function (t) { return String(t.day).slice(5); }),
                },
                yAxis: {
                    type: 'value',
                    axisLabel: { formatter: function (v) { return v >= 1000 ? (v / 1000) + 'k' : v; } },
                },
                series: [{
                    type: 'line', smooth: true, areaStyle: { opacity: 0.08 },
                    itemStyle: { color: '#6366f1' },
                    data: trend.map(function (t) { return t.expected_eur; }),
                }],
            });
            set('cb-pf-trend-note', '');
        } else {
            set('cb-pf-trend-note', 'Το trend γεμίζει καθημερινά (πρώτο snapshot μόλις τώρα).');
        }
    }

    function renderOptimizer(plan) {
        var host = document.getElementById('opt-results');
        var t = plan.totals || {};
        var rows = (plan.selected || []).map(function (s) {
            return '<tr class="border-b border-slate-100">' +
                '<td class="py-1.5 pr-2 text-slate-800">' + esc(s.title || '—') + '</td>' +
                '<td class="py-1.5 pr-2 text-slate-500">' + esc(s.buyer || '') + '</td>' +
                '<td class="py-1.5 pr-2 text-right">' + (s.deadline ? String(s.deadline).slice(0, 10) : '—') + '</td>' +
                '<td class="py-1.5 pr-2 text-right">' + fmtEur(s.value_eur) + '</td>' +
                '<td class="py-1.5 pr-2 text-right font-semibold text-indigo-700">' + fmtEur(s.expected_eur) + '</td>' +
                '<td class="py-1.5 text-right">' + fmtEur(s.cost_eur) + '</td></tr>';
        }).join('');
        var rejected = (plan.rejected || []).slice(0, 6).map(function (r) {
            return '<li>' + esc(r.title || '—') + ' — <span class="text-slate-400">' + esc(r.reason) + '</span></li>';
        }).join('');
        var assumptions = (plan.assumptions || []).map(function (a) {
            return '<li>' + esc(a) + '</li>';
        }).join('');
        host.innerHTML =
            '<div class="grid grid-cols-2 md:grid-cols-4 gap-3">' +
            '<div class="bg-slate-50 rounded-lg p-3"><div class="text-[11px] uppercase text-slate-500">Επιλεγμένες</div><div class="text-lg font-bold">' + (t.selected_count || 0) + '</div></div>' +
            '<div class="bg-slate-50 rounded-lg p-3"><div class="text-[11px] uppercase text-slate-500">Αναμενόμενη αξία</div><div class="text-lg font-bold text-indigo-700">' + fmtEur(t.expected_eur) + '</div></div>' +
            '<div class="bg-slate-50 rounded-lg p-3"><div class="text-[11px] uppercase text-slate-500">Εκτ. μικτό κέρδος</div><div class="text-lg font-bold text-emerald-700">' + fmtEur(t.gross_eur) + '</div></div>' +
            '<div class="bg-slate-50 rounded-lg p-3"><div class="text-[11px] uppercase text-slate-500">Κόστος bid</div><div class="text-lg font-bold">' + fmtEur(t.bid_cost_eur) + ' / ' + fmtEur(t.budget_cap_eur) + '</div></div>' +
            '</div>' +
            '<table class="w-full text-xs"><thead><tr class="text-left text-slate-500 border-b border-slate-200">' +
            '<th class="py-1.5 pr-2">Ευκαιρία</th><th class="py-1.5 pr-2">Φορέας</th><th class="py-1.5 pr-2 text-right">Λήξη</th>' +
            '<th class="py-1.5 pr-2 text-right">Αξία</th><th class="py-1.5 pr-2 text-right">EV</th><th class="py-1.5 text-right">Κόστος</th>' +
            '</tr></thead><tbody>' + (rows || '<tr><td colspan="6" class="py-2 text-slate-400">Καμία επιλογή.</td></tr>') + '</tbody></table>' +
            (rejected ? '<div class="text-xs text-slate-500"><b>Απορρίφθηκαν:</b><ul class="list-disc ml-5 mt-1">' + rejected + '</ul></div>' : '') +
            '<div class="text-[11px] text-slate-400"><ul class="list-disc ml-4">' + assumptions + '</ul>' +
            '<div class="mt-1">Χρήση: BM ' + (t.bm_hours_used || 0) + '/' + (t.bm_hours_cap || 0) + 'h · Presales ' +
            (t.presales_hours_used || 0) + '/' + (t.presales_hours_cap || 0) + 'h</div></div>';
        host.classList.remove('hidden');
    }

    async function runOptimizer() {
        var btn = document.getElementById('opt-run');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Υπολογισμός…';
        try {
            var body = {
                horizon_days: Number(document.getElementById('opt-horizon').value || 90),
            };
            var budget = document.getElementById('opt-budget').value;
            if (budget) body.budget_eur = Number(budget);
            var plan = await tsApi('/api/company-bi/optimize', { method: 'POST', body: body });
            renderOptimizer(plan);
        } catch (e) {
            if (!e.upgradeRequired) alert(e.message || 'Σφάλμα optimizer.');
        } finally {
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    function renderBacktest(bt) {
        document.getElementById('cb-backtest').classList.remove('hidden');
        var rows = (bt.strategies || []).map(function (s) {
            return '<tr class="border-b border-slate-100">' +
                '<td class="py-1.5 pr-2 text-slate-800">' + esc(s.label) + '</td>' +
                '<td class="py-1.5 pr-2 text-right">' + (s.n || 0) + '</td>' +
                '<td class="py-1.5 pr-2 text-right font-semibold text-indigo-700">' + pct(s.conversion_pct) + '</td>' +
                '<td class="py-1.5 pr-2 text-right">' + (s.median_days != null ? s.median_days + ' ημ.' : '—') + '</td>' +
                '<td class="py-1.5 text-right text-slate-500">' + (s.p25_days != null ? s.p25_days + '–' + s.p75_days : '—') + '</td></tr>';
        }).join('');
        var trans = (bt.transitions || []).slice(0, 6).map(function (r) {
            return '<tr class="border-b border-slate-100">' +
                '<td class="py-1.5 pr-2 text-slate-700">' + esc(r.from) + ' → ' + esc(r.to) + '</td>' +
                '<td class="py-1.5 pr-2 text-right">' + r.n + '</td>' +
                '<td class="py-1.5 text-right">' + (r.median_days != null ? r.median_days + ' ημ.' : '—') + '</td></tr>';
        }).join('');
        document.getElementById('bt-tables').innerHTML =
            '<div><div class="text-sm font-semibold text-slate-700 mb-1">Στρατηγικές</div>' +
            '<table class="w-full text-xs"><thead><tr class="text-left text-slate-500 border-b border-slate-200">' +
            '<th class="py-1.5 pr-2">Στρατηγική</th><th class="py-1.5 pr-2 text-right">Δείγμα</th>' +
            '<th class="py-1.5 pr-2 text-right">Conversion</th><th class="py-1.5 pr-2 text-right">Διάμεσος</th>' +
            '<th class="py-1.5 text-right">P25–P75</th></tr></thead><tbody>' + rows + '</tbody></table></div>' +
            (trans ? '<div><div class="text-sm font-semibold text-slate-700 mb-1">Μεταβάσεις σταδίων</div>' +
                '<table class="w-full text-xs"><thead><tr class="text-left text-slate-500 border-b border-slate-200">' +
                '<th class="py-1.5 pr-2">Μετάβαση</th><th class="py-1.5 pr-2 text-right">n</th>' +
                '<th class="py-1.5 text-right">Διάμεσος</th></tr></thead><tbody>' + trans + '</tbody></table></div>' : '');
        set('bt-note', (bt.methodology || '') +
            ' · έργα: ' + (bt.projects_total || 0) + ' (' + (bt.projects_tendered || 0) + ' tendered)');
    }

    async function load() {
        var data;
        try {
            data = await tsApi('/api/company-bi/summary');
        } catch (e) {
            document.getElementById('cb-loading').classList.add('hidden');
            if (e.upgradeRequired) return;  // το upgrade modal το δείχνει το api.js
            var err = document.getElementById('cb-error');
            err.textContent = e.message || 'Σφάλμα φόρτωσης.';
            err.classList.remove('hidden');
            return;
        }
        render(data);
        try {
            var awards = await tsApi('/api/company-bi/awards');
            renderAwards(awards);
        } catch (e2) { /* non-fatal — το summary είναι το βασικό */ }
        try {
            var portfolio = await tsApi('/api/company-bi/portfolio');
            renderPortfolio(portfolio);
        } catch (e4) { /* non-fatal */ }
        try {
            var backtest = await tsApi('/api/company-bi/backtest');
            renderBacktest(backtest);
        } catch (e5) { /* Enterprise-only — non-fatal */ }
        try {
            var consultant = await tsApi('/api/company-bi/consultant');
            renderConsultant(consultant);
        } catch (e3) { /* non-fatal */ }
        var btn = document.getElementById('cb-consultant-btn');
        if (btn) btn.addEventListener('click', refreshConsultant);
        var optimizer = document.getElementById('cb-optimizer');
        if (optimizer) optimizer.classList.remove('hidden');
        var optBtn = document.getElementById('opt-run');
        if (optBtn) optBtn.addEventListener('click', runOptimizer);
    }

    window.addEventListener('resize', function () {
        charts.forEach(function (c) { c.resize(); });
    });

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', load);
    } else {
        load();
    }
})();
