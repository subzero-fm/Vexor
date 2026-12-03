const form = document.getElementById("lookup");
const usernameInput = document.getElementById("username");
const statusEl = document.getElementById("status");
const errorEl = document.getElementById("error");
const reportEl = document.getElementById("report");
const runBtn = document.getElementById("run");
const pagesSelect = document.getElementById("pages");
let runId = 0; // bumps per lookup so a slow narrative can't land on a newer dossier

const STATUS_LABEL = {
  active: "active",
  deleted_by_user: "deleted by user",
  removed_by_mod: "removed by mod",
};

function pill(status) {
  const s = STATUS_LABEL[status] ? status : "active";
  return `<span class="pill st-${s}">${STATUS_LABEL[s]}</span>`;
}

// Minimal Markdown for the model narrative. Escapes first, so only the tags
// produced here can reach the DOM: the model's output is shaped by untrusted text.
// Each heading opens a sub-card; bullets with a bold lead-in get a styled label;
// "quoted phrases" are highlighted; an italic-only line becomes a footnote.
function renderMarkdown(md) {
  const inline = (s) =>
    escapeHtml(s)
      .replace(/^\*\*(.+?)\*\*:?\s*/, '<span class="lead">$1</span> ')
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*(?!\s)(.+?)\*(?!\*)/g, "$1<em>$2</em>")
      .replace(/(^|\W)_(?!\s)(.+?)_(?=\W|$)/g, "$1<em>$2</em>")
      .replace(/(?:&quot;|“)([^<]{2,160}?)(?:&quot;|”)/g, '<q class="quote">$1</q>');
  const out = [];
  let list = null;
  let para = [];
  let card = false;
  const flushPara = () => { if (para.length) out.push(`<p>${inline(para.join(" "))}</p>`); para = []; };
  const flushList = () => { if (list) out.push(`<ul>${list.join("")}</ul>`); list = null; };
  const closeCard = () => { flushPara(); flushList(); if (card) out.push("</section>"); card = false; };
  for (const raw of String(md || "").split(/\r?\n/)) {
    const line = raw.trim();
    const heading = line.match(/^#{1,6}\s+(.*)$/);
    const bullet = line.match(/^[-*•]\s+(.*)$/);
    const footnote = line.match(/^([*_])(?![*_\s])(.+?)\1$/);
    if (heading) {
      closeCard();
      out.push(`<section class="ncard"><h4>${inline(heading[1]).replace(/<\/?span[^>]*>/g, "")}</h4>`);
      card = true;
    } else if (bullet) { flushPara(); (list ||= []).push(`<li>${inline(bullet[1])}</li>`); }
    else if (footnote && !bullet) { closeCard(); out.push(`<p class="nfoot">${escapeHtml(footnote[2])}</p>`); }
    else if (!line) { flushPara(); flushList(); }
    else { flushList(); para.push(line); }
  }
  closeCard();
  return out.join("");
}

const PENDING_LABEL = {
  single: "Sonnet is generating the deep profile… showing the stats sketch meanwhile",
  two_pass: "Analyzing full archive across chronological passes… (Haiku digests → Sonnet report)",
};

function setSummary(text, source, pending = false, note = "", mode = "single") {
  const el = document.getElementById("summary");
  const label = document.getElementById("summary-source");
  el.innerHTML = renderMarkdown(text);
  el.classList.toggle("is-pending", pending);
  label.classList.toggle("pending", pending);
  label.textContent = pending
    ? PENDING_LABEL[mode] || PENDING_LABEL.single
    : (source === "claude" ? "claude narrative (local CLI)" : "stats sketch") + (note ? ` · ${note}` : "");
}

