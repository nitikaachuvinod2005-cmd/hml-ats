"use strict";
const $ = (id) => document.getElementById(id);
const CHUNK = 8;
let uploaded = 0, running = false, lastResults = [], lastDone = -1, lastChange = 0, startedAt = 0, hasResults = false;

function el(tag, props = {}, ...kids) {           // builds DOM safely: resume text is only ever set as plain text
  const e = document.createElement(tag);
  for (const [k, v] of Object.entries(props)) { if (k === "class") e.className = v; else e[k] = v; }
  for (const k of kids) e.append(k);
  return e;
}
let ready = false;
async function openSession() {                    // no sign-in: the browser gets its own private workspace on first use
  const r = await fetch("/api/session", { method: "POST", credentials: "same-origin" });
  if (r.ok) { ready = true; return; }
  if (r.status === 401) { location = "/login"; throw new Error("login"); }
  const d = await r.json().catch(() => ({}));
  throw new Error(d.error || "Could not start a session");
}
async function api(path, opts = {}) {
  if (!ready) await openSession();
  let r = await fetch(path, { credentials: "same-origin", ...opts });
  if (r.status === 401) { ready = false; await openSession(); r = await fetch(path, { credentials: "same-origin", ...opts }); }
  if (r.status === 401) { location = "/login"; throw new Error("login"); }
  return r;
}
async function json(path, body) {
  const r = await api(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  return { ok: r.ok, data: await r.json() };
}
const list = (s) => s.split(/[,\n]/).map((x) => x.trim()).filter(Boolean);

$("lim").textContent = document.body.dataset.maxfiles;
function updateSteps() {                         // highlights where HR is in the 4 steps
  const cur = hasResults ? 4 : (running || uploaded) ? 3 : ($("title").value || $("must").value) ? 2 : 1;
  document.querySelectorAll("#steps li").forEach((li, i) => {
    li.classList.toggle("done", i < cur - 1); li.classList.toggle("on", i === cur - 1);
  });
}
document.querySelectorAll("#steps li").forEach((li) => (li.onclick = () => { const t = $(li.dataset.go); if (t) t.scrollIntoView({ behavior: "smooth" }); }));
["title", "must"].forEach((i) => $(i).addEventListener("input", updateSteps));
updateSteps();
(async () => {                                   // after a refresh, show what the server is still holding
  const st = await (await api("/api/state")).json();
  uploaded = st.files; showCount();
  if (st.stage === "done" && st.has_results) await showResults();
  else if (st.stage === "running" || st.stage === "reading" || st.stage === "analysing" || st.stage === "scoring") { running = true; $("run").disabled = true; poll(); }
})();

// ---- job description
$("jd-read").onclick = async () => {
  const fd = new FormData();
  if ($("jd-file").files[0]) fd.append("file", $("jd-file").files[0]);
  fd.append("text", $("jd-text").value);
  const r = await api("/api/jd", { method: "POST", body: fd });
  const d = await r.json();
  if (!r.ok) { $("jd-note").textContent = d.error; return; }
  if (!$("title").value) $("title").value = d.title;
  if (!$("must").value && d.suggested_skills.length) $("must").value = d.suggested_skills.slice(0, 4).join(", ");
  if (!$("nice").value && d.suggested_skills.length > 4) $("nice").value = d.suggested_skills.slice(4, 9).join(", ");
  const got = [];
  if (d.min_years) { $("years").value = d.min_years; got.push(d.min_years + "+ years of experience"); }
  if (d.education_level && d.education_level !== "none") {
    $("edu").value = d.education_level; got.push(({ diploma: "Diploma", bachelor: "Bachelor's", master: "Master's", doctorate: "Doctorate" })[d.education_level] + " or higher");
  }
  $("jd-note").textContent = (d.suggested_skills.length
    ? "Skills found: " + d.suggested_skills.join(", ") + ". "
    : "No known skills were detected; type the important skills below. ")
    + (got.length ? "Requirements found: " + got.join(", ") + ". " : "No years or degree requirement was found; set them below if needed. ")
    + "Check the boxes below and adjust if needed.";
  updateSteps();
};

// ---- resumes
function showCount() {
  $("up-note").textContent = uploaded ? `${uploaded} resume(s) ready on the server.` : "No resumes uploaded.";
  $("remove-all").classList.toggle("hidden", !uploaded);
  updateSteps();
}
$("remove-all").onclick = async () => {
  if (!confirm("Remove all uploaded resumes from the server?")) return;
  await api("/api/clear", { method: "POST" }); resetUI();
};
async function sendFiles(files) {
  const errors = $("up-errors");
  const max = Number(document.body.dataset.maxfiles);
  files = [...files];
  if (uploaded + files.length > max) { files = files.slice(0, Math.max(0, max - uploaded)); errors.append(el("li", { textContent: `Only ${max} resumes allowed per batch.` })); }
  let done = 0;
  for (let i = 0; i < files.length; i += CHUNK) {
    const fd = new FormData();
    files.slice(i, i + CHUNK).forEach((f) => fd.append("files", f));
    const r = await api("/api/resumes", { method: "POST", body: fd });
    const d = await r.json();
    if (!r.ok) { errors.append(el("li", { textContent: d.error })); break; }
    d.errors.forEach((m) => errors.append(el("li", { textContent: m })));
    uploaded = d.total; done += Math.min(CHUNK, files.length - i);
    $("up-bar").style.width = Math.round((done / files.length) * 100) + "%";
    showCount();
  }
}
$("files").onchange = (e) => sendFiles(e.target.files);
const drop = $("drop");
["dragenter", "dragover"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.add("over"); }));
["dragleave", "drop"].forEach((t) => drop.addEventListener(t, (e) => { e.preventDefault(); drop.classList.remove("over"); }));
drop.addEventListener("drop", (e) => sendFiles(e.dataTransfer.files));

