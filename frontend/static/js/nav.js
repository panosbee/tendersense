/* TenderSense — sidebar (νέα πληροφοριακή αρχιτεκτονική 2026-09-25)

   Αρχές (βλ. sidebarUX + review):
   - Ομαδοποίηση κατά ροή εργασίας: Σήμερα / Pipeline / Workspaces /
     Intelligence / Company Knowledge — όχι feature inventory.
   - ~12 προορισμοί αντί 33· τα υπόλοιπα ζουν ως tabs μέσα στις σελίδες ή
     στο command palette (Ctrl/⌘ K).
   - Lucide-style inline SVG icons (κανένα CDN, ένα stroke παντού).
   - Badges ΜΟΝΟ με νόημα: «έχεις κάτι που σε περιμένει», per-user.
   - Administration μόνο σε admins· Developers/Ingestion/Διαύγεια εκεί.
   - Χωρίς μόνιμο «Recent» στο sidebar — τα πρόσφατα ζουν στο palette.
*/
(function () {
    'use strict';

    function svg(body) {
        return '<svg viewBox="0 0 24 24" width="18" height="18" fill="none" ' +
            'stroke="currentColor" stroke-width="1.8" stroke-linecap="round" ' +
            'stroke-linejoin="round" aria-hidden="true">' + body + '</svg>';
    }

    var ICONS = {
        home: svg('<path d="M3 10.5 12 3l9 7.5"/><path d="M5 9.5V21h14V9.5"/>'),
        radar: svg('<path d="M4 11a9 9 0 0 1 9 9"/><path d="M4 4a16 16 0 0 1 16 16"/><circle cx="5" cy="19" r="1"/>'),
        target: svg('<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><circle cx="12" cy="12" r="1.5"/>'),
        clipboard: svg('<rect x="8" y="2" width="8" height="4" rx="1"/><path d="M16 4h2a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V6a2 2 0 0 1 2-2h2"/><path d="M12 11h4"/><path d="M12 16h4"/><path d="M8 11h.01"/><path d="M8 16h.01"/>'),
        fileText: svg('<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><path d="M16 13H8"/><path d="M16 17H8"/>'),
        scroll: svg('<path d="M8 21h12a2 2 0 0 0 2-2v-2H10v2a2 2 0 1 1-4 0V5a2 2 0 1 0-4 0v3h4"/><path d="M19 17V5a2 2 0 0 0-2-2H4"/>'),
        chart: svg('<path d="M3 3v18h18"/><path d="M18 17V9"/><path d="M13 17V5"/><path d="M8 17v-3"/>'),
        network: svg('<circle cx="18" cy="5" r="3"/><circle cx="6" cy="12" r="3"/><circle cx="18" cy="19" r="3"/><path d="m8.59 13.51 6.83 3.98"/><path d="m15.41 6.51-6.82 3.98"/>'),
        package: svg('<path d="m7.5 4.27 9 5.15"/><path d="M21 8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16Z"/><path d="m3.3 7 8.7 5 8.7-5"/><path d="M12 22V12"/>'),
        building: svg('<path d="M6 22V4a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v18Z"/><path d="M6 12H4a2 2 0 0 0-2 2v6a2 2 0 0 0 2 2h2"/><path d="M18 9h2a2 2 0 0 1 2 2v9a2 2 0 0 1-2 2h-2"/><path d="M10 6h4"/><path d="M10 10h4"/><path d="M10 14h4"/><path d="M10 18h4"/>'),
        book: svg('<path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/>'),
        sliders: svg('<line x1="4" y1="21" x2="4" y2="14"/><line x1="4" y1="10" x2="4" y2="3"/><line x1="12" y1="21" x2="12" y2="12"/><line x1="12" y1="8" x2="12" y2="3"/><line x1="20" y1="21" x2="20" y2="16"/><line x1="20" y1="12" x2="20" y2="3"/><line x1="1" y1="14" x2="7" y2="14"/><line x1="9" y1="8" x2="15" y2="8"/><line x1="17" y1="16" x2="23" y2="16"/>'),
        shield: svg('<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>'),
        logout: svg('<path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/>'),
        search: svg('<circle cx="11" cy="11" r="7"/><path d="m21 21-4.3-4.3"/>'),
        database: svg('<ellipse cx="12" cy="5" rx="9" ry="3"/><path d="M3 5v14a9 3 0 0 0 18 0V5"/><path d="M3 12a9 3 0 0 0 18 0"/>'),
        landmark: svg('<line x1="3" y1="22" x2="21" y2="22"/><line x1="6" y1="18" x2="6" y2="11"/><line x1="10" y1="18" x2="10" y2="11"/><line x1="14" y1="18" x2="14" y2="11"/><line x1="18" y1="18" x2="18" y2="11"/><polygon points="12 2 20 7 4 7"/>'),
        upload: svg('<path d="M21 15v4a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2v-4"/><polyline points="17 8 12 3 7 8"/><line x1="12" y1="3" x2="12" y2="15"/>'),
        code: svg('<polyline points="16 18 22 12 16 6"/><polyline points="8 6 2 12 8 18"/>'),
        grid: svg('<rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/>'),
        activity: svg('<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>'),
        gauge: svg('<path d="m12 14 4-4"/><path d="M3.34 19a10 10 0 1 1 17.32 0"/>'),
        message: svg('<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>'),
        refresh: svg('<path d="M3 12a9 9 0 0 1 15-6.7L21 8"/><path d="M21 3v5h-5"/><path d="M21 12a9 9 0 0 1-15 6.7L3 16"/><path d="M3 21v-5h5"/>'),
        banknote: svg('<rect x="2" y="6" width="20" height="12" rx="2"/><circle cx="12" cy="12" r="2"/><path d="M6 12h.01M18 12h.01"/>'),
        percent: svg('<line x1="19" y1="5" x2="5" y2="19"/><circle cx="6.5" cy="6.5" r="2.5"/><circle cx="17.5" cy="17.5" r="2.5"/>'),
        crown: svg('<path d="M2 18h20"/><path d="m4 18 1.5-9L10 13l2-6 2 6 4.5-4L20 18"/>'),
        compass: svg('<circle cx="12" cy="12" r="9"/><polygon points="16 8 14 14 8 16 10 10"/>'),
        scan: svg('<path d="M3 7V5a2 2 0 0 1 2-2h2"/><path d="M17 3h2a2 2 0 0 1 2 2v2"/><path d="M21 17v2a2 2 0 0 1-2 2h-2"/><path d="M7 21H5a2 2 0 0 1-2-2v-2"/><line x1="7" y1="12" x2="17" y2="12"/>'),
        tag: svg('<path d="M20.59 13.41 12 22l-9-9V4a1 1 0 0 1 1-1h9z"/><circle cx="7.5" cy="7.5" r="1.5"/>'),
        pie: svg('<path d="M21.21 15.89A10 10 0 1 1 8 2.83"/><path d="M22 12A10 10 0 0 0 12 2v10z"/>'),
        users: svg('<path d="M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M22 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>'),
        menu: svg('<rect x="3" y="3" width="18" height="18" rx="2"/><path d="M3 9h18"/><path d="M9 21V9"/>'),
        lock: svg('<rect x="3" y="11" width="18" height="11" rx="2"/><path d="M7 11V7a5 5 0 0 1 10 0v4"/>'),
        sun: svg('<circle cx="12" cy="12" r="4"/><path d="M12 2v2"/><path d="M12 20v2"/><path d="m4.93 4.93 1.41 1.41"/><path d="m17.66 17.66 1.41 1.41"/><path d="M2 12h2"/><path d="M20 12h2"/><path d="m6.34 17.66-1.41 1.41"/><path d="m19.07 4.93-1.41 1.41"/>'),
        eye: svg('<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>'),
    };

    // ── Πληροφοριακή αρχιτεκτονική: 5 ενότητες, ~12 προορισμοί ──────────
    var FUNDSENSE_SECTION = { label: 'Χρηματοδότηση', items: [
        { path: '/fundsense', label: 'FundSense', icon: 'banknote', feature: 'fundsense_bridge' },
    ] };
    var NAV_SECTIONS = [
        { label: 'Σήμερα', items: [
            { path: '/today', label: 'Σήμερα', icon: 'home', badge: 'today_drafts' },
            { path: '/watchlist', label: 'Ακολουθώ', icon: 'eye', badge: 'watchlist_unread' },
            { path: '/command', label: 'Κάλχας', icon: 'activity' },
        ] },
        { label: 'Pipeline', items: [
            { path: '/cases', label: 'Cases', icon: 'target' },
            { path: '/radar', label: 'Radar', icon: 'radar' },
            { path: '/matches', label: 'Matches', icon: 'fileText' },
            { path: '/opportunities', label: 'Opportunities', icon: 'target' },
        ] },
        FUNDSENSE_SECTION,
        { label: 'Workspaces', items: [
            { path: '/bid-rooms', label: 'Bid Rooms', icon: 'clipboard' },
            { path: '/drafts', label: 'Drafts', icon: 'fileText' },
            { path: '/contract-rooms', label: 'Contract Rooms', icon: 'scroll' },
        ] },
        { label: 'Intelligence', items: [
            { path: '/intel', label: 'Intel Brief', icon: 'target', feature: 'intelligence' },
            { path: '/insights', label: 'Market Intelligence', icon: 'chart' },
            { path: '/company-bi', label: 'Company BI', icon: 'pie', feature: 'company_bi' },
            { path: '/company-bi#margin', label: 'Margin Sentinel', icon: 'percent', feature: 'company_bi', bold: true },
            { path: '/graph', label: 'Unified Graph', icon: 'network', feature: 'project_graph' },
        ] },
        { label: 'Company Knowledge', items: [
            { path: '/app', label: 'Portfolio', icon: 'package' },
            { path: '/capabilities', label: 'Capabilities', icon: 'building' },
            { path: '/knowledge', label: 'Knowledge Base', icon: 'book' },
        ] },
    ];

    // Admin-only — ΔΕΝ εμφανίζονται σε μη-admins (ούτε στο palette).
    var ADMIN_ITEMS = [
        { path: '/admin', label: 'Administration', icon: 'shield' },
        { path: '/data-coverage', label: 'Δεδομένα & Πηγές', icon: 'database' },
        { path: '/awards', label: 'Διαύγεια', icon: 'landmark' },
        { path: '/onboarding', label: 'Νέο Ingestion', icon: 'upload' },
    ];

    // Παλιές/δευτερεύουσες σελίδες — προσβάσιμες ΜΟΝΟ από το palette,
    // ώστε να μη χαθεί τίποτα μέχρι την πλήρη συγχώνευση (Phase 2/3).
    var HIDDEN_PAGES = [
        { path: '/overview', label: 'Overview', icon: 'grid' },
        { path: '/command', label: 'Κάλχας', icon: 'activity' },
        { path: '/cockpit', label: 'Cockpit', icon: 'gauge' },
        { path: '/matches', label: 'Matches', icon: 'target' },
        { path: '/tenders', label: 'Όλοι οι διαγωνισμοί', icon: 'fileText' },
        { path: '/projects', label: 'Έργα', icon: 'grid' },
        { path: '/command', label: 'Κάλχας', icon: 'activity' },
        { path: '/developer', label: 'Developers', icon: 'code' },
        { path: '/contact?edition=enterprise', label: 'Enterprise Access', icon: 'tag' },
    ];

    // Τα 11 BI reports — ζουν ως tabs μέσα στο Market Intelligence, αλλά
    // παραμένουν ορατά στο «Όλο το μενού» και στο palette (τίποτα χαμένο).
    var BI_REPORTS = [
        { path: '/insights?tab=radar', label: 'Ραντάρ λήξης', icon: 'radar' },
        { path: '/insights?tab=recurring', label: 'Περιοδικές προμήθειες', icon: 'refresh' },
        { path: '/insights?tab=payments', label: 'Πληρωμές φορέων', icon: 'banknote' },
        { path: '/insights?tab=discounts', label: 'Εκπτώσεις', icon: 'percent' },
        { path: '/insights?tab=incumbency', label: 'Ισχύς κατόχου', icon: 'crown' },
        { path: '/insights?tab=whitespots', label: 'Λευκά σημεία', icon: 'compass' },
        { path: '/insights?tab=network', label: 'Κοινοπραξίες', icon: 'network' },
        { path: '/insights?tab=restrictiveness', label: 'Προδιαγραφές', icon: 'scan' },
        { path: '/insights?tab=prices', label: 'Τιμές ανά μονάδα', icon: 'tag' },
        { path: '/insights?tab=share', label: 'Μερίδια αγοράς', icon: 'pie' },
        { path: '/insights?tab=competitor', label: 'Ανταγωνιστές', icon: 'users' },
    ];

    // «Όλο το μενού» — ΟΛΟΙ οι προορισμοί, ομαδοποιημένοι, χωρίς τίποτα κρυφό.
    function fullMenuGroups() {
        return [
            { label: 'Σήμερα & Πίνακες', items: [
                { path: '/today', label: 'Σήμερα', icon: 'home' },
                { path: '/watchlist', label: 'Ακολουθώ', icon: 'eye' },
                { path: '/overview', label: 'Overview', icon: 'grid' },
                { path: '/command', label: 'Κάλχας', icon: 'activity' },
                { path: '/cockpit', label: 'Cockpit', icon: 'gauge' },
            ] },
            { label: 'Pipeline', items: NAV_SECTIONS[1].items },
            { label: 'Χρηματοδότηση', items: FUNDSENSE_SECTION.items },
            { label: 'Workspaces', items: NAV_SECTIONS[3].items },
            { label: 'Intelligence & Γνώση', items: NAV_SECTIONS[4].items.concat(NAV_SECTIONS[5].items) },
            { label: 'Έργα & Δεδομένα', items: [
                { path: '/projects', label: 'Έργα', icon: 'grid' },
                { path: '/matches', label: 'Προτεινόμενα (Matches)', icon: 'target' },
                { path: '/tenders', label: 'Όλοι οι διαγωνισμοί', icon: 'fileText' },
                { path: '/command', label: 'Κάλχας', icon: 'activity' },
                { path: '/developer', label: 'Developers', icon: 'code' },
            ] },
            { label: 'Market Intelligence — Αναφορές', items: BI_REPORTS },
        ];
    }

    function isAppHeader(header) {
        if (header.hasAttribute('data-ts-app')) return true;
        var text = header.textContent || '';
        return text.indexOf('Διαγωνισμοί') !== -1 || text.indexOf('Overview') !== -1;
    }

    function activeTab() {
        var m = location.search.match(/[?&]tab=([a-z]+)/);
        return m ? m[1] : null;
    }

    function linkHtml(item) {
        var badge = item.badge
            ? '<span class="ts-badge" id="ts-badge-' + item.badge + '" style="display:none"></span>'
            : '';
        var dataPath = String(item.path || '').split('#')[0];
        return '<a href="' + item.path + '" data-path="' + dataPath + '" title="' + item.label + '"'
            + (item.bold ? ' class="ts-hot"' : '') + '>' +
            '<span class="ts-ico">' + (ICONS[item.icon] || '') + '</span>' +
            '<span class="ts-lab">' + item.label + '</span>' + badge + '</a>';
    }

    function sidebarHtml(role, isAdmin, segment, org) {
        // ── PREMIUM (μέλη advisor org): Ο ΔΙΚΟΣ ΤΟΥΣ ΚΟΣΜΟΣ ──
        // Πάνω-ανοιχτά τα δικά τους· TenderSense/FundSense σε ΚΛΕΙΣΤΑ
        // accordions (δεν χάνονται, δεν πλημμυρίζουν). Όλα relative.
        if (org && org.edition === 'advisor') {
            function plink(href, dataPath, icon, label, cls) {
                return '<a href="' + href + '"'
                    + (dataPath ? ' data-path="' + dataPath + '"' : '')
                    + (cls ? ' class="' + cls + '"' : '')
                    + ' title="' + label + '">'
                    + '<span class="ts-ico">' + icon + '</span>'
                    + '<span class="ts-lab">' + label + '</span></a>';
            }
            function acc(label, icon, body, extraClass) {
                return '<details class="ts-acc' + (extraClass ? ' ' + extraClass : '') + '">'
                    + '<summary><span class="ts-ico">' + icon + '</span>'
                    + '<span class="ts-lab">' + label + '</span>'
                    + '<span class="ts-acc-arrow">›</span></summary>'
                    + '<div class="ts-acc-body">' + body + '</div>'
                    + '</details>';
            }
            return '' +
                '<aside id="ts-sidebar" aria-label="Πλοήγηση">' +
                '  <div class="ts-logo">' +
                '    <a class="ts-logo-link" href="/morning">' +
                '      <div class="ts-logo-box"></div>' +
                '      <div><div class="ts-logo-name">TenderSense</div>' +
                '      <div class="ts-logo-sub">InvestSense</div></div>' +
                '    </a>' +
                '  </div>' +
                '  <nav class="ts-nav">' +
                acc('InvestSense/RiskSense', ICONS.target,
                plink('/morning', '/morning', ICONS.sun, 'Briefing Room') +
                plink('/chat', '/chat', ICONS.message, '🔮 Κάλχας') +
                plink('/watchlist', '/watchlist', ICONS.eye, 'Ακολουθώ') +
                plink('/investsense', '/investsense', ICONS.target, 'Επισκόπηση & Σήματα') +
                plink('/investsense#weekly', null, ICONS.chart, 'Weekly') +
                plink('/investsense#map', null, ICONS.compass, 'Χάρτης') +
                plink('/investsense#companies', null, ICONS.building, 'Εταιρείες') +
        plink('/investsense#portfolio', null, ICONS.building, 'Χαρτοφυλάκιο') +
                plink('/investsense#radar', null, ICONS.target, 'Deal Radar') +
        plink('/investsense#xaa', null, ICONS.chart, 'ΧΑΑ') +
                ('<a href="/investsense#sentinel" title="Παρακολούθηση">'
                 + '<span class="ts-ico">' + ICONS.eye + '</span>'
                 + '<span class="ts-lab">Παρακολούθηση</span>'
                 + '<span class="ts-badge" id="ts-badge-portfolio_alerts" '
                 + 'style="display:none"></span></a>') +
                plink('/investsense#surety', null, ICONS.shield, 'Surety') +
                plink('/investsense#trade', null, ICONS.banknote, 'Trade Credit') +
                plink('/investsense#deals', null, ICONS.clipboard, 'Deal Rooms') +
                plink('/investsense#clients', null, ICONS.building, 'Πελάτες') +
                plink('/investsense#mandates', null, ICONS.clipboard, 'Mandates') +
                plink('/investsense#fdi', null, ICONS.shield, 'FDI Check'), 'ts-acc-invest') +
                '    <div class="ts-sec-label">ΠΛΑΤΦΟΡΜΑ</div>' +
                acc('TenderSense', ICONS.radar,
                    '<div class="ts-subsec-label">Pipeline</div>'
                    + plink('/cases', '/cases', ICONS.target, 'Cases & CPV Reports')
                    + plink('/radar', '/radar', ICONS.radar, 'Pre-Tender Radar')
                    + plink('/matches', '/matches', ICONS.fileText, 'Matches')
                    + plink('/inbox', '/inbox', ICONS.fileText, 'Inbox προκηρύξεων')
                    + plink('/opportunities', '/opportunities', ICONS.target, 'Opportunities')
                    + '<div class="ts-subsec-label">Workspaces</div>'
                    + plink('/bid-rooms', '/bid-rooms', ICONS.clipboard, 'Bid Rooms')
                    + plink('/drafts', '/drafts', ICONS.fileText, 'Drafts')
                    + plink('/contract-rooms', '/contract-rooms', ICONS.scroll, 'Contract Rooms')
                    + '<div class="ts-subsec-label">Intelligence</div>'
                    + plink('/intel', '/intel', ICONS.target, 'Intel Brief')
                    + plink('/insights', '/insights', ICONS.chart, 'Market Intelligence')
                    + plink('/company-bi', '/company-bi', ICONS.pie, 'Company BI')
                    + plink('/company-bi#margin', '/company-bi', ICONS.percent, 'Margin Sentinel', 'ts-hot')
                    + plink('/graph', '/graph', ICONS.network, 'Unified Graph')
                    + '<div class="ts-subsec-label">Company Knowledge</div>'
                    + plink('/capabilities', '/capabilities', ICONS.building, 'Capabilities')
                    + plink('/knowledge', '/knowledge', ICONS.book, 'Knowledge Base')) +
                acc('FundSense', ICONS.banknote,
                    plink('/fundsense', '/fundsense', ICONS.banknote, 'Χρηματοδότηση')) +
                '  </nav>' +
                '  <div class="ts-bottom">' +
                '    <a href="/status" target="_blank" id="ts-data-status" class="ts-data-status" title="Live status πηγών">' +
                '      <span class="ts-ds-dot" id="ts-ds-dot"></span>' +
                '      <span id="ts-ds-text">…</span></a>' +
                '    <a href="/settings" data-path="/settings"><span class="ts-ico">' + ICONS.sliders + '</span><span class="ts-lab">Ρυθμίσεις</span></a>' +
                '    <a href="#" id="ts-logout"><span class="ts-ico">' + ICONS.logout + '</span><span class="ts-lab">Έξοδος</span></a>' +
                '  </div>' +
                '</aside>';
        }
        if (segment === 'institution') {
            return '' +
                '<aside id="ts-sidebar" aria-label="Πλοήγηση">' +
                '  <div class="ts-logo">' +
                '    <div class="ts-logo-box"></div>' +
                '    <div><div class="ts-logo-name">FundSense</div>' +
                '    <div class="ts-logo-sub">Funding OS — Ίδρυμα</div></div>' +
                '  </div>' +
                '  <nav class="ts-nav">' +
                '    <a href="/fundsense" data-path="/fundsense"><span class="ts-ico">' + ICONS.banknote + '</span><span class="ts-lab">Χρηματοδότηση</span></a>' +
                '  </nav>' +
                '  <div class="ts-bottom">' +
                '    <a href="/status" target="_blank" id="ts-data-status" class="ts-data-status" title="Live status πηγών">' +
                '      <span class="ts-ds-dot" id="ts-ds-dot"></span>' +
                '      <span id="ts-ds-text">…</span></a>' +
                '    <a href="/contact?edition=enterprise" data-path="/contact"><span class="ts-ico">' + ICONS.tag + '</span><span class="ts-lab">Enterprise Access</span></a>' +
                '    <a href="/settings" data-path="/settings"><span class="ts-ico">' + ICONS.sliders + '</span><span class="ts-lab">Στοιχεία ιδρύματος</span></a>' +
                '    <a href="#" id="ts-logout"><span class="ts-ico">' + ICONS.logout + '</span><span class="ts-lab">Έξοδος</span></a>' +
                '  </div>' +
                '</aside>';
        }
        if (role === 'public_authority') {
            return '' +
                '<aside id="ts-sidebar" aria-label="Πλοήγηση">' +
                '  <div class="ts-logo">' +
                '    <div class="ts-logo-box"></div>' +
                '    <div><div class="ts-logo-name">TenderSense</div>' +
                '    <div class="ts-logo-sub">Authority Command Center</div></div>' +
                '  </div>' +
                '  <nav class="ts-nav">' +
                '    <a href="/authority" data-path="/authority"><span class="ts-ico">' + ICONS.landmark + '</span><span class="ts-lab">Ο φορέας μου</span></a>' +
                '  </nav>' +
                '  <div class="ts-bottom">' +
                '    <a href="/status" target="_blank" id="ts-data-status" class="ts-data-status" title="Live status πηγών">' +
                '      <span class="ts-ds-dot" id="ts-ds-dot"></span>' +
                '      <span id="ts-ds-text">…</span></a>' +
                '    <a href="/settings" data-path="/settings"><span class="ts-ico">' + ICONS.sliders + '</span><span class="ts-lab">Ρυθμίσεις</span></a>' +
                '    <a href="#" id="ts-logout"><span class="ts-ico">' + ICONS.logout + '</span><span class="ts-lab">Έξοδος</span></a>' +
                '  </div>' +
                '</aside>';
        }
        var navHtml = NAV_SECTIONS.map(function (section) {
            if (ORG_SECTIONS && ORG_SECTIONS.indexOf(section.label) === -1) return '';
            var items = section.items.filter(featureAllowed);
            if (!items.length) return '';
            return '<div class="ts-sec-label">' + section.label + '</div>' +
                items.map(linkHtml).join('');
        }).join('');
        var adminHtml = '';
        if (isAdmin) {
            adminHtml = '<div class="ts-sec-label">Administration</div>' +
                ADMIN_ITEMS.map(linkHtml).join('');
        }
        var devLink = '    <a href="/developer" data-path="/developer" title="Developers">' +
            '<span class="ts-ico">' + ICONS.code + '</span>' +
            '<span class="ts-lab">Developers</span></a>\n';
        return '' +
            '<aside id="ts-sidebar" aria-label="Πλοήγηση">' +
            '  <div class="ts-logo">' +
            '    <a class="ts-logo-link" href="/today">' +
            '      <div class="ts-logo-box"></div>' +
            '      <div><div class="ts-logo-name">TenderSense</div>' +
            '      <div class="ts-logo-sub">B2G Operating System</div></div>' +
            '    </a>' +
            '  </div>' +
            '  <div class="ts-search-row">' +
            '    <button type="button" id="ts-search-btn" class="ts-search-btn">' +
            '      <span class="ts-ico">' + ICONS.search + '</span>' +
            '      <span class="ts-search-txt">Αναζήτηση…</span>' +
            '      <kbd class="ts-kbd">Ctrl K</kbd>' +
            '    </button>' +
            '    <button type="button" id="ts-fullmenu-btn" class="ts-menu-full" ' +
            '      title="Όλο το μενού" aria-label="Όλο το μενού">' + ICONS.menu + '</button>' +
            '  </div>' +
            '  <nav class="ts-nav">' + navHtml + adminHtml + '</nav>' +
            '  <div id="ts-freshness" class="ts-freshness" hidden></div>' +
            '  <div class="ts-bottom">' +
                '    <a href="/status" target="_blank" id="ts-data-status" class="ts-data-status" title="Live status πηγών">' +
                '      <span class="ts-ds-dot" id="ts-ds-dot"></span>' +
                '      <span id="ts-ds-text">…</span></a>' +
            devLink +
            '    <a href="/contact?edition=enterprise" data-path="/contact" title="Τιμολόγηση"><span class="ts-ico">' + ICONS.tag + '</span><span class="ts-lab">Enterprise Access</span></a>' +
            '    <a href="/settings" data-path="/settings" title="Ρυθμίσεις"><span class="ts-ico">' + ICONS.sliders + '</span><span class="ts-lab">Ρυθμίσεις</span></a>' +
            '    <a href="#" id="ts-logout"><span class="ts-ico">' + ICONS.logout + '</span><span class="ts-lab">Έξοδος</span></a>' +
            '  </div>' +
            '</aside>';
    }

    function stylesheet() {
        var css = [
            'body.ts-sidebar-layout { padding-left: 264px; transition: padding-left .18s ease; }',
            '#ts-sidebar { position: fixed; inset: 0 auto 0 0; width: 264px; z-index: 40;',
            '  display: flex; flex-direction: column; background: #0f172a; color: #cbd5e1;',
            '  border-right: 1px solid #1e293b; overflow-y: auto; scrollbar-width: thin;',
            '  transition: transform .18s ease; }',
            '#ts-sidebar::-webkit-scrollbar { width: 6px; }',
            '#ts-sidebar::-webkit-scrollbar-thumb { background: #334155; border-radius: 3px; }',
            '.ts-data-status { display:flex; align-items:center; gap:7px; font-size:10.5px; color:#94a3b8; padding:6px 12px; border-top:1px solid #1e293b; text-decoration:none; }',
            '.ts-data-status:hover { color:#e2e8f0; }',
            '.ts-ds-dot { width:7px; height:7px; border-radius:50%; background:#64748b; flex:none; }',
            '.ts-logo { padding: 16px 16px 12px; border-bottom: 1px solid #1e293b; }',
            '.ts-logo-link { display: flex; align-items: center; gap: 10px; text-decoration: none; }',
            '.ts-logo-box { width: 34px; height: 34px; border-radius: 9px; flex: none;',
            '  background: #0b1220 url("/static/favicon-48x48.png") center/contain no-repeat; }',
            '.ts-logo-name { font-weight: 800; color: #fff; font-size: 15px; }',
            '.ts-logo-sub { font-size: 10px; color: #64748b; }',
            '.ts-search-row { display: flex; gap: 6px; margin: 10px 12px 2px; align-items: stretch; }',
            '.ts-search-btn { display: flex; align-items: center; gap: 9px; flex: 1; min-width: 0;',
            '  padding: 8px 10px; background: #1e293b; color: #94a3b8; border: 1px solid #334155;',
            '  border-radius: 9px; cursor: pointer; font-size: 13px; text-align: left; }',
            '.ts-search-btn:hover { color: #e2e8f0; border-color: #475569; }',
            '.ts-menu-full { display: inline-flex; align-items: center; justify-content: center;',
            '  width: 36px; flex: none; background: #1e293b; color: #94a3b8; border: 1px solid #334155;',
            '  border-radius: 9px; cursor: pointer; }',
            '.ts-menu-full:hover { color: #e2e8f0; border-color: #475569; }',
            '.ts-search-txt { flex: 1; }',
            '.ts-kbd { font-size: 10px; border: 1px solid #475569; border-radius: 5px;',
            '  padding: 1px 5px; color: #94a3b8; font-family: inherit; }',
            '.ts-nav { flex: 1; padding: 4px 10px 10px; display: flex; flex-direction: column; gap: 2px; }',
            '.ts-sec-label { font-size: 10.5px; font-weight: 800; letter-spacing: .8px;',
            '  color: #64748b; text-transform: uppercase; padding: 12px 10px 4px; }',
            '.ts-subsec-label { font-size: 9.5px; font-weight: 800; letter-spacing: .7px;',
            '  color: #475569; text-transform: uppercase; padding: 10px 10px 2px; }',
            '.ts-acc-body .ts-subsec-label:first-child { padding-top: 4px; }',
            '.ts-nav > a, .ts-bottom a { display: flex; align-items: center; gap: 10px;',
            '  padding: 8px 10px; border-radius: 8px; font-size: 13.5px; color: #cbd5e1;',
            '  text-decoration: none; transition: background .12s, color .12s; }',
            '.ts-nav > a:hover, .ts-bottom a:hover { background: #1e293b; color: #fff; }',
            '.ts-acc-body a { display: flex; align-items: center; gap: 10px;',
            '  padding: 8px 10px; border-radius: 8px; font-size: 13px; color: #cbd5e1;',
            '  text-decoration: none; transition: background .12s, color .12s; }',
            '.ts-acc-body a:hover { background: #1e293b; color: #fff; }',
            '.ts-acc-body a.active { background: #312e81; color: #e0e7ff; font-weight: 600; }',
            '.ts-acc-body a.active .ts-ico { color: #c7d2fe; }',
            '.ts-ico { display: inline-flex; align-items: center; justify-content: center;',
            '  width: 18px; flex: none; color: #94a3b8; }',
            '.ts-nav > a.active .ts-ico, .ts-bottom a.active .ts-ico { color: #c7d2fe; }',
            '.ts-lab { flex: 1; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }',
            '.ts-badge { background: #6366f1; color: #fff; font-size: 10.5px; font-weight: 800;',
            '  border-radius: 999px; padding: 1px 7px; display: inline-flex; align-items: center; }',
            '.ts-lock { margin-left: auto; color: #f59e0b; display: inline-flex; }',
            '.ts-acc { margin: 4px 0; }',
            '.ts-acc > summary { display: flex; align-items: center; gap: 10px; padding: 9px 12px;',
            '  color: #f1f5f9; cursor: pointer; list-style: none; font-size: 14px; font-weight: 700;',
            '  letter-spacing: .2px; background: #172033; border: 1px solid #2b3a55;',
            '  border-left: 3px solid #6366f1; border-radius: 8px;',
            '  transition: background .12s, color .12s, border-color .12s; }',
            '.ts-acc > summary::-webkit-details-marker { display: none; }',
            '.ts-acc > summary .ts-ico { color: #a5b4fc; }',
            '.ts-acc-invest > summary { font-size: 13px; letter-spacing: 0; }',
            '.ts-acc > summary:hover { background: #1e293b; color: #fff; border-color: #475569; }',
            '.ts-acc[open] > summary { color: #fff; background: #1e2a44; border-color: #4338ca; }',
            '.ts-acc[open] > summary .ts-ico { color: #c7d2fe; }',
            '.ts-acc-arrow { margin-left: auto; transition: transform .15s; font-size: 15px; opacity: .9; }',
            '.ts-acc[open] .ts-acc-arrow { transform: rotate(90deg); }',
            '.ts-acc-body { padding-left: 10px; }',
            '.ts-lock svg { width: 13px; height: 13px; }',
            '.ts-nav a.ts-locked .ts-lab { color: #94a3b8; }',
            '.ts-nav a.active { background: #312e81; color: #e0e7ff; font-weight: 600; }',
            '.ts-nav a.active { border-left: 3px solid #818cf8; padding-left: 7px; }',
            '.ts-nav a.ts-hot .ts-lab { color: #fbbf24; font-weight: 800; }',
            '.ts-nav a.ts-hot .ts-ico { color: #fbbf24; }',
            '.ts-nav a.ts-hot { background: rgba(251,191,36,.07); border-left: 3px solid #fbbf24; padding-left: 7px; }',
            '.ts-bottom { border-top: 1px solid #1e293b; padding: 10px; display: flex;',
            '  flex-direction: column; gap: 2px; }',
            '.ts-freshness { padding: 4px 18px 10px; font-size: 10.5px; color: #64748b; }',
            '#ts-sidebar a:focus-visible, .ts-pal-item:focus-visible, .ts-fm-item:focus-visible,',
            '.ts-search-btn:focus-visible, .ts-menu-full:focus-visible {',
            '  outline: 2px solid #818cf8; outline-offset: 1px; }',
            '.ts-fullmenu { position: fixed; inset: 0; z-index: 72; background: rgba(15,23,42,.55);',
            '  display: flex; align-items: flex-start; justify-content: center; padding: 8vh 16px 16px; }',
            '.ts-fullmenu[hidden] { display: none; }',
            '.ts-fm-box { background: #fff; width: 100%; max-width: 860px; border-radius: 14px;',
            '  box-shadow: 0 24px 60px rgba(2,6,23,.35); overflow: hidden; display: flex; flex-direction: column; }',
            '.ts-fm-head { display: flex; align-items: center; justify-content: space-between;',
            '  padding: 14px 18px; border-bottom: 1px solid #e2e8f0; color: #0f172a; font-weight: 800; font-size: 15px; }',
            '.ts-fm-body { padding: 8px 14px 14px; overflow-y: auto; max-height: 66vh; }',
            '.ts-fm-label { font-size: 10.5px; font-weight: 800; letter-spacing: .7px; color: #94a3b8;',
            '  text-transform: uppercase; padding: 10px 6px 6px; }',
            '.ts-fm-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(210px, 1fr)); gap: 4px; }',
            '.ts-fm-item { display: flex; align-items: center; gap: 10px; padding: 9px 10px; border-radius: 9px;',
            '  color: #0f172a; text-decoration: none; font-size: 13.5px; }',
            '.ts-fm-item .ts-ico { color: #64748b; }',
            '.ts-fm-item:hover { background: #eef2ff; }',
            '.ts-fm-foot { border-top: 1px solid #e2e8f0; padding: 9px 16px; font-size: 11px; color: #94a3b8; }',
            '.ts-toast { position: fixed; bottom: 20px; left: 50%; transform: translateX(-50%);',
            '  background: #0f172a; color: #e2e8f0; padding: 10px 14px; border-radius: 10px;',
            '  font-size: 12.5px; z-index: 65; display: flex; gap: 10px; align-items: center;',
            '  box-shadow: 0 10px 30px rgba(2,6,23,.4); max-width: 92vw; }',
            '.ts-toast button { background: none; border: 0; color: #94a3b8; font-size: 16px; cursor: pointer; }',
            '.ts-palette { position: fixed; inset: 0; z-index: 70; background: rgba(15,23,42,.55);',
            '  display: flex; align-items: flex-start; justify-content: center; padding: 12vh 16px 16px; }',
            '.ts-palette[hidden] { display: none; }',
            '.ts-palette-box { background: #fff; width: 100%; max-width: 620px; border-radius: 14px;',
            '  box-shadow: 0 24px 60px rgba(2,6,23,.35); overflow: hidden; }',
            '.ts-palette-head { display: flex; align-items: center; gap: 10px; padding: 14px 16px;',
            '  border-bottom: 1px solid #e2e8f0; color: #64748b; }',
            '.ts-palette-head input { flex: 1; border: 0; outline: 0; font-size: 15px;',
            '  color: #0f172a; background: transparent; }',
            '.ts-palette-results { max-height: 52vh; overflow-y: auto; padding: 6px; }',
            '.ts-pal-group { font-size: 10.5px; font-weight: 800; letter-spacing: .6px; color: #94a3b8;',
            '  padding: 10px 10px 4px; text-transform: uppercase; }',
            '.ts-pal-item { display: flex; align-items: center; gap: 10px; padding: 9px 10px;',
            '  border-radius: 9px; color: #0f172a; text-decoration: none; font-size: 13.5px; cursor: pointer; }',
            '.ts-pal-item .ts-ico { color: #64748b; }',
            '.ts-pal-item.sel, .ts-pal-item:hover { background: #eef2ff; }',
            '.ts-pal-sub { margin-left: auto; font-size: 11px; color: #94a3b8; max-width: 45%;',
            '  overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }',
            '.ts-pal-foot { border-top: 1px solid #e2e8f0; padding: 9px 14px; font-size: 11px;',
            '  color: #94a3b8; display: flex; gap: 14px; }',
            // Desktop: χειρολαβή «❮/❯» στο δεξί άκρο του sidebar — κλείνει το
            // μενού και ΟΛΗ η κεντρική οθόνη απλώνεται (padding-left: 0).
            '.ts-sidebar-toggle { position: fixed; top: 50%; left: 264px; transform: translateY(-50%);',
            '  z-index: 45; background: #0f172a; color: #cbd5e1; border: 1px solid #1e293b;',
            '  border-left: 0; border-radius: 0 10px 10px 0; width: 22px; height: 54px; cursor: pointer;',
            '  display: inline-flex; align-items: center; justify-content: center; font-size: 12px;',
            '  transition: left .18s ease, background .12s; }',
            '.ts-sidebar-toggle:hover { background: #1e293b; color: #fff; }',
            '@media (min-width: 861px) {',
            '  body.ts-sidebar-collapsed.ts-sidebar-layout { padding-left: 0; }',
            '  body.ts-sidebar-collapsed #ts-sidebar { transform: translateX(-100%); }',
            '  body.ts-sidebar-collapsed .ts-sidebar-toggle { left: 0; }',
            '}',
            // Mobile: το fixed 264px sidebar στραγγάλιζε ΟΛΕΣ τις σελίδες σε
            // στενά viewports. Κάτω από 860px γίνεται overlay με hamburger.
            '.ts-menu-btn { display: none; }',
            '@media (max-width: 860px) {',
            '  body.ts-sidebar-layout { padding-left: 0 !important; }',
            '  #ts-sidebar { width: 264px; transform: translateX(-100%); transition: transform .2s; }',
            '  body.ts-sidebar-open #ts-sidebar { transform: translateX(0); }',
            '  .ts-sidebar-toggle { display: none !important; }',
            '  .ts-menu-btn { display: flex; position: fixed; top: 10px; left: 10px; z-index: 50;',
            '    width: 40px; height: 40px; align-items: center; justify-content: center;',
            '    background: #0f172a; color: #e2e8f0; border-radius: 10px;',
            '    border: 1px solid #1e293b; cursor: pointer; }',
            '  body.ts-sidebar-open::after { content: ""; position: fixed; inset: 0;',
            '    background: rgba(15,23,42,.45); z-index: 39; }',
            '}',
        ].join('\n');
        var style = document.createElement('style');
        style.textContent = css;
        document.head.appendChild(style);

        // Hamburger button (mobile μόνο)
        var btn = document.createElement('button');
        btn.type = 'button';
        btn.className = 'ts-menu-btn';
        btn.setAttribute('aria-label', 'Μενού');
        btn.innerHTML = '☰';
        btn.addEventListener('click', function () {
            document.body.classList.toggle('ts-sidebar-open');
        });
        document.body.appendChild(btn);
        // Κλείσιμο με tap στο overlay
        document.body.addEventListener('click', function (e) {
            if (!document.body.classList.contains('ts-sidebar-open')) return;
            var sb = document.getElementById('ts-sidebar');
            if (sb && sb.contains(e.target)) return;
            if (e.target === btn || btn.contains(e.target)) return;
            document.body.classList.remove('ts-sidebar-open');
        });

        // Desktop sidebar toggle («❮/❯») με μνήμη — κλειστό = full width.
        var sbToggle = document.createElement('button');
        sbToggle.type = 'button';
        sbToggle.className = 'ts-sidebar-toggle';
        sbToggle.setAttribute('aria-label', 'Εμφάνιση/απόκρυψη πλαϊνού μενού');
        var collapsed = localStorage.getItem('ts_sidebar_collapsed') === '1';
        sbToggle.textContent = collapsed ? '❯' : '❮';
        if (collapsed) document.body.classList.add('ts-sidebar-collapsed');
        sbToggle.addEventListener('click', function () {
            var nowCollapsed = document.body.classList.toggle('ts-sidebar-collapsed');
            localStorage.setItem('ts_sidebar_collapsed', nowCollapsed ? '1' : '0');
            sbToggle.textContent = nowCollapsed ? '❯' : '❮';
        });
        document.body.appendChild(sbToggle);
    }

    var IS_ADMIN = false;
    var FEATURES = null;
    var ORG_SECTIONS = null;  // null = όλες (χωρίς business role!)
    // Business roles → ενότητες (config — ο πελάτης ορίζει πώς λέγονται!)
    var ROLE_SECTIONS = {
        executive: ['Σήμερα', 'Pipeline', 'Χρηματοδότηση', 'Intelligence'],
        commercial: ['Σήμερα', 'Pipeline', 'Intelligence', 'Χρηματοδότηση'],
        bid: ['Σήμερα', 'Pipeline', 'Workspaces'],
        technical: ['Pipeline', 'Company Knowledge', 'Intelligence'],
        analyst: null  // πλήρη δεδομένα — όλες!
    };

    // Features που ΔΕΝ εμφανίζονται σε μη-entitled χρήστες (μόνο admin +
    // Business/Enterprise). Άμεση πρόσβαση σε URL → 402 + upgrade modal.
    function featureAllowed(item) {
        if (!item || !item.feature) return true;
        if (IS_ADMIN) return true;
        return Array.isArray(FEATURES) && FEATURES.indexOf(item.feature) !== -1;
    }

    function allItems(includeHidden) {
        var out = [];
        NAV_SECTIONS.forEach(function (s) { out = out.concat(s.items); });
        if (IS_ADMIN) out = out.concat(ADMIN_ITEMS);
        if (includeHidden) out = out.concat(HIDDEN_PAGES, BI_REPORTS);
        return out.filter(featureAllowed);
    }

    function esc(s) {
        return String(s == null ? '' : s)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }

    function norm(s) {
        return String(s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
    }

    function setActive() {
        var path = location.pathname;
        var tab = activeTab();
        document.querySelectorAll('#ts-sidebar a[data-path]').forEach(function (a) {
            var aPath = a.getAttribute('data-path');
            var aTab = a.getAttribute('data-tab');
            var isActive = path === aPath && (!aTab || tab === aTab);
            a.classList.toggle('active', isActive);
        });
        recordRecent();
    }

    // ── Πρόσφατα: ζουν ΜΟΝΟ στο command palette (όχι μόνιμη λίστα) ─────
    function recordRecent() {
        var path = location.pathname;
        if (path === '/' || path.indexOf('/static') === 0) return;
        var known = null;
        allItems(true).forEach(function (item) { if (item.path === path) known = item; });
        var label = known ? known.label : (document.title || '').replace(/^TenderSense\s*[—\-–]\s*/, '');
        if (!label) return;
        try {
            var list = JSON.parse(localStorage.getItem('ts_recent') || '[]');
            list = list.filter(function (r) { return r.path !== path + location.search; });
            list.unshift({ path: path + location.search, label: label });
            localStorage.setItem('ts_recent', JSON.stringify(list.slice(0, 6)));
        } catch (e) { /* ignore */ }
    }

    // ── Badges: ΜΟΝΟ σημαντικά, per-user (μέσω /api/nav/badges) ────────
    function paintBadges(data) {
        var el = document.getElementById('ts-badge-today_drafts');
        var n = (data && data.today_drafts) || 0;
        if (el && n > 0) {
            el.textContent = n;
            el.style.display = 'inline-flex';
            el.title = n + ' έτοιμα draft πακέτα σε περιμένουν';
        }
        var wl = document.getElementById('ts-badge-watchlist_unread');
        var wn = (data && data.watchlist_unread) || 0;
        if (wl && wn > 0) {
            wl.textContent = wn;
            wl.style.display = 'inline-flex';
            wl.title = wn + ' νέες κινήσεις σε ό,τι ακολουθείς';
        }
        var pa = document.getElementById('ts-badge-portfolio_alerts');
        var pn = (data && data.portfolio_alerts) || 0;
        if (pa && pn > 0) {
            pa.textContent = pn;
            pa.style.display = 'inline-flex';
            pa.title = pn + ' alerts στην παρακολούθησή σου';
        }
        var fresh = document.getElementById('ts-freshness');
        if (fresh && data && data.data_updated_at) {
            var d = new Date(data.data_updated_at);
            if (!isNaN(d.getTime())) {
                fresh.textContent = 'Δεδομένα έως ' +
                    d.toLocaleDateString('el-GR', { day: '2-digit', month: '2-digit' }) + ' ' +
                    d.toLocaleTimeString('el-GR', { hour: '2-digit', minute: '2-digit' });
                fresh.hidden = false;
            }
        }
    }

    function loadBadges() {
        var token = localStorage.getItem('ts_token');
        if (!token) return;
        try {
            var cached = JSON.parse(sessionStorage.getItem('ts_nav_badges') || 'null');
            if (cached && Date.now() - cached.t < 60000) { paintBadges(cached.data); return; }
        } catch (e) { /* ignore */ }
        fetch('/api/nav/badges', { headers: { Authorization: 'Bearer ' + token } })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (!data) return;
                sessionStorage.setItem('ts_nav_badges', JSON.stringify({ t: Date.now(), data: data }));
                paintBadges(data);
            })
            .catch(function () { /* ignore */ });
    }

    // ΠΑΓΚΟΣΜΙΟ refresh — καλείται μετά από monitor toggle (sentinel!) ωστε
    // το badge «Παρακολούθηση» να ακολουθεί ΑΜΕΣΩΣ (live παράπονο χρήστη).
    window.tsRefreshBadges = function () {
        try { sessionStorage.removeItem('ts_nav_badges'); } catch (e) { /* ignore */ }
        loadBadges();
    };

    // ── Command palette (Ctrl/⌘ K) ──────────────────────────────────────
    var PAL_OPEN = false;
    var PAL_ITEMS = [];
    var PAL_SEL = 0;
    var PAL_TIMER = null;

    function paletteResults(query) {
        var q = norm(query);
        var out = [];
        allItems(true).forEach(function (item) {
            if (!q || norm(item.label).indexOf(q) !== -1 || norm(item.path).indexOf(q) !== -1) {
                out.push({ href: item.path, label: item.label, icon: item.icon });
            }
        });
        return out;
    }

    function renderPalette(query) {
        var box = document.getElementById('ts-palette-results');
        if (!box) return;
        var q = (query || '').trim();
        var html = '';
        if (!q) {
            var recents = [];
            try { recents = JSON.parse(localStorage.getItem('ts_recent') || '[]'); } catch (e) { /* ignore */ }
            if (recents.length) {
                html += '<div class="ts-pal-group">Πρόσφατα</div>';
                recents.forEach(function (r) {
                    html += '<a class="ts-pal-item" href="' + esc(r.path) + '">' +
                        '<span class="ts-ico">' + ICONS.grid + '</span>' +
                        '<span class="ts-lab">' + esc(r.label) + '</span></a>';
                });
            }
        }
        var res = paletteResults(q);
        if (res.length) {
            html += '<div class="ts-pal-group">Πλοήγηση</div>';
            res.forEach(function (r) {
                html += '<a class="ts-pal-item" href="' + esc(r.href) + '">' +
                    '<span class="ts-ico">' + (ICONS[r.icon] || '') + '</span>' +
                    '<span class="ts-lab">' + esc(r.label) + '</span></a>';
            });
        }
        if (q.length >= 3) {
            html += '<div class="ts-pal-group">Διαγωνισμοί</div>' +
                '<div id="ts-pal-tenders"><div class="ts-pal-item" style="color:#94a3b8">Αναζήτηση…</div></div>';
        }
        if (!html) {
            html = '<div class="ts-pal-item" style="color:#94a3b8">Πληκτρολόγησε για αναζήτηση…</div>';
        }
        box.innerHTML = html;
        PAL_ITEMS = Array.prototype.slice.call(box.querySelectorAll('a.ts-pal-item'));
        PAL_SEL = 0;
        highlightPalette();
        if (q.length >= 3) searchTenders(q);
    }

    function searchTenders(q) {
        clearTimeout(PAL_TIMER);
        PAL_TIMER = setTimeout(function () {
            fetch('/api/tenders?q=' + encodeURIComponent(q) + '&limit=5')
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (data) {
                    var host = document.getElementById('ts-pal-tenders');
                    if (!host) return;
                    var items = (data && data.items) || [];
                    if (!items.length) {
                        host.innerHTML = '<div class="ts-pal-item" style="color:#94a3b8">Καμία αντιστοίχιση</div>';
                        return;
                    }
                    host.innerHTML = items.map(function (t) {
                        var sid = t.source_id || t.id || '';
                        return '<a class="ts-pal-item" href="/tenders/' + encodeURIComponent(sid) + '">' +
                            '<span class="ts-ico">' + ICONS.fileText + '</span>' +
                            '<span class="ts-lab">' + esc(String(t.title || sid)) + '</span>' +
                            '<span class="ts-pal-sub">' + esc(String(sid)) + '</span></a>';
                    }).join('');
                    var box = document.getElementById('ts-palette-results');
                    PAL_ITEMS = Array.prototype.slice.call(box.querySelectorAll('a.ts-pal-item'));
                    highlightPalette();
                })
                .catch(function () { /* ignore */ });
        }, 250);
    }

    function highlightPalette() {
        PAL_ITEMS.forEach(function (a, i) { a.classList.toggle('sel', i === PAL_SEL); });
        if (PAL_ITEMS[PAL_SEL] && PAL_ITEMS[PAL_SEL].scrollIntoView) {
            PAL_ITEMS[PAL_SEL].scrollIntoView({ block: 'nearest' });
        }
    }

    function openPalette() {
        var pal = document.getElementById('ts-palette');
        if (!pal) return;
        PAL_OPEN = true;
        pal.hidden = false;
        var input = document.getElementById('ts-palette-input');
        renderPalette('');
        if (input) { input.value = ''; input.focus(); }
    }

    function closePalette() {
        var pal = document.getElementById('ts-palette');
        if (!pal) return;
        PAL_OPEN = false;
        pal.hidden = true;
    }

    function buildPalette() {
        if (document.getElementById('ts-palette')) return;
        var pal = document.createElement('div');
        pal.id = 'ts-palette';
        pal.className = 'ts-palette';
        pal.hidden = true;
        pal.innerHTML =
            '<div class="ts-palette-box" role="dialog" aria-modal="true" aria-label="Αναζήτηση">' +
            '  <div class="ts-palette-head">' +
            '    <span class="ts-ico">' + ICONS.search + '</span>' +
            '    <input id="ts-palette-input" type="text" autocomplete="off" ' +
            '      placeholder="Αναζήτηση σελίδων, διαγωνισμών…" />' +
            '    <kbd class="ts-kbd">Esc</kbd>' +
            '  </div>' +
            '  <div class="ts-palette-results" id="ts-palette-results"></div>' +
            '  <div class="ts-palette-foot"><span>↑↓ πλοήγηση</span><span>Enter άνοιγμα</span>' +
            '    <span>Ctrl K άνοιγμα/κλείσιμο</span></div>' +
            '</div>';
        document.body.appendChild(pal);
        pal.addEventListener('click', function (e) {
            if (e.target === pal) closePalette();
        });
        var input = document.getElementById('ts-palette-input');
        input.addEventListener('input', function () { renderPalette(input.value); });
        input.addEventListener('keydown', function (e) {
            if (e.key === 'ArrowDown') {
                e.preventDefault();
                PAL_SEL = Math.min(PAL_SEL + 1, PAL_ITEMS.length - 1);
                highlightPalette();
            } else if (e.key === 'ArrowUp') {
                e.preventDefault();
                PAL_SEL = Math.max(PAL_SEL - 1, 0);
                highlightPalette();
            } else if (e.key === 'Enter') {
                e.preventDefault();
                if (PAL_ITEMS[PAL_SEL]) window.location.href = PAL_ITEMS[PAL_SEL].getAttribute('href');
            }
        });
    }

    var FM_OPEN = false;

    function buildFullMenu() {
        if (document.getElementById('ts-fullmenu')) return;
        var groups = fullMenuGroups();
        if (IS_ADMIN) groups.push({ label: 'Administration', items: ADMIN_ITEMS });
        var body = groups.map(function (g) {
            var items = g.items.filter(featureAllowed);
            if (!items.length) return '';
            return '<div class="ts-fm-label">' + esc(g.label) + '</div>' +
                '<div class="ts-fm-grid">' + items.map(function (item) {
                    return '<a class="ts-fm-item" href="' + esc(item.path) + '">' +
                        '<span class="ts-ico">' + (ICONS[item.icon] || '') + '</span>' +
                        '<span class="ts-lab">' + esc(item.label) + '</span></a>';
                }).join('') + '</div>';
        }).join('');
        var modal = document.createElement('div');
        modal.id = 'ts-fullmenu';
        modal.className = 'ts-fullmenu';
        modal.hidden = true;
        modal.innerHTML =
            '<div class="ts-fm-box" role="dialog" aria-modal="true" aria-label="Όλο το μενού">' +
            '  <div class="ts-fm-head"><span>Όλο το μενού</span>' +
            '    <button type="button" id="ts-fm-close" aria-label="Κλείσιμο" ' +
            '      style="background:none;border:0;font-size:18px;cursor:pointer;color:#64748b">×</button>' +
            '  </div>' +
            '  <div class="ts-fm-body">' + body + '</div>' +
            '  <div class="ts-fm-foot">Ctrl K για αναζήτηση · Esc κλείσιμο</div>' +
            '</div>';
        document.body.appendChild(modal);
        modal.addEventListener('click', function (e) { if (e.target === modal) closeFullMenu(); });
        document.getElementById('ts-fm-close').addEventListener('click', closeFullMenu);
    }

    function openFullMenu() {
        buildFullMenu();
        FM_OPEN = true;
        document.getElementById('ts-fullmenu').hidden = false;
    }

    function closeFullMenu() {
        FM_OPEN = false;
        var el = document.getElementById('ts-fullmenu');
        if (el) el.hidden = true;
    }

    function showNavNotice() {
        if (localStorage.getItem('ts_nav_notice_v2')) return;
        localStorage.setItem('ts_nav_notice_v2', '1');
        var t = document.createElement('div');
        t.className = 'ts-toast';
        t.innerHTML = '<span>Το μενού αναδιοργανώθηκε: <b>Ctrl+K</b> αναζήτηση, ' +
            '<b>Όλο το μενού</b> για όλες τις σελίδες.</span>' +
            '<button type="button" aria-label="Κλείσιμο">×</button>';
        document.body.appendChild(t);
        t.querySelector('button').addEventListener('click', function () { t.remove(); });
        setTimeout(function () { t.remove(); }, 12000);
    }

    function bindEvents() {
        var searchBtn = document.getElementById('ts-search-btn');
        if (searchBtn) {
            searchBtn.addEventListener('click', function () {
                buildPalette();
                openPalette();
            });
        }
        var fullBtn = document.getElementById('ts-fullmenu-btn');
        if (fullBtn) {
            fullBtn.addEventListener('click', function () {
                if (FM_OPEN) closeFullMenu(); else openFullMenu();
            });
        }
        var logout = document.getElementById('ts-logout');
        if (logout) {
            logout.addEventListener('click', function (e) {
                e.preventDefault();
                if (window.tsLogout) {
                    window.tsLogout();
                } else {
                    localStorage.removeItem('ts_token');
                    localStorage.removeItem('ts_me_cache');
                    localStorage.removeItem('ts_chat_session');
                    window.location.href = '/';
                }
            });
        }
        document.addEventListener('keydown', function (e) {
            if ((e.ctrlKey || e.metaKey) && (e.key === 'k' || e.key === 'K')) {
                e.preventDefault();
                buildPalette();
                if (PAL_OPEN) closePalette(); else openPalette();
            } else if (e.key === 'Escape') {
                if (PAL_OPEN) closePalette();
                if (FM_OPEN) closeFullMenu();
            }
        });
        var kbd = document.querySelector('.ts-kbd');
        if (kbd && /Mac|iPhone|iPad/.test(navigator.platform || '')) kbd.textContent = '⌘K';
    }

    function agentWidget(role) {
        // ── Πράκτορας Πελάτη: floating 🔔 + modal με events (3 επίπεδα) ──
        // ΜΟΝΟ για προμηθευτές — ο φορέας έχει τον δικό του assistant μέσα
        // στο Authority Command Center· εδώ δεν έχει νόημα.
        if (role === 'public_authority') return;
        var token = localStorage.getItem('ts_token');
        if (!token) return;

        var styles = [
            '.ts-agent-bell { position: fixed; bottom: 22px; right: 84px; z-index: 45; width: 48px; height: 48px;',
            '  border-radius: 9999px; background: #0f172a; color: #e2e8f0; border: 1px solid #1e293b;',
            '  cursor: pointer; display: flex; align-items: center; justify-content: center; font-size: 20px;',
            '  box-shadow: 0 4px 14px rgba(15,23,42,.35); }',
            '.ts-agent-count { position: absolute; top: -4px; right: -4px; min-width: 20px; height: 20px;',
            '  border-radius: 9999px; background: #dc2626; color: #fff; font-size: 11px; font-weight: 700;',
            '  display: flex; align-items: center; justify-content: center; padding: 0 5px; }',
            '.ts-agent-modal { position: fixed; inset: 0; z-index: 60; background: rgba(15,23,42,.5);',
            '  display: flex; align-items: center; justify-content: center; padding: 16px; }',
            '.ts-agent-panel { background: #fff; border-radius: 16px; max-width: 560px; width: 100%;',
            '  max-height: 80vh; overflow-y: auto; box-shadow: 0 20px 50px rgba(0,0,0,.25); }',
            '.ts-agent-item { border-left: 4px solid #94a3b8; padding: 12px 16px; border-bottom: 1px solid #f1f5f9; }',
            '.ts-agent-item.observation { border-left-color: #2563eb; }',
            '.ts-agent-item.context { border-left-color: #64748b; }',
            '.ts-agent-item.hypothesis { border-left-color: #d97706; }',
            '.ts-agent-level { font-size: 10px; font-weight: 800; letter-spacing: .4px; }',
            '.ts-agent-item.observation .ts-agent-level { color: #2563eb; }',
            '.ts-agent-item.context .ts-agent-level { color: #64748b; }',
            '.ts-agent-item.hypothesis .ts-agent-level { color: #d97706; }',
            '.ts-agent-ev { color: #6366f1; text-decoration: underline; font-size: 12px; cursor: pointer; }',
        ].join('\n');
        var styleEl = document.createElement('style');
        styleEl.textContent = styles;
        document.head.appendChild(styleEl);

        var bell = document.createElement('button');
        bell.className = 'ts-agent-bell';
        bell.type = 'button';
        bell.title = 'Πράκτορας Πελάτη';
        bell.innerHTML = '🔔<span class="ts-agent-count" style="display:none" id="ts-agent-count">0</span>';
        document.body.appendChild(bell);

        var LEVEL_LABELS = { observation: 'ΕΝΗΜΕΡΩΣΗ', context: 'ΠΛΑΙΣΙΟ', hypothesis: 'ΠΡΟΒΛΕΨΗ' };

        function escapeHtml(s) {
            return String(s == null ? '' : s)
                .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
        }

        function sparkline(chart) {
            // Inline SVG sparkline (30 ημερών) — ο κανόνας «SVG όχι canvas»
            var values = (chart.values || []).filter(function (v) { return typeof v === 'number'; });
            if (values.length < 3) return '';
            var min = Math.min.apply(null, values);
            var max = Math.max.apply(null, values);
            var range = (max - min) || 1;
            var W = 140, H = 44, PAD = 3;
            var pts = values.map(function (v, i) {
                var x = PAD + (i / (values.length - 1)) * (W - 2 * PAD);
                var y = H - PAD - ((v - min) / range) * (H - 2 * PAD);
                return [x, y];
            });
            var line = pts.map(function (p) { return p[0].toFixed(1) + ',' + p[1].toFixed(1); }).join(' ');
            var area = line + ' ' + (W - PAD) + ',' + (H - PAD) + ' ' + PAD + ',' + (H - PAD);
            var up = chart.change_pct_30d >= 0;
            var color = up ? '#059669' : '#dc2626';
            return '<div style="display:inline-block;margin:6px 10px 0 0;border:1px solid #f1f5f9;border-radius:10px;padding:6px 8px;">'
                + '<div style="font-size:10px;color:#64748b;display:flex;justify-content:space-between;gap:10px;">'
                + '<span>' + escapeHtml(chart.label) + '</span>'
                + '<span style="color:' + color + ';font-weight:700">' + (up ? '+' : '') + chart.change_pct_30d + '%</span></div>'
                + '<svg width="' + W + '" height="' + H + '" viewBox="0 0 ' + W + ' ' + H + '">'
                + '<polygon points="' + area + '" fill="' + color + '" opacity="0.12"/>'
                + '<polyline points="' + line + '" fill="none" stroke="' + color + '" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/>'
                + '</svg></div>';
        }

        async function sendCrossFeedback(cardId, useful, actioned, button) {
            if (!cardId || !button) return;
            const old = button.textContent;
            button.disabled = true;
            button.textContent = '…';
            try {
                const r = await fetch('/api/intel/cross-domain/feedback', {
                    method: 'POST',
                    headers: {
                        Authorization: 'Bearer ' + token,
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({
                        card_id: cardId, useful: useful, actioned: actioned
                    })
                });
                if (!r.ok) throw new Error('HTTP ' + r.status);
                button.textContent = actioned ? 'Αναλήφθηκε' : (useful ? 'Χρήσιμο' : 'Καταγράφηκε');
                button.classList.add('opacity-60');
            } catch (e) {
                button.disabled = false;
                button.textContent = old;
            }
        }

        async function sendCrossOutcome(cardId, outcome, control) {
            if (!cardId || !outcome) return;
            control.disabled = true;
            try {
                const r = await fetch('/api/intel/cross-domain/outcome', {
                    method: 'POST',
                    headers: {
                        Authorization: 'Bearer ' + token,
                        'Content-Type': 'application/json'
                    },
                    body: JSON.stringify({ card_id: cardId, outcome: outcome })
                });
                if (!r.ok) throw new Error('HTTP ' + r.status);
                control.style.borderColor = '#86efac';
                control.style.background = '#ecfdf5';
            } catch (e) {
                control.disabled = false;
                control.value = '';
            }
        }

        function renderCrossDomain(cross) {
            var cards = (cross && cross.cards) || [];
            if (!cards.length) return '';
            var html = '<div style="padding:14px 20px 4px;font-size:12px;font-weight:800;color:#0f766e;letter-spacing:.4px">🌐 CROSS-DOMAIN EXPOSURE</div>'
                + '<div style="padding:0 14px 8px;font-size:11px;color:#64748b">Scenario → Greek contract exposure. Δεν σημαίνει αιτία.</div>'
                + '<div style="display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:8px;padding:0 14px 10px">';
            cards.forEach(function (c) {
                var exp = c.exposure;
                var exposure = exp
                    ? '<div style="font-size:12px;color:#0f172a;font-weight:700">'
                      + exp.contracts + ' συμβάσεις · €'
                      + Number(exp.value_eur || 0).toLocaleString('el-GR')
                      + '</div>'
                      + ((exp.authorities || []).length
                          ? '<div style="font-size:10px;color:#64748b">Top: '
                            + escapeHtml(exp.authorities[0].name || '') + '</div>'
                          : '')
                    : '<div style="font-size:11px;color:#64748b">Χωρίς άμεση ελληνική έκθεση στο γράφο.</div>';
                var sources = (c.sources || []).slice(0, 2).map(function (s) {
                    return '<a href="' + escapeHtml(s.url || '#') + '" target="_blank" rel="noopener" class="ts-agent-ev">'
                        + escapeHtml(s.label || 'πηγή') + '</a>';
                }).join(' ');
                var trigger = c.trigger || {};
                var triggerHtml = trigger.term
                    ? '<div style="font-size:10px;color:#b45309;margin-top:3px">📈 spike: '
                      + escapeHtml(trigger.term) + ' · ' + (trigger.count_7d || 0)
                      + ' hits / 7d · ' + (trigger.sources || 0) + ' sources</div>'
                      + (trigger.sample ? '<div style="font-size:10px;color:#64748b;margin-top:1px">'
                         + escapeHtml(trigger.sample).slice(0,180) + '</div>' : '')
                    : '';
                var globalContext = c.global_context;
                var globalHtml = '';
                if (globalContext && (globalContext.count || globalContext.gkg_count)) {
                    var gs = (globalContext.samples || [])[0] || {};
                    globalHtml = '<div style="font-size:10px;color:#475569;margin-top:2px">?? GDELT '
                        + escapeHtml(globalContext.country || globalContext.theme || '') + ': '
                        + (globalContext.count || 0) + ' events / 7d'
                        + ' ? ' + (globalContext.gkg_count || 0) + ' GKG docs'
                        + (gs.actor1 || gs.actor2 ? ' ? ' + escapeHtml((gs.actor1 || '') + (gs.actor2 ? ' / ' + gs.actor2 : '')) : '')
                        + '</div>';
                }
                var signalEntities = (c.signal_entities || []).slice(0, 2).map(function (e) {
                    var f = e.financials || {};
                    return '<div style="font-size:10px;color:#334155;margin-top:2px">'
                        + (e.in_client_group ? 'CLIENT · ' : 'MARKET · ')
                        + escapeHtml(e.name || e.vat || '')
                        + (f.revenue_eur != null ? ' · revenue EUR ' + Number(f.revenue_eur).toLocaleString('el-GR') : '')
                        + (e.market_value_eur ? ' · public EUR ' + Number(e.market_value_eur).toLocaleString('el-GR') : '')
                        + (e.market_lead_days != null ? ' · lead +' + e.market_lead_days + 'd' : ' · lead not yet observed')
                        + (e.in_client_group ? ' · client group' : ' · market node')
                        + '</div>';
                }).join('');
                var fin = (c.financial_basis || [])[0];
                var finHtml = '';
                if (fin && (fin.revenue_eur != null || fin.ebitda_eur != null || fin.equity_eur != null)) {
                    finHtml = '<div style="font-size:10px;color:#64748b;margin-top:3px">Οικονομική βάση: '
                        + escapeHtml(fin.company || fin.afm || '')
                        + (fin.revenue_eur != null ? ' · revenue €' + Number(fin.revenue_eur).toLocaleString('el-GR') : '')
                        + (fin.ebitda_eur != null ? ' · EBITDA €' + Number(fin.ebitda_eur).toLocaleString('el-GR') : '')
                        + (fin.equity_eur != null ? ' · equity €' + Number(fin.equity_eur).toLocaleString('el-GR') : '')
                        + '</div>';
                }
                html += '<div class="ts-agent-item ' + (exp ? 'hypothesis' : 'context') + '" style="border:1px solid #e2e8f0;border-radius:10px;padding:10px;border-left-width:3px">'
                    + '<div style="display:flex;justify-content:space-between;gap:6px;align-items:flex-start">'
                    + '<div style="font-size:12px;font-weight:800;color:#0f172a">' + escapeHtml(c.title || '') + '</div>'
                    + '<span style="font-size:9px;color:#64748b">' + escapeHtml((c.domains || []).join(' · ')) + '</span></div>'
                    + triggerHtml
                    + (c.evidence_score != null
                        ? '<div style="font-size:10px;color:#64748b;margin-top:2px">Evidence: '
                          + Math.round(Number(c.evidence_score) * 100) + '% ? deterministic, not probability</div>'
                        : '')
                    + globalHtml
                    + (signalEntities ? '<div style="font-size:10px;color:#64748b;margin-top:2px">Signal entities:</div>' + signalEntities : '')
                    + exposure
                    + finHtml
                    + '<div style="font-size:11px;color:#64748b;margin-top:4px">' + escapeHtml(c.summary || '') + '</div>'
                    + '<div style="margin-top:5px">' + sources + '</div>'
                    + (c.action && c.action.href
                        ? '<a href="' + escapeHtml(c.action.href) + '" style="display:inline-block;margin-top:5px;font-size:11px;color:#0f766e;font-weight:700;text-decoration:underline">'
                          + escapeHtml(c.action.label || 'Άνοιξε') + ' →</a>'
                        : '')
                    + (c.card_id
                        ? '<div style="display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-top:6px">'
                          + '<button type="button" data-cross-feedback="useful" data-cross-card="' + escapeHtml(c.card_id) + '" style="font-size:10px;color:#047857;background:none;border:0;cursor:pointer">Χρήσιμο</button>'
                          + '<button type="button" data-cross-feedback="not" data-cross-card="' + escapeHtml(c.card_id) + '" style="font-size:10px;color:#be123c;background:none;border:0;cursor:pointer">Όχι</button>'
                          + '<button type="button" data-cross-feedback="action" data-cross-card="' + escapeHtml(c.card_id) + '" style="font-size:10px;color:#6d28d9;background:none;border:0;cursor:pointer">Το ανέλαβα</button>'
                          + '<select data-cross-outcome data-cross-card="' + escapeHtml(c.card_id) + '" style="font-size:10px;border:1px solid #cbd5e1;border-radius:4px;padding:1px 3px;color:#475569">'
                          + '<option value="">Έκβαση…</option><option value="won">Κερδίσαμε</option><option value="lost">Χάσαμε</option><option value="renewed">Ανανεώθηκε</option><option value="not_renewed">Δεν ανανεώθηκε</option><option value="no_bid">Δεν υποβλήθηκε</option><option value="no_action">Δεν έγινε</option></select>'
                          + '</div>'
                        : '')
                    + '</div>';
            });
            return html + '</div>';
        }

        function renderEvents(events) {
            if (!events || !events.length) {
                return '<p style="color:#64748b;text-align:center;padding:24px">Δεν υπάρχουν ενημερώσεις ακόμη.<br>Ο πράκτορας σου μιλάει μόνο όταν έχει κάτι να πει.</p>';
            }
            return events.map(function (ev) {
                var lvl = ['observation', 'context', 'hypothesis'].indexOf(ev.level) >= 0 ? ev.level : 'observation';
                var evidence = '';
                (ev.evidence || []).forEach(function (e) {
                    if (e.type === 'adam') {
                        evidence += '<a class="ts-agent-ev" href="https://cerpp.eprocurement.gov.gr/" target="_blank" rel="noopener">ΑΔΑΜ ' + escapeHtml(e.ref) + '</a> ';
                    } else if (e.type === 'url') {
                        evidence += '<a class="ts-agent-ev" href="' + escapeHtml(e.ref) + '" target="_blank" rel="noopener">πηγή</a> ';
                    }
                });
                var meta = '';
                if (ev.confidence != null) meta += ' · βεβαιότητα ' + Math.round(ev.confidence * 100) + '%';
                if (ev.horizon_days) meta += ' · ορίζοντας ' + ev.horizon_days + ' ημέρες';
                var when = '';
                try { when = new Date(ev.created_at).toLocaleString('el-GR', { day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit' }); } catch (e) {}
                var chartsHtml = '';
                (ev.charts || []).forEach(function (ch) { chartsHtml += sparkline(ch); });
                return '<div class="ts-agent-item ' + lvl + '">'
                    + '<div style="display:flex;justify-content:space-between;gap:8px">'
                    + '<span class="ts-agent-level">' + (LEVEL_LABELS[lvl] || lvl) + '</span>'
                    + '<span style="font-size:11px;color:#94a3b8">' + when + meta + '</span></div>'
                    + '<p style="font-size:14px;color:#0f172a;margin:6px 0 4px">' + escapeHtml(ev.text) + '</p>'
                    + (chartsHtml ? '<div>' + chartsHtml + '</div>' : '')
                    + '<div>' + evidence + '</div>'
                    + '</div>';
            }).join('');
        }

        var modal = null;
        function openModal() {
            var headers = { Authorization: 'Bearer ' + token };
            Promise.all([
                fetch('/api/agent/events?limit=30', { headers: headers }),
                fetch('/api/intel/cross-domain', { headers: headers })
            ]).then(function (responses) {
                return Promise.all(responses.map(function (r) {
                    return r.ok ? r.json() : null;
                }));
            }).then(function (results) {
                    var data = results[0] || { events: [], insights: [] };
                    var cross = results[1] || null;
                    modal = document.createElement('div');
                    modal.className = 'ts-agent-modal';
                    var insights = data.insights || [];
                    var tenderEvents = data.events || [];
                    var crossHtml = renderCrossDomain(cross);
                    var insightsHtml = insights.length
                        ? '<div style="padding:14px 20px 4px;font-size:12px;font-weight:800;color:#d97706;letter-spacing:.4px">🔮 ΠΡΟΒΛΕΨΕΙΣ & ΑΓΟΡΑ</div>'
                          + '<div style="padding:0 8px">' + renderEvents(insights) + '</div>'
                        : '';
                    var tendersHtml = tenderEvents.length
                        ? '<div style="padding:14px 20px 4px;font-size:12px;font-weight:800;color:#2563eb;letter-spacing:.4px">📄 ΔΙΑΓΩΝΙΣΜΟΙ & MATCHES</div>'
                          + '<div style="padding:0 8px">' + renderEvents(tenderEvents) + '</div>'
                        : '';
                    var bodyHtml = (crossHtml + insightsHtml + tendersHtml)
                        || '<p style="color:#64748b;text-align:center;padding:24px">Δεν υπάρχουν ενημερώσεις ακόμη.<br>Ο πράκτορας σου μιλάει μόνο όταν έχει κάτι να πει.</p>';
                    modal.innerHTML =
                        '<div class="ts-agent-panel">'
                        + '<div style="display:flex;justify-content:space-between;align-items:center;padding:16px 20px;border-bottom:1px solid #e2e8f0">'
                        + '<div><div style="font-weight:800;color:#0f172a;font-size:16px">🤖 Πράκτορας Πελάτη</div>'
                        + '<div style="font-size:11px;color:#94a3b8">Ενημέρωση (μπλε) · Πλαίσιο (γκρι) · Πρόβλεψη (πορτοκαλί)</div></div>'
                        + '<div style="display:flex;gap:8px;align-items:center">'
                        + '<a href="/api/agent/report.pdf" style="font-size:12px;color:#6366f1;text-decoration:none;border:1px solid #c7d2fe;border-radius:8px;padding:4px 10px">📄 PDF</a>'
                        + '<button id="ts-agent-close" style="border:none;background:none;font-size:20px;cursor:pointer;color:#64748b">✕</button></div></div>'
                        + '<div style="padding:8px 0">' + bodyHtml + '</div>'
                        + '</div>';
                    document.body.appendChild(modal);
                    modal.addEventListener('click', function (e) {
                        const btn = e.target.closest('[data-cross-feedback]');
                        if (btn) {
                            e.preventDefault();
                            const kind = btn.getAttribute('data-cross-feedback');
                            sendCrossFeedback(
                                btn.getAttribute('data-cross-card'),
                                kind === 'useful' ? true : (kind === 'not' ? false : null),
                                kind === 'action', btn);
                            return;
                        }
                        if (e.target === modal) closeModal();
                    });
                    modal.addEventListener('change', function (e) {
                        const sel = e.target.closest('[data-cross-outcome]');
                        if (sel) sendCrossOutcome(
                            sel.getAttribute('data-cross-card'), sel.value, sel);
                    });
                    document.getElementById('ts-agent-close').addEventListener('click', closeModal);
                })
                .catch(function () {});
        }
        function closeModal() {
            if (modal) { modal.remove(); modal = null; }
            fetch('/api/agent/events/seen', { method: 'POST', headers: { Authorization: 'Bearer ' + token } })
                .catch(function () {});
            updateCount(0);
        }
        function updateCount(n) {
            var el = document.getElementById('ts-agent-count');
            if (!el) return;
            el.style.display = n > 0 ? 'flex' : 'none';
            el.textContent = n > 99 ? '99+' : String(n);
        }

        bell.addEventListener('click', openModal);

        function poll() {
            fetch('/api/agent/events?limit=1', { headers: { Authorization: 'Bearer ' + token } })
                .then(function (r) { return r.ok ? r.json() : null; })
                .then(function (d) { if (d && typeof d.unseen === 'number') updateCount(d.unseen); })
                .catch(function () {});
        }
        poll();
        setInterval(poll, 60000);
    }

    /* Live data-status badge (sidebar) — /api/public/status → dot + label. */
    var _DS_LABELS = { ok: 'Δεδομένα εντάξει', degraded: 'Υποβάθμιση',
                       stale: 'Καθυστέρηση', unknown: 'Άγνωστο' };
    var _DS_COLORS = { ok: '#22c55e', degraded: '#f59e0b',
                       stale: '#ef4444', unknown: '#64748b' };
    function _tsMountDataStatus() {
        var el = document.getElementById('ts-data-status');
        var dot = document.getElementById('ts-ds-dot');
        var text = document.getElementById('ts-ds-text');
        if (!el || !dot) return;
        fetch('/api/public/status')
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (d) {
                if (!d) return;
                var state = _DS_LABELS[d.status] ? d.status : 'unknown';
                dot.style.background = _DS_COLORS[state];
                if (text) text.textContent = _DS_LABELS[state];
                el.title = 'Live status δεδομένων · ' + _DS_LABELS[state] +
                    (typeof d.pending_backlog === 'number'
                        ? ' · backlog ' + d.pending_backlog : '');
            })
            .catch(function () {});
    }

    function boot() {
        var header = document.querySelector('header');
        if (!header || !isAppHeader(header)) return;
        header.remove();
        stylesheet();
        // Role-aware sidebar: ο δημόσιος φορέας βλέπει ΜΟΝΟ τον δικό του
        // κόσμο — ποτέ τα προμηθευτικά links (Opportunities/Matches/…).
        var meRole = null;
        var meIsAdmin = false;
        var meFeatures = null;
        var meOrgRole = null;
        var meSegment = null;
        var meOrg = null;
        try {
            var cached = localStorage.getItem('ts_me_cache');
            var now = Date.now();
            var curTok = localStorage.getItem('ts_token') || '';
            if (cached) {
                var parsed = JSON.parse(cached);
                // ΔΕΣΜΕΥΣΗ ΜΕ ΤΟ ΤΡΕΧΟΝ TOKEN: cache άλλου χρήστη → ΑΓΝΟΗΣΕ
                // (incident 6/10: μπες με άλλο χρήστη <5' → έβλεπες sidebar
                // του προηγούμενου!)
                if (parsed.tok === curTok.slice(-12)
                        && parsed.t && now - parsed.t < 300000) {
                    meRole = parsed.me ? parsed.me.role : null;
                    meIsAdmin = !!(parsed.me && parsed.me.is_admin);
                    meFeatures = parsed.me && Array.isArray(parsed.me.features) ? parsed.me.features : null;
                meOrgRole = parsed.me && parsed.me.org_role ? parsed.me.org_role : null;
                    meSegment = parsed.me ? (parsed.me.segment || 'supplier') : null;
                    meOrg = parsed.me ? (parsed.me.organization || null) : null;
                }
            }
        } catch (e) { /* ignore */ }
        function render(role, isAdmin, features, segment, org, orgRole) {
            IS_ADMIN = !!isAdmin;
            FEATURES = Array.isArray(features) ? features : null;
            ORG_SECTIONS = (orgRole && ROLE_SECTIONS.hasOwnProperty(orgRole)) ? ROLE_SECTIONS[orgRole] : null;
            document.body.insertAdjacentHTML('afterbegin', sidebarHtml(role || 'supplier', IS_ADMIN, segment || 'supplier', org));
        if (typeof _tsMountDataStatus === 'function') setTimeout(_tsMountDataStatus, 0);
            document.body.classList.add('ts-sidebar-layout');
            setActive();
            bindEvents();
            loadBadges();
            if ((role || 'supplier') !== 'public_authority' && segment !== 'institution') showNavNotice();
            window.addEventListener('popstate', setActive);
            if (segment !== 'institution') agentWidget(role || 'supplier');
        }
        if (meRole != null) {
            render(meRole, meIsAdmin, meFeatures, meSegment, meOrg, meOrgRole);
            return;
        }
        var token = localStorage.getItem('ts_token');
        if (!token) { render(null, false, null, null, null); return; }
        fetch('/api/auth/me', { headers: { Authorization: 'Bearer ' + token }, cache: 'no-store' })
            .then(function (r) { return r.ok ? r.json() : null; })
            .then(function (data) {
                if (data) {
                    localStorage.setItem('ts_me_cache', JSON.stringify({ t: Date.now(), tok: token.slice(-12), me: { is_admin: !!data.is_admin, role: data.role || 'supplier', features: data.features || [], segment: data.segment || 'supplier', organization: data.organization || null, org_role: data.org_role || null } }));
                    render(data.role, data.is_admin, data.features, data.segment, data.organization || null, data.org_role || null);
                } else {
                    render(null, false, null, null, null);
                }
            })
            .catch(function () { render(null, false, null, null, null); });
    }

    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', boot);
    } else {
        boot();
    }
})();

/* Jarvis panel loader: one persistent graph-backed assistant on app pages. */
(function () {
    'use strict';
    if (window.__TS_KALCHAS_PANEL__) return;
    function load() {
        if (document.getElementById('ts-kalchas-script')) return;
        var script = document.createElement('script');
        script.id = 'ts-kalchas-script';
        script.src = '/static/js/kalchas_panel.js?v=20261102-graph9';
        document.body.appendChild(script);
    }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', load);
    } else {
        load();
    }
})();
