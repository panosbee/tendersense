// Lightweight authenticated fetch wrapper.
//
// Επιστρέφει parsed JSON. Σε σφάλμα ρίχνει `Error` με μήνυμα
// που είναι ασφαλές να εμφανιστεί στον χρήστη (Greek-friendly).
async function tsApi(path, opts = {}) {
    const token = localStorage.getItem('ts_token');
    if (!token) {
        window.location.href = '/';
        // Σταματάμε τον caller για να μην σπάσει η αλυσίδα `await`
        throw new Error('Not authenticated');
    }
    const headers = new Headers(opts.headers || {});
    headers.set('Authorization', `Bearer ${token}`);
    if (opts.body && !(opts.body instanceof FormData) && !headers.has('Content-Type')) {
        headers.set('Content-Type', 'application/json');
        opts.body = typeof opts.body === 'string' ? opts.body : JSON.stringify(opts.body);
    }

    let res;
    try {
        // no-store ΠΑΝΤΑ: ποτέ cached response από προηγούμενο χρήστη.
        res = await fetch(path, { ...opts, headers, cache: 'no-store' });
    } catch (err) {
        // Network failure / CORS / DNS κ.λπ.
        throw new Error('Πρόβλημα σύνδεσης με τον server.');
    }

    if (res.status === 401) {
        // Don't redirect blindly — a transient 401 (server restart race, brief network blip,
        // or a single endpoint that requires extra auth) should NOT log out a user mid-task.
        // Verify the token is actually dead before nuking it.
        const tokenStillValid = await _verifyToken(token);
        if (!tokenStillValid) {
            if (window.tsLogout) {
                window.tsLogout();
            } else {
                localStorage.removeItem('ts_token');
                window.location.href = '/';
            }
            throw new Error('Session expired');
        }
        // Token is fine — surface the error to the caller without redirecting.
        let detail = 'Μη εξουσιοδοτημένο αίτημα';
        try {
            const j = await res.json();
            if (j && j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
        } catch {}
        throw new Error(detail);
    }
    if (res.status === 402) {
        let payload402 = null;
        try { payload402 = await res.json(); } catch { /* ignore */ }
        const d402 = payload402 && payload402.detail && typeof payload402.detail === 'object'
            ? payload402.detail : null;
        if (d402 && d402.code === 'upgrade_required') {
            showUpgradeModal(d402);
            const err = new Error(d402.message || 'Το χαρακτηριστικό δεν περιλαμβάνεται στο πλάνο σας.');
            err.upgradeRequired = true;
            err.feature = d402.feature;
            throw err;
        }
        // 402 με string detail = μήνυμα κατάστασης (π.χ. ανενεργή συνδρομή → /activate)
        if (payload402 && typeof payload402.detail === 'string' && payload402.detail.trim()) {
            const err2 = new Error(payload402.detail);
            err2.licenseInactive = true;
            throw err2;
        }
        throw new Error('Απαιτείται αναβάθμιση πλάνου.');
    }
    if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try {
            const j = await res.json();
            if (j && j.detail) detail = typeof j.detail === 'string' ? j.detail : JSON.stringify(j.detail);
        } catch {}
        throw new Error(detail);
    }
    if (res.status === 204) return null;
    // Κάποια endpoints (π.χ. SSE) μπορεί να επιστρέψουν κενό body
    const ct = res.headers.get('content-type') || '';
    if (!ct.includes('application/json')) return await res.text();
    try {
        return await res.json();
    } catch {
        return null;
    }
}

window.tsApi = tsApi;

// 402 upgrade modal — όταν κάτι δεν περιλαμβάνεται στο πλάνο, ο χρήστης
// βλέπει καθαρό CTA (όχι σκέτο σφάλμα). Ορατό-αλλά-κλειδωμένο, πάντα.
function showUpgradeModal(detail) {
    if (document.getElementById('ts-upgrade-modal')) return;
    const FEATURE_LABELS = {
        market_intelligence: 'Το Market Intelligence',
        project_graph: 'Το Project Graph',
        scout: 'Το Scout (early signals)',
        company_bi: 'Το Company BI',
        api_access: 'Το API',
        exports: 'Οι εξαγωγές',
        agent_events: 'Ο Πράκτορας Πελάτη',
        telegram: 'Οι ειδοποιήσεις Telegram',
        compliance: 'Ο πίνακας συμμόρφωσης',
    };
    const feature = detail && detail.feature ? String(detail.feature) : '';
    let label = FEATURE_LABELS[feature];
    if (!label && feature.indexOf('bi_report:') === 0) label = 'Το συγκεκριμένο report';
    if (!label) label = 'Το χαρακτηριστικό';
    const wrap = document.createElement('div');
    wrap.id = 'ts-upgrade-modal';
    wrap.style.cssText = 'position:fixed;inset:0;z-index:80;background:rgba(15,23,42,.55);'
        + 'display:flex;align-items:center;justify-content:center;padding:16px';
    wrap.innerHTML = '<div style="background:#fff;border-radius:16px;max-width:460px;width:100%;'
        + 'padding:22px;box-shadow:0 24px 60px rgba(2,6,23,.35)">'
        + '<div style="font-weight:800;font-size:16px;color:#0f172a;margin-bottom:6px">Απαιτείται αναβάθμιση πλάνου</div>'
        + '<p style="font-size:13.5px;color:#475569;margin:0 0 14px">' + label
        + ' δεν περιλαμβάνεται στο τρέχον πλάνο σας. Δείτε τα πλάνα και ζητήστε προσφορά — '
        + 'η ενεργοποίηση γίνεται με κλειδί από την ομάδα μας.</p>'
        + '<div style="display:flex;gap:8px;justify-content:flex-end">'
        + '<a href="/contact?edition=enterprise_plus" style="font-size:13px;color:#4f46e5;text-decoration:none;'
        + 'border:1px solid #c7d2fe;border-radius:9px;padding:7px 12px">Δείτε τα πλάνα</a>'
        + '<a href="/contact" style="font-size:13px;color:#fff;background:#4f46e5;text-decoration:none;'
        + 'border-radius:9px;padding:7px 12px;font-weight:700">Ζητήστε προσφορά</a>'
        + '</div></div>';
    wrap.addEventListener('click', (e) => { if (e.target === wrap) wrap.remove(); });
    document.body.appendChild(wrap);
}
window.tsShowUpgrade = showUpgradeModal;

