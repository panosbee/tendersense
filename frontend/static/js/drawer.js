/* Entity Drawer — τα 4 UI primitives (Palantir feeling!) για ΟΛΟΥΣ.
   Object (state+relations) · Why (lineage!) · Timeline · Decisions!
   Vanilla, self-contained — ένα κουμπί «🔍 Live Object» παντού. */
(function () {
    'use strict';

    function el(tag, cls, html) {
        var e = document.createElement(tag);
        if (cls) e.className = cls;
        if (html !== undefined) e.innerHTML = html;
        return e;
    }

    function esc(s) {
        var d = document.createElement('div');
        d.textContent = s == null ? '' : String(s);
        return d.innerHTML;
    }

    var STYLES = ''
        + '.tsd-ov{position:fixed;inset:0;background:rgba(15,23,42,.45);z-index:9998;display:flex;justify-content:flex-end}'
        + '.tsd-panel{width:min(600px,94vw);height:100%;background:#fff;box-shadow:-8px 0 30px rgba(0,0,0,.15);overflow-y:auto;animation:tsdIn .25s ease}'
        + '@keyframes tsdIn{from{transform:translateX(40px);opacity:.4}to{transform:none;opacity:1}}'
        + '.tsd-head{position:sticky;top:0;background:linear-gradient(135deg,#f5f3ff,#eef2ff);border-bottom:1px solid #e2e8f0;padding:16px 20px;z-index:2}'
        + '.tsd-title{font-weight:800;color:#312e81;font-size:15px}'
        + '.tsd-sub{font-size:12px;color:#64748b;margin-top:2px}'
        + '.tsd-x{position:absolute;right:14px;top:12px;border:0;background:#eef2ff;color:#4338ca;border-radius:8px;padding:4px 10px;cursor:pointer;font-size:14px}'
        + '.tsd-sec{padding:14px 20px;border-bottom:1px solid #f1f5f9}'
        + '.tsd-sec h4{margin:0 0 8px;font-size:12px;text-transform:uppercase;letter-spacing:.04em;color:#64748b}'
        + '.tsd-kv{display:grid;grid-template-columns:130px 1fr;gap:4px 10px;font-size:12.5px}'
        + '.tsd-kv b{color:#334155;font-weight:600;overflow:hidden;text-overflow:ellipsis}'
        + '.tsd-kv span{color:#0f172a;word-break:break-word}'
        + '.tsd-chip{display:inline-block;background:#eef2ff;color:#4338ca;border:1px solid #e0e7ff;border-radius:999px;padding:2px 9px;font-size:11.5px;margin:2px 4px 2px 0}'
        + '.tsd-row{padding:7px 0;border-bottom:1px dashed #f1f5f9;font-size:12.5px}'
        + '.tsd-link{color:#4f46e5;text-decoration:none;font-weight:600;word-break:break-all}'
        + '.tsd-badge{font-size:11px;font-weight:700;border-radius:999px;padding:2px 9px;margin-left:6px}'
        + '.tsd-load{display:flex;align-items:center;justify-content:center;height:200px;color:#6366f1;font-size:14px}'
        + '.tsd-intel{font-size:12.5px;line-height:1.5;color:#0f172a}'
        + '.tsd-intel-kicker{font-size:11px;font-weight:700;color:#475569;margin:0 0 6px}'
        + '.tsd-intel-card{background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px;padding:10px;margin:8px 0}'
        + '.tsd-intel-title{font-size:13px;font-weight:800;color:#0f172a;margin:0 0 5px}'
        + '.tsd-intel-body{color:#334155;white-space:pre-wrap;word-break:break-word}'
        + '.tsd-intel-meta{display:flex;flex-wrap:wrap;gap:4px 10px;align-items:center;margin-top:7px;font-size:11px;color:#475569}'
        + '.tsd-intel-chip{display:inline-block;border-radius:999px;padding:2px 7px;font-size:10.5px;font-weight:700;background:#eef2ff;color:#3730a3;border:1px solid #c7d2fe}'
        + '.tsd-intel-chip.theme{background:#fffbeb;color:#92400e;border-color:#fde68a}'
        + '.tsd-intel-link{color:#4338ca;text-decoration:underline;font-weight:700;word-break:break-all}'
        + '.tsd-intel-note{margin-top:8px;padding:8px 10px;border-radius:8px;background:#fffbeb;border:1px solid #fde68a;color:#92400e;font-size:11.5px}'
        + '.tsd-intel-empty{color:#047857;font-weight:700}'
        + '.tsd-intel-player{font-size:11.5px;color:#475569;margin-top:6px}'
        + '.tsd-intel-actions{display:flex;align-items:center;gap:8px;flex-wrap:wrap;margin:0 0 8px}'
        + '.tsd-intel-status{display:inline-block;border-radius:999px;padding:2px 8px;font-size:10.5px;font-weight:800;background:#eef2ff;color:#3730a3}'
        + '.tsd-intel-status.running{background:#fef3c7;color:#92400e}'
        + '.tsd-intel-status.error{background:#fee2e2;color:#991b1b}'
        + '.tsd-intel-btn{border:0;border-radius:8px;padding:5px 10px;background:#4338ca;color:#fff;font-size:11.5px;font-weight:800;cursor:pointer}'
        + '.tsd-intel-btn:disabled{opacity:.55;cursor:wait}'
        + '.tsd-intel-btn.secondary{background:#eef2ff;color:#3730a3;border:1px solid #c7d2fe}'
        + '.tsd-intel-why{color:#1e293b;font-size:12.5px;line-height:1.5;margin:4px 0 6px}'
        + '.tsd-intel-quote{margin:6px 0;padding:7px 9px;border-left:3px solid #818cf8;background:#f1f5f9;color:#334155;font-size:11.5px;font-style:italic}'
        + '.tsd-intel-details{margin-top:7px;border-top:1px solid #e2e8f0;padding-top:7px}'
        + '.tsd-intel-details summary{cursor:pointer;color:#4338ca;font-size:11.5px;font-weight:700}'
        + '.tsd-intel-details .full{white-space:pre-wrap;word-break:break-word;color:#334155;font-size:11.5px;line-height:1.5;margin-top:5px}'
        + '.tsd-intel-list{margin:4px 0 0 16px;padding:0;color:#475569;font-size:11.5px}'
        + '.tsd-chain{font-size:12px;color:#0f172a}'
        + '.tsd-chain-kicker{font-size:11px;font-weight:800;color:#475569;margin-bottom:6px}'
        + '.tsd-chain-step{position:relative;margin:0 0 8px;padding:9px 10px 9px 26px;background:#f8fafc;border:1px solid #e2e8f0;border-radius:10px}'
        + '.tsd-chain-step:before{content:"";position:absolute;left:9px;top:14px;width:8px;height:8px;border-radius:999px;background:#4338ca}'
        + '.tsd-chain-step:after{content:"";position:absolute;left:12px;top:23px;bottom:-9px;width:2px;background:#c7d2fe}'
        + '.tsd-chain-step:last-child:after{display:none}'
        + '.tsd-chain-step.missing{background:#fffbeb;border-color:#fde68a}'
        + '.tsd-chain-step.missing:before{background:#d97706}'
        + '.tsd-chain-label{font-weight:800;color:#0f172a}'
        + '.tsd-chain-rel{font-size:10px;font-weight:700;color:#4338ca;margin-left:5px}'
        + '.tsd-chain-meta{font-size:11px;color:#475569;margin-top:3px;word-break:break-word}'
        + '.tsd-chain-note{margin-top:6px;font-size:11px;color:#92400e;background:#fffbeb;border:1px solid #fde68a;padding:7px 9px;border-radius:8px}';

    function badge(outcome) {
        var colors = {
            won: 'background:#d1fae5;color:#065f46',
            lost: 'background:#fee2e2;color:#991b1b',
            pending: 'background:#fef3c7;color:#92400e'
        };
        var label = outcome || 'pending';
        return '<span class="tsd-badge" style="' + (colors[label] || colors.pending) + '">' + esc(label) + '</span>';
    }

    function section(title, inner) {
        return '<div class="tsd-sec"><h4>' + title + '</h4>' + inner + '</div>';
    }

    function renderObj(o) {
        if (!o) return '<div class="tsd-sub">—</div>';
        var obj = o.object || {};
        var props = o.properties || {};
        var html = '<div class="tsd-title" style="font-size:14px">' + esc(obj.title || '') + '</div>'
                 + '<div class="tsd-sub">' + esc(obj.type + ' · ' + obj.family) + '</div>'
                 + '<div class="tsd-kv" style="margin-top:8px">';
        Object.keys(props).forEach(function (k) {
            if (props[k] === null || props[k] === undefined) return;
            html += '<b>' + esc(k) + '</b><span>' + esc(String(props[k]).slice(0, 160)) + '</span>';
        });
        html += '</div>';
        var rels = o.relations || [];
        rels.forEach(function (r) {
            var items = (r.items || []);
            var shown = items.slice(0, 6);
            var chips = shown.map(function (it) {
                var t = String(it.title || it.id || '');
                return '<span class="tsd-chip" style="display:inline-block;margin:2px 3px 0 0;max-width:340px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;vertical-align:bottom">'
                    + esc(t.length > 60 ? t.slice(0, 58) + '…' : t) + '</span>';
            }).join('');
            if (items.length > shown.length) {
                chips += '<span class="tsd-chip" style="display:inline-block;margin:2px 3px 0 0">+'
                    + (items.length - shown.length) + ' ακόμη…</span>';
            }
            html += '<div style="margin-top:8px"><span style="font-size:12px;color:#475569;font-weight:700">'
                  + esc(r.link) + ' → ' + esc(r.target_type)
                  + (r.degraded ? ' <span style="color:#92400e">(εκτός μητρώου)</span>'
                                : ' (' + (r.count || 0) + ')')
                  + '</span><div style="margin-top:2px">' + chips + '</div></div>';
        });
        return html;
    }

    function renderWhy(w) {
        if (!w || !(w.chain || []).length) return '';
        var html = '<div class="tsd-sub" style="margin-bottom:6px">' + esc(w.summary ? ('πηγές: ' + (w.summary.source_records || 0)) : '') + '</div>';
        (w.chain || []).forEach(function (step) {
            html += '<div class="tsd-row"><b>' + esc(step.step) + '</b>'
                 + (step.ref ? ' — ' + esc(String(step.ref).slice(0, 90)) : '')
                 + (step.url ? ' <a class="tsd-link" target="_blank" href="' + esc(step.url) + '">↗</a>' : '');
            (step.items || []).slice(0, 5).forEach(function (it) {
                html += '<div style="margin-left:10px;color:#475569">· ' + esc(it.ref || '')
                     + (it.url ? ' <a class="tsd-link" target="_blank" href="' + esc(it.url) + '">↗</a>' : '')
                     + (it.from ? ' <span style="color:#94a3b8">(' + esc(it.from) + ')</span>' : '') + '</div>';
            });
            html += '</div>';
        });
        return html;
    }

    function renderTimeline(tl) {
        if (!tl || !(tl.timeline || []).length) return '';
        var html = '';
        (tl.timeline || []).forEach(function (e) {
            html += '<div class="tsd-row"><b>' + esc(e.kind) + '</b> · ' + esc(String(e.at || '').slice(0, 19))
                  + (e.field ? ' <span style="color:#94a3b8">(' + esc(e.field) + ')</span>' : '') + '</div>';
        });
        if (tl.temporal) {
            html += '<div class="tsd-sub" style="margin-top:6px">' + esc(tl.temporal.meaning || '') + '</div>';
        }
        return html;
    }

    function renderMarketGraph(mg) {
        if (!mg) {
            return '<div class="tsd-sub">Ο οργανισμός δεν αντιστοιχίστηκε στον γράφο ΚΗΜΔΗΣ ακόμα (ταιριάζουμε με όνομα/ΑΦΜ).</div>';
        }
        var fmtE = function (v) {
            return v == null ? '—' : Number(v).toLocaleString('el-GR',
                { maximumFractionDigits: 0 }) + '€';
        };
        var html = '';
        if (mg.top_pct) {
            html += '<div class="tsd-row">📈 <b>Κεντρικότητα: στο top ' + mg.top_pct
                + '%</b> της αγοράς <span style="color:#64748b">(pagerank δικτύου αναθέσεων, με χρονική βαρύτητα)</span></div>';
        }
        html += '<div class="tsd-sub">ΑΦΜ ' + esc(mg.vat || '') + ' · '
            + (mg.n_contracts || 0) + ' συμβάσεις σε ' + (mg.n_orgs || 0) + ' φορείς'
            + (mg.total_eur ? ' · σύνολο ' + fmtE(mg.total_eur) : '')
            + (mg.decayed_eur ? ' · σταθμισμένα ' + fmtE(mg.decayed_eur) : '')
            + (mg.n_suspect ? ' · ⚠️ ' + mg.n_suspect + ' ύποπτα ποσά (φιλτραρισμένα)' : '')
            + '</div>';
        if ((mg.top_authorities || []).length) {
            html += '<div style="margin-top:8px"><b>🏛 Πού παίρνει</b> <span style="color:#64748b">(top ροές)</span></div>';
            (mg.top_authorities || []).forEach(function (a) {
                html += '<div class="tsd-sub">• ' + esc(a.label || '')
                    + (a.decayed_eur ? ' · <b>' + fmtE(a.decayed_eur) + '</b>' : '')
                    + (a.n ? ' · ' + a.n + 'x' : '') + '</div>';
            });
        }
        if ((mg.partners || []).length) {
            html += '<div style="margin-top:8px"><b>🤝 Κοινοπραξίες / συμμετοχές</b></div>';
            (mg.partners || []).forEach(function (p) {
                html += '<div class="tsd-sub">• ' + esc(p.label || '')
                    + (p.relation === 'CO_BID_WITH' ? ' <span class="tsd-badge" style="background:#eef2ff;color:#3730a3">μαζί σε διαγωνισμό</span>' : '')
                    + (p.n ? ' · ' + p.n + 'x' : '')
                    + (p.total_eur ? ' · ' + fmtE(p.total_eur) : '') + '</div>';
            });
        }
        if ((mg.holders || []).length) {
            html += '<div style="margin-top:8px"><b>👥 Μέτοχοι (ΓΕΜΗ)</b></div>';
            (mg.holders || []).forEach(function (h) {
                html += '<div class="tsd-sub">• ' + esc(h.label || '')
                    + (h.pct != null ? ' · <b>' + h.pct + '%</b>' : '')
                    + (h.role ? ' <span style="color:#94a3b8">(' + esc(h.role) + ')</span>' : '')
                    + (h.kind === 'company' ? ' <span class="tsd-badge" style="background:#f0fdf4;color:#166534">εταιρεία</span>' : '')
                    + '</div>';
            });
        }
        if ((mg.holdings || []).length) {
            html += '<div style="margin-top:8px"><b>🏢 Συμμετοχές</b></div>';
            (mg.holdings || []).forEach(function (h) {
                html += '<div class="tsd-sub">• ' + esc(h.label || '')
                    + (h.pct != null ? ' · <b>' + h.pct + '%</b>' : '')
                    + (h.relation === 'SUBSIDIARY_OF' ? ' <span class="tsd-badge" style="background:#fef3c7;color:#92400e">θυγατρική</span>' : '')
                    + '</div>';
            });
        }
        var gemi = mg.gemi || {};
        var gemiHasData = gemi.found === true || !!gemi.ar_gemi
            || ((gemi.persons || gemi.board || []).length > 0);
        if (mg.gemi && !gemiHasData) {
            html += '<div class="tsd-sub" style="margin-top:8px">🏛 ΔΣ / πρόσωπα: δεν βρέθηκε εγγραφή ΓΕΜΗ για την εταιρεία.</div>';
        }
        if (gemiHasData && ((gemi.persons || gemi.board || []).length)) {
            var people = gemi.persons || gemi.board || [];
            html += '<div style="margin-top:8px"><b>🏛 Διοίκηση / πρόσωπα (ΓΕΜΗ'
                + (gemi.legal_type ? ' · ' + esc(gemi.legal_type) : '')
                + ')</b>';
            if (gemi.status || gemi.city || gemi.incorporation_date) {
                html += '<div class="tsd-sub">'
                    + (gemi.status ? 'Κατάσταση: <b>' + esc(gemi.status) + '</b>' : '')
                    + (gemi.city ? ' · Έδρα: ' + esc(gemi.city) : '')
                    + (gemi.incorporation_date ? ' · Σύσταση: ' + esc(String(gemi.incorporation_date).slice(0, 10)) : '')
                    + (gemi.ar_gemi ? ' · Αρ. ΓΕΜΗ: ' + esc(gemi.ar_gemi) : '')
                    + '</div>';
            }
            html += '</div>';
            people.slice(0, 20).forEach(function (p) {
                html += '<div class="tsd-sub">• ' + esc(p.name || '')
                    + (p.role ? ' <span style="color:#94a3b8">— ' + esc(p.role) + '</span>' : '')
                    + (p.category ? ' <span style="color:#94a3b8;font-size:10.5px">(' + esc(p.category) + ')</span>' : '')
                    + (p.pct != null ? ' <b>· ' + esc(p.pct) + '%</b>' : '')
                    + '</div>';
            });
        }
        if (mg.sanctions) {
            var checked = String(mg.sanctions.checked_at || '').slice(0, 10);
            if (mg.sanctions.hit) {
                html += '<div style="margin-top:8px;background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:8px 10px">'
                    + '<b style="color:#b91c1c">🚫 Αντιστοίχιση σε λίστες κυρώσεων</b>';
                (mg.sanctions.entries || []).forEach(function (e) {
                    html += '<div class="tsd-sub" style="color:#991b1b">• ' + esc(e.name || '')
                        + ' <span style="color:#b91c1c">(' + esc(String(e.source || '').toUpperCase())
                        + ', ' + esc(e.match || '') + (e.program ? ' · ' + esc(e.program) : '') + ')</span></div>';
                });
                html += '<div class="tsd-sub" style="color:#b91c1c;font-size:10px">' + esc(mg.sanctions.disclaimer || '') + '</div></div>';
            } else {
                html += '<div class="tsd-sub" style="margin-top:8px">✅ Κυρώσεις (UN/OFAC): δεν βρέθηκε αντιστοίχιση' + (checked ? ' · έλεγχος ' + checked : '') + '</div>';
            }
        }
        if (mg.vat) {
            html += '<div style="margin-top:8px">'
                + '<button type="button" class="tsd-badge" id="tsd-mon-btn" style="cursor:pointer;background:'
                + (mg.monitored ? '#dcfce7' : '#e0e7ff') + ';color:' + (mg.monitored ? '#166534' : '#3730a3')
                + ';border:1px solid ' + (mg.monitored ? '#86efac' : '#c7d2fe') + ';padding:4px 10px;border-radius:6px;font-size:11.5px">'
                + (mg.monitored ? '✓ Στην παρακολούθησή μου — κλικ για έξοδο' : '🛰 + Παρακολούθηση (early-warning alerts)')
                + '</button></div>';
            setTimeout(function () {
                var btn = document.getElementById('tsd-mon-btn');
                if (!btn) return;
                btn.addEventListener('click', function () {
                    var tok = localStorage.getItem('ts_token') || '';
                    var on = !this.dataset.on;
                    fetch('/api/portfolio/monitor', {
                        method: 'POST',
                        headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok },
                        body: JSON.stringify({ vat: mg.vat, monitored: on }),
                    }).then(function (r) { return r.json(); }).then(function (d) {
                        if (d && d.ok) {
                            btn.dataset.on = on ? '1' : '';
                            btn.textContent = on ? '✓ Στην παρακολούθησή μου — κλικ για έξοδο' : '🛰 + Παρακολούθηση (early-warning alerts)';
                            btn.style.background = on ? '#dcfce7' : '#e0e7ff';
                            btn.style.color = on ? '#166534' : '#3730a3';
                        } else { alert((d && d.detail) || 'Σφάλμα'); }
                    });
                });
                if (mg.monitored) btn.dataset.on = '1';
            }, 60);
        }
        html += '<div class="tsd-sub" style="margin-top:6px;color:#94a3b8">Σχέσεις από ΚΗΜΔΗΣ (ντετερμινιστικές, με ΑΦΜ).</div>';
        return html;
    }

    function fmtEur(v) {
        if (v == null || !isFinite(Number(v))) return '—';
        return '€' + Number(v).toLocaleString('el-GR',
            { maximumFractionDigits: 0 });
    }

    function fmtRatio(v, kind) {
        if (v == null || !isFinite(Number(v))) return '—';
        var n = Number(v);
        if (kind === 'pct') return (n * 100).toFixed(1) + '%';
        if (kind === 'x') return n.toFixed(2) + 'x';
        return n.toLocaleString('el-GR', { maximumFractionDigits: 2 });
    }

    function finCompact(f) {
        if (!f || !f.available) return 'οικονομικά: δεν υπάρχουν cached στοιχεία';
        return 'χρήση ' + (f.year || '—')
            + ' · έσοδα ' + fmtEur(f.revenue)
            + ' · καθαρό ' + fmtEur(f.net_income)
            + (f.source_label ? ' · ' + f.source_label : '');
    }

    function renderFinancials(f) {
        if (!f) return '';
        if (!f.available) {
            return '<div class="tsd-sub">' + esc(f.reason || 'Δεν υπάρχουν οικονομικά στοιχεία.')
                + '</div><div class="tsd-sub" style="font-size:10.5px;color:#94a3b8">'
                + 'Η πηγή FinancialFilings.eu χρησιμοποιείται όταν υπάρχει cached/vendor filing. '
                + 'Δεν συμπληρώνουμε κενά με εκτιμήσεις.</div>';
        }
        var h = '<div style="font-size:12px;color:#475569;margin-bottom:6px">'
            + (f.company_name ? '<b>' + esc(f.company_name) + '</b> · ' : '')
            + 'χρήση <b>' + esc(f.year || '—') + '</b>'
            + (f.period ? ' · ' + esc(f.period) : '')
            + (f.source_label ? ' · ' + esc(f.source_label) : '')
            + (f.as_of ? ' · as of ' + esc(String(f.as_of).slice(0, 10)) : '')
            + (f.stale ? ' <span style="color:#b45309;font-weight:700">⚠ παλιά χρήση</span>' : '')
            + '</div>';
        h += '<div class="tsd-kv" style="grid-template-columns:140px 1fr">'
            + '<b>Έσοδα</b><span>' + fmtEur(f.revenue) + '</span>'
            + '<b>Μικτό κέρδος</b><span>' + fmtEur(f.gross_profit) + '</span>'
            + '<b>EBITDA</b><span>' + fmtEur(f.ebitda) + '</span>'
            + '<b>Καθαρό κέρδος</b><span>' + fmtEur(f.net_income) + '</span>'
            + '<b>Ίδια κεφάλαια</b><span>' + fmtEur(f.equity) + '</span>'
            + '<b>Συνολικός δανεισμός</b><span>' + fmtEur(f.total_debt) + '</span>'
            + '<b>Ταμείο</b><span>' + fmtEur(f.cash) + '</span>'
            + '<b>FCF</b><span>' + fmtEur(f.free_cash_flow) + '</span>'
            + '</div>';
        var ratios = f.ratios || {};
        h += '<div class="tsd-kv" style="grid-template-columns:140px 1fr;margin-top:5px">'
            + '<b>Net margin</b><span>' + fmtRatio(ratios.net_margin, 'pct') + '</span>'
            + '<b>Gross margin</b><span>' + fmtRatio(ratios.gross_margin, 'pct') + '</span>'
            + '<b>Current ratio</b><span>' + fmtRatio(ratios.current_ratio, 'x') + '</span>'
            + '<b>Debt / equity</b><span>' + fmtRatio(ratios.debt_equity, 'x') + '</span>'
            + '<b>ROE</b><span>' + fmtRatio(ratios.roe, 'pct') + '</span>'
            + '<b>Interest coverage</b><span>' + fmtRatio(ratios.interest_coverage, 'x') + '</span>'
            + '</div>';
        if ((f.missing || []).length) {
            h += '<div class="tsd-sub" style="font-size:10.5px">Λείπουν: '
                + esc((f.missing || []).join(', ')) + '</div>';
        }
        if (f.source_url) {
            h += '<div class="tsd-sub"><a class="tsd-link" target="_blank" rel="noopener" href="'
                + esc(f.source_url) + '">Πηγή οικονομικών ↗</a></div>';
        }
        if (f.disclaimer) {
            h += '<div class="tsd-sub" style="font-size:10.5px;color:#94a3b8">'
                + esc(f.disclaimer) + '</div>';
        }
        return h;
    }

    function renderLinkHypotheses(list) {
        if (!list || !list.length) return '';
        var h = '<div class="tsd-sub" style="margin-bottom:6px">'
            + 'Σχέσεις που προτείνει το LLM και επαληθεύει ο γράφος — προς ανθρώπινη κρίση.</div>';
        list.forEach(function (x) {
            var t = x.target || {};
            var c = x.candidate || {};
            var facts = (x.fact_basis || []).slice(0, 4).map(function (f) {
                return '<span class="tsd-badge" style="background:#eef2ff;color:#3730a3;margin:1px 2px 0 0">'
                    + esc(f) + '</span>';
            }).join(' ');
            var auths = ((x.context || {}).authority_rotation || []).slice(0, 3)
                .map(function (a) {
                    return '<span class="tsd-badge" style="background:#f0fdf4;color:#166534;margin:1px 2px 0 0">'
                        + esc(a.label || a.key || '') + '</span>';
                }).join(' ');
            h += '<div style="border:1px solid #e2e8f0;border-radius:8px;padding:8px;margin-bottom:6px">'
                + '<div style="font-size:12px;font-weight:800">'
                + esc(t.name || t.vat || '?') + ' ↔ ' + esc(c.name || c.vat || '?')
                + '</div>'
                + '<div class="tsd-sub">' + esc(x.type || '') + ' · '
                + esc(x.relation || 'unknown') + ' · '
                + (x.status || '') + ' · conf '
                + Math.round((Number(x.confidence) || 0) * 100) + '%</div>'
                + (x.hypothesis ? '<div style="font-size:12px;margin:3px 0">' + esc(x.hypothesis) + '</div>' : '')
                + (facts ? '<div style="margin-top:3px">' + facts + '</div>' : '')
                + (auths ? '<div style="margin-top:3px">' + auths + '</div>' : '')
                + '</div>';
        });
        h += '<div class="tsd-sub"><a class="tsd-link" href="/darkroom?tab=intel">Άνοιγμα Intel Room →</a></div>';
        return h;
    }

    function renderFindings(list) {
        if (!list || !list.length) return '';
        var colors = { critical: '#991b1b', high: '#b45309',
                       medium: '#3730a3', low: '#166534', info: '#475569' };
        var h = '';
        list.forEach(function (f) {
            var color = colors[f.severity] || '#475569';
            var mat = f.materiality || {};
            h += '<div style="border:1px solid #e2e8f0;border-radius:8px;padding:8px;margin-bottom:6px">'
                + '<div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">'
                + '<span class="tsd-badge" style="background:#f8fafc;color:' + color
                + ';border:1px solid #e2e8f0">' + esc(f.severity || '') + '</span>'
                + '<b style="font-size:12.5px">' + esc(f.title || '') + '</b>'
                + '<span class="tsd-sub">' + esc(f.type || '') + ' · ' + esc(f.status || '') + '</span>'
                + '</div>'
                + (f.summary ? '<div style="font-size:12px;margin-top:3px">' + esc(f.summary) + '</div>' : '')
                + (f.why_now ? '<div class="tsd-sub">' + esc(f.why_now) + '</div>' : '')
                + ((mat.dependency_pct != null || mat.contract_eur != null)
                    ? '<div class="tsd-sub">'
                      + (mat.dependency_pct != null ? 'εξάρτηση ' + mat.dependency_pct + '% · ' : '')
                      + (mat.contract_eur != null ? 'αξία ' + fmtEur(mat.contract_eur) : '')
                      + '</div>' : '')
                + '</div>';
        });
        h += '<div class="tsd-sub"><a class="tsd-link" href="/darkroom?tab=intel">Όλα τα findings →</a></div>';
        return h;
    }

    function renderTenderFacts(tf) {
        if (!tf) return '';
        var h = '<div class="tsd-kv" style="grid-template-columns:150px 1fr">'
            + '<b>Αναθέτουσα</b><span>' + esc(tf.authority || '—') + '</span>'
            + '<b>Αξία</b><span>' + fmtEur(tf.value_eur) + '</span>'
            + '<b>Λήξη</b><span>' + esc(String(tf.deadline || '').slice(0, 19) || '—') + '</span>'
            + '<b>Δημοσίευση</b><span>' + esc(String(tf.published_at || '').slice(0, 19) || '—') + '</span>'
            + '<b>Διαδικασία</b><span>' + esc(tf.procedure || '—') + '</span>'
            + '<b>CPV</b><span>' + esc((tf.cpv_codes || []).join(', ') || '—') + '</span>'
            + '<b>Πηγή</b><span>' + esc((tf.source || '') + ' · ' + (tf.source_id || '')) + '</span>'
            + '<b>Συμμετέχοντες</b><span>' + (tf.participants_count || 0) + '</span>'
            + '<b>Αναθέσεις</b><span>' + (tf.awards_count || 0)
            + (tf.awards_total_eur ? ' · ' + fmtEur(tf.awards_total_eur) : '') + '</span>'
            + '</div>';
        var ps = tf.participants_summary;
        if (ps && (ps.rows || []).length) {
            h += '<div style="margin-top:7px"><b>Συμμέτοχοι (evidence-locked)</b>'
                + ' <span class="tsd-sub">' + (ps.winners || 0) + ' winners · '
                + (ps.participants || 0) + ' participants</span></div>';
            (ps.rows || []).slice(0, 10).forEach(function (row) {
                h += '<div class="tsd-sub">• ' + esc(row.name || '—')
                    + (row.vat ? ' · ΑΦΜ ' + esc(row.vat) : '')
                    + ' · ' + esc(row.status || 'participant')
                    + (row.ada ? ' · ' + esc(row.ada) : '') + '</div>';
            });
        }
        if ((tf.quality_flags || []).length) {
            h += '<div class="tsd-sub" style="color:#b45309;margin-top:5px">⚠ Κενά ποιότητας: '
                + esc((tf.quality_flags || []).join(', '))
                + ' — δεν συμπληρώνονται με εικασίες.</div>';
        }
        if ((tf.awards || []).length) {
            h += '<div style="margin-top:7px"><b>Αναθέσεις</b></div>';
            (tf.awards || []).slice(0, 6).forEach(function (a) {
                h += '<div class="tsd-sub">• ' + esc(a.contractor || a.afm || '—')
                    + (a.amount_eur ? ' · <b>' + fmtEur(a.amount_eur) + '</b>' : '')
                    + (a.date ? ' · ' + esc(String(a.date).slice(0, 10)) : '')
                    + (a.ada ? ' · ' + esc(a.ada) : '')
                    + (a.url ? ' <a class="tsd-link" target="_blank" rel="noopener" href="'
                        + esc(a.url) + '">↗</a>' : '')
                    + '</div>';
            });
        } else {
            h += '<div class="tsd-sub" style="margin-top:6px">Δεν έχει καταγραφεί ανάθεση ακόμη — '
                + 'άρα δεν υπάρχει ανάδοχος/ΔΣ για να δείξουμε. Όταν προκύψει ανάθεση, '
                + 'εμφανίζονται εδώ εταιρείες, ΔΣ και οικονομικά.</div>';
        }
        return h;
    }

    function renderTenderCompanies(list) {
        if (!list || !list.length) return '';
        var h = '';
        list.forEach(function (c) {
            var g = c.gemi || {};
            var board = (g.board || g.persons || []).slice(0, 6);
            h += '<div style="border:1px solid #e2e8f0;border-radius:8px;padding:8px;margin-bottom:6px">'
                + '<div style="font-size:12.5px;font-weight:800">' + esc(c.name || c.vat || '')
                + ' <span class="tsd-sub">ΑΦΜ ' + esc(c.vat || '') + '</span></div>'
                + '<div class="tsd-sub">' + (c.awarded_eur ? 'ανάθεση ' + fmtEur(c.awarded_eur) + ' · ' : '')
                + (c.n_contracts ? c.n_contracts + ' συμβάσεις · ' : '')
                + finCompact(c.financials) + '</div>'
                + (board.length
                    ? '<div style="margin-top:4px"><b style="font-size:11.5px">ΔΣ / πρόσωπα</b>'
                      + board.map(function (p) {
                          return '<div class="tsd-sub">• ' + esc(p.name || '')
                              + (p.role ? ' — ' + esc(p.role) : '')
                              + (p.pct != null ? ' · ' + esc(p.pct) + '%' : '') + '</div>';
                      }).join('') + '</div>'
                    : '<div class="tsd-sub">Δεν βρέθηκε ΔΣ στο ΓΕΜΗ.</div>')
                + (g.city || g.incorporation_date
                    ? '<div class="tsd-sub" style="font-size:10.5px">'
                      + (g.city ? 'Έδρα: ' + esc(g.city) + ' · ' : '')
                      + (g.incorporation_date ? 'Σύσταση: ' + esc(String(g.incorporation_date).slice(0, 10)) : '')
                      + '</div>' : '')
                + '</div>';
        });
        return h;
    }

    function renderMarket(m) {
        if (!m || !m.cpv_prefix) return '';
        var fmt = function (v) {
            return v == null ? '—' : Number(v).toLocaleString('el-GR',
                { maximumFractionDigits: 0 }) + '€';
        };
        var html = '<div class="tsd-sub" style="margin-bottom:6px">Αγορά CPV-'
            + esc(m.cpv_prefix) + 'xx: <b>' + (m.awards_n || 0)
            + '</b> αναθέσεις · ' + (m.orgs_n || 0) + ' φορείς'
            + (m.total_eur ? ' · ' + fmt(m.total_eur) : '') + '</div>';
        if (m.you) {
            var youG = m.you.gemi || {};
            var youBoard = (youG.board || youG.persons || []).slice(0, 5);
            html += '<div class="tsd-row" style="background:#f5f3ff;border:1px solid #ddd6fe;'
                + 'border-radius:8px;padding:7px;margin-bottom:6px">'
                + '<b>👤 Η εταιρεία σου: ' + esc(m.you.name || m.you.vat || '') + '</b>'
                + (youBoard.length
                    ? '<div class="tsd-sub">ΔΣ: ' + youBoard.map(function (p) {
                        return esc(p.name || '') + (p.role ? ' (' + esc(p.role) + ')' : '');
                    }).join(' · ') + '</div>'
                    : '<div class="tsd-sub">Δεν βρέθηκε ΔΣ στο ΓΕΜΗ.</div>')
                + (m.you.financials && m.you.financials.available
                    ? '<div class="tsd-sub">' + esc(finCompact(m.you.financials)) + '</div>'
                    : '')
                + '</div>';
        }
        (m.top_contractors || []).forEach(function (c) {
            var g = c.gemi || {};
            var board = (g.board || g.persons || []).slice(0, 4);
            html += '<div class="tsd-row"><b>' + esc((c.name || '').slice(0, 48))
                + '</b> — ' + c.wins + ' νίκες · μ.ό. ' + fmt(c.avg_eur)
                + (board.length
                    ? '<div class="tsd-sub">ΔΣ: ' + board.map(function (p) {
                        return esc(p.name || '') + (p.role ? ' (' + esc(p.role) + ')' : '');
                    }).join(' · ') + '</div>'
                    : '')
                + (c.financials && c.financials.available
                    ? '<div class="tsd-sub">' + esc(finCompact(c.financials)) + '</div>'
                    : '')
                + '</div>';
        });
        if (!(m.top_contractors || []).length) {
            html += '<div class="tsd-sub">Δεν έχουμε ιστορικό για την αγορά αυτού του CPV ακόμα.</div>';
        }
        if (m.discounts && m.discounts.n) {
            html += '<div class="tsd-sub" style="margin-top:6px">Εκπτώσεις αγοράς: median '
                + m.discounts.median_pct + '% (p25 ' + m.discounts.p25_pct
                + '% · n=' + m.discounts.n + ')</div>';
        }
        html += '<div style="margin-top:10px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">'
            + '<button onclick="tsdSimulate(' + (m.value_eur || 0) + ',\''
            + esc(m.cpv_prefix) + '\')" style="background:#4f46e5;color:#fff;border:0;'
            + 'border-radius:8px;padding:6px 14px;font-size:12px;font-weight:700;cursor:pointer">'
            + '🎲 Προσομοίωση προσφοράς</button>'
            + '<span class="tsd-sub">P(win), EV, σενάρια — με τις υποθέσεις ΣΟΥ!</span></div>'
            + '<div id="tsd-sim-result"></div>'
            + '<div id="tsd-sim-history" style="margin-top:10px"></div>';
        return html;
    }

    function loadSimHistory() {
        var box = document.getElementById('tsd-sim-history');
        if (!box) return;
        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/simulate/history', { headers: { 'Authorization': 'Bearer ' + tok } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                var items = (d && d.items) || [];
                if (!items.length) return;
                var h = '<div style="font-size:11px;color:#64748b;font-weight:700;text-transform:uppercase;margin-bottom:4px">Πρόσφατες προσομοιώσεις σου</div>';
                items.slice(0, 5).forEach(function (x) {
                    h += '<div style="font-size:11.5px;color:#475569;padding:3px 0;border-bottom:1px dashed #f1f5f9">'
                        + '<b>' + esc(x.at) + '</b> · ' + (x.players || '?') + ' παίκτες · τιμή '
                        + Math.round(x.price_eur || 0).toLocaleString('el-GR') + '€ → P '
                        + Math.round((x.p_win || 0) * 100) + '% · EV '
                        + ((x.ev_eur >= 0 ? '+' : '') + Math.round(x.ev_eur || 0).toLocaleString('el-GR')) + '€</div>';
                });
                box.innerHTML = h;
            })
            .catch(function () {});
    }

    // 🔎 Ο ΣΥΝΔΕΤΗΡΑΣ — Intelligence Box (Dark Room → Drawer!)
    function renderIntel(it) {
        if (!it) return '';
        if (!it.available) {
            return '<div class="tsd-intel"><div class="tsd-intel-empty">✓ '
                + esc(it.reason || 'Καμία συσχέτιση.') + '</div></div>';
        }
        function signalCard(s) {
            var title = s.title || '';
            var summary = s.summary || '';
            var ents = (s.entities || []).map(function (e) {
                return '<span class="tsd-intel-chip">✓ ' + esc(e) + '</span>';
            }).join(' ');
            var themes = (s.themes || []).map(function (t) {
                return '<span class="tsd-intel-chip theme">' + esc(t) + '</span>';
            }).join(' ');
            var meta = [];
            if (s.source) meta.push(esc(s.source));
            if (s.collected_at) meta.push(esc(String(s.collected_at).slice(0, 10)));
            if (s.url) {
                meta.push('<a class="tsd-intel-link" href="' + esc(s.url)
                    + '" target="_blank" rel="noopener">Άνοιξε την πηγή ↗</a>');
            }
            return '<div class="tsd-intel-card">'
                + (title ? '<div class="tsd-intel-title">' + esc(title) + '</div>' : '')
                + (summary ? '<div class="tsd-intel-body">' + esc(summary) + '</div>' : '')
                + (meta.length ? '<div class="tsd-intel-meta">' + meta.join(' <span>·</span> ') + '</div>' : '')
                + ((themes || ents) ? '<div class="tsd-intel-meta">' + themes + ' ' + ents + '</div>' : '')
                + '</div>';
        }
        var rows = '';
        var signals = it.signals || [];
        if (signals.length) {
            rows += '<div class="tsd-intel-kicker">Υποψήφιες αναφορές — χωρίς ακόμη αξιολόγηση συνάφειας</div>';
            signals.forEach(function (s) { rows += signalCard(s); });
        }
        (it.reports || []).forEach(function (r) {
            var papers = (r.research_papers || []).map(function (p) {
                return '<a class="tsd-intel-link" href="' + esc(p.url)
                    + '" target="_blank" rel="noopener">' + esc(p.title || '') + ' ↗</a>';
            }).join(' · ');
            rows += '<div class="tsd-intel-card"><div class="tsd-intel-title">🧠 '
                + esc(r.headline || '') + '</div>'
                + (r.verdict ? '<div class="tsd-intel-body">' + esc(r.verdict) + '</div>' : '')
                + '<div class="tsd-intel-meta">conf '
                + (r.confidence != null ? r.confidence : '—')
                + (papers ? '<span>·</span> 🔬 ' + papers : '') + '</div></div>';
        });
        if (it.related_players && it.related_players.length) {
            rows += '<div class="tsd-intel-kicker" style="margin-top:10px">'
                + 'Παίκτες της αγοράς (market context)</div>';
            it.related_players.forEach(function (p) {
                rows += '<div class="tsd-intel-card"><div class="tsd-intel-title">'
                    + esc(p.name) + '</div><div class="tsd-intel-player">'
                    + (p.wins != null ? p.wins + ' νίκες · ' : '')
                    + (p.avg_eur != null ? 'μ.ό. ' + p.avg_eur + '€' : '')
                    + '</div>'
                    + (p.signals || []).map(signalCard).join('') + '</div>';
            });
        }
        if (it.chain && it.chain.length) {
            rows += '<div class="tsd-intel-kicker" style="margin-top:10px">'
                + 'ΑΛΥΣΙΔΑ ΓΡΑΦΟΥ — τι αγοράζει & ποιοι άλλοι</div>';
            it.chain.forEach(function (c) {
                var rel = c.relation === 'FUNDED_BY' ? 'χρηματοδοτείται από'
                    : (c.relation === 'SUPPLIES' ? 'προμηθεύει' : 'αγοράζει');
                var others = (c.others || []).map(function (o) {
                    var sig = o.signal_count
                        ? ' <span class="tsd-intel-chip theme">⚠️ '
                          + o.signal_count + ' σήμα</span>'
                        : '';
                    return '<span class="tsd-intel-chip">'
                        + esc(o.name) + '</span>' + sig;
                }).join(' ');
                rows += '<div class="tsd-intel-card"><div>🔗 <b>'
                    + esc(c.subject || '') + '</b> <span class="tsd-intel-chip theme">'
                    + rel + '</span> «' + esc(c.object || '') + '»'
                    + (c.confidence != null
                        ? ' <span class="tsd-intel-player">conf ' + c.confidence + '</span>' : '')
                    + '</div>'
                    + (c.evidence ? '<div class="tsd-intel-body" style="font-style:italic">📄 «'
                        + esc(c.evidence) + '»</div>' : '')
                    + (others ? '<div class="tsd-intel-meta">Άλλοι το ίδιο: ' + others + '</div>' : '')
                    + '</div>';
            });
        }
        return '<div class="tsd-intel">'
            + '<div class="tsd-intel-kicker">' + (it.signals_total || 0)
            + ' candidate signals · ' + (it.reports_total || 0) + ' reports</div>'
            + rows
            + (it.note ? '<div class="tsd-intel-note">ℹ️ ' + esc(it.note) + '</div>' : '')
            + '</div>';
    }

    // 🧠 Evidence-first AI assessments (replaces the old heuristic Intel block).
    function intelPct(v) {
        var n = Number(v);
        if (!isFinite(n)) return '—';
        return Math.round(n * 100) + '%';
    }

    function intelItemHtml(item) {
        var quotes = (item.evidence_quotes || []).map(function (q) {
            return '<div class="tsd-intel-quote">«' + esc(q) + '»</div>';
        }).join('');
        var ents = (item.entities || []).map(function (e) {
            return '<span class="tsd-intel-chip">' + esc(e.name || e)
                + (e.role ? ' · ' + esc(e.role) : '') + '</span>';
        }).join(' ');
        var meta = [];
        if (item.source) meta.push(esc(item.source));
        if (item.collected_at) meta.push(esc(String(item.collected_at).slice(0, 10)));
        if (item.url) {
            meta.push('<a class="tsd-intel-link" href="' + esc(item.url)
                + '" target="_blank" rel="noopener">Άνοιξε την πηγή ↗</a>');
        }
        var caveats = (item.caveats || []).length
            ? '<div class="tsd-intel-meta">Επιφυλάξεις: ' + (item.caveats || []).map(esc).join(' · ') + '</div>'
            : '';
        var scenarios = (item.scenarios || []).length
            ? '<div class="tsd-intel-meta"><b>Σενάρια προς διερεύνηση:</b></div><ul class="tsd-intel-list">'
              + (item.scenarios || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('')
              + '</ul>'
            : '';
        var questions = (item.next_questions || []).length
            ? '<div class="tsd-intel-meta"><b>Επόμενες ερωτήσεις:</b></div><ul class="tsd-intel-list">'
              + (item.next_questions || []).map(function (x) { return '<li>' + esc(x) + '</li>'; }).join('')
              + '</ul>'
            : '';
        var full = item.article_text
            ? '<details class="tsd-intel-details"><summary>Πλήρες κείμενο πηγής'
              + (item.full_text ? '' : ' (διαθέσιμο απόσπασμα)') + '</summary>'
              + '<div class="full">' + esc(item.article_text) + '</div></details>'
            : '';
        return '<div class="tsd-intel-card">'
            + '<div class="tsd-intel-title">' + esc(item.title || 'Πηγή χωρίς τίτλο') + '</div>'
            + '<div class="tsd-intel-meta"><span class="tsd-intel-chip">'
            + esc(item.relation || 'assessment') + '</span>'
            + '<span>relevance ' + intelPct(item.relevance_score) + '</span>'
            + '<span>confidence ' + intelPct(item.confidence) + '</span>'
            + (meta.length ? '<span>' + meta.join(' <span>·</span> ') + '</span>' : '')
            + '</div>'
            + '<div class="tsd-intel-why">' + esc(item.why_it_matters || 'Χωρίς αιτιολόγηση.') + '</div>'
            + quotes
            + (ents ? '<div class="tsd-intel-meta">' + ents + '</div>' : '')
            + caveats + scenarios + questions + full
            + '</div>';
    }

    function intelStatusText(d) {
        var status = d.status || 'idle';
        if (status === 'queued') return 'Σε αναμονή ανάλυσης…';
        if (status === 'running') return 'Αναλύεται…';
        if (status === 'error') return 'Σφάλμα ανάλυσης';
        if (status === 'done') {
            return 'Ολοκληρώθηκε · ' + (d.relevant || 0) + ' σχετικά · '
                + (d.rejected || 0) + ' απορρίφθηκαν';
        }
        return 'Δεν έχει τρέξει ακόμη';
    }

    function renderIntelAI(d, tenderId) {
        if (!d) return '';
        var status = d.status || 'idle';
        var items = (d.items || []).filter(function (x) {
            return x.relevant === true && x.status !== 'error';
        });
        var labelClass = status === 'running' || status === 'queued'
            ? ' running' : (status === 'error' ? ' error' : '');
        var running = status === 'queued' || status === 'running';
        var button = '<button type="button" class="tsd-intel-btn"'
            + (running ? ' disabled' : '')
            + ' onclick="tsdRunIntelAI(\'' + esc(tenderId || '') + '\', '
            + (status === 'done' ? 'true' : 'false') + ')">'
            + (running ? 'Αναλύεται…' : (status === 'done' ? 'Επανάληψη AI ανάλυσης' : 'AI ανάλυση'))
            + '</button>';
        var out = '<div id="tsd-intel-ai" class="tsd-intel">'
            + '<div class="tsd-intel-kicker">AI assessments · evidence-first</div>'
            + '<div class="tsd-intel-actions"><span class="tsd-intel-status'
            + labelClass + '">' + esc(intelStatusText(d)) + '</span>' + button
            + '<a class="tsd-intel-btn secondary" href="/darkroom?tab=intel&tender_id='
            + encodeURIComponent(String(tenderId || '')) + '">Intel Room →</a></div>';
        if (status === 'error' && d.error) {
            out += '<div class="tsd-intel-note">⚠️ ' + esc(d.error) + '</div>';
        }
        if (items.length) {
            items.forEach(function (item) { out += intelItemHtml(item); });
        } else if (status === 'done') {
            out += '<div class="tsd-intel-empty">✓ Δεν βρέθηκε υπερασπίσιμη σχέση — '
                + 'δεν εμφανίζονται άσχετα άρθρα.</div>';
        } else if (!running) {
            out += '<div class="tsd-intel-body">Η AI ανάλυση δεν έχει τρέξει ακόμη. '
                + 'Πάτησε «AI ανάλυση» για να αξιολογηθούν οι πηγές με evidence.</div>';
        }
        if (d.note) {
            out += '<div class="tsd-intel-note">ℹ️ ' + esc(d.note) + '</div>';
        }
        return out + '</div>';
    }

    function intelToken() {
        return localStorage.getItem('ts_token') || '';
    }

    async function intelFetch(url, opts) {
        opts = opts || {};
        opts.headers = Object.assign({}, opts.headers || {}, {
            'Authorization': 'Bearer ' + intelToken(),
        });
        var r = await fetch(url, opts);
        if (!r.ok) throw new Error('HTTP ' + r.status);
        return await r.json();
    }

    async function pollIntelAssessments(tenderId) {
        for (var i = 0; i < 60; i++) {
            var d = await intelFetch('/api/intel/assessments?tender_id='
                + encodeURIComponent(tenderId));
            var host = document.getElementById('tsd-intel-ai');
            if (host) host.outerHTML = renderIntelAI(d, tenderId);
            if (d.status !== 'queued' && d.status !== 'running') return;
            await new Promise(function (res) { setTimeout(res, 2500); });
        }
    }

    window.tsdRunIntelAI = async function (tenderId, force) {
        if (!/^[a-f0-9]{24}$/i.test(String(tenderId || ''))) return;
        var host = document.getElementById('tsd-intel-ai');
        if (host) {
            host.outerHTML = renderIntelAI(
                {status: 'running', note: 'Η AI ανάλυση τρέχει…'}, tenderId);
        }
        try {
            await intelFetch('/api/intel/assessments/run?tender_id='
                + encodeURIComponent(tenderId) + (force ? '&force=true' : ''),
                {method: 'POST'});
            await pollIntelAssessments(tenderId);
        } catch (e) {
            var box = document.getElementById('tsd-intel-ai');
            if (box) {
                box.outerHTML = renderIntelAI({
                    status: 'error', error: e.message || 'Αποτυχία AI ανάλυσης',
                }, tenderId);
            }
        }
    };

    function maybeAutoRunIntel(d, tenderId) {
        if (!d || d.status !== 'idle' || (d.items || []).length) return;
        var key = 'tsd_intel_auto_' + tenderId;
        try {
            if (sessionStorage.getItem(key)) return;
            sessionStorage.setItem(key, '1');
        } catch (e) { return; }
        window.tsdRunIntelAI(tenderId, false);
    }

    function renderChainGraph(c) {
        if (!c || !c.available) return '';
        var eur = function (v) {
            return Number(v).toLocaleString('el-GR') + '€';
        };
        var typeLabels = {
            tender: 'Διαγωνισμός', authority: 'Αναθέτουσα αρχή',
            cpv: 'CPV', award: 'Ανάθεση', contract: 'Σύμβαση',
            payments: 'Πληρωμές', company: 'Εταιρεία', person: 'Πρόσωπο',
            assessment: 'AI assessment',
        };
        var metaKeys = [
            ['value_eur', 'Αξία', 'eur'], ['amount_eur', 'Ποσό', 'eur'],
            ['total_eur', 'Σύνολο', 'eur'], ['deadline', 'Λήξη', ''],
            ['date', 'Ημερομηνία', ''], ['signed_at', 'Υπογραφή', ''],
            ['award_ada', 'ADA', ''], ['adam', 'ADAM', ''],
            ['source_id', 'Κωδικός', ''], ['contractor', 'Ανάδοχος', ''],
            ['count', 'Πλήθος', ''], ['last_at', 'Τελευταία', ''],
            ['source', 'Πηγή', ''], ['relevance', 'Relevance', 'pct'],
            ['confidence', 'Confidence', 'pct'],
        ];
        var steps = c.steps || [];
        var missing = c.missing || [];
        var out = '<div class="tsd-chain"><div class="tsd-chain-kicker">'
            + 'Exact identifiers μόνο · ' + (c.summary && c.summary.nodes || 0)
            + ' nodes · ' + (c.summary && c.summary.edges || 0) + ' edges</div>';
        steps.forEach(function (s) {
            var meta = [];
            var m = s.meta || {};
            metaKeys.forEach(function (k) {
                if (m[k[0]] == null || m[k[0]] === '') return;
                var v = m[k[0]];
                if (k[2] === 'eur' && isFinite(Number(v))) v = eur(Number(v));
                else if (k[2] === 'pct' && isFinite(Number(v))) v = intelPct(v);
                meta.push('<span><b>' + k[1] + ':</b> ' + esc(v) + '</span>');
            });
            out += '<div class="tsd-chain-step"><div class="tsd-chain-label">'
                + esc(typeLabels[s.type] || s.type) + ': '
                + esc(s.label || '—')
                + (s.relation ? '<span class="tsd-chain-rel">' + esc(s.relation)
                                + '</span>' : '') + '</div>'
                + (meta.length ? '<div class="tsd-chain-meta">'
                                 + meta.join(' · ') + '</div>' : '')
                + (s.url ? '<div class="tsd-chain-meta"><a class="tsd-intel-link" href="'
                           + esc(s.url) + '" target="_blank" rel="noopener">πηγή ↗</a></div>' : '')
                + '</div>';
        });
        missing.forEach(function (m) {
            out += '<div class="tsd-chain-step missing"><div class="tsd-chain-label">'
                + esc(typeLabels[m.type] || m.type) + ' — δεν βρέθηκε</div>'
                + '<div class="tsd-chain-meta">' + esc(m.reason || '') + '</div></div>';
        });
        if (c.note) out += '<div class="tsd-chain-note">ℹ️ ' + esc(c.note) + '</div>';
        out += '<div class="tsd-chain-meta" style="margin-top:6px">'
            + '<a class="tsd-intel-link" href="/graph">Άνοιγμα Project Graph →</a></div>';
        return out + '</div>';
    }

    window.tsdSimulate = function (value, cpv) {
        if (!value || value <= 0) { alert('Δεν υπάρχει εκτιμώμενη αξία.'); return; }
        var players = prompt('Πόσοι αναμένεται να παίξουν;', '4');
        if (players === null) return;
        var disc = prompt('% κάτω από την εκτίμηση (η προσφορά σου);', '10');
        if (disc === null) return;
        var cost = prompt('Κόστος ως % της τιμής σου (ΚΕΝΟ = ΑΥΤΟΜΑΤΟ από τα έργα σου — Margin!);', '');
        if (cost === null) return;
        var box = document.getElementById('tsd-sim-result');
        if (!box) return;
        box.innerHTML = '<div class="tsd-sub">⏳ Προσομοιώνω…</div>';
        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/simulate/bid', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok },
            body: JSON.stringify({ value_eur: value, cpv: cpv,
                                   players: parseInt(players, 10) || 4,
                                   discount_pct: parseFloat(disc) || 0,
                                   cost_pct: cost.trim() ? parseFloat(cost) : null })
        }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
          .then(function (x) {
              if (!x.ok) throw new Error((x.d && x.d.detail) || 'Σφάλμα');
              var d = x.d;
              var res = d.result || {};
              var h = '<div style="background:#eef2ff;border:1px solid #c7d2fe;border-radius:10px;padding:12px;margin-top:8px">'
                  + '<div style="font-weight:800;color:#312e81;margin-bottom:6px">🎲 ΑΠΟΤΕΛΕΣΜΑ ΠΡΟΣΟΜΟΙΩΣΗΣ'
                  + (d.id ? ' <span style="font-weight:400;font-size:10.5px;color:#6366f1">(αποθηκεύτηκε στο ιστορικό!)</span>' : '')
                  + '</div>'
                  + '<div class="tsd-kv" style="grid-template-columns:150px 1fr">'
                  + '<b>P(νίκης)</b><span><b>' + Math.round((res.p_win || 0) * 100) + '%</b> (' + players + ' παίκτες!)</span>'
                  + '<b>Αναμενόμενη αξία (EV)</b><span><b style="color:' + ((res.ev_eur || 0) >= 0 ? '#047857' : '#b91c1c') + '">'
                  + ((res.ev_eur || 0) >= 0 ? '+' : '') + Math.round(res.ev_eur || 0).toLocaleString('el-GR') + '€</b></span>'
                  + '<b>Μικτό περιθώριο</b><span>' + Math.round(res.gross_margin_eur || 0).toLocaleString('el-GR') + '€</span>'
                  + '<b>Break-even</b><span>' + (d.breakeven_players ? d.breakeven_players + ' παίκτες' : 'δεν χάνει!') + '</span>'
                  + (d.ml_discount ? '<b>🤖 ML έκπτωση</b><span>p25 ' + d.ml_discount.p25_pct + '% · <b>median ' + d.ml_discount.p50_pct + '%</b> · p75 ' + d.ml_discount.p75_pct + '% <span style="color:#94a3b8;font-size:10px">(n=' + d.ml_discount.n_train + ' πραγματικοί)</span></span>' : '')
                  + (d.ev_per_hour_eur != null ? '<b>⏱️ EV / ώρα</b><span>€' + Math.round(d.ev_per_hour_eur).toLocaleString('el-GR') + '</span>' : '')
                  + (d.exposure ? '<b>📊 Έκθεση φόρτου</b><span>€' + Math.round(d.exposure.current_open_eur).toLocaleString('el-GR') + ' → €' + Math.round(d.exposure.with_new_bid_eur).toLocaleString('el-GR') + ' <b>(+' + d.exposure.increase_pct + '%)</b></span>' : '')
                  + '</div>'
                  + '<div style="margin-top:8px;font-size:11.5px;color:#4338ca;font-weight:700">Σενάρια:</div>'
                  + '<table style="width:100%;font-size:11.5px;margin-top:2px">'
                  + '<tr style="color:#64748b"><td>Παίκτες</td><td>P(νίκης)</td><td style="text-align:right">EV</td></tr>';
              (d.scenarios || []).forEach(function (s) {
                  var hl = s.players === (parseInt(players, 10) || 4)
                      ? ' style="background:#e0e7ff;font-weight:700"' : '';
                  h += '<tr' + hl + '><td>' + s.players + '</td><td>'
                      + Math.round((s.p_win || 0) * 100) + '%</td><td style="text-align:right">'
                      + ((s.ev_eur >= 0 ? '+' : '') + Math.round(s.ev_eur).toLocaleString('el-GR')) + '€</td></tr>';
              });
              h += '</table>'
                  + ((d.notes || []).length
                      ? '<div style="margin-top:8px;font-size:11px;color:#475569">'
                        + (d.notes || []).slice(0, 4).map(function (n) {
                            return '• ' + esc(n);
                          }).join('<br>') + '</div>'
                      : '')
                  + '<div class="tsd-sub" style="margin-top:8px">σενάριο με τις υποθέσεις σου — όχι βεβαιότητα!</div></div>';
              box.innerHTML = h;
          })
          .catch(function (e) {
              box.innerHTML = '<div class="tsd-sub" style="color:#b91c1c">⚠️ ' + esc(e.message || 'Σφάλμα') + '</div>';
          });
    };

    function simResultHtml(r, basis, dec) {
        if (!r || r.p_award == null) {
            return '<div class="tsd-sub">πατήστε «Υπολόγισε»</div>';
        }
        var bench = r.benchmarks || {};
        var h = '<div style="background:#eef2ff;border:1px solid #c7d2fe;'
            + 'border-radius:10px;padding:12px">'
            + '<div class="tsd-kv" style="grid-template-columns:190px 1fr">'
            + '<b>P(ανάθεση)</b><span><b>'
            + Math.round((r.p_award || 0) * 100) + '%</b> (' + r.players
            + ' παίκτες)</span>'
            + '<b>Expected νέα σύμβαση</b><span><b style="color:#312e81">€'
            + Number(r.expected_eur || 0).toLocaleString('el-GR')
            + '</b></span>'
            + (r.impact_pct != null
                ? '<b>Επίπτωση στο pipeline</b><span>+' + r.impact_pct
                  + '% (ιστορικό €' + Number(dec || 0).toLocaleString('el-GR')
                  + ')</span>' : '')
            + '<b>Θέση τιμής</b><span>' + (r.discount_pct || 0)
            + '% κάτω από εκτίμηση · βάση: ' + basis
            + (bench.n ? ' (n=' + Number(bench.n).toLocaleString('el-GR') + ')'
                       : '') + '</span>'
            + '</div>'
            + '<div style="margin-top:8px;font-size:11.5px;color:#4338ca;'
            + 'font-weight:700">Σενάρια ανά ανταγωνισμό:</div>'
            + '<table style="width:100%;font-size:11.5px;margin-top:2px">'
            + '<tr style="color:#64748b"><td>Παίκτες</td><td>P(ανάθεση)</td>'
            + '<td style="text-align:right">Expected</td></tr>';
        (r.scenarios || []).forEach(function (sc) {
            var hl = sc.players === r.players
                ? ' style="background:#e0e7ff;font-weight:700"' : '';
            h += '<tr' + hl + '><td>' + sc.players + '</td><td>'
                + Math.round((sc.p_award || 0) * 100) + '%</td>'
                + '<td style="text-align:right">€'
                + Number(sc.expected_eur || 0).toLocaleString('el-GR')
                + '</td></tr>';
        });
        h += '</table><div class="tsd-sub" style="margin-top:8px">σενάριο, '
            + 'όχι βεβαιότητα — margin/cost bidder δεν παίζουν εδώ!</div>'
            + '</div>';
        return h;
    }

    window.tsdPipelineSim = function (defVal, cpv, dec) {
        var v = parseFloat((document.getElementById('tsd-sim-val') || {}).value)
            || defVal;
        var pl = parseInt(
            (document.getElementById('tsd-sim-pl') || {}).value, 10) || 4;
        var ds = ((document.getElementById('tsd-sim-disc') || {}).value || '')
            .trim();
        var box = document.getElementById('tsd-sim-result');
        if (!box) return;
        box.innerHTML = '<div class="tsd-sub">⏳ Υπολογίζω…</div>';
        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/simulate/pipeline', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json',
                       'Authorization': 'Bearer ' + tok },
            body: JSON.stringify({ value_eur: v, cpv: cpv, players: pl,
                                   discount_pct: ds ? parseFloat(ds) : null,
                                   decayed_eur: dec || 0 })
        }).then(function (r) {
            return r.json().then(function (d) { return { ok: r.ok, d: d }; });
        }).then(function (x) {
            if (!x.ok) throw new Error((x.d && x.d.detail) || 'Σφάλμα');
            var basis = x.d.discount_basis === 'ml' ? 'ML έκπτωση'
                : (x.d.discount_basis === 'market' ? 'median αγοράς'
                                                   : 'υπόθεση');
            box.innerHTML = simResultHtml(x.d, basis, dec);
        }).catch(function (e) {
            box.innerHTML = '<div class="tsd-sub" style="color:#b91c1c">⚠️ '
                + esc(e.message || 'Σφάλμα') + '</div>';
        });
    };

    function renderRisk(rd, rp) {
        if (!rd) return '';
        var icon = rd.level === 'improving' ? '📈'
            : (rd.level === 'deteriorating' ? '📉'
            : (rd.level === 'material_deterioration' ? '⛔' : '➡️'));
        var h = '<div style="font-size:12.5px;font-weight:700;color:#0f172a">'
            + icon + ' Κατεύθυνση: ' + esc(rd.level_label || '')
            + ' · σκορ ' + (rd.score > 0 ? '+' : '') + (rd.score || 0) + '</div>';
        (rd.flags || []).forEach(function (fl) {
            h += '<div class="tsd-sub">' + (fl.severity < 0 ? '🔻' : '🔼')
                + ' ' + esc(fl.label || '')
                + (fl.display ? ' · ' + esc(fl.display) : '') + '</div>';
        });
        if (rp && rp.probability != null) {
            h += '<div style="margin-top:5px;font-size:12px;font-weight:700;color:#1e293b">'
                + '🎲 P(δυσχέρεια 12μ): '
                + Math.round((rp.probability || 0) * 100) + '%'
                + '<span style="font-weight:400;color:#94a3b8"> · κάλυψη δεικτών '
                + Math.round((rp.coverage || 0) * 100) + '%'
                + (((rp.drivers || []).length)
                    ? ' · ' + (rp.drivers || []).slice(0, 2).map(function (d) {
                        return esc(d.label);
                    }).join(' · ')
                    : ' · κανένας ενεργός δείκτης κινδύνου')
                + '</span></div>';
        }
        h += '<div class="tsd-sub" style="margin-top:3px;font-size:10.5px">'
            + esc(rd.disclaimer || '') + '</div>';
        return h;
    }

    function renderScenarios(sc) {
        if (!sc || !(sc.scenarios || []).length) return '';
        var h = '';
        (sc.scenarios || []).forEach(function (s) {
            var badge = s.severity === 'stress' ? '⚠'
                : (s.severity === 'warning' ? '!' : 'i');
            var num = s.numbers || {};
            h += '<div style="border-bottom:1px solid #f1f5f9;padding:4px 0;'
                + 'font-size:12px"><b>' + badge + '</b> ' + esc(s.title || '')
                + (num.delta_pp !== undefined
                    ? ' <span style="color:#64748b;font-size:11px">P: '
                      + num.base_pct + '% → ' + num.stressed_pct + '% ('
                      + (num.delta_pp >= 0 ? '+' : '') + num.delta_pp
                      + 'pp)</span>'
                    : '')
                + '</div>';
        });
        if (sc.narration) {
            h += '<div class="tsd-sub" style="margin-top:6px;font-style:italic">'
                + esc(sc.narration) + '</div>';
        }
        if (sc.disclaimer) {
            h += '<div class="tsd-sub" style="margin-top:4px;font-size:10.5px">'
                + esc(sc.disclaimer) + '</div>';
        }
        return h;
    }

    function renderGleif(g) {
        if (!g || !g.entity) return '';
        var e = g.entity || {};
        var h = '<div style="font-size:12.5px"><b>' + esc(e.name || '') + '</b>'
            + ' · LEI ' + esc(e.lei || '—')
            + (e.city ? ' · ' + esc(e.city) : '')
            + (e.country ? ', ' + esc(e.country) : '') + '</div>';
        if (g.ultimate_parent) {
            h += '<div class="tsd-sub" style="color:#0f766e;font-weight:700">'
                + '🏛 Ultimate parent: '
                + esc(g.ultimate_parent.name || '—')
                + (g.ultimate_parent.country
                    ? ' (' + esc(g.ultimate_parent.country) + ')' : '')
                + '</div>';
        }
        var ex = g.ultimate_parent_exception || g.direct_parent_exception;
        if (ex) {
            h += '<div class="tsd-sub" style="color:#334155">👤 <b>Έλεγχος '
                + 'από φυσικά πρόσωπα</b> — δηλωμένη εξαίρεση γονέα ('
                + esc(ex.reason || '') + ')</div>';
        }
        if (!g.ultimate_parent && !ex) {
            h += '<div class="tsd-sub">Δεν έχει δηλωθεί γονέας/θυγατρική '
                + 'στο GLEIF.</div>';
        }
        var meta = [];
        if (e.gemi) meta.push('Αρ. ΓΕΜΗ: ' + esc(e.gemi));
        if ((g.isins || []).length) {
            meta.push('ISIN: ' + esc((g.isins || []).join(', ')));
        }
        if (e.last_update) {
            meta.push('ενημ.: ' + esc(String(e.last_update).slice(0, 10)));
        }
        if (meta.length) h += '<div class="tsd-sub">' + meta.join(' · ')
            + '</div>';
        if (g.record_url) {
            h += '<div class="tsd-sub"><a href="' + esc(g.record_url)
                + '" target="_blank" rel="noopener" style="color:#2563eb">'
                + 'GLEIF record ↗</a></div>';
        }
        h += '<div class="tsd-sub" style="font-size:10.5px">'
            + esc(g.disclaimer || '') + '</div>';
        return h;
    }

    function renderStock(s) {
        if (!s || s.last_close == null) return '';
        var fmtPct = function (v) {
            if (v == null) return '—';
            var c = v >= 0 ? '#047857' : '#b91c1c';
            return '<b style="color:' + c + '">' + (v >= 0 ? '+' : '')
                + v + '%</b>';
        };
        var z = s.z20;
        var zc = z == null ? '#64748b'
            : (z <= -2 ? '#b91c1c' : (z >= 2 ? '#047857' : '#334155'));
        var spark = s.spark || [];
        var svg = '';
        if (spark.length >= 2) {
            var mn = Math.min.apply(null, spark);
            var mx = Math.max.apply(null, spark);
            var rng = (mx - mn) || 1;
            var pts = spark.map(function (v, i) {
                var x = (i / (spark.length - 1)) * 120;
                var y = 26 - ((v - mn) / rng) * 22 - 2;
                return x.toFixed(1) + ',' + y.toFixed(1);
            }).join(' ');
            svg = '<svg width="120" height="26" style="vertical-align:middle">'
                + '<polyline fill="none" stroke="#4f46e5" stroke-width="1.6" '
                + 'points="' + pts + '"/></svg>';
        }
        return '<div class="tsd-kv" style="grid-template-columns:150px 1fr">'
            + '<b>Τιμή (κλείσιμο)</b><span><b>€'
            + Number(s.last_close).toLocaleString('el-GR',
                { minimumFractionDigits: 2 })
            + '</b> · ' + esc(String(s.last_date || '')) + ' ' + svg
            + '</span>'
            + '<b>Μεταβολές</b><span>1ημ ' + fmtPct(s.pct_1d) + ' · 5ημ '
            + fmtPct(s.pct_5d) + ' · 20ημ ' + fmtPct(s.pct_20d) + '</span>'
            + (z != null
                ? '<b>z-score 20ημ</b><span><b style="color:' + zc + '">'
                  + z + '</b> (μέσος €'
                  + Number(s.avg20 || 0).toLocaleString('el-GR',
                      { minimumFractionDigits: 2 }) + ')</span>'
                : '')
            + (function () {
                var mt = s.merton || {};
                if (mt.available !== true || mt.distance_to_default == null) {
                    return '';
                }
                var pd = mt.probability_of_default;
                var pc = pd == null ? '#334155'
                    : (pd >= 0.2 ? '#b91c1c'
                        : (pd >= 0.05 ? '#b45309' : '#047857'));
                return '<b>📐 Merton DD</b><span>' + mt.distance_to_default
                    + ' · PD(12μ) <b style="color:' + pc + '">'
                    + (pd == null ? '?' : (pd * 100).toFixed(1) + '%')
                    + '</b> <span style="color:#64748b">(risk-neutral, '
                    + 'όχι rating)</span></span>';
            })()
            + '</div>'
            + '<div class="tsd-sub" style="margin-top:6px">Daily close (ΧΑΑ) '
            + '— όχι real-time. z ≤ −2 = ασυνήθιστα χαμηλά vs 20ημ '
            + '(προς διερεύνηση, όχι σήμα αγοράς!).</div>'
            + '<div id="tsd-explained" style="margin-top:6px"></div>';
    }

    window.tsdExplainMove = function (vat) {
        var box = document.getElementById('tsd-explained');
        if (!box || !vat) return;
        box.innerHTML = '<div class="tsd-sub">⏳ Αναλύω τα γεγονότα του γράφου…</div>';
        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/investsense/explained-move?vat='
              + encodeURIComponent(vat),
              { headers: { 'Authorization': 'Bearer ' + tok } })
            .then(function (r) {
                return r.json().then(function (d) {
                    return { ok: r.ok, d: d };
                });
            })
            .then(function (x) {
                if (!x.ok) { box.innerHTML = ''; return; }
                var d = x.d || {};
                if (!d.available) {
                    box.innerHTML = '<div class="tsd-sub" style="color:#047857">'
                        + '✓ ' + esc(d.reason || '—') + '</div>';
                    return;
                }
                var ev = (d.evidence || []).map(function (e) {
                    var clip = e.kind === 'price' ? '#eef2ff'
                        : (e.kind === 'contract' ? '#ecfdf5'
                        : (e.kind === 'news' ? '#fffbeb'
                        : (e.kind === 'sanctions' ? '#fef2f2' : '#f8fafc')));
                    return '<div style="background:' + clip + ';border:1px '
                        + 'solid #e2e8f0;border-radius:6px;padding:5px 7px;'
                        + 'margin-bottom:3px;font-size:11.5px">'
                        + '<b>[' + e.id + ']</b> ' + esc(e.text)
                        + (e.url ? ' <a href="' + esc(e.url)
                            + '" target="_blank" rel="noopener" '
                            + 'style="color:#2563eb">πηγή ↗</a>' : '')
                        + '</div>';
                }).join('');
                var conf = d.confidence === 'high' ? 'ΥΨΗΛΗ'
                    : (d.confidence === 'medium' ? 'ΜΕΣΑΙΑ' : 'ΧΑΜΗΛΗ');
                box.innerHTML = '<div style="background:#fff7ed;border:1px '
                    + 'solid #fed7aa;border-radius:10px;padding:10px">'
                    + '<div style="font-weight:800;color:#9a3412;'
                    + 'font-size:12px;margin-bottom:4px">📉 ΓΙΑΤΙ ΚΙΝΗΘΗΚΕ; '
                    + '— πιθανές συνδέσεις</div>'
                    + '<div style="font-size:12.5px;line-height:1.55;'
                    + 'margin-bottom:8px">' + esc(d.narrative || '') + '</div>'
                    + ev
                    + '<div class="tsd-sub" style="margin-top:6px">'
                    + 'συσχέτιση ≠ αιτιότητα · ΟΧΙ επενδυτική συμβουλή · '
                    + 'βεβαιότητα: ' + conf + '</div></div>';
            })
            .catch(function () { box.innerHTML = ''; });
    };

    function renderSim(s) {
        if (!s || !s.value_eur) return '';
        var pc = s.precomputed || {};
        var dec = s.decayed_eur || 0;
        var basis = pc.discount_basis === 'ml' ? 'ML έκπτωση'
            : (pc.discount_basis === 'market' ? 'median αγοράς' : 'υπόθεση');
        var cpvJs = s.cpv ? "'" + s.cpv + "'" : 'null';
        return '<div style="font-size:12.5px;color:#334155;margin-bottom:6px">'
            + 'Αν η εταιρεία διεκδικήσει νέο έργο — expected ανάθεση '
            + '(invest view):</div>'
            + '<div style="display:flex;gap:8px;align-items:end;'
            + 'flex-wrap:wrap;margin-bottom:8px">'
            + '<label style="font-size:11px;color:#64748b">Αξία €<br>'
            + '<input id="tsd-sim-val" type="number" value="' + s.value_eur
            + '" style="width:118px;border:1px solid #cbd5e1;border-radius:'
            + '6px;padding:4px 6px;font-size:12.5px"></label>'
            + '<label style="font-size:11px;color:#64748b">Παίκτες<br>'
            + '<input id="tsd-sim-pl" type="number" value="4" min="1" '
            + 'max="30" style="width:62px;border:1px solid #cbd5e1;'
            + 'border-radius:6px;padding:4px 6px;font-size:12.5px"></label>'
            + '<label style="font-size:11px;color:#64748b">Έκπτωση % '
            + '(κενό = αυτόματο)<br>'
            + '<input id="tsd-sim-disc" type="number" step="0.5" '
            + 'style="width:92px;border:1px solid #cbd5e1;border-radius:'
            + '6px;padding:4px 6px;font-size:12.5px"></label>'
            + '<button onclick="tsdPipelineSim(' + s.value_eur + ','
            + cpvJs + ',' + dec + ')" style="background:#4f46e5;color:#fff;'
            + 'border:0;border-radius:8px;padding:7px 14px;font-weight:700;'
            + 'cursor:pointer">📈 Υπολόγισε</button>'
            + '</div>'
            + '<div id="tsd-sim-result">'
            + simResultHtml(pc, basis, dec) + '</div>'
            + '<div class="tsd-sub" style="margin-top:4px">prefill: μέση '
            + 'ανάθεση €' + Number(s.value_eur).toLocaleString('el-GR')
            + ' (n=' + (s.n_contracts || 0) + ') · ιστορικό pipeline €'
            + Number(dec).toLocaleString('el-GR') + '</div>';
    }

    function renderPublicExposure(x) {
        if (!x || !x.available) return '';
        var h = '<div class="tsd-kv" style="grid-template-columns:150px 1fr">'
            + '<b>Συμβάσεις</b><span>' + (x.contracts || 0) + '</span>'
            + '<b>Αξία</b><span>' + fmtEur(x.value_eur) + '</span>'
            + '<b>Φορείς</b><span>' + (x.authorities || 0) + '</span>'
            + '<b>Περίοδος</b><span>' + esc(((x.period || {}).from || '').slice(0, 10)) + ' → ' + esc(((x.period || {}).to || '').slice(0, 10)) + '</span>'
            + '</div>';
        if (x.concentration && x.concentration.risk) {
            h += '<div class="tsd-sub" style="color:#b45309;margin-top:5px">⚠ Ρίσκο συγκέντρωσης: '
                + esc(x.concentration.top_authority || '') + ' · '
                + Math.round((x.concentration.share || 0) * 100) + '% της δημόσιας αξίας.</div>';
        }
        if ((x.top_authorities || []).length) {
            h += '<div style="margin-top:6px"><b>Top authorities</b></div>';
            (x.top_authorities || []).slice(0, 4).forEach(function (a) {
                h += '<div class="tsd-sub">• ' + esc(a.authority || '—')
                    + ' · ' + (a.contracts || 0) + ' συμβάσεις · '
                    + fmtEur(a.value_eur) + ' · ' + Math.round((a.share || 0) * 100) + '%</div>';
            });
        }
        h += '<div class="tsd-sub" style="margin-top:5px">' + esc(x.disclaimer || '') + '</div>';
        return h;
    }

    function renderExit(x) {
        if (!x || x.available !== true || x.score == null) return '';
        var band = x.band || '?';
        var color = band === 'A' ? '#047857'
            : (band === 'B' ? '#0b7a4b' : (band === 'C' ? '#b45309' : '#b91c1c'));
        var f = (x.factors || []).map(function (it) {
            return '<tr><td style="padding:2px 6px">' + esc(it.label) + '</td>'
                + '<td style="padding:2px 6px;text-align:right"><b>'
                + (it.score == null ? '—' : it.score) + '</b></td>'
                + '<td style="padding:2px 6px;color:#64748b">'
                + esc(String(it.evidence || '')) + '</td></tr>';
        }).join('');
        var imp = (x.improvements || []).map(function (it) {
            return '<li>' + esc(it.label) + ' → ' + esc(it.action || '') + '</li>';
        }).join('');
        return '<p><b style="color:' + color + '">' + x.score + '/100 · '
            + band + '</b> — ' + esc(x.band_label || '') + '</p>'
            + '<table style="width:100%;font-size:12px">' + f + '</table>'
            + (imp ? '<div style="font-size:12px;margin-top:6px"><b>Για να ανέβει:</b>'
                + '<ul style="margin:4px 0 0 16px">' + imp + '</ul></div>' : '')
            + '<div class="tsd-sub" style="margin-top:6px">'
            + esc(x.disclaimer || '') + '</div>';
    }

    function renderComparables(x) {
        if (!x || x.available !== true || !x.n) return '';
        var rows = (x.comparables || []).map(function (c) {
            var fin = c.revenue != null
                ? Number(c.revenue).toLocaleString('el-GR') + ' €' : '—';
            var m = c.ev_ebitda != null
                ? (' · EV/EBITDA ' + c.ev_ebitda) : '';
            return '<tr><td style="padding:2px 6px">'
                + esc(String(c.name || '')).slice(0, 44) + '</td>'
                + '<td style="padding:2px 6px;text-align:right">'
                + (c.similarity != null ? c.similarity : '') + '</td>'
                + '<td style="padding:2px 6px;text-align:right">' + fin + m
                + '</td></tr>';
        }).join('');
        var mul = x.multiples || {};
        var mtext = [];
        ['ev_ebitda', 'ev_revenue', 'pe'].forEach(function (k) {
            var s = mul[k] || {};
            if (s.median != null) {
                mtext.push(k.toUpperCase() + ' median ' + s.median
                    + ' (n=' + s.n + ')');
            }
        });
        var cov = x.financials_coverage || {};
        return '<table style="width:100%;font-size:12px">'
            + '<tr><th style="text-align:left">Εταιρεία</th>'
            + '<th style="text-align:right">similarity</th>'
            + '<th style="text-align:right">revenue / multiple</th></tr>'
            + rows + '</table>'
            + (mtext.length ? '<p style="font-size:12px;margin-top:6px">'
                + '<b>Multiples:</b> ' + mtext.join(' · ') + '</p>' : '')
            + '<div class="tsd-sub" style="margin-top:6px">Financials coverage: '
            + (cov.with_revenue || 0) + '/' + (cov.of || 0) + '. '
            + esc(x.disclaimer || '') + '</div>';
    }

    function renderOsint(o) {
        if (!o) return '';
        var items = o.items || [];
        var checked = o.checked || {};
        var n = (checked.dark || 0) + (checked.telegram || 0);
        var np = o.n_persons || 0;
        var dd = np ? ' + ' + np + ' πρόσωπα διοίκησης/μετόχων' : '';
        if (!items.length) {
            return '<div style="font-size:12.5px;color:#047857;font-weight:700">'
                + '✓ Καμία αναφορά' + (np ? ' (εταιρεία ή πρόσωπα)' : '') + '</div>'
                + '<div class="tsd-sub">Έλεγχοι due diligence: εταιρεία' + dd
                + ' σε ' + n + ' σήματα (dark pool: '
                + (checked.dark || 0) + ' · telegram: ' + (checked.telegram || 0)
                + '). Νέα σήματα ελέγχονται αυτόματα σε κάθε refresh.</div>';
        }
        var rows = items.map(function (it) {
            var chip = it.kind === 'telegram' ? '📨 Telegram' : '🌑 Dark pool';
            var chips = (it.matched || []).map(function (m) {
                var icon = m.kind === 'person' ? '👤 '
                    : (m.kind === 'afm' ? '🆔 ' : '🏢 ');
                return '<span style="background:#fef3c7;border:1px solid '
                    + '#fcd34d;border-radius:6px;padding:1px 6px;margin-right:'
                    + '4px;font-size:11px">' + icon + esc(m.name) + '</span>';
            }).join('');
            return '<div style="border:1px solid #e2e8f0;border-radius:8px;'
                + 'padding:8px;margin-bottom:6px">'
                + '<div style="font-size:11px;color:#64748b">' + chip
                + (it.source ? ' · ' + esc(it.source) : '')
                + (it.date ? ' · ' + esc(String(it.date).slice(0, 10)) : '')
                + (it.credibility != null ? ' · credibility ' + it.credibility : '')
                + '</div>'
                + (chips ? '<div style="margin:3px 0">' + chips + '</div>' : '')
                + '<div style="font-size:12.5px;margin:2px 0">'
                + esc(it.snippet || '') + '</div>'
                + (it.url ? '<a href="' + esc(it.url) + '" target="_blank" '
                    + 'rel="noopener" style="font-size:11px;color:#2563eb">'
                    + 'πηγή ↗</a>' : '')
                + '</div>';
        }).join('');
        return rows + '<div style="margin-top:6px;font-size:11px;color:#f59e0b">'
            + '⚠️ Προς διερεύνηση — μη επιβεβαιωμένα. Ελέγχθηκαν '
            + n + ' σήματα' + dd + '.</div>';
    }

    function renderDarkIntel(list) {
        if (!list || !list.length) return '';
        var rows = list.map(function (h) {
            var chips = (h.matched || []).map(function (m) {
                return '<span style="background:#ede9fe;border:1px solid #c4b5fd;'
                    + 'border-radius:6px;padding:1px 6px;margin-right:4px;'
                    + 'font-size:11px">🔑 ' + esc(m) + '</span>';
            }).join('');
            var verdict = h.llm_relevant === true
                ? '<span style="color:#047857;font-weight:700">✓ σχετικό</span>'
                : (h.llm_relevant === false
                    ? '<span style="color:#b91c1c;font-weight:700">✗ άσχετο</span>'
                    : '<span style="color:#b45309">? μη επαληθευμένο</span>');
            return '<div style="border:1px solid #e2e8f0;border-radius:8px;'
                + 'padding:8px;margin-bottom:6px">'
                + '<div style="font-size:11px;color:#64748b">'
                + '📨 ' + esc(h.channel || '')
                + (h.collected_at ? ' · ' + esc(String(h.collected_at).slice(0, 10)) : '')
                + (h.credibility != null ? ' · credibility ' + h.credibility : '')
                + ' · ' + verdict
                + (h.llm_confidence != null ? ' (' + h.llm_confidence + ')' : '')
                + '</div>'
                + (chips ? '<div style="margin:3px 0">' + chips + '</div>' : '')
                + '<div style="font-size:12.5px;margin:2px 0">'
                + esc(h.text || '') + '</div>'
                + (h.llm_reason ? '<div style="font-size:11px;color:#64748b;'
                    + 'font-style:italic">LLM: «' + esc(h.llm_reason) + '»</div>' : '')
                + (h.url ? '<a href="' + esc(h.url) + '" target="_blank" '
                    + 'rel="noopener" style="font-size:11px;color:#2563eb">'
                    + 'πηγή ↗</a>' : '')
                + '</div>';
        }).join('');
        return rows + '<div style="margin-top:6px;font-size:11px;'
            + 'color:#f59e0b">⚠️ OSINT — μη επιβεβαιωμένα· μόνο με πηγή. '
            + 'Τα «άσχετο» φιλτράρονται από το LLM.</div>'
            + '<div style="margin-top:4px"><a href="/darkroom?tab=intel" '
            + 'style="font-size:11px;color:#2563eb">Άνοιγμα Intel Room →</a></div>';
    }

    function renderLife(lf) {
        if (!lf) return '';
        var fmt = function (v) {
            return v == null ? '—' : Number(v).toLocaleString('el-GR',
                { maximumFractionDigits: 0 }) + '€';
        };
        var html = '';
        if (lf.project_key) {
            html += '<div class="tsd-row"><b>📁 Έργο γράφου</b>: '
                + esc(lf.project_title || lf.project_key)
                + (lf.stage_now ? ' · στάδιο: <b>' + esc(lf.stage_now) + '</b>' : '')
                + '<div class="tsd-sub">' + (lf.stages_n || 0)
                + ' στάδια στην αλυσίδα'
                + (lf.paid_eur ? ' · πληρωμές ' + fmt(lf.paid_eur) : '') + '</div></div>';
        }
        if ((lf.contracts || []).length) {
            (lf.contracts || []).forEach(function (c) {
                html += '<div class="tsd-row"><b>📄 Σύμβαση</b> '
                    + esc(c.adam || '') + (c.signed_at ? ' · ' + esc(c.signed_at) : '')
                    + (c.value_eur ? ' · ' + fmt(c.value_eur) : '')
                    + (c.payments_n ? ' · ' + c.payments_n + ' πληρωμές' : '')
                    + (c.value_suspect
                        ? ' <span class="tsd-badge" style="background:#fef3c7;color:#92400e" title="'
                          + esc(c.value_note || '') + '">⚠️ ύποπτο ποσό στην πηγή</span>'
                        : '')
                    + '<div class="tsd-sub">' + esc(c.title || '') + '</div>'
                    + (c.value_suspect && c.value_note
                        ? '<div class="tsd-sub" style="color:#92400e">' + esc(c.value_note) + '</div>'
                        : '')
                    + ((c.contractors || []).length
                        ? '<div class="tsd-sub">Ανάδοχοι: ' + esc((c.contractors || []).join(' · ')) + '</div>'
                        : '') + '</div>';
            });
        } else if (!lf.project_key) {
            html += '<div class="tsd-sub">Δεν βρέθηκε σύμβαση/πληρωμή για αυτό το αντικείμενο ακόμα — η «ζωή μετά» χτίζεται από το ΚΗΜΔΗΣ.</div>';
        }
        return html;
    }

    function renderDecisions(ds) {
        if (!ds || !ds.length) return '';
        var html = '';
        ds.forEach(function (d) {
            html += '<div class="tsd-row"><b>' + esc(d.code) + '</b>'
                 + badge(d.outcome)
                 + (d.retrospective ? '<span class="tsd-badge" style="background:#e0e7ff;color:#3730a3">ιστορικό</span>' : '')
                 + '<div style="color:#475569;margin-top:3px">AI: <b>' + esc(d.ai_recommended || '—') + '</b>'
                 + (d.ai_confidence ? ' (' + esc(d.ai_confidence) + ')' : '')
                 + ' · Ανθρώπου: <b>' + esc(d.human || 'εκκρεμεί') + '</b></div>'
                 + (d.human_reason ? '<div style="color:#64748b;font-style:italic">«' + esc(d.human_reason) + '»</div>' : '');
            if (!d.human) {
                html += '<div style="margin-top:8px;display:flex;gap:6px;flex-wrap:wrap;align-items:center">'
                     + '<input id="tsd-reason-' + esc(d.code) + '" placeholder="Γιατί; (μία γραμμή — χρυσάφι για το AI σου!)" '
                     + 'style="flex:1;min-width:140px;border:1px solid #e2e8f0;border-radius:8px;padding:5px 9px;font-size:12px">'
                     + '<button onclick="tsDecide(\'' + esc(d.code) + '\', \'bid\')" '
                     + 'style="background:#059669;color:#fff;border:0;border-radius:8px;padding:5px 12px;font-size:12px;font-weight:700;cursor:pointer">✓ Αποδοχή</button>'
                     + '<button onclick="tsDecide(\'' + esc(d.code) + '\', \'no_bid\')" '
                     + 'style="background:#fff;color:#b91c1c;border:1px solid #fecaca;border-radius:8px;padding:5px 12px;font-size:12px;font-weight:700;cursor:pointer">✗ Απόρριψη</button>'
                     + '</div>';
            }
            html += '</div>';
        });
        return html;
    }

    window.tsDecide = function (code, decision) {
        var reasonEl = document.getElementById('tsd-reason-' + code);
        var reason = reasonEl ? reasonEl.value : '';
        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/drawer/decide', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json',
                       'Authorization': 'Bearer ' + tok },
            body: JSON.stringify({ code: code, decision: decision, reason: reason })
        }).then(function (r) { return r.json().then(function (d) { return { ok: r.ok, d: d }; }); })
          .then(function (x) {
              if (!x.ok) throw new Error((x.d && x.d.detail) || 'Σφάλμα');
              var panel = document.querySelector('.tsd-panel');
              if (panel) {
                  var done = document.createElement('div');
                  done.style.cssText = 'margin:8px 20px;padding:8px 12px;background:#d1fae5;color:#065f46;border-radius:8px;font-size:12.5px;font-weight:700';
                  done.textContent = '✓ Η απόφαση καταγράφηκε: ' + code + ' → ' + decision + ' (στο audit!)';
                  panel.insertBefore(done, panel.querySelector('.tsd-sec:last-of-type'));
              }
          })
          .catch(function (e) { alert(e.message || 'Σφάλμα'); });
    };

    function graphFocusFor(kind, id, title) {
        var raw = String(id || '').trim();
        var digits = raw.replace(/\D/g, '');
        if (kind === 'company') {
            return digits.length === 9 ? 'company:' + digits : 'company:' + raw;
        }
        if (kind === 'authority') {
            return 'authority:' + String(title || raw).toLowerCase();
        }
        if (kind === 'tender') {
            return 'tender:' + raw;
        }
        return '';
    }

    function graphButton(kind, id, title) {
        var focus = graphFocusFor(kind, id, title);
        if (!focus) return '';
        return '<button type="button" class="tsd-graph" data-graph-focus="' +
            esc(focus) + '">🕸 Άνοιγμα στον γράφο</button>';
    }

    function attachGraphButton(panel, kind, id, title) {
        var button = panel.querySelector('.tsd-graph');
        if (!button) return;
        button.addEventListener('click', function () {
            var focus = button.getAttribute('data-graph-focus');
            window.location.href = '/graph-workspace?focus=' + encodeURIComponent(focus) + '&mode=explore';
        });
    }

    window.tsOpenEntityDrawer = function (kind, id, title) {
    try {
        sessionStorage.setItem('ts_last_entity', JSON.stringify({
            type: kind === 'company' ? 'company'
                : (kind === 'tender' ? 'tender' : String(kind || '')),
            id: String(id || ''),
            name: String(title || '').slice(0, 160),
            vat: kind === 'company' ? String(id || '') : null,
        }));
    } catch (e) { /* ignore */ }
        if (!kind || !id) return;
        var style = document.getElementById('tsd-style');
        if (!style) {
            style = el('style', '', STYLES);
            style.id = 'tsd-style';
            document.head.appendChild(style);
        }
        var ov = el('div', 'tsd-ov');
        var panel = el('div', 'tsd-panel');
        panel.innerHTML = '<div class="tsd-head"><button class="tsd-x">✕</button>'
            + '<div class="tsd-title">🔍 Live Object</div>'
            + '<div class="tsd-sub">' + esc(title || (kind + ':' + id)) + ' · build r2</div></div>'
            + '<div class="tsd-load">⏳ Φόρτωση…</div>';
        ov.appendChild(panel);
        document.body.appendChild(ov);
        function close() { ov.remove(); document.removeEventListener('keydown', onKey); }
        function onKey(e) { if (e.key === 'Escape') close(); }
        ov.addEventListener('click', function (e) { if (e.target === ov) close(); });
        panel.querySelector('.tsd-x').addEventListener('click', close);
        attachGraphButton(panel, kind, id, title);
        document.addEventListener('keydown', onKey);
        window.__TSD_BUILD = '2026-10-17-r2';  // ορατό στο header — debugging!

        var tok = localStorage.getItem('ts_token') || '';
        fetch('/api/drawer?kind=' + encodeURIComponent(kind) + '&id=' + encodeURIComponent(id)
              + '&_=' + Date.now(),  // cache-buster: ΠΟΤΕ stale API response!
              { headers: { 'Authorization': 'Bearer ' + tok } })
            .then(function (r) { if (!r.ok) throw new Error('HTTP ' + r.status); return r.json(); })
            .then(function (d) {
                var body = '';
                function secIf(html, title) { if (html) body += section(title, html); }
                body += section('📦 LIVE OBJECT — τι ισχύει τώρα', renderObj(d.object));
                secIf(renderTenderFacts(d.tender_facts), '📋 ΣΤΟΙΧΕΙΑ ΔΙΑΓΩΝΙΣΜΟΥ — ακρίβεια & κενά');
                if (d.kind === 'company') {
                    body += section('📈 ΓΡΑΦΟΣ ΑΓΟΡΑΣ — κεντρικότητα & ροή', renderMarketGraph(d.market_graph));
                    secIf(renderPublicExposure(d.public_exposure), '📊 PUBLIC EXPOSURE — δημόσιο συμβατικό αποτύπωμα');
                }
                secIf(renderFinancials(d.financials), '📊 ΟΙΚΟΝΟΜΙΚΑ — ΓΕΜΗ / FINANCIALFILINGS');
                secIf(renderLinkHypotheses(d.link_hypotheses), '🔗 LINK HYPOTHESES — σχέσεις προς έλεγχο');
                secIf(renderFindings(d.findings), '🚩 FINDINGS — ευρήματα για την εταιρεία');
                secIf(renderStock(d.stock), '📈 ΜΕΤΟΧΗ (ΧΑΑ) — daily close & απόκλιση');
                secIf(renderSim(d.sim), '🎲 ΑΝΑΜΕΝΟΜΕΝΟ PIPELINE — αν διεκδικήσει, τι θα πάρει');
                secIf(renderRisk(d.risk, d.risk_prob), '⚖️ RISK DIRECTION — πού πάει η εταιρεία');
                secIf(renderScenarios(d.scenarios), '🔮 ΣΕΝΑΡΙΑ — «τι θα γίνει αν»');
                secIf(renderGleif(d.gleif), '🌍 ΝΟΜΙΚΗ ΤΑΥΤΟΤΗΤΑ & ΟΜΙΛΟΣ (GLEIF)');
                secIf(renderExit(d.exit_readiness), '🎯 EXIT READINESS — πόσο έτοιμη για exit (0-100)');
                secIf(renderComparables(d.comparables), '📊 COMPARABLES — ομοειδείς & benchmarks');
                secIf(renderOsint(d.osint), '🌑 DUE DILIGENCE — dark & telegram (εταιρεία + πρόσωπα)');
                secIf(renderDarkIntel(d.dark_intel), '🕵️ INTEL WATCH — σχετικά signals με πηγές');
                secIf(renderWhy(d.why), '❓ WHY — γιατί το πιστεύουμε');
                secIf(renderIntelAI(d.intel_ai, id), '🧠 INTELLIGENCE — AI assessments');
                secIf(renderChainGraph(d.chain_graph), '🕸 ΑΛΥΣΙΔΑ ΓΡΑΦΟΥ — tender → πληρωμές');
                secIf(renderTenderCompanies(d.tender_companies), '🏢 ΑΝΑΔΟΧΟΙ — ΔΣ, οικονομικά & ίχνη');
                secIf(renderMarket(d.market), '🏆 ΑΓΟΡΑ — ποιοι παίζουν & με τι');
                if (d.kind !== 'company') {
                    secIf(renderLife(d.life), '📋 ΖΩΗ ΜΕΤΑ — σύμβαση, ανάδοχος, πληρωμές');
                }
                setTimeout(loadSimHistory, 50);
                if (d.stock && d.market_graph && d.market_graph.vat) {
                    setTimeout(function () {
                        window.tsdExplainMove(d.market_graph.vat);
                    }, 250);
                }
                secIf(renderTimeline(d.timeline), '🕐 TIMELINE — τι άλλαξε και πότε');
                if (d.kind !== 'company') {
                    secIf(renderDecisions(d.decisions), '🧠 DECISIONS — τι αποφασίσαμε');
                }
                panel.innerHTML = '<div class="tsd-head"><button class="tsd-x">✕</button>'
                    + '<div class="tsd-title">🔍 Live Object</div>'
                    + '<div class="tsd-sub">' + esc(title || (kind + ':' + id)) + ' · build r2</div>'
                    + '</div>' + body;
                panel.querySelector('.tsd-x').addEventListener('click', close);
                if (kind === 'tender') {
                    setTimeout(function () {
                        maybeAutoRunIntel(d.intel_ai, id);
                    }, 80);
                }
            })
            .catch(function (e) {
                panel.innerHTML = '<div class="tsd-head"><button class="tsd-x">✕</button>'
                    + '<div class="tsd-title">🔍 Live Object</div></div>'
                    + '<div class="tsd-load">⚠️ ' + esc(e.message || 'Σφάλμα') + '</div>';
                panel.querySelector('.tsd-x').addEventListener('click', close);
            });
    };
})();
