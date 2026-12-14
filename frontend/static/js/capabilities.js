/* TenderSense — Εταιρικές Ικανότητες (vanilla JS, χωρίς Alpine) */
(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function fmtEuro(v) {
        if (v == null || v === '') return '—';
        return new Intl.NumberFormat('el-GR', { style: 'currency', currency: 'EUR', maximumFractionDigits: 0 }).format(v);
    }
    function toNum(v) {
        const n = parseFloat(String(v == null ? '' : v).replace(',', '.'));
        return Number.isFinite(n) ? n : null;
    }
    function msg(text, kind) {
        const m = el('cap-msg');
        if (!m) return;
        m.textContent = text || '';
        m.className = 'text-sm ' + (kind === 'error' ? 'text-rose-600' : 'text-emerald-700');
    }

    // ── Row builders ─────────────────────────────────────────────────
    function serviceRow(s) {
        s = s || {};
        const div = document.createElement('div');
        div.className = 'cap-row space-y-2';
        div.innerHTML =
            '<div class="flex gap-2 items-center">'
            + '<input data-f="title" class="cap-input" placeholder="Τίτλος υπηρεσίας" value="' + esc(s.title) + '" />'
            + '<button data-act="to-catalog" class="text-xs whitespace-nowrap bg-violet-700 hover:bg-violet-800 text-white px-2 py-1.5 rounded-lg" title="Δημιουργία matchable entry στον κατάλογο">→ Κατάλογος</button>'
            + '<button data-act="del" class="text-rose-500 hover:text-rose-700 px-1" title="Διαγραφή">✕</button>'
            + '</div>'
            + '<textarea data-f="description" rows="2" class="cap-input" placeholder="Περιγραφή / τι περιλαμβάνει">' + esc(s.description) + '</textarea>'
            + '<div class="grid grid-cols-1 md:grid-cols-2 gap-2">'
            + '<input data-f="cpv_codes" class="cap-input" placeholder="CPV (κόμμα, π.χ. 72000000, 50312000)" value="' + esc((s.cpv_codes || []).join(', ')) + '" />'
            + '<input data-f="keywords" class="cap-input" placeholder="Λέξεις-κλειδιά (κόμμα)" value="' + esc((s.keywords || []).join(', ')) + '" />'
            + '</div>';
        return div;
    }

    function certRow(c) {
        c = c || {};
        const div = document.createElement('div');
        div.className = 'cap-row grid grid-cols-1 md:grid-cols-[1fr_1fr_140px_40px] gap-2 items-center';
        div.innerHTML =
            '<input data-f="name" class="cap-input" placeholder="Πιστοποιητικό (π.χ. ISO 27001)" value="' + esc(c.name) + '" />'
            + '<input data-f="issuer" class="cap-input" placeholder="Φορέας έκδοσης" value="' + esc(c.issuer) + '" />'
            + '<input data-f="expires" class="cap-input" placeholder="Λήξη (YYYY-MM)" value="' + esc(c.expires) + '" />'
            + '<button data-act="del" class="text-rose-500 hover:text-rose-700" title="Διαγραφή">✕</button>';
        return div;
    }

    function refRow(r) {
        r = r || {};
        const div = document.createElement('div');
        div.className = 'cap-row space-y-2';
        div.innerHTML =
            '<div class="flex gap-2 items-center">'
            + '<input data-f="title" class="cap-input" placeholder="Έργο (π.χ. Ψηφιοποίηση αρχείου ΥΠΕΣ)" value="' + esc(r.title) + '" />'
            + '<button data-act="del" class="text-rose-500 hover:text-rose-700 px-1" title="Διαγραφή">✕</button>'
            + '</div>'
            + '<div class="grid grid-cols-1 md:grid-cols-3 gap-2">'
            + '<input data-f="authority" class="cap-input" placeholder="Φορέας" value="' + esc(r.authority) + '" />'
            + '<input data-f="value_eur" type="number" class="cap-input" placeholder="Αξία €" value="' + (r.value_eur != null ? esc(r.value_eur) : '') + '" />'
            + '<input data-f="year" type="number" class="cap-input" placeholder="Έτος" value="' + (r.year != null ? esc(r.year) : '') + '" />'
            + '</div>'
            + '<textarea data-f="summary" rows="2" class="cap-input" placeholder="Σύνοψη / αντικείμενο">' + esc(r.summary) + '</textarea>';
        return div;
    }

    function partnerRow(p) {
        p = p || {};
        const div = document.createElement('div');
        div.className = 'cap-row grid grid-cols-1 md:grid-cols-[1fr_180px_1fr_40px] gap-2 items-center';
        div.innerHTML =
            '<input data-f="name" class="cap-input" placeholder="Εταίρος" value="' + esc(p.name) + '" />'
            + '<input data-f="vat" class="cap-input" placeholder="ΑΦΜ" value="' + esc(p.vat) + '" />'
            + '<input data-f="capabilities" class="cap-input" placeholder="Τι καλύπτει (CPV/ικανότητες)" value="' + esc(p.capabilities) + '" />'
            + '<button data-act="del" class="text-rose-500 hover:text-rose-700" title="Διαγραφή">✕</button>';
        return div;
    }

    // ── Collect / save ───────────────────────────────────────────────
    function readList(containerId, fields, splitFields, numFields) {
        const rows = [];
        el(containerId).querySelectorAll('.cap-row').forEach(function (row) {
            const obj = {};
            fields.forEach(function (f) {
                const input = row.querySelector('[data-f="' + f + '"]');
                const raw = input ? input.value.trim() : '';
                if ((splitFields || []).indexOf(f) >= 0) {
                    obj[f] = raw ? raw.split(',').map(function (x) { return x.trim(); }).filter(Boolean) : [];
                } else if ((numFields || []).indexOf(f) >= 0) {
                    obj[f] = raw === '' ? null : toNum(raw);
                } else {
                    obj[f] = raw;
                }
            });
            rows.push(obj);
        });
        return rows;
    }

    function buildPayload() {
        return {
            services: readList('svc-list', ['title', 'description', 'cpv_codes', 'keywords'], ['cpv_codes', 'keywords'], [])
                .filter(function (s) { return s.title; }),
            certifications: readList('cert-list', ['name', 'issuer', 'expires'], [], [])
                .filter(function (c) { return c.name; }),
            references: readList('ref-list', ['title', 'authority', 'value_eur', 'year', 'summary'], [], ['value_eur', 'year'])
                .filter(function (r) { return r.title; }),
            partners: readList('partner-list', ['name', 'vat', 'capabilities'], [], [])
                .filter(function (p) { return p.name; }),
        };
    }

    async function save(silent) {
        try {
            await tsApi('/api/capabilities', { method: 'PUT', body: JSON.stringify(buildPayload()) });
            if (!silent) msg('Αποθηκεύτηκε ✓');
            return true;
        } catch (e) {
            msg('Σφάλμα αποθήκευσης: ' + (e.message || ''), 'error');
            return false;
        }
    }

    // ── Load / render ────────────────────────────────────────────────
    function fill(containerId, items, builder) {
        const box = el(containerId);
        box.innerHTML = '';
        (items || []).forEach(function (it) { box.appendChild(builder(it)); });
    }

    function renderKnowledgeCerts(certs) {
        const box = el('kb-certs');
        if (!box) return;
        const seen = new Set();
        const chips = [];
        (certs || []).forEach(function (c) {
            const label = (c.key || '') + (c.value ? ': ' + c.value : '');
            if (!label || seen.has(label)) return;
            seen.add(label);
            chips.push('<span class="text-[11px] bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-full px-2 py-0.5 mr-1 mb-1 inline-block" title="' + esc(c.filename || '') + '">📄 ' + esc(label) + '</span>');
        });
        box.innerHTML = chips.length
            ? '<div class="text-xs font-semibold text-slate-700 mb-1">📜 Από τα έγγραφα (Knowledge)</div>' + chips.join('')
            : '';
    }

    function renderFolderCerts(certs) {
        const box = el('folder-certs');
        if (!box) return;
        const list = certs || [];
        box.innerHTML = list.length
            ? '<div class="text-xs font-semibold text-slate-700 mb-1">Από τον Εταιρικό Φάκελο</div>' +
              list.map(function (c) {
                  return '<span class="text-[11px] bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-full px-2 py-0.5 mr-1 mb-1 inline-block">' +
                      esc(c.name || 'πιστοποιητικό') +
                      (c.issuer ? ' ? ' + esc(c.issuer) : '') +
                      (c.valid_until ? ' ? ' + esc(c.valid_until) : '') + '</span>';
              }).join('')
            : '';
    }

    function renderCatalogItems(items) {
        const box = el('catalog-items');
        if (!box) return;
        if (!(items || []).length) { box.innerHTML = ''; return; }
        box.innerHTML = '<div class="text-xs font-semibold text-slate-700 mb-1">🧾 Από τον κατάλογο (' + items.length + ')</div>' +
            items.slice(0, 12).map(function (p) {
                return '<span class="text-[11px] bg-indigo-50 border border-indigo-200 text-indigo-800 rounded-full px-2 py-0.5 mr-1 mb-1 inline-block">' + esc(p.sku) + ' · ' + esc(p.name) + '</span>';
            }).join('') +
            (items.length > 12 ? '<div class="text-[11px] text-slate-500 mt-1">+ ' + (items.length - 12) + ' ακόμη…</div>' : '') +
            '<div class="text-[11px] text-slate-500 mt-1"><a class="text-indigo-600 underline" href="/matches">Άνοιξε τα matches →</a></div>';
    }

    async function load() {
        try {
            const data = await tsApi('/api/capabilities');
            fill('svc-list', data.services, serviceRow);
            fill('cert-list', data.certifications, certRow);
            fill('ref-list', data.references, refRow);
            fill('partner-list', data.partners, partnerRow);
            renderKnowledgeCerts(data.knowledge_certifications || []);
            renderFolderCerts(data.folder_certifications || []);
            renderCatalogItems(data.catalog_items || []);
            if (data.vat_number) {
                el('identity-afm').value = data.vat_number;
            }
            if (data.has_catalog) {
                const st = el('autocatalog-status');
                if (st) {
                    st.textContent = 'Έχεις ήδη ' + (data.catalog_items || []).length +
                        ' προϊόντα στον κατάλογο — μπορείς να προσθέσεις κι άλλα.';
                }
            }
        } catch (e) {
            msg('Σφάλμα φόρτωσης: ' + (e.message || ''), 'error');
        }
    }

    function renderFolder(data) {
        const box = el('folder-body');
        if (!box) return;
        const entity = data.entity || {};
        const counts = data.counts || {};
        if (!entity._id && !entity.id) {
            box.innerHTML = '<span class="text-amber-700">Ο φάκελος δεν έχει αρχικοποιηθεί. Πάτησε «Συγχρονισμός φακέλου».</span>';
            return;
        }
        const rows = [
            ['Έγγραφα', counts.documents || 0],
            ['Πιστοποιητικά', counts.certifications || 0],
            ['Έργα', counts.projects || 0],
            ['Στελέχη', counts.personnel || 0],
            ['Συνεργασίες', counts.partnerships || 0],
            ['Οικονομική επάρκεια', counts.financial_capabilities || 0],
            ['Τεχνικές ικανότητες', counts.technical_capabilities || 0],
        ];
        let html = '<div class="flex flex-wrap gap-1.5 mb-2">'
            + '<span class="text-[11px] bg-slate-100 text-slate-700 rounded-full px-2 py-0.5">' + esc(entity.legal_name || '—') + '</span>'
            + (entity.vat_number ? '<span class="text-[11px] bg-slate-100 text-slate-700 rounded-full px-2 py-0.5">ΑΦΜ ' + esc(entity.vat_number) + '</span>' : '')
            + (entity.gemi_number ? '<span class="text-[11px] bg-slate-100 text-slate-700 rounded-full px-2 py-0.5">ΓΕΜΗ ' + esc(entity.gemi_number) + '</span>' : '')
            + '</div><div class="grid grid-cols-2 md:grid-cols-4 gap-2">';
        rows.forEach(function (row) {
            html += '<div class="border border-slate-200 rounded-lg p-2">'
                + '<div class="text-[10px] text-slate-400 uppercase font-semibold">' + row[0] + '</div>'
                + '<div class="text-lg font-bold text-slate-900">' + row[1] + '</div></div>';
        });
        html += '</div><div class="mt-2 text-xs text-slate-500">Verification: <b>' + (data.verified_documents || 0) + '</b> verified · <b>' + (data.documents_needing_review || 0) + '</b> χρειάζονται έλεγχο.</div>';
        box.innerHTML = html;
    }

    async function loadFolder() {
        try {
            const data = await tsApi('/api/capabilities/folder');
            renderFolder(data || {});
        } catch (e) {
            const box = el('folder-body');
            if (box) box.innerHTML = '<span class="text-rose-600">Σφάλμα φόρτωσης φακέλου: ' + esc(e.message || '') + '</span>';
        }
    }

    async function syncFolder() {
        const btn = el('folder-sync');
        if (btn) btn.disabled = true;
        try {
            await tsApi('/api/capabilities/folder/sync', { method: 'POST' });
            await loadFolder();
            msg('Ο εταιρικός φάκελος συγχρονίστηκε ✓');
        } catch (e) {
            msg('Σφάλμα συγχρονισμού φακέλου: ' + (e.message || ''), 'error');
        } finally {
            if (btn) btn.disabled = false;
        }
    }

    // ── Partner suggestions (consortium v0) ──────────────────────────
    async function suggestPartners() {
        const wrap = el('suggest-wrap');
        wrap.classList.remove('hidden');
        el('suggest-list').innerHTML = '<p class="text-sm text-slate-400">Φόρτωση…</p>';
        try {
            const data = await tsApi('/api/capabilities/partner-suggestions');
            el('suggest-note').textContent = (data.cpv_prefixes && data.cpv_prefixes.length)
                ? ('Με βάση CPV: ' + data.cpv_prefixes.join(', '))
                : (data.note || '');
            const box = el('suggest-list');
            box.innerHTML = '';
            const items = data.items || [];
            if (!items.length) {
                box.innerHTML = '<p class="text-sm text-slate-400">Δεν βρέθηκαν προτάσεις.</p>';
                return;
            }
            items.forEach(function (it) {
                const div = document.createElement('div');
                div.className = 'border border-slate-200 rounded-lg p-3 flex items-start justify-between gap-3';
                div.innerHTML =
                    '<div><div class="font-semibold text-slate-900 text-sm">' + esc(it.name) + '</div>'
                    + '<div class="text-xs text-slate-500 mt-0.5">ΑΦΜ: ' + esc(it.vat || '—')
                    + ' · συμβάσεις: <b>' + (it.contract_count != null ? esc(it.contract_count) : '—') + '</b>'
                    + ' · αξία: ' + fmtEuro(it.total_cost_eur) + '</div>'
                    + '<div class="text-[11px] text-slate-400 mt-1 font-mono">' + esc((it.top_cpvs || []).join(', ')) + '</div></div>'
                    + '<button class="text-xs whitespace-nowrap bg-slate-900 hover:bg-slate-700 text-white px-2 py-1.5 rounded-lg">+ Εταίρος</button>';
                div.querySelector('button').addEventListener('click', function () {
                    el('partner-list').appendChild(partnerRow({
                        name: it.name,
                        vat: it.vat || '',
                        capabilities: (it.top_cpvs || []).join(', '),
                    }));
                    msg('Ο εταίρος προστέθηκε στη λίστα — πάτησε «Αποθήκευση προφίλ».');
                });
                box.appendChild(div);
            });
        } catch (e) {
            el('suggest-list').innerHTML = '<p class="text-sm text-rose-600">Σφάλμα: ' + esc(e.message || '') + '</p>';
        }
    }

    // ── Φ2.3 Qualification check ──────────────────────────────────────
    function qualRow(label, text, cls) {
        return '<div class="border rounded-lg p-2.5 text-sm ' + cls + '">'
            + '<div class="text-[11px] uppercase font-semibold">' + label + '</div>'
            + '<div class="mt-0.5">' + text + '</div></div>';
    }

    async function runQualification() {
        const sel = el('qual-tender');
        const box = el('qual-result');
        const tid = sel.value;
        if (!tid) { box.innerHTML = '<p class="text-sm text-rose-600">Διάλεξε διαγωνισμό.</p>'; return; }
        box.innerHTML = '<p class="text-sm text-slate-400">Έλεγχος…</p>';
        try {
            const d = await tsApi('/api/capabilities/qualification?tender_id=' + encodeURIComponent(tid));
            let html = '<div class="text-sm font-semibold '
                + ((d.missing || []).length ? 'text-amber-700' : 'text-emerald-700') + '">'
                + esc(d.summary || '') + '</div>';
            if (d.tender && d.tender.title) {
                html += '<div class="text-xs text-slate-500">' + esc(d.tender.title)
                    + (d.tender.authority ? ' · ' + esc(d.tender.authority) : '') + '</div>';
            }
            (d.matched || []).forEach(function (m) {
                html += qualRow('✔ Καλύπτεται', esc(m.requirement)
                    + ' <span class="text-xs text-slate-500">(' + esc(m.evidence || '') + ')</span>',
                    'border-emerald-200 bg-emerald-50');
            });
            (d.missing || []).forEach(function (m) {
                html += qualRow('✘ Λείπει', esc(m.requirement)
                    + ' <span class="text-xs text-slate-500">χρειάζεται: ' + esc(m.needed || '') + '</span>',
                    'border-rose-200 bg-rose-50');
            });
            (d.unknown || []).forEach(function (m) {
                html += qualRow('… Χρειάζεται επιβεβαίωση', esc(m.requirement)
                    + ' <span class="text-xs text-slate-500">' + esc(m.reason || '') + '</span>',
                    'border-slate-200 bg-slate-50');
            });
            (d.financial_notes || []).forEach(function (m) {
                html += qualRow('€ Οικονομική απαίτηση', esc(m.description || '')
                    + ' <span class="text-xs text-slate-500">' + esc(m.reason || '') + '</span>',
                    'border-amber-200 bg-amber-50');
            });
            box.innerHTML = html;
        } catch (e) {
            box.innerHTML = '<p class="text-sm text-rose-600">' + esc(e.message || 'Σφάλμα') + '</p>';
        }
    }

    async function populateQualTenders() {
        const sel = el('qual-tender');
        if (!sel) return;
        try {
            const data = await tsApi('/api/matches?limit=200');
            const seen = new Map();
            (data.items || []).forEach(function (m) {
                if (m.tender_id && !seen.has(m.tender_id)) {
                    seen.set(m.tender_id, (m.tender_title || 'Χωρίς τίτλο')
                        + (m.tender_authority_name ? ' · ' + m.tender_authority_name : ''));
                }
            });
            sel.innerHTML = '<option value="">— Επίλεξε διαγωνισμό —</option>'
                + Array.from(seen.entries()).slice(0, 120).map(function (entry) {
                    return '<option value="' + esc(entry[0]) + '">' + esc(entry[1]) + '</option>';
                }).join('');
        } catch (e) {
            sel.innerHTML = '<option value="">— Σφάλμα φόρτωσης —</option>';
        }
    }

    // ── Events ───────────────────────────────────────────────────────
    document.addEventListener('click', async function (ev) {
        const btn = ev.target.closest('[data-act]');
        if (!btn) return;
        const act = btn.getAttribute('data-act');
        const row = btn.closest('.cap-row');
        if (act === 'del') {
            if (row) row.remove();
            return;
        }
        if (act === 'to-catalog') {
            const rows = Array.prototype.slice.call(el('svc-list').querySelectorAll('.cap-row'));
            const titled = rows.filter(function (r) {
                const t = r.querySelector('[data-f="title"]');
                return t && t.value.trim();
            });
            const idx = titled.indexOf(row);
            if (idx < 0) { msg('Βάλε πρώτα τίτλο στην υπηρεσία.', 'error'); return; }
            btn.disabled = true;
            try {
                const ok = await save(true);
                if (!ok) return;
                const r = await tsApi('/api/capabilities/services/' + idx + '/to-catalog', { method: 'POST' });
                msg(r.already_exists
                    ? ('Υπάρχει ήδη στον κατάλογο: ' + r.sku)
                    : ('Μπήκε στον κατάλογο ως ' + r.sku + ' ✓ — θα περάσει από το επόμενο matching'));
            } catch (e) {
                msg('Σφάλμα: ' + (e.message || ''), 'error');
            } finally {
                btn.disabled = false;
            }
        }
    });

    // ── Ταυτότητα Εταιρείας (ΑΦΜ → Company Discovery) ──────────────────
    function renderCompanyCard(d) {
        const box = el('identity-body');
        if (!box) return;
        const f = d.facts || {};
        const g = d.gemi || {};
        const chips = [];
        if (d.afm) chips.push('ΑΦΜ ' + esc(d.afm));
        if (g.legal_type) chips.push(esc(g.legal_type));
        if (g.city || g.municipality) chips.push(esc(g.city || g.municipality));
        if (g.capital_eur) chips.push('Κεφάλαιο ' + esc(fmtEuro(g.capital_eur)));
        let html = chips.length
            ? '<div class="flex flex-wrap gap-1.5 mb-2">' + chips.map(function (c) { return '<span class="text-[11px] bg-slate-100 text-slate-700 rounded-full px-2 py-0.5">' + c + '</span>'; }).join('') + '</div>'
            : '';
        html += '<div class="font-semibold text-slate-900">' + esc(d.name || '—') + '</div>';
        if (f.sector) html += '<div class="text-xs text-slate-600 mt-1">Κλάδος: ' + esc(f.sector) + '</div>';
        if (f.size_note) html += '<div class="text-xs text-slate-600">Μέγεθος: ' + esc(f.size_note) + '</div>';
        if (f.revenue_note) html += '<div class="text-xs text-slate-600">Τζίρος: ' + esc(f.revenue_note) + '</div>';
        if ((f.certifications || []).length) html += '<div class="text-xs text-emerald-700 mt-1">📜 ' + f.certifications.map(esc).join(' · ') + '</div>';
        if ((f.public_projects || []).length) html += '<div class="text-xs text-slate-600 mt-1">🏗 ' + f.public_projects.slice(0, 3).map(esc).join(' · ') + '</div>';
        if (f.notes) html += '<div class="text-xs text-slate-500 mt-1">' + esc(f.notes) + '</div>';
        if ((d.sources || []).length) {
            html += '<div class="text-[11px] text-slate-400 mt-2">Πηγές: ' +
                d.sources.slice(0, 5).map(function (u, i) {
                    return '<a class="text-indigo-600 hover:underline mr-1" target="_blank" rel="noopener" href="' + esc(u) + '">[' + (i + 1) + ']</a>';
                }).join('') + '</div>';
        }
        html += '<div class="text-[11px] text-slate-400 mt-1">💡 Ό,τι βρήκαμε και ΔΕΝ το έχεις δηλώσει: πρόσθεσέ το στα Πιστοποιητικά / Έργα αναφοράς παρακάτω — έτσι ο έλεγχος προϋποθέσεων δεν σε κόβει άδικα.</div>';
        box.innerHTML = html;
    }

    async function loadCompanyCard() {
        const box = el('identity-body');
        if (!box) return;
        try {
            const d = await tsApi('/api/company/card');
            if (d && d.afm) {
                el('identity-afm').value = d.afm;
            }
            if (!d || !d.found) {
                box.innerHTML = '<span class="text-amber-700 font-medium">Δεν έχει γίνει ακόμη ανακάλυψη.</span> ' +
                    (d && d.afm
                        ? 'Το ΑΦΜ <b>' + esc(d.afm) + '</b> βρέθηκε από το onboarding — ξεκινάω αυτόματα την ανακάλυψη…'
                        : 'Γράψε το ΑΦΜ σου πάνω και πάτα «Ανακάλυψη».');
                if (d && d.afm && !window._capAutoDiscovered) {
                    window._capAutoDiscovered = true;
                    discoverCompany();
                }
                return;
            }
            renderCompanyCard(d);
        } catch (e) {
            box.innerHTML = '<span class="text-rose-600">Σφάλμα φόρτωσης καρτέλας.</span>';
        }
    }

    async function discoverCompany() {
        const box = el('identity-body');
        const afm = (el('identity-afm').value || '').replace(/\D/g, '');
        if (afm.length !== 9) {
            box.innerHTML = '<span class="text-rose-600">Γράψε 9-ψήφιο ΑΦΜ.</span>';
            return;
        }
        try { el('identity-discover').disabled = true; } catch (e) { /* noop */ }
        box.innerHTML = '🔍 Αναζήτηση σε ΓΕΜΗ + δημόσιες πηγές… (έως ~30 δευτ.)';
        try {
            const d = await tsApi('/api/company/discover', {
                method: 'POST',
                body: JSON.stringify({ afm: afm, force: true })
            });
            renderCompanyCard(d);
            msg('Η καρτέλα εταιρείας ενημερώθηκε.', 'ok');
        } catch (e) {
            box.innerHTML = '<span class="text-rose-600">Η ανακάλυψη απέτυχε: ' + esc(e.message || '') + '</span>';
        } finally {
            try { el('identity-discover').disabled = false; } catch (e) { /* noop */ }
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        el('cap-logout').addEventListener('click', function (e) {
            e.preventDefault();
            localStorage.removeItem('ts_token');
            localStorage.removeItem('ts_me_cache');
            localStorage.removeItem('ts_chat_session');
            window.location.href = '/';
        });
        el('svc-add').addEventListener('click', function () { el('svc-list').appendChild(serviceRow({})); });
        el('cert-add').addEventListener('click', function () {
            const input = el('cert-file');
            if (input) input.click();
        });
        const certFile = el('cert-file');
        if (certFile) certFile.addEventListener('change', async function () {
            const files = Array.from(certFile.files || []);
            if (!files.length) return;
            const formData = new FormData();
            files.forEach(function (file) { formData.append('files', file); });
            try {
                const res = await tsApi('/api/capabilities/folder/documents', {
                    method: 'POST', body: formData,
                });
                msg('Αρχειοθετήθηκαν ' + (res.count || 0) + ' πιστοποιητικά/έγγραφα.');
                certFile.value = '';
                await load();
                await loadFolder();
            } catch (e) {
                msg('Σφάλμα upload: ' + (e.message || ''), 'error');
            }
        });
        el('ref-add').addEventListener('click', function () { el('ref-list').appendChild(refRow({})); });
        el('partner-add').addEventListener('click', function () { el('partner-list').appendChild(partnerRow({})); });
        el('cap-save').addEventListener('click', function () { save(false); });
        el('cap-partners').addEventListener('click', suggestPartners);
        const qualRun = el('qual-run');
        if (qualRun) qualRun.addEventListener('click', runQualification);
        const idBtn = el('identity-discover');
        if (idBtn) idBtn.addEventListener('click', discoverCompany);
        const acBtn = el('autocatalog-btn');
        if (acBtn) acBtn.addEventListener('click', runAutocatalog);

        // 🤖 GEMI Autopilot — ΑΦΜ → έτοιμος κατάλογος (drafts → approve!)
        async function runAutocatalog() {
            const st = el('autocatalog-status');
            const box = el('autocatalog-preview');
            const btn = el('autocatalog-btn');
            st.textContent = '🤖 Διαβάζω ΚΑΔ + σκοπό από το ΓΕΜΗ και ψάχνω CPV… (10-30″)';
            btn.disabled = true;
            try {
                const d = await tsApi('/api/company/autocatalog', {
                    method: 'POST', body: JSON.stringify({}) });
                if (!d.available) {
                    st.textContent = '⚠️ ' + (d.reason || 'Δεν βρέθηκε.');
                    return;
                }
                st.textContent = '✓ ' + (d.company || '') + ' — ' + d.items.length
                    + ' προτάσεις! Ξετικάρισε ό,τι δεν θέλεις:';
                box.innerHTML = d.items.map(function (it, i) {
                    return '<label class="cap-row flex gap-2 items-start cursor-pointer">'
                        + '<input type="checkbox" data-i="' + i + '" checked class="mt-1 rounded">'
                        + '<div><div class="font-semibold text-sm">' + esc(it.name) + '</div>'
                        + '<div class="text-xs text-slate-500">' + esc(it.kind)
                        + (it.cpv_codes && it.cpv_codes.length ? ' · CPV: ' + esc(it.cpv_codes.join(', ')) : '')
                        + (it.keywords && it.keywords.length ? ' · ' + esc(it.keywords.slice(0, 4).join(', ')) : '')
                        + '</div>'
                        + (it.description ? '<div class="text-xs text-slate-400">' + esc(it.description) + '</div>' : '')
                        + '</div></label>';
                }).join('')
                + '<button id="autocatalog-save" class="text-sm bg-emerald-600 hover:bg-emerald-700 text-white px-3 py-1.5 rounded-lg font-semibold mt-2">✓ Αποθήκευσε τα επιλεγμένα</button>';
                el('autocatalog-save').addEventListener('click', async function () {
                    const items = [];
                    box.querySelectorAll('input[type=checkbox]').forEach(function (cb) {
                        if (cb.checked) items.push(d.items[Number(cb.getAttribute('data-i'))]);
                    });
                    if (!items.length) { alert('Διάλεξε τουλάχιστον ένα!'); return; }
                    const r = await tsApi('/api/company/autocatalog/save', {
                        method: 'POST', body: JSON.stringify({ items: items }) });
                    st.textContent = '✓ Αποθηκεύτηκαν ' + r.created
                        + ' στον κατάλογό σου! (πλήρως επεξεργάσιμα!)';
                    load();
                });
            } catch (e) {
                st.textContent = '⚠️ ' + (e.message || 'Σφάλμα');
            } finally {
                btn.disabled = false;
            }
        }

        const folderBtn = el('folder-sync');
        if (folderBtn) folderBtn.addEventListener('click', syncFolder);
        window.addEventListener('folder-updated', loadFolder);
        populateQualTenders();
        load();
        loadFolder();
        loadCompanyCard();
    });
})();
