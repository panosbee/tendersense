/* TenderSense — User Guide renderer (vanilla JS, χωρίς Alpine) */

function slugify(text) {
    return text.toLowerCase()
        .normalize('NFD').replace(/[\u0300-\u036f]/g, '')
        .replace(/[^\w\s-]/g, '')
        .trim()
        .replace(/\s+/g, '-');
}

function escapeHtml(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}

function inlineMd(s) {
    let t = escapeHtml(s);
    t = t.replace(/`([^`]+)`/g, '<code class="bg-slate-100 px-1 rounded text-xs">$1</code>');
    t = t.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    t = t.replace(/\[([^\]]+)\]\(#([^)]+)\)/g, '<a href="#$2" class="text-indigo-600 hover:underline guide-link" data-anchor="$2">$1</a>');
    t = t.replace(/\[([^\]]+)\]\(([^)#][^)]*)\)/g, '<a href="$2" class="text-indigo-600 hover:underline" target="_blank" rel="noopener">$1</a>');
    return t;
}

function renderMarkdownFull(md) {
    const lines = md.split(/\r?\n/);
    let html = '';
    let inCode = false;
    let inTable = false;
    let listStack = [];

    const closeLists = () => {
        while (listStack.length) {
            html += listStack.pop();
        }
    };

    for (let i = 0; i < lines.length; i++) {
        const line = lines[i];

        if (line.startsWith('```')) {
            inCode = !inCode;
            html += inCode ? '<pre class="bg-slate-100 rounded p-3 my-2 overflow-x-auto text-xs"><code>' : '</code></pre>';
            continue;
        }
        if (inCode) {
            html += escapeHtml(line) + '\n';
            continue;
        }

        // Table
        if (line.startsWith('|')) {
            const cells = line.slice(1, -1).split('|').map(c => c.trim());
            const isSep = cells.every(c => /^:?-{2,}:?$/.test(c));
            if (!inTable) {
                if (isSep) { html += '<table class="min-w-full text-sm my-3 border-collapse">'; inTable = true; continue; }
                html += '<table class="min-w-full text-sm my-3 border-collapse"><thead><tr>';
                cells.forEach(c => html += `<th class="border border-slate-200 px-3 py-2 text-left bg-slate-50">${inlineMd(c)}</th>`);
                html += '</tr></thead><tbody>';
                inTable = true;
                continue;
            }
            if (isSep) continue;
            html += '<tr>' + cells.map(c => `<td class="border border-slate-200 px-3 py-2 align-top">${inlineMd(c)}</td>`).join('') + '</tr>';
            continue;
        } else if (inTable) {
            html += '</tbody></table>';
            inTable = false;
        }

        // Headings
        let m = line.match(/^(#{1,4})\s+(.+)$/);
        if (m) {
            closeLists();
            const level = m[1].length;
            const text = m[2];
            const id = slugify(text);
            const sizes = {1: 'text-3xl', 2: 'text-2xl', 3: 'text-xl', 4: 'text-lg'};
            html += `<h${level} id="${id}" class="${sizes[level]} font-bold text-slate-900 mt-8 mb-3 pb-1 border-b border-slate-100">${inlineMd(text)}</h${level}>`;
            continue;
        }

        // Blockquote
        if (line.startsWith('>')) {
            closeLists();
            html += `<blockquote class="border-l-4 border-indigo-300 bg-indigo-50 px-4 py-2 my-3 text-slate-700">${inlineMd(line.replace(/^>\s?/, ''))}</blockquote>`;
            continue;
        }

        // HR
        if (/^-{3,}$/.test(line.trim())) {
            closeLists();
            html += '<hr class="my-6 border-slate-200">';
            continue;
        }

        // Lists
        m = line.match(/^(\s*)([-*]|\d+\.)\s+(.+)$/);
        if (m) {
            const ordered = /^\d+\./.test(m[2]);
            const tag = ordered ? 'ol' : 'ul';
            const cls = ordered ? 'list-decimal ml-6 my-2 space-y-1' : 'list-disc ml-6 my-2 space-y-1';
            if (!listStack.length) {
                html += `<${tag} class="${cls}">`;
                listStack.push(`</${tag}>`);
            }
            html += `<li>${inlineMd(m[3])}</li>`;
            continue;
        } else {
            closeLists();
        }

        // Blank
        if (!line.trim()) continue;

        // Paragraph
        html += `<p class="my-2 text-slate-700">${inlineMd(line)}</p>`;
    }
    if (inTable) html += '</tbody></table>';
    closeLists();
    return html;
}

