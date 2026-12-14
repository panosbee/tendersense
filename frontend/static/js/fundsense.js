(function () {
  "use strict";

  var state = { view: null, loaded: {}, currentProject: null,
                lastPackage: null };

  function t(key, params) {
    return window.fsT ? window.fsT(key, params) : key;
  }

  function withLang(qs) {
    return qs + (qs.indexOf("?") >= 0 ? "&" : "?") + "lang=" + fsLangSafe();
  }

  function fsLangSafe() {
    return window.fsLang ? window.fsLang() : "el";
  }

  function fmtEur(v) {
    if (v === null || v === undefined) return "—";
    return new Intl.NumberFormat("el-GR", {
      style: "currency", currency: "EUR", maximumFractionDigits: 0,
    }).format(v);
  }

  function fmtNum(v) { return new Intl.NumberFormat("el-GR").format(v || 0); }

  function esc(s) {
    return String(s === null || s === undefined ? "" : s)
      .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function show(el, visible) {
    el.style.display = visible ? "" : "none";
  }

  function showError(e) {
    var el = document.getElementById("fs-error");
    if (e && e.status === 401) { window.location.href = "/login"; return; }
    el.textContent = (e && e.status === 402)
      ? t("errors.upgrade")
      : t("errors.load") + (e && e.message ? e.message : e);
    show(el, true);
  }

  function clearError() {
    show(document.getElementById("fs-error"), false);
  }

  /* ---------- Modal (Παρόμοιες / Οδηγός) ---------- */

  function openModal(title) {
    var modal = document.getElementById("fs-modal");
    document.getElementById("fs-modal-title").textContent = title || "";
    var body = document.getElementById("fs-modal-body");
    body.innerHTML = "";
    body.scrollTop = 0;
    modal.style.display = "flex";
    document.body.classList.add("fs-modal-open");
  }

  function closeModal() {
    var modal = document.getElementById("fs-modal");
    if (modal) modal.style.display = "none";
    document.body.classList.remove("fs-modal-open");
  }

  function modalBody() {
    return document.getElementById("fs-modal-body");
  }

  document.addEventListener("keydown", function (ev) {
    if (ev.key === "Escape") closeModal();
  });
  document.getElementById("fs-modal").addEventListener("click", function (ev) {
    var target = ev.target;
    if (target && target.getAttribute &&
        target.getAttribute("data-modal-close")) {
      closeModal();
    }
  });

  var NAV = ["overview", "opportunities", "sectors", "assistant", "funded",
             "dashboard", "partners", "institution", "projects", "org",
             "bridge"];
  var LOADERS = {
    overview: loadOverview, opportunities: loadOpportunities,
    sectors: loadSectors, assistant: loadAssistant,
    funded: loadFunded, dashboard: loadDashboard, partners: loadPartners,
    institution: loadInstitution, projects: loadProjects, org: loadOrg,
    bridge: loadBridge,
  };

  function activate(view) {
    state.view = view;
    NAV.forEach(function (name) {
      var section = document.getElementById("view-" + name);
      var btn = document.querySelector('[data-view="' + name + '"]');
      if (section) show(section, name === view);
      if (btn) btn.classList.toggle("is-active", name === view);
    });
    clearError();
    if (!state.loaded[view]) { state.loaded[view] = true; LOADERS[view](); }
  }

  document.querySelectorAll("[data-view]").forEach(function (btn) {
    btn.addEventListener("click", function () { activate(btn.dataset.view); });
  });

  /* ---------- Γλώσσα ---------- */

  function switchLang(lang) {
    if (window.fsSetLang) window.fsSetLang(lang);
    state.loaded = {};
    clearError();
    if (state.view === "projects" && state.currentProject) {
      loadProjects();
      showMatches(state.currentProject);
    } else if (state.view) {
      state.loaded[state.view] = true;
      LOADERS[state.view]();
    }
  }

  document.querySelectorAll("[data-lang-btn]").forEach(function (btn) {
    btn.addEventListener("click", function () {
      switchLang(btn.getAttribute("data-lang-btn"));
    });
  });

  /* ---------- Επισκόπηση ---------- */

  async function loadOverview() {
    try {
      var d = await tsApi(withLang("/api/fundsense/overview"));
      document.getElementById("ov-open").textContent = fmtNum(d.opportunities.open);
      document.getElementById("ov-forecast").textContent =
        fmtNum(d.opportunities.forecast);
      document.getElementById("ov-expiring").textContent =
        fmtNum(d.opportunities.expiring);
      document.getElementById("ov-funded").textContent = fmtNum(d.funded.total);
      document.getElementById("ov-ec").textContent = fmtEur(d.funded.total_ec_eur);

      var up = document.getElementById("ov-upcoming");
      up.innerHTML = (d.upcoming || []).map(function (r) {
        var pill = r.urgency === "expiring"
          ? '<span class="fs-pill danger">' + t("st.expiring", { n: r.days_left }) + "</span>"
          : '<span class="fs-pill neutral">' +
            t("common.days_short", { n: r.days_left === null ? "—" : r.days_left }) + "</span>";
        return '<div class="fs-row"><div class="fs-row-main">' +
          '<div class="fs-row-title">' + esc(r.title) + "</div>" +
          '<div class="fs-row-meta">' + (r.deadline || "—") + " · " +
          fmtEur(r.budget_eur) + "</div></div>" + pill + "</div>";
      }).join("");

      var rec = document.getElementById("ov-recent");
      rec.innerHTML = (d.funded.recent || []).map(function (r) {
        return '<div class="fs-row"><div class="fs-row-main">' +
          '<div class="fs-row-title">' +
          (r.acronym ? "<b>" + esc(r.acronym) + "</b> · " : "") +
          esc(r.title) + "</div>" +
          '<div class="fs-row-meta">' + (r.start_date || "—") +
          (r.end_date ? " → " + r.end_date : "") + "</div></div>" +
          '<span class="fs-row-title" style="color:var(--fs-emerald-deep)">' +
          fmtEur(r.ec_contribution_eur) + "</span></div>";
      }).join("");
    } catch (e) { showError(e); }
  }

  /* ---------- Ευκαιρίες ---------- */

  function statusBadge(row) {
    if (row.urgency === "expiring") {
      return '<span class="fs-pill danger">' +
        t("st.expiring", { n: row.days_left }) + "</span>";
    }
    if (row.status === "open") return '<span class="fs-pill good">' + t("st.open") + "</span>";
    if (row.status === "forecast") return '<span class="fs-pill warn">' + t("st.forecast") + "</span>";
    if (row.status === "closed") return '<span class="fs-pill neutral">' + t("st.closed") + "</span>";
    return '<span class="fs-pill neutral">—</span>';
  }

  function renderOpportunityRows(rows) {
    var tbody = document.getElementById("op-rows");
    var empty = document.getElementById("op-empty");
    tbody.innerHTML = "";
    if (!rows || !rows.length) { show(empty, true); return; }
    show(empty, false);
    rows.forEach(function (r) {
      var fitChip = (r.fit && r.fit.verdict === "match")
        ? ' <span class="fs-pill good">' + t("st.relevant") + "</span>" : "";
      var scoreChip = (r.score !== undefined && r.score !== null)
        ? ' <span class="fs-pill neutral">' + t("opp.score") + " " +
          esc(r.score) + "</span>" : "";
      var simBtn = r.source_id
        ? ' <button type="button" class="fs-btn fs-btn-ghost" data-sim="' +
          esc(r.source_id) + '" title="' + t("opp.sim_hint") + '">' +
          t("opp.sim") + "</button>" : "";
      var briefBtn = r.source_id
        ? ' <button type="button" class="fs-btn fs-btn-ghost" data-brief="' +
          esc(r.source_id) + '" title="' + t("opp.brief_hint") + '">' +
          t("opp.brief") + "</button>" : "";
      var tr = document.createElement("tr");
      tr.innerHTML =
        '<td><div class="fs-row-title">' + esc(r.title) + fitChip + scoreChip + "</div>" +
          '<div class="fs-row-meta">' + esc(r.topic || "") +
          (r.program ? " · " + esc(r.program) : "") +
          (r.region ? " · " + esc(r.region) : "") + "</div></td>" +
        '<td style="color:var(--fs-muted);font-size:12px">' +
          esc(r.source || "—") + "</td>" +
        '<td class="num">' + fmtEur(r.budget_eur) + "</td>" +
        '<td>' + (r.deadline || "—") + "</td>" +
        "<td>" + statusBadge(r) + "</td>" +
        '<td style="text-align:right">' + (r.url
          ? '<a href="' + esc(r.url) +
            '" target="_blank" rel="noopener" style="color:var(--fs-emerald-deep);font-weight:600;text-decoration:none">' +
            t("common.open") + "</a>"
          : "") + simBtn + briefBtn + "</td>";
      tbody.appendChild(tr);
      var btn = tr.querySelector("button[data-sim]");
      if (btn) {
        btn.addEventListener("click", function () {
          loadSimilar(btn.getAttribute("data-sim"));
        });
      }
      var bbrief = tr.querySelector("button[data-brief]");
      if (bbrief) {
        bbrief.addEventListener("click", function () {
          loadBrief(bbrief.getAttribute("data-brief"));
        });
      }
    });
  }

  async function loadSimilar(sourceId) {
    clearError();
    openModal(t("opp.similar_title"));
    var body = modalBody();
    body.textContent = t("as.thinking");
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/semantic/similar?kind=opportunities&limit=20&source_id=" +
        encodeURIComponent(sourceId)));
      var rows = d.rows || [];
      var html = '<div class="fs-row-meta">' +
        esc(t("opp.similar_stats", { n: rows.length })) + "</div>";
      rows.forEach(function (r) {
        html += '<div class="fs-simrow">' +
          '<div class="fs-row-title">' + esc(r.title) +
          (r.score !== undefined && r.score !== null
            ? ' <span class="fs-pill neutral">' + esc(r.score) + "</span>"
            : "") + "</div>" +
          '<div class="fs-row-meta">' + esc(r.topic || "") +
          (r.program ? " · " + esc(r.program) : "") +
          (r.deadline ? " · " + esc(r.deadline) : "") + "</div>" +
          (r.url ? '<a href="' + esc(r.url) + '" target="_blank" ' +
            'rel="noopener" style="color:var(--fs-emerald-deep);' +
            'font-weight:600;font-size:12.5px">' + t("common.open") +
            " →</a>" : "") + "</div>";
      });
      if (!rows.length) {
        html += '<div class="fs-row-meta">' + esc(t("common.empty")) +
          "</div>";
      }
      body.innerHTML = html;
    } catch (e) {
      closeModal();
      showError(e);
    }
  }

  async function loadBrief(sourceId, deep) {
    clearError();
    openModal(t("opp.brief_title"));
    var body = modalBody();
    body.textContent = t("as.thinking");
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/opportunities/" + encodeURIComponent(sourceId) +
        "/brief" + (deep ? "?deep=true" : "")));
      var html = '<div class="fs-row-title">' + esc(d.title || sourceId) +
        "</div>";
      if (d.call_title) {
        html += '<div class="fs-row-meta">' + esc(d.call_title) + "</div>";
      }
      html += '<div class="fs-row-meta">' + esc(d.note || "") + "</div>";
      (d.extracts || []).forEach(function (x) {
        html += '<div style="margin-top:12px"><div class="fs-row-meta" ' +
          'style="font-weight:700">' + esc(x.title) + "</div>" +
          '<pre style="white-space:pre-wrap;margin:6px 0 0;font-size:12px">' +
          esc(x.text) + "</pre></div>";
      });
      (d.documents || []).forEach(function (doc) {
        html += '<div style="margin-top:12px"><a href="' + esc(doc.url) +
          '" target="_blank" rel="noopener" ' +
          'style="color:var(--fs-emerald-deep);font-weight:600">📄 ' +
          esc(doc.name) + "</a>" + (doc.checksum
            ? ' <span class="fs-row-meta">sha: ' +
              esc(String(doc.checksum).slice(0, 12)) + "…</span>" : "") +
          "</div>";
      });
      if (!(d.extracts || []).length && !(d.documents || []).length) {
        html += '<div class="fs-row-meta">' + esc(t("opp.brief_empty")) +
          "</div>";
      }
      if (d.forecast && !d.forecast.abstained) {
        html += '<div style="margin-top:14px"><div class="fs-row-meta" ' +
          'style="font-weight:700">' + esc(t("opp.forecast_title")) +
          "</div><div>" + esc(t("opp.forecast_line", {
            lo: fmtEur(d.forecast.p25), hi: fmtEur(d.forecast.p75),
            med: fmtEur(d.forecast.median), n: d.forecast.n,
          })) + "</div></div>";
      }
      html += '<div id="op-rules" style="margin-top:14px"></div>';
      html += '<div style="margin-top:12px"><button type="button" ' +
        'class="fs-btn fs-btn-ghost" id="op-cons-btn">' +
        esc(t("opp.consortium_btn")) + '</button></div>' +
        '<div id="op-consortium"></div>';
      html += '<div style="margin-top:14px"><div class="fs-row-meta" ' +
        'style="font-weight:700">' + esc(t("opp.outcome_title")) +
        '</div><div id="op-out-btns" style="margin-top:6px"></div></div>';
      if (!deep) {
        html += '<div style="margin-top:12px"><button type="button" ' +
          'class="fs-btn fs-btn-ghost" id="op-deep-btn">' +
          esc(t("opp.deep_btn")) + "</button></div>";
      }
      if (d.deep && d.deep.extracts) {
        html += renderDeep(d.deep);
      } else if (d.deep && d.deep.abstained) {
        html += '<div class="fs-row-meta" style="margin-top:10px">' +
          esc(t("opp.deep_empty")) + "</div>";
      }
      body.innerHTML = html;
      renderOutcomeButtons(sourceId);
      loadRulesCard(sourceId);
      var consBtn = document.getElementById("op-cons-btn");
      if (consBtn) {
        consBtn.addEventListener("click", function () {
          consBtn.disabled = true;
          loadConsortium(sourceId);
        });
      }
      var deepBtn = document.getElementById("op-deep-btn");
      if (deepBtn) {
        deepBtn.addEventListener("click", function () {
          loadBrief(sourceId, true);
        });
      }
    } catch (e) {
      closeModal();
      showError(e);
    }
  }

  async function loadConsortium(sourceId) {
    var box = document.getElementById("op-consortium");
    if (!box) return;
    box.innerHTML = '<div class="fs-row-meta">' +
      esc(t("as.thinking")) + "</div>";
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/opportunities/" +
        encodeURIComponent(sourceId) + "/consortium?limit=8"));
      var labels = (d.division_labels || []).length
        ? " \u00b7 " + esc(d.division_labels.join(", ")) : "";
      var html = '<div class="fs-row-meta" style="font-weight:700;' +
        'margin-top:10px">' + esc(t("opp.consortium_title")) +
        labels + "</div>";
      if (!(d.candidates || []).length) {
        html += '<div class="fs-row-meta">' +
          esc(t("opp.consortium_empty")) + "</div>";
      }
      (d.candidates || []).forEach(function (p) {
        html += '<div style="margin-top:8px;font-size:13px">' +
          '<strong>' + esc(p.name || p.vat) + "</strong> " +
          '<span class="fs-row-meta">' + esc(String(p.vat)) +
          " \u00b7 " + esc(t("opp.consortium_score",
                             {s: p.score})) + "</span>" +
          '<div class="fs-row-meta">' +
          esc((p.reasons || []).join(" \u00b7 ")) + "</div></div>";
      });
      (d.gaps || []).forEach(function (g) {
        html += '<div class="fs-row-meta" style="margin-top:6px">' +
          "\u26a0 " + esc(g) + "</div>";
      });
      if (d.disclaimer) {
        html += '<div class="fs-row-meta" style="margin-top:6px">' +
          esc(d.disclaimer) + "</div>";
      }
      box.innerHTML = html;
    } catch (e) {
      box.innerHTML = "";
    }
  }

  async function loadRulesCard(sourceId) {
    var box = document.getElementById("op-rules");
    if (!box) return;
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/opportunities/" +
        encodeURIComponent(sourceId) + "/rules"));
      var V = {pass: "\u2713", fail: "\u2715", unknown: "?"};
      var C = {pass: "var(--fs-emerald-deep)",
               fail: "#c0392b", unknown: "#8a6d3b"};
      var html = '<div class="fs-row-meta" style="font-weight:700">' +
        esc(t("opp.rules_title")) + " \u00b7 " +
        esc(t("opp.rules_verdict_" + (d.verdict || "unknown"))) +
        "</div>";
      (d.rules || []).forEach(function (r) {
        html += '<div style="margin-top:6px;font-size:13px">' +
          '<span style="color:' + (C[r.verdict] || C.unknown) +
          ';font-weight:700">' + (V[r.verdict] || "?") + "</span> " +
          esc(r.label) + ": " + esc(String(r.value)) +
          (r.reason ? ' <span class="fs-row-meta">' + esc(r.reason) +
            "</span>" : "") +
          (r.quote ? '<div class="fs-row-meta" style="margin-left:18px">' +
            "\u201c" + esc(String(r.quote).slice(0, 220)) +
            "\u201d</div>" : "") + "</div>";
      });
      if (!(d.rules || []).length) {
        html += '<div class="fs-row-meta">' +
          esc(t("opp.rules_empty")) + "</div>";
      } else {
        html += '<div class="fs-row-meta" style="margin-top:8px">' +
          esc(t("opp.rules_summary", {p: d.passed || 0, f: d.failed || 0,
                                      u: d.unknown || 0})) + "</div>";
      }
      html += '<div class="fs-row-meta" style="margin-top:6px">' +
        esc(d.disclaimer || d.note || "") + "</div>";
      box.innerHTML = html;
    } catch (e) {
      box.innerHTML = "";
    }
  }

  function renderDeep(dd) {
    var html = '<div style="margin-top:14px"><div class="fs-row-meta" ' +
      'style="font-weight:700">' +
      esc(t("opp.deep_title", { method: dd.method || "—",
                                ocr: dd.ocr_pages || 0 })) + "</div>";
    var LABELS = {
      eligibility: "opp.deep_eligibility", budget: "opp.deep_budget",
      evaluation: "opp.deep_evaluation", deadlines: "opp.deep_deadlines",
    };
    Object.keys(LABELS).forEach(function (key) {
      var rows = (dd.extracts || {})[key] || [];
      if (!rows.length) return;
      html += '<div class="fs-row-meta" style="margin-top:8px;' +
        'font-weight:600">' + esc(t(LABELS[key])) + "</div>" +
        '<ul style="margin:4px 0 0 18px;font-size:12.5px">';
      rows.forEach(function (r) {
        var main = r.item || r.criterion || "";
        var extra = r.amount || r.weight || r.date || "";
        html += "<li>" + esc(main) +
          (extra ? " (" + esc(extra) + ")" : "");
        if (r.quote) {
          html += ' <span class="fs-row-meta">«' +
            esc(String(r.quote).slice(0, 180)) + "»</span>";
        }
        if (r.verified === true) {
          html += ' <span style="color:#16a34a;font-weight:700" title="' +
            esc(t("opp.deep_verified")) + '">✓</span>';
        } else if (r.verified === false) {
          html += ' <span style="color:#d97706;font-weight:700" title="' +
            esc(t("opp.deep_unverified")) + '">⚠</span>';
        }
        html += "</li>";
      });
      html += "</ul>";
    });
    var v = dd.verification || {};
    if (typeof v.checked === "number" && v.checked > 0) {
      html += '<div class="fs-row-meta" style="margin-top:6px">' +
        esc(t("opp.deep_verification", { ok: v.confirmed || 0,
                                         total: v.checked })) + "</div>";
    }
    html += "</div>";
    return html;
  }

  var OUT_ACTIONS = [
    ["saved", "opp.out_saved"], ["applied", "opp.out_applied"],
    ["won", "opp.out_won"], ["lost", "opp.out_lost"]];

  async function renderOutcomeButtons(sourceId) {
    var box = document.getElementById("op-out-btns");
    if (!box) return;
    box.innerHTML = "";
    var current = null;
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/outcomes?source_id=" + encodeURIComponent(sourceId)));
      current = (d.states || {})[sourceId] || null;
    } catch (e) { /* το feedback δεν σπάει ποτέ τη ροή */ }
    OUT_ACTIONS.forEach(function (pair) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "fs-btn " +
        (current === pair[0] ? "fs-btn-primary" : "fs-btn-ghost");
      b.style.marginRight = "8px";
      b.textContent = t(pair[1]);
      b.addEventListener("click", async function () {
        var payload = { action: pair[0], source_id: sourceId };
        if (pair[0] === "won") {
          var raw = window.prompt(t("opp.out_amount_prompt"), "");
          if (raw !== null && String(raw).trim() !== "") {
            var amount = parseFloat(
              String(raw).replace(/[^\d.,]/g, "").replace(",", "."));
            if (!isNaN(amount)) payload.amount_eur = amount;
          }
        }
        try {
          await tsApi(withLang("/api/fundsense/outcomes"), {
            method: "POST",
            body: payload,
          });
          renderOutcomeButtons(sourceId);
        } catch (e) { showError(e); }
      });
      box.appendChild(b);
    });
  }

  async function loadOpportunities() {
    clearError();
    var status = document.getElementById("op-status").value;
    var source = document.getElementById("op-source").value;
    var search = document.getElementById("op-search").value;
    var minAmount = document.getElementById("op-min").value;
    var semantic = document.getElementById("op-semantic").checked;
    if (semantic && search.trim().length >= 2) {
      try {
        var ds = await tsApi(withLang(
          "/api/fundsense/semantic/search?kind=opportunities&limit=50&q=" +
          encodeURIComponent(search)));
        document.getElementById("op-stats").textContent =
          t("opp.semantic_stats", { n: (ds.rows || []).length });
        document.getElementById("op-method").textContent = ds.methodology || "";
        renderOpportunityRows(ds.rows || []);
      } catch (e) { showError(e); }
      return;
    }
    var qs = "?limit=300";
    if (status) qs += "&status=" + encodeURIComponent(status);
    if (source) qs += "&source=" + encodeURIComponent(source);
    if (search) qs += "&search=" + encodeURIComponent(search);
    if (minAmount) qs += "&min_amount=" + encodeURIComponent(minAmount);
    if (document.getElementById("op-relevant").checked) qs += "&relevant=true";
    try {
      var d = await tsApi(withLang("/api/fundsense/catalog/opportunities" + qs));
      var extra = d.stats.fit
        ? t("opp.relevant_stats", { n: d.stats.fit.match || 0 }) : "";
      document.getElementById("op-stats").textContent =
        t("opp.stats", { o: d.stats.open, f: d.stats.forecast,
                         e: d.stats.expiring, r: extra });
      document.getElementById("op-method").textContent = d.methodology || "";
      renderOpportunityRows(d.rows || []);
    } catch (e) { showError(e); }
  }
  document.getElementById("op-load").addEventListener("click", loadOpportunities);

  /* ---------- Βοηθός αποδείξεων (Evidence Assistant) ---------- */

  async function loadSectors() {
    clearError();
    try {
      var d = await tsApi(withLang("/api/fundsense/sectors"));
      document.getElementById("sec-stats").textContent = t("sec.stats", {
        c: d.classified, u: d.unclassified, n: d.total,
      });
      document.getElementById("sec-grid").innerHTML =
        (d.sectors || []).map(function (s) {
          var programs = (s.top_programs || []).map(function (x) {
            return esc(x.program) + " (" + x.n + ")";
          }).join(" · ");
          var samples = (s.samples || []).map(function (x) {
            return '<div class="fs-row-meta">· ' + esc(x.title) + "</div>";
          }).join("");
          return '<div class="fs-panel"><div class="fs-panel-body">' +
            '<div class="fs-row-title">' + esc(s.label) + "</div>" +
            '<div class="fs-row-meta">' + esc(t("sec.line", {
              n: s.n, o: s.open, c: s.closing_30d })) + "</div>" +
            (s.budget_total
              ? '<div class="fs-row-meta">' + esc(t("sec.budget",
                  { b: fmtEur(s.budget_total), n: s.budget_n })) + "</div>"
              : "") +
            (programs ? '<div class="fs-row-meta">' + programs + "</div>"
                      : "") +
            samples + "</div></div>";
        }).join("") ||
        '<div class="fs-empty">' + esc(t("common.empty")) + "</div>";
      document.getElementById("sec-method").textContent = d.method || "";
      document.getElementById("sec-notes").textContent =
        (d.notes || []).join(" ");
      state.loaded.sectors = true;
    } catch (e) { showError(e); }
  }

  function loadAssistant() { clearError(); }

  async function askAssistant() {
    var q = document.getElementById("as-q").value.trim();
    if (q.length < 4) return;
    var kind = document.getElementById("as-kind").value;
    var ans = document.getElementById("as-answer");
    var cites = document.getElementById("as-cites");
    clearError();
    ans.style.display = "block";
    ans.textContent = t("as.thinking");
    cites.innerHTML = "";
    try {
      var d = await tsApi(withLang("/api/fundsense/assistant"), {
        method: "POST",
        body: {
          question: q, kind: kind, lang: fsLangSafe(),
          web: !!(document.getElementById("as-web") &&
                  document.getElementById("as-web").checked),
        },
      });
      ans.textContent = d.answer || "—";
      var thumbs = document.getElementById("as-thumbs");
      thumbs.innerHTML = "";
      [["thumbs_up", "👍 " + t("as.helpful")],
       ["thumbs_down", "👎 " + t("as.not_helpful")]].forEach(function (pair) {
        var b = document.createElement("button");
        b.type = "button";
        b.className = "fs-btn fs-btn-ghost";
        b.style.marginRight = "8px";
        b.textContent = pair[1];
        b.addEventListener("click", async function () {
          try {
            await tsApi(withLang("/api/fundsense/outcomes"), {
              method: "POST",
              body: { action: pair[0], question: q },
            });
            thumbs.innerHTML = '<span class="fs-row-meta">' +
              esc(t("as.thanks")) + "</span>";
          } catch (e) { showError(e); }
        });
        thumbs.appendChild(b);
      });
      var list = d.citations || [];
      if (d.web_note) {
        var note = document.createElement("div");
        note.className = "fs-row-meta";
        note.textContent = d.web_note;
        cites.appendChild(note);
      }
      if (list.length) {
        var header = document.createElement("div");
        header.className = "fs-row-meta";
        header.style.fontWeight = "600";
        header.textContent = t("as.sources");
        cites.appendChild(header);
      }
      list.forEach(function (c) {
        var row = document.createElement("div");
        row.className = "fs-row-meta";
        row.style.marginTop = "6px";
        row.innerHTML = "[" + esc(c.n) + "] " + (c.type === "web"
          ? '<span class="fs-row-meta">(web) </span>' : "") + (c.url
          ? '<a href="' + esc(c.url) +
            '" target="_blank" rel="noopener" style="color:var(--fs-emerald-deep);font-weight:600">' +
            esc(c.title || "—") + "</a>"
          : esc(c.title || "—")) +
          (c.deadline ? " · " + esc(c.deadline) : "") +
          (c.score !== undefined && c.score !== null
            ? " · " + esc(c.score) : "");
        cites.appendChild(row);
      });
    } catch (e) {
      ans.style.display = "none";
      showError(e);
    }
  }
  document.getElementById("as-ask").addEventListener("click", askAssistant);

  /* ---------- Χρηματοδοτημένα ---------- */

  async function loadFunded() {
    clearError();
    var qs = "?limit=300";
    var search = document.getElementById("fu-search").value;
    if (search) qs += "&search=" + encodeURIComponent(search);
    try {
      var d = await tsApi(withLang("/api/fundsense/catalog/funded" + qs));
      document.getElementById("fu-stats").textContent =
        t("funded.stats", { n: d.stats.total,
                            e: fmtEur(d.stats.total_ec_eur) });
      document.getElementById("fu-method").textContent = d.methodology || "";
      var tbody = document.getElementById("fu-rows");
      var empty = document.getElementById("fu-empty");
      tbody.innerHTML = "";
      if (!d.rows || !d.rows.length) { show(empty, true); return; }
      show(empty, false);
      d.rows.forEach(function (r) {
        var tr = document.createElement("tr");
        tr.innerHTML =
          '<td><div class="fs-row-title">' +
            (r.acronym ? "<b>" + esc(r.acronym) + "</b> · " : "") +
            esc(r.title) + "</div>" +
            '<div class="fs-row-meta">' + esc(r.source_id || "") + "</div></td>" +
          '<td style="font-size:12px">' + (r.start_date || "—") + " → " +
            (r.end_date || "—") + "</td>" +
          '<td class="num" style="color:var(--fs-emerald-deep)">' +
            fmtEur(r.ec_contribution_eur) + "</td>" +
          '<td style="font-size:12px;color:var(--fs-muted)">' +
            esc(r.status || "—") + "</td>" +
          '<td class="fs-row-meta">' + esc((r.keywords || []).slice(0, 4).join(", ")) +
            "</td>" +
          '<td style="text-align:right">' + (r.url
            ? '<a href="' + esc(r.url) +
              '" target="_blank" rel="noopener" style="color:var(--fs-emerald-deep);font-weight:600;text-decoration:none">CORDIS</a>'
            : "") + "</td>";
        tbody.appendChild(tr);
      });
    } catch (e) { showError(e); }
  }
  document.getElementById("fu-load").addEventListener("click", loadFunded);

  /* ---------- Οργανισμός ---------- */

  async function loadOrg() {
    clearError();
    try {
      var tw = await tsApi(withLang("/api/fundsense/twin"));
      var declared = (tw.declared || {});
      var verified = (tw.verified || {});
      var box = function (label, value) {
        return '<div class="fs-kpi"><div class="fs-kpi-label">' + esc(label) +
          '</div><div class="fs-kpi-value" style="font-size:18px">' +
          (value || "—") + "</div></div>";
      };
      var html = '<div class="grid md:grid-cols-3 gap-4">' +
        box(t("org.vat"), tw.vat_number) +
        box(t("org.cpv"), (declared.cpv_divisions || []).join(", ")) +
        box(t("org.sectors"), (tw.sectors || []).join(", ")) +
        box(t("org.regions"), (declared.regions || []).join(", ")) +
        box(t("org.awards"), (verified.awards_count || 0) + " · " +
            fmtEur(verified.total_amount_eur)) +
        "</div>";
      if (!tw.has_any_signal) {
        html += '<div class="fs-alert-warn" style="margin-top:14px">' +
          esc(t("org.no_signal")).replace(
            esc(t("org.settings_link")),
            '<a href="/settings" style="color:inherit;text-decoration:underline">' +
            esc(t("org.settings_link")) + "</a>") +
          "</div>";
      }
      document.getElementById("org-twin").innerHTML = html;
    } catch (e) { showError(e); }
  }

  /* ---------- Προ-προκήρυξη (Bridge) ---------- */

  async function loadBridge() {
    clearError();
    var qs = "?limit=150";
    var minAmount = document.getElementById("br-min").value;
    var scope = document.getElementById("br-scope").value;
    if (minAmount) qs += "&min_amount=" + encodeURIComponent(minAmount);
    if (scope) qs += "&scope=" + encodeURIComponent(scope);
    try {
      var d = await tsApi(withLang("/api/fundsense/bridge" + qs));
      document.getElementById("br-stats").textContent =
        t("bridge.stats", { n: d.total, b: d.basis.n });
      document.getElementById("br-method").textContent = d.methodology || "";
      var tbody = document.getElementById("br-rows");
      var empty = document.getElementById("br-empty");
      tbody.innerHTML = "";
      if (!d.rows || !d.rows.length) { show(empty, true); return; }
      show(empty, false);
      d.rows.forEach(function (r) {
        var win = r.window
          ? r.window.start + " → " + r.window.end
          : '<span class="fs-pill neutral">abstention</span>';
        var tr = document.createElement("tr");
        tr.innerHTML =
          '<td><div class="fs-row-title">' + esc(r.title) + "</div>" +
            '<div class="fs-row-meta">' +
            esc(r.authority || r.project_key || "") + "</div></td>" +
          '<td><span class="fs-pill info">' + esc(r.stage_label) + "</span></td>" +
          '<td class="num">' + fmtEur(r.amount_eur) + "</td>" +
          '<td style="font-size:12px">' + win + "</td>" +
          '<td class="num" style="font-weight:500;color:var(--fs-muted)">' +
            r.days_since_funding + "</td>";
        tbody.appendChild(tr);
      });
    } catch (e) { showError(e); }
  }
  document.getElementById("br-load").addEventListener("click", loadBridge);

  /* ---------- Πίνακας ΕΛΚΕ ---------- */

  function callRowHtml(c) {
    var days = c.days_left === null || c.days_left === undefined ? "—" : c.days_left;
    var pill = (c.days_left !== null && c.days_left >= 0 && c.days_left <= 14)
      ? '<span class="fs-pill danger">' + t("st.expiring", { n: c.days_left }) + "</span>"
      : '<span class="fs-pill neutral">' + t("common.days_short", { n: days }) + "</span>";
    return '<div class="fs-row"><div class="fs-row-main">' +
      '<div class="fs-row-title">' + esc(c.title) + "</div>" +
      '<div class="fs-row-meta">' +
      ((c.matched_keywords || []).join(", ") || "") +
      (c.budget_eur ? " · " + fmtEur(c.budget_eur) : "") +
      (c.deadline ? " · " + c.deadline : "") + "</div></div>" + pill + "</div>";
  }

  async function loadDashboard() {
    clearError();
    try {
      var d = await tsApi(withLang("/api/fundsense/dashboard"));
      show(document.getElementById("dash-noinst"), !d.has_institution);
      document.getElementById("dash-relevant").textContent =
        fmtNum(d.stats.relevant_calls);
      document.getElementById("dash-closing").textContent =
        fmtNum(d.stats.closing_soon);
      document.getElementById("dash-active").textContent =
        fmtNum(d.stats.projects_active);
      document.getElementById("dash-submitted").textContent =
        fmtNum(d.stats.submitted);
      document.getElementById("dash-closing-list").innerHTML =
        (d.closing_soon || []).map(callRowHtml).join("") ||
        '<div class="fs-empty">' + esc(t("common.empty")) + "</div>";
      document.getElementById("dash-relevant-list").innerHTML =
        (d.relevant_calls || []).slice(0, 15).map(callRowHtml).join("") ||
        '<div class="fs-empty">' + esc(t("common.empty")) + "</div>";
      var tbody = document.getElementById("dash-projects");
      var empty = document.getElementById("dash-projects-empty");
      tbody.innerHTML = "";
      if (!d.projects || !d.projects.length) { show(empty, true); }
      else {
        show(empty, false);
        d.projects.forEach(function (p) {
          var tr = document.createElement("tr");
          tr.innerHTML = "<td><div class='fs-row-title'>" + esc(p.title) +
            "</div></td><td>" + esc(p.owner_name || "—") + "</td>" +
            "<td><span class='fs-pill info'>" + esc(t("st." + p.status)) +
            "</span></td><td class='fs-row-meta'>" +
            (p.updated_at ? p.updated_at.slice(0, 10) : "—") + "</td>";
          tbody.appendChild(tr);
        });
      }
      document.getElementById("dash-weak").textContent =
        d.weak_hits ? t("dash.weak_note", { n: d.weak_hits }) : "";
      document.getElementById("dash-method").textContent = d.methodology || "";
      loadOutcomeRoi();
      loadInstitutionAlerts();
    } catch (e) { showError(e); }
  }

  var _alertsCache = [];
  async function loadInstitutionAlerts() {
    try {
      var d = await tsApi(withLang("/api/fundsense/alerts"));
      _alertsCache = d.alerts || [];
      var list = document.getElementById("alerts-list");
      if (!list) return;
      if (!_alertsCache.length) {
        list.innerHTML = '<div class="fs-empty">' +
          esc(t("dash.alerts.empty")) + "</div>";
        return;
      }
      list.innerHTML = _alertsCache.map(function (a) {
        var chip = a.severity === "warning"
          ? '<span class="fs-pill warn">!</span>'
          : '<span class="fs-pill info">i</span>';
        var label = a.kind === "deadline_soon"
          ? t("dash.alerts.deadline", { d: a.days_left || 0 })
          : (a.kind === "call_updated"
            ? t("dash.alerts.updated")
            : t("dash.alerts.new"));
        return '<div class="fs-row" style="' +
          (a.seen ? "opacity:.5;" : "") + '">' + chip + " " +
          esc(label) + ": <strong>" + esc(a.title || a.source_id) +
          "</strong>" + (a.program ? ' <span class="fs-row-meta">· ' +
            esc(a.program) + "</span>" : "") + "</div>";
      }).join("");
      var btn = document.getElementById("alerts-seen-btn");
      if (btn) {
        btn.onclick = async function () {
          var keys = _alertsCache.filter(function (a) {
            return !a.seen; }).map(function (a) { return a.key; });
          if (!keys.length) return;
          try {
            await tsApi("/api/fundsense/alerts/seen", {
              method: "POST", body: JSON.stringify({ keys: keys }),
            });
            loadInstitutionAlerts();
          } catch (e) { /* ignore */ }
        };
      }
    } catch (e) { /* alerts optional */ }
  }

  async function loadOutcomeRoi() {
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/outcomes/analytics?days=365"));
      var f = d.funnel || {};
      document.getElementById("roi-won").textContent =
        d.won_eur ? fmtEur(d.won_eur) : "\u2014";
      document.getElementById("roi-pipeline").textContent =
        d.pipeline_eur ? fmtEur(d.pipeline_eur) : "\u2014";
      document.getElementById("roi-rate").textContent =
        d.won_rate === null || d.won_rate === undefined
          ? "\u2014 (n<3)" : Math.round(d.won_rate * 100) + "%";
      document.getElementById("roi-cycle").textContent =
        d.median_cycle_days === null || d.median_cycle_days === undefined
          ? "\u2014" : d.median_cycle_days + " " + t("dash.roi.days");
      var tb = document.getElementById("roi-programs");
      tb.innerHTML = "";
      (d.programs || []).forEach(function (p) {
        var tr = document.createElement("tr");
        tr.innerHTML = "<td>" + esc(p.program) + "</td><td>" +
          fmtNum(p.applied) + "</td><td>" + fmtNum(p.won) + "</td><td>" +
          fmtNum(p.lost) + "</td><td>" +
          (p.won_rate === null || p.won_rate === undefined
            ? "\u2014" : Math.round(p.won_rate * 100) + "%") +
          "</td><td>" + (p.awarded_eur ? fmtEur(p.awarded_eur) : "\u2014") +
          "</td>";
        tb.appendChild(tr);
      });
      document.getElementById("roi-notes").textContent =
        (d.notes || []).join(" ");
    } catch (e) { /* ROI panel is optional */ }
  }
  document.getElementById("dash-noinst-link").addEventListener(
    "click", function () { activate("institution"); });

  /* ---------- Συνεργασίες (Partner finder) ---------- */

  async function loadPartners() {
    clearError();
    var kw = document.getElementById("pt-keywords").value.trim();
    var qs = "?limit=25";
    if (kw) qs += "&keywords=" + encodeURIComponent(kw);
    try {
      var d = await tsApi(withLang("/api/fundsense/partners" + qs));
      document.getElementById("pt-stats").textContent = t("pt.stats", {
        p: d.stats.projects_matched,
        w: d.stats.projects_with_participants || 0,
        k: d.stats.weak || 0,
      });
      document.getElementById("pt-method").textContent = d.methodology || "";
      var tbody = document.getElementById("pt-rows");
      var empty = document.getElementById("pt-empty");
      tbody.innerHTML = "";
      if (!d.partners || !d.partners.length) { show(empty, true); return; }
      show(empty, false);
      d.partners.forEach(function (p) {
        var roleChip = p.coordinator_count
          ? '<span class="fs-pill good">' + esc(t("pt.role.coordinator")) +
            " ×" + p.coordinator_count + "</span>"
          : '<span class="fs-pill neutral">' + esc(t("pt.role.participant")) +
            "</span>";
        var samples = (p.projects || []).slice(0, 2).map(function (x) {
          return x.url
            ? '<a href="' + esc(x.url) +
              '" target="_blank" rel="noopener" style="color:var(--fs-emerald-deep)">' +
              esc(x.acronym || x.source_id) + "</a>"
            : esc(x.acronym || x.source_id || "");
        }).join(", ");
        var tr = document.createElement("tr");
        tr.innerHTML = "<td><div class='fs-row-title'>" + esc(p.name) +
          "</div><div class='fs-row-meta'>" + samples + "</div></td>" +
          "<td>" + esc(p.country || "—") + "</td>" +
          "<td>" + roleChip + "</td>" +
          "<td class='num'>" + fmtNum(p.projects_count) + "</td>" +
          "<td class='num'>" + fmtEur(p.total_ec_eur) + "</td>";
        tbody.appendChild(tr);
      });
    } catch (e) { showError(e); }
  }
  document.getElementById("pt-load").addEventListener("click", loadPartners);

  /* ---------- Στοιχεία ιδρύματος ---------- */

  function departmentsToText(departments) {
    return (departments || []).map(function (d) {
      return (d.name || "") + ": " + ((d.keywords || []).join(", "));
    }).join("\n");
  }

  function textToDepartments(text) {
    return String(text || "").split("\n").map(function (line) {
      var idx = line.indexOf(":");
      if (idx < 0) {
        var name = line.trim();
        return name ? { name: name, keywords: [] } : null;
      }
      var name = line.slice(0, idx).trim();
      var keywords = line.slice(idx + 1).split(",")
        .map(function (s) { return s.trim(); }).filter(Boolean);
      return name ? { name: name, keywords: keywords } : null;
    }).filter(Boolean);
  }

  async function loadInstitution() {
    clearError();
    try {
      if (state.segment === undefined) {
        try {
          var me = await tsApi("/api/auth/me");
          state.segment = me.segment || "supplier";
        } catch (e) { state.segment = null; }
      }
      var hint = document.getElementById("inst-hint");
      if (hint) {
        if (state.segment && state.segment !== "institution") {
          hint.textContent = t("inst.company_hint");
          show(hint, true);
        } else {
          show(hint, false);
        }
      }
      var d = await tsApi(withLang("/api/fundsense/institution"));
      if (d.exists) {
        document.getElementById("inst-name").value = d.name || "";
        document.getElementById("inst-vat").value = d.vat || "";
        document.getElementById("inst-country").value = d.country || "GR";
        document.getElementById("inst-pic").value = d.pic || "";
        document.getElementById("inst-departments").value =
          departmentsToText(d.departments);
      }
    } catch (e) { showError(e); }
  }

  async function saveInstitution() {
    var err = document.getElementById("inst-error");
    show(err, false);
    var name = document.getElementById("inst-name").value.trim();
    if (!name) {
      err.textContent = t("errors.title_required");
      show(err, true);
      return;
    }
    var payload = {
      name: name,
      vat: document.getElementById("inst-vat").value.trim() || null,
      country: (document.getElementById("inst-country").value.trim() || "GR")
        .toUpperCase(),
      pic: document.getElementById("inst-pic").value.trim() || null,
      departments: textToDepartments(
        document.getElementById("inst-departments").value),
    };
    try {
      await tsApi(withLang("/api/fundsense/institution"), {
        method: "PUT", body: JSON.stringify(payload),
      });
      var ok = document.getElementById("inst-saved");
      show(ok, true);
      setTimeout(function () { show(ok, false); }, 2500);
      state.loaded.dashboard = false;
    } catch (e) { showError(e); }
  }
  document.getElementById("inst-save").addEventListener("click", saveInstitution);
  document.getElementById("pj-save").addEventListener("click", async function () {
    if (!state.currentProject) return;
    try {
      await tsApi(withLang("/api/fundsense/projects/" +
                           encodeURIComponent(state.currentProject)), {
        method: "PATCH",
        body: JSON.stringify({
          status: document.getElementById("pj-status").value,
          owner_name: document.getElementById("pj-owner").value.trim() || null,
        }),
      });
      var ok = document.getElementById("pj-save-ok");
      show(ok, true);
      setTimeout(function () { show(ok, false); }, 2000);
      await loadProjects();
    } catch (e) { showError(e); }
  });

  /* ---------- Έργα (Project Twins) ---------- */

  function fitBadge(v) {
    if (v === "match") return '<span class="fs-pill good">' + t("fit.match") + "</span>";
    if (v === "mismatch") return '<span class="fs-pill neutral">' + t("fit.mismatch") + "</span>";
    return '<span class="fs-pill warn">' + t("fit.unknown") + "</span>";
  }

  async function loadProjects() {
    clearError();
    try {
      var d = await tsApi(withLang("/api/fundsense/projects"));
      renderProjectList(d.items || []);
    } catch (e) { showError(e); }
  }

  function renderProjectList(items) {
    var el = document.getElementById("pj-list");
    if (!items.length) {
      el.innerHTML = '<div class="fs-empty">' + esc(t("pj.empty")) + "</div>";
      return;
    }
    el.innerHTML = items.map(function (p) {
      var done = (p.readiness || []).filter(function (i) { return i.done; }).length;
      var total = (p.readiness || []).length;
      var chips = (p.sectors || []).slice(0, 3).map(function (s) {
        return '<span class="fs-pill neutral">' + esc(s) + "</span>";
      }).concat((p.research_fields || []).slice(0, 3).map(function (f) {
        return '<span class="fs-pill info">' + esc(f) + "</span>";
      })).join(" ");
      return '<div class="fs-panel" style="margin-bottom:0"><div class="fs-panel-body" style="display:flex;align-items:center;justify-content:space-between;gap:14px;flex-wrap:wrap">' +
        '<div style="min-width:0"><div class="fs-row-title" style="font-size:14px">' +
        esc(p.title) + "</div>" +
        '<div style="margin-top:6px;display:flex;gap:6px;flex-wrap:wrap">' + chips + "</div>" +
        '<div class="fs-row-meta" style="margin-top:6px">' +
        t("pj.readiness_score", { done: done, total: total }) +
        (p.budget_eur ? " · " + fmtEur(p.budget_eur) : "") +
        (p.trl ? " · TRL " + p.trl : "") +
        (p.duration_months ? " · " + p.duration_months + "m" : "") +
        (p.status ? " · " + t("st." + p.status) : "") + "</div></div>" +
        '<div style="display:flex;gap:8px">' +
        '<button data-action="matches" data-id="' + p.id + '" class="fs-btn fs-btn-primary fs-btn-sm">' +
        esc(t("pj.btn.matches")) + "</button>" +
        '<button data-action="delete" data-id="' + p.id + '" class="fs-btn fs-btn-danger fs-btn-sm">' +
        esc(t("pj.btn.delete")) + "</button>" +
        "</div></div></div>";
    }).join("");
  }

  async function createProject() {
    var err = document.getElementById("pj-error");
    show(err, false);
    var title = document.getElementById("pj-title").value.trim();
    if (!title) {
      err.textContent = t("errors.title_required");
      show(err, true);
      return;
    }
    var keywords = document.getElementById("pj-keywords").value
      .split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    var consortium = document.getElementById("pj-consortium").value
      .split("\n").map(function (line) {
        var parts = line.split(",").map(function (s) { return s.trim(); });
        if (!parts[0]) return null;
        return { name: parts[0], country: parts[1] || null,
                 role: parts[2] || null };
      }).filter(Boolean);
    var trl = document.getElementById("pj-trl").value;
    var budget = document.getElementById("pj-budget").value;
    var researchFields = document.getElementById("pj-fields").value
      .split(",").map(function (s) { return s.trim(); }).filter(Boolean);
    var duration = document.getElementById("pj-duration").value;
    var payload = {
      title: title,
      summary: document.getElementById("pj-summary").value.trim() || null,
      keywords: keywords,
      research_fields: researchFields,
      duration_months: duration ? Number(duration) : null,
      consortium: consortium,
      trl: trl ? Number(trl) : null,
      budget_eur: budget ? Number(budget) : null,
    };
    try {
      await tsApi(withLang("/api/fundsense/projects"), {
        method: "POST", body: JSON.stringify(payload),
      });
      ["pj-title", "pj-summary", "pj-keywords", "pj-consortium",
       "pj-budget", "pj-fields", "pj-duration"].forEach(function (id) {
        document.getElementById(id).value = "";
      });
      await loadProjects();
    } catch (e) { showError(e); }
  }

  async function deleteProject(id) {
    try {
      await tsApi("/api/fundsense/projects/" + encodeURIComponent(id),
                  { method: "DELETE" });
      show(document.getElementById("pj-detail"), false);
      show(document.getElementById("pj-proposal"), false);
      await loadProjects();
    } catch (e) { showError(e); }
  }

  async function showMatches(id) {
    clearError();
    state.currentProject = id;
    try {
      var d = await tsApi(withLang("/api/fundsense/projects/" +
                          encodeURIComponent(id) + "/matches?limit=50"));
      state.currentProjectData = d.project || null;
      show(document.getElementById("pj-detail"), true);
      document.getElementById("pj-detail-title").textContent = d.project.title;
      document.getElementById("pj-status").value =
        d.project.status || "idea";
      document.getElementById("pj-owner").value = d.project.owner_name || "";
      document.getElementById("pj-detail-chip").textContent =
        t("pj.matches_chip", { m: d.stats.fit.match, t: d.stats.total });
      document.getElementById("pj-readiness").innerHTML =
        (d.project.readiness || []).map(function (i) {
          return '<div class="' + (i.done ? "ok" : "bad") + '">' +
            (i.done ? "✓ " : "✗ ") + esc(i.label) + "</div>";
        }).join("");
      document.getElementById("pj-actions").innerHTML =
        (d.next_actions || []).map(function (a) {
          return "<div>→ " + esc(a) + "</div>";
        }).join("");
      document.getElementById("pj-matches").innerHTML =
        (d.rows || []).slice(0, 30).map(function (r) {
          var f = r.fit || {};
          var compileBtn = f.verdict === "match"
            ? '<button data-action="compile" data-source="' +
              esc(r.source_id) +
              '" class="fs-btn fs-btn-ghost fs-btn-sm">' +
              esc(t("pj.btn.proposal")) + "</button>"
            : "";
          var gapsBtn = '<button data-action="gaps" data-source="' +
            esc(r.source_id) +
            '" class="fs-btn fs-btn-ghost fs-btn-sm">' +
            esc(t("joint.gaps_btn")) + "</button>";
          return '<div class="fs-row"><div class="fs-row-main">' +
            '<div class="fs-row-title">' + esc(r.title) + "</div>" +
            '<div class="fs-row-meta">' + (r.deadline || "—") + " · " +
            fmtEur(r.budget_eur) +
            (r.days_left !== null && r.days_left !== undefined
              ? " · " + t("common.days_short", { n: r.days_left }) : "") +
            "</div></div>" +
            '<div style="display:flex;align-items:center;gap:8px">' +
            fitBadge(f.verdict) + gapsBtn + compileBtn + "</div></div>";
        }).join("") || '<div class="fs-empty">' + esc(t("pj.no_matches")) + "</div>";
      document.getElementById("pj-detail").scrollIntoView(
        { behavior: "smooth" });
    } catch (e) { showError(e); }
  }

  document.getElementById("pj-create").addEventListener("click", createProject);
  document.getElementById("pj-list").addEventListener("click", function (ev) {
    var btn = ev.target.closest("button[data-action]");
    if (!btn) return;
    if (btn.dataset.action === "matches") showMatches(btn.dataset.id);
    if (btn.dataset.action === "delete") deleteProject(btn.dataset.id);
  });
  document.getElementById("pj-matches").addEventListener("click", function (ev) {
    var btn = ev.target.closest("button[data-action='compile']");
    if (btn) compileProposal(btn.dataset.source);
    var gaps = ev.target.closest("button[data-action='gaps']");
    if (gaps) loadJointGaps(gaps.dataset.source);
  });

  /* ---------- Joint Project (κοινό έργο εταιρείας × ιδρύματος) ---------- */

  async function draftJoint() {
    clearError();
    var note = document.getElementById("pj-joint-note");
    try {
      var d = await tsApi(withLang("/api/fundsense/joint/draft"));
      var p = (d.draft || {}).project || {};
      document.getElementById("pj-title").value = p.title || "";
      document.getElementById("pj-summary").value = p.summary || "";
      document.getElementById("pj-keywords").value =
        (p.keywords || []).join(", ");
      document.getElementById("pj-fields").value =
        (p.research_fields || []).join(", ");
      document.getElementById("pj-consortium").value = (p.consortium || [])
        .map(function (c) {
          return [c.name, c.country || "", c.role || ""].join(", ");
        }).join("\n");
      var lines = [t("joint.prefilled",
                     { n: (d.draft.prefilled || []).length })];
      if ((d.draft.missing || []).indexOf("institution") >= 0) {
        lines.push(t("joint.no_institution"));
      }
      var calls = d.calls || [];
      if (calls.length) {
        lines.push(t("joint.calls", { n: calls.length }) + " " +
          calls.slice(0, 3).map(function (c) {
            return String(c.title || "").slice(0, 70);
          }).join(" · "));
      }
      note.innerHTML = lines.map(esc).join("<br>");
      show(note, true);
      document.getElementById("pj-title").scrollIntoView(
        { behavior: "smooth", block: "center" });
    } catch (e) { showError(e); }
  }

  async function loadJointGaps(sourceId) {
    if (!state.currentProject) return;
    clearError();
    openModal(t("joint.gaps_title"));
    var body = modalBody();
    body.textContent = t("as.thinking");
    try {
      var d = await tsApi(withLang(
        "/api/fundsense/joint/gaps?project_id=" +
        encodeURIComponent(state.currentProject) +
        "&source_id=" + encodeURIComponent(sourceId)));
      var html = "";
      var gaps = d.gaps || [];
      html += '<div class="fs-row-meta" style="font-weight:700">' +
        esc(t("joint.gaps_missing")) + "</div>";
      html += gaps.length
        ? '<ul style="margin:6px 0 0 18px;font-size:12.5px">' +
          gaps.map(function (g) {
            return "<li>" + esc(g) + "</li>";
          }).join("") + "</ul>"
        : '<div class="fs-row-meta">' + esc(t("joint.gaps_none")) + "</div>";
      var partners = d.partners || [];
      html += '<div class="fs-row-meta" style="font-weight:700;' +
        'margin-top:14px">' + esc(t("joint.partners")) + "</div>";
      if (partners.length) {
        partners.forEach(function (p) {
          var url = (p.projects && p.projects[0] && p.projects[0].url)
            || null;
          html += '<div class="fs-simrow"><div class="fs-row-title">' +
            esc(p.name) + (p.country
              ? ' <span class="fs-pill neutral">' + esc(p.country) +
                "</span>" : "") +
            ' <button type="button" class="fs-btn fs-btn-ghost fs-btn-sm" ' +
            'data-add-name="' + esc(p.name) + '" data-add-country="' +
            esc(p.country || "") + '">' + esc(t("joint.add_partner")) +
            "</button></div>" +
            '<div class="fs-row-meta">' +
            (p.projects_count || 0) + " " + esc(t("joint.projects_short")) +
            (p.coordinator_count
              ? " · coord " + p.coordinator_count : "") +
            (url ? ' · <a href="' + esc(url) + '" target="_blank" ' +
              'rel="noopener" style="color:var(--fs-emerald-deep);' +
              'font-weight:600">CORDIS →</a>' : "") + "</div></div>";
        });
      } else {
        html += '<div class="fs-row-meta">' +
          esc(t("joint.no_partners")) + "</div>";
      }
      html += '<div class="fs-row-meta" style="margin-top:12px">' +
        esc(d.note || "") + "</div>";
      body.innerHTML = html;
      body.querySelectorAll("button[data-add-name]").forEach(function (btn) {
        btn.addEventListener("click", function () {
          addPartnerToConsortium(
            sourceId, btn.getAttribute("data-add-name"),
            btn.getAttribute("data-add-country"), btn);
        });
      });
    } catch (e) {
      closeModal();
      showError(e);
    }
  }

  async function addPartnerToConsortium(sourceId, name, country, btn) {
    if (!state.currentProject || !state.currentProjectData) return;
    var consortium = (state.currentProjectData.consortium || []).slice();
    var exists = consortium.some(function (c) {
      return String(c.name || "").toLowerCase() ===
             String(name || "").toLowerCase();
    });
    if (!exists) {
      consortium.push({ name: name, country: country || null,
                        role: "partner" });
      try {
        await tsApi(withLang("/api/fundsense/projects/" +
          encodeURIComponent(state.currentProject)),
          { method: "PATCH", body: { consortium: consortium } });
      } catch (e) { showError(e); return; }
      state.currentProjectData.consortium = consortium;
    }
    if (btn) {
      btn.textContent = t("joint.added");
      btn.disabled = true;
    }
    loadJointGaps(sourceId);
  }
  document.getElementById("pj-joint").addEventListener("click", draftJoint);

  /* ---------- Φάκελος πρότασης (Proposal Compiler) ---------- */

  function packageToMarkdown(pkg) {
    var lines = [];
    lines.push("# " + (pkg.meta.project.title || ""));
    lines.push("");
    lines.push("> " + pkg.disclaimer);
    lines.push("");
    lines.push("**" + t("opp.th.call") + ":** " +
               (pkg.meta.opportunity.title || "") +
               " (" + (pkg.meta.opportunity.source || "") + ":" +
               (pkg.meta.opportunity.source_id || "") + ")");
    lines.push("");
    (pkg.sections || []).forEach(function (s) {
      lines.push("## " + s.title);
      lines.push("");
      lines.push(s.content_md);
      lines.push("");
      if (s.ai_content_md) {
        lines.push("**" + t("pp.ai_label") + "**");
        lines.push("");
        lines.push(s.ai_content_md);
        lines.push("");
      }
    });
    if (pkg.ai && pkg.ai.draft) {
      lines.push("> " + pkg.ai.note);
      lines.push("");
    }
    lines.push("## " + t("pp.evidence"));
    lines.push("");
    lines.push("| " + t("pp.claim") + " | " + t("pp.evidence_col") + " | " +
               t("pp.source_col") + " |");
    lines.push("|---|---|---|");
    (pkg.evidence_map || []).forEach(function (e) {
      lines.push("| " + e.claim + " | " + e.evidence + " | " + e.source + " |");
    });
    lines.push("");
    lines.push("## " + t("pp.checks"));
    lines.push("");
    (pkg.checks || []).forEach(function (c) {
      lines.push("- [" + c.severity + "] " + c.message);
    });
    if ((pkg.gaps || []).length) {
      lines.push("");
      lines.push("## " + t("pp.gaps"));
      lines.push("");
      pkg.gaps.forEach(function (g) { lines.push("- " + g); });
    }
    lines.push("");
    lines.push("_Compiler " + pkg.version + " — " + pkg.generated_at + "_");
    return lines.join("\n");
  }

  function renderProposal(pkg) {
    show(document.getElementById("pj-proposal"), true);
    document.getElementById("pp-title").textContent =
      t("pp.title", { acronym: pkg.meta.project.acronym });
    document.getElementById("pp-disclaimer").textContent = pkg.disclaimer;
    document.getElementById("pp-totals").textContent = t("pp.totals", {
      s: pkg.totals.sections, e: pkg.totals.evidence_items,
      p: pkg.totals.placeholders, b: pkg.totals.blockers,
      f: pkg.totals.similar_funded,
    });
    document.getElementById("pp-sections").innerHTML =
      ((pkg.ai && pkg.ai.draft)
        ? '<div class="fs-note" style="margin-bottom:10px">' +
          esc(pkg.ai.note) + "</div>" : "") +
      (pkg.sections || []).map(function (s) {
        return '<div class="fs-section"><h3>' + esc(s.title) + "</h3>" +
          "<pre>" + esc(s.content_md) + "</pre>" +
          (s.ai_content_md
            ? '<div class="fs-row-meta" style="font-weight:700;margin:10px 0 4px">' +
              esc(t("pp.ai_label")) + "</div><pre>" +
              esc(s.ai_content_md) + "</pre>"
            : "") + "</div>";
      }).join("");
    document.getElementById("pp-evidence").innerHTML =
      '<table class="fs-table"><thead><tr>' +
      "<th>" + esc(t("pp.claim")) + "</th>" +
      "<th>" + esc(t("pp.evidence_col")) + "</th>" +
      "<th>" + esc(t("pp.source_col")) + "</th></tr></thead><tbody>" +
      (pkg.evidence_map || []).map(function (e) {
        return "<tr><td>" + esc(e.claim) + "</td><td>" + esc(e.evidence) +
          '</td><td class="fs-row-meta">' + esc(e.source) + "</td></tr>";
      }).join("") + "</tbody></table>";
    var sevClass = { blocker: "bad", warning: "warn", info: "" };
    document.getElementById("pp-checks").innerHTML =
      (pkg.checks || []).map(function (c) {
        var cls = sevClass[c.severity] || "";
        return '<div class="' + cls + '">• ' + esc(c.message) + "</div>";
      }).join("");
    document.getElementById("pp-gaps").innerHTML =
      (pkg.gaps || []).map(function (g) {
        return '<div class="bad">✗ ' + esc(g) + "</div>";
      }).join("") || '<div class="ok">' + esc(t("pp.no_gaps")) + "</div>";
    document.getElementById("pj-proposal").scrollIntoView(
      { behavior: "smooth" });
  }

  async function compileProposal(sourceId) {
    if (!state.currentProject) return;
    clearError();
    try {
      var d = await tsApi(
        withLang("/api/fundsense/projects/" +
                 encodeURIComponent(state.currentProject) + "/compile"),
        { method: "POST",
          body: JSON.stringify({
            source_id: sourceId,
            ai: !!(document.getElementById("pj-ai") &&
                   document.getElementById("pj-ai").checked),
          }) });
      state.lastPackage = d.package;
      renderProposal(d.package);
    } catch (e) { showError(e); }
  }

  document.getElementById("pp-copy").addEventListener("click", function () {
    if (!state.lastPackage) return;
    navigator.clipboard.writeText(packageToMarkdown(state.lastPackage));
    alert(t("pp.copied"));
  });
  document.getElementById("pp-download").addEventListener("click", function () {
    if (!state.lastPackage) return;
    var md = packageToMarkdown(state.lastPackage);
    var blob = new Blob([md], { type: "text/markdown;charset=utf-8" });
    var a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = "proposal-" +
      (state.lastPackage.meta.project.acronym || "draft") + ".md";
    document.body.appendChild(a);
    a.click();
    document.body.removeChild(a);
    URL.revokeObjectURL(a.href);
  });

  /* ---------- boot ---------- */

  if (!localStorage.getItem("ts_token")) {
    window.location.href = "/login";
    return;
  }
  if (window.fsApplyI18n) window.fsApplyI18n();
  activate("overview");
})();
