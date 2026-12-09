// Where this computer's Vellum is, and the window's own settings (size, position, zoom).
// Saved in %APPDATA%\Vellum\config.json for the person signed in to Windows.
const { app } = require("electron");
const fs = require("fs");
const path = require("path");

let cache = null;
const file = () => path.join(app.getPath("userData"), "config.json");

function load() {
  if (cache) return cache;
  try { cache = JSON.parse(fs.readFileSync(file(), "utf8")) || {}; } catch { cache = {}; }
  return cache;
}

function save(patch) {
  cache = { ...load(), ...patch };
  try {
    fs.mkdirSync(path.dirname(file()), { recursive: true });
    const tmp = file() + ".tmp";
    fs.writeFileSync(tmp, JSON.stringify(cache, null, 2));
    fs.renameSync(tmp, file());          // never leaves a half-written file behind
  } catch { /* a read-only profile still runs, it just won't remember */ }
  return cache;
}

// "MAINPC" -> https://MAINPC:8765 (an office PC); "vellum.example.com" -> https://vellum.example.com.
// Only the address itself is kept, never a path. Plain http is allowed only for this same computer.
function normalise(input) {
  let s = String(input || "").trim();
  if (!s) return null;
  if (!/^[a-z]+:\/\//i.test(s)) {
    const host = s.split("/")[0];
    s = "https://" + host + (!host.includes(".") && !host.includes(":") ? ":8765" : "");
  }
  let u;
  try { u = new URL(s); } catch { return null; }
  const local = ["localhost", "127.0.0.1", "[::1]"].includes(u.hostname);
  if (u.protocol !== "https:" && !(u.protocol === "http:" && local)) return null;
  if (u.username || u.password) return null;
  return u.origin;
}

// The installer can leave the address in C:\ProgramData\Vellum\server.txt for everyone on the PC.
function installerServer() {
  const base = process.env.ProgramData || process.env.PROGRAMDATA;
  if (!base) return null;
  try { return normalise(fs.readFileSync(path.join(base, "Vellum", "server.txt"), "utf8").split(/\r?\n/)[0]); } catch { return null; }
}

function argServer() {
  const a = process.argv.find((x) => x.startsWith("--server="));
  return a ? normalise(a.slice(9)) : null;
}

// In order: this person's choice, then what the installer left, then the command line (tests).
function server() {
  return normalise(load().server) || installerServer() || argServer() || normalise(process.env.VELLUM_SERVER);
}

module.exports = { load, save, normalise, server, installerServer, file };
