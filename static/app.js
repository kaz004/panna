const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...kids) => {
  const { data, ...rest } = props;
  const node = Object.assign(document.createElement(tag), rest);
  Object.assign(node.dataset, data);
  node.append(...kids.filter((k) => k != null && k !== false));
  return node;
};
const icon = (name) => {
  const s = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  const u = document.createElementNS("http://www.w3.org/2000/svg", "use");
  u.setAttribute("href", `#i-${name}`);
  s.append(u);
  s.setAttribute("aria-hidden", "true");
  return s;
};

class Failure extends Error { constructor(text, status) { super(text); this.status = status; } }
async function api(path, { method = "GET", json, body } = {}) {
  let res;
  try {
    res = await fetch(`/api/${path}`, { method, headers: { "x-panna": "1", ...(json ? { "content-type": "application/json" } : {}) }, body: json ? JSON.stringify(json) : body });
  } catch {
    throw new Failure("Panna can’t be reached. Check that it is still running, then try again.", 0);
  }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) {
    if (res.status === 401 && path !== "login" && path !== "delete-account" && !$("app").hidden) showDoor();
    throw new Failure(typeof data.detail === "string" ? data.detail : "Something went wrong. Try again.", res.status);
  }
  return data;
}

/* ---- log in ---- */
let joining = false, needsCode = false, me = null;
function door() {
  $("auth-title").textContent = $("auth-go").textContent = joining ? "Create an account" : "Log in";
  $("swap-text").textContent = joining ? "Have an account?" : "New here?";
  $("swap").textContent = joining ? "Log in" : "Create an account";
  $("password").autocomplete = joining ? "new-password" : "current-password";
  $("password-hint").hidden = !joining;
  $("code-row").hidden = !(joining && needsCode);
  $("auth-error").textContent = "";
}
async function showDoor() {
  clearTimeout(timer);
  $("app").hidden = true;
  $("door").hidden = false;
  closePage();
  door();
}
$("swap").onclick = () => { joining = !joining; door(); $("email").focus(); };
$("auth").onsubmit = async (e) => {
  e.preventDefault();
  const missing = ["email", "password"].find((id) => !$(id).value.trim());
  if (missing) { $("auth-error").textContent = `Enter your ${missing}.`; $(missing).focus(); return; }
  $("auth-go").disabled = true;
  $("auth-error").textContent = "";
  try {
    await api(joining ? "signup" : "login", { method: "POST", json: { email: $("email").value, password: $("password").value, code: $("code").value } });
    $("password").value = "";
    await enter();
  } catch (err) {
    $("auth-error").textContent = err.message;
    $("password").focus();
  }
  $("auth-go").disabled = false;
};

