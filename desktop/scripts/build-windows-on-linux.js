// Builds Vellum-Setup.exe on Linux or a Mac without Wine.
//   node scripts/build-windows-on-linux.js
// The normal Windows build (GitHub Actions) doesn't need this. electron-builder usually runs the
// half-built installer under Wine to pull out the uninstaller; it also has a plain JavaScript way of
// doing the same thing, which it uses on some Macs. This switches that way on, then builds as usual.
// The result is unsigned, like the GitHub build.
const path = require("path");
const dir = path.join(__dirname, "..");
const mv = require(require.resolve("app-builder-lib/out/util/macosVersion", { paths: [dir] }));
mv.isMacOsCatalina = () => true;
const { build, Platform, Arch } = require(require.resolve("electron-builder", { paths: [dir] }));
build({ projectDir: dir, targets: Platform.WINDOWS.createTarget("nsis", Arch.x64), publish: "never" })
  .then((files) => console.log("Built:\n  " + files.join("\n  ")))
  .catch((e) => { console.error("The build failed:", e.message); process.exit(1); });
