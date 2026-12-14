/* Margin Sentinel — τιμολόγια αγοράς: upload → πίνακας → Ο ΑΝΘΡΩΠΟΣ επιβεβαιώνει! */
(function () {
    'use strict';

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function tok() { return localStorage.getItem('ts_token') || ''; }

    function fmt(v) {
        if (v == null || v === '') return '—';
        return Number(v).toLocaleString('el-GR', { maximumFractionDigits: 2 }) + '€';
    }

    window.mgUpload = async function () {
        var input = document.getElementById('mg-files');
        var out = document.getElementById('mg-out');
        if (!input || !input.files.length) { alert('Διάλεξε πρώτα PDF τιμολόγια.'); return; }
        var catEl = document.getElementById('mg-category');
        var fd = new FormData();
        fd.append('category', catEl ? catEl.value : 'purchase');
        for (var i = 0; i < input.files.length; i++) fd.append('files', input.files[i]);
        out.innerHTML = '<div class="text-sm text-slate-500 py-3">⏳ Διαβάζω τα τιμολόγια (OCR + AI)… κρατάει λίγα δευτερόλεπτα.</div>';
        try {
            var r = await fetch('/api/margin/extract', {
                method: 'POST',
                headers: { 'Authorization': 'Bearer ' + tok() },
                body: fd
            });
            var d = await r.json();
            if (!r.ok) throw new Error(d.detail || 'Σφάλμα εξαγωγής');
            renderDocs(d.documents || []);
        } catch (e) {
            out.innerHTML = '<div class="text-rose-600 text-sm py-2">⚠️ ' + esc(e.message) + '</div>';
        }
    };

    function renderDocs(docs) {
        var out = document.getElementById('mg-out');
        out.innerHTML = '';
        if (!docs.length) { out.innerHTML = '<div class="text-sm text-slate-500">Δεν βρέθηκαν αρχεία.</div>'; return; }
        docs.forEach(function (doc) {
            if (doc.error) {
                out.innerHTML += '<div class="bg-amber-50 border border-amber-200 text-amber-800 text-sm rounded-lg p-3 mt-2">⚠️ <b>'
                    + esc(doc.filename) + '</b>: ' + esc(doc.error) + '</div>';
                return;
            }
            var ex = doc.extraction || {};
            var h = '<div class="border border-slate-200 rounded-xl p-4 mt-3">'
                + '<div class="flex items-center justify-between flex-wrap gap-2">'
                + '<div><b>🧾 ' + esc(doc.filename) + '</b>'
                + '<div class="text-xs text-slate-500">' + esc(ex.supplier || '—')
                + (ex.supplier_afm ? ' · ΑΦΜ ' + esc(ex.supplier_afm) : '')
                + (ex.invoice_number ? ' · ' + esc(ex.invoice_number) : '')
                + (ex.invoice_date ? ' · ' + esc(ex.invoice_date) : '') + '</div></div>'
                + '<div class="text-xs px-2 py-1 rounded bg-amber-50 text-amber-700 font-bold">Προς έλεγχο</div></div>'
                + '<table class="w-full text-sm mt-3" id="mg-tb-' + doc.id + '"><thead><tr class="text-left text-xs text-slate-400">'
                + '<th class="py-1">Υλικό</th><th>Ποσότητα</th><th>Μονάδα</th><th>Τιμή €</th><th>Σύνολο €</th></tr></thead><tbody>';
            (ex.items || []).forEach(function (it, i) {
                h += '<tr class="border-t border-slate-100">'
                    + '<td class="py-1"><input data-f="description" value="' + esc(it.description || '') + '" style="width:95%;border:1px solid #e2e8f0;border-radius:6px;padding:4px 7px;font-size:12px"></td>'
                    + '<td><input data-f="quantity" type="number" step="any" value="' + (it.quantity == null ? '' : it.quantity) + '" style="width:70px;border:1px solid #e2e8f0;border-radius:6px;padding:4px;font-size:12px"></td>'
                    + '<td><input data-f="unit" value="' + esc(it.unit || '') + '" style="width:52px;border:1px solid #e2e8f0;border-radius:6px;padding:4px;font-size:12px"></td>'
                    + '<td><input data-f="unit_price_eur" type="number" step="any" value="' + (it.unit_price_eur == null ? '' : it.unit_price_eur) + '" style="width:78px;border:1px solid #e2e8f0;border-radius:6px;padding:4px;font-size:12px"></td>'
                    + '<td><input data-f="total_eur" type="number" step="any" value="' + (it.total_eur == null ? '' : it.total_eur) + '" style="width:88px;border:1px solid #e2e8f0;border-radius:6px;padding:4px;font-size:12px"></td>'
                    + '</tr>';
            });
            h += '</tbody></table>'
                + '<div class="flex items-center gap-3 mt-3 flex-wrap">'
                + '<select data-mg-project="' + doc.id + '" class="text-sm border border-slate-200 rounded-lg px-2 py-1.5">'
                + '<option value="">— έργο (προαιρετικό;) —</option></select>'
                + '<button onclick="mgConfirm(\'' + doc.id + '\', this)" class="bg-emerald-600 hover:bg-emerald-700 text-white text-sm font-bold px-4 py-2 rounded-lg">✓ Επιβεβαίωση (τα διόρθωσα/σωστά είναι)</button>'
                + '<span class="text-xs text-slate-500">Ο έλεγχος είναι ΔΙΚΟΣ σου — μόνο τότε τα κόστη πάνε στο BI.</span>'
                + '<button onclick="mgCancel(\'' + doc.id + '\', this)" class="text-xs text-slate-400 hover:text-rose-600">Απόρριψη</button>'
                + '</div></div>';
            out.innerHTML += h;
        });
        mgFillProjectSelects();
    }

    async function mgFillProjectSelects() {
        try {
            var r = await fetch('/api/margin/projects', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var names = (d.items || []).map(function (x) { return x.name; });
            if (!names.length) return;
            document.querySelectorAll('[data-mg-project]').forEach(function (sel) {
                names.forEach(function (n) {
                    var o = document.createElement('option');
                    o.value = n;
                    o.textContent = n;
                    sel.appendChild(o);
                });
            });
        } catch (e) { /* ok */ }
    }

    window.mgConfirm = async function (id, btn) {
        var tb = document.getElementById('mg-tb-' + id);
        if (!tb) return;
        var rows = tb.querySelectorAll('tbody tr');
        var items = [];
        rows.forEach(function (tr) {
            function val(f) {
                var el = tr.querySelector('[data-f="' + f + '"]');
                return el ? el.value : '';
            }
            var desc = val('description').trim();
            if (!desc) return;
            items.push({
                description: desc,
                quantity: val('quantity') === '' ? null : parseFloat(val('quantity')),
                unit: val('unit') || null,
                unit_price_eur: val('unit_price_eur') === '' ? null : parseFloat(val('unit_price_eur')),
                total_eur: val('total_eur') === '' ? null : parseFloat(val('total_eur'))
            });
        });
        btn.disabled = true;
        btn.textContent = 'Αποθήκευση…';
        try {
            var sel = document.querySelector('[data-mg-project="' + id + '"]');
            var project = sel && sel.value ? sel.value : null;
            var r = await fetch('/api/margin/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok() },
                body: JSON.stringify({ id: id, items: items, project: project })
            });
            var d = await r.json();
            if (!r.ok) throw new Error(d.detail || 'Σφάλμα');
            btn.textContent = '✓ Αποθηκεύτηκε (' + fmt(d.total_eur) + ')';
            btn.className = 'bg-slate-100 text-slate-500 text-sm font-bold px-4 py-2 rounded-lg';
            if (window.mgLoadList) window.mgLoadList();
            var sm = document.getElementById('cb-margin');
            if (sm) window.mgLoadSummary();
        } catch (e) {
            btn.disabled = false;
            btn.textContent = '✓ Επιβεβαίωση';
            alert(e.message);
        }
    };

    window.mgCancel = async function (id, btn) {
        if (!confirm('Απόρριψη αυτού του τιμολογίου;')) return;
        btn.textContent = '…';
        try {
            var r = await fetch('/api/margin/invoices/' + encodeURIComponent(id), {
                method: 'DELETE',
                headers: { 'Authorization': 'Bearer ' + tok() }
            });
            if (!r.ok && r.status !== 204) throw new Error('Δεν διαγράφηκε.');
            var card = btn.closest('div.border');
            if (card) card.remove();
            if (window.mgLoadList) window.mgLoadList();
            if (window.mgLoadSummary) window.mgLoadSummary();
        } catch (e) { alert(e.message); }
    };

    window.mgLoadList = async function () {
        var box = document.getElementById('mg-list');
        if (!box) return;
        try {
            var r = await fetch('/api/margin/invoices', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var items = d.items || [];
            if (!items.length) { box.innerHTML = '<div class="text-sm text-slate-400">Κανένα τιμολόγιο ακόμα.</div>'; return; }
            var h = '<table class="w-full text-sm"><thead><tr class="text-left text-xs text-slate-400">'
                + '<th class="py-1">Αρχείο</th><th>Προμηθευτής</th><th>Ημ/νία</th><th class="text-right">Γραμμές</th><th class="text-right">Σύνολο</th><th>Κατάσταση</th></tr></thead><tbody>';
            items.forEach(function (it) {
                h += '<tr class="border-t border-slate-100">'
                    + '<td class="py-1.5 text-xs">' + esc(it.filename) + '</td>'
                    + '<td class="text-xs">' + esc(it.supplier || '—') + '</td>'
                    + '<td class="text-xs">' + esc(it.invoice_date || '—') + '</td>'
                    + '<td class="text-right text-xs">' + (it.lines || 0) + '</td>'
                    + '<td class="text-right text-xs font-semibold">' + fmt(it.total_eur) + '</td>'
                    + '<td>' + (it.status === 'confirmed'
                        ? '<span class="text-[11px] px-2 py-0.5 rounded bg-emerald-50 text-emerald-700 font-bold">Επιβεβαιωμένο</span>'
                        : '<span class="text-[11px] px-2 py-0.5 rounded bg-amber-50 text-amber-700 font-bold">Προς έλεγχο</span>') + '</td>'
                    + '</tr>';
            });
            h += '</tbody></table>';
            box.innerHTML = h;
        } catch (e) {
            box.innerHTML = '<div class="text-xs text-slate-400">—</div>';
        }
    };

    window.mgLoadSummary = async function () {
        var box = document.getElementById('cb-margin');
        if (!box) return;
        try {
            var r = await fetch('/api/margin/summary', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var s = await r.json();
            if (!s.lines) {
                box.innerHTML = '<div class="text-sm text-slate-500">Δεν έχεις ανεβάσει ακόμα τιμολόγια αγοράς. '
                    + '<a class="text-indigo-600 underline" href="/knowledge#margin">Ανέβασέ τα στο Knowledge →</a></div>';
                return;
            }
            var h = '<div class="grid md:grid-cols-3 gap-3">'
                + '<div class="bg-slate-50 rounded-lg p-3"><div class="text-xs text-slate-400">Συνολικό κόστος υλικών</div>'
                + '<div class="text-2xl font-bold text-slate-900">' + fmt(s.total_eur) + '</div></div>'
                + '<div class="bg-slate-50 rounded-lg p-3"><div class="text-xs text-slate-400">Γραμμές</div>'
                + '<div class="text-2xl font-bold text-slate-900">' + s.lines + '</div></div>'
                + '<div class="bg-slate-50 rounded-lg p-3"><div class="text-xs text-slate-400">Σε εκκρεμότητα</div>'
                + '<div class="text-2xl font-bold text-amber-600">' + (s.pending_invoices || 0) + '</div></div>'
                + '</div>';
            if ((s.by_category || []).length) {
                var CATS = { purchase: '🛒 Αγορές', payroll: '👥 Μισθοδοσία', expense: '🧾 Έξοδα' };
                h += '<div class="mt-3"><div class="text-xs font-bold text-slate-500 uppercase mb-1">Ανά κατηγορία</div>';
                s.by_category.forEach(function (c) {
                    h += '<div class="flex justify-between text-sm py-1 border-b border-slate-50"><span>'
                        + (CATS[c.category] || c.category) + ' <span class="text-xs text-slate-400">(' + c.lines + ')</span></span>'
                        + '<b>' + fmt(c.total_eur) + '</b></div>';
                });
                h += '</div>';
            }
            if ((s.by_supplier || []).length) {
                h += '<div class="mt-3"><div class="text-xs font-bold text-slate-500 uppercase mb-1">Ανά προμηθευτή</div>';
                s.by_supplier.forEach(function (x) {
                    h += '<div class="flex justify-between text-sm py-1 border-b border-slate-50"><span>' + esc(x.name)
                        + '</span><b>' + fmt(x.total_eur) + '</b></div>';
                });
                h += '</div>';
            }
            if ((s.top_items || []).length) {
                h += '<div class="mt-3"><div class="text-xs font-bold text-slate-500 uppercase mb-1">Top υλικά</div>';
                s.top_items.forEach(function (x) {
                    h += '<div class="flex justify-between text-sm py-1 border-b border-slate-50"><span>' + esc(x.description)
                        + '</span><b>' + fmt(x.total_eur) + '</b></div>';
                });
                h += '</div>';
            }
            h += '<div id="mg-price-watch" class="mt-3"></div>';
            h += '<div id="mg-projects" class="mt-4"></div>';
            h += '<div id="mg-timesheet" class="mt-4"></div>';
            h += '<div id="mg-changes" class="mt-4"></div>';
            box.innerHTML = h;
            if (window.mgLoadPriceWatch) window.mgLoadPriceWatch();
            if (window.mgLoadProjects) window.mgLoadProjects();
            if (window.mgLoadTimesheet) window.mgLoadTimesheet();
            if (window.mgLoadChanges) window.mgLoadChanges();
        } catch (e) { box.innerHTML = '<div class="text-xs text-slate-400">—</div>'; }
    };

    window.mgLoadPriceWatch = async function () {
        var box = document.getElementById('mg-price-watch');
        if (!box) return;
        try {
            var r = await fetch('/api/margin/price-watch', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var h = '<div class="text-xs font-bold text-slate-500 uppercase mb-1">📈 Μεταβολές τιμών υλικών</div>';
            if ((d.alerts || []).length) {
                d.alerts.forEach(function (a) {
                    var up = (a.change_pct || 0) > 0;
                    h += '<div class="text-sm py-1.5 border-b border-slate-50 flex justify-between items-center">'
                        + '<span>' + esc(a.item) + '</span>'
                        + '<span class="font-bold ' + (up ? 'text-rose-600' : 'text-emerald-600') + '">'
                        + (up ? '▲ +' : '▼ ') + (a.change_pct || 0) + '%'
                        + ' <span class="text-xs text-slate-400 font-normal">(' + fmt(a.from_eur) + ' → ' + fmt(a.to_eur) + ')</span></span></div>';
                });
            } else if ((d.items || []).length) {
                h += '<div class="text-xs text-slate-400 mb-1">Παρακολουθούνται ' + d.tracked_items + ' υλικά — καμία μεγάλη μεταβολή.</div>';
                (d.items || []).slice(0, 5).forEach(function (x) {
                    if (x.change_pct == null) return;
                    var up = x.change_pct > 0;
                    h += '<div class="text-sm py-1 border-b border-slate-50 flex justify-between"><span>' + esc(x.item)
                        + '</span><span class="' + (up ? 'text-rose-600' : 'text-emerald-600') + '">'
                        + (up ? '+' : '') + x.change_pct + '%</span></div>';
                });
            } else {
                h += '<div class="text-xs text-slate-400">Ανέβασε 2+ τιμολόγια με το ίδιο υλικό για να βλέπεις τις μεταβολές τιμών.</div>';
            }
            box.innerHTML = h;
        } catch (e) { box.innerHTML = ''; }
    };

    window.mgLoadProjects = async function () {
        var box = document.getElementById('mg-projects');
        if (!box) return;
        try {
            var r = await fetch('/api/margin/projects', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var h = '<div class="text-xs font-bold text-slate-500 uppercase mb-1">🏗️ Έργα — προϋπολογισμός vs πραγματικό</div>';
            if (!(d.items || []).length) {
                h += '<div class="text-xs text-slate-400">Κανένα έργο ακόμα. <a href="#" onclick="mgAddProject();return false" class="text-indigo-600 underline">+ Χειροκίνητα</a>'
                    + ' ή <a href="#" onclick="mgAddProjectFromTender();return false" class="text-indigo-600 underline">+ Από κερδισμένο διαγωνισμό</a> (budget από τη σύμβαση — bid-to-delivery!).</div>';
            } else {
                (d.items || []).forEach(function (x) {
                    var pct = (x.budget_eur && x.budget_eur > 0)
                        ? Math.round((x.spent_eur || 0) / x.budget_eur * 100) : null;
                    var over = pct != null && pct > 100;
                    h += '<div class="py-1.5 border-b border-slate-50">'
                        + '<div class="flex justify-between text-sm"><b>' + esc(x.name) + '</b>'
                        + '<span>' + fmt(x.spent_eur) + (x.budget_eur ? ' / ' + fmt(x.budget_eur) : '') + '</span></div>'
                        + '<div class="flex justify-between text-xs text-slate-400">'
                        + '<span>⏱ ' + (x.hours_pct || 0) + '% χρόνου'
                        + (x.changes_count ? ' · 🚩 ' + x.changes_count + ' εκτός σύμβασης (' + fmt(x.changes_eur) + ')' : '')
                        + '</span>'
                        + (pct != null ? '<span class="font-bold ' + (over ? 'text-rose-600' : 'text-emerald-600') + '">' + pct + '% του budget</span>' : '')
                        + '</div></div>';
                });
                h += '<button onclick="mgAddProject()" class="text-xs text-indigo-600 underline mt-1">+ Νέο έργο</button>'
                    + ' <button onclick="mgAddProjectFromTender()" class="text-xs text-indigo-600 underline mt-1 ml-2">+ Από κερδισμένο διαγωνισμό (bid-to-delivery!)</button>';
            }
            box.innerHTML = h;
        } catch (e) { box.innerHTML = ''; }
    };

    window.mgAddProjectFromTender = async function () {
        try {
            var r = await fetch('/api/margin/tender-options', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var opts = d.items || [];
            if (!opts.length) { alert('Δεν βρέθηκαν διαγωνισμοί — πρόσθεσε το έργο χειροκίνητα.'); return; }
            var msg = 'Διάλεξε διαγωνισμό (νούμερο):\n';
            opts.forEach(function (o, i) {
                msg += '\n' + (i + 1) + ') ' + o.title + (o.value_eur ? ' — ' + fmt(o.value_eur) : '');
            });
            var pick = prompt(msg, '1');
            var idx = parseInt(pick || '0', 10) - 1;
            if (isNaN(idx) || idx < 0 || idx >= opts.length) return;
            var sel = opts[idx];
            var r2 = await fetch('/api/margin/projects', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok() },
                body: JSON.stringify({ name: sel.title, budget_eur: sel.value_eur || null,
                                       tender_id: sel.tender_id })
            });
            if (!r2.ok) throw new Error((await r2.json()).detail || 'Σφάλμα');
            window.mgLoadProjects();
        } catch (e) { alert(e.message); }
    };

    window.mgAddProject = async function () {
        var name = prompt('Όνομα έργου (π.χ. «ΟΠΣ Υπουργείου»):');
        if (!name) return;
        var budget = prompt('Προϋπολογισμός € (από τη σύμβαση — κενό αν δεν ξέρεις):', '');
        try {
            var r = await fetch('/api/margin/projects', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok() },
                body: JSON.stringify({ name: name, budget_eur: budget === '' ? null : parseFloat(budget) })
            });
            if (!r.ok) throw new Error((await r.json()).detail || 'Σφάλμα');
            window.mgLoadProjects();
        } catch (e) { alert(e.message); }
    };

    window.mgLoadTimesheet = async function () {
        var box = document.getElementById('mg-timesheet');
        if (!box) return;
        try {
            var r1 = await fetch('/api/margin/timesheet', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var ts = await r1.json();
            var r2 = await fetch('/api/margin/projects', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var pr = await r2.json();
            var projects = (pr.items || []).map(function (x) { return x.name; });
            if (!projects.length) {
                box.innerHTML = '<div class="text-xs font-bold text-slate-500 uppercase mb-1">⏱️ Οι ώρες μου</div>'
                    + '<div class="text-xs text-slate-400">Πρόσθεσε πρώτα ένα έργο για να δηλώνεις τις ώρες σου.</div>';
                return;
            }
            var h = '<div class="text-xs font-bold text-slate-500 uppercase mb-1">⏱️ Οι ώρες μου — εβδομάδα ' + ts.week + '</div>'
                + '<div class="text-xs text-slate-400 mb-2">Σε ποσοστά (όχι ώρες!) — 20 δευτερόλεπτα, 1 φορά την εβδομάδα.</div>';
            var entries = ts.entries || [];
            var rows = Math.max(3, entries.length);
            for (var i = 0; i < rows; i++) {
                var e = entries[i] || {};
                h += '<div class="flex items-center gap-2 mb-1">'
                    + '<select data-ts-proj class="text-sm border border-slate-200 rounded-lg px-2 py-1 flex-1">'
                    + '<option value="">— έργο —</option>';
                projects.forEach(function (pname) {
                    h += '<option ' + (e.project === pname ? 'selected' : '') + '>' + esc(pname) + '</option>';
                });
                h += '</select>'
                    + '<input data-ts-pct type="number" min="0" max="100" value="' + (e.pct || '') + '" style="width:70px;border:1px solid #e2e8f0;border-radius:8px;padding:4px 8px;font-size:13px">'
                    + '<span class="text-xs text-slate-400">%</span></div>';
            }
            h += '<button onclick="mgSaveTimesheet()" class="bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-bold px-3 py-1.5 rounded-lg mt-1">Αποθήκευση εβδομάδας</button>'
                + ' <span class="text-xs text-slate-400">άθροισμα: <b>' + (ts.total_pct || 0) + '%</b></span>';
            box.innerHTML = h;
        } catch (e) { box.innerHTML = ''; }
    };

    window.mgSaveTimesheet = async function () {
        var box = document.getElementById('mg-timesheet');
        var sels = box.querySelectorAll('[data-ts-proj]');
        var pcts = box.querySelectorAll('[data-ts-pct]');
        var entries = [];
        for (var i = 0; i < sels.length; i++) {
            var p = sels[i].value;
            var v = parseFloat(pcts[i].value || '0');
            if (p && v > 0) entries.push({ project: p, pct: v });
        }
        if (!entries.length) { alert('Διάλεξε τουλάχιστον ένα έργο με ποσοστό.'); return; }
        try {
            var r = await fetch('/api/margin/timesheet', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok() },
                body: JSON.stringify({ entries: entries })
            });
            var d = await r.json();
            if (!r.ok) throw new Error(d.detail || 'Σφάλμα');
            window.mgLoadTimesheet();
            window.mgLoadProjects();
        } catch (e) { alert(e.message); }
    };

    window.mgLoadChanges = async function () {
        var box = document.getElementById('mg-changes');
        if (!box) return;
        try {
            var r = await fetch('/api/margin/changes', { headers: { 'Authorization': 'Bearer ' + tok() } });
            var d = await r.json();
            var h = '<div class="text-xs font-bold text-slate-500 uppercase mb-1">🚩 Εκτός σύμβασης (scope creep)</div>';
            if (!(d.items || []).length) {
                h += '<div class="text-xs text-slate-400">Ό,τι σου ζητούν οι πελάτες εκτός σύμβασης — σημείωσέ το εδώ πριν γίνει δωρεάν δουλειά!</div>';
            } else {
                (d.items || []).forEach(function (x) {
                    h += '<div class="py-1 border-b border-slate-50 text-sm flex justify-between">'
                        + '<span>' + (x.project ? '<b>' + esc(x.project) + '</b> — ' : '') + esc(x.description) + '</span>'
                        + '<span class="text-rose-600 font-bold">' + (x.estimated_eur ? fmt(x.estimated_eur) : '') + '</span></div>';
                });
                h += '<div class="text-xs text-slate-500 mt-1">Σύνολο: <b class="text-rose-600">' + fmt(d.total_eur) + '</b> σε ' + d.count + ' αιτήματα</div>';
            }
            h += '<button onclick="mgAddChange()" class="text-xs text-indigo-600 underline mt-1">+ Κατέγραψε αίτημα εκτός σύμβασης</button>';
            box.innerHTML = h;
        } catch (e) { box.innerHTML = ''; }
    };

    window.mgAddChange = async function () {
        var desc = prompt('Τι σου ζήτησε ο πελάτης (εκτός σύμβασης);');
        if (!desc) return;
        var proj = prompt('Έργο (προαιρετικό):', '');
        var eur = prompt('Εκτιμώμενη αξία € (προαιρετικό):', '');
        try {
            var r = await fetch('/api/margin/changes', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + tok() },
                body: JSON.stringify({ description: desc, project: proj || null,
                                       estimated_eur: eur === '' ? null : parseFloat(eur) })
            });
            if (!r.ok) throw new Error((await r.json()).detail || 'Σφάλμα');
            window.mgLoadChanges();
            window.mgLoadProjects();
        } catch (e) { alert(e.message); }
    };

    function scrollToMargin() {
        if (location.hash !== '#margin') return;
        setTimeout(function () {
            var el = document.getElementById('cb-margin-card');
            if (el && el.scrollIntoView) el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        }, 600);
    }

    document.addEventListener('DOMContentLoaded', function () {
        if (document.getElementById('mg-list')) window.mgLoadList();
        if (document.getElementById('cb-margin')) window.mgLoadSummary();
        scrollToMargin();
    });
    window.addEventListener('hashchange', scrollToMargin);
})();
