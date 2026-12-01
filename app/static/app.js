const form = document.getElementById("lookup");
const usernameInput = document.getElementById("username");
const statusEl = document.getElementById("status");
const errorEl = document.getElementById("error");
const reportEl = document.getElementById("report");
const runBtn = document.getElementById("run");
const pagesSelect = document.getElementById("pages");

const STATUS_LABEL = {
  active: "active",
  deleted_by_user: "deleted by user",
  removed_by_mod: "removed by mod",
};

function pill(status) {
  const s = STATUS_LABEL[status] ? status : "active";
  return `<span class="pill st-${s}">${STATUS_LABEL[s]}</span>`;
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

  document.getElementById("summary").textContent = data.summary || "";
  document.getElementById("summary-source").textContent =
    data.summary_source === "llm" ? "model narrative" : "stats sketch";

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
        <a href="${s.href}" target="_blank" rel="noreferrer">${escapeHtml(s.text || "")}</a>
      </li>`
    )
    .join("");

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
    const res = await fetch("/api/analyze", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, pages: Number(pagesSelect.value) || 3 }),
    });
    const data = await res.json();
    if (!res.ok) throw new Error(data.detail || "Lookup failed");
    render(data);
    setBusy(false, data.demo ? "Demo dossier loaded." : `Dossier for u/${data.profile.username}.`);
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
