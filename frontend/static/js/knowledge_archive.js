(function () {
    'use strict';

    function el(id) { return document.getElementById(id); }
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function message(text, error) {
        const box = el('ka-msg');
        if (!box) return;
        box.textContent = text || '';
        box.className = 'text-xs mt-2 ' + (error ? 'text-rose-700' : 'text-emerald-700');
    }

    function render(data) {
        const box = el('ka-list');
        if (!box) return;
        const docs = (data && data.documents) || [];
        if (!docs.length) {
            box.innerHTML = '<span class="text-slate-400">Δεν υπάρχουν εταιρικά έγγραφα ακόμη.</span>';
            return;
        }
        box.innerHTML = '<div class="text-xs text-slate-500 mb-2">' + docs.length + ' έγγραφα</div>' +
            docs.slice(0, 40).map(function (doc) {
                const pages = (doc.pages || []).map(function (page) {
                    return '<div class="border-t border-slate-100 py-1"><b>σελ. ' + esc(page.page_number) + '</b>' +
                        (page.used_ocr ? ' · OCR' : '') + '<div class="text-slate-500">' +
                        esc(String(page.text || '').slice(0, 700)) + '</div></div>';
                }).join('');
                return '<details class="border border-slate-200 rounded-lg p-2 mb-1">' +
                    '<summary class="cursor-pointer text-xs"><b>' + esc(doc.filename || doc.title) + '</b> · ' +
                    esc(doc.document_type || 'other') + ' · ' + esc(doc.status || 'uploaded') +
                    ' · ' + esc(doc.verification_status || 'needs_review') + '</summary>' +
                    (pages || '<div class="text-xs text-slate-400 mt-1">Χωρίς page preview.</div>') +
                    '</details>';
            }).join('');
    }

    async function load() {
        try {
            const data = await tsApi('/api/capabilities/folder/detail');
            render(data || {});
        } catch (e) {
            const box = el('ka-list');
            if (box) box.innerHTML = '<span class="text-rose-600">' + esc(e.message || 'Σφάλμα φόρτωσης') + '</span>';
        }
    }

    async function upload() {
        const input = el('ka-files');
        const files = input && input.files ? Array.from(input.files) : [];
        if (!files.length) { message('Διάλεξε πρώτα αρχείο.', true); return; }
        const button = el('ka-upload');
        if (button) button.disabled = true;
        const formData = new FormData();
        files.forEach(function (file) { formData.append('files', file); });
        try {
            const res = await tsApi('/api/capabilities/folder/documents', {
                method: 'POST', body: formData,
            });
            message('Αρχειοθετήθηκαν ' + (res.count || 0) + ' έγγραφα.');
            if (input) input.value = '';
            await load();
        } catch (e) {
            message(e.message || 'Αποτυχία upload.', true);
        } finally {
            if (button) button.disabled = false;
        }
    }

    document.addEventListener('DOMContentLoaded', function () {
        const button = el('ka-upload');
        if (button) button.addEventListener('click', upload);
        load();
    });
})();