// ---- run
$("run").onclick = async () => {
  $("run-error").textContent = "";
  const { ok, data } = await json("/api/start", {
    title: $("title").value, must_have: list($("must").value), nice_to_have: list($("nice").value),
    min_years: Number($("years").value || 0), education_level: $("edu").value, shortlist_n: Number($("n").value || 10),
  });
  if (!ok) { $("run-error").textContent = data.error; return; }
  running = true; lastDone = -1; lastChange = startedAt = Date.now(); $("run").disabled = true; updateSteps(); poll();
};
async function poll() {
  const d = await (await api("/api/progress")).json();
  const pct = d.total ? Math.round((d.done / d.total) * 100) : 0;
  $("run-bar").style.width = pct + "%";
  $("run-note").textContent = ({ reading: "Reading resumes", analysing: "Analysing resumes", scoring: "Scoring", running: "Starting" }[d.stage] || d.stage) +
    (d.total ? ` (${d.done}/${d.total})` : "") + (startedAt ? ` · ${Math.round((Date.now() - startedAt) / 1000)}s` : "");
  if (d.done !== lastDone) { lastDone = d.done; lastChange = Date.now(); }
  if (d.stage === "analysing" && Date.now() - lastChange > 45000)
    $("run-note").textContent += ". Still working. Gemini may be slowing us down because of its rate limits; this can take a few minutes.";
  if (d.stage === "done") { running = false; $("run").disabled = false; $("run-note").textContent = "Finished."; await showResults(); return; }
  if (d.stage === "error") { running = false; $("run").disabled = false; $("run-error").textContent = d.message || "Processing failed."; return; }
  setTimeout(poll, 1000);
}