async function loadDeferredSummary(id, myRun) {
  try {
    const res = await fetch(`/api/summary/${encodeURIComponent(id)}`);
    const data = await res.json();
    if (myRun !== runId) return;
    if (!res.ok) throw new Error(data.detail || "summary failed");
    const d = data.digest;
    const coverage = d && data.summary_source === "claude"
      ? `full archive: ${d.chunks_ok}/${d.chunks_total} chunks, ${fmt.format(d.items_digested)} of ${fmt.format(d.public_items)} items`
      : "";
    setSummary(
      data.summary,
      data.summary_source,
      false,
      data.summary_source === "claude" ? coverage : "Claude unavailable or timed out"
    );
  } catch {
    if (myRun !== runId) return;
    const el = document.getElementById("summary");
    el.classList.remove("is-pending");
    const label = document.getElementById("summary-source");
    label.classList.remove("pending");
    label.textContent = "stats sketch · deep profile unavailable";
  }
}

function rankedList(rows, render, emptyText) {
  if (!rows || !rows.length) return `<li class="empty">${emptyText}</li>`;
  return rows.map(render).join("");
}

const fmt = new Intl.NumberFormat();

function showError(message) {
  errorEl.hidden = !message;
  errorEl.textContent = message || "";
}

function setBusy(busy, label) {
  runBtn.disabled = busy;
  document.getElementById("demo").disabled = busy;
  pagesSelect.disabled = busy;
  document.body.classList.toggle("is-busy", busy); // drives the scanning loader in style.css
  statusEl.textContent = label;
}

function ageLabel(days) {
  if (days >= 365) return `${(days / 365.25).toFixed(1)}y`;
  return `${days}d`;
}