/* ---- PDFs ---- */
let docs = [], chosen = new Set(), sending = [], timer = 0;
const plural = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
const ready = () => docs.filter((d) => d.status === "ready");
const small = () => matchMedia("(max-width: 860px)").matches;
function pagesText(list) {
  const runs = [];
  for (const n of list) { const r = runs.at(-1); if (r && r[1] === n - 1) r[1] = n; else runs.push([n, n]); }
  const shown = runs.slice(0, 4).map(([a, b]) => (a === b ? a : `${a}–${b}`)).join(", ");
  return `${list.length === 1 ? "Page" : "Pages"} ${shown}${runs.length > 4 ? " and more" : ""}`;
}
function warnings(d) {
  if (d.status === "failed") return [];
  const f = d.flags, out = [];
  if (f.scan) out.push(`${pagesText(f.scan)}: only a picture, so not searched.`);
  if (f.font) out.push(`${pagesText(f.font)}: old or broken Hindi font, so not searched.`);
  if (f.bad) out.push(`${pagesText(f.bad)}: could not be read.`);
  if (f.ocr) out.push(`${pagesText(f.ocr)}: read from a picture, so check spellings.`);
  return out;
}
function drawDocs() {
  const many = ready().length > 1;
  chosen = new Set([...chosen].filter((id) => ready().some((d) => d.id === id)));
  $("doc-list").replaceChildren(
    ...sending.map((s) => el("li", {}, icon("file"), el("div", {}, el("p", { className: "doc-name", textContent: s }), el("p", { className: "doc-info", textContent: "Uploading…" })), el("span"))),
    ...docs.map((d) => {
      const ok = d.status === "ready";
      let first = icon("file");
      if (many && ok) {
        first = el("input", { type: "checkbox", checked: chosen.has(d.id), data: { pick: d.id } });
        first.setAttribute("aria-label", `Ask only ${d.name}`);
        first.onchange = () => { first.checked ? chosen.add(d.id) : chosen.delete(d.id); drawScope(); };
      }
      const name = el("button", { type: "button", className: "doc-name", textContent: d.name, title: d.name });
      name.onclick = () => openPage(d.id, 1);
      const bin = el("button", { type: "button", className: "icon" }, icon("bin"));
      bin.setAttribute("aria-label", `Delete ${d.name}`);
      bin.onclick = () => removeDoc(d);
      const bar = el("div", { className: "bar" }, el("i"));
      bar.firstChild.style.transform = `scaleX(${d.done / d.pages})`;
      return el("li", {}, first, el("div", {}, name,
        d.status === "failed" ? el("p", { className: "doc-bad", textContent: d.error })
          : el("p", { className: "doc-info", textContent: ok ? plural(d.pages, "page") : `Reading page ${Math.min(d.done + 1, d.pages)} of ${d.pages}` }),
        d.status === "reading" && bar, ...warnings(d).map((w) => el("p", { className: "doc-warn", textContent: w }))), bin);
    }));
  $("docs-count").textContent = docs.length ? plural(docs.length, "PDF") : "PDFs";
  drawScope();
  drawEmpty();
}
function drawScope() {
  const n = ready().length, names = docs.filter((d) => chosen.has(d.id)).map((d) => d.name);
  $("scope").textContent = !n ? "" : names.length === 1 ? `Asking only ${names[0]}` : names.length ? `Asking ${names.length} chosen PDFs` : n === 1 ? `Asking ${ready()[0].name}` : `Asking all ${n} PDFs`;
  $("send").disabled = busy || !n;
}
async function loadDocs() {
  clearTimeout(timer);
  const was = document.activeElement?.dataset?.pick;
  docs = await api("docs");
  drawDocs();
  if (was) document.querySelector(`[data-pick="${was}"]`)?.focus();
  if (docs.some((d) => d.status === "reading")) timer = setTimeout(() => loadDocs().catch(() => { timer = setTimeout(loadDocs, 5000); }), 900);
}
function docError(text) {
  const x = el("button", { type: "button", className: "icon" }, icon("close"));
  x.setAttribute("aria-label", "Dismiss message");
  const p = el("p", {}, el("span", { textContent: text }), x);
  x.onclick = () => p.remove();
  $("doc-errors").append(p);
  if (small() && !$("docs").classList.contains("open")) drawer(true); // on a phone the list is closed, and the message with it
}
async function upload(files) {
  $("doc-errors").replaceChildren();
  for (const f of [...files]) {
    if (f.size > me.max_mb * 1048576) { docError(`${f.name}: too big. The limit is ${me.max_mb} MB.`); continue; }
    sending.push(f.name);
    drawDocs();
    const body = new FormData();
    body.append("file", f);
    try { await api("docs", { method: "POST", body }); } catch (err) { docError(`${f.name}: ${err.message}`); }
    sending.shift();
    await loadDocs().catch(() => {});
  }
}
$("add").onclick = () => $("files").click();
$("files").onchange = (e) => { upload(e.target.files); e.target.value = ""; };
const hasFiles = (e) => [...(e.dataTransfer?.types || [])].includes("Files") && !$("app").hidden;
addEventListener("dragover", (e) => { if (hasFiles(e)) { e.preventDefault(); $("drop").hidden = false; } });
addEventListener("dragleave", (e) => { if (!e.relatedTarget) $("drop").hidden = true; });
addEventListener("drop", (e) => { $("drop").hidden = true; if (hasFiles(e)) { e.preventDefault(); upload(e.dataTransfer.files); } });
const drawer = (open) => { $("docs").classList.toggle("open", open); (open ? $("close-docs") : $("open-docs")).focus(); };
$("open-docs").onclick = () => drawer(true);
$("close-docs").onclick = () => drawer(false);

