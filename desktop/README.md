# Vellum for Windows

This folder is the Vellum app for Windows. It's a proper installed program, with its own icon, its own window and its own title bar. It isn't a browser shortcut. It opens the firm's Vellum (on the main office PC, or the cloud address) and adds the things a browser can't do:

- **Searches this computer.** When someone asks Vellum to find a client's document, the app looks through Desktop, Documents, Downloads, Pictures, OneDrive and the firm's shared folders from Settings. It asks the Windows search index first and then looks through the folders itself, starting with folders named after the client. It only looks at documents, never whole drives, and it will only open or upload a file it has just shown.
- **Opens files in their own program.** Downloads go to `Downloads\Vellum` without a "Save as" box. Documents open in Word, Acrobat and so on, and anything else is shown in its folder.
- **Behaves like a Windows program.** It has a navy title bar with the normal window buttons, and it remembers its size and place. It shows taskbar badges and notifications when something needs attention, but the notification only gives a count and never client details. Right-clicking the taskbar icon gives *New matter*, *Ask Vellum* and *Search*. Right-click menus check spelling in UK English, and Ctrl + and Ctrl − change the text size.
- **Counts time in Word.** While a matter's document that Vellum opened is still open in Word or Excel, and the person is at the computer and not in Vellum itself, the app tells Vellum, which turns it into a time suggestion. Nothing is recorded until the person saves it.
- **Copes when Vellum can't be reached.** It shows a calm "Can't reach Vellum" page and keeps trying by itself.

The firm's name and everything else on screen come from the Vellum server's Settings. Nothing about the firm is built into the app.

## Installing it

- **Office PCs.** The office installers (`Vellum-App-Setup.exe` for other PCs and `Vellum-Main-PC-Setup.exe` for the main PC) install the app for the person running them. They also tell the app where Vellum is, so nobody has to type anything.
- **Anyone else.** Go to Vellum's **Settings › Technical set-up › Vellum app for Windows** and press Download. The main office PC hands out its own copy, and a cloud copy hands out the latest published build.
- It installs for one Windows user without needing an administrator. On a PC that several people share, each person installs it once from Settings.
- It isn't signed with a code-signing certificate yet. The first time, Windows may say "Windows protected your PC". Press **More info**, then **Run anyway**.

## Where it connects

The app opens the first address it finds from this list:

1. the address it saved last time (`%APPDATA%\Vellum\config.json`)
2. the address the office installer left in `C:\ProgramData\Vellum\server.txt`
3. `--server=ADDRESS` on the command line, or the `VELLUM_SERVER` setting

If it finds none, it shows a short set-up page that asks for the address. That is the main office PC's name (it fills in `https://NAME:8765` itself) or the cloud address. Before saving, it checks that the address really is Vellum. To change it later, open the account menu (your initials, bottom left), choose **Vellum app…**, then **Change Vellum's address…**. The same button is on the Settings card.

The office PC's security certificate is trusted through Windows itself, because the installer adds it. The app never switches certificate checks off.

## Updates

The app checks for a new version 30 seconds after it starts and every 4 hours after that. It looks at the "latest" build on GitHub, downloads any new version quietly, and installs it the next time the app is closed. People can also choose **Vellum app… › Check for updates**. No administrator is needed.

## Safety

- The app window only ever shows Vellum. Links to any other website open in the normal browser.
- Only Vellum's own pages get the app's extra tools. They can use the microphone (for dictation) and notifications. They can't use the camera, location or anything else.
- The page code is fully separated from the computer: Electron's sandbox and context isolation are on, and Node is off in pages.

## For developers

```
cd desktop
npm install
npm start -- --server=http://localhost:8765     # run it from source
npm test                                         # quick check against a stand-in server (needs a screen; use xvfb-run on Linux)
npm run dist                                     # build Vellum-Setup.exe (on Windows)
node scripts/build-windows-on-linux.js           # build Vellum-Setup.exe on Linux, without Wine
```

The installer lands in `../dist-desktop`. GitHub Actions (`.github/workflows/windows-installers.yml`) builds it on Windows on every push to main. It runs `npm test` against the built app, puts the installer inside the office installers, and publishes it with `latest.yml` (which the updater reads) to the "latest" release.

Settings for testing: `VELLUM_USER_DATA` (use another settings folder), `VELLUM_NO_UPDATES=1`, and `VELLUM_DEVTOOLS=1` (lets Ctrl+Shift+I open developer tools in a built copy).

The app writes a log to `%APPDATA%\Vellum\logs\vellum.log`. **Vellum app… › Open the app's log folder** opens it.

The browser helper `vellum_finder.py` (VellumFinder.exe) still works for people who use Vellum in a browser. The web app uses the app's own search when it runs inside the app, and the helper otherwise.