function render(data) {
  const p = data.profile;
  reportEl.hidden = false;
  document.getElementById("file-no").textContent = data.demo
    ? "FILE 000 — DEMO SAMPLE"
    : `FILE ${p.id || "—"}`;
  document.getElementById("handle").textContent = `u/${p.username}`;
  const since = p.created_iso
    ? `created ${p.created_iso.slice(0, 10)}`
    : `archived since ${p.earliest_item_iso ? p.earliest_item_iso.slice(0, 10) : "unknown"}`;
  const via = p.sources && p.sources.length ? ` · via ${p.sources.join(" + ")}` : "";
  const partial = p.arctic_down ? " (Arctic Shift down: PullPush only)" : "";
  document.getElementById("meta").textContent =
    `${since} · ${p.subreddit_count} communities in sample · ${p.activity_span_days}d span${via}${partial}`;

  const avatar = document.getElementById("avatar");
  if (p.icon_img) {
    avatar.src = p.icon_img;
    avatar.hidden = false;
  } else {
    avatar.hidden = true;
  }

  const stats = [
    p.total_karma == null
      ? ["Score (sample)", fmt.format(p.sampled_score || 0)]
      : ["Karma", fmt.format(p.total_karma)],
    ["Age", p.account_age_days == null ? "—" : ageLabel(p.account_age_days)],
    ["Comments", fmt.format(p.fetched_comments || 0)],
    ["Posts", fmt.format(p.fetched_submissions || 0)],
    ["Per day", p.posts_per_day ?? 0],
    ["Avg comment", p.avg_comment_score ?? 0],
  ];
  document.getElementById("stats").innerHTML = stats
    .map(([label, value]) => `<div class="stat"><b>${value}</b><span>${label}</span></div>`)
    .join("");

  const removal = p.removal || {};
  const badge = (key, label) => {
    const r = removal[key] || { total: 0, pct: 0, comments: 0, submissions: 0 };
    return `<span class="badge st-${key}" title="${r.submissions} posts, ${r.comments} comments">` +
      `${label}: ${fmt.format(r.total)} (${r.pct}%)</span>`;
  };
  document.getElementById("removal").innerHTML =
    badge("deleted_by_user", "Deleted by user") + badge("removed_by_mod", "Removed by mod");

  setSummary(data.summary, data.summary_source, data.summary_pending, "", data.summary_mode);

  const maxItems = Math.max(1, ...p.subreddits.map((s) => s.items));
  document.getElementById("subs").innerHTML = p.subreddits
    .slice(0, 12)
    .map((s) => {
      const width = Math.round((s.items / maxItems) * 100);
      return `<li>
        <div class="row"><span>r/${s.name}</span><span>${s.items}</span></div>
        <div class="track"><div class="fill" style="width:${width}%"></div></div>
      </li>`;
    })
    .join("");

  const hours = p.hourly_utc || [];
  const maxH = Math.max(1, ...hours);
  document.getElementById("hours").innerHTML = hours
    .map((n) => `<i title="${n}" style="height:${Math.max(8, (n / maxH) * 100)}%"></i>`)
    .join("");

  document.getElementById("words").innerHTML = (p.top_words || [])
    .slice(0, 18)
    .map((w) => `<li>${w.word} ${w.count}</li>`)
    .join("");

  const samples = [
    ...(p.top_submissions || []).slice(0, 3).map((s) => ({
      kind: "post",
      sub: s.subreddit,
      text: s.title,
      href: s.permalink,
      score: s.score,
      status: s.removal_status,
    })),
    ...(p.top_comments || []).slice(0, 3).map((c) => ({
      kind: "comment",
      sub: c.subreddit,
      text: c.body,
      href: c.permalink,
      score: c.score,
      status: c.removal_status,
    })),
  ];
  document.getElementById("samples").innerHTML = samples
    .map(
      (s) => `<li>
        <div class="sub">r/${escapeHtml(s.sub || "")} · ${s.kind} · ${s.score}${pill(s.status)}</div>
        <a href="${escapeHtml(s.href || "#")}" target="_blank" rel="noreferrer">${escapeHtml(s.text || "")}</a>
      </li>`
    )
    .join("");

  document.getElementById("controversial").innerHTML = rankedList(
    p.controversial_samples,
    (i) => `<li>
        <div class="sub">r/${escapeHtml(i.subreddit)} · ${i.kind} · <span class="${i.score < 0 ? "score-neg" : ""}">${i.score}</span></div>
        <a href="${escapeHtml(i.permalink || "#")}" target="_blank" rel="noreferrer">${escapeHtml(i.text || "")}</a>
      </li>`,
    "No public items in the sample."
  );

  const an = p.behavioral_anomalies || {};
  const gaps = an.dormancy_gaps || [];
  const shifts = an.subreddit_shifts || [];
  const day = (iso) => (iso || "").slice(0, 10);
  document.getElementById("anomalies").innerHTML =
    `<h4>Dormancy gaps &gt; ${an.dormancy_threshold_days ?? 60} days</h4><ul>` +
    rankedList(gaps, (g) => `<li>${g.days} days quiet · ${day(g.start_iso)} → ${day(g.end_iso)}</li>`, "None in this sample.") +
    `</ul><h4>Primary-community shifts</h4><ul>` +
    rankedList(
      shifts,
      (s) => `<li>${day(s.at_iso)} · r/${escapeHtml(s.from)} (${Math.round(s.from_share * 100)}%) → ` +
        `r/${escapeHtml(s.to)} (${Math.round(s.to_share * 100)}%)</li>`,
      "No sudden shifts detected."
    ) + "</ul>";

  const st = p.stylometry || {};
  const pctOf = (x) => `${Math.round((x || 0) * 100)}%`;
  document.getElementById("tone").innerHTML = [
    ["Words / item", st.avg_words_per_item ?? 0],
    ["Questions", pctOf(st.question_ratio)],
    ["Exclamations", pctOf(st.exclamation_ratio)],
    ["Quote-replies", pctOf(st.quote_reply_ratio)],
    ["CAPS / 100 words", st.caps_words_per_100 ?? 0],
  ].map(([label, value]) => `<div class="stat"><b>${value}</b><span>${label}</span></div>`).join("");
  const phrases = [...(st.top_trigrams || []), ...(st.top_bigrams || [])].slice(0, 16);
  document.getElementById("phrases").innerHTML = phrases.length
    ? phrases.map((ph) => `<li>${escapeHtml(ph.phrase)} ${ph.count}</li>`).join("")
    : `<li>No recurring phrases yet.</li>`;

  renderAutomation(p.cadence_diagnostics || {});
  renderReception(p.reception_baseline || {});
  renderCivility(p.civility_metrics || {});

  const pct = (x) => `${Math.round((x || 0) * 100)}%`;
  const matrix = p.subreddit_matrix || [];
  document.getElementById("matrix").innerHTML = matrix.length
    ? `<thead><tr><th>Community</th><th>Items</th><th>Avg score</th><th>Avg words</th>` +
      `<th>Argument</th><th>Rebuttal</th><th title="Share of all fetched items in this community removed by moderators">Mod-removed</th>` +
      `<th title="Share of all fetched items in this community deleted by the author">Self-deleted</th><th>Top phrases</th></tr></thead><tbody>` +
      matrix.map((r) => `<tr>
          <td>r/${escapeHtml(r.subreddit)}</td>
          <td>${fmt.format(r.items)}</td>
          <td class="${r.avg_score < 0 ? "score-neg" : ""}">${r.avg_score}</td>
          <td>${r.avg_words}</td>
          <td>${pct(r.argument_marker_rate)}</td>
          <td>${pct(r.quote_rebuttal_rate)}</td>
          <td class="${r.removed_by_mod_pct >= 10 ? "score-neg" : ""}">${r.removed_by_mod_pct ?? 0}%</td>
          <td>${r.deleted_by_user_pct ?? 0}%</td>
          <td class="phrases">${(r.top_phrases || []).map((ph) => escapeHtml(ph.phrase)).join(" · ") || "—"}</td>
        </tr>`).join("") + "</tbody>"
    : `<tbody><tr><td>No public items to compare.</td></tr></tbody>`;

  const eras = p.chronological_eras || [];
  document.getElementById("eras").innerHTML = eras.length
    ? eras.map((e) => `<article class="era">
        <h4>${escapeHtml(e.era)}</h4>
        <p class="range">${e.start_date} → ${e.end_date}</p>
        <dl>
          <dt>Items</dt><dd>${fmt.format(e.items)}</dd>
          <dt>Per day</dt><dd>${e.items_per_day}</dd>
          <dt>Avg score</dt><dd class="${e.avg_score < 0 ? "score-neg" : ""}">${e.avg_score}</dd>
          <dt>Avg words</dt><dd>${e.avg_words}</dd>
        </dl>
        <div class="sub">${(e.top_subreddits || []).map((s) => `r/${escapeHtml(s.name)} (${s.items})`).join(" · ")}</div>
        ${(e.opinion_samples || []).length ? `<details>
          <summary>${e.opinion_samples.length} argument excerpt${e.opinion_samples.length > 1 ? "s" : ""}</summary>
          ${e.opinion_samples.map((o) => `<blockquote><span class="sub">r/${escapeHtml(o.subreddit)} · ${o.score}</span>` +
            `<a href="${escapeHtml(o.permalink || "#")}" target="_blank" rel="noreferrer">${escapeHtml(o.text)}</a></blockquote>`).join("")}
        </details>` : ""}
      </article>`).join("")
    : `<p class="empty">Needs at least 15 public items to compare eras (this sample has ${p.public_item_count ?? 0}).</p>`;

  const ix = p.interactions || {};
  document.getElementById("interactions").innerHTML = rankedList(
    ix.users,
    (u) => `<li><span>u/${escapeHtml(u.name)}</span><span>${fmt.format(u.count)}</span></li>`,
    data.demo ? "Not available for the demo." : "No interaction data (Arctic Shift unavailable or none recorded)."
  );
  document.getElementById("overlap-meta").textContent = ix.subreddits_total
    ? `${ix.overlap_count} of top ${ix.subreddits_total} all-time subreddits appear in this sample`
    : "";
  document.getElementById("overlap").innerHTML = rankedList(
    ix.subreddits,
    (s) => `<li><span>${s.in_sample ? '<b class="mark">●</b> ' : ""}r/${escapeHtml(s.name)}</span>` +
      `<span>${fmt.format(s.count)}</span></li>`,
    data.demo ? "Not available for the demo." : "No subreddit data (Arctic Shift unavailable or none recorded)."
  );
}