/* Asks first, then does it. If it fails, the window stays open and says why. */
function sure(title, text, yes, act, password = false) {
  $("confirm-title").textContent = title;
  $("confirm-text").textContent = text;
  $("confirm-yes").textContent = yes;
  $("confirm-pass").hidden = !password;
  $("confirm-password").value = $("confirm-error").textContent = "";
  $("confirm-form").onsubmit = async (e) => {
    e.preventDefault();
    $("confirm-yes").disabled = true;
    $("confirm-error").textContent = "";
    try { await act(); $("confirm").close(); } catch (err) { $("confirm-error").textContent = err.message; }
    $("confirm-yes").disabled = false;
  };
  $("confirm").showModal();
}
$("confirm-no").onclick = () => $("confirm").close();
function removeDoc(d) {
  sure(`Delete ${d.name}?`, "The file and its text are removed from Panna. Your own copy is not touched.", "Delete PDF", async () => {
    await api(`docs/${d.id}`, { method: "DELETE" });
    if (shown?.doc === d.id) closePage();
    loadDocs().catch(() => {});
  });
}

/* ---- questions ---- */
let busy = false, turns = [];
const TRIES = ["What is the last date to apply?", "fees kitni hai?", "छुट्टी के नियम क्या हैं?"];
function drawEmpty() {
  const box = $("empty");
  $("clear-chat").hidden = !turns.length;
  $("clear-chat").disabled = busy;
  box.hidden = turns.length > 0 || busy;
  if (box.hidden) return;
  if (ready().length) {
    box.replaceChildren(el("h2", { textContent: "What do you want to find?" }), el("p", { textContent: "Every answer opens the page it came from. If your PDFs don’t have it, Panna says so." }),
      el("ul", { className: "tries" }, ...TRIES.map((t) => { const b = el("button", { type: "button", textContent: t }); b.onclick = () => { $("q").value = t; $("q").focus(); grow(); }; return el("li", {}, b); })));
  } else if (docs.some((d) => d.status === "reading") || sending.length) {
    box.replaceChildren(el("h2", { textContent: "Reading your PDF…" }), el("p", { textContent: "You can ask as soon as it is ready." }));
  } else {
    const b = el("button", { type: "button", className: "primary", textContent: "Add PDFs" });
    b.onclick = () => $("files").click();
    box.replaceChildren(el("h2", { textContent: "Add your first PDF" }), el("p", { textContent: `A prospectus, price list, notice or rule book works well. Up to ${me.max_mb} MB and ${me.max_pages} pages each.` }), b);
  }
}
function sourceButton(s, words, sure = true) {
  const b = el("button", { type: "button", className: "source" },
    el("span", { className: "quote" }, sure ? el("mark", { textContent: words }) : words),
    el("span", { className: "where" }, el("span", { textContent: s.name }), el("b", { textContent: `Page ${s.page}` })));
  b.onclick = () => openPage(s.doc, s.page, s.boxes, b);
  return b;
}
function drawTurn(t) {
  const li = el("li", { className: "turn" }, el("h3", { textContent: t.question }));
  if (t.waiting) { li.append(el("div", { className: "wait" }, el("i"), el("span", { textContent: "Searching your PDFs…" }))); return li; }
  if (t.failed) {
    const again = el("button", { type: "button", className: "link", textContent: "Ask again" });
    again.onclick = () => { turns = turns.filter((x) => x !== t); ask(t.question); };
    li.append(el("p", { className: "error", textContent: t.failed }), again);
    return li;
  }
  const buttons = t.sources.map((s) => sourceButton(s, s.quote, t.kind === "answer" || t.kind === "passages"));
  if (t.kind === "answer") {
    const p = el("div", { className: "said" });
    for (const part of t.text.split(/(\[\d+\])([.,;:!?।]*)/)) {
      const n = part?.match(/^\[(\d+)\]$/)?.[1];
      if (n && buttons[n - 1]) {
        const r = el("button", { type: "button", className: "ref", textContent: n });
        r.setAttribute("aria-label", `Source ${n}: ${t.sources[n - 1].name}, page ${t.sources[n - 1].page}`);
        r.onclick = () => buttons[n - 1].click();
        p.append(el("span", { className: "keep" }, r));
      } else if (/^[.,;:!?।]+$/.test(part) && p.lastChild?.className === "keep") p.lastChild.append(part); // no full stop alone on a line
      else p.append(part);
    }
    li.append(p);
  } else if (t.kind === "passages") {
    li.append(el("p", { className: "lead", textContent: buttons.length > 1 ? "Closest matches in your PDFs, best first" : "Closest match in your PDFs" }));
  } else {
    const near = t.kind === "near";
    li.append(el("p", { className: "said", textContent: near ? "No clear answer in your PDFs." : "Not found in your PDFs." }),
      el("p", { className: "hint", textContent: near ? "These lines are the nearest. They may not answer your question." : "Try other words, or add the PDF that covers this." }));
  }
  if (t.note) li.append(el("p", { className: "note", textContent: t.note }));
  if (buttons.length) {
    const list = el("ul", { className: "sources", hidden: t.kind === "none" }, ...buttons.map((b) => el("li", {}, b)));
    if (list.hidden) {
      const more = el("button", { type: "button", className: "link", textContent: "Show the nearest lines" });
      more.onclick = () => { list.hidden = false; more.replaceWith(el("p", { className: "hint", textContent: "These lines may not answer your question." })); buttons[0].focus(); };
      li.append(more);
    }
    li.append(list);
  }
  return li;
}
function drawTurns() {
  $("turns").replaceChildren(...turns.map(drawTurn));
  drawEmpty();
}
async function ask(question) {
  if (busy || !question.trim() || !ready().length) return;
  const t = { question: question.trim(), waiting: true };
  const after = turns.filter((x) => x.id).slice(-2).map((x) => x.id);
  turns.push(t);
  busy = true;
  drawTurns();
  drawScope();
  $("turns").lastChild.scrollIntoView({ block: "start" });
  try { Object.assign(t, await api("ask", { method: "POST", json: { question: t.question, docs: [...chosen], after } })); } catch (err) { t.failed = err.message; }
  t.waiting = false;
  busy = false;
  $("clear-chat").disabled = false;
  $("turns").lastChild.replaceWith(drawTurn(t));
  drawScope();
  $("turns").lastChild.scrollIntoView({ block: "start" });
  if (t.kind !== "none") for (const s of (t.sources || []).slice(0, 3)) new Image().src = pageUrl(s.doc, s.page); // so the page opens at once
}
const grow = () => { const q = $("q"); q.style.height = "auto"; q.style.height = `${Math.min(q.scrollHeight + 2, 160)}px`; };
$("q").oninput = grow;
$("q").onkeydown = (e) => { if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("ask").requestSubmit(); } };
$("ask").onsubmit = (e) => { e.preventDefault(); const v = $("q").value; if (busy || !v.trim() || !ready().length) return; $("q").value = ""; grow(); ask(v); };

