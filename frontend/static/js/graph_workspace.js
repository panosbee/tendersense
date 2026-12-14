/* Graph Workspace — bounded ego view with type clusters. */
(function () {
    'use strict';

    var network = null;
    var nodesDS = null;
    var edgesDS = null;
    var current = null;
    var selected = null;
    var focus = '';
    var viewMode = 'clusters';
    var expandedTypes = {};
    var visibleNodes = [];
    var activeRouteNodes = {};
    var activeRouteEdges = {};
    var routePaths = [];
    var backStack = [];

    function el(id) { return document.getElementById(id); }
    function esc(value) {
        return String(value == null ? '' : value)
            .replace(/&/g, '&amp;').replace(/</g, '&lt;')
            .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
    }
    function truncate(value, n) {
        var text = String(value == null ? '' : value);
        return text.length > n ? text.slice(0, n - 1) + '…' : text;
    }
    function typeColor(type) {
        return {
            company: '#4338ca', authority: '#0f172a', tender: '#059669',
            award: '#047857', contract: '#0d9488', cpv: '#7c3aed',
            project: '#2563eb', signal: '#d97706', match: '#059669', entity: '#64748b',
            person: '#be123c', document: '#64748b', org: '#334155',
            cluster: '#64748b',
        }[type] || '#64748b';
    }
    function typeLabel(type) {
        return {
            company: 'Εταιρείες', authority: 'Φορείς', tender: 'Διαγωνισμοί',
            award: 'Αναθέσεις', contract: 'Συμβάσεις', cpv: 'CPV',
            project: 'Έργα', signal: 'Σήματα', entity: 'Entities',
            person: 'Πρόσωπα', org: 'Οργανισμοί',
        }[type] || type || 'Άλλα';
    }
    function isDashed(edge) {
        return ['hypothesis', 'inferred', 'predicted'].indexOf(
            String(edge.status || '')) >= 0;
    }
    function edgeColor(edge) {
        if (isDashed(edge)) return '#d97706';
        if (String(edge.source_tier || '') === 'D') return '#94a3b8';
        return '#2563eb';
    }
    function edgeKey(edge) {
        return String(edge.src || '') + '|' + String(edge.relation || '') + '|' + String(edge.dst || '');
    }
    function activeEdge(edge) { return !!activeRouteEdges[edgeKey(edge)]; }
    function activeNode(id) { return !!activeRouteNodes[id]; }
    function hasActiveRoute() { return Object.keys(activeRouteEdges).length > 0; }
    function setStats(text, warning) {
        el('gw-stats').textContent = text;
        var box = el('gw-warning');
        if (warning) {
            box.textContent = warning;
            box.classList.remove('hidden');
        } else {
            box.classList.add('hidden');
        }
    }

    function focusNode() {
        if (!current) return null;
        return (current.nodes || []).find(function (n) { return n.id === focus; }) || null;
    }

    function buildGraph() {
        var data = current || { nodes: [], edges: [] };
        var f = focusNode();
        if (!f) return { nodes: data.nodes || [], edges: data.edges || [] };
        if (viewMode === 'details') {
            return { nodes: data.nodes || [], edges: data.edges || [] };
        }

        var neighbors = (data.nodes || []).filter(function (node) {
            return node.id !== focus;
        });
        if (neighbors.length <= 12) {
            return { nodes: data.nodes || [], edges: data.edges || [] };
        }

        var byType = {};
        neighbors.forEach(function (node) {
            var type = node.type || 'entity';
            if (!byType[type]) byType[type] = [];
            byType[type].push(node);
        });

        var nodes = [f];
        var edges = [];
        var included = {};
        included[focus] = true;
        function addMember(node) {
            if (included[node.id]) return;
            included[node.id] = true;
            nodes.push(node);
        }
        Object.keys(byType).forEach(function (type) {
            var members = byType[type];
            if (expandedTypes[type] || members.length <= 4) {
                members.forEach(addMember);
            } else {
                var id = 'cluster:' + type;
                included[id] = true;
                nodes.push({
                    id: id,
                    label: typeLabel(type) + ' (' + members.length + ')',
                    type: 'cluster',
                    degree: members.length,
                    is_focus: false,
                    cluster_type: type,
                    cluster_count: members.length,
                });
                edges.push({
                    id: 'cluster-edge:' + type,
                    src: focus,
                    dst: id,
                    relation: 'RELATIONS',
                    status: members.some(isDashed) ? 'hypothesis' : 'observed',
                    source_tier: members.some(isDashed) ? 'C' : 'A',
                    _cluster: true,
                    _count: members.length,
                });
            }
        });

        (data.edges || []).forEach(function (edge) {
            if (included[edge.src] && included[edge.dst]
                    && (edge.src === focus || edge.dst === focus
                        || viewMode === 'details')) {
                edges.push(edge);
            }
        });

        return { nodes: nodes, edges: edges };
    }

    function nodeView(node) {
        var cluster = node.type === 'cluster';
        var isFocus = node.id === focus;
        return {
            id: node.id,
            label: truncate(node.label || node.id, cluster ? 24 : 24),
            title: node.label || node.id,
            group: node.type,
            shape: 'dot',
            size: isFocus ? 30 : (cluster ? 24 : Math.max(9, Math.min(24, 10 + Number(node.degree || 0) * 1.3))) + (activeNode(node.id) ? 5 : 0),
            color: {
                background: hasActiveRoute() && !activeNode(node.id) ? '#e2e8f0' : typeColor(node.type),
                border: activeNode(node.id) ? '#dc2626' : (isFocus ? '#f59e0b' : '#ffffff'),
                highlight: { background: '#f59e0b', border: '#ffffff' },
            },
            font: { color: hasActiveRoute() && !activeNode(node.id) ? '#94a3b8' : '#1e293b', size: isFocus ? 12 : (cluster ? 11 : 9), face: 'ui-sans-serif' },
            borderWidth: isFocus ? 4 : (cluster ? 3 : 1.5),
            raw: node,
        };
    }

    function edgeView(edge, index) {
        var dashed = isDashed(edge);
        var cluster = Boolean(edge._cluster);
        return {
            id: 'e:' + index,
            from: edge.src,
            to: edge.dst,
            label: cluster ? '' : (current.mode === 'matches' ? '' : (edge.relation === 'HAS_MATCH' ? '' : (edge.relation || ''))),
            title: cluster
                ? (edge._count + ' σχέσεις')
                : ((edge.relation || '') + ' · ' + (edge.status || '') +
                   ' · tier ' + (edge.source_tier || '?') +
                   (edge.source ? '\n' + edge.source : '')),
            arrows: 'to',
            color: { color: activeEdge(edge) ? '#dc2626' : (hasActiveRoute() ? '#cbd5e1' : (cluster ? '#94a3b8' : edgeColor(edge))), highlight: '#f59e0b' },
            dashes: dashed && !cluster,
            width: activeEdge(edge) ? 3.6 : (hasActiveRoute() ? 0.7 : (cluster ? 2 : (dashed ? 1.3 : 1.8))),
            font: { size: 8, color: '#64748b', strokeWidth: 3, strokeColor: '#f8fafc' },
            raw: edge,
        };
    }

    function renderGraph() {
        if (!current) return;
        var graph = buildGraph();
        visibleNodes = graph.nodes;
        nodesDS = new vis.DataSet(graph.nodes.map(nodeView));
        edgesDS = new vis.DataSet(graph.edges.map(edgeView));
        var container = el('gw-canvas');
        var options = {
            nodes: { shape: 'dot', borderWidth: 1.5 },
            edges: { smooth: { enabled: true, type: 'continuous' }, selectionWidth: 2 },
            physics: {
                enabled: true,
                solver: 'forceAtlas2Based',
                forceAtlas2Based: {
                    gravitationalConstant: -45,
                    centralGravity: 0.01,
                    springLength: 110,
                    springConstant: 0.08,
                    damping: 0.45,
                    avoidOverlap: 0.5,
                },
                stabilization: { enabled: true, iterations: 220, fit: true },
            },
            interaction: { hover: true, tooltipDelay: 120, zoomView: true, dragView: true },
            layout: { improvedLayout: true },
        };
        if (network) network.destroy();
        network = new vis.Network(container, { nodes: nodesDS, edges: edgesDS }, options);
        network.on('click', function (params) {
            if (params.nodes && params.nodes.length) selectNode(params.nodes[0]);
            else clearNode();
        });
        network.on('doubleClick', function (params) {
            if (params.nodes && params.nodes.length) {
                var node = findNode(params.nodes[0]);
                if (current && current.mode === 'overview' && node && node.type) drillType(node.type);
                else if (node && node.type === 'cluster') expandCluster(node.cluster_type);
                else if (node) navigateFocus(node.id);
            }
        });
        renderLegend(graph.nodes);
        var truncated = current.truncated ? ' · truncated' : '';
        setStats(
            graph.nodes.length + ' visible nodes · ' + graph.edges.length + ' edges · ' + current.lens + truncated,
            current.truncated ? 'Υπάρχουν κι άλλα στη γειτονιά. Άνοιξε cluster ή πήγαινε σε κόμβο για συνέχεια.' : ''
        );
        el('gw-focus').value = focus || '';
    }

    function renderLegend(nodes) {
        var box = el('gw-legend');
        if (!box) return;
        var seen = {};
        var html = '';
        (nodes || []).forEach(function (node) {
            var type = node.type || 'entity';
            if (seen[type]) return;
            seen[type] = true;
            html += '<div><span class="inline-block w-3 h-3 rounded-full mr-1" style="background:' +
                typeColor(type) + '"></span>' + esc(typeLabel(type)) + '</div>';
        });
        html += '<div class="pt-1"><span class="font-mono text-blue-600">solid</span> verified</div>' +
            '<div><span class="font-mono text-amber-600">dashed</span> hypothesis / inferred</div>';
        box.innerHTML = html;
    }

    function findNode(id) {
        return visibleNodes.find(function (n) { return n.id === id; });
    }

    function pushBack() {
        if (!current) return;
        backStack.push({
            current: current,
            focus: focus,
            viewMode: viewMode,
            expandedTypes: Object.assign({}, expandedTypes),
        });
        if (backStack.length > 40) backStack.shift();
    }

    function navigateFocus(next) {
        if (!next || next === focus) return;
        pushBack();
        focus = next;
        load(focus);
    }

    async function expandNode(node) {
        if (!node || !current || !node.id) return;
        pushBack();
        setStats('Επέκταση γειτόνων για ' + (node.label || node.id) + '…', '');
        try {
            var qs = new URLSearchParams({
                focus: node.id,
                depth: '1',
                limit: '80',
                lens: el('gw-lens').value || 'all',
            });
            var data = await tsApi('/api/graph/unified/viewport?' + qs.toString());
            var nodeMap = {};
            var edgesMap = {};
            (current.nodes || []).forEach(function (item) { nodeMap[item.id] = item; });
            (data.nodes || []).forEach(function (item) { nodeMap[item.id] = item; });
            (current.edges || []).forEach(function (edge) { edgesMap[edgeKey(edge)] = edge; });
            (data.edges || []).forEach(function (edge) { edgesMap[edgeKey(edge)] = edge; });
            current = {
                mode: 'expanded',
                nodes: Object.keys(nodeMap).map(function (key) { return nodeMap[key]; }),
                edges: Object.keys(edgesMap).map(function (key) { return edgesMap[key]; }),
                lens: current.lens,
                truncated: false,
            };
            viewMode = 'details';
            expandedTypes = {};
            renderGraph();
            setStats(current.nodes.length + ' nodes · ' + current.edges.length + ' edges · expanded',
                'Ο γράφος επεκτάθηκε γύρω από τον κόμβο χωρίς να χαθεί το προηγούμενο context.');
            setTimeout(function () {
                if (network) network.fit({ nodes: [node.id], animation: { duration: 500 } });
            }, 250);
        } catch (e) {
            setStats('Αποτυχία επέκτασης', e.message || 'expand error');
        }
    }

    function goBack() {
        var snapshot = backStack.pop();
        if (!snapshot) {
            if (current && current.mode !== 'overview') loadOverview();
            return;
        }
        current = snapshot.current;
        focus = snapshot.focus;
        viewMode = snapshot.viewMode;
        expandedTypes = snapshot.expandedTypes || {};
        activeRouteNodes = {};
        activeRouteEdges = {};
        clearNode();
        if (current) renderGraph();
        else load(focus);
    }

    function expandCluster(type) {
        if (!type) return;
        expandedTypes[type] = true;
        renderGraph();
        clearNode();
    }

    async function drillType(type) {
        if (!type) return;
        setStats('Φόρτωση top ' + type + '…', '');
        try {
            var data = await tsApi('/api/graph/unified/clusters/' + encodeURIComponent(type) + '?limit=30');
            var nodes = data.nodes || [];
            var center = {
                id: 'type:' + type,
                label: data.label || type,
                type: type,
                degree: nodes.length,
                is_focus: true,
            };
            var edges = nodes.map(function (node, index) {
                return {
                    id: 'drill:' + index,
                    src: center.id,
                    dst: node.id,
                    relation: 'TOP',
                    count: node.count || 0,
                    status: 'observed',
                    source_tier: 'A',
                };
            });
            pushBack();
            current = {
                mode: 'type',
                nodes: [center].concat(nodes),
                edges: edges,
                lens: 'drill',
                truncated: data.truncated,
            };
            focus = '';
            el('gw-focus').value = '';
            viewMode = 'details';
            expandedTypes = {};
            activeRouteNodes = {};
            activeRouteEdges = {};
            renderGraph();
            setStats('Top ' + (data.label || type) + ' · ' + nodes.length + ' nodes' +
                (data.truncated ? ' · truncated' : ''),
                'Drilldown: πάτησε έναν κόμβο για focus και πραγματικό evidence viewport.');
        } catch (e) {
            setStats('Αποτυχία drilldown', e.message || 'type error');
        }
    }

    async function loadMatchEvidence(node) {
        var box = el('gw-node-evidence');
        if (!box || !node || node.type !== 'match') return;
        box.classList.remove('hidden');
        box.innerHTML = '<div class="text-slate-400">Φορτώνω award evidence…</div>';
        try {
            var data = await tsApi('/api/graph/unified/match-evidence?match_id=' +
                encodeURIComponent(String(node.id).replace(/^match:/, '')));
            if (!selected || selected.id !== node.id) return;
            var auth = data.authority_awards || {};
            var mine = data.company_awards || {};
            function money(value) {
                if (value == null || !Number.isFinite(Number(value))) return '—';
                return '€' + Number(value).toLocaleString('el-GR', { maximumFractionDigits: 0 });
            }
            function date(value) { return value ? String(value).slice(0, 10) : '—'; }
            var authRows = (auth.recent || []).map(function (row) {
                return '<div class="mt-1 leading-snug"><b>' +
                    esc(String(row.contractor || '—').slice(0, 42)) + '</b> · ' +
                    money(row.amount_eur) + ' · ' + date(row.date) +
                    '<div class="opacity-70">' + esc(String(row.title || '').slice(0, 74)) + '</div></div>';
            }).join('');
            var mineRows = (mine.recent || []).map(function (row) {
                return '<div class="mt-1 leading-snug">' + esc(String(row.subject || '').slice(0, 74)) +
                    ' · ' + money(row.amount_eur) + ' · ' + date(row.date) + '</div>';
            }).join('');
            box.innerHTML =
                '<div class="font-bold text-slate-800">Award evidence</div>' +
                '<div class="mt-1">Φορέας: <b>' + esc(data.authority || '—') + '</b> · ' +
                (auth.count || 0) + ' κατακυρώσεις</div>' +
                (authRows || '<div class="text-slate-400 mt-1">Δεν βρέθηκαν κατακυρώσεις για τον φορέα.</div>') +
                '<div class="mt-2 pt-2 border-t border-slate-200">Η εταιρεία σου: <b>' +
                (mine.count || 0) + '</b> καταγεγραμμένες αναθέσεις</div>' +
                (mineRows || '<div class="text-slate-400 mt-1">Καμία καταγεγραμμένη ανάθεση.</div>') +
                '<div class="text-[10px] text-slate-400 mt-2">' + esc(data.note || '') + '</div>';
        } catch (e) {
            if (!selected || selected.id !== node.id) return;
            box.innerHTML = '<div class="text-rose-700">Αποτυχία award evidence.</div>';
        }
    }

    function selectNode(id) {
        var node = findNode(id);
        if (!node) return;
        selected = node;
        el('gw-node-title').textContent = node.label || node.id;
        var drillButton = el('gw-drill-type');
        if (drillButton) {
            drillButton.classList.toggle('hidden', !(current && current.mode === 'overview' && node.type));
        }
        var isMatch = node.type === 'match';
        if (el('gw-focus-node')) {
            el('gw-focus-node').classList.toggle('hidden', isMatch);
        }
        if (el('gw-expand-node')) {
            el('gw-expand-node').classList.toggle('hidden', isMatch || node.type === 'cluster' || (current && current.mode === 'overview'));
        }
        if (el('gw-match-route')) {
            el('gw-match-route').classList.toggle('hidden', !isMatch);
        }
        if (el('gw-match-path')) {
            el('gw-match-path').classList.toggle('hidden', !isMatch);
        }
        if (node.type === 'cluster') {
            el('gw-node-meta').textContent = node.cluster_count + ' ' + typeLabel(node.cluster_type) + ' · πάτησε για άνοιγμα';
            el('gw-node-actions').classList.remove('hidden');
            el('gw-node-actions').classList.add('flex');
            el('gw-node-edges').innerHTML = '<button id="gw-expand-cluster" class="w-full bg-indigo-50 border border-indigo-200 text-indigo-700 rounded-lg px-2 py-2 text-xs font-semibold">Άνοιξε το cluster</button>';
            el('gw-expand-cluster').addEventListener('click', function () {
                expandCluster(node.cluster_type);
            });
            if (network) network.selectNodes([id]);
            return;
        }
        var metaText = (node.type || 'entity') + ' · degree ' + (node.degree || 0);
        if (node.description) metaText += '\n' + node.description;
        if (node.source) metaText += '\nΠηγή: ' + node.source;
        metaText += '\nID: ' + node.id;
        el('gw-node-meta').textContent = metaText;
        var reasons = node.reasons || [];
        if (reasons.length) {
            el('gw-node-reasons').innerHTML = '<div class="font-bold mb-1">Γιατί ταιριάζει</div>' +
                reasons.map(function (reason) {
                    return '<div class="mt-1 leading-snug">· ' + esc(reason) + '</div>';
                }).join('');
            el('gw-node-reasons').classList.remove('hidden');
        } else {
            el('gw-node-reasons').classList.add('hidden');
            el('gw-node-reasons').innerHTML = '';
        }
        if (node.type === 'match') loadMatchEvidence(node);
        else if (el('gw-node-evidence')) {
            el('gw-node-evidence').classList.add('hidden');
            el('gw-node-evidence').innerHTML = '';
        }
        el('gw-node-actions').classList.remove('hidden');
        el('gw-node-actions').classList.add('flex');
        var edges = (current.edges || []).filter(function (e) {
            return e.src === id || e.dst === id;
        });
        var byId = {};
        (current.nodes || []).forEach(function (n) { byId[n.id] = n; });
        var relLabels = {
            HAS_MATCH: 'Match', MATCHES_TENDER: 'Ταίριασμα',
            PUBLISHED_BY: 'Φορέας', ISSUES: 'Φορέας', SUPPLIES: 'Προμηθευτής',
            OWNED_BY: 'Ιδιοκτησία', BUYER_OF: 'Αγοραστής'
        };
        el('gw-node-edges').innerHTML = edges.slice(0, 30).map(function (e) {
            var otherId = e.src === id ? e.dst : e.src;
            var otherNode = byId[otherId];
            var other = otherNode && otherNode.label ? otherNode.label : otherId;
            var dir = e.src === id ? '→' : '←';
            var rel = relLabels[e.relation] || e.relation || '';
            return '<div class="border-t border-slate-100 py-1.5">' +
                '<div class="text-[10px] text-slate-700 break-words">' +
                dir + ' ' + esc(rel) + ' · ' + esc(String(other).slice(0, 54)) + '</div>' +
                '<div class="text-[10px] ' + (isDashed(e) ? 'text-amber-700' : 'text-slate-400') + '">' +
                esc(e.status || '') + ' · tier ' + esc(e.source_tier || '?') +
                (e.source ? ' · ' + esc(e.source) : '') + '</div></div>';
        }).join('') || '<div class="text-slate-400">Καμία άμεση σχέση στο viewport.</div>';
        if (network) network.selectNodes([id]);
    }

    function clearNode() {
        selected = null;
        el('gw-node-title').textContent = 'Κάνε κλικ σε κόμβο';
        el('gw-node-meta').textContent = '—';
        if (el('gw-node-reasons')) {
            el('gw-node-reasons').classList.add('hidden');
            el('gw-node-reasons').innerHTML = '';
        }
        if (el('gw-node-evidence')) {
            el('gw-node-evidence').classList.add('hidden');
            el('gw-node-evidence').innerHTML = '';
        }
        el('gw-node-actions').classList.add('hidden');
        el('gw-node-actions').classList.remove('flex');
        if (el('gw-drill-type')) el('gw-drill-type').classList.add('hidden');
        el('gw-node-edges').innerHTML = '';
    }

    async function resolveInitialFocus() {
        var params = new URLSearchParams(location.search);
        var q = params.get('focus');
        if (q) return q;
        try {
            var me = await tsApi('/api/auth/me');
            if (me && me.vat_number) return 'company:' + me.vat_number;
        } catch (e) { /* login handles */ }
        return '';
    }

    async function load(nextFocus) {
        var token = localStorage.getItem('ts_token');
        if (!token) { location.href = '/login'; return; }
        focus = (nextFocus || focus || el('gw-focus').value || '').trim();
        focus = await resolveGraphName(focus);
        if (!focus) {
            setStats('Δώσε canonical entity για να ανοίξει γειτονιά.', '');
            return;
        }
        expandedTypes = {};
        activeRouteNodes = {};
        activeRouteEdges = {};
        routePaths = [];
        if (el('gw-route-list')) el('gw-route-list').innerHTML = '';
        var lens = el('gw-lens').value || 'verified';
        var depth = Number(el('gw-depth').value) || 1;
        setStats('Φόρτωση γειτονιάς…', '');
        try {
            var qs = new URLSearchParams({ focus: focus, depth: String(depth), limit: '120', lens: lens });
            var data = await tsApi('/api/graph/unified/viewport?' + qs.toString());
            data.mode = 'viewport';
            current = data;
            renderGraph();
            var fNode = focusNode();
            if (fNode) selectNode(fNode.id);
        } catch (e) {
            setStats('Αποτυχία φόρτωσης', e.message || 'graph error');
        }
    }

    function typeFromId(id) {
        return String(id || '').split(':', 1)[0] || 'entity';
    }

    function ensureRoute(route) {
        if (!current) return;
        var known = {};
        (current.nodes || []).forEach(function (node) { known[node.id] = true; });
        (route.nodes || []).forEach(function (id) {
            if (known[id]) return;
            known[id] = true;
            current.nodes.push({
                id: id,
                label: id.split(':').slice(1).join(':').replace(/_/g, ' '),
                type: typeFromId(id),
                degree: 0,
                is_focus: id === focus,
            });
        });
        var knownEdges = {};
        (current.edges || []).forEach(function (edge) { knownEdges[edgeKey(edge)] = true; });
        (route.edges || []).forEach(function (edge) {
            if (!knownEdges[edgeKey(edge)]) {
                current.edges.push(edge);
                knownEdges[edgeKey(edge)] = true;
            }
        });
    }

    function clearRoute() {
        activeRouteNodes = {};
        activeRouteEdges = {};
        if (current) renderGraph();
    }

    function routeKindLabel(kind) {
        return {
            verified: 'Verified', probable: 'Probable',
            speculative: 'Speculative', unverified: 'Unverified',
        }[kind] || kind;
    }

    function renderRouteList(data) {
        routePaths = data.paths || [];
        var box = el('gw-route-list');
        var html = '';
        if (!routePaths.length) {
            html += '<div class="text-amber-700">Δεν βρέθηκε διαδρομή έως ' +
                (data.max_hops || '?') + ' hops.</div>';
        } else {
            html += routePaths.map(function (route, index) {
                var cls = route.kind === 'verified' ? 'border-emerald-300 bg-emerald-50 text-emerald-800'
                    : route.kind === 'speculative' ? 'border-amber-300 bg-amber-50 text-amber-800'
                    : 'border-slate-200 bg-slate-50 text-slate-700';
                return '<button type="button" data-route-index="' + index + '" class="w-full text-left border ' + cls +
                    ' rounded-lg px-2 py-1.5">' +
                    '<b>#' + (route.rank || index + 1) + ' ' + routeKindLabel(route.kind) + '</b> · ' +
                    route.hops + ' hops · score ' + route.score +
                    '<div class="opacity-70">' + route.verified_edges + ' verified · ' +
                    route.hypothesis_edges + ' hypotheses</div></button>';
            }).join('');
        }
        (data.dead_ends || []).forEach(function (end) {
            html += '<div class="border border-rose-200 bg-rose-50 text-rose-800 rounded-lg px-2 py-1.5">' +
                '<b>Dead end</b> · ' + esc(end.detail || end.reason) + '</div>';
        });
        (data.unlock_actions || []).forEach(function (action, index) {
            html += '<button type="button" data-unlock-index="' + index +
                '" class="w-full text-left border border-indigo-200 bg-indigo-50 text-indigo-800 rounded-lg px-2 py-1.5">' +
                '<b>Unlock</b> · ' + esc(action.label || action.kind) +
                '<div class="opacity-70">' + esc(action.detail || '') + '</div></button>';
        });
        box.innerHTML = html;
        box.querySelectorAll('[data-route-index]').forEach(function (button) {
            button.addEventListener('click', function () {
                showRoute(routePaths[Number(button.getAttribute('data-route-index'))]);
            });
        });
        var unlocks = data.unlock_actions || [];
        box.querySelectorAll('[data-unlock-index]').forEach(function (button) {
            button.addEventListener('click', function () {
                var action = unlocks[Number(button.getAttribute('data-unlock-index'))];
                ask('Τι χρειάζεται για να ξεκλειδώσω αυτό: ' +
                    (action.label || action.kind) + '. ' + (action.detail || ''));
            });
        });
    }

    async function resolveGraphName(value) {
        var text = String(value || '').trim();
        if (!text || /^[a-z]+:/i.test(text)) return text;
        try {
            var data = await tsApi('/api/graph/unified/resolve?q=' +
                encodeURIComponent(text) + '&limit=5');
            var nodes = data.nodes || [];
            if (nodes.length) return nodes[0].id;
        } catch (e) { /* leave original */ }
        return text;
    }

    async function findRoutes() {
        var dst = await resolveGraphName(el('gw-path-dst').value || '');
        if (dst) el('gw-path-dst').value = dst;
        if (!focus || !dst) {
            setStats('Χρειάζεται focus και προορισμός για Labyrinth.', '');
            return;
        }
        setStats('Ψάχνω deterministic διαδρομές…', '');
        try {
            var qs = new URLSearchParams({ src: focus, dst: dst, max_hops: '3', limit: '5' });
            var data = await tsApi('/api/graph/unified/routes?' + qs.toString());
            renderRouteList(data);
            setStats(data.found ? 'Διαδρομές: ' + data.paths.length : 'Καμία διαδρομή έως 3 hops.',
                     data.found ? 'Πάτησε μια διαδρομή για να φωτιστεί. Dashed = υπόθεση, όχι γεγονός.' : '');
        } catch (e) {
            setStats('Αποτυχία εύρεσης διαδρομών', e.message || 'route error');
        }
    }

    function showMatchRoute() {
        if (!selected || selected.type !== 'match' || !current) return;
        var authority = selected.authority_id;
        var ids = [focus, selected.id, authority].filter(Boolean);
        activeRouteNodes = {};
        activeRouteEdges = {};
        ids.forEach(function (id) { activeRouteNodes[id] = true; });
        (current.edges || []).forEach(function (edge) {
            if ((ids.indexOf(edge.src) !== -1) && (ids.indexOf(edge.dst) !== -1)) {
                activeRouteEdges[edgeKey(edge)] = true;
            }
        });
        renderGraph();
        var box = el('gw-route-list');
        if (box) {
            var details = box.closest('details');
            if (details) details.open = true;
            box.innerHTML = '<div class="border border-sky-200 bg-sky-50 text-sky-900 rounded-lg px-2 py-1.5">' +
                '<b>Match path</b><br>' +
                esc((findNode(focus) && findNode(focus).label) || focus || 'Εταιρεία') +
                ' → score ' + esc(selected.description || '') +
                ' → ' + esc(selected.authority || authority || 'Φορέας') +
                '<div class="opacity-70 mt-1">Compatibility path, όχι εγγύηση νίκης. Το verified evidence είναι στον φορέα.</div></div>';
        }
        setStats('Match path · ' + (selected.label || selected.id),
            'Δείχνω εταιρεία → match → φορέα. Πάτησε «Πώς θα το πάρω;» για πλάνο.');
    }

    function showRoute(route) {
        if (!route || !current) return;
        ensureRoute(route);
        activeRouteNodes = {};
        activeRouteEdges = {};
        (route.nodes || []).forEach(function (id) { activeRouteNodes[id] = true; });
        (route.edges || []).forEach(function (edge) { activeRouteEdges[edgeKey(edge)] = true; });
        viewMode = 'details';
        el('gw-view').value = 'details';
        expandedTypes = {};
        renderGraph();
        setStats('Διαδρομή: ' + routeKindLabel(route.kind) + ' · ' + route.hops +
                 ' hops · ' + route.verified_edges + ' verified / ' +
                 route.hypothesis_edges + ' hypotheses',
                 route.kind === 'speculative'
                     ? 'Η διαδρομή περιέχει υποθέσεις — χρειάζεται evidence πριν τη χρησιμοποιήσεις ως γεγονός.'
                     : '');
        setTimeout(function () {
            if (network) network.fit({ nodes: route.nodes, animation: { duration: 500 } });
        }, 250);
    }

    function showGenesis() {
        var box = el('gw-genesis');
        if (!box) return;
        box.classList.remove('hidden');
        box.style.display = 'flex';
        var vat = String(focus || '').replace(/^company:/, '').replace(/\D/g, '');
        el('gw-genesis-vat').value = vat.length === 9 ? vat : '';
        el('gw-genesis-error').classList.add('hidden');
        el('gw-genesis-vat').focus();
    }

    function closeGenesis() {
        var box = el('gw-genesis');
        if (box) box.style.display = 'none';
    }

    async function runGenesis() {
        var vat = String(el('gw-genesis-vat').value || '').replace(/\D/g, '');
        var error = el('gw-genesis-error');
        var result = el('gw-genesis-result');
        if (vat.length !== 9) {
            error.textContent = 'Χρειάζεται 9ψήφιο ΑΦΜ.';
            error.classList.remove('hidden');
            return;
        }
        error.classList.add('hidden');
        result.classList.remove('hidden');
        result.innerHTML = '<div class="text-xs text-slate-500">Χτίζω τον κόμβο από ΓΕΜΗ + δημόσιο γράφο…</div>';
        try {
            var data = await tsApi('/api/graph/unified/genesis?vat=' + encodeURIComponent(vat));
            if (!data.ok) {
                result.classList.add('hidden');
                error.textContent = data.error === 'not_found'
                    ? 'Δεν βρέθηκε εταιρεία στο ΓΕΜΗ.' : (data.error || 'Αποτυχία Γένεσης.');
                error.classList.remove('hidden');
                return;
            }
            focus = data.node;
            el('gw-focus').value = focus;
            await load(focus);
            var insights = (data.insights || []).map(function (row) {
                return '<div class="flex justify-between gap-2 border-t border-slate-100 py-1">' +
                    '<span class="text-slate-500">' + esc(row.label) + '</span>' +
                    '<b class="text-slate-800 text-right">' + esc(row.value) + '</b></div>';
            }).join('');
            result.innerHTML = '<div class="text-sm font-bold text-slate-900">' + esc(data.name) + '</div>' +
                '<div class="text-[11px] text-slate-500 mt-1">' + esc(data.node) + '</div>' +
                '<div class="mt-2 text-[11px] text-slate-600">KAD: ' + esc((data.gemi.kad || []).join(', ') || '—') +
                '<br>CPV candidates: ' + esc((data.cpv_candidates || []).join(', ') || '—') + '</div>' +
                '<div class="mt-3">' + insights + '</div>' +
                '<div class="text-[10px] text-slate-400 mt-2">' + esc(data.note || '') + '</div>' +
                '<button id="gw-genesis-open" class="mt-3 bg-indigo-600 hover:bg-indigo-500 text-white rounded-lg px-3 py-2 text-xs font-bold">Άνοιξε τον γράφο</button>';
            el('gw-genesis-open').addEventListener('click', function () {
                closeGenesis();
                if (network) network.fit({ animation: { duration: 500 } });
            });
        } catch (e) {
            result.classList.add('hidden');
            error.textContent = e.message || 'Αποτυχία Γένεσης.';
            error.classList.remove('hidden');
        }
    }

    async function loadMatches(matchId) {
        setStats('Φορτώνω τα matches μου…', '');
        try {
            var matchQuery = matchId ? '&match_id=' + encodeURIComponent(String(matchId).replace(/^match:/, '')) : '';
            var data = await tsApi('/api/graph/unified/matches?limit=12&min_score=0.45' + matchQuery);
            data.mode = 'matches';
            data.lens = 'matches';
            focus = data.focus || '';
            el('gw-focus').value = focus;
            viewMode = 'details';
            expandedTypes = {};
            activeRouteNodes = {};
            activeRouteEdges = {};
            current = data;
            renderGraph();
            var wanted = matchId ? 'match:' + String(matchId).replace(/^match:/, '') : null;
            if (wanted && findNode(wanted)) {
                selectNode(wanted);
                setStats('Match: ' + (findNode(wanted).label || wanted),
                    'Πάτησε «Πώς θα το πάρω;» για πλάνο ή «Ρώτα» για evidence.');
            } else {
                var f = focusNode();
                if (f) selectNode(f.id);
                setStats('Matches: ' + (data.count || 0) + ' · total ' + (data.total || 0),
                    'Match layer: score = compatibility, όχι πιθανότητα νίκης.');
            }
        } catch (e) {
            setStats('Αποτυχία φόρτωσης matches', e.message || 'matches error');
        }
    }

    async function openTender(query) {
        var text = String(query || '').trim();
        if (!text) return null;
        setStats('Ψάχνω τον διαγωνισμό…', text);
        try {
            var data = await tsApi('/api/graph/unified/tender-resolve?q=' + encodeURIComponent(text));
            if (!data.found) {
                setStats('Δεν βρέθηκε διαγωνισμός για: ' + text, 'Δοκίμασε τίτλο ή κωδικό διαγωνισμού.');
                return data;
            }
            if (data.match_id) {
                await loadMatches(data.match_id);
                return data;
            }
            if (data.tender_id) {
                focus = data.tender_id;
                el('gw-focus').value = focus;
                await load(focus);
                setStats('Διαγωνισμός: ' + (data.title || text) +
                    (data.expired ? ' · ΕΧΕΙ ΛΗΞΕΙ' : ''),
                    data.expired
                        ? 'Ο διαγωνισμός έχει λήξει — δεν μπορείς να υποβάλεις τώρα. Μπορείς να δεις το ιστορικό.'
                        : 'Δεν υπάρχει match γι’ αυτόν τον διαγωνισμό — δες τη γειτονιά ή ζήτα από τον Κάλχα.');
                return data;
            }
            setStats('Ο διαγωνισμός βρέθηκε αλλά δεν έχει graph node.', data.title || text);
            return data;
        } catch (e) {
            setStats('Αποτυχία εύρεσης διαγωνισμού', e.message || 'tender error');
            return null;
        }
    }

    async function loadOverview() {
        setStats('Φορτώνω aggregated LOD χάρτη…', '');
        try {
            var data = await tsApi('/api/graph/unified/clusters?limit=100');
            if (current && current.mode !== 'overview') pushBack();
            data.mode = 'overview';
            data.lens = 'overview';
            focus = '';
            el('gw-focus').value = '';
            viewMode = 'details';
            expandedTypes = {};
            activeRouteNodes = {};
            activeRouteEdges = {};
            current = data;
            renderGraph();
            setStats('Market map · ' + (data.nodes || []).length + ' type clusters · ' +
                (data.total_edges || 0) + ' aggregated edges' +
                (data.truncated ? ' · truncated' : ''),
                'LOD overview: κάθε κόμβος είναι τύπος οντότητας. Διάλεξε entity στο focus για πραγματική γειτονιά.');
        } catch (e) {
            setStats('Αποτυχία LOD map', e.message || 'overview error');
        }
    }

    function openTools(title) {
        var box = el('gw-tools');
        el('gw-tools-title').textContent = title;
        el('gw-tools-body').innerHTML = '<div class="text-slate-500">Φόρτωση…</div>';
        box.style.display = 'flex';
        box.classList.remove('hidden');
    }

    function closeTools() {
        var box = el('gw-tools');
        if (box) box.style.display = 'none';
    }

    async function toolBrief() {
        openTools('Group Brief');
        try {
            var data = await tsApi('/api/graph/unified/brief');
            if (!data.available) {
                el('gw-tools-body').innerHTML = '<div class="text-slate-500">Δεν υπάρχει διαθέσιμο Group Brief.</div>';
                return;
            }
            var items = (data.insights || []).map(function (x) {
                return '<div class="border border-slate-200 rounded-lg p-3">' +
                    '<div class="font-bold text-slate-900">' + esc(x.title) + '</div>' +
                    '<div class="text-xs text-slate-600 mt-1">' + esc(x.detail) + '</div></div>';
            }).join('');
            el('gw-tools-body').innerHTML = items +
                '<div class="text-[10px] text-slate-400 mt-3">' + esc(data.disclaimer || '') + '</div>';
        } catch (e) {
            el('gw-tools-body').innerHTML = '<div class="text-rose-700">' + esc(e.message || 'Σφάλμα') + '</div>';
        }
    }

    async function toolReview() {
        openTools('Review Queue');
        try {
            var data = await tsApi('/api/graph/review-queue');
            var items = data.items || [];
            if (!items.length) {
                el('gw-tools-body').innerHTML = '<div class="text-emerald-700 font-semibold">Καθαρό — καμία εκκρεμότητα.</div>';
                return;
            }
            el('gw-tools-body').innerHTML = items.map(function (item, index) {
                return '<div class="border border-slate-200 rounded-lg p-3 mb-2">' +
                    '<div class="font-bold text-slate-900">' + esc(item.project_title || item.project_key || '') + '</div>' +
                    '<div class="text-xs text-slate-500 mt-1">' + esc(item.doc_title || '') + '</div>' +
                    '<div class="text-[11px] text-amber-700 mt-1">score ' + esc(item.score || 0) + '</div>' +
                    '<div class="flex gap-2 mt-2">' +
                    '<button data-review-index="' + index + '" data-accept="1" class="bg-emerald-600 text-white rounded px-2 py-1 text-[11px]">✓ Έγκριση</button>' +
                    '<button data-review-index="' + index + '" data-accept="0" class="border border-rose-200 text-rose-700 rounded px-2 py-1 text-[11px]">✗ Απόρριψη</button>' +
                    '</div></div>';
            }).join('');
            el('gw-tools-body').querySelectorAll('[data-review-index]').forEach(function (button) {
                button.addEventListener('click', async function () {
                    var item = items[Number(button.getAttribute('data-review-index'))];
                    try {
                        await tsApi('/api/graph/review-queue/' + encodeURIComponent(item.id) + '/decide', {
                            method: 'POST',
                            body: JSON.stringify({ accept: button.getAttribute('data-accept') === '1' }),
                        });
                        toolReview();
                    } catch (e) {
                        el('gw-tools-body').innerHTML = '<div class="text-rose-700">' + esc(e.message || 'Σφάλμα') + '</div>';
                    }
                });
            });
        } catch (e) {
            el('gw-tools-body').innerHTML = '<div class="text-rose-700">' + esc(e.message || 'Σφάλμα') + '</div>';
        }
    }

    async function toolQuality() {
        openTools('Quality / Model');
        try {
            var pair = await Promise.all([
                tsApi('/api/graph/unified/quality'),
                tsApi('/api/graph/unified/model'),
            ]);
            var q = pair[0] || {};
            var m = pair[1] || {};
            var domains = Object.keys(q.by_domain || {}).map(function (key) {
                return '<div class="flex justify-between border-t border-slate-100 py-1"><span>' + esc(key) + '</span><b>' + Number(q.by_domain[key]).toLocaleString('el-GR') + '</b></div>';
            }).join('');
            el('gw-tools-body').innerHTML =
                '<div class="font-bold text-slate-900">' + Number(q.total || 0).toLocaleString('el-GR') + ' edges</div>' +
                '<div class="text-xs text-slate-500 mt-1">tiers: ' + esc(JSON.stringify(q.by_tier || {})) + '</div>' +
                '<div class="mt-3">' + domains + '</div>' +
                '<div class="mt-4 border-t border-slate-200 pt-3 text-xs text-slate-600">Model: ' +
                esc(m.status || '—') + ' · production_ready=' + esc(String(m.production_ready)) +
                ' · predictions=' + esc(String(m.predictions_enabled)) + '</div>';
        } catch (e) {
            el('gw-tools-body').innerHTML = '<div class="text-rose-700">' + esc(e.message || 'Σφάλμα') + '</div>';
        }
    }

    function ask(text) {
        if (!text) return;
        if (typeof window.tsKalchasAsk === 'function') {
            window.tsKalchasAsk(text);
            return;
        }
        setStats('Ο Κάλχας δεν είναι διαθέσιμος ακόμη.', 'graph chat');
    }

    window.tsGraph = {
        focus: navigateFocus,
        expand: function (id) {
            var node = findNode(id || (selected && selected.id));
            if (node) expandNode(node);
        },
        back: goBack,
        overview: loadOverview,
        matches: loadMatches,
        tender: openTender,
        select: function (id) { selectNode(id); },
        matchPath: showMatchRoute,
        lens: function (lens) {
            el('gw-lens').value = lens || 'all';
            if (focus) load(focus); else loadOverview();
        },
        path: function (dst) {
            el('gw-path-dst').value = dst || '';
            var box = el('gw-path-dst').closest('details');
            if (box) box.open = true;
            findRoutes();
        },
        refresh: function () {
            if (focus) load(focus); else loadOverview();
        },
    };

    document.addEventListener('DOMContentLoaded', async function () {
        el('gw-load').addEventListener('click', function () {
            navigateFocus(el('gw-focus').value.trim());
        });
        el('gw-focus').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') navigateFocus(el('gw-focus').value.trim());
        });
        el('gw-lens').addEventListener('change', function () { load(); });
        el('gw-depth').addEventListener('change', function () { load(); });
        el('gw-view').addEventListener('change', function () {
            viewMode = el('gw-view').value;
            expandedTypes = {};
            renderGraph();
        });
        el('gw-recenter').addEventListener('click', function () { load(focus); });
        el('gw-open-genesis').addEventListener('click', showGenesis);
        el('gw-overview').addEventListener('click', loadOverview);
        el('gw-matches').addEventListener('click', loadMatches);
        el('gw-tool-brief').addEventListener('click', toolBrief);
        el('gw-tool-review').addEventListener('click', toolReview);
        el('gw-tool-quality').addEventListener('click', toolQuality);
        el('gw-tools-close').addEventListener('click', closeTools);
        el('gw-genesis-close').addEventListener('click', closeGenesis);
        el('gw-genesis-run').addEventListener('click', runGenesis);
        el('gw-genesis-vat').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') runGenesis();
        });
        el('gw-find-path').addEventListener('click', findRoutes);
        el('gw-path-dst').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') findRoutes();
        });
        el('gw-focus-node').addEventListener('click', function () {
            if (selected && selected.type !== 'cluster') navigateFocus(selected.id);
        });
        el('gw-back').addEventListener('click', goBack);
        el('gw-expand-node').addEventListener('click', function () {
            if (selected && selected.type !== 'cluster') expandNode(selected);
        });
        el('gw-drill-type').addEventListener('click', function () {
            if (selected && current && current.mode === 'overview') drillType(selected.type);
        });
        el('gw-match-route').addEventListener('click', showMatchRoute);
        el('gw-match-path').addEventListener('click', function () {
            if (!selected || selected.type !== 'match') return;
            ask('Πώς μπορώ να διεκδικήσω τον διαγωνισμό «' +
                (selected.tender_title || selected.label) +
                '» του φορέα ' + (selected.authority || selected.authority_id || 'άγνωστου φορέα') +
                '; Match: ' + (selected.description || '') +
                '. Θέλω συγκεκριμένο πλάνο με graph evidence, τι έχω και τι μου λείπει.');
        });
        el('gw-ask-node').addEventListener('click', function () {
            if (selected) ask('Δείξε μου τι σημαίνει ο κόμβος ' + selected.id + ' στον γράφο και ποιες διαδρομές υπάρχουν.');
        });
        el('gw-ask-send').addEventListener('click', function () {
            var value = el('gw-ask').value.trim();
            if (!value) return;
            el('gw-ask').value = '';
            ask(value);
        });
        el('gw-ask').addEventListener('keydown', function (e) {
            if (e.key === 'Enter') { e.preventDefault(); el('gw-ask-send').click(); }
        });
        focus = await resolveInitialFocus();
        if (focus) await load(focus);
        var params = new URLSearchParams(location.search);
        if (!focus || params.get('genesis') === '1') showGenesis();
        if (params.get('match')) await loadMatches(params.get('match'));
        else if (params.get('mode') === 'matches') await loadMatches();
        else if (params.get('mode') === 'overview') await loadOverview();
        if (params.get('mode') === 'tender' && params.get('q')) await openTender(params.get('q'));
        if (params.get('mode') === 'path' && params.get('dst')) {
            el('gw-path-dst').value = params.get('dst');
            await findRoutes();
        }
    });
})();