function renderAutomation(a) {
  const score = Math.max(0, Math.min(100, a.bot_score || 0));
  const tier = ["LOW", "MODERATE", "ELEVATED"].includes(a.tier) ? a.tier : "LOW";
  const comps = a.components || {};
  document.getElementById("bot-score").textContent = score;
  const tierEl = document.getElementById("bot-tier");
  tierEl.textContent = a.status || tier;
  tierEl.className = `tier tier-${tier.toLowerCase()}`;
  const meter = document.getElementById("bot-meter");
  meter.style.width = `${score}%`;
  meter.className = `bot-fill meter-${tier.toLowerCase()}`;

  const lk = a.markup_leaks || {}, dp = a.duplicates || {}, ci = a.circadian || {};
  const cd = a.cadence || {}, th = a.thread_depth || {}, tx = a.text_patterns || {};
  const na = (v, fn = (x) => x) => (v === null || v === undefined ? "n/a" : fn(v));
  const pv = (a.dormant_pivots || []).slice(-1)[0], fc = a.concentration || {}, op = a.off_platform || {};
  const tiles = [
    ["markup_leaks", "Markup / pipeline leaks", `${lk.items || 0}`, `${lk.hits || 0} hits`],
    ["duplicates", "Duplicate ratio", `${dp.ratio_pct || 0}%`, `${dp.duplicated_items || 0}/${dp.eligible || 0} items`],
    ["circadian", "Quietest 6h window", na(ci.quiet_window_share_pct, (v) => `${v}%`), `${ci.active_hours ?? 0}/24 hrs active`],
    ["interval_regularity", "Interval CV", na(cd.interval_cv), na(cd.median_gap_minutes, (v) => `median ${v} min`)],
    ["burst", "Peak day volume", `${cd.peak_day_items || 0}`, `${cd.burst_days || 0} days >50`],
    ["thread_depth", "Engagement ratio", na(th.engagement_ratio), `${th.deep_replies || 0} deep · ${th.top_level_comments || 0} top`],
    ["llm_slop", "AI boilerplate", `${tx.slop_items_pct || 0}%`, `${tx.slop_phrase_hits || 0} phrases`],
    ["link_spam", "Bare-link comments", `${tx.link_only_pct || 0}%`, `${tx.link_only_comments || 0} items`],
    ["dormant_pivot", "Dormant pivot", pv ? `${pv.dormant_days}d silent` : "none",
      pv ? `then ${pv.civic_share_after_pct}% civic/debate` : ">180d gap + civic surge"],
    ["topic_concentration", "Top-subreddit share", `${fc.top_share_pct || 0}%`, fc.top_subreddit ? `r/${fc.top_subreddit}` : "—"],
    ["off_platform", "Off-platform asks", `${op.rate_pct || 0}%`, `${op.items || 0} items · DMs/apps`],
    [null, "Items analyzed", `${a.items_considered || 0}`, "public text + timing"],
  ];
  document.getElementById("bot-metrics").innerHTML = tiles
    .map(([key, label, value, detail]) => {
      const pts = key && comps[key];
      return `<div class="stat${pts ? " hot" : ""}">` +
        `<b>${escapeHtml(String(value))}${pts ? `<i class="pts">+${pts}</i>` : ""}</b>` +
        `<span>${label}</span><small>${escapeHtml(String(detail))}</small></div>`;
    })
    .join("");

  const flags = a.flags && a.flags.length ? a.flags : [];
  const clean = !Object.keys(comps).length;
  document.getElementById("bot-flags").innerHTML = flags
    .map((f) => `<li class="${clean ? "clean" : "hit"}">${escapeHtml(f)}</li>`)
    .join("");
}

