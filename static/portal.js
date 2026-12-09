// The client portal. Plain words, big buttons, nothing kept on the phone.
"use strict";
const TOKEN = decodeURIComponent(location.pathname.split("/p/")[1] || "").split("/")[0];
const app = document.getElementById("app");
const $ = (s, el = document) => el.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const TICK = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"><path d="M5 12l5 5 9-10"/></svg>`;
let ME = null, HELLO = {};

async function api(path, opts = {}) {
  const o = { method: opts.method || "GET", headers: {}, credentials: "same-origin" };
  if (opts.body instanceof FormData) o.body = opts.body;
  else if (opts.body !== undefined) { o.body = JSON.stringify(opts.body); o.headers["Content-Type"] = "application/json"; }
  const r = await fetch(path, o);
  if (!r.ok) {
    let m = "Something went wrong. Please try again.";
    try { m = (await r.json()).detail || m; } catch {}
    const e = new Error(typeof m === "string" ? m : "Something went wrong. Please try again."); e.status = r.status; throw e;
  }
  return r.json();
}

function setFirm(name) { $("#firm").textContent = name || "Your solicitors"; document.title = `${name || "Your case"}: your case`; }

async function start() {
  try { HELLO = await api("/api/portal/hello"); setFirm(HELLO.firm); } catch {}
  if (!TOKEN) return gate("This link is incomplete. Please open the full link from our email.");
  try { ME = await api(`/api/portal/me?t=${encodeURIComponent(TOKEN)}`); route(); }
  catch (e) { gate(e.status === 401 && !/PIN/.test(e.message) ? e.message : ""); }
}

function gate(msg) {
  $("#out").hidden = true;
  const call = HELLO.phone ? `<p class="small muted" style="margin:14px 0 0">Don't have your PIN? Call us on <a href="tel:${esc(HELLO.phone.replace(/\s/g, ""))}">${esc(HELLO.phone)}</a>.</p>` : "";
  app.innerHTML = `<div class="gate"><div class="card">
    <h1>Enter your PIN</h1><p class="muted">We gave you a 6-digit PIN by phone or text message. It's different from this link, to keep your case private.</p>
    <form id="pf" autocomplete="off"><label for="pin" class="sr">PIN</label>
      <input id="pin" class="pin" type="password" inputmode="numeric" pattern="[0-9]*" maxlength="6" autocomplete="one-time-code" required>
      <button class="wide" style="margin-top:16px">Open my case</button></form>
    ${msg ? `<div class="err">${esc(msg)}</div>` : ""}<div id="perr"></div>${call}</div>
    <p class="small muted">You'll be signed out after 20 minutes without use.</p></div>`;
  const f = $("#pf"), pin = $("#pin");
  pin.focus();
  pin.oninput = () => { pin.value = pin.value.replace(/\D/g, "").slice(0, 6); };
  f.onsubmit = async (e) => {
    e.preventDefault();
    const b = f.querySelector("button"); b.disabled = true;
    try { await api("/api/portal/open", { method: "POST", body: { token: TOKEN, pin: pin.value } });
      ME = await api(`/api/portal/me?t=${encodeURIComponent(TOKEN)}`); location.hash = ""; route(); }
    catch (err) { $("#perr").innerHTML = `<div class="err">${esc(err.message)}</div>`; pin.value = ""; pin.focus(); b.disabled = err.status === 423; }
  };
}