// ---- results
// ---- results list: one tidy row per candidate, details open on click
const SVGNS = "http://www.w3.org/2000/svg";
function icon(d) {
  const s = document.createElementNS(SVGNS, "svg"), p = document.createElementNS(SVGNS, "path");
  s.setAttribute("viewBox", "0 0 24 24"); s.setAttribute("aria-hidden", "true"); p.setAttribute("d", d); s.append(p); return s;
}
const ICON_CHAT = "M21 12a8 8 0 01-11.6 7.1L4 20l1-4.6A8 8 0 1121 12z", ICON_CHEV = "M6 9l6 6 6-6";
const ICON_MAIL = "M3 6h18v12H3z M3 7l9 6.5L21 7", ICON_DOC = "M7 3h7l5 5v13H7z M14 3v5h5 M9.5 13h6 M9.5 17h6";
const clean = (t) => String(t || "").replace(/^[\s\-\u2013\u2022*\u00b7]+/, "").trim();     // resumes start lines with bullets
const EDU = { diploma: "Diploma", bachelor: "Bachelor's", master: "Master's", doctorate: "Doctorate" };
let view = "short";
const openIds = new Set();

const viewHref = (r) => "/api/resume/" + encodeURIComponent(r.candidate_id);
function tipBtn(tag, cls, label, ico, extra = {}) {
  const b = el(tag, { class: cls, title: label, ...extra }, icon(ico));
  b.setAttribute("aria-label", label); return b;
}

// ---- email dialog: date and time go into a ready-made interview invitation
const dlg = $("mail-dlg");
let mailFor = null, bodyEdited = false;
const pad = (n) => String(n).padStart(2, "0");
function when() {
  const d = $("m-date").value, t = $("m-time").value; if (!d || !t) return null;
  const dt = new Date(`${d}T${t}`);
  return { day: dt.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric" }),
           time: dt.toLocaleTimeString("en-IN", { hour: "numeric", minute: "2-digit", hour12: true }).toUpperCase() };
}
function draftBody() {
  const w = when(), role = $("title").value.trim() || "the open";
  const lines = [`Dear ${mailFor.display_name},`, "",
    `Thank you for applying for the ${role} position at Harrisons Malayalam Limited. We would like to invite you for an interview.`, "",
    `Date: ${w ? w.day : "(to be confirmed)"}`, `Time: ${w ? w.time : "(to be confirmed)"}`];
  if ($("m-where").value.trim()) lines.push(`Venue / meeting link: ${$("m-where").value.trim()}`);
  lines.push("", "Please reply to this email to confirm that you can attend.", "", "Regards,", "HR Team", "Harrisons Malayalam Limited");
  return lines.join("\n");
}
function refreshMail() {
  if (!bodyEdited) $("m-body").value = draftBody();
  const to = $("m-to").value.trim(), subj = $("m-subj").value, body = $("m-body").value.replace(/\n/g, "\r\n");
  const q = `subject=${encodeURIComponent(subj)}&body=${encodeURIComponent(body)}`;
  $("m-app").href = `mailto:${encodeURIComponent(to).replace("%40", "@")}?${q}`;
  $("m-gmail").href = `https://mail.google.com/mail/?view=cm&fs=1&to=${encodeURIComponent(to).replace("%40", "@")}&su=${encodeURIComponent(subj)}&body=${encodeURIComponent(body)}`;
  const ok = /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(to) && !!when();
  ["m-app", "m-gmail"].forEach((id) => { $(id).classList.toggle("off", !ok); $(id).setAttribute("aria-disabled", String(!ok)); });
}
function openMail(r) {
  mailFor = r; bodyEdited = false;
  const t = new Date(Date.now() + 86400000);
  $("m-to").value = r.email || ""; $("m-date").value = `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}`;
  $("m-time").value = "10:00"; $("m-where").value = "";
  $("m-subj").value = `Interview invitation: ${$("title").value.trim() || "your application"} at Harrisons Malayalam Limited`;
  $("mail-title").textContent = "Email " + r.display_name;
  $("m-note").textContent = r.email ? "Email address read from the resume." : "No email address was found in this resume. Type it in.";
  refreshMail(); dlg.showModal();
}
["m-to", "m-date", "m-time", "m-where", "m-subj"].forEach((id) => $(id).addEventListener("input", refreshMail));
$("m-body").addEventListener("input", () => { bodyEdited = true; refreshMail(); });
["m-app", "m-gmail"].forEach((id) => $(id).addEventListener("click", (e) => { if ($(id).classList.contains("off")) { e.preventDefault(); return; } setTimeout(() => dlg.close(), 150); }));
$("m-cancel").onclick = $("mail-x").onclick = () => dlg.close();
dlg.addEventListener("click", (e) => { if (e.target === dlg) dlg.close(); });