const BUCKETS = [
  ["breakout_pct", "Breakout ≥10", "b-break"],
  ["positive_pct", "Positive 2–9", "b-pos"],
  ["baseline_pct", "Baseline 1", "b-base"],
  ["downvoted_pct", "Downvoted ≤0", "b-down"],
];

function renderReception(r) {
  const row = (label, s) => s && s.n
    ? `<tr><td>${label}</td><td>${fmt.format(s.n)}</td><td>${s.median}</td><td>${s.p25} – ${s.p75}</td>` +
      `<td>${s.trimmed_mean_10}</td><td class="dim">${s.mean}</td></tr>`
    : `<tr><td>${label}</td><td colspan="5" class="dim">No public ${label.toLowerCase()} in sample</td></tr>`;
  document.getElementById("reception").innerHTML =
    `<thead><tr><th>Kind</th><th>N</th><th>Median</th><th>IQR (P25–P75)</th><th>Trimmed mean</th><th>Raw mean</th></tr></thead>` +
    `<tbody>${row("Comments", r.comments)}${row("Posts", r.posts)}</tbody>`;
  const b = r.overall_breakdown || {};
  document.getElementById("reception-bar").innerHTML = BUCKETS
    .map(([k, , cls]) => `<i class="${cls}" style="width:${Number(b[k]) || 0}%"></i>`).join("");
  document.getElementById("reception-legend").innerHTML = BUCKETS
    .map(([k, label, cls]) => `<li><i class="${cls}"></i>${label} <b>${Number(b[k]) || 0}%</b></li>`).join("");
}

