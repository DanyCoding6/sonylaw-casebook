// The app's own set-up and offline pages.
(() => {
  const $ = (s) => document.getElementById(s);
  const q = new URLSearchParams(location.search);
  const api = window.vellumLocal;
  if (!api) return;
  const page = document.body.dataset.page;

  if (page === "offline") {
    const addr = q.get("addr") || "";
    $("addr").textContent = addr || "not set";
    const office = /:8765$/.test(addr) && !/localhost|127\.0\.0\.1/.test(addr);
    const why = {
      cert: "Vellum answered, but this computer doesn't trust its security certificate yet. On an office computer, run the Vellum App set-up once more, or ask whoever looks after the computers.",
      notvellum: "Something answered at this address, but it isn't Vellum. Check the address is right.",
      down: office ? "The main office computer may be switched off, asleep or restarting, or this computer isn't on the office network."
        : /localhost/.test(addr) ? "Vellum may still be starting up on this computer. It usually takes a few seconds after the computer is switched on."
        : "This computer may be offline, or Vellum may be restarting.",
    }[q.get("why")] || "";
    $("why").textContent = why;
    if (q.get("why") === "cert") { $("h").textContent = "Vellum's connection isn't trusted yet"; }
    $("retry").onclick = () => { $("retry").disabled = true; $("retry").textContent = "Trying…"; api.retry(); };
    $("change").onclick = () => api.setup();
    document.addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === "F5") api.retry(); });
  }

  if (page === "setup") {
    const input = $("a"), msg = $("msg"), go = $("go");
    input.value = q.get("addr") || "";
    $("ver").textContent = "Vellum app " + (q.get("version") || api.version || "");
    if (q.get("addr")) { $("cancel").hidden = false; }
    $("cancel").onclick = () => api.cancel();
    const say = (t, cls = "") => { msg.textContent = t; msg.className = "msg " + cls; };
    if (q.get("message")) say(q.get("message"), "warn");
    input.focus(); input.select();
    $("f").onsubmit = async (e) => {
      e.preventDefault();
      const v = input.value.trim();
      if (!v) return;
      go.disabled = true; go.textContent = "Checking…"; say("");
      const r = await api.check(v);
      if (r.ok) {
        say("Found Vellum at " + r.origin + ". Connecting…");
        const s = await api.save(v);
        if (!s.ok) { go.disabled = false; go.textContent = "Connect"; say("Vellum stopped answering. Try again.", "bad"); }
        return;
      }
      go.disabled = false; go.textContent = "Connect";
      say({
        bad: "That doesn't look like an address. Type the office computer's name or the web address.",
        cert: "Vellum is there, but this computer doesn't trust its security certificate yet. On an office computer, run the Vellum App set-up from the office, or ask whoever looks after the computers.",
        notvellum: "Something answered at that address, but it isn't Vellum.",
        down: "Couldn't reach Vellum at " + (r.origin || "that address") + ". Check the name, and that the computer is switched on and on the same network.",
      }[r.why] || "Couldn't reach Vellum at that address.", "bad");
      input.focus();
    };
  }
})();