// Lightweight token-validity probe (used to avoid spurious logouts on transient 401s).
// Cached for 30s to avoid hammering the server.
let _verifyCache = { ts: 0, valid: null, token: null };
async function _verifyToken(token) {
    const now = Date.now();
    if (_verifyCache.token === token && (now - _verifyCache.ts) < 30_000 && _verifyCache.valid !== null) {
        return _verifyCache.valid;
    }
    try {
        const r = await fetch('/api/auth/me', {
            headers: { 'Authorization': `Bearer ${token}` },
            cache: 'no-store',
        });
        const valid = r.status !== 401;
        _verifyCache = { ts: now, valid, token };
        return valid;
    } catch {
        // Network blip — assume token is fine, don't log the user out.
        return true;
    }
}

// ── Ασφαλές markdown rendering (global) ──────────────────────────────
// Χρησιμοποιείται από σελίδες που δείχνουν AI-generated markdown (tender.html).
// ΜΟΝΟ http/https/#// links — javascript:/data: URLs γίνονται απλό κείμενο.
function escapeHtmlSafe(s) {
    if (s == null) return '';
    return String(s)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;');
}
window.renderMarkdownSafe = function (text) {
    if (!text) return '';
    var s = escapeHtmlSafe(text);
    s = s.replace(/```([\s\S]*?)```/g, function (_, code) {
        return '<pre class="bg-slate-100 rounded p-2 my-2 overflow-x-auto text-xs"><code>' + code + '</code></pre>';
    });
    s = s.replace(/`([^`]+)`/g, '<code class="bg-slate-100 px-1 rounded text-xs">$1</code>');
    s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
    s = s.replace(/\[([^\]]+)\]\(([^)]+)\)/g, function (_, label, url) {
        var clean = String(url || '').trim();
        if (/^(https?:\/\/|#|\/)/i.test(clean)) {
            var safe = clean.replace(/"/g, '&quot;');
            return '<a href="' + safe + '" class="text-indigo-600 hover:underline" target="_blank" rel="noopener">' + label + '</a>';
        }
        return label;
    });
    s = s.replace(/^### (.+)$/gm, '<h3 class="font-semibold text-base mt-2">$1</h3>');
    s = s.replace(/^## (.+)$/gm, '<h2 class="font-bold text-lg mt-2">$1</h2>');
    s = s.replace(/^# (.+)$/gm, '<h1 class="font-bold text-xl mt-3">$1</h1>');
    s = s.replace(/(^|\n)([-*] .+(?:\n[-*] .+)*)/g, function (_, lead, block) {
        var items = block.split(/\n/).map(function (l) {
            return '<li>' + l.replace(/^[-*]\s+/, '') + '</li>';
        }).join('');
        return lead + '<ul class="list-disc ml-5 my-1">' + items + '</ul>';
    });
    s = s.replace(/\n/g, '<br>');
    return s;
};

// ── Session hygiene: logout + legacy-cache migration (incident 6/10/2026!) ──
// ΤΟ ΠΕΡΙΣΤΑΤΙΚΟ: το ts_me_cache (sidebar role) επιβίωνε μεταξύ χρηστών και
// για 5 λεπτά έδειχνε το sidebar ΤΟΥ ΠΡΟΗΓΟΥΜΕΝΟΥ (μίξη φορέα/advisory!).
// Δύο άμυνες:
//  (α) tsLogout() — καθαρίζει ΟΛΑ τα ts_* (token + me_cache + chat session).
//  (β) migration: legacy cache ΧΩΡΙΣ token-binding (tok) σβήνεται στο boot.
async function tsLogout() {
    // 1) Πάρε το token και καθάρισε ΑΜΕΣΩΣ το client state — έτσι σταματούν
    //    τα background fetches της σελίδας (π.χ. /me) που μπορεί να
    //    ξανα-έγραφαν το ts_vault cookie μετά το logout.
    var token = null;
    try { token = localStorage.getItem('ts_token'); } catch (e) { /* ignore */ }
    try {
        Object.keys(localStorage).forEach(function (k) {
            if (k.indexOf('ts_') === 0 && k !== 'ts_sidebar_collapsed') {
                localStorage.removeItem(k);
            }
        });
    } catch (e) { /* ignore */ }
    try { sessionStorage.clear(); } catch (e) { /* ignore */ }
    // 2) Server-side revocation (token_version++) + clear ts_vault cookie.
    try {
        await fetch('/api/auth/logout', {
            method: 'POST',
            headers: token ? { 'Authorization': 'Bearer ' + token } : {},
            cache: 'no-store',
            credentials: 'same-origin',
        });
    } catch (e) { /* offline — το client state έχει ήδη καθαριστεί */ }
    // 3) Πέτα και τυχόν HTTP caches (αν κάποιος browser κράτησε API/HTML).
    try {
        if (window.caches && caches.keys) {
            caches.keys().then(function (keys) {
                keys.forEach(function (k) { caches.delete(k); });
            }).catch(function () { /* ignore */ });
        }
    } catch (e) { /* ignore */ }
    window.location.href = '/login?logged_out=1';
}
window.tsLogout = tsLogout;

// ── Cross-tab / bfcache hygiene ───────────────────────────────────────
// Αν το token αλλάξει από άλλο tab (logout/login άλλου χρήστη) ή γυρίσεις
// με back/forward cache χωρίς token, ΜΗΝ δείξεις το παλιό user's page.
(function () {
    var bootToken = null;
    try { bootToken = localStorage.getItem('ts_token'); } catch (e) { /* ignore */ }
    try {
        window.addEventListener('storage', function (e) {
            if (e.key === 'ts_token') window.location.reload();
        });
        window.addEventListener('pageshow', function (e) {
            if (!e.persisted) return;
            var cur = null;
            try { cur = localStorage.getItem('ts_token'); } catch (e2) { /* ignore */ }
            if (!cur) {
                window.location.href = '/login?logged_out=1';
            } else if (cur !== bootToken) {
                window.location.reload();
            }
        });
    } catch (e) { /* ignore */ }
})();

// ── SURFACE CONTEXT (για τον Κάλχα) ───────────────────────────────────
// Κάθε σελίδα δηλώνει σε ποιο business context βρίσκεται. Το /chat δεν
// overwrite-άρει — κρατά το surface της σελίδας από την οποία ήρθε ο χρήστης.
function tsSurfaceFromPath(path) {
    var p = String(path || '').split('?')[0].split('#')[0].replace(/\/+$/, '') || '/';
    if (p === '/company-bi' || p.indexOf('/company-bi/') === 0) return 'company_bi';
    if (p === '/fundsense' || p.indexOf('/fundsense/') === 0) return 'fundsense';
    if (p === '/authority' || p.indexOf('/authority/') === 0) return 'authority';
    if (p === '/admin' || p.indexOf('/admin/') === 0
        || p === '/darkroom' || p.indexOf('/darkroom/') === 0) return 'admin';
    if (p === '/investsense' || p.indexOf('/investsense/') === 0) return 'investsense';
    if (p === '/chat') return null;
    return 'tendersense';
}
try {
    window.tsSurfaceFromPath = tsSurfaceFromPath;
    var _refPath = '';
    try { _refPath = new URL(document.referrer || '').pathname; } catch (e0) { /* ignore */ }
    // /chat redirects to /command· μην πατάς το surface που έθεσε η προηγούμενη σελίδα.
    var _hasSurfaceParam = false;
    try { _hasSurfaceParam = new URLSearchParams(location.search).has('surface'); } catch (e1) { /* ignore */ }
    var _keepChatSurface = _hasSurfaceParam || (location.pathname === '/command'
        && (_refPath === '/chat' || _refPath.indexOf('/chat/') === 0));
    if (location.pathname !== '/chat' && !_keepChatSurface) {
        var _surface = tsSurfaceFromPath(location.pathname);
        if (_surface) sessionStorage.setItem('ts_last_surface', _surface);
        sessionStorage.setItem('ts_last_path', location.pathname);
    }
} catch (e) { /* ignore */ }

// (β) Legacy cache χωρίς tok → σβήνεται ΟΡΙΣΤΙΚΑ (μία φορά ανά χρήστη).
try {
    var _legacyMc = localStorage.getItem('ts_me_cache');
    if (_legacyMc && !JSON.parse(_legacyMc).tok) {
        localStorage.removeItem('ts_me_cache');
    }
} catch (e) {
    try { localStorage.removeItem('ts_me_cache'); } catch (e2) { /* ignore */ }
}
