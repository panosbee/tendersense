/* TenderSense — «Σήμερα» (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }

    function escapeHtml(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function fmtDate(iso) {
        if (!iso) return '';
        try {
            return new Date(iso).toLocaleString('el-GR', {
                day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit',
            });
        } catch (e) { return ''; }
    }

    function card(story, meta, href, accent, drawer) {
        const a = document.createElement('a');
        a.href = href;
        a.className = 'story-card block bg-white border rounded-xl p-4 '
            + (accent || 'border-slate-200');
        a.innerHTML =
            '<p class="text-sm text-slate-800 leading-relaxed">' + escapeHtml(story) + '</p>'
            + (meta
                ? '<div class="text-[11px] text-slate-400 mt-1.5">' + escapeHtml(meta) + '</div>'
                : '');
        if (drawer && drawer.id && typeof window.tsOpenEntityDrawer === 'function') {
            const live = document.createElement('span');
            live.textContent = '🔍 Live Object';
            live.className = 'inline-block mt-2 text-[11px] text-violet-700 font-semibold cursor-pointer hover:underline';
            live.addEventListener('click', function (ev) {
                ev.preventDefault();
                ev.stopPropagation();
                window.tsOpenEntityDrawer(drawer.kind, drawer.id, drawer.title || story);
            });
            a.appendChild(live);
        }
        return a;
    }

    function renderList(listId, secId, items, build) {
        const box = el(listId);
        const sec = el(secId);
        box.innerHTML = '';
        if (!items || !items.length) { sec.classList.add('hidden'); return; }
        items.forEach(it => box.appendChild(build(it)));
        sec.classList.remove('hidden');
    }

    async function tsScoutExplain(key, wrap, btn) {
        btn.disabled = true;
        btn.textContent = '🤖 Αναλύει…';
        try {
            const r = await fetch('/api/today/scout-explain', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json',
                           'Authorization': 'Bearer ' + (localStorage.getItem('ts_token') || '') },
                body: JSON.stringify({ item_key: key })
            });
            const d = await r.json();
            if (!r.ok) throw new Error(d.detail || 'Σφάλμα ανάλυσης');
            const ex = d.explain || {};
            const panel = document.createElement('div');
            panel.style.cssText = 'margin-top:8px;background:#faf5ff;border:1px solid #e9d5ff;'
                + 'border-radius:10px;padding:12px;font-size:12.5px;color:#3b0764;line-height:1.55';
            function row(label, val) {
                return val ? '<div style="margin-bottom:6px"><b>' + label + '</b> '
                    + escapeHtml(val) + '</div>' : '';
            }
            panel.innerHTML =
                row('ΤΙ ΕΙΝΑΙ:', ex.what)
                + row('ΓΙΑΤΙ ΜΑΣ ΑΦΟΡΑ:', ex.why_us)
                + row('ΑΠΟ ΤΟΝ ΓΡΑΦΟ:', ex.from_graph)
                + row('ΤΙ ΠΕΡΙΜΕΝΟΥΜΕ:', ex.expectation)
                + '<div style="color:#9333ea;font-size:11px">β. εμπιστοσύνης: '
                + escapeHtml(ex.confidence || 'medium')
                + (d.cached ? ' · από cache' : '') + '</div>';
            wrap.appendChild(panel);
            btn.textContent = '✓ Αναλύθηκε';
        } catch (e) {
            btn.disabled = false;
            btn.textContent = '🤖 Τι σημαίνει αυτό;';
            alert(e.message || 'Σφάλμα');
        }
    }

    function logout() {
        localStorage.removeItem('ts_token');
        localStorage.removeItem('ts_me_cache');
        localStorage.removeItem('ts_chat_session');
        window.location.href = '/';
    }

    async function loadQuality() {
        // 🧪 Data-quality report — σιωπηλά: δεν σπάει ΠΟΤΕ τη σελίδα.
        try {
            const d = await tsApi('/api/data-quality/report');
            if (!d || !d.available) return;
            const wrap = el('quality-card');
            const sec = el('sec-quality');
            if (!wrap || !sec) return;
            let html = '<p class="text-sm text-slate-800 leading-relaxed">'
                + escapeHtml(d.summary_line || '') + '</p>';
            if (d.narration) {
                html += '<p class="text-sm text-slate-700 leading-relaxed mt-2">'
                    + escapeHtml(d.narration) + '</p>';
            }
            const cs = ((d.findings || {}).amounts || {}).contracts || [];
            if (cs.length) {
                html += '<details class="mt-3 text-xs text-slate-600">'
                    + '<summary class="cursor-pointer text-slate-500 hover:text-slate-800">'
                    + 'Οι ' + cs.length + ' εγγραφές που σηματοδοτήθηκαν</summary>'
                    + '<ul class="mt-2 space-y-2">';
                cs.forEach(function (c) {
                    html += '<li><b>' + escapeHtml(c.adam || '') + '</b> · '
                        + escapeHtml(c.organization || '')
                        + ' — <span style="color:#b91c1c">' + escapeHtml(c.value_text || '') + '</span>'
                        + (c.display_text ? ' → εμφανίζουμε <b>' + escapeHtml(c.display_text) + '</b>' : '')
                        + (c.contractors ? '<div class="text-slate-500">Ανάδοχος: ' + escapeHtml(c.contractors) + '</div>' : '')
                        + '<div class="text-slate-400">' + escapeHtml(c.title || '') + '</div></li>';
                });
                html += '</ul></details>';
            }
            html += '<p class="text-[11px] text-slate-400 mt-2">Τα δεδομένα πηγής (ΚΗΜΔΗΣ) δεν αλλοιώνονται — μόνο σηματοδοτούνται. '
                + 'Τα σύνολα του γράφου φιλτράρουν αυτόματα τις ύποπτες αξίες.</p>';
            wrap.innerHTML = html;
            sec.classList.remove('hidden');
        } catch (e) { /* σιωπηλά */ }
    }

    function fmtEur(v) {
        if (typeof v !== 'number' || !isFinite(v)) return '-';
        return v.toLocaleString('el-GR', { maximumFractionDigits: 0 }) + ' €';
    }

    function renderFinancials(f) {
        const sec = el('sec-financials');
        const box = el('list-financials');
        if (!sec || !box) return;
        box.innerHTML = '';
        if (!f || !f.year) { sec.classList.add('hidden'); return; }
        const ratios = f.ratios || {};
        const a = document.createElement('a');
        a.href = f.link || '/investsense';
        a.className = 'story-card block bg-white border border-indigo-200 rounded-xl p-4';
        a.innerHTML =
            '<div class="flex items-center justify-between gap-2 flex-wrap">'
            + '<div class="text-sm font-bold text-slate-900">' + escapeHtml(f.company_name || '') + '</div>'
            + '<span class="text-[11px] font-semibold text-indigo-700">FY ' + escapeHtml(f.year) + '</span></div>'
            + '<div class="grid grid-cols-2 md:grid-cols-4 gap-2 mt-2 text-xs">'
            + '<div><span class="text-slate-500">Revenue</span><div class="font-bold">' + fmtEur(f.revenue_eur) + '</div></div>'
            + '<div><span class="text-slate-500">EBITDA</span><div class="font-bold">' + fmtEur(f.ebitda_eur) + '</div></div>'
            + '<div><span class="text-slate-500">Net debt / EBITDA</span><div class="font-bold">'
            + escapeHtml(ratios.net_debt_ebitda != null ? ratios.net_debt_ebitda : '-') + '</div></div>'
            + '<div><span class="text-slate-500">Current ratio</span><div class="font-bold">'
            + escapeHtml(ratios.current_ratio != null ? ratios.current_ratio : '-') + '</div></div>'
            + '</div>'
            + '<div class="text-[11px] text-slate-400 mt-2">'
            + escapeHtml(f.provider || f.source || '')
            + (f.as_of ? ' · as of ' + escapeHtml(String(f.as_of).slice(0, 10)) : '')
            + ' · vendor extraction; verify source filing.</div>';
        if (f.vat && typeof window.tsOpenEntityDrawer === 'function') {
            const live = document.createElement('span');
            live.textContent = '🔍 Live Object — ΔΣ, links, findings';
            live.className = 'inline-block mt-2 text-[11px] text-violet-700 font-semibold cursor-pointer hover:underline';
            live.addEventListener('click', function (ev) {
                ev.preventDefault();
                ev.stopPropagation();
                window.tsOpenEntityDrawer('company', f.vat, f.company_name || f.vat);
            });
            a.appendChild(live);
        }
        box.appendChild(a);
        sec.classList.remove('hidden');
    }

    function closeKalchasBrief() {
        const modal = el('kalchas-brief');
        if (modal) modal.classList.add('hidden');
        try {
            localStorage.setItem('ts_kalchas_brief',
                new Date().toISOString().slice(0, 10));
        } catch (e) { /* ignore */ }
    }

    async function loadKalchasBriefing() {
        const modal = el('kalchas-brief');
        const body = el('kalchas-brief-body');
        if (!modal || !body) return;
        try {
            const today = new Date().toISOString().slice(0, 10);
            if (localStorage.getItem('ts_kalchas_brief') === today) return;
            const d = await tsApi('/api/agent/briefing');
            const reports = d.reports || [];
            const findings = d.findings || [];
            const urgent = d.urgent || [];
            if (!reports.length && !findings.length && !urgent.length) return;
            let html = '';
            if (reports.length) {
                html += '<div class="text-sm font-semibold text-slate-800">Τα reports σου είναι έτοιμα:</div>';
                reports.forEach(function (p) {
                    const c = p.counts || {};
                    html += '<a href="/cases" class="block border border-indigo-200 bg-indigo-50 rounded-lg p-3 hover:bg-indigo-100">'
                        + '<div class="font-semibold text-slate-900">' + escapeHtml(p.name || '') + '</div>'
                        + '<div class="text-xs text-slate-600 mt-1">'
                        + (c.tenders || 0) + ' διαγωνισμοί · '
                        + (c.ted || 0) + ' TED · '
                        + (c.deliberations || 0) + ' διαβουλεύσεις · '
                        + (c.no_value || 0) + ' χωρίς αξία</div></a>';
                });
            }
            if (urgent.length) {
                html += '<div class="text-xs text-amber-800 bg-amber-50 border border-amber-200 rounded-lg p-2 mt-2">'
                    + '⏰ ' + urgent.length + ' κοντινές προθεσμίες — η πιο κοντινή: '
                    + escapeHtml(urgent[0].title || '') + '</div>';
            }
            if (findings.length) {
                html += '<div class="text-xs text-slate-600 mt-2">🚩 ' + findings.length
                    + ' findings προς έλεγχο</div>';
            }
            const questions = d.suggested_questions || [];
            if (questions.length) {
                html += '<div class="text-xs text-slate-500 mt-3">Ρώτησέ με:</div>'
                    + '<div class="flex flex-wrap gap-1 mt-1">'
                    + questions.map(function (q) {
                        return '<a href="/chat" class="text-[11px] border border-slate-300 rounded-full px-2 py-0.5 hover:bg-slate-100">'
                            + escapeHtml(q) + '</a>';
                    }).join('') + '</div>';
            }
            body.innerHTML = html;
            modal.classList.remove('hidden');
        } catch (e) { /* silent */ }
    }

    async function loadCaseReports() {
        const sec = el('sec-cases');
        const box = el('list-cases');
        if (!sec || !box) return;
        try {
            const data = await tsApi('/api/reports/profiles?counts=1');
            const items = (data && data.items) || [];
            if (!items.length) { sec.classList.add('hidden'); return; }
            box.innerHTML = '';
            items.forEach(function (p) {
                const a = document.createElement('a');
                a.href = '/cases';
                a.className = 'story-card block bg-white border border-indigo-200 rounded-xl p-4';
                const c = p.counts || {};
                a.innerHTML =
                    '<div class="flex items-center justify-between gap-2 flex-wrap">'
                    + '<div class="text-sm font-bold text-slate-900">' + escapeHtml(p.name || '') + '</div>'
                    + '<span class="text-[11px] text-indigo-700 font-semibold">Άνοιγμα →</span></div>'
                    + '<div class="text-[11px] text-slate-500 mt-1">CPV '
                    + escapeHtml((p.cpv_prefixes || []).join(', ')) + ' · όριο '
                    + escapeHtml(fmtEur(p.min_value_eur)) + '</div>'
                    + '<div class="text-xs text-slate-600 mt-1">'
                    + (c.tenders || 0) + ' διαγωνισμοί · '
                    + (c.ted || 0) + ' TED · '
                    + (c.deliberations || 0) + ' διαβουλεύσεις · '
                    + (c.no_value || 0) + ' χωρίς αξία</div>';
                box.appendChild(a);
            });
            sec.classList.remove('hidden');
        } catch (e) {
            sec.classList.add('hidden');
        }
    }

    function renderMyCompany(c) {
        const host = el('today-company');
        if (!host) return;
        host.innerHTML = '';
        if (!c || !c.vat) return;
        const btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'inline-flex items-center gap-1 rounded-lg border border-violet-200 bg-violet-50 px-3 py-1.5 text-xs font-semibold text-violet-700 hover:bg-violet-100';
        btn.textContent = '🔍 Η εταιρεία μου — ΔΣ, οικονομικά, links';
        btn.addEventListener('click', function () {
            if (typeof window.tsOpenEntityDrawer === 'function') {
                window.tsOpenEntityDrawer('company', c.vat, c.name || c.vat);
            }
        });
        host.appendChild(btn);
    }

    function safeHref(value) {
        const href = String(value || '').trim();
        if (href.startsWith('/') || href.startsWith('https://') || href.startsWith('http://')) {
            return href;
        }
        return '/intel';
    }

    function briefKindLabel(kind, type) {
        if (kind === 'contract_expiry') return 'Renewal';
        if (kind === 'competition') return 'Competition';
        if (kind === 'finding') return type === 'pre_tender' ? 'Opportunity' : 'Risk';
        if (kind === 'signal') return 'Signal';
        return 'Intel';
    }

    async function sendBriefFeedback(itemId, useful, actioned, button) {
        if (!itemId || !button) return;
        const old = button.textContent;
        button.disabled = true;
        button.textContent = '…';
        try {
            await tsApi('/api/intel/brief/feedback', {
                method: 'POST',
                body: { item_id: itemId, useful: useful, actioned: actioned },
            });
            button.textContent = actioned ? '✓ Αναλήφθηκε' : (useful ? '✓ Χρήσιμο' : '✓ Καταγράφηκε');
            button.classList.add('opacity-60');
        } catch (e) {
            button.disabled = false;
            button.textContent = old;
        }
    }

    async function sendBriefOutcome(itemId, outcome, select) {
        if (!itemId || !outcome) return;
        select.disabled = true;
        try {
            await tsApi('/api/intel/brief/outcome', {
                method: 'POST',
                body: { item_id: itemId, outcome: outcome },
            });
            select.classList.add('border-emerald-300', 'bg-emerald-50');
        } catch (e) {
            select.disabled = false;
            select.value = '';
        }
    }

    function renderIntelBrief(brief) {
        const sec = el('sec-intel');
        const box = el('list-intel');
        if (!sec || !box) return;
        box.innerHTML = '';
        const items = (brief && brief.items) || [];
        const monitoring = (brief && brief.monitoring) || {};
        const intro = document.createElement('div');
        intro.className = 'text-[11px] text-slate-500 -mt-1 mb-1';
        intro.textContent = monitoring.entities
            ? 'Παρακολούθηση ' + monitoring.entities
              + (monitoring.entities === 1 ? ' οντότητας · ' : ' οντοτήτων · ')
              + ((monitoring.sources || []).join(' · '))
            : 'Intel Brief — ενεργό για τον οργανισμό σου.';
        box.appendChild(intro);

        if (!items.length) {
            const empty = (brief && brief.empty_state) || {};
            const card = document.createElement('div');
            card.className = 'bg-white border border-violet-100 rounded-xl p-4';
            card.innerHTML =
                '<div class="text-sm font-bold text-slate-900">'
                + escapeHtml(empty.title || 'Το Intel Brief είναι ενεργό.')
                + '</div>'
                + '<div class="text-sm text-slate-600 mt-1">'
                + escapeHtml(empty.body || 'Δεν υπάρχει υλική αλλαγή σήμερα.')
                + '</div>'
                + '<a href="/settings" class="inline-block text-xs text-violet-700 font-semibold hover:underline mt-2">'
                + 'Ρύθμισε το χαρτοφυλάκιό σου →</a>';
            box.appendChild(card);
            sec.classList.remove('hidden');
            return;
        }

        const colors = { critical: '#991b1b', high: '#b45309', medium: '#3730a3', low: '#166534', info: '#475569' };
        items.forEach(function (item) {
            const card = document.createElement('div');
            card.className = 'story-card bg-white border border-violet-200 rounded-xl p-4';
            const evidence = (item.evidence || []).slice(0, 3).map(function (ev) {
                const label = [ev.source, ev.label].filter(Boolean).join(' · ');
                return '<span class="inline-block text-[10px] bg-slate-50 border border-slate-200 text-slate-600 rounded px-1.5 py-0.5 mr-1 mt-1">'
                    + escapeHtml(label) + '</span>';
            }).join('');
            const action = item.action || {};
            const feedback = item.id
                ? '<div class="flex gap-3 mt-2 flex-wrap"><button type="button" data-brief-feedback="useful" data-brief-id="'
                  + escapeHtml(item.id) + '" class="text-[11px] text-emerald-700 hover:underline">Χρήσιμο</button>'
                  + '<button type="button" data-brief-feedback="not" data-brief-id="'
                  + escapeHtml(item.id) + '" class="text-[11px] text-rose-700 hover:underline">Όχι</button>'
                  + '<button type="button" data-brief-feedback="action" data-brief-id="'
                  + escapeHtml(item.id) + '" class="text-[11px] text-violet-700 hover:underline">Το ανέλαβα</button>'
                  + '<select data-brief-outcome data-brief-id="' + escapeHtml(item.id) + '" class="text-[11px] border border-slate-200 rounded px-1 py-0.5 text-slate-600">'
                  + '<option value="">Έκβαση…</option>'
                  + '<option value="won">Κερδίσαμε</option>'
                  + '<option value="lost">Χάσαμε</option>'
                  + '<option value="renewed">Ανανεώθηκε</option>'
                  + '<option value="not_renewed">Δεν ανανεώθηκε</option>'
                  + '<option value="no_bid">Δεν υποβλήθηκε</option>'
                  + '<option value="no_action">Δεν έγινε</option>'
                  + '</select></div>'
                : '';
            card.innerHTML =
                '<div class="flex items-center gap-2 flex-wrap">'
                + '<span class="text-[10px] font-bold uppercase" style="color:' + (colors[item.severity] || '#475569') + '">'
                + escapeHtml(briefKindLabel(item.kind, item.type)) + '</span>'
                + '<span class="text-sm font-bold text-slate-900">' + escapeHtml(item.title || '') + '</span></div>'
                + (item.why_now ? '<div class="text-sm text-slate-700 mt-1">' + escapeHtml(item.why_now) + '</div>' : '')
                + (evidence ? '<div class="mt-1">' + evidence + '</div>' : '')
                + (action.label ? '<a href="' + escapeHtml(safeHref(action.href)) + '" class="inline-block text-xs text-violet-700 font-semibold hover:underline mt-2">'
                    + escapeHtml(action.label) + ' →</a>' : '')
                + feedback;
            box.appendChild(card);
        });
        const more = document.createElement('a');
        more.href = '/intel';
        more.className = 'inline-block text-xs text-violet-700 font-semibold hover:underline mt-1';
        more.textContent = 'Άνοιγμα Intel Room →';
        box.appendChild(more);
        if (brief && brief.disclaimer) {
            const note = document.createElement('div');
            note.className = 'text-[10px] text-slate-400 mt-1';
            note.textContent = brief.disclaimer;
            box.appendChild(note);
        }
        sec.classList.remove('hidden');
    }

    function renderIntel(intel) {
        if (intel && intel.brief) {
            renderIntelBrief(intel.brief);
            return;
        }
        const sec = el('sec-intel');
        const box = el('list-intel');
        if (!sec || !box) return;
        box.innerHTML = '';
        const findings = (intel && intel.findings) || [];
        const links = (intel && intel.links) || [];
        if (!findings.length && !links.length) {
            sec.classList.add('hidden');
            return;
        }
        const colors = {
            critical: '#991b1b', high: '#b45309', medium: '#3730a3',
            low: '#166534', info: '#475569',
        };
        findings.forEach(function (f) {
            const div = document.createElement('div');
            div.className = 'story-card block bg-white border border-violet-200 rounded-xl p-4';
            div.innerHTML =
                '<div class="flex items-center gap-2 flex-wrap">'
                + '<span class="text-[10px] font-bold uppercase" style="color:'
                + (colors[f.severity] || '#475569') + '">' + escapeHtml(f.severity || '') + '</span>'
                + '<span class="text-sm font-bold text-slate-900">' + escapeHtml(f.title || '') + '</span>'
                + '<span class="text-[11px] text-slate-400">' + escapeHtml(f.type || '') + '</span></div>'
                + (f.summary ? '<div class="text-sm text-slate-700 mt-1">' + escapeHtml(f.summary) + '</div>' : '')
                + (f.why_now ? '<div class="text-xs text-slate-500 mt-1">' + escapeHtml(f.why_now) + '</div>' : '');
            box.appendChild(div);
        });
        links.forEach(function (x) {
            const t = x.target || {};
            const c = x.candidate || {};
            const div = document.createElement('div');
            div.className = 'story-card block bg-white border border-indigo-200 rounded-xl p-4';
            const facts = (x.fact_basis || []).slice(0, 3).map(function (fact) {
                return '<span class="inline-block text-[10px] bg-indigo-50 border border-indigo-200 text-indigo-700 rounded px-1.5 py-0.5 mr-1 mt-1">'
                    + escapeHtml(fact) + '</span>';
            }).join('');
            div.innerHTML =
                '<div class="text-sm font-bold text-slate-900">'
                + escapeHtml(t.name || t.vat || '?') + ' ↔ ' + escapeHtml(c.name || c.vat || '?') + '</div>'
                + '<div class="text-[11px] text-slate-500">' + escapeHtml(x.type || '')
                + ' · ' + escapeHtml(x.relation || 'unknown') + ' · ' + escapeHtml(x.status || '')
                + ' · conf ' + Math.round((Number(x.confidence) || 0) * 100) + '%</div>'
                + (x.hypothesis ? '<div class="text-sm text-slate-700 mt-1">' + escapeHtml(x.hypothesis) + '</div>' : '')
                + (facts ? '<div class="mt-1">' + facts + '</div>' : '');
            box.appendChild(div);
        });
        const more = document.createElement('a');
        more.href = '/intel';
        more.className = 'inline-block text-xs text-violet-700 font-semibold hover:underline mt-1';
        more.textContent = 'Άνοιγμα Intel Room →';
        box.appendChild(more);
        sec.classList.remove('hidden');
    }

    document.addEventListener('DOMContentLoaded', async function () {
        const logoutBtn = el('today-logout');
        if (logoutBtn) logoutBtn.addEventListener('click', function (e) { e.preventDefault(); logout(); });
        const intelBox = el('list-intel');
        if (intelBox) intelBox.addEventListener('click', function (e) {
            const btn = e.target.closest('[data-brief-feedback]');
            if (!btn) return;
            e.preventDefault();
            const kind = btn.getAttribute('data-brief-feedback');
            sendBriefFeedback(
                btn.getAttribute('data-brief-id'),
                kind === 'useful' ? true : (kind === 'not' ? false : null),
                kind === 'action',
                btn
            );
        });
        if (intelBox) intelBox.addEventListener('change', function (e) {
            const sel = e.target.closest('[data-brief-outcome]');
            if (!sel) return;
            sendBriefOutcome(
                sel.getAttribute('data-brief-id'), sel.value, sel
            );
        });
        const briefClose = el('kalchas-brief-close');
        if (briefClose) briefClose.addEventListener('click', closeKalchasBrief);
        const brief = el('kalchas-brief');
        if (brief) brief.addEventListener('click', function (e) {
            if (e.target === brief) closeKalchasBrief();
        });

        const token = localStorage.getItem('ts_token');
        if (!token) { window.location.href = '/login'; return; }

        try {
            const d = await tsApi('/api/today');
            el('today-greeting').textContent = d.greeting || '';
            renderMyCompany(d.company);
            renderFinancials(d.financials);
            renderIntel(d.intel);
            loadCaseReports();
            loadKalchasBriefing();

            renderList('list-urgent', 'sec-urgent', d.urgent, function (it) {
                return card(it.story, 'Λήξη: ' + fmtDate(it.deadline_iso) + ' · € ' + it.value_text
                    + ' · match ' + it.match_pct + '%', '/tenders/' + it.tender_id, 'border-rose-200',
                    {kind: 'tender', id: it.tender_id, title: it.story});
            });
            renderList('list-risk', 'sec-risk', d.at_risk, function (it) {
                return card(it.story, 'Λήξη: ' + fmtDate(it.deadline_iso) + ' · match ' + it.match_pct + '%',
                    '/tenders/' + it.tender_id, 'border-orange-200',
                    {kind: 'tender', id: it.tender_id, title: it.story});
            });
            renderList('list-overnight', 'sec-overnight', d.overnight, function (it) {
                return card(
                    'Βρέθηκε νέο match ' + it.match_pct + '% — «' + it.title + '» του ' + it.authority
                    + ' (' + it.value_text + ').',
                    'Λήξη: ' + fmtDate(it.deadline_iso),
                    '/tenders/' + it.tender_id, 'border-indigo-200',
                    {kind: 'tender', id: it.tender_id, title: it.title});
            });
            renderList('list-ahead', 'sec-ahead', d.ahead, function (it) {
                return card(it.story, null, it.link, 'border-violet-200',
                    it.tender_id ? {kind: 'tender', id: it.tender_id, title: it.story} : null);
            });

            // 🔭 Scout — τι εντόπισε πριν την προκήρυξη (verdicts, χωρίς lazy AI)
            renderList('list-scout', 'sec-scout', (d.scout && d.scout.items) || [], function (it) {
                var meta = it.score_pct + '%'
                    + (it.reason ? ' · ' + it.reason : '')
                    + (it.corpus ? ' · ' + it.corpus : '');
                var c = card(it.story, meta, it.url || '/radar', 'border-fuchsia-200',
                    it.tender_id ? {kind: 'tender', id: it.tender_id, title: it.story} : null);
                var wrap = document.createElement('div');
                wrap.appendChild(c);
                if (it.id) {
                    var b = document.createElement('button');
                    b.textContent = '🤖 Τι σημαίνει αυτό;';
                    b.style.cssText = 'margin-top:6px;background:#fdf4ff;color:#86198f;'
                        + 'border:1px solid #f0abfc;border-radius:8px;padding:5px 12px;'
                        + 'font-size:12px;font-weight:700;cursor:pointer';
                    b.onclick = function () { tsScoutExplain(it.id, wrap, b); };
                    wrap.appendChild(b);
                }
                return wrap;
            });

            // 🧾 Καθημερινή ροή: τι ανέβασε (7 μέρες!)
            (function () {
                var re = d.recent_expenses;
                var sec = el('sec-expenses');
                var box = el('list-expenses');
                if (!re || (!re.count && !re.pending)) { if (sec) sec.classList.add('hidden'); return; }
                if (!box) return;
                var cats = { purchase: 'Αγορές', payroll: 'Μισθοδοσία', expense: 'Έξοδα' };
                var parts = (re.by_category || []).map(function (c) {
                    return (cats[c.category] || c.category) + ': ' + c.total_eur + '€';
                });
                var story = 'Την τελευταία εβδομάδα ανέβασες ' + re.count + ' γραμμές κόστους'
                    + (re.total_eur ? ' (σύνολο ' + re.total_eur + '€)' : '')
                    + (parts.length ? ' — ' + parts.join(' · ') : '') + '.';
                if (re.pending) story += ' ⏳ ' + re.pending + ' τιμολόγια σε εκκρεμότητα — επιβεβαίωσέ τα!';
                box.innerHTML = '';
                box.appendChild(card(story, null, '/knowledge#margin', 'border-lime-200'));
                sec.classList.remove('hidden');
            })();

            // 🧾 Margin alerts (τιμές υλικών από τα τιμολόγια!)
            renderList('list-margin', 'sec-margin', d.margin_alerts || [], function (it) {
                return card(it.story, it.change_pct + '%', it.link || '/company-bi',
                            'border-lime-200');
            });

            // 🕵️ Dark signals — νέα σήματα για ΕΡΓΑ ΣΟΥ (συνδετήρας!)
            renderList('list-dark', 'sec-dark', d.dark_alerts || [], function (it) {
                return card(it.story, it.label || null, it.link || '/darkroom',
                            'border-slate-300');
            });

            // Φ2.2 — υπηρεσίες που ταιριάζουν σε έργα
            renderList('list-services', 'sec-services', d.services, function (it) {
                return card(it.story, it.value_text ? ('Αξία: ' + it.value_text) : null,
                    '/tenders/' + it.tender_id, 'border-teal-200',
                    {kind: 'tender', id: it.tender_id, title: it.story});
            });

            // Φ2.1 — προφίλ ικανοτήτων (nudge)
            const capSection = el('sec-capabilities');
            const capBox = el('list-capabilities');
            if (capBox) capBox.innerHTML = '';
            if (d.capabilities && d.capabilities.nudge) {
                capBox.appendChild(card(d.capabilities.nudge, null, '/capabilities', 'border-amber-200'));
                capSection.classList.remove('hidden');
            } else {
                capSection.classList.add('hidden');
            }

            const ready = el('list-ready');
            const secReady = el('sec-ready');
            ready.innerHTML = '';
            if (d.ready_work && d.ready_work.message) {
                secReady.classList.remove('hidden');
                const div = document.createElement('a');
                div.href = '/drafts';
                div.className = 'story-card block bg-white border border-emerald-200 rounded-xl p-4';
                div.innerHTML = '<p class="text-sm text-slate-800 leading-relaxed">' + escapeHtml(d.ready_work.message) + '</p>';
                ready.appendChild(div);
            } else {
                secReady.classList.add('hidden');
            }

            const sections = document.querySelectorAll('main section:not(.hidden)');
            if (!sections.length) {
                el('today-greeting').textContent =
                    'Καλημέρα. Σήμερα δεν υπάρχει κάτι επείγον — αλλά ο ορίζοντας έχει πράγματα.';
            }
            loadQuality();
        } catch (e) {
            el('today-greeting').textContent = '';
            const err = el('today-error');
            err.textContent = e.message || 'Αποτυχία φόρτωσης';
            err.classList.remove('hidden');
        }
    });
})();