function route() {
  $("#out").hidden = false;
  setFirm(ME.firm.name);
  const m = location.hash.match(/^#sign\/(\d+)/);
  if (m) return signPage(+m[1]);
  home();
}
window.addEventListener("hashchange", () => { if (ME) route(); });
$("#out").onclick = async () => { try { await api("/api/portal/signout", { method: "POST" }); } catch {} ME = null; location.hash = ""; gate("You've signed out."); };

async function refresh() {
  try { ME = await api(`/api/portal/me?t=${encodeURIComponent(TOKEN)}`); }
  catch (e) { if (e.status === 401) { ME = null; return gate(e.message); } throw e; }
}

function home() {
  const p = ME.progress, owed = ME.needs.filter((n) => !n.received), got = ME.needs.filter((n) => n.received);
  const waiting = ME.sign.filter((s) => s.status === "waiting"), signed = ME.sign.filter((s) => s.status === "signed");
  const steps = p.stages.length ? `<ol class="steps">${p.stages.map((s, i) => `<li class="${i < p.index ? "done" : i === p.index ? "cur" : ""}"><span class="dot"></span>${esc(s)}${i === p.index ? ` <span class="muted small">· now</span>` : ""}</li>`).join("")}</ol>` : "";
  app.innerHTML = `
    <h1>Hello ${esc(ME.client)}</h1>
    <p class="muted" style="margin:0">${esc(ME.matter.title)} · ${esc(ME.matter.ref)}${ME.matter.who ? `<br>Your solicitor: ${esc(ME.matter.who)}` : ""}</p>
    ${waiting.length ? `<section class="card urgent"><h2>Please sign</h2>${waiting.map((s) => `<div class="row"><div class="grow"><b>${esc(s.title)}</b><div class="small muted">Sent ${esc(s.requested)}${s.pages ? ` · ${s.pages} page${s.pages === 1 ? "" : "s"}` : ""}</div></div>
      <a class="btn" href="#sign/${s.id}">Read and sign</a></div>`).join("")}</section>` : ""}
    <section class="card"><h2>How your case is going</h2>${steps}
      ${p.message ? `<div class="now">${esc(p.message)}</div>` : p.stages.length ? "" : `<p class="muted">We'll show your case's progress here.</p>`}
      ${ME.next_date ? `<div class="date"><div><div class="small muted">Next important date</div><b>${esc(ME.next_date.date)}</b><div>${esc(ME.next_date.what)}</div></div></div>` : ""}</section>
    <section class="card" id="needs"><h2>What we need from you</h2>
      ${owed.length ? `<p class="muted small" style="margin-top:-4px">Press Send, then take a clear photo or choose the file. Photos, PDFs and Word documents all work, up to ${ME.upload_mb} MB each.</p>` +
        owed.map((n) => `<div class="row"><span class="box"></span><div class="grow">${esc(n.item)}</div><button class="secondary" data-up="${n.id}">Send</button></div>`).join("")
        : `<p class="muted">${got.length ? "Thank you, we have everything we asked for." : "Nothing at the moment. We'll list anything we need here."}</p>`}
      ${got.map((n) => `<div class="row"><span class="tick">${TICK}</span><div class="grow muted">${esc(n.item)}<div class="small">Received</div></div></div>`).join("")}
      <div id="upmsg"></div>
      <button class="link" data-up="" style="margin-top:10px">Send us something else</button>
      <input type="file" id="file" multiple hidden accept="image/*,.pdf,.docx,.xlsx,.txt,.csv,.heic,.heif"></section>
    ${ME.shared.length || signed.length ? `<section class="card"><h2>Documents from us</h2>
      ${signed.map((s) => `<div class="row"><span class="tick">${TICK}</span><div class="grow"><b>${esc(s.title)}</b><div class="small muted">You signed this on ${esc(s.signed)}</div></div>${s.signed_document_id ? `<a class="btn secondary" href="/api/portal/documents/${s.signed_document_id}" target="_blank" rel="noopener">Open</a>` : ""}</div>`).join("")}
      ${ME.shared.map((d) => `<div class="row"><div class="grow"><b>${esc(d.filename)}</b><div class="small muted">Shared ${esc(d.shared)}</div></div><a class="btn secondary" href="/api/portal/documents/${d.id}" target="_blank" rel="noopener">Open</a></div>`).join("")}</section>` : ""}
    ${ME.sent.length ? `<section class="card"><h2>What you've sent us</h2>${ME.sent.slice(0, 8).map((d) => `<div class="row"><span class="tick">${TICK}</span><div class="grow">${esc(d.filename)}<div class="small muted">${esc(d.when)}</div></div></div>`).join("")}${ME.sent.length > 8 ? `<p class="small muted">and ${ME.sent.length - 8} more</p>` : ""}</section>` : ""}
    <section class="card"><h2>Send us a message</h2>
      <form id="mf"><label for="mt" class="sr">Your message</label><textarea id="mt" maxlength="4000" placeholder="Write your question or news here. We'll reply as soon as we can."></textarea>
      <button style="margin-top:12px">Send message</button><div id="mmsg"></div></form>
      ${ME.messages.length ? `<details style="margin-top:14px"><summary class="small muted">Messages you've sent (${ME.messages.length})</summary>${ME.messages.map((x) => `<div class="row"><div class="grow"><div class="small muted">${esc(x.when)}</div><div style="white-space:pre-line">${esc(x.body)}</div></div></div>`).join("")}</details>` : ""}</section>
    ${contactCard()}
    <p class="foot small muted">This page is private to you. Please don't share the link or your PIN.</p>`;
  wireUploads();
  $("#mf").onsubmit = async (e) => {
    e.preventDefault();
    const t = $("#mt"), b = e.target.querySelector("button");
    if (!t.value.trim()) return t.focus();
    b.disabled = true;
    try { await api("/api/portal/message", { method: "POST", body: { text: t.value } });
      t.value = ""; await refresh(); if (ME) { home(); $("#mmsg").innerHTML = `<div class="ok">Thank you. Your message has been sent to us.</div>`; } }
    catch (err) { if (err.status === 401) return gate(err.message); $("#mmsg").innerHTML = `<div class="err">${esc(err.message)}</div>`; b.disabled = false; }
  };
}

function contactCard() {
  const f = ME.firm;
  if (!f.phone && !f.email && !f.address) return "";
  return `<section class="card contact"><h2>Contact us</h2>
    ${f.phone ? `<p style="margin:0 0 6px">Phone: <a href="tel:${esc(f.phone.replace(/\s/g, ""))}">${esc(f.phone)}</a></p>` : ""}
    ${f.email ? `<p style="margin:0 0 6px">Email: <a href="mailto:${esc(f.email)}">${esc(f.email)}</a></p>` : ""}
    ${f.address ? `<p class="muted small" style="margin:8px 0 0;white-space:pre-line">${esc(f.address)}</p>` : ""}</section>`;
}

function wireUploads() {
  const input = $("#file");
  let need = "";
  document.querySelectorAll("[data-up]").forEach((b) => (b.onclick = () => { need = b.dataset.up; input.value = ""; input.click(); }));
  input.onchange = () => {
    if (!input.files.length) return;
    const fd = new FormData();
    [...input.files].forEach((f) => fd.append("files", f));
    fd.append("need_id", need);
    const box = $("#upmsg");
    box.innerHTML = `<div class="small muted" style="margin-top:12px">Sending ${input.files.length} file${input.files.length === 1 ? "" : "s"}…</div><div class="bar"><i id="upbar"></i></div>`;
    const x = new XMLHttpRequest();
    x.open("POST", "/api/portal/upload");
    x.upload.onprogress = (e) => { if (e.lengthComputable) $("#upbar").style.width = Math.round((e.loaded / e.total) * 100) + "%"; };
    x.onload = async () => {
      let d = {}; try { d = JSON.parse(x.responseText); } catch {}
      if (x.status === 401) return gate(d.detail || "");
      if (x.status >= 300) { box.innerHTML = `<div class="err">${esc(d.detail || "That didn't send. Please try again.")}</div>`; return; }
      await refresh(); if (!ME) return;
      home();
      $("#upmsg").innerHTML = `<div class="ok">Thank you. We've got ${d.files.length === 1 ? "your file" : `your ${d.files.length} files`}.</div>`;
      $("#needs").scrollIntoView({ block: "start" });
    };
    x.onerror = () => { box.innerHTML = `<div class="err">That didn't send. Please check your internet connection and try again.</div>`; };
    x.send(fd);
  };
}

async function signPage(sid) {
  let s;
  try { s = await api(`/api/portal/sign/${sid}`); }
  catch (e) { if (e.status === 401) return gate(e.message); app.innerHTML = `<button class="back" id="bk">‹ Back</button><div class="err">${esc(e.message)}</div>`; $("#bk").onclick = () => (location.hash = ""); return; }
  window.scrollTo(0, 0);
  if (s.status === "signed") {
    app.innerHTML = `<button class="back" id="bk">‹ Back to your case</button><section class="card"><h1>Signed</h1><p>You've signed <b>${esc(s.title)}</b>. Thank you.</p>
      ${s.signed_document_id ? `<a class="btn" href="/api/portal/documents/${s.signed_document_id}" target="_blank" rel="noopener">Open your signed copy</a>` : ""}</section>`;
    $("#bk").onclick = () => (location.hash = "");
    return;
  }
  const pages = Array.from({ length: s.pages || 1 }, (_, i) => `<img loading="lazy" src="/api/portal/sign/${sid}/page/${i}.png" alt="Page ${i + 1} of ${s.pages}">`).join("");
  app.innerHTML = `<button class="back" id="bk">‹ Back to your case</button>
    <h1>${esc(s.title)}</h1>
    ${s.message ? `<div class="now" style="margin:10px 0">${esc(s.message)}</div>` : ""}
    <p class="muted small">Please read every page before you sign. <a href="/api/portal/sign/${sid}/file" target="_blank" rel="noopener">Open it as a PDF</a></p>
    <div class="pages">${pages}</div>
    <section class="card" id="sigcard"><h2>Sign</h2>
      <form id="sf">
        <label for="nm">Your full name</label><input id="nm" type="text" autocomplete="name" placeholder="First name and surname" required>
        <label>Draw your signature <span class="muted small">(optional, with your finger or mouse)</span></label>
        <div class="pad"><canvas id="cv"></canvas><div class="hint" id="cvh">Sign here</div></div>
        <button type="button" class="link" id="clr">Clear</button>
        <label class="agree"><input type="checkbox" id="ag"><span>${esc(s.agreement)}</span></label>
        <button class="wide" style="margin-top:16px" id="sb">Sign the document</button>
        <div id="serr"></div>
      </form>
      <p class="small muted" style="margin:16px 0 0">When you sign, we add a page that records your name, the time, and the device you used. <button class="link" id="dec">I don't want to sign this</button></p>
    </section>`;
  $("#bk").onclick = () => (location.hash = "");
  const pad = signaturePad($("#cv"), () => ($("#cvh").hidden = true));
  $("#clr").onclick = () => { pad.clear(); $("#cvh").hidden = false; };
  $("#sf").onsubmit = async (e) => {
    e.preventDefault();
    const err = $("#serr"); err.innerHTML = "";
    if (!$("#ag").checked) { err.innerHTML = `<div class="err">Please tick the box to say you've read it and agree to sign electronically.</div>`; return; }
    const b = $("#sb"); b.disabled = true; b.textContent = "Signing…";
    try { await api(`/api/portal/sign/${sid}`, { method: "POST", body: { name: $("#nm").value, agree: true, drawn: pad.empty() ? null : pad.png() } });
      await refresh(); if (ME) signPage(sid); }
    catch (x) { if (x.status === 401) return gate(x.message); err.innerHTML = `<div class="err">${esc(x.message)}</div>`; b.disabled = false; b.textContent = "Sign the document"; }
  };
  $("#dec").onclick = () => {
    $("#sigcard").innerHTML = `<h2>Not signing</h2><p class="muted">That's fine. Tell us why if you like, and we'll be in touch.</p>
      <form id="df"><label for="dr">Your reason (optional)</label><textarea id="dr" maxlength="1000"></textarea>
      <button style="margin-top:12px">Tell us</button> <button type="button" class="secondary" id="dcan" style="margin-top:12px">Go back</button><div id="derr"></div></form>`;
    $("#dcan").onclick = () => signPage(sid);
    $("#df").onsubmit = async (e) => {
      e.preventDefault();
      try { await api(`/api/portal/sign/${sid}/decline`, { method: "POST", body: { reason: $("#dr").value } }); await refresh(); if (ME) { location.hash = ""; home(); } }
      catch (x) { if (x.status === 401) return gate(x.message); $("#derr").innerHTML = `<div class="err">${esc(x.message)}</div>`; }
    };
  };
}

function signaturePad(cv, onDraw) {
  const ctx = cv.getContext("2d");
  let drawing = false, any = false, last = null;
  const size = () => {
    const r = cv.getBoundingClientRect(), dpr = Math.max(1, window.devicePixelRatio || 1);
    cv.width = Math.round(r.width * dpr); cv.height = Math.round(r.height * dpr);
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.lineWidth = 2.4; ctx.lineCap = "round"; ctx.lineJoin = "round"; ctx.strokeStyle = "#13223a";
  };
  size();
  window.addEventListener("resize", () => { if (!any) size(); });
  const pos = (e) => { const r = cv.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  cv.addEventListener("pointerdown", (e) => { drawing = true; last = pos(e); cv.setPointerCapture(e.pointerId); e.preventDefault(); });
  cv.addEventListener("pointermove", (e) => {
    if (!drawing) return;
    const p = pos(e);
    ctx.beginPath(); ctx.moveTo(last[0], last[1]); ctx.lineTo(p[0], p[1]); ctx.stroke();
    last = p; if (!any) { any = true; onDraw(); }
  });
  ["pointerup", "pointercancel", "pointerleave"].forEach((t) => cv.addEventListener(t, () => (drawing = false)));
  return { clear: () => { ctx.clearRect(0, 0, cv.width, cv.height); any = false; }, empty: () => !any, png: () => cv.toDataURL("image/png") };
}

start();