function fitOf(r) {
  if (!r.readable) return { cls: "none", label: "Review manually" };
  return r.score >= 70 ? { cls: "ok", label: "Strong match" } : r.score >= 45 ? { cls: "part", label: "Partial match" } : { cls: "none", label: "Weak match" };
}
function metaLine(r) {
  const yrs = r.reasons.map((x) => /^(\d+(?:\.\d+)?) years? of experience/i.exec(x.text)).find(Boolean);
  const edu = r.reasons.map((x) => /^Education:\s*(\w+)/i.exec(x.text)).find(Boolean);
  return [r.candidate_id, yrs && `${yrs[1]} yrs experience`, edu && (EDU[edu[1].toLowerCase()] || edu[1])].filter(Boolean).join("  \u00b7  ");
}
function askAbout(r) {
  return r.rank ? send(`Why is ${r.candidate_id} ranked #${r.rank}?`, `Why is ${r.display_name} ranked #${r.rank}?`)
                : send(`Tell me about ${r.candidate_id}`, `Tell me about ${r.display_name}`);
}
function skillsCell(r) {
  const td = el("div", { class: "sk" });
  if (!r.readable) { td.append(el("div", { class: "sum none", textContent: "Could not be read, please review the resume by hand" })); return td; }
  const total = r.matched_must.length + r.missing_must.length;
  const state = !total ? "" : r.missing_must.length ? (r.matched_must.length ? "part" : "none") : "ok";
  td.append(el("div", { class: "sum " + state, textContent: total ? `${r.matched_must.length} of ${total} must-haves` : "No must-have skills set" }));
  const chips = el("div", { class: "sk-chips" });
  r.matched_must.forEach((x) => chips.append(el("span", { class: "sk-chip ok", textContent: "\u2713 " + x })));
  r.missing_must.forEach((x) => chips.append(el("span", { class: "sk-chip miss", textContent: "\u2715 " + x })));
  if (r.matched_nice.length) chips.append(el("span", { class: "sk-chip nice", textContent: `+${r.matched_nice.length} nice-to-have` }));
  if (r.flags.some((f) => f.startsWith("Tied at the cutoff"))) chips.append(el("span", { class: "sk-chip warn", textContent: "Tied at cutoff" }));
  td.append(chips);
  return td;
}
function detailPanel(r) {
  const d = el("div", { class: "cand-detail" });
  r.flags.forEach((f) => d.append(el("div", { class: "flag-note", textContent: f })));
  // left: the proof, skill by skill
  const left = el("div"); left.append(el("h4", { textContent: "Evidence from the resume" }));
  const rows = [];
  r.reasons.forEach((x) => {
    const m = /^(Must-have|Nice-to-have) skill:\s*(.+)$/.exec(x.text);
    if (m) rows.push({ skill: m[2], nice: m[1] === "Nice-to-have", found: true, ev: clean(x.evidence) });
  });
  r.missing_must.forEach((x) => rows.push({ skill: x, nice: false, found: false }));
  if (!rows.length) left.append(el("p", { class: "muted", textContent: r.readable ? "No skills were requested, so there is nothing to match." : "This resume could not be read." }));
  rows.forEach((x) => left.append(el("div", { class: "ev-row" },
    el("div", { class: "ev-skill" }, el("span", { class: "ev-mark " + (x.found ? "ok" : "miss"), textContent: x.found ? "\u2713" : "\u2715" }),
      el("span", { textContent: x.skill }), x.nice ? el("em", { textContent: "nice to have" }) : ""),
    el("div", { class: "ev-q" + (x.found ? "" : " none"), textContent: x.found ? (x.ev ? "\u201c" + x.ev + "\u201d" : "Found in the resume") : "Not found in the resume" }))));
  // right: why this score
  const right = el("div"); right.append(el("h4", { textContent: "Why this score" }));
  const fit = r.reasons.find((x) => x.text.startsWith("Overall fit:"));
  if (fit) right.append(el("div", { class: "fit", textContent: fit.text.replace(/^Overall fit:\s*/, "") }));
  r.components.forEach((c) => {
    const pct = c.max_points ? Math.round((c.points / c.max_points) * 100) : 0;
    const m = el("div", { class: "meter" }, el("i")); m.firstChild.style.setProperty("--w", pct);
    right.append(el("div", { class: "cmp" }, el("div", { class: "cmp-top" }, el("span", { textContent: c.name }),
      el("span", { textContent: `${+c.points.toFixed(1)} / ${c.max_points}` })), m,
      c.detail ? el("small", { textContent: c.detail }) : ""));
  });
  d.append(left, right);
  d.append(el("div", { class: "dfoot" },
    el("a", { class: "btn", href: viewHref(r), target: "_blank", rel: "noopener", textContent: "View resume" }),
    el("button", { type: "button", textContent: r.email ? "Email candidate" : "Email candidate (no address found)", onclick: () => openMail(r) }),
    el("button", { class: "primary", type: "button", textContent: "Ask Copilot", onclick: () => askAbout(r) })));
  return d;
}
function card(r) {
  const fit = fitOf(r);
  const c = el("div", { class: "cand" + (r.shortlisted ? " short" : "") + (openIds.has(r.candidate_id) ? " open" : "") });
  const sc = el("div", { class: "sc " + fit.cls });
  sc.append(el("b", { textContent: r.readable ? r.score.toFixed(0) : "\u2013" }), el("small", { textContent: " / 100" }));
  const meter = el("div", { class: "meter" }, el("i")); meter.firstChild.style.setProperty("--w", r.readable ? Math.max(0, Math.min(100, r.score)) : 0);
  sc.append(meter, el("div", { class: "fit-label", textContent: fit.label }));
  const stop = (e) => e.stopPropagation();
  const ask = tipBtn("button", "ibtn", "Ask the Copilot about " + r.display_name, ICON_CHAT, { type: "button", onclick: (e) => { stop(e); askAbout(r); } });
  const mail = tipBtn("button", "ibtn", "Email " + r.display_name, ICON_MAIL, { type: "button", onclick: (e) => { stop(e); openMail(r); } });
  const view = tipBtn("a", "ibtn", "View the resume of " + r.display_name, ICON_DOC, { href: viewHref(r), target: "_blank", rel: "noopener", onclick: stop });
  const row = el("div", { class: "cand-row", tabIndex: 0, role: "button" },
    el("div", { class: "rk", textContent: r.rank ?? "\u2013" }),
    el("div", { class: "who" }, el("b", { textContent: r.display_name }), el("span", { textContent: metaLine(r) }),
      r.email ? el("span", { class: "mail", textContent: r.email }) : ""),
    skillsCell(r), sc, el("div", { class: "act" }, view, mail, ask, el("span", { class: "chev" }, icon(ICON_CHEV))));
  row.setAttribute("aria-expanded", c.classList.contains("open"));
  const toggle = () => { const o = c.classList.toggle("open"); row.setAttribute("aria-expanded", o); o ? openIds.add(r.candidate_id) : openIds.delete(r.candidate_id); };
  row.onclick = toggle;
  row.onkeydown = (e) => { if ((e.key === "Enter" || e.key === " ") && e.target === row) { e.preventDefault(); toggle(); } };
  c.append(row, detailPanel(r));
  return c;
}
function stats() {
  const n = lastResults.length, ok = lastResults.filter((r) => r.readable);
  const avg = ok.length ? ok.reduce((a, r) => a + r.score, 0) / ok.length : 0;
  const tiles = [["Resumes screened", n], ["Shortlisted", lastResults.filter((r) => r.shortlisted).length],
    ["Average score", avg.toFixed(0)], ["Need manual review", n - ok.length]];
  $("stats").replaceChildren(...tiles.map(([label, v]) => el("div", { class: "stat" + (label.startsWith("Need") && v ? " warn" : "") }, el("b", { textContent: String(v) }), el("span", { textContent: label }))));
}
function render() {
  const box = $("cards"); box.replaceChildren();
  const short = lastResults.filter((r) => r.shortlisted), rest = lastResults.filter((r) => !r.shortlisted);
  $("n-short").textContent = short.length; $("n-all").textContent = lastResults.length;
  $("seg-short").classList.toggle("on", view === "short"); $("seg-all").classList.toggle("on", view === "all");
  if (!lastResults.length) return;
  box.append(el("div", { class: "lhead" }, el("span", { textContent: "#" }), el("span", { textContent: "Candidate" }),
    el("span", { textContent: "Required skills" }), el("span", { textContent: "Score" }), el("span")));
  const groups = view === "short" ? [["Shortlisted", short, "top " + short.length + " by score"]]
    : [["Shortlisted", short, "top " + short.length + " by score"], ["Other candidates", rest, "ranked below the cutoff"]];
  groups.forEach(([title, rows, note]) => {
    if (!rows.length) return;
    box.append(el("div", { class: "grp" }, title, el("small", { textContent: `${rows.length}  \u00b7  ${note}` })));
    rows.forEach((r) => box.append(card(r)));
  });
  if (view === "short" && rest.length) box.append(el("button", { class: "more", type: "button", textContent: `Show the other ${rest.length} candidates`, onclick: () => { view = "all"; render(); } }));
}
async function showResults() {
  const d = await (await api("/api/results")).json();
  lastResults = d.results; hasResults = true; openIds.clear();
  const first = lastResults.find((r) => r.shortlisted) || lastResults[0];
  if (first) openIds.add(first.candidate_id);                       // the top candidate starts open so HR sees how a row reads
  view = lastResults.some((r) => r.shortlisted) ? "short" : "all"; stats(); render(); updateSteps(); copilotReady();
  $("s-res").classList.remove("hidden");
  $("s-res").scrollIntoView({ behavior: "smooth" });
}
$("seg-short").onclick = () => { view = "short"; render(); };
$("seg-all").onclick = () => { view = "all"; render(); };