/* ---- the page ---- */
const pageUrl = (doc, page, big = false) => `/api/docs/${doc}/pages/${page}?w=${big ? 1800 : 1100}`;
let shown = null, opener = null;
function openPage(doc, page, boxes = [], from = null) {
  const d = docs.find((x) => x.id === doc);
  if (!d) { if (from) docGone(from); return; }
  if (from) { opener = from; }
  document.querySelectorAll('.source[aria-current="true"]').forEach((b) => b.removeAttribute("aria-current"));
  from?.setAttribute("aria-current", "true");
  const first = $("page").hidden;
  shown = { doc, page, boxes, pages: d.pages, home: from ? page : 0, homeBoxes: boxes };
  $("page").hidden = false;
  $("app").classList.add("with-page");
  $("docs").classList.remove("open");
  $("page-title").textContent = d.name;
  if (first && small()) $("close-page").focus();
  drawPage();
}
function docGone(from) {
  if (!from.nextElementSibling) from.after(el("p", { className: "error", textContent: "This PDF was deleted." }));
}
function drawPage() {
  const { doc, page, pages } = shown, img = $("page-img"), sheet = $("sheet"), big = sheet.classList.contains("big");
  shown.boxes = page === shown.home ? shown.homeBoxes : [];
  $("page-count").textContent = `Page ${page} of ${pages}`;
  $("prev").disabled = page <= 1;
  $("next").disabled = page >= pages;
  $("page-error").textContent = "";
  $("marks").replaceChildren();
  sheet.hidden = false;
  sheet.classList.remove("loaded");
  img.alt = `Page ${page} of ${$("page-title").textContent}`;
  img.onload = () => {
    if (!shown || shown.page !== page || shown.doc !== doc) return;
    sheet.classList.add("loaded");
    $("marks").replaceChildren(...shown.boxes.map(([l, t, r, b], i) => {
      const m = el("i"), pad = 0.0025;
      Object.assign(m.style, { left: `${(l - pad) * 100}%`, top: `${(t - pad) * 100}%`, width: `${(r - l + pad * 2) * 100}%`, height: `${(b - t + pad * 2) * 100}%`, animationDelay: `${Math.min(i, 5) * 70}ms` });
      return m;
    }));
    const box = $("page-scroll"), at = shown.boxes[0];
    box.scrollTop = at ? Math.max(0, at[1] * sheet.clientHeight - box.clientHeight / 3) : 0;
    box.scrollLeft = at ? Math.max(0, at[0] * sheet.clientWidth - 24) : 0;
  };
  img.onerror = () => { sheet.hidden = true; $("page-error").textContent = "This page could not be shown. Close it and try again."; };
  img.src = pageUrl(doc, page, big);
}
function closePage() {
  if ($("page").hidden) return;
  $("page").hidden = true;
  $("app").classList.remove("with-page");
  document.querySelectorAll('.source[aria-current="true"]').forEach((b) => b.removeAttribute("aria-current"));
  shown = null;
  opener?.focus();
  opener = null;
}
const turnPage = (d) => { if (shown && shown.page + d >= 1 && shown.page + d <= shown.pages) { shown.page += d; drawPage(); } };
$("prev").onclick = () => turnPage(-1);
$("next").onclick = () => turnPage(1);
$("zoom").onclick = () => { const on = $("sheet").classList.toggle("big"); $("zoom").setAttribute("aria-pressed", on); drawPage(); };
$("close-page").onclick = closePage;
addEventListener("keydown", (e) => {
  if ($("confirm").open) return;
  if (e.key === "Escape") { if ($("docs").classList.contains("open")) drawer(false); else closePage(); }
  if (shown && !/INPUT|TEXTAREA/.test(document.activeElement.tagName) && document.activeElement !== $("page-scroll")) {
    if (e.key === "ArrowLeft") turnPage(-1);
    if (e.key === "ArrowRight") turnPage(1);
  }
});