function gotoAnchor(id) {
    const el = document.getElementById(id);
    if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' });
        history.replaceState(null, '', '#' + id);
    }
}

function tocButton(t, mobile) {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'w-full text-left rounded px-2 py-1.5 hover:bg-indigo-50 hover:text-indigo-700'
        + (t.level === 0 ? ' font-medium text-slate-700' : ' pl-5 text-slate-500 text-xs');
    btn.textContent = t.label;
    btn.addEventListener('click', function () {
        gotoAnchor(t.id);
        if (mobile) {
            document.getElementById('mobile-toc').classList.add('hidden');
        }
    });
    return btn;
}

function renderToc(toc, filter) {
    const q = (filter || '').trim().toLowerCase();
    const items = q ? toc.filter(t => t.label.toLowerCase().includes(q)) : toc;
    ['toc-nav', 'toc-nav-mobile'].forEach(navId => {
        const nav = document.getElementById(navId);
        if (!nav) return;
        nav.innerHTML = '';
        items.forEach(t => nav.appendChild(tocButton(t, navId === 'toc-nav-mobile')));
    });
}

document.addEventListener('DOMContentLoaded', async function () {
    const loading = document.getElementById('guide-loading');
    const errorEl = document.getElementById('guide-error');
    const content = document.getElementById('guide-content');

    // Logout χωρίς framework
    const logout = document.getElementById('guide-logout');
    if (logout) {
        logout.addEventListener('click', function (e) {
            e.preventDefault();
            if (typeof window.tsLogout === 'function') {
                window.tsLogout();
                return;
            }
            // Fallback only if api.js is unavailable: still revoke server-side.
            try {
                var t = localStorage.getItem('ts_token');
                if (t) {
                    fetch('/api/auth/logout', {
                        method: 'POST',
                        headers: {'Authorization': 'Bearer ' + t},
                        credentials: 'same-origin'
                    });
                }
            } catch (err) { /* ignore */ }
            Object.keys(localStorage).forEach(function (k) {
                if (k.indexOf('ts_') === 0) localStorage.removeItem(k);
            });
            sessionStorage.clear();
            window.location.href = '/login?logged_out=1';
        });
    }

    const mobileToggle = document.getElementById('mobile-toc-toggle');
    const mobileToc = document.getElementById('mobile-toc');
    if (mobileToggle && mobileToc) {
        mobileToggle.addEventListener('click', function () {
            mobileToc.classList.toggle('hidden');
        });
    }

    const search = document.getElementById('toc-search');
    let toc = [];
    if (search) {
        search.addEventListener('input', function () { renderToc(toc, search.value); });
    }

    try {
        const res = await fetch('/guide.md?v=20261107-guide');
        if (!res.ok) throw new Error('HTTP ' + res.status);
        const md = await res.text();
        for (const line of md.split(/\r?\n/)) {
            const m = line.match(/^(#{2,3})\s+(.+)$/);
            if (m) {
                const text = m[2].replace(/\[.*$/, '').trim();
                toc.push({ id: slugify(text), level: m[1].length - 2, label: text });
            }
        }
        renderToc(toc, '');
        const body = md.replace(/^---[\s\S]*?---\n/, '').replace(/^# .+\n/, '');
        content.innerHTML = renderMarkdownFull(body);
        content.querySelectorAll('a[data-anchor]').forEach(a => {
            a.addEventListener('click', function (e) {
                e.preventDefault();
                gotoAnchor(a.dataset.anchor);
            });
        });
        content.classList.remove('hidden');
        loading.classList.add('hidden');
    } catch (e) {
        errorEl.textContent = 'Αδυναμία φόρτωσης εγχειριδίου: ' + (e.message || e);
        errorEl.classList.remove('hidden');
        loading.classList.add('hidden');
    }
});