function resetUI() {
  uploaded = 0; lastResults = [];
  ["up-errors", "cards", "stats"].forEach((i) => $(i).replaceChildren());
  hasResults = false; copilotReset();
  $("up-bar").style.width = $("run-bar").style.width = "0";
  showCount(); $("run-note").textContent = "";
  ["jd-text", "title", "must", "nice"].forEach((i) => ($(i).value = "")); $("jd-file").value = $("files").value = "";
  $("s-res").classList.add("hidden"); updateSteps();
}
function save(blob, name) { const a = el("a", { href: URL.createObjectURL(blob), download: name }); document.body.append(a); a.click(); a.remove(); setTimeout(() => URL.revokeObjectURL(a.href), 5000); }

$("pdf").onclick = async () => {
  $("pdf").disabled = true;
  const r = await api("/api/export.pdf", { method: "POST" });
  if (!r.ok) { alert((await r.json()).error); $("pdf").disabled = false; return; }
  save(await r.blob(), "shortlisted-candidates.pdf");
  resetUI(); $("pdf").disabled = false;
  $("up-note").textContent = "PDF downloaded. All uploaded data was deleted from the server.";
};
$("zip").onclick = async () => {
  const r = await api("/api/export.zip", { method: "POST" });
  if (!r.ok) { alert((await r.json()).error); return; }
  save(await r.blob(), "shortlisted-original-resumes.zip");
};
$("clear").onclick = async () => {
  if (!confirm("Delete all uploaded resumes and results from the server?")) return;
  await api("/api/clear", { method: "POST" }); resetUI();
  $("up-note").textContent = "All data deleted.";
};

