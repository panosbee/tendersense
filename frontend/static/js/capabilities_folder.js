(function () {
    'use strict';

    const state = { data: null };

    function el(id) { return document.getElementById(id); }
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function money(value) {
        if (value == null || value === '') return '—';
        return new Intl.NumberFormat('el-GR', {
            style: 'currency', currency: 'EUR', maximumFractionDigits: 0,
        }).format(value);
    }
    function date(value) { return value ? String(value).slice(0, 10) : '—'; }
    function val(id) {
        const node = el(id);
        return node ? node.value.trim() : '';
    }
    function num(id) {
        const raw = val(id);
        if (raw === '') return null;
        const parsed = Number(raw.replace(',', '.'));
        return Number.isFinite(parsed) ? parsed : null;
    }
    function msg(text, error) {
        const box = el('folder-editor-msg');
        if (!box) return;
        box.textContent = text || '';
        box.className = 'mb-3 text-xs ' + (error ? 'text-rose-700' : 'text-emerald-700');
    }
    function payload(pairs) {
        const out = {};
        Object.keys(pairs).forEach(function (key) {
            if (pairs[key] !== '' && pairs[key] !== null && pairs[key] !== undefined) out[key] = pairs[key];
        });
        return out;
    }
    async function post(url, body) {
        return tsApi(url, { method: 'POST', body: JSON.stringify(body) });
    }
    function subjectRows(type) {
        const data = state.data || {};
        return {
            project: data.projects || [],
            personnel: data.personnel || [],
            certification: data.certifications || [],
            financial: data.financial_capabilities || [],
            technical: data.technical_capabilities || [],
        }[type] || [];
    }
    function subjectLabel(type, row) {
        if (type === 'project') return row.title || row._id;
        if (type === 'personnel') return row.full_name || row._id;
        if (type === 'certification') return row.name || row._id;
        if (type === 'financial') return 'Οικονομικά ' + (row.fiscal_year || '');
        if (type === 'technical') return row.title || row._id;
        return row._id;
    }
    function subjectOptions(type) {
        const rows = subjectRows(type);
        if (!rows.length) return '<option value="">— κανένα στοιχείο —</option>';
        return rows.map(function (row) {
            return '<option value="' + esc(row._id) + '">' + esc(subjectLabel(type, row)) + '</option>';
        }).join('');
    }
    function documentOptions() {
        const docs = (state.data || {}).documents || [];
        if (!docs.length) return '<option value="">— δεν υπάρχει έγγραφο —</option>';
        return docs.map(function (doc) {
            return '<option value="' + esc(doc._id) + '">' + esc(doc.filename || doc.title || doc._id) +
                ' · ' + esc(doc.document_type || '') + '</option>';
        }).join('');
    }
    function verifyControl(type, row) {
        if ((row.verification_status || 'declared') === 'verified') {
            return '<span class="text-[10px] text-emerald-700 font-semibold">VERIFIED</span>';
        }
        return '<button data-verify-type="' + esc(type) + '" data-verify-id="' + esc(row._id) +
            '" class="text-[10px] border border-emerald-300 text-emerald-700 rounded px-1.5 py-0.5">Έγκριση</button>';
    }

    function projectEvidenceCount(projectId) {
        return ((state.data || {}).project_evidence || []).filter(function (row) {
            return String(row.project_id) === String(projectId);
        }).length;
    }

    function renderList(rows, empty, mapper) {
        if (!rows.length) return '<div class="text-xs text-slate-400">' + empty + '</div>';
        return rows.map(mapper).join('');
    }

    function render() {
        const box = el('folder-editor');
        if (!box) return;
        const data = state.data || {};
        const entity = data.entity || {};
        const docs = data.documents || [];
        const projects = data.projects || [];
        const personnel = data.personnel || [];
        const certifications = data.certifications || [];
        const technical = data.technical_capabilities || [];
        const financials = data.financial_capabilities || [];
        const partnerships = data.partnerships || [];

        box.innerHTML =
            '<div id="folder-editor-msg" class="mb-3 text-xs"></div>' +
            '<div class="font-bold text-slate-900 mb-2">Νομική οντότητα</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-3 gap-2">' +
            '<input id="fe-legal-name" class="cap-input" placeholder="Επωνυμία" value="' + esc(entity.legal_name) + '">' +
            '<input id="fe-vat" class="cap-input" placeholder="ΑΦΜ" value="' + esc(entity.vat_number) + '">' +
            '<input id="fe-gemi" class="cap-input" placeholder="ΓΕΜΗ" value="' + esc(entity.gemi_number) + '">' +
            '</div><button id="fe-save-entity" type="button" class="mt-2 text-xs bg-slate-900 text-white px-3 py-1.5 rounded-lg">Αποθήκευση ταυτότητας</button>' +

            '<div class="mt-5 border border-slate-200 rounded-lg p-3">' +
            '<div class="font-bold text-slate-900">Αρχειακό upload εταιρικών εγγράφων</div>' +
            '<p class="text-[11px] text-slate-500 mt-1">PDF/DOCX/XLSX/XML· το αρχείο αρχειοθετείται στον φάκελο και ταξινομείται αυτόματα.</p>' +
            '<div class="flex flex-wrap gap-2 mt-2 items-center"><input id="fe-files" type="file" multiple accept=".pdf,.docx,.xlsx,.xml" class="text-xs">' +
            '<button id="fe-upload" type="button" class="text-xs bg-emerald-700 text-white px-3 py-1.5 rounded-lg">Ανέβασε αρχεία</button></div>' +
            '<div id="fe-upload-msg" class="text-xs text-slate-500 mt-1"></div>' +
            '<div class="mt-3 text-xs"><b>Έγγραφα φακέλου:</b> ' + docs.length + '</div>' +
            '<div class="mt-1 space-y-1">' + renderList(docs, 'Κανένα έγγραφο.', function (doc) {
                const pages = (doc.pages || []).map(function (page) {
                    return '<div class="border-t border-slate-100 py-1"><b>σελ. ' + esc(page.page_number) + '</b>' +
                        (page.used_ocr ? ' · OCR' : '') + '<div class="text-slate-500">' +
                        esc(String(page.text || '').slice(0, 700)) + '</div></div>';
                }).join('');
                return '<details class="text-[11px] border border-slate-200 rounded p-1.5">' +
                    '<summary class="cursor-pointer"><b>' + esc(doc.filename || doc.title) + '</b> · ' +
                    esc(doc.document_type || 'other') + ' · ' + esc(doc.status || 'uploaded') + '</summary>' +
                    (pages || '<div class="text-slate-400 mt-1">Δεν υπάρχει διαθέσιμο page preview.</div>') +
                    '</details>';
            }) + '</div></div>' +

            '<div class="mt-5 font-bold text-slate-900">Έργα αναφοράς</div>' +
            '<div class="mt-2 space-y-1">' + renderList(projects, 'Κανένα έργο.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.title) + '</b> · ' +
                    esc(row.client_name || row.authority_name || '—') + ' · ' + money(row.value_eur) +
                    ' · evidence: ' + projectEvidenceCount(row._id) + '</div>';
            }) + '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-4 gap-2 mt-2">' +
            '<input id="fp-title" class="cap-input" placeholder="Τίτλος έργου">' +
            '<input id="fp-client" class="cap-input" placeholder="Φορέας / πελάτης">' +
            '<input id="fp-value" class="cap-input" type="number" placeholder="Αξία €">' +
            '<input id="fp-year" class="cap-input" type="number" placeholder="Έτος">' +
            '</div><button id="fp-add" type="button" class="mt-2 text-xs bg-indigo-600 text-white px-3 py-1.5 rounded-lg">+ Έργο</button>' +

            '<div class="mt-5 font-bold text-slate-900">Στελέχη</div>' +
            '<div class="mt-2 space-y-1">' + renderList(personnel, 'Κανένα στέλεχος.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.full_name) + '</b> · ' +
                    esc(row.role || '—') + ' · ' + esc(row.availability || 'unknown') + '</div>';
            }) + '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-4 gap-2 mt-2">' +
            '<input id="fpe-name" class="cap-input" placeholder="Ονοματεπώνυμο">' +
            '<input id="fpe-role" class="cap-input" placeholder="Ρόλος">' +
            '<input id="fpe-seniority" class="cap-input" placeholder="Seniority">' +
            '<select id="fpe-availability" class="cap-input"><option value="unknown">Διαθεσιμότητα;</option><option value="available">Διαθέσιμος</option><option value="limited">Περιορισμένη</option><option value="unavailable">Μη διαθέσιμος</option></select>' +
            '</div><button id="fpe-add" type="button" class="mt-2 text-xs bg-indigo-600 text-white px-3 py-1.5 rounded-lg">+ Στέλεχος</button>' +

            '<div class="mt-5 font-bold text-slate-900">Πιστοποιητικά</div>' +
            '<div class="mt-2 space-y-1">' + renderList(certifications, 'Κανένα πιστοποιητικό.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.name) + '</b> · ' +
                    esc(row.issuer || '—') + ' · ' + verifyControl('certification', row) + '</div>';
            }) + '</div>' +

            '<div class="mt-5 font-bold text-slate-900">Οικονομική επάρκεια</div>' +
            '<div class="mt-2 space-y-1">' + renderList(financials, 'Κανένα οικονομικό στοιχείο.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.fiscal_year) + '</b> · τζίρος ' +
                    money(row.revenue_eur) + ' · ίδια κεφάλαια ' + money(row.equity_eur) + ' · ' + verifyControl('financial', row) + '</div>';
            }) + '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-3 gap-2 mt-2">' +
            '<input id="ff-year" class="cap-input" type="number" placeholder="Οικονομικό έτος">' +
            '<input id="ff-revenue" class="cap-input" type="number" placeholder="Τζίρος €">' +
            '<input id="ff-equity" class="cap-input" type="number" placeholder="Ίδια κεφάλαια €">' +
            '</div><button id="ff-add" type="button" class="mt-2 text-xs bg-indigo-600 text-white px-3 py-1.5 rounded-lg">+ Οικονομικό στοιχείο</button>' +

            '<div class="mt-5 font-bold text-slate-900">Συνεργασίες</div>' +
            '<div class="mt-2 space-y-1">' + renderList(partnerships, 'Καμία συνεργασία.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.partner_name) + '</b> · ' +
                    esc(row.scope || '—') + ' · ' + esc(row.status || 'unknown') + ' · ' + verifyControl('partnership', row) + '</div>';
            }) + '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-3 gap-2 mt-2">' +
            '<input id="fpa-name" class="cap-input" placeholder="Εταίρος">' +
            '<input id="fpa-vat" class="cap-input" placeholder="ΑΦΜ">' +
            '<input id="fpa-scope" class="cap-input" placeholder="Scope / CPV">' +
            '</div><button id="fpa-add" type="button" class="mt-2 text-xs bg-indigo-600 text-white px-3 py-1.5 rounded-lg">+ Συνεργασία</button>' +

            '<div class="mt-5 font-bold text-slate-900">Τεχνικές ικανότητες</div>' +
            '<div class="mt-2 space-y-1">' + renderList(technical, 'Καμία τεχνική ικανότητα.', function (row) {
                return '<div class="border border-slate-200 rounded-lg p-2 text-xs"><b>' + esc(row.title) + '</b> · ' +
                    esc(row.description || '—').slice(0, 80) + ' · ' + verifyControl('technical', row) + '</div>';
            }) + '</div>' +

            '<div class="mt-5 font-bold text-slate-900">Evidence linking</div>' +
            '<div class="text-xs text-slate-500 mb-2">Έγγραφα φακέλου: ' + docs.length + '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-4 gap-2">' +
            '<select id="fe-subject-type" class="cap-input"><option value="project">Έργο</option><option value="personnel">Στέλεχος</option><option value="certification">Πιστοποιητικό</option><option value="financial">Οικονομικό</option><option value="technical">Τεχνική ικανότητα</option></select>' +
            '<select id="fe-subject-id" class="cap-input">' + subjectOptions('project') + '</select>' +
            '<select id="fe-document-id" class="cap-input">' + documentOptions() + '</select>' +
            '<select id="fe-evidence-type" class="cap-input"><option value="completion_certificate">Βεβαίωση καλής εκτέλεσης</option><option value="contract">Σύμβαση</option><option value="acceptance">Παραλαβή</option><option value="reference_letter">Συστατική</option><option value="cv">Βιογραφικό</option><option value="other">Άλλο</option></select>' +
            '</div>' +
            '<div class="grid grid-cols-1 md:grid-cols-3 gap-2 mt-2">' +
            '<input id="fe-page" class="cap-input" type="number" placeholder="Σελίδα">' +
            '<input id="fe-quote" class="cap-input md:col-span-2" placeholder="Απόσπασμα / τεκμηρίωση">' +
            '</div><button id="fe-link" type="button" class="mt-2 text-xs bg-emerald-700 text-white px-3 py-1.5 rounded-lg">Σύνδεση evidence</button>';
    }

    async function loadDetail() {
        const box = el('folder-editor');
        if (!box) return;
        try {
            const data = await tsApi('/api/capabilities/folder/detail');
            state.data = data || {};
            render();
            bind();
            window.dispatchEvent(new Event('folder-updated'));
        } catch (e) {
            box.innerHTML = '<div class="text-rose-600 text-xs">Σφάλμα φόρτωσης: ' + esc(e.message || '') + '</div>';
        }
    }

    function bind() {
        const subjectType = el('fe-subject-type');
        if (subjectType) {
            subjectType.addEventListener('change', function () {
                const select = el('fe-subject-id');
                if (select) select.innerHTML = subjectOptions(subjectType.value);
            });
        }
        const saveEntity = el('fe-save-entity');
        document.querySelectorAll('[data-verify-type]').forEach(function (button) {
            button.addEventListener('click', async function () {
                try {
                    await tsApi('/api/capabilities/folder/' + button.getAttribute('data-verify-type') +
                        '/' + button.getAttribute('data-verify-id') + '/verify', {
                        method: 'PATCH', body: JSON.stringify({ status: 'verified' }),
                    });
                    msg('Το στοιχείο εγκρίθηκε.');
                    await loadDetail();
                    } catch (e) { msg(e.message || 'Αποτυχία έγκρισης.', true); }
            });
        });
        document.querySelectorAll('[data-verify-doc]').forEach(function (button) {
            button.addEventListener('click', async function () {
                try {
                    await tsApi('/api/capabilities/folder/document/' + button.getAttribute('data-verify-doc') + '/verify', {
                        method: 'PATCH', body: JSON.stringify({ status: 'verified' }),
                    });
                    msg('Το έγγραφο εγκρίθηκε.');
                    await loadDetail();
                    } catch (e) { msg(e.message || 'Αποτυχία έγκρισης.', true); }
            });
        });
        if (saveEntity) saveEntity.addEventListener('click', async function () {
            try {
                await tsApi('/api/capabilities/folder/entity', {
                    method: 'PATCH',
                    body: JSON.stringify(payload({
                        legal_name: val('fe-legal-name'),
                        vat_number: val('fe-vat'),
                        gemi_number: val('fe-gemi'),
                    })),
                });
                msg('Η ταυτότητα αποθηκεύτηκε.');
                await loadDetail();
            } catch (e) { msg(e.message || 'Σφάλμα', true); }
        });
        const uploadBtn = el('fe-upload');
        if (uploadBtn) uploadBtn.addEventListener('click', async function () {
            const input = el('fe-files');
            const files = input && input.files ? Array.from(input.files) : [];
            if (!files.length) { msg('Διάλεξε πρώτα αρχείο.', true); return; }
            uploadBtn.disabled = true;
            const formData = new FormData();
            files.forEach(function (file) { formData.append('files', file); });
            try {
                const res = await tsApi('/api/capabilities/folder/documents', {
                    method: 'POST', body: formData,
                });
                msg('Αρχειοθετήθηκαν ' + (res.count || 0) + ' έγγραφα.');
                if (input) input.value = '';
                await loadDetail();
            } catch (e) {
                msg(e.message || 'Αποτυχία upload.', true);
            } finally {
                uploadBtn.disabled = false;
            }
        });
        const addProject = el('fp-add');
        if (addProject) addProject.addEventListener('click', async function () {
            try {
                await post('/api/capabilities/folder/projects', payload({
                    title: val('fp-title'), client_name: val('fp-client'),
                    value_eur: num('fp-value'), start_date: val('fp-year') ? val('fp-year') + '-01-01' : null,
                }));
                msg('Το έργο προστέθηκε.');
                await loadDetail();
            } catch (e) { msg(e.message || 'Σφάλμα', true); }
        });
        const addPerson = el('fpe-add');
        if (addPerson) addPerson.addEventListener('click', async function () {
            try {
                await post('/api/capabilities/folder/personnel', payload({
                    full_name: val('fpe-name'), role: val('fpe-role'),
                    seniority: val('fpe-seniority'), availability: val('fpe-availability'),
                }));
                msg('Το στέλεχος προστέθηκε.');
                await loadDetail();
            } catch (e) { msg(e.message || 'Σφάλμα', true); }
        });
        const addFinancial = el('ff-add');
        if (addFinancial) addFinancial.addEventListener('click', async function () {
            try {
                await post('/api/capabilities/folder/financial', payload({
                    fiscal_year: num('ff-year'), revenue_eur: num('ff-revenue'),
                    equity_eur: num('ff-equity'),
                }));
                msg('Το οικονομικό στοιχείο προστέθηκε.');
                await loadDetail();
            } catch (e) { msg(e.message || 'Σφάλμα', true); }
        });
        const addPartner = el('fpa-add');
        if (addPartner) addPartner.addEventListener('click', async function () {
            try {
                await post('/api/capabilities/folder/partnerships', payload({
                    partner_name: val('fpa-name'), partner_vat: val('fpa-vat'),
                    scope: val('fpa-scope'),
                }));
                msg('Η συνεργασία προστέθηκε.');
                await loadDetail();
            } catch (e) { msg(e.message || 'Σφάλμα', true); }
        });
        const link = el('fe-link');
        if (link) link.addEventListener('click', async function () {
            const subjectTypeValue = val('fe-subject-type');
            const body = payload({
                subject_type: subjectTypeValue,
                subject_id: val('fe-subject-id'),
                document_id: val('fe-document-id'),
                evidence_type: val('fe-evidence-type'),
                page_number: num('fe-page'),
                quote: val('fe-quote'),
            });
            try {
                await post('/api/capabilities/folder/evidence', body);
                msg('Το evidence συνδέθηκε.');
                await loadDetail();
                window.dispatchEvent(new Event('folder-updated'));
            } catch (e) { msg(e.message || 'Σφάλμα σύνδεσης', true); }
        });
    }

    document.addEventListener('DOMContentLoaded', loadDetail);
    window.tsFolderReload = loadDetail;
})();
