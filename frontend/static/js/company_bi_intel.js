/* Company BI — Intel Room (vanilla, reuses /api/intel/watch/*). */
(function () {
    'use strict';

    var state = { data: null, draft: null, busy: false };

    function el(id) { return document.getElementById(id); }
    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function srcLabel(k) {
        return ({
            telegram: 'Telegram', rss: 'RSS', gr_media: 'ΜΜΕ',
            paste: 'Pastebin', vouliwatch: 'Vouliwatch',
        })[k] || k;
    }
    function show(id) { var e = el(id); if (e) e.classList.remove('hidden'); }
    function hide(id) { var e = el(id); if (e) e.classList.add('hidden'); }
    function setErr(msg) {
        var e = el('cb-intel-err');
        if (!e) return;
        e.textContent = msg || '';
        if (msg) e.classList.remove('hidden'); else e.classList.add('hidden');
    }
    function setMsg(msg) {
        var e = el('cb-intel-msg');
        if (!e) return;
        e.textContent = msg || '';
        if (msg) e.classList.remove('hidden'); else e.classList.add('hidden');
    }

    function renderProfiles(profiles) {
        var host = el('intel-profiles');
        if (!host) return;
        if (!profiles || !profiles.length) {
            host.innerHTML = '<div class="text-sm text-slate-400">Κανένα profile ακόμα.</div>';
            return;
        }
        host.innerHTML = profiles.map(function (p) {
            var kw = (p.keywords || []);
            var ents = (p.entities || []);
            var srcs = (p.sources || []);
            return '<div class="border border-slate-200 rounded-lg p-3">' +
                '<div class="flex items-start justify-between gap-2">' +
                '<div class="min-w-0"><div class="text-sm font-semibold text-slate-900">' + esc(p.name) + '</div>' +
                '<div class="text-xs text-slate-600">' + esc(p.intent || '—') + '</div></div>' +
                '<button type="button" data-intel-del="' + esc(p.id) + '" ' +
                'class="text-slate-400 hover:text-rose-600" title="Διαγραφή">🗑</button>' +
                '</div>' +
                '<div class="text-[11px] text-slate-500 mt-1">' + kw.length + ' όροι · ' +
                ents.length + ' οντότητες · ' +
                (srcs.length ? srcs.map(srcLabel).join(', ') : 'όλες οι πηγές') +
                ' · cred ≥ ' + Number(p.min_credibility || 0).toFixed(2) + '</div>' +
                '<div class="flex flex-wrap gap-1 mt-1">' +
                kw.slice(0, 8).map(function (k) {
                    return '<span class="bg-slate-100 text-slate-700 rounded px-1.5 py-0.5 text-[11px]">' + esc(k) + '</span>';
                }).join('') + '</div></div>';
        }).join('');
    }

    function hitHtml(h) {
        var when = String(h.collected_at || '').slice(0, 10);
        var badge = h.company_match
            ? '<span class="bg-amber-100 text-amber-800 rounded px-1.5 py-0.5 text-[10px] font-semibold">εταιρεία</span>'
            : '';
        return '<div class="border border-slate-200 rounded-lg p-3">' +
            '<div class="flex items-center gap-2 flex-wrap text-[11px] text-slate-500">' +
            badge +
            '<span>' + esc(h.set_name || 'Intel') + '</span> · ' +
            '<span>' + esc(h.channel || '—') + '</span> · ' +
            '<span>' + esc(when) + '</span> · ' +
            '<span>cred ' + Number(h.credibility || 0).toFixed(2) + '</span>' +
            (h.llm_relevant === false ? ' · <span class="text-rose-600">AI: άσχετο</span>' : '') +
            '</div>' +
            '<div class="text-sm text-slate-800 mt-1">' + esc(String(h.text || '').slice(0, 240)) + '</div>' +
            '<div class="text-[11px] text-indigo-700">match: ' + esc((h.matched || []).join(', ')) + '</div>' +
            (h.llm_reason ? '<div class="text-[11px] text-slate-500">' + esc(h.llm_reason) + '</div>' : '') +
            (h.url ? '<a href="' + esc(h.url) + '" target="_blank" rel="noopener" class="text-[11px] text-indigo-600 underline">πηγή</a>' : '') +
            '</div>';
    }

    function renderHits(data) {
        var host = el('intel-hits');
        if (!host) return;
        var company = data.company_hits || [];
        var seen = {};
        company.forEach(function (h) { seen[h.id] = true; });
        var others = (data.hits || []).filter(function (h) { return !seen[h.id]; });
        var items = company.concat(others).slice(0, 10);
        if (!items.length) {
            host.innerHTML = '<div class="text-sm text-slate-400">Κανένα hit ακόμα — τρέξε το watch cycle.</div>';
            return;
        }
        host.innerHTML = items.map(hitHtml).join('');
        var note = el('intel-hits-note');
        if (note) {
            note.textContent = company.length
                ? '(' + company.length + ' σχετικά με την εταιρεία)'
                : '';
        }
    }

    function render(data) {
        state.data = data;
        renderProfiles(data.profiles || []);
        renderHits(data);
        setMsg('');
        setErr('');
        show('cb-intel');
    }

    async function loadIntel() {
        try {
            var data = await tsApi('/api/company-bi/intel');
            render(data);
        } catch (e) {
            if (e && e.upgradeRequired) return;
            hide('cb-intel');
        }
    }

    function renderDraft(d) {
        state.draft = d;
        el('intel-name').value = d.name || '';
        el('intel-intent').value = d.intent || '';
        el('intel-keywords').value = (d.keywords || []).join(', ');
        el('intel-cred').value = d.min_credibility != null ? d.min_credibility : 0.2;
        el('intel-cred-val').textContent = Number(el('intel-cred').value).toFixed(2);
        var ents = el('intel-entities');
        ents.innerHTML = (d.entities || []).length
            ? (d.entities || []).map(function (e) {
                return '<span class="inline-block bg-white border border-slate-200 rounded px-1.5 py-0.5 text-[11px] mr-1 mb-1">' +
                    esc(e.name) + (e.afm ? ' · ' + esc(e.afm) : '') +
                    (e.role ? ' · ' + esc(e.role) : '') + '</span>';
            }).join('')
            : '<span class="text-slate-400">Καμία οντότητα.</span>';
        var sources = el('intel-sources');
        var selected = d.sources || [];
        sources.innerHTML = (d.available_sources || []).map(function (s) {
            var checked = selected.indexOf(s.key) >= 0 ? ' checked' : '';
            return '<label class="inline-flex items-center gap-1">' +
                '<input type="checkbox" data-intel-src="' + esc(s.key) + '"' + checked + '>' +
                '<span>' + esc(s.label) + '</span></label>';
        }).join('');
        if (d.warning || d.error) {
            setErr(d.warning || d.error);
        } else {
            setErr('');
        }
        show('intel-draft');
    }

    async function draftProfile() {
        var text = (el('intel-text').value || '').trim();
        if (text.length < 10) {
            setErr('Γράψε τουλάχιστον 10 χαρακτήρες για το τι σε ενδιαφέρει.');
            return;
        }
        var btn = el('intel-draft-btn');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Σύνθεση…';
        setErr('');
        setMsg('');
        try {
            var d = await tsApi('/api/intel/watch/profile/draft', {
                method: 'POST', body: { text: text },
            });
            renderDraft(d);
        } catch (e) {
            setErr(e.message || 'Αποτυχία AI draft');
        } finally {
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    async function saveDraft() {
        if (!state.draft || state.busy) return;
        var keywords = (el('intel-keywords').value || '')
            .split(',').map(function (s) { return s.trim(); })
            .filter(function (s) { return s.length >= 3; });
        var entities = state.draft.entities || [];
        if (!keywords.length && !entities.length) {
            setErr('Χρειάζεται τουλάχιστον ένα keyword ή μία οντότητα.');
            return;
        }
        var sources = [];
        document.querySelectorAll('[data-intel-src]').forEach(function (cb) {
            if (cb.checked) sources.push(cb.getAttribute('data-intel-src'));
        });
        state.busy = true;
        var btn = el('intel-save-btn');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Αποθήκευση…';
        try {
            await tsApi('/api/intel/watch/sets', {
                method: 'POST',
                body: {
                    name: el('intel-name').value || 'Intel profile',
                    intent: el('intel-intent').value || '',
                    keywords: keywords,
                    entities: entities,
                    exclusions: state.draft.exclusions || [],
                    sources: sources,
                    min_credibility: Number(el('intel-cred').value) || 0.2,
                },
            });
            hide('intel-draft');
            state.draft = null;
            el('intel-text').value = '';
            setMsg('Αποθηκεύτηκε. Το επόμενο watch cycle θα το σκανάρει — ή πάτησε «Εκτέλεση τώρα».');
            await loadIntel();
        } catch (e) {
            setErr(e.message || 'Αποτυχία αποθήκευσης');
        } finally {
            state.busy = false;
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    async function deleteProfile(id) {
        if (!id || !confirm('Διαγραφή profile και όλων των hits του;')) return;
        try {
            await tsApi('/api/intel/watch/sets/' + encodeURIComponent(id), {
                method: 'DELETE',
            });
            await loadIntel();
        } catch (e) {
            setErr(e.message || 'Αποτυχία διαγραφής');
        }
    }

    async function runNow() {
        var btn = el('intel-run');
        var old = btn.textContent;
        btn.disabled = true;
        btn.textContent = 'Σκανάρισμα…';
        setErr('');
        try {
            var r = await tsApi('/api/intel/watch/run', { method: 'POST' });
            setMsg('Σκανάρισμα: ' + ((r && r.sets) || 0) + ' profiles · ' +
                ((r && r.new_hits) || 0) + ' νέα hits · ' +
                ((r && r.alerts) || 0) + ' alerts');
            await loadIntel();
        } catch (e) {
            setErr(e.message || 'Αποτυχία εκτέλεσης');
        } finally {
            btn.disabled = false;
            btn.textContent = old;
        }
    }

    function bind() {
        var draftBtn = el('intel-draft-btn');
        if (draftBtn) draftBtn.addEventListener('click', draftProfile);
        var saveBtn = el('intel-save-btn');
        if (saveBtn) saveBtn.addEventListener('click', saveDraft);
        var cancelBtn = el('intel-cancel-btn');
        if (cancelBtn) cancelBtn.addEventListener('click', function () {
            hide('intel-draft');
            state.draft = null;
        });
        var runBtn = el('intel-run');
        if (runBtn) runBtn.addEventListener('click', runNow);
        var cred = el('intel-cred');
        if (cred) cred.addEventListener('input', function () {
            el('intel-cred-val').textContent = Number(cred.value).toFixed(2);
        });
        var profiles = el('intel-profiles');
        if (profiles) profiles.addEventListener('click', function (ev) {
            var b = ev.target.closest('[data-intel-del]');
            if (b) deleteProfile(b.getAttribute('data-intel-del'));
        });
    }

    document.addEventListener('DOMContentLoaded', function () {
        bind();
        loadIntel();
    });
})();