const CIV_CLASS = { "CONSTRUCTIVE": "low", "NEUTRAL / MIXED": "neutral", "COMBATIVE / HOSTILE": "elevated" };

function renderCivility(c) {
  const score = Math.max(0, Math.min(100, c.civility_score ?? 65));
  const tier = CIV_CLASS[c.tier] ? c.tier : "NEUTRAL / MIXED";
  document.getElementById("civ-score").textContent = score;
  const tierEl = document.getElementById("civ-tier");
  tierEl.textContent = tier;
  tierEl.className = `tier tier-${CIV_CLASS[tier]}`;
  const meter = document.getElementById("civ-meter");
  meter.style.width = `${score}%`;
  meter.className = `bot-fill meter-${CIV_CLASS[tier]}`;
  document.getElementById("civ-metrics").innerHTML = [
    ["Helpful / constructive", `${c.helpful_rate_pct || 0}%`, `${c.helpful_items || 0} items`, ""],
    ["Directed hostility", `${c.hostility_rate_pct || 0}%`, `${c.hostile_items || 0} items`, c.hostile_items ? " hot" : ""],
    ["Items analyzed", `${c.items || 0}`, "still-public text", ""],
  ].map(([label, value, detail, hot]) =>
    `<div class="stat${hot}"><b>${value}</b><span>${label}</span><small>${detail}</small></div>`).join("");
}

function escapeHtml(str) {
  return str
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

async function analyze(username) {
  showError("");
  setBusy(true, "Reading public history…");
  try {
    const myRun = ++runId;
    const res = await fetch("/api/analyze?defer_summary=true", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, pages: Number(pagesSelect.value) || 3 }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Lookup failed");
    if (myRun !== runId) return;
    render(data);
    setBusy(false, data.demo ? "Demo dossier loaded." : `Dossier for u/${data.profile.username}.`);
    if (data.summary_pending && data.summary_id) loadDeferredSummary(data.summary_id, myRun);
  } catch (err) {
    reportEl.hidden = true;
    showError(err.message);
    setBusy(false, "Ready.");
  }
}

async function loadHealth() {
  try {
    const res = await fetch("/api/health");
    const data = await res.json();
    statusEl.textContent =
      "Reads archived history from Arctic Shift + PullPush. Depth = items per archive stream. No credentials needed.";
  } catch {
    statusEl.textContent = "Could not reach the API.";
  }
}

loadHealth();

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const username = usernameInput.value.trim();
  if (!username) {
    showError("Enter a username, or load the demo.");
    return;
  }
  analyze(username);
});

document.getElementById("demo").addEventListener("click", () => {
  usernameInput.value = "demo_user";
  analyze("demo_user");
});