// ---- copilot: docked on wide screens, slide-over drawer on narrow ones
const wide = () => matchMedia("(min-width: 1181px)").matches;
function copilotOpen(open = true) {
  const drawer = open && !wide();                // on wide screens the panel is always docked; only narrow ones slide in
  $("copilot").classList.toggle("open", drawer);
  $("scrim").classList.toggle("show", drawer);
  if (open && !$("q").disabled) setTimeout(() => $("q").focus(), 60);
}
$("cop-open").onclick = $("fab").onclick = () => copilotOpen(true);
$("cop-close").onclick = $("scrim").onclick = () => copilotOpen(false);
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") copilotOpen(false);
  if (e.key === "/" && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement.tagName)) { e.preventDefault(); copilotOpen(true); $("q").focus(); }
});
function bubble(kind, text, badge) {
  const b = el("div", { class: "msg " + kind });
  const lines = String(text).split("\n");
  lines.forEach((ln, i) => b.append(el("div", { class: "ln" + (i === 0 && lines.length > 1 && kind === "ai" ? " head" : ""), textContent: ln })));
  if (badge) b.append(el("span", { class: "badge" + (badge === "fast" ? " fast" : ""), textContent: badge === "fast" ? "Instant answer" : "AI answer" }));
  return b;
}
const scrollLog = () => { $("log").scrollTop = $("log").scrollHeight; };
function copilotReset() {
  $("log").replaceChildren(bubble("sys", "Screen some resumes first. Then ask me anything about the candidates. Common questions get instant answers."));
  $("chips").replaceChildren(); $("q").disabled = $("send").disabled = true; $("q").placeholder = "Available after screening";
}
function chipSet() {
  const top = lastResults.find((r) => r.shortlisted) || lastResults[0];
  const c = [["Show the shortlist", "Show the shortlist"], ["Quick summary", "Give me a summary"],
    ["Compare the top 3", "Compare the top 3"], ["Who is missing a must-have?", "Who is missing a must-have?"]];
  if (top && top.rank) c.splice(1, 0, [`Why is ${top.display_name} #${top.rank}?`, `Why is ${top.candidate_id} ranked #${top.rank}?`]);
  if (lastResults.some((r) => r.flags.some((f) => f.startsWith("Tied at the cutoff")))) c.push(["Who is tied at the cutoff?", "Who is tied at the cutoff?"]);
  return c;
}
function copilotReady() {
  const n = lastResults.length, k = lastResults.filter((r) => r.shortlisted).length;
  $("log").replaceChildren(bubble("sys", `Ready. ${n} resumes screened, ${k} shortlisted. Tap a question below or type your own.`));
  $("chips").replaceChildren(...chipSet().map(([label, q]) => el("button", { class: "chip", type: "button", textContent: label, onclick: () => send(q, label) })));
  $("q").disabled = $("send").disabled = false; $("q").placeholder = "Ask about a candidate, a skill or the shortlist";
}
let asking = false;
async function send(question, label) {
  if ($("q").disabled || asking) return;
  asking = true; $("send").disabled = true; copilotOpen(true);
  $("log").append(bubble("me", label || question));
  const wait = el("div", { class: "msg ai" }, el("span", { class: "dots" }, el("i"), el("i"), el("i")));
  $("log").append(wait); scrollLog();
  try {
    const { data } = await json("/api/chat", { question });
    wait.replaceWith(bubble("ai", data.answer || data.error || "No answer.", data.answer ? (data.quick ? "fast" : "ai") : ""));
  } catch (e) { wait.replaceWith(bubble("ai", "Could not reach the server. Please try again.")); }
  asking = false; $("send").disabled = false; scrollLog(); $("q").focus();
}
$("chat-form").onsubmit = (e) => {
  e.preventDefault();
  const q = $("q").value.trim(); if (!q) return;
  $("q").value = ""; send(q);
};
copilotReset();