/* ---- account ---- */
$("menu").addEventListener("toggle", (e) => $("account").setAttribute("aria-expanded", e.newState === "open"));
$("logout").onclick = async () => { $("menu").hidePopover(); await api("logout", { method: "POST" }).catch(() => {}); showDoor(); };
$("clear").onclick = $("clear-chat").onclick = () => {
  $("menu").hidePopover();
  sure("Clear this chat?", "Your questions and answers are removed. Your PDFs stay.", "Clear chat", async () => { await api("history", { method: "DELETE" }); turns = []; closePage(); drawTurns(); $("q").focus(); });
};
$("remove").onclick = () => {
  $("menu").hidePopover();
  sure("Delete your account?", "Your PDFs, questions and login are removed for good. This can’t be undone.", "Delete account", async () => { await api("delete-account", { method: "POST", json: { email: "", password: $("confirm-password").value } }); showDoor(); }, true);
};

async function enter() {
  me = await api("me");
  $("who").textContent = me.email;
  $("limits").textContent = me.ai ? "Matching text from your PDFs is sent to the AI service you set up, to write answers." : "No AI key is set, so Panna shows the matching text instead of writing an answer.";
  turns = await api("history");
  $("door").hidden = true;
  $("app").hidden = false;
  await loadDocs();
  drawTurns();
  $("log").scrollTop = $("log").scrollHeight;
  if (!small()) $("q").focus();
}
async function begin() {
  try {
    const s = await api("start");
    needsCode = s.code;
    if (s.signed_in) return await enter();
  } catch (err) {
    await showDoor();
    $("auth-error").textContent = err.message;
    return;
  }
  showDoor();
}
begin();
