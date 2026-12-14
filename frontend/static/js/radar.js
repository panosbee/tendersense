/* TenderSense — Pre-Tender Radar (plain DOM render, no Alpine) */

(function () {
    'use strict';

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function el(id) {
        return document.getElementById(id);
    }

    function chips(sectors, cls) {
        return (sectors || []).slice(0, 3).map(function (s) {
            return '<span class="radar-chip ' + cls + '">' + esc(s) + '</span>';
        }).join('');
    }

    function relBadge(it) {
        var r = it && it.relevance;
        if (!r || !r.reason) return '';
        var pct = Math.round((r.score != null ? r.score : (r.confidence || 0)) * 100);
        var icon = r.relevant === true ? '🎯 ' + pct + '%'
            : (r.relevant === false ? '✖ άσχετο' : '🤔 αποχή');
        return '<div style="font-size:11px;color:#6d28d9;background:#f5f3ff;border-radius:6px;padding:3px 6px;margin-top:5px">'
            + '🤖 ' + icon + ' · ' + esc(r.reason) + '</div>';
    }

    function renderTed(items) {
        if (!items.length) {
            el('radar-ted').innerHTML = '<p class="text-sm text-slate-400 radar-grid">Δεν υπάρχουν TED προκηρύξεις για το domain σου αυτή τη στιγμή — θα εμφανιστούν εδώ μόλις δημοσιευτούν.</p>';
            return;
        }
        el('radar-ted').innerHTML = items.map(function (t) {
            return '<div class="radar-card">'
                + '<div class="flex items-start justify-between gap-2"><div class="min-w-0">'
                + '<div class="radar-title">' + esc(t.title) + '</div>'
                + '<div class="radar-sub">' + esc(t.publication_date || '')
                + (t.cpv_codes && t.cpv_codes.length ? ' · CPV ' + esc(t.cpv_codes.slice(0, 2).join(', ')) : '')
                + '</div>'
                + '<div class="flex flex-wrap gap-1 mt-2">' + chips(t.sectors, 'bg-indigo-50 text-indigo-700') + '</div>'
                + '</div>'
                + '<span class="shrink-0 text-[10px] px-2 py-1 rounded bg-emerald-100 text-emerald-700 font-bold">⚡ EARLY</span></div>'
                + '<div class="mt-2 flex gap-2">'
                + '<a href="' + esc(t.html_url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline">TED ↗</a>'
                + '<a href="/api/awards/ted-render/' + esc(t.publication_number) + '?format=PDF&language=el" target="_blank" class="text-xs text-slate-500 hover:underline">PDF (ΕΛ) ↓</a>'
                + '</div>' + relBadge(t) + '</div>';
        }).join('');
    }

    function renderSites(items) {
        if (!items.length) {
            el('radar-sites-section').style.display = 'none';
            return;
        }
        el('radar-sites-section').style.display = '';
        el('radar-sites').innerHTML = items.map(function (s) {
            return '<div class="radar-card">'
                + '<div class="radar-title break-all">' + esc(s.url) + '</div>'
                + '<div class="radar-sub">άλλαξε ' + esc(s.changed_at || '') + '</div>'
                + '<div class="flex flex-wrap gap-1 mt-2">' + chips(s.sectors, 'bg-indigo-50 text-indigo-700') + '</div>'
                + '<a href="' + esc(s.url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline mt-1 inline-block">Άνοιγμα ↗</a>'
                + relBadge(s)
                + '</div>';
        }).join('');
    }

    function renderSignals(items) {
        el('radar-signals').innerHTML = items.map(function (s) {
            var isConsult = (s.signal_type || '').indexOf('διαβούλευση') >= 0;
            return '<div class="radar-card">'
                + '<div class="radar-title">' + esc(s.subject) + '</div>'
                + '<div class="flex items-center gap-2 mt-1.5">'
                + '<span class="radar-chip ' + (isConsult ? 'bg-sky-100 text-sky-700' : 'bg-amber-100 text-amber-700') + '">' + esc(s.signal_type) + '</span>'
                + '<span class="text-xs text-slate-500">' + esc((s.organization || '').slice(0, 40)) + '</span>'
                + '</div>'
                + '<a href="' + esc(s.url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline mt-1 inline-block">Διαύγεια ↗</a>'
                + relBadge(s)
                + '</div>';
        }).join('');
    }

    function renderFunding(items) {
        el('radar-funding').innerHTML = items.map(function (f) {
            return '<div class="radar-card">'
                + '<div class="radar-title">' + esc(f.subject) + '</div>'
                + '<div class="flex items-center gap-2 mt-1.5">'
                + '<span class="radar-chip bg-emerald-100 text-emerald-700">' + esc(f.call_type) + '</span>'
                + '<span class="text-xs text-slate-500">' + esc((f.organization || '').slice(0, 40)) + '</span>'
                + '</div>'
                + '<a href="' + esc(f.url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline mt-1 inline-block">Διαύγεια ↗</a>'
                + relBadge(f)
                + '</div>';
        }).join('');
    }

    function renderLifecycle(items) {
        var sec = el('radar-lifecycle-section');
        if (!items || !items.length) {
            if (sec) sec.style.display = 'none';
            return;
        }
        if (sec) sec.style.display = '';
        el('radar-lifecycle').innerHTML = items.map(function (p) {
            var c0 = (p.contracts || [])[0] || {};
            var pay = p.payments || {};
            var who = (c0.contractors || []).join(', ').slice(0, 50);
            var val = c0.value_eur ? '€ ' + fmtMoney(c0.value_eur) : '';
            var conf = c0.link_method === 'probabilistic_title' && c0.link_confidence
                ? ' · σύνδεση ' + Math.round(c0.link_confidence * 100) + '%'
                : '';
            return '<div class="radar-card" style="border-left:3px solid #059669">'
                + '<div class="radar-title" title="' + esc(p.canonical_title || '') + '">'
                + esc((p.canonical_title || '').slice(0, 140)) + '</div>'
                + '<div class="radar-sub">' + esc((p.authorities || []).join(', ').slice(0, 60)) + '</div>'
                + '<div style="font-size:12px;color:#065f46;margin-top:6px">'
                + '✅ Κατακυρώθηκε' + (who ? ' · ' + esc(who) : '') + (val ? ' · ' + esc(val) : '')
                + esc(conf) + '</div>'
                + (pay && pay.count
                    ? '<div style="font-size:12px;color:#475569;margin-top:2px">💶 ' + esc(pay.count)
                      + ' πληρωμές' + (pay.total_paid_eur ? ' · € ' + fmtMoney(pay.total_paid_eur) : '')
                      + (pay.last_paid_at ? ' · τελευταία ' + esc(String(pay.last_paid_at).slice(0, 10)) : '')
                      + '</div>'
                    : '')
                + (c0.computed_expiry || c0.end
                    ? '<div style="font-size:12px;color:#b45309;margin-top:2px">⏰ Λήγει '
                      + esc(String(c0.computed_expiry || c0.end).slice(0, 10))
                      + ' — 🔁 επαναπροκήρυξη στον ορίζοντα</div>'
                    : '')
                + '<div class="proj-actions" style="margin-top:8px">'
                + '<button class="proj-chat-btn" data-key="' + esc(p.key) + '" '
                + 'data-title="' + esc((p.canonical_title || '').slice(0, 120)) + '">💬 Τι σημαίνει για μένα;</button>'
                + '</div></div>';
        }).join('');
        document.querySelectorAll('#radar-lifecycle .proj-chat-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                openProjectChat(btn.getAttribute('data-key'), btn.getAttribute('data-title'));
            });
        });
    }

    function renderOther(other) {
        var counts = other.counts || {};
        var total = (counts.signals || 0) + (counts.funding || 0) + (counts.deliberations || 0)
            + (counts.sites || 0) + (counts.projects || 0) + (counts.twins || 0);
        var holder = el('radar-other');
        if (!holder || !total) return;
        var body = '';
        var escLocal = function (s) {
            return String(s == null ? '' : s)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
        };
        var groups = [
            ['Σήματα Διαύγειας', other.signals || [], 'subject'],
            ['Προσκλήσεις & Εντάξεις', other.funding || [], 'subject'],
            ['Διαβουλεύσεις', other.deliberations || [], 'title'],
            ['Έργα γράφου', other.projects || [], 'canonical_title'],
            ['Twins', other.twins || [], 'project_title'],
        ];
        groups.forEach(function (g) {
            if (!g[1].length) return;
            body += '<div class="radar-section-title" style="margin-top:10px">' + escLocal(g[0]) + ' (' + g[1].length + ')</div>';
            body += g[1].map(function (it) {
                return '<div class="radar-card" style="opacity:0.85">'
                    + '<div class="radar-title" style="font-size:12px">' + escLocal(String(it[g[2]] || '').slice(0, 120)) + '</div>'
                    + '</div>';
            }).join('');
        });
        body += '<div class="radar-sub" style="margin-top:10px">Χωρίς σαφές αντικείμενο ή εκτός του δικού σου — '
            + 'η τίμια αποχή τα κρατάει εδώ αντί να τα κρίνει.</div>';
        holder.innerHTML =
            '<button id="radar-other-toggle" style="background:#f1f5f9;border:1px solid #e2e8f0;border-radius:8px;'
            + 'padding:8px 12px;font-size:12px;font-weight:600;color:#475569;cursor:pointer">'
            + '📦 Λοιπά εκτός αντικειμένου (' + total + ') — εμφάνιση</button>'
            + '<div id="radar-other-body" style="display:none;margin-top:8px">' + body + '</div>';
        document.getElementById('radar-other-toggle').addEventListener('click', function () {
            var b = document.getElementById('radar-other-body');
            var on = b.style.display !== 'none';
            b.style.display = on ? 'none' : '';
            this.textContent = on
                ? '📦 Λοιπά εκτός αντικειμένου (' + total + ') — εμφάνιση'
                : '📦 Λοιπά εκτός αντικειμένου (' + total + ') — απόκρυψη';
        });
    }

    function renderFuture(items, emptyMsg) {
        if (!items.length) {
            el('radar-future').innerHTML = '';
            el('radar-future-empty').textContent = emptyMsg || 'Καμία αναμενόμενη προκήρυξη στον ορίζοντα.';
            el('radar-future-empty').style.display = '';
            return;
        }
        el('radar-future-empty').style.display = 'none';
        el('radar-future').innerHTML = items.map(function (f) {
            var title = f.kind === 'recurrence'
                ? 'CPV ' + esc(f.cpv6) + ' — ' + esc(f.authority || '')
                : esc((f.title || '').slice(0, 120));
            var titleAttr = f.kind === 'recurrence' ? title : esc(f.title || '');
            var line = f.kind === 'recurrence'
                ? 'ξαναβγαίνει σε ~' + esc(f.expected_in_months) + ' μήνες · κύκλος ' + esc(f.cycle_months) + ' μήνες · n=' + esc(f.n)
                : 'λήγει σε ~' + esc(f.expires_in_months) + ' μήνες · ' + esc(f.authority || '');
            var val = (f.avg_value_eur || f.contract_budget_eur)
                ? '<div class="text-xs text-slate-700 mt-1">€ ' + fmtMoney(f.avg_value_eur || f.contract_budget_eur) + ' (μέση/προϋπ. αξία)</div>'
                : '';
            return '<div class="radar-card">'
                + '<div class="radar-title" title="' + titleAttr + '">' + title + '</div>'
                + '<div class="radar-sub">' + line + '</div>'
                + '<div class="text-[10px] text-slate-400 mt-0.5">' + esc(f.p_publication_basis || '') + '</div>'
                + val
                + relBadge(f)
                + '</div>';
        }).join('');
    }

    function fmtMoney(n) {
        var v = Number(n) || 0;
        if (Math.abs(v) >= 1e6) return (v / 1e6).toFixed(1) + 'M';
        if (Math.abs(v) >= 1e3) return (v / 1e3).toFixed(1) + 'k';
        return v.toFixed(0);
    }

    var STAGE_LABEL = {
        funding_call: 'Πρόσκληση', included: 'Ένταξη', technical_sheet: 'Τεχνικό δελτίο',
        feasibility: 'Σκοπιμότητα', commitment: 'Ανάληψη', programmatic: 'Προγραμματική',
        budget_revision: 'Τροποποίηση', consultation: 'Διαβούλευση', tendered: 'Προκήρυξη',
        awarded: 'Κατακύρωση', contract: 'Σύμβαση', payments: 'Πληρωμές',
    };
    var STAGE_ORDER = ['funding_call', 'included', 'technical_sheet', 'feasibility',
        'commitment', 'programmatic', 'budget_revision', 'consultation', 'tendered',
        'awarded', 'contract', 'payments'];

    function nextStage(p) {
        var seen = {};
        (p.stage_history || []).forEach(function (s) { seen[s.stage] = true; });
        for (var i = 0; i < STAGE_ORDER.length; i++) {
            if (!seen[STAGE_ORDER[i]]) return STAGE_ORDER[i];
        }
        return null;
    }

    function renderProjects(items, note, twinKeys) {
        el('radar-projects-note').textContent = note || '';
        twinKeys = twinKeys || {};
        if (!items.length) {
            el('radar-projects').innerHTML = '<p class="text-sm text-slate-400 radar-grid">Ο γράφος έργου δεν έχει ακόμα έργα στο domain σου — χτίζεται καθημερινά από τις αποφάσεις Διαύγειας.</p>';
            return;
        }
        el('radar-projects').innerHTML = items.map(function (p) {
            var seen = {};
            var steps = '';
            (p.stage_history || []).forEach(function (s) {
                var key = s.stage;
                if (seen[key]) return;
                seen[key] = true;
                var d = (s.date || '').slice(0, 10);
                var cls = 'proj-step' + (key === 'tendered' ? ' tendered' : '');
                steps += '<span class="' + cls + '">' + esc(STAGE_LABEL[key] || key)
                    + (d ? ' · ' + d : '') + '</span>';
            });
            var next = nextStage(p);
            if (next && next !== 'tendered' && !seen[next]) {
                steps += '<span class="proj-step next">⏳ ' + esc(STAGE_LABEL[next] || next)
                    + ' — αναμένεται</span>';
            } else if (next === 'tendered' && !seen.tendered) {
                steps += '<span class="proj-step next">⏳ Προκήρυξη — αναμένεται</span>';
            }
            var sub = esc((p.authorities || []).join(', ').slice(0, 60));
            if (p.mis_codes && p.mis_codes.length) sub += ' · ΟΠΣ ' + esc(p.mis_codes.slice(0, 2).join(', '));
            // 🧬 Ζωή ΜΕΤΑ την προκήρυξη (contracts + payments από ΚΗΜΔΗΣ)
            var postTender = '';
            var contracts = p.contracts || [];
            if (contracts.length) {
                var c0 = contracts[0];
                var val = c0.value_eur ? '€ ' + fmtMoney(c0.value_eur) : '';
                var who = (c0.contractors || []).join(', ').slice(0, 60);
                postTender += '<div style="font-size:11px;color:#065f46;background:#ecfdf5;border:1px solid #a7f3d0;'
                    + 'border-radius:6px;padding:4px 8px;margin-top:6px">'
                    + '✅ Κατακυρώθηκε' + (who ? ' · ' + esc(who) : '') + (val ? ' · ' + esc(val) : '') + '</div>';
                var pay = p.payments || {};
                if (pay && pay.count) {
                    postTender += '<div style="font-size:11px;color:#475569;margin-top:4px">'
                        + '💶 ' + esc(pay.count) + ' πληρωμές'
                        + (pay.total_paid_eur ? ' · σύνολο € ' + fmtMoney(pay.total_paid_eur) : '')
                        + (pay.last_paid_at ? ' · τελευταία ' + esc(String(pay.last_paid_at).slice(0, 10)) : '')
                        + '</div>';
                }
                if (c0.computed_expiry || c0.end) {
                    postTender += '<div style="font-size:11px;color:#b45309;margin-top:2px">'
                        + '⏰ Λήγει ' + esc(String(c0.computed_expiry || c0.end).slice(0, 10))
                        + ' — 🔁 επαναπροκήρυξη στον ορίζοντα</div>';
                }
            }
            return '<div class="radar-card" data-proj-key="' + esc(p.key) + '">'
                + '<div class="radar-title" title="' + esc(p.canonical_title || '') + '">'
                + esc((p.canonical_title || '').slice(0, 140)) + '</div>'
                + '<div class="radar-sub">' + sub + '</div>'
                + '<div class="proj-timeline">' + steps + '</div>'
                + postTender
                + '<div class="proj-actions">'
                + '<button class="proj-chat-btn" data-key="' + esc(p.key) + '" '
                + 'data-title="' + esc((p.canonical_title || '').slice(0, 120)) + '">'
                + '💬 Τι σημαίνει για μένα;</button>'
                + (twinKeys[p.key]
                    ? '<button class="proj-twin-btn" data-key="' + esc(p.key) + '">🔮 Future Twin</button>'
                    : '<span style="font-size:11px;color:#94a3b8;padding:6px 8px">⏳ twin — ο μετρητής γεμίζει</span>')
                + '</div>'
                + '</div>';
        }).join('');
        document.querySelectorAll('#radar-projects .proj-chat-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                openProjectChat(btn.getAttribute('data-key'), btn.getAttribute('data-title'));
            });
        });
        document.querySelectorAll('#radar-projects .proj-twin-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                openTwinModal(btn.getAttribute('data-key'));
            });
        });
    }

    function renderTwins(items) {
        if (!items.length) {
            el('radar-twins-section').style.display = 'none';
            return;
        }
        el('radar-twins-section').style.display = '';
        var withForecast = items.filter(function (t) {
            var f = t.fields || {};
            return !(f.budget || {}).abstained;
        }).length;
        var withFull = items.filter(function (t) {
            var f = t.fields || {};
            return !(f.budget || {}).abstained && !(f.cpv_families || {}).abstained;
        }).length;
        el('radar-twins-stats').textContent =
            'Ο μετρητής είναι ζωντανός: ' + withForecast + ' με προϋπολογισμό · '
            + withFull + ' με πλήρη πρόβλεψη · κάθε κλειστή ιστορική αλυσίδα '
            + 'γεμίζει τα υπόλοιπα πεδία αυτόματα (n≥10 → παράθυρο δημοσίευσης).';
        el('radar-twins').innerHTML = items.map(function (t) {
            var f = t.fields || {};
            var windowF = f.publication_window || {};
            var budgetF = f.budget || {};
            var line = '';
            if (!windowF.abstained && windowF.value && windowF.value.from) {
                line += '<div style="font-size:12px;color:#0f172a;margin-top:4px">📅 ' + esc(windowF.value.from.slice(0, 10)) + ' → ' + esc(windowF.value.to.slice(0, 10)) + '</div>';
            }
            if (!budgetF.abstained && budgetF.value && budgetF.value.last) {
                line += '<div style="font-size:12px;color:#0f172a;margin-top:2px">💰 € ' + fmtMoney(budgetF.value.last) + ' <span style="color:#94a3b8">(€ ' + fmtMoney(budgetF.value.min) + '–' + fmtMoney(budgetF.value.max) + ')</span></div>';
            }
            if (!(f.cpv_families || {}).abstained && f.cpv_families.value) {
                line += '<div style="font-size:11px;color:#475569;margin-top:2px">🏷 CPV ' + esc((f.cpv_families.value || []).join(', ')) + '</div>';
            }
            var abCount = (t.abstention_reasons || []).length;
            line += '<div style="font-size:10px;color:#94a3b8;margin-top:4px">'
                + 'βεβαιότητα ' + Math.round((t.overall_confidence || 0) * 100) + '%'
                + (abCount ? ' · ' + abCount + ' πεδία σε αποχή' : '')
                + '</div>';
            return '<div class="radar-card" style="border-left:3px solid #6366f1">'
                + '<div class="radar-title" title="' + esc(t.project_title || '') + '">'
                + esc((t.project_title || '').slice(0, 120)) + '</div>'
                + '<div class="radar-sub">' + esc(t.authority || '') + '</div>'
                + line
                + relBadge(t)
                + '<div class="proj-actions">'
                + '<button class="proj-twin-btn" data-key="' + esc(t.key) + '">🔮 Άνοιγμα twin</button>'
                + '<button class="proj-chat-btn" data-key="' + esc(t.key) + '" data-title="' + esc((t.project_title || '').slice(0, 120)) + '">💬</button>'
                + '</div>'
                + '</div>';
        }).join('');
        document.querySelectorAll('#radar-twins .proj-twin-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                openTwinModal(btn.getAttribute('data-key'));
            });
        });
        document.querySelectorAll('#radar-twins .proj-chat-btn').forEach(function (btn) {
            btn.addEventListener('click', function () {
                openProjectChat(btn.getAttribute('data-key'), btn.getAttribute('data-title'));
            });
        });
    }

    // ── 🔮 Future Twin modal ───────────────────────────────────────────
    function eligibilityHtml(value) {
        var analogues = (value && value.from_analogues) || [];
        if (!analogues.length) return '';
        var html = '';
        analogues.forEach(function (a, idx) {
            html += '<div style="margin-top:6px;font-size:11px;color:#64748b">'
                + 'Από ανάλογη διακήρυξη: «' + esc((a.tender || '').slice(0, 80)) + '…»</div>';
            (a.required_documents || []).forEach(function (d) {
                var badge = d.mandatory
                    ? '<span style="background:#fee2e2;color:#991b1b;border-radius:4px;padding:0 5px;font-size:10px;font-weight:700">ΥΠΟΧΡΕΩΤΙΚΟ</span>'
                    : '<span style="background:#f1f5f9;color:#475569;border-radius:4px;padding:0 5px;font-size:10px">προαιρετικό</span>';
                html += '<div style="margin-top:4px;font-size:12px;color:#0f172a">'
                    + esc(d.name || '') + ' ' + badge
                    + (d.notes ? '<div style="font-size:10px;color:#94a3b8">' + esc(d.notes) + '</div>' : '')
                    + '</div>';
            });
        });
        return '<div style="margin-top:4px">' + html + '</div>';
    }

    function fieldBlock(label, f) {
        if (!f) return '';
        if (f.abstained) {
            return '<div style="background:#f8fafc;border:1px solid #cbd5e1;border-radius:8px;padding:8px 10px;margin-top:8px">'
                + '<div style="font-size:11px;font-weight:700;color:#475569">' + esc(label) + ' — ⏳ μετρητής σε εξέλιξη</div>'
                + '<div style="font-size:12px;color:#64748b;margin-top:2px">' + esc(f.abstention_reason || '') + '. Το πεδίο γεμίζει μόνο του καθώς κλείνουν ιστορικές αλυσίδες — ποτέ εικασία.</div>'
                + '</div>';
        }
        var v = '';
        if (f.value && typeof f.value === 'object') {
            if (f.value.from_analogues) {
                v = eligibilityHtml(f.value);
            } else if (f.value.from) {
                v = f.value.from.slice(0, 10) + ' → ' + f.value.to.slice(0, 10);
            } else if (f.value.min != null) {
                v = '€ ' + fmtMoney(f.value.min) + ' – € ' + fmtMoney(f.value.max);
            } else if (f.value.estimated_lots != null) {
                v = f.value.estimated_lots + ' τμήματα (εύρος ' + (f.value.range || []).join('–')
                    + ' από ' + f.value.analogues + ' ανάλογες)';
            } else if (Array.isArray(f.value)) {
                v = f.value.join(', ');
            } else {
                v = JSON.stringify(f.value);
            }
        } else {
            v = String(f.value == null ? '—' : f.value);
        }
        return '<div style="background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px;margin-top:8px">'
            + '<div style="font-size:11px;font-weight:700;color:#334155">' + esc(label) + '</div>'
            + '<div style="font-size:13px;color:#0f172a;margin-top:2px">' + v + '</div>'
            + '<div style="font-size:10px;color:#94a3b8;margin-top:2px">βεβαιότητα ' + Math.round((f.confidence || 0) * 100) + '% · ' + esc(f.derivation_method || '') + '</div>'
            + '</div>';
    }

    async function openTwinModal(key) {
        var token = localStorage.getItem('ts_token');
        var res = await fetch('/api/agent/twins/' + encodeURIComponent(key), {
            headers: { 'Authorization': 'Bearer ' + token }
        });
        if (!res.ok) return;
        var t = await res.json();
        var f = t.fields || {};
        var modal = document.createElement('div');
        modal.id = 'ts-twin-modal';
        modal.style.cssText = 'position:fixed;inset:0;z-index:70;background:rgba(15,23,42,.5);display:flex;align-items:center;justify-content:center;padding:16px';
        modal.innerHTML =
            '<div style="background:#fff;border-radius:16px;max-width:560px;width:100%;max-height:84vh;overflow-y:auto;box-shadow:0 20px 50px rgba(0,0,0,.3)">'
            + '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0">'
            + '<div><div style="font-weight:800;color:#0f172a;font-size:15px">🔮 Future Tender Twin — v' + esc(t.version) + '</div>'
            + '<div style="font-size:11px;color:#94a3b8">' + esc((t.project_title || '').slice(0, 90)) + '</div></div>'
            + '<button id="ts-twin-close" style="border:none;background:none;font-size:20px;cursor:pointer;color:#64748b">✕</button></div>'
            + '<div style="padding:14px 18px">'
            + '<div style="font-size:12px;color:#64748b">Η πιθανότερη μελλοντική διακήρυξη, ΠΡΙΝ δημοσιευθεί. Κάθε πεδίο με πηγή — όπου το δείγμα δεν αντέχει, το σύστημα απέχει.</div>'
            + '<div style="font-size:11px;background:#eef2ff;border:1px solid #c7d2fe;border-radius:8px;padding:6px 10px;margin-top:8px;color:#3730a3">'
            + '⏳ Ο μετρητής τρέχει: κάθε κλειστή ιστορική αλυσίδα (ένταξη→προκήρυξη) ενισχύει την πρόβλεψη. '
            + '<span id="ts-twin-meter">Όταν φτάσει n≥10, το παράθυρο δημοσίευσης γεμίζει αυτόματα.</span>'
            + '</div>'
            + fieldBlock('📅 Παράθυρο δημοσίευσης', f.publication_window)
            + fieldBlock('💰 Προϋπολογισμός', f.budget)
            + fieldBlock('🏷 CPV οικογένειες', f.cpv_families)
            + fieldBlock('🎯 Πιθανότητα εμφάνισης', f.occurrence)
            + fieldBlock('📦 Τμήματα (lots)', f.lots)
            + fieldBlock('📋 Απαιτήσεις επιλεξιμότητας', f.eligibility)
            + '</div>'
            + '<div style="padding:0 18px 16px;display:flex;gap:8px">'
            + '<button id="ts-twin-analyze" style="flex:1;background:#4f46e5;color:#fff;border:none;border-radius:10px;padding:10px;font-weight:700;cursor:pointer">💪 Ανάλυση για μένα</button>'
            + '<button id="ts-twin-actions" style="flex:1;background:#059669;color:#fff;border:none;border-radius:10px;padding:10px;font-weight:700;cursor:pointer">📋 Δράσεις</button>'
            + '<button id="ts-twin-chat" style="flex:1;background:#0f172a;color:#fff;border:none;border-radius:10px;padding:10px;font-weight:700;cursor:pointer">💬 Ρώτα</button>'
            + '</div>'
            + '<div id="ts-twin-actions-holder" style="padding:0 18px 16px"></div>'
            + '</div>';
        document.body.appendChild(modal);
        modal.addEventListener('click', function (e) { if (e.target === modal) modal.remove(); });
        document.getElementById('ts-twin-close').addEventListener('click', function () { modal.remove(); });
        document.getElementById('ts-twin-chat').addEventListener('click', function () {
            modal.remove();
            openProjectChat(key, t.project_title || '');
        });
        document.getElementById('ts-twin-actions').addEventListener('click', function () {
            loadActionPlan(key, document.getElementById('ts-twin-actions-holder'));
        });
        document.getElementById('ts-twin-analyze').addEventListener('click', async function () {
            var r2 = await fetch('/api/agent/twins/' + encodeURIComponent(key) + '/analysis', {
                headers: { 'Authorization': 'Bearer ' + token }
            });
            if (!r2.ok) return;
            var a = await r2.json();
            var html = '<div style="margin-top:14px;border-top:1px solid #e2e8f0;padding-top:12px">'
                + '<div style="font-size:13px;font-weight:800;color:#0f172a">💪 Ετοιμότητα: ' + Math.round((a.overall_readiness || 0) * 100) + '%</div>'
                + '<div style="font-size:11px;color:#64748b;margin-top:2px">'
                + 'τεχνική ' + Math.round((a.readiness.technical || 0) * 100) + '% · αναφορές ' + Math.round((a.readiness.reference || 0) * 100) + '% · χρηματοοικονομική ' + Math.round((a.readiness.financial || 0) * 100) + '%</div>';
            (a.gaps || []).forEach(function (g) {
                var color = g.gap_severity === 'HIGH' ? '#dc2626' : (g.gap_severity === 'MEDIUM' ? '#d97706' : (g.gap_severity === 'UNKNOWN' ? '#64748b' : '#059669'));
                html += '<div style="margin-top:8px;background:#f8fafc;border-left:3px solid ' + color + ';padding:6px 10px;border-radius:4px">'
                    + '<span style="font-size:11px;font-weight:700;color:' + color + '">' + esc(g.gap_severity) + '</span>'
                    + ' <span style="font-size:12px;color:#0f172a">' + esc(g.required_capability || '') + '</span>'
                    + '<div style="font-size:11px;color:#64748b;margin-top:2px">' + esc(g.reason || '') + '</div></div>';
            });
            html += '</div>';
            var holder = document.createElement('div');
            holder.innerHTML = html;
            modal.querySelector('#ts-twin-analyze').style.display = 'none';
            modal.querySelector('#ts-twin-chat').style.display = 'none';
            modal.querySelector('div[style*="padding:0 18px 16px"]').replaceWith(holder.firstChild);
        });
    }

    // ── Popup chat έργου ────────────────────────────────────────────────
    var chatKey = null;
    var chatBusy = false;

    function openProjectChat(key, title) {
        chatKey = key;
        el('proj-chat-title').textContent = title || '';
        el('proj-chat-msgs').innerHTML = '';
        el('proj-chat-modal').style.display = 'flex';
        el('proj-chat-input').focus();
        addBubble('assistant', 'Αναλύω το έργο με βάση τον γράφο, τον κατάλογό σου και τα ιστορικά δεδομένα…');
        sendProjMessage('Ανάλυσέ μου το έργο "' + key + '" (analyze_project) και πες μου τι σημαίνει για μένα και τι πρέπει να κάνω.');
    }

    function closeProjectChat() {
        el('proj-chat-modal').style.display = 'none';
        chatKey = null;
    }

    function addBubble(role, text, cls) {
        var d = document.createElement('div');
        d.className = 'pc-bubble ' + (role === 'user' ? 'pc-user' : (role === 'tool' ? 'pc-tool' : 'pc-assistant'));
        if (cls) d.className += ' ' + cls;
        d.textContent = text;
        el('proj-chat-msgs').appendChild(d);
        el('proj-chat-msgs').scrollTop = el('proj-chat-msgs').scrollHeight;
        return d;
    }

    async function sendProjMessage(text) {
        if (chatBusy || !chatKey) return;
        chatBusy = true;
        el('proj-chat-send').disabled = true;
        var assistant = addBubble('assistant', '');
        var finalText = '';
        try {
            var token = localStorage.getItem('ts_token');
            var res = await fetch('/api/chat/stream', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
                body: JSON.stringify({
                message: text, session_id: null,
                surface: 'tendersense', path: location.pathname,
                entity: chatKey ? { type: 'project', id: String(chatKey) } : null,
            }),
            });
            if (!res.ok) throw new Error('HTTP ' + res.status);
            var reader = res.body.getReader();
            var decoder = new TextDecoder('utf-8');
            var buffer = '';
            while (true) {
                var chunk = await reader.read();
                if (chunk.done) break;
                buffer += decoder.decode(chunk.value, { stream: true });
                var idx;
                while ((idx = buffer.indexOf('\n\n')) !== -1) {
                    var raw = buffer.slice(0, idx);
                    buffer = buffer.slice(idx + 2);
                    var line = raw.split('\n').find(function (l) { return l.startsWith('data:'); });
                    if (!line) continue;
                    var payload = line.slice(5).trim();
                    if (!payload) continue;
                    var ev;
                    try { ev = JSON.parse(payload); } catch (e) { continue; }
                    if (ev.type === 'delta') {
                        finalText += ev.content || '';
                        assistant.innerHTML = (window.renderMarkdownSafe ? window.renderMarkdownSafe(finalText) : finalText);
                    } else if (ev.type === 'tool_call') {
                        addBubble('tool', '🔧 ' + (ev.name || 'tool'), 'pc-tool');
                    } else if (ev.type === 'error') {
                        finalText += '\n⚠️ ' + (ev.message || 'Σφάλμα');
                        assistant.innerHTML = (window.renderMarkdownSafe ? window.renderMarkdownSafe(finalText) : finalText);
                    }
                    el('proj-chat-msgs').scrollTop = el('proj-chat-msgs').scrollHeight;
                }
            }
            if (!finalText) assistant.textContent = '—';
        } catch (e) {
            assistant.textContent = 'Σφάλμα: ' + e.message;
        } finally {
            chatBusy = false;
            el('proj-chat-send').disabled = false;
        }
    }

    // ── 🧠 Portfolio Brain modal ──────────────────────────────────────
    async function openPortfolioModal() {
        var token = localStorage.getItem('ts_token');
        var modal = document.createElement('div');
        modal.id = 'ts-portfolio-modal';
        modal.style.cssText = 'position:fixed;inset:0;z-index:70;background:rgba(15,23,42,.5);display:flex;align-items:center;justify-content:center;padding:16px';
        modal.innerHTML =
            '<div style="background:#fff;border-radius:16px;max-width:640px;width:100%;max-height:86vh;overflow-y:auto;box-shadow:0 20px 50px rgba(0,0,0,.3)">'
            + '<div style="display:flex;justify-content:space-between;align-items:center;padding:14px 18px;border-bottom:1px solid #e2e8f0">'
            + '<div><div style="font-weight:800;color:#0f172a;font-size:15px">🧠 Portfolio Brain</div>'
            + '<div style="font-size:11px;color:#94a3b8">Δεδομένων περιορισμένων πόρων, ποιες προετοιμασίες να χρηματοδοτήσω;</div></div>'
            + '<button id="ts-portfolio-close" style="border:none;background:none;font-size:20px;cursor:pointer;color:#64748b">✕</button></div>'
            + '<div style="padding:14px 18px">'
            + '<div style="display:flex;gap:8px;margin-bottom:12px">'
            + '<label style="font-size:12px;color:#475569;flex:1">Προϋπολογισμός προετοιμασίας €'
            + '<input id="ts-pf-budget" type="number" value="20000" style="width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:6px 10px;margin-top:4px"></label>'
            + '<label style="font-size:12px;color:#475569;flex:1">Μέγιστα ενεργά bids'
            + '<input id="ts-pf-bids" type="number" value="8" style="width:100%;border:1px solid #cbd5e1;border-radius:8px;padding:6px 10px;margin-top:4px"></label>'
            + '</div>'
            + '<button id="ts-pf-run" style="width:100%;background:#4f46e5;color:#fff;border:none;border-radius:10px;padding:10px;font-weight:700;cursor:pointer">▶ Εκτέλεση βελτιστοποίησης</button>'
            + '<div id="ts-pf-result" style="margin-top:14px"></div>'
            + '</div></div>';
        document.body.appendChild(modal);
        modal.addEventListener('click', function (e) { if (e.target === modal) modal.remove(); });
        document.getElementById('ts-portfolio-close').addEventListener('click', function () { modal.remove(); });
        document.getElementById('ts-pf-run').addEventListener('click', async function () {
            var budget = document.getElementById('ts-pf-budget').value;
            var bids = document.getElementById('ts-pf-bids').value;
            document.getElementById('ts-pf-result').innerHTML = '<div style="font-size:13px;color:#6366f1">Εκτελείται…</div>';
            var r = await fetch('/api/agent/portfolio/run', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
                body: JSON.stringify({ prep_budget_eur: Number(budget), max_bids: Number(bids) }),
            });
            var p = await r.json();
            var html = '<div style="font-size:13px;font-weight:800;color:#0f172a">'
                + 'Επιλεγμένα: ' + (p.selected || []).length + ' · Αναμενόμενη αξία € ' + fmtMoney(p.total_expected_value)
                + ' · Κόστος προετοιμασίας € ' + fmtMoney(p.total_prep_cost) + '</div>'
                + '<div style="font-size:11px;color:#94a3b8;margin-top:2px">' + (p.note || '') + '</div>';
            (p.selected || []).forEach(function (s) {
                html += '<div style="margin-top:8px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:8px 10px">'
                    + '<span style="font-size:12px;font-weight:700;color:#166534">ΕΠΙΛΕΧΘΗΚΕ</span>'
                    + '<div style="font-size:13px;color:#0f172a">' + esc(s.title || '') + '</div>'
                    + '<div style="font-size:11px;color:#475569">EV € ' + fmtMoney(s.ev) + ' · prep € ' + fmtMoney(s.prep_cost)
                    + ' · readiness ' + Math.round((s.readiness || 0) * 100) + '%</div></div>';
            });
            (p.deferred || []).slice(0, 6).forEach(function (d) {
                html += '<div style="margin-top:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px">'
                    + '<span style="font-size:12px;font-weight:700;color:#64748b">ΑΝΑΜΟΝΗ</span>'
                    + '<div style="font-size:12px;color:#0f172a">' + esc(d.title || '') + '</div>'
                    + '<div style="font-size:11px;color:#94a3b8">' + esc(d.reason || '') + '</div></div>';
            });
            document.getElementById('ts-pf-result').innerHTML = html;
        });
    }

    // ── 📋 Action Plan μέσα στο twin modal ─────────────────────────────
    async function loadActionPlan(key, holder) {
        var token = localStorage.getItem('ts_token');
        var r = await fetch('/api/agent/twins/' + encodeURIComponent(key) + '/action-plan', {
            method: 'POST',
            headers: { 'Authorization': 'Bearer ' + token },
        });
        if (!r.ok) return;
        var p = await r.json();
        // και η φρέσκια ανάλυση για τα LOW/OK gaps (θετικά σημεία)
        var a = null;
        try {
            var ra = await fetch('/api/agent/twins/' + encodeURIComponent(key) + '/analysis', {
                headers: { 'Authorization': 'Bearer ' + token },
            });
            if (ra.ok) a = await ra.json();
        } catch (e) {}
        var html = '<div style="margin-top:14px;border-top:1px solid #e2e8f0;padding-top:12px">'
            + '<div style="font-size:13px;font-weight:800;color:#0f172a">📋 Σχέδιο δράσεων — ' + (p.proposed || 0) + ' προτάσεις</div>'
            + '<div style="font-size:11px;color:#94a3b8">' + (p.note || '') + '</div>';
        (p.actions || []).forEach(function (a) {
            html += '<div style="margin-top:8px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:8px;padding:8px 10px">'
                + '<div style="font-size:12px;font-weight:700;color:#0f172a">' + esc(a.title || '') + '</div>'
                + '<div style="font-size:11px;color:#64748b">deadline ' + esc((a.due_at || '').slice(0, 10))
                + ' · effort ' + esc((a.estimated_effort_hours || []).join('–')) + 'h · € ' + esc((a.estimated_cost_eur || []).join('–'))
                + '</div>'
                + '<div style="margin-top:6px;display:flex;gap:8px;align-items:center">'
                + '<button data-approve="' + esc(a.id) + '" style="background:#059669;color:#fff;border:none;border-radius:6px;padding:4px 10px;font-size:11px;font-weight:700;cursor:pointer">✓ Έγκριση</button>'
                + (a.action_url ? '<a href="' + esc(a.action_url) + '" target="_blank" style="font-size:11px;color:#4f46e5;text-decoration:underline">→ Πήγαινε</a>' : '')
                + '</div>'
                + '</div>';
        });
        // θετικά: LOW gaps («καλύπτεις») — για πλήρη εικόνα
        var lows = (a && a.gaps || []).filter(function (g) { return g.gap_severity === 'LOW'; });
        lows.forEach(function (g) {
            html += '<div style="margin-top:8px;background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:8px 10px">'
                + '<span style="font-size:11px;font-weight:700;color:#166534">✓ ΚΑΛΥΠΤΕΤΑΙ</span>'
                + '<div style="font-size:12px;color:#0f172a;margin-top:2px">' + esc(g.reason || '') + '</div></div>';
        });
        if (!(p.actions || []).length && !lows.length) {
            html += '<div style="font-size:12px;color:#64748b;margin-top:8px">Καμία πρόταση — τα δεδομένα γεμίζουν.</div>';
        }
        html += '</div>';
        holder.innerHTML = html;
        holder.querySelectorAll('[data-approve]').forEach(function (btn) {
            btn.addEventListener('click', async function () {
                var r2 = await fetch('/api/agent/actions/' + btn.getAttribute('data-approve') + '/approve', {
                    method: 'POST',
                    headers: { 'Authorization': 'Bearer ' + token },
                });
                var res = await r2.json();
                btn.textContent = res.ok ? '✔ Εγκρίθηκε' : 'Σφάλμα';
                btn.disabled = true;
            });
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('radar-reload').addEventListener('click', load);
        el('radar-sector').addEventListener('change', load);
        var lo = el('radar-logout');
        if (lo) lo.addEventListener('click', function (ev) {
            ev.preventDefault();
            localStorage.removeItem('ts_token');
            window.location.href = '/';
        });
        el('proj-chat-close').addEventListener('click', closeProjectChat);
        el('radar-portfolio-btn').addEventListener('click', openPortfolioModal);
        el('proj-chat-modal').addEventListener('click', function (e) {
            if (e.target === el('proj-chat-modal')) closeProjectChat();
        });
        function sendFromInput() {
            var v = el('proj-chat-input').value.trim();
            if (!v || chatBusy) return;
            el('proj-chat-input').value = '';
            addBubble('user', v);
            sendProjMessage(v);
        }
        el('proj-chat-send').addEventListener('click', sendFromInput);
        el('proj-chat-input').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') sendFromInput();
        });
        load();
        loadInvestSignals();
    });

    function stageBadge(stage) {
        var map = {
            tender: ['Σε διαγωνισμό', 'bg-amber-100 text-amber-700'],
            market_testing: ['Market testing', 'bg-violet-100 text-violet-700'],
            tender_preparation: ['Προετοιμασία διαγωνισμού', 'bg-orange-100 text-orange-700'],
            announced: ['Ανακοινώθηκε', 'bg-slate-100 text-slate-600'],
            planning: ['Σχεδιασμός', 'bg-slate-100 text-slate-500']
        };
        return map[stage] || [stage || '', 'bg-slate-100 text-slate-600'];
    }

    function euroShort(v) {
        if (!v) return '';
        if (v >= 1e9) return (v / 1e9).toFixed(2) + ' δισ. €';
        if (v >= 1e6) return Math.round(v / 1e6) + ' εκ. €';
        return Math.round(v).toLocaleString('el-GR') + ' €';
    }

    function renderInvest(items, personalized) {
        var sec = el('radar-invest-section');
        if (!sec) return;
        if (!items.length) { sec.style.display = 'none'; return; }
        sec.style.display = '';
        var note = el('radar-invest-note');
        var withPaths = items.filter(function (s) { return (s.graph_paths || []).length; }).length;
        if (note) {
            note.textContent = (personalized
                ? 'Ταξινομημένα με βάση τον κατάλογό σας — αυτά σχετίζονται με τα προϊόντα σας.'
                : '') + ' · ' + (withPaths
                    ? withPaths + ' signals με graph path (signal → project).'
                    : 'Κανένα από τα εμφανιζόμενα signals δεν έχει ακόμα project path.');
        }
        el('radar-invest').innerHTML = items.map(function (s) {
            var st = stageBadge(s.stage);
            var b = euroShort(s.budget_eur);
            var chipsHtml = (s.matched_terms || []).map(function (t) {
                return '<span class="px-2 py-0.5 rounded-full text-[11px] bg-emerald-100 text-emerald-700">ταιριάζει: ' + esc(t) + '</span>';
            }).join('');
            var contractors = (s.contractors || []).filter(function (c) { return c; });
            var cHtml = contractors.length
                ? '<div class="radar-sub" style="color:#0f766e">��ᛦ���: ' + esc(contractors.join(', ')) + '</div>'
                : '';
            var pathList = (s.graph_paths || []);
            var pHtml = pathList.length
                ? '<div class="radar-sub" style="color:#4f46e5">Graph: ' +
                  esc(String((pathList[0].from || '')).replace('signal:', '')) +
                  ' →' + esc(pathList[0].relation || '') + '→ ' +
                  esc(String((pathList[0].to || '')).replace('project:', '')) + '</div>'
                : '';
            return '<div class="radar-card">'
                + '<div class="radar-title" title="' + esc(s.title || '') + '">'
                + esc((s.title || '').slice(0, 160)) + '</div>'
                + '<div class="radar-sub">' + esc(s.authority || '')
                + (b ? ' · ' + esc(b) : '') + '</div>'
                + cHtml + pHtml
                + '<div class="flex flex-wrap gap-1 mt-2">'
                + '<span class="px-2 py-0.5 rounded-full text-[11px] font-semibold ' + st[1] + '">' + esc(st[0]) + '</span>'
                + chipsHtml + '</div>'
                + (s.source_url ? '<a href="' + esc(s.source_url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline mt-1 inline-block">Πηγή ↗</a>' : '')
                + '</div>';
        }).join('');
    }

    async function loadInvestSignals() {
        try {
            var token = localStorage.getItem('ts_token');
            if (!token) return;
            var res = await fetch('/api/early-signals?limit=12', {
                headers: { 'Authorization': 'Bearer ' + token }
            });
            if (!res.ok) return;
            var d = await res.json();
            renderInvest(d.signals || [], d.personalized);
        } catch (e) { /* ποτέ δεν σπάει το radar */ }
    }

    function renderDeliberations(items) {
        if (!items.length) {
            el('radar-deliberations-section').style.display = 'none';
            return;
        }
        el('radar-deliberations-section').style.display = '';
        el('radar-deliberations').innerHTML = items.map(function (d) {
            var dt = (d.pub_date || '').slice(0, 10);
            return '<div class="radar-card">'
                + '<div class="radar-title" title="' + esc(d.title || '') + '">'
                + esc((d.title || '').slice(0, 160)) + '</div>'
                + '<div class="radar-sub">' + esc(d.authority || '') + (dt ? ' · ' + esc(dt) : '') + '</div>'
                + '<div class="flex flex-wrap gap-1 mt-2">' + chips(d.sectors, 'bg-sky-100 text-sky-700') + '</div>'
                + '<a href="' + esc(d.url) + '" target="_blank" rel="noopener" class="text-xs text-indigo-600 hover:underline mt-1 inline-block">Διαβούλευση στο ΕΣΗΔΗΣ ↗</a>'
                + relBadge(d)
                + '</div>';
        }).join('');
    }

    async function load() {
        el('radar-loading').style.display = '';
        el('radar-error').style.display = 'none';
        try {
            var token = localStorage.getItem('ts_token');
            if (!token) { window.location.href = '/login'; return; }
            var sector = el('radar-sector').value;
            var params = sector ? '?sector=' + encodeURIComponent(sector) : '';
            var res = await fetch('/api/agent/radar' + params, {
                headers: { 'Authorization': 'Bearer ' + token }
            });
            if (res.status === 401 || res.status === 403) {
                localStorage.removeItem('ts_token');
                window.location.href = '/login';
                return;
            }
            if (!res.ok) throw new Error('HTTP ' + res.status);
            var d = await res.json();
            el('radar-note').textContent = d.note || '';
            var lt = d.lead_time || {};
            if (lt.n) {
                el('radar-leadtime').textContent = 'Δημοσιεύτηκε TED → ιστορικά εμφανίζεται ΕΣΗΔΗΣ σε ~' + lt.median_days
                    + ' μέρες (εύρος ' + lt.min + '–' + lt.max + ', n=' + lt.n + ')';
                el('radar-leadtime').style.display = '';
            } else {
                el('radar-leadtime').style.display = 'none';
            }
            renderTed(d.ted || []);
            renderSites(d.sites || []);
            renderDeliberations(d.deliberations || []);
            renderTwins(d.twins || []);
            renderSignals(d.signals || []);
            renderFunding(d.funding || []);
            renderProjects(d.projects || [], d.projects_note || '',
                (d.twins || []).reduce(function (m, t) { m[t.key] = true; return m; }, {}));
            renderFuture(d.future || [], d.future_note || '');
            renderLifecycle(d.lifecycle || []);
            renderOther(d.other || {});
            el('radar-content').style.display = '';
        } catch (e) {
            el('radar-error').textContent = 'Αποτυχία φόρτωσης radar: ' + e.message;
            el('radar-error').style.display = '';
        } finally {
            el('radar-loading').style.display = 'none';
        }
    }
})();
