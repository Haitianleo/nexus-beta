# NEXUS AI Ecosystem — 0.59.0 beta

**English** · [Español ↓](#español) · Windows 11 x64

NEXUS is a free Windows app that helps you tune graphics for each game. See how a change affects average FPS, the slowest frames and stuttering on your PC.

**[Download NEXUS 0.59.0 for Windows](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe)** · [Release notes](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.59.0-beta) · [Installation guide](GUIDE.md) · [SHA-256](#download)

The installer is unsigned. If you already installed the 0.59.0 preview, you have the same build.

![NEXUS 0.59.0 Home showing FPS, 1% lows and PC usage during a recorded Phantom Blade Zero session](images/home-059.png)

## What's new in 0.59.0

- **Choose when changes happen.** In **Games**, select **Configure** next to **Play**. Each game can use recommendations, adjustments on exit or verified live changes.
- **Compare smoothness.** The game page shows average FPS, 1% lows and how many frames took longer than 50 ms per minute. If comparable frame timings are missing, the result stays pending.
- **Keep control of image quality.** Automatic tuning follows your profile. When performance leaves enough room over time, NEXUS can gradually restore detail.

Live support depends on the game, hardware and setting. Some changes take effect only on the next launch. Live shadow and texture adjustments have yet to be validated in commercial games.

## How it works

1. Go to **Games → Configure** and choose a graphics profile. Set an FPS target for that game if you want one.
2. Select **Measure first** to record a session with your current settings, or **Optimize now** when a suggestion is available.
3. Play a similar area in each session. Select **View measurements** to compare the results. NEXUS records frame times with [PresentMon](https://github.com/GameTechDev/PresentMon).
4. Use **Restore settings** to undo changes managed by NEXUS.

![Example of graphics profiles, an FPS target and automation controls in NEXUS 0.59.0](images/profile-059.png)

### Your FPS target

Choose **More FPS**, **Balanced**, **Higher quality** or **Automatic**. In supported comparisons, NEXUS checks average FPS against both your original settings and the last accepted result. A drop of up to 5% is acceptable only if the lows improve.

## Launchers

NEXUS looks for games from Steam, Epic Games, Xbox (including PC Game Pass and Microsoft Store), GOG, Ubisoft Connect, the EA app, Amazon Games and Riot Games. Detection varies by launcher. For a missing game, choose **Games → Add game** and select its executable.

![Example library in NEXUS 0.59.0 with Play and Configure side by side](images/games-059.png)

The screenshots above use the public interface with an example library and recorded data. They illustrate the controls. See [test coverage](#tested-and-not-tested-yet) for more detail.

## Graphics cards

NEXUS has been tested on an NVIDIA GeForce RTX 3080. Intel and AMD coverage is more limited. This build does not include AMD driver tuning. Game settings and Windows graphics options depend on the title and your system.

**Have an AMD or Intel card? I need your help.** I don't have one to test with. In NEXUS go to **Settings → Help → Export diagnostics** and send me the `.zip`: how to do it is in [Tell me how it went](#tell-me-how-it-went).

<details>
<summary>Settings guide, locked options and game files</summary>

## Settings guide

Suggested by a Reddit user: like the "optimized settings" guides from hardware channels, but measured on **your** PC.

- First, one reference session with no changes. Then **one setting per session**: shadows, global illumination, reflections, effects, post-processing and draw distance, each one level lower.
- After those, the guide also tries graphics driver and Windows options that don't touch the game's files: on NVIDIA, threaded optimization and an unlimited shader cache; on Intel, low latency; in Windows, optimizations for windowed games and variable refresh rate. In a game with anti-cheat, unless you gave the extra permissions, these are the only ones it tries.
- For each setting you see the FPS gained or lost, the 1% low, and a verdict: *clear gain*, *lowers FPS*, *no measurable effect* or *unclear*. If it's unclear, the same test runs one more session.
- Each setting goes back the way it was after it's measured. At the end you tick the ones that are worth it to you, and NEXUS applies only those.
- If the game puts its settings file back (some games do), the guide notices on the first test and carries on through Engine.ini, which the game reads at startup. It then also writes the exact variables the game itself uses for that level, read from the game's own configuration inside its packages (only when they aren't encrypted), so the values are the game's own, not made up. The table shows it as "via Engine.ini · N variables from the game".
- **Forget what was learned:** to run the guide again from scratch, this button sets aside what NEXUS checked about that game on your PC. It doesn't change the game or undo anything you applied.

Its limits, plainly: it takes several sessions; it measures normal play, not a repeated benchmark scene, so it is noisier than a benchmark (play in similar areas); and it doesn't judge image quality, which you decide by looking at the game. It passes automated tests, but how accurate it is in real play sessions is still to be seen.

![The settings guide at the start, on SILENT HILL: Townfall: six settings to test, beginning with a reference session](images/guide.jpg)

*Earlier interface. The current game page places these options under Configure.*

## Keep a setting as it is

Asked on Reddit: "I want ray tracing on and let it tune the rest." Each game has **What NEXUS leaves alone in this game**: one button per kind of setting (ray tracing, shadows, textures…). AUTO AI, Optimize and the settings guide leave those alone. If NEXUS had already changed one, it puts it back, unless you changed it yourself in the game menu afterwards.

When AUTO AI changes something it reminds you right there: if something looks worse (say, blurrier shadows), tick it in **What NEXUS leaves alone** and it goes back.

It passes automated tests but hasn't been tried in real play sessions yet.

## The game's files

- **Engine.ini isn't only NEXUS's.** You can edit it yourself, and some games (Mortal Shell II, for example) save their own options there. When NEXUS undoes a change it removes only its own lines; if nobody else touched the file, it goes back exactly as it was.
- **Settings saved in `.sav` files.** Some Unreal games keep their graphics options in their own save file and ignore their `.ini`. NEXUS writes those too, with a backup, only with the game closed, and checks them after you play. Encrypted or unknown files are marked *Not recognized* and left alone. It never writes saved games.
- **Mod files are read-only.** Whatever sits in a mod folder (Mods, ~mods, UE4SS, ReShade, BepInEx…) is read, never written.
- **25 kinds of settings.** In any game that saves them in readable files, NEXUS tells apart 25 kinds of graphics settings: ray tracing, shadows, textures, frame generation, HDR, low latency, FPS limit and more. Checked against the real settings files of three games.
- **Documents in OneDrive.** If Windows keeps your Documents folder in OneDrive (the usual case with its backup turned on), NEXUS looks there too.

</details>

## Games with anti-cheat

A common question is whether an anti-cheat will pick NEXUS up.

- NEXUS doesn't inject anything into games, doesn't read or write game memory, and never modifies executables, game data packages or anti-cheat files. FPS come from PresentMon, which reads Windows' own event tracing: no hooks, no overlay.
- When NEXUS knows a game uses an anti-cheat (Easy Anti-Cheat, BattlEye, Riot Vanguard, NCGuard, nProtect GameGuard, XIGNCODE3, EA Anti-Cheat and others), by default it only changes the graphics driver and Windows for that game. Those work outside the game, like the driver's own control panel.
- When you press AUTO AI on such a game, a single panel says so (what NEXUS knows about the anti-cheat and what it couldn't check) and offers **two separate permissions**, both unticked:
  1. **The game's settings file**: the same file the game's own graphics menu writes. It's like changing the menu yourself.
  2. **Engine.ini**: it can change things the menu doesn't offer, like fog. In an online game some rules see that as cheating, so its box says “I understand the risk” and shows that notice next to it. The choice is yours.
- Nothing goes ahead until you tick “I authorize NEXUS to make these changes in <game>”. Cancel changes nothing, and a permission is for that game only.
- **Remove permissions**, on the game's page, takes them back and puts back what was changed with them.
- How NEXUS knows: the anti-cheat's files in the game folder, what the launcher says (Riot games use Vanguard) and the public [Are We Anti-Cheat Yet?](https://areweanticheatyet.com) list, which it downloads at most once a week (nothing is sent). It can still miss one, and I can't test every anti-cheat: in competitive online games, leave both permissions off.
- **Nothing is undone on its own.** If NEXUS learns that a game uses anti-cheat after it had already changed something, it keeps it, tells you, and changes nothing else in the game's files without your permission. **Restore settings** still puts it all back.

<details>
<summary>Example of a permissions dialog from an earlier build</summary>

![The AUTO AI window on a game with Easy Anti-Cheat: driver and Windows only, and the two optional permissions unticked](images/anticheat-dialog.jpg)

*Captured with 0.39. Since 0.42 it is one panel: what NEXUS will do, what it may change, the same two unticked permissions and an “I authorize…” box.*

</details>

**Settings saves (`.sav`) count as the game's settings file:** in a game with anti-cheat, NEXUS only writes them with that game's extended permission, never saved games.

**Extended permissions are your responsibility.** NEXUS takes no responsibility for penalties or bans if you turn them on. Removing them puts back what was changed with them.

## What it does not do

- It does not modify game executables or data packages.
- It does not touch, disable or bypass anti-cheat systems.
- It does not decrypt protected files. If a game encrypts its settings, NEXUS says so and uses other routes.
- It does not make numbers up.

## Updating from the app

With update checks enabled, NEXUS checks GitHub when you open the window and every 30 minutes while it stays open. Choose **Update now** to download the installer and check its SHA-256. Windows asks for administrator approval. NEXUS then closes, updates and reopens. Profiles and backups are kept.

In 0.59.0, if a game is open when a future update arrives, you can also choose **When the game closes**. To manage update checks, open **Settings → Privacy**.

## Privacy

Installation and usage statistics are optional. The checkbox in the new installation wizard starts unchecked. Updates keep your existing choice. You can change it under **Settings → Privacy → Count usage anonymously**.

With your permission, NEXUS sends an installation confirmation and reports activity every five minutes while the app is running. The service uses a random installation ID, version and edition. It counts update checks, support and star clicks, and optional survey responses. Turning statistics off removes the local ID and stops future reports.

Game performance data and hardware readings stay on your PC. NEXUS contacts GitHub for updates and compatibility information and may fetch cover art. Exporting diagnostics creates a local file. Review it before sharing, especially in a public issue.

## Requirements

Windows 11 (64-bit) with an NVIDIA, AMD or Intel GPU. Driver options and sensor readings depend on your hardware. See [Graphics cards](#graphics-cards).

## Download

**[NEXUS-Setup-0.59.0.exe](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe)** · 47.6 MB · [Beta 0.59.0 release](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.59.0-beta) · [SHA-256 file](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe.sha256)

The installer is unsigned. Windows may display an unknown publisher warning. Compare the file with this SHA-256 before running it.

`93ebc44dc0cf914aa01be518370fc04ee2d89196de7c3bea0a34b406dab43174`

[Installation, updating and restoring settings](GUIDE.md)

## Measured results

The 0.59.0 engine was checked with simulations and recorded frame times in an Unreal Engine test scene. These tests do not establish an FPS gain in commercial games.

<details>
<summary>Earlier measurements and test coverage</summary>

| Game | Result |
|---|---|
| Phantom Blade Zero | Ray tracing turned off from outside the game: from 67 to 81 FPS on average (RTX 3080, 4K), measured and confirmed by the game itself. AUTO AI then tried a lower shadow level, measured no improvement and removed it by itself. |

This result comes from a single PC and an earlier version. Yours may differ: that is what the beta is for.

![Phantom Blade Zero after AUTO AI: optimized, verified, and a test that didn't help removed by itself](images/optimization.jpg)

*Captured with an earlier version, which showed the setting's internal name; the beta now shows plain names.*

## Tested and not tested yet

What has been tried for real on the test PC (RTX 3080, Windows 11), and what has only passed automated tests with sample data:

| Area | Where it stands |
|---|---|
| Steam and Epic Games | Tried with real games. |
| Xbox, PC Game Pass and Microsoft Store | NEXUS found a real Microsoft Store game on the test PC. Launching and measuring a PC Game Pass game hasn't been tried yet. |
| EA app and Ubisoft Connect | NEXUS detects the launcher on the test PC; not tried with a game installed. |
| GOG, Amazon Games, Riot Games and non-Steam games added to Steam | Sample data only: not tried with the real launcher. |
| Add a game and the launcher filter | Automated tests only: not tried in the real window yet. |
| NVIDIA | Tried on an RTX 3080. The two driver options new in 0.40 (threaded optimization and shader cache) and the new Windows options: automated tests only. |
| Intel: driver settings, temperature and fan | Not tried on a real Intel card. |
| AMD: temperature, fan and power draw | Not tried on a real Radeon. |
| Documents in OneDrive | The folder is found on the test PC; not tried yet with a game that keeps its settings there. |
| Reading your PC and what limits each game (0.42) | Tried on the test PC (RTX 3080, Ryzen 7 7700X). AMD and Intel graphics cards and laptops: simulated data only. The heat signal that confirms a thermal limit exists only on NVIDIA. |
| Battle.net | Sample data only. |
| The single permission panel (0.42) | Tried in the real window: it shows, Authorize stays off until ticked and Cancel changes nothing. Authorizing: automated tests only. |

If any of this fails on your PC, that is exactly what I need to know.

</details>

## Tell me how it went

The quickest way, **no account needed**: the **[feedback form](https://forms.gle/orRMRurHcRCdbiBRA)**. Stars plus a few optional questions; it takes a minute.

The **Give feedback** button inside NEXUS opens that same form with your stars and text already filled in: you check it and press Submit. If you have a GitHub account, you can also open an entry in **[Issues](https://github.com/Haitianleo/nexus-beta/issues)** with:

1. Your graphics card and processor.
2. The game and its launcher.
3. A screenshot of **Smoothness and automation** with your results, if available.
4. What you expected and what happened.

### AMD or Intel card? Send me the diagnostics

1. Open **My PC** in 0.59.0 and check which readings are available for your graphics card.
2. In NEXUS go to **Settings → Help → Export diagnostics**. It saves a `.zip` with where NEXUS looked for your games' settings, basic PC details (Windows, processor, graphics card, memory) and how it got on with your card's driver. It has no user name, no PC name and no full paths, and NEXUS never sends it.
3. Attach the `.zip` to a new entry in **[Issues](https://github.com/Haitianleo/nexus-beta/issues)** and say which card you have. **GitHub Issues are public: attaching the `.zip` there publishes it.** The file names your games, so have a look inside first. No GitHub account? Tell me your card and what you saw in the [feedback form](https://forms.gle/orRMRurHcRCdbiBRA).

## Coming soon

With no version yet:

- **Upscaler selection in more games** (DLSS, FSR and XeSS).
- **AMD driver settings.**
- **Game Streaming and Remote access** (play and control your PC from your phone, also away from home), with the **phone app (iPhone and Android)**. In this beta they show as *Coming soon*: NEXUS works on this PC only, doesn't accept outside connections and creates no Windows Firewall rules.
- **Signed installer**, so Windows stops showing the "unknown publisher" warning.

No dates are promised: things are released when they have been tested.

## Support the project

NEXUS is free during the beta and is made by one person. If you find it useful, you can support it on **[Ko-fi](https://ko-fi.com/12thmonth)**.

Contributions go to two specific things:

- **The phone app on the App Store.** Publishing there requires a paid Apple developer account every year. It is the app to see your PC, launch AUTO AI and play your games from your phone, also away from home.
- **Signing the Windows installer**, so the "unknown publisher" warning goes away. The certificate is also paid.

Supporting does not unlock anything different and does not buy a date: the beta is the same for everyone.

## Licence

NEXUS is proprietary software. This beta is offered for testing only: see **[LICENSE.md](LICENSE.md)**. It ships with third-party components under their own licences: **[TERCEROS.md](TERCEROS.md)**.

<details>
<summary>Previous release notes</summary>

## What's new in 0.52.0

### Set a goal for your library
Enable Continuous optimization once and choose AUTO AI, MAX FPS, BALANCED or ULTRA QUALITY. The setting covers supported games you already own and games you add later. Individual game preferences take priority. The feature is off by default.

### What happens as you play
- NEXUS measures performance while you play. After you close the game, it can back up the settings file and prepare a change for the next session.
- When the data shows a clear bottleneck, NEXUS can test two or three compatible settings together. If the group fails to improve performance, it tries to undo the changes and test them individually.
- The library mode skips games with detected anti-cheat. It respects locked settings. Use Restore everything in a game's panel to undo managed changes and exclude that game.

### Finding settings
- NEXUS can read more game presets, nested configuration files, JSON with comments and simple YAML settings. New results distinguish files and sections that use the same setting name.
- Files that a game creates on first launch can be detected after that launch. A setting listed in a file may still be ignored by the game.

### Beta status
The new tuning logic was tested with simulated sessions and copies of game settings. FPS improvements have yet to be validated in real gameplay across different PCs.

## What's new in 0.42

0.42.0 is the first public version since 0.40.1. It brings together two versions that were built in a row: 0.41 (NEXUS learns about your PC and asks before risky changes) and 0.42 (AUTO AI keeps only what really helps on your PC).

**AUTO AI that knows your PC**
- Before touching a game, AUTO AI reads your graphics card, processor, memory, disk and temperatures.
- When you play with NEXUS open, it measures what limits each game and tells you in plain words: “Your graphics card is what sets the FPS”, “Your processor might be limiting performance. More measurements are needed to confirm it”, “Graphics memory is close to full”… High usage alone is not treated as a confirmed problem: NEXUS needs it to be steady, and for memory, to come with drops.
- Until it has measured about a minute of real gameplay, it says there isn't enough data instead of guessing.
- AUTO AI starts from the graphics settings the game already has. It doesn't raise or lower quality without a measured reason (low FPS, spare headroom) or because the textures don't fit in your graphics card's memory. If the game already runs well, its quality stays as it is. Safe settings outside the game (graphics driver and Windows) work as before.

**Only what really helps**
- When AUTO AI tests a change, it compares before and after: average FPS, the slowest 1 %, the worst frame, and how busy the graphics card, processor and memory are.
- The change stays only if it clearly helps. If the FPS go up but the drops get worse, if stutter appears, or if the picture loses more than your goal allows (MAX FPS allows the most, ULTRA QUALITY nothing), NEXUS undoes it and tells you why.
- AUTO AI no longer tests changes that would lower quality more than your goal allows.
- The settings guide warns you when a gain comes with worse drops, stutter or too much quality loss. In the guide, applying is still your decision.

**How each game runs on your PC**
- On each game's page, **How this game runs on your PC** shows what NEXUS has seen, what is worth changing (with what you would notice in the picture, and whether it was measured on your PC or is an estimate), and the measured before and after, only when the data is valid.
- **Your PC** in PC Control: your hardware, temperatures and what your graphics card supports (DLSS, FSR, XeSS and frame generation, depending on the card).

**Permissions and notices for changes beyond the menu**
- Changes outside the game's own menu (Engine.ini) come with a notice: they alter what you see, and some anti-cheat systems or game rules may treat visual changes as an advantage. NEXUS doesn't claim they are allowed or risk-free.
- You accept or reject each one, per game and per change. If the change or the information about it changes, NEXUS asks again. An anti-cheat alone is never treated as proof that something is forbidden.
- **Permissions for this game** lists what you accepted, lets you withdraw it, and shows what is waiting for your decision. Withdrawing doesn't undo what was applied: “Restore everything” does.
- One panel instead of up to three windows in a row. AUTO AI, Optimize and the settings guide ask in a single panel: what NEXUS will do, what it may change, the notice that applies and “I authorize NEXUS to make these changes in <game>”. Authorize stays off until you tick it, and Cancel changes nothing.
- Nothing is merged to save windows: the settings file and Engine.ini permissions are separate, unticked boxes; changes with a notice have their own box (if you leave it, everything else is applied without them); changes the developer forbids are shown and never offered. A permission belongs to that game only.

**Improve future optimizations**
- NEXUS can remember what it measured on your PC, per game, to do better next time. Results from another computer never count as yours.
- It stays on this PC: it is not part of the anonymous usage counter or of the diagnostic you can export.
- Turn it off or erase it (everything, or one game) in Smart Graphics AI. Off, AUTO AI keeps optimizing the same way; it just stops saving. Uninstalling NEXUS keeps your data folder (as with backups): erase it first if you want it gone.

**Game detection**
- NEXUS also looks for Battle.net games.
- Games that Steam says are still downloading or updating, or whose folder has no program, are shown as “Probable detection”.
- Fixed: NEXUS stopped seeing Steam games when another program changed where Windows says Steam is installed.

**Not yet tried on real hardware**
- Battle.net, AMD and Intel graphics cards and laptops have been tested with simulated data, not on real machines.
- The heat signal used to confirm a thermal limit only exists on NVIDIA cards.

## What's new in 0.40.1

Four small fixes on top of 0.40.

- **FPS target with a switch.** Next to the FPS target of each game there is now an On/Off button. Off: NEXUS doesn't limit that game's FPS and leaves the limit the game already has. With the slider on MAX FPS the target isn't used, and the field says so.
- **The target now limits the game.** The number you type is the FPS limit NEXUS writes when you optimize; with no number, it uses your display's refresh rate, as before. With V-Sync on, a game can't go above your display's Hz: if your number is higher, the limit stays at the display's Hz and NEXUS tells you. AUTO AI no longer keeps lowering quality to chase a target that V-Sync makes impossible.
- **V-Sync fix in AUTO AI.** When the graphics card was what limited a game, AUTO AI turned V-Sync off in the driver while leaving it on in the game. Now the driver leaves it to the game. MAX FPS, when you choose it, works as before.
- **New versions, within minutes.** NEXUS now looks for a new version every time you open it and every 30 minutes while it's open, instead of once a day.

## What's new in 0.40

These are the full notes of this version; the app shows a shorter version.

- **More launchers.** Besides Steam and Epic Games, NEXUS now finds your games from **Xbox** (Xbox app, PC Game Pass and Microsoft Store), **GOG**, **EA app**, **Ubisoft Connect**, **Amazon Games** and **Riot Games**, plus the non-Steam games you've added to Steam. Each card shows its launcher and you can filter the list. A game that's in two launchers appears only once.
- **Add a game by hand.** For anything no launcher knows about (Battle.net, emulators, standalone games): the “Add a game” button, pick its .exe and that's it.
- **Anti-cheat known from more sources.** Besides looking in the game's folder, NEXUS knows a game uses anti-cheat from its launcher (Riot games use Vanguard) and from the public Are We Anti-Cheat Yet? list, downloaded at most once a week (nothing is sent). In those games, as always, it only changes the graphics driver and Windows unless you give permission.
- **Nothing is undone on its own.** If NEXUS learns that a game uses anti-cheat after it had already changed something, it leaves it as it is, tells you, and changes nothing else in the game's files without your permission. “Restore everything” still puts it all back.
- **The settings guide also tests the graphics driver and Windows.** After the game's own settings it measures options that don't touch the game's files: on NVIDIA, threaded optimization and an unlimited shader cache; on Intel, low latency; in Windows, optimizations for windowed games and variable refresh rate. So the guide now works in games with anti-cheat too. And when optimizing, NEXUS turns on Windows' optimizations for windowed games.
- **One question, just once.** After your first measured game session, NEXUS asks whether this version works better, the same or worse for you than the last one. Only which button was clicked is counted (anonymously, and only if you have statistics turned on); if you want to say more, the usual feedback form opens and nothing leaves your PC until you send it. You can close it without answering and it won't come back.

**Graphics cards**

- **NVIDIA:** full support.
- **Intel:** temperature, fan and driver settings; new and not yet tested on real Intel cards.
- **AMD:** temperature, fan and power draw; driver settings arrive in a coming version.
- On Intel (Arc and recent integrated graphics) NEXUS changes the driver for each game only (low latency, sync and Endurance Gaming) and puts it back; it never touches Intel's general settings. On AMD the driver settings (Anti-Lag, Chill and others) are prepared but not part of this version; meanwhile NEXUS keeps optimizing game settings and Windows.

**Fixes**

- **Documents in OneDrive.** If Windows keeps your Documents folder in OneDrive (the usual case with its backup turned on), NEXUS now looks there for your games' settings. Before, it couldn't find them or recognize them as yours.
- **The game list loads faster**, and a launcher that fails no longer hides the games from the others.
- **Diagnostics recognize any graphics card** (NVIDIA, AMD or Intel), not just NVIDIA ones, and “Export diagnostics” now includes how NEXUS is getting on with your card's driver.
- NEXUS is better at picking each game's executable, using the one its launcher points to.

**Installer**

- The Beta installer no longer includes the components of the phone features (Sunshine and Tailscale), so it's smaller: 39.7 MB, down from 66.4 MB in 0.39.0. Game Streaming and Remote access still show as “Coming soon”. Updating removes the copies left by the previous version.

**Not tested yet**

- Only Steam and Epic Games have been tried with real games. For Xbox, NEXUS found a real Microsoft Store game on the test PC; launching and measuring a PC Game Pass game hasn't been tried. EA app and Ubisoft Connect are detected, but not tried with a game installed. GOG, Amazon Games, Riot and non-Steam games added to Steam: sample data only.
- “Add a game”, the launcher filter and the new NVIDIA driver and Windows options have only passed automated tests.
- The Intel card support and the AMD readings couldn't be tested on those cards: we don't have any. Before each driver change NEXUS saves how it was and checks it afterwards; if something goes wrong, “Restore everything” undoes it.
- Documents in OneDrive: the folder is found on the test PC; it still has to be tried with a game that keeps its settings there.

**On an AMD or Intel card? We need your help**

- Tell us how it goes with the “Give feedback” button. If something from the untested list fails, tell us too.
- If you can, send the diagnostics as well: “Connection & security” → “Help” → “Export diagnostics” saves a .zip without your user name, your PC's name or full paths. NEXUS never sends it: you attach it yourself to a new issue at github.com/Haitianleo/nexus-beta/issues.
- GitHub Issues are public: whoever attaches the .zip there is publishing it. The file names your games, so have a look inside first.

NEXUS isn't code-signed: Windows may show SmartScreen (“More info” → “Run anyway”) and the User Account Control prompt with “Unknown publisher”.

</details>

---

# Español

**NEXUS AI Ecosystem · Beta 0.59.0** · [English ↑](#nexus-ai-ecosystem--0590-beta) · Windows 11 de 64 bits

NEXUS es una aplicación gratuita para Windows que te ayuda a ajustar los gráficos de cada juego. Puedes comprobar cómo afectan los cambios a los FPS medios, los fotogramas más lentos y los tirones en tu PC.

**[Descargar NEXUS 0.59.0 para Windows](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe)** · [Novedades](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.59.0-beta) · [Guía de instalación](GUIA.md) · [SHA-256](#descargar)

El instalador se distribuye sin firma digital. Si instalaste la versión preliminar 0.59.0, ya tienes esta misma compilación.

![Inicio de NEXUS 0.59.0 con los FPS, el 1 % más lento y el uso del PC durante una partida registrada de Phantom Blade Zero](images/home-059.png)

## Novedades de la 0.59.0

- **Decide cuándo aplicar cambios.** En **Juegos**, pulsa **Configurar** junto a **Jugar**. Puedes elegir **Solo recomendar**, **Al cerrar** o **En tiempo real** para cada juego.
- **Compara la fluidez.** La ficha muestra los FPS medios, el 1 % de fotogramas más lentos y cuántos fotogramas por minuto superan los 50 ms. Si faltan mediciones comparables, el resultado queda pendiente.
- **Controla la calidad gráfica.** La optimización automática respeta el perfil elegido. Cuando el rendimiento deja margen de forma sostenida, NEXUS puede recuperar detalle poco a poco.

Los cambios en tiempo real dependen del juego, del equipo y del ajuste. Algunos se aplican al volver a iniciar el juego. Aún falta validar los cambios de sombras y texturas en plena partida en juegos comerciales.

## Cómo funciona

1. Entra en **Juegos → Configurar** y elige un perfil gráfico. Si quieres, fija un objetivo de FPS para ese juego.
2. Pulsa **Medir primero** para registrar una partida con tus ajustes actuales u **Optimizar ahora** cuando tengas una propuesta disponible.
3. Juega en una zona parecida en cada sesión. Pulsa **Ver mediciones** para comparar los resultados. NEXUS registra los tiempos de fotograma con [PresentMon](https://github.com/GameTechDev/PresentMon).
4. Pulsa **Restaurar ajustes** para deshacer los cambios gestionados por NEXUS.

![Ejemplo de perfiles gráficos, objetivo de FPS y controles de automatización en NEXUS 0.59.0](images/profile-059.png)

### Tu objetivo de FPS

Elige **Más FPS**, **Equilibrado**, **Mayor calidad** o **Automático**. Cuando hay datos comparables, NEXUS contrasta la media con la configuración original y la última aceptada. Solo admite una caída de hasta el 5 % si mejoran los bajones.

## Lanzadores

NEXUS busca juegos de Steam, Epic Games, Xbox (incluidos PC Game Pass y Microsoft Store), GOG, Ubisoft Connect, EA app, Amazon Games y Riot Games. La detección varía según el lanzador. Si falta algún juego, pulsa **Juegos → Añadir juego** y selecciona su ejecutable.

![Biblioteca de ejemplo de NEXUS 0.59.0 con los botones Jugar y Configurar](images/games-059.png)

Las capturas muestran la interfaz pública en inglés con una biblioteca de ejemplo y datos registrados. Consulta [qué se ha probado](#probado-y-sin-probar-todavía) para conocer el alcance de las pruebas.

## Tarjetas gráficas

NEXUS se ha probado en una NVIDIA GeForce RTX 3080. Las pruebas con Intel y AMD son más limitadas. Esta compilación no incluye ajustes del controlador de AMD. Las opciones del juego y de Windows dependen del título y de tu equipo.

**¿Tienes una gráfica AMD o Intel? Necesito tu ayuda.** No tengo ninguna para probar. En NEXUS ve a **Ajustes → Ayuda → Exportar diagnóstico** y mándame el `.zip`: cómo hacerlo está en [Cuéntame cómo te fue](#cuéntame-cómo-te-fue).

<details>
<summary>Guía de ajustes, opciones bloqueadas y archivos del juego</summary>

## Guía de ajustes

La propuso un usuario de Reddit: como las guías de «ajustes optimizados» de los canales de pruebas de hardware, pero medida en **tu** PC.

- Primero, una partida de referencia sin cambios. Después, **un ajuste por partida**: sombras, iluminación global, reflejos, efectos, posprocesado y distancia de dibujado, cada uno un nivel más bajo.
- Después de esos, la guía prueba también opciones del controlador de la gráfica y de Windows que no tocan los archivos del juego: en NVIDIA, la optimización multihilo y la caché de sombreadores sin límite; en Intel, la baja latencia; en Windows, las optimizaciones para juegos en ventana y la frecuencia de actualización variable. En un juego con antitrampas, salvo que hayas dado los permisos ampliados, solo prueba estas.
- De cada ajuste ves los FPS que gana o pierde, el 1 % más bajo y un veredicto: *mejora clara*, *baja los FPS*, *sin efecto medible* o *dudoso*. Si es dudoso, la misma prueba sigue una partida más.
- Cada ajuste vuelve a como estaba después de medirlo. Al final marcas los que te compensan y NEXUS aplica solo esos.
- Si el juego devuelve su archivo de ajustes a su valor (algunos lo hacen), la guía lo nota en la primera prueba y sigue por Engine.ini, que el juego lee al arrancar. Entonces escribe además las variables exactas con las que el propio juego define ese nivel, leídas de la configuración que el juego trae dentro de sus paquetes (solo si no están cifrados), así que los valores son los del juego, no inventados. En la tabla sale como «por Engine.ini · N variables del juego».
- **Olvidar lo aprendido:** para repetir la guía desde cero, este botón aparta lo que NEXUS comprobó de ese juego en tu PC. No cambia nada del juego ni deshace lo que aplicaste.

Sus límites, tal cual: hacen falta varias partidas; mide en partidas normales y no en una escena repetida, así que hay más ruido que en un banco de pruebas (juega en zonas parecidas); y no juzga la calidad de imagen, eso lo decides tú mirando el juego. Pasa las pruebas automáticas, pero su precisión en partidas reales está por ver.

![La guía de ajustes al empezar, en SILENT HILL: Townfall: seis ajustes por probar, empezando por una partida de referencia](images/guide.jpg)

*Interfaz anterior. En la versión actual encontrarás estas opciones en Configurar.*

## Dejar un ajuste como está

Lo pidieron en Reddit: «quiero el trazado de rayos encendido y que ajuste el resto». Cada juego tiene **Lo que NEXUS no toca en este juego**: un botón por tipo de ajuste (trazado de rayos, sombras, texturas…). AUTO AI, Optimizar y la guía de ajustes no los tocan. Si NEXUS ya había cambiado alguno, lo devuelve a como estaba, salvo que lo hayas cambiado tú después en el menú del juego.

Cuando AUTO AI cambia algo te lo recuerda ahí mismo: si algo se ve peor (por ejemplo, sombras más borrosas), márcalo en **Lo que NEXUS no toca** y vuelve a como estaba.

Pasa las pruebas automáticas, pero todavía no se ha probado con partidas reales.

## Los archivos del juego

- **Engine.ini no es solo de NEXUS.** Puedes editarlo tú, y algunos juegos (por ejemplo Mortal Shell II) guardan ahí sus propias opciones. Al deshacer un cambio, NEXUS quita solo sus propias líneas; si nadie más tocó el archivo, vuelve exactamente a como estaba.
- **Ajustes guardados en `.sav`.** Algunos juegos de Unreal guardan sus opciones gráficas en un archivo propio e ignoran su `.ini`. NEXUS también los escribe ahí, con copia, solo con el juego cerrado, y lo comprueba después de jugar. Lo cifrado o desconocido sale como *No reconocido* y no se toca. Nunca escribe las partidas guardadas.
- **Los archivos de mods son de solo lectura.** Lo que está en una carpeta de mod (Mods, ~mods, UE4SS, ReShade, BepInEx…) se lee, nunca se escribe.
- **25 tipos de ajustes.** En cualquier juego que los guarde en archivos legibles, NEXUS distingue 25 tipos de ajustes gráficos: trazado de rayos, sombras, texturas, generación de fotogramas, HDR, baja latencia, límite de FPS y más. Comprobado con los archivos de ajustes reales de tres juegos.
- **Documentos en OneDrive.** Si Windows tiene tu carpeta Documentos en OneDrive (lo normal con su copia de seguridad activada), NEXUS busca también ahí.

</details>

## Juegos con antitrampas

Una pregunta habitual es si el antitrampas de un juego detectará NEXUS.

- NEXUS no inyecta nada en los juegos, no lee ni escribe su memoria y nunca modifica ejecutables, paquetes de datos ni archivos del antitrampas. Los FPS salen de PresentMon, que lee el registro de eventos del propio Windows: sin ganchos y sin superposiciones.
- Cuando NEXUS sabe que un juego usa antitrampas (Easy Anti-Cheat, BattlEye, Riot Vanguard, NCGuard, nProtect GameGuard, XIGNCODE3, EA Anti-Cheat y otros), por defecto solo cambia el controlador de la gráfica y Windows para ese juego. Eso funciona fuera del juego, como el panel de control del propio controlador.
- Al pulsar AUTO AI en uno de esos juegos, un solo panel lo dice (lo que NEXUS sabe del antitrampas y lo que no ha podido comprobar) y ofrece **dos permisos separados**, los dos sin marcar:
  1. **El archivo de ajustes del juego**: el mismo que escribe el menú de gráficos del juego. Es como cambiar el menú tú mismo.
  2. **Engine.ini**: puede cambiar cosas que el menú no ofrece, como la niebla. En un juego online algunas reglas lo ven como trampa, así que su casilla dice «entiendo el riesgo» y enseña ese aviso al lado. La decisión es tuya.
- No sigue nada hasta que marcas «Autorizo a NEXUS a realizar estos cambios en <juego>». Cancelar no cambia nada, y un permiso vale solo para ese juego.
- **Quitar permisos**, en la ficha del juego, los retira y devuelve a como estaba lo que se cambió con ellos.
- Cómo lo sabe NEXUS: por los archivos del antitrampas en la carpeta del juego, por lo que dice su lanzador (los juegos de Riot usan Vanguard) y por la lista pública de [Are We Anti-Cheat Yet?](https://areweanticheatyet.com), que descarga como mucho una vez por semana (no envía nada). Aun así se le puede escapar alguno, y no puedo probar todos los antitrampas: en juegos online competitivos, deja los dos permisos sin marcar.
- **Nada se deshace solo.** Si NEXUS se entera de que un juego usa antitrampas cuando ya le había cambiado algo, lo conserva, te avisa y no cambia nada más en los archivos del juego sin tu permiso. **Restaurar ajustes** sigue devolviéndolo todo a como estaba.

<details>
<summary>Ejemplo de los permisos de una versión anterior</summary>

![La ventana de AUTO AI en un juego con Easy Anti-Cheat: solo controlador y Windows, y los dos permisos opcionales sin marcar](images/anticheat-dialog.jpg)

*Captura de la 0.39. Desde la 0.42 es un solo panel: qué hará NEXUS, qué puede cambiar, los mismos dos permisos sin marcar y una casilla «Autorizo…».*

</details>

**Los guardados de ajustes (`.sav`) cuentan como archivo de ajustes del juego:** en un juego con antitrampas, NEXUS solo los escribe con el permiso ampliado de ese juego, y nunca las partidas.

**Los permisos ampliados son responsabilidad tuya.** NEXUS no se hace responsable de sanciones ni baneos si los activas. Al quitarlos, vuelve a como estaba lo que se cambió con ellos.

## Qué no hace

- No modifica ejecutables ni paquetes de datos de los juegos.
- No toca, desactiva ni evita sistemas antitrampas.
- No descifra archivos protegidos. Si un juego cifra sus ajustes, NEXUS lo dice y usa otros caminos.
- No inventa números.

## Actualizar desde la app

Con los avisos activados, NEXUS comprueba si hay novedades en GitHub al abrir la ventana y cada 30 minutos mientras está abierta. Al pulsar **Actualizar ahora**, descarga el instalador y verifica su SHA-256. Windows pide permiso de administrador. NEXUS se cierra, se actualiza y vuelve a abrirse. Se conservan tus perfiles y copias de seguridad.

En la 0.59.0, si hay un juego abierto cuando llegue una próxima versión, también podrás elegir **Al cerrar el juego**. Puedes gestionar los avisos en **Ajustes → Privacidad**.

## Privacidad

Las estadísticas de instalación y uso son opcionales. En una instalación nueva, la casilla del asistente viene desmarcada. Las actualizaciones conservan tu elección. Puedes cambiarla en **Ajustes → Privacidad → Contar uso de forma anónima**.

Con tu permiso, NEXUS envía una confirmación de instalación y comunica actividad cada cinco minutos mientras está abierto. El servicio usa un identificador aleatorio de instalación, la versión y la edición. Cuenta las búsquedas de actualizaciones, los clics de apoyo y de estrella y las respuestas opcionales a la encuesta. Al desactivar las estadísticas, NEXUS elimina el identificador local y deja de enviar datos de uso.

Las mediciones de rendimiento y hardware se quedan en tu PC. NEXUS consulta GitHub para las actualizaciones y la información de compatibilidad. También puede descargar portadas. Al exportar un diagnóstico se crea un archivo local. Revísalo antes de compartirlo, especialmente si vas a publicarlo en GitHub.

## Requisitos

Windows 11 de 64 bits con una gráfica NVIDIA, AMD o Intel. Los ajustes del controlador y las lecturas de sensores dependen del equipo. Consulta [Tarjetas gráficas](#tarjetas-gráficas).

## Descargar

**[NEXUS-Setup-0.59.0.exe](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe)** · 47,6 MB · [Beta 0.59.0 en GitHub](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.59.0-beta) · [Archivo SHA-256](https://github.com/Haitianleo/nexus-beta/releases/download/v0.59.0-beta/NEXUS-Setup-0.59.0.exe.sha256)

El instalador se distribuye sin firma digital. Windows puede mostrar un aviso de editor desconocido. Compara la huella del archivo con este SHA-256 antes de ejecutarlo.

`93ebc44dc0cf914aa01be518370fc04ee2d89196de7c3bea0a34b406dab43174`

[Instalación, actualización y restauración de ajustes](GUIA.md)

## Resultados medidos

El motor de la 0.59.0 se probó con simulaciones y tiempos de fotograma registrados en una escena de prueba de Unreal Engine. Aún falta demostrar una mejora de FPS en juegos comerciales.

<details>
<summary>Mediciones y pruebas de versiones anteriores</summary>

| Juego | Resultado |
|---|---|
| Phantom Blade Zero | Trazado de rayos apagado desde fuera del juego: de 67 a 81 FPS de media (RTX 3080, 4K), medido y confirmado por el propio juego. Después AUTO AI probó un nivel de sombras más bajo, midió que no mejoraba y lo quitó sola. |

Es el resultado de un solo equipo y de una versión anterior. En el tuyo puede ser distinto: para eso es la beta.

![Phantom Blade Zero después de AUTO AI: optimizado, verificado, y una prueba que no ayudó quitada sola](images/optimization.jpg)

*Captura de una versión anterior, que enseñaba el nombre interno del ajuste; la beta enseña ahora nombres sencillos.*

## Probado y sin probar todavía

Qué se ha probado de verdad en el PC de pruebas (RTX 3080, Windows 11) y qué solo ha pasado pruebas automáticas con datos de ejemplo:

| Parte | Cómo está |
|---|---|
| Steam y Epic Games | Probados con juegos reales. |
| Xbox, PC Game Pass y Microsoft Store | NEXUS encontró un juego real de Microsoft Store en el PC de pruebas. Abrir y medir un juego de PC Game Pass todavía no se ha probado. |
| EA app y Ubisoft Connect | NEXUS detecta el lanzador en el PC de pruebas; sin probar con un juego instalado. |
| GOG, Amazon Games, Riot Games y juegos que no son de Steam añadidos a Steam | Solo datos de ejemplo: sin probar con el lanzador real. |
| Añadir un juego y el filtro por lanzador | Solo pruebas automáticas: sin probar todavía en la ventana real. |
| NVIDIA | Probada en una RTX 3080. Las dos opciones del controlador nuevas en la 0.40 (optimización multihilo y caché de sombreadores) y las opciones nuevas de Windows: solo pruebas automáticas. |
| Intel: ajustes del controlador, temperatura y ventilador | Sin probar en una gráfica Intel de verdad. |
| AMD: temperatura, ventilador y consumo | Sin probar en una Radeon de verdad. |
| Documentos en OneDrive | La carpeta se encuentra en el PC de pruebas; sin probar todavía con un juego que guarde ahí sus ajustes. |
| Lectura de tu PC y qué limita a cada juego (0.42) | Probado en el PC de pruebas (RTX 3080, Ryzen 7 7700X). Gráficas AMD e Intel y portátiles: solo datos simulados. La señal de calor que confirma un límite térmico solo existe en NVIDIA. |
| Battle.net | Solo datos de ejemplo. |
| El panel único de permisos (0.42) | Probado en la ventana real: sale, «Autorizar» no se activa hasta marcar la casilla y Cancelar no cambia nada. Autorizar: solo pruebas automáticas. |

Si algo de esto falla en tu PC, es justo lo que necesito saber.

</details>

## Cuéntame cómo te fue

Lo más rápido, **sin cuenta**: el **[formulario de opinión](https://forms.gle/orRMRurHcRCdbiBRA)**. Estrellas y unas preguntas opcionales; es un minuto.

El botón **Dar mi opinión** dentro de NEXUS abre ese mismo formulario con tus estrellas y tu texto ya escritos: lo revisas y pulsas Enviar. Si tienes cuenta de GitHub, también puedes abrir un aviso en **[Issues](https://github.com/Haitianleo/nexus-beta/issues)** con:

1. Tu tarjeta gráfica y procesador.
2. El juego y su lanzador.
3. Si tienes resultados, una captura de **Fluidez y automatización**.
4. Qué esperabas y qué pasó.

### ¿Gráfica AMD o Intel? Mándame el diagnóstico

1. Abre **Mi PC** en la 0.59.0 y comprueba qué valores se muestran para tu gráfica.
2. En NEXUS ve a **Ajustes → Ayuda → Exportar diagnóstico**. Guarda un `.zip` con dónde buscó NEXUS los ajustes de tus juegos, los datos básicos del PC (Windows, procesador, tarjeta gráfica, memoria) y cómo le fue con el controlador de tu tarjeta. No lleva tu nombre de usuario, ni el del PC, ni rutas completas, y NEXUS nunca lo envía.
3. Adjunta el `.zip` a un aviso nuevo en **[Issues](https://github.com/Haitianleo/nexus-beta/issues)** y di qué tarjeta tienes. **Los Issues de GitHub son públicos: al adjuntar ahí el `.zip` lo estás publicando.** El archivo nombra tus juegos, así que míralo antes. ¿Sin cuenta de GitHub? Cuéntame tu tarjeta y lo que viste en el [formulario de opinión](https://forms.gle/orRMRurHcRCdbiBRA).

## Próximamente

Sin versión todavía:

- **Cambiar el escalador en más juegos** (DLSS, FSR y XeSS).
- **Ajustes del controlador de AMD.**
- **Game Streaming y Acceso remoto** (jugar y manejar tu PC desde el teléfono, también fuera de casa), con la **app para el teléfono (iPhone y Android)**. En esta beta salen como *Próximamente*: NEXUS funciona solo en este PC, no acepta conexiones de fuera y no crea reglas en el firewall de Windows.
- **Instalador firmado**, para que Windows no muestre el aviso de «editor desconocido».

No hay fechas prometidas: se publicará cuando esté probado.

## Apoyar el proyecto

NEXUS es gratis durante la beta y lo hace una sola persona. Si te resulta útil, puedes apoyarlo en **[Ko-fi](https://ko-fi.com/12thmonth)**.

Las aportaciones van a dos cosas concretas:

- **La app del teléfono en la App Store.** Publicar ahí exige una cuenta de desarrollador de Apple, que es de pago cada año. Es la app para ver tu PC, lanzar AUTO AI y jugar a tus juegos desde el móvil, también fuera de casa.
- **Firmar el instalador de Windows**, para que deje de salir el aviso de «editor desconocido». El certificado también es de pago.

Apoyar no da acceso a nada distinto ni compra una fecha: la beta es la misma para todos.

## Licencia

NEXUS es software propietario. Esta beta se ofrece solo para probarla: consulta **[LICENSE.md](LICENSE.md)**. Incluye componentes de terceros con sus propias licencias: **[TERCEROS.md](TERCEROS.md)**.

<details>
<summary>Notas de versiones anteriores</summary>

## Novedades de la 0.52.0

### Elige un objetivo para tu biblioteca
Activa Optimización continua una vez y elige AUTO AI, MAX FPS, BALANCED o ULTRA QUALITY. Se aplica a los juegos compatibles actuales y futuros. Las preferencias individuales tienen prioridad. La función viene desactivada por defecto.

### Qué ocurre mientras juegas
- NEXUS mide el rendimiento durante la partida. Cuando cierras el juego, puede guardar una copia del archivo de ajustes y preparar un cambio para la siguiente sesión.
- Si las mediciones señalan una limitación clara, NEXUS puede probar dos o tres ajustes compatibles juntos. Si el grupo no mejora el rendimiento, intenta deshacer los cambios y probarlos por separado.
- El modo de biblioteca excluye juegos con antitrampas detectados y respeta los ajustes bloqueados. Usa Restaurar todo en la ficha de un juego para deshacer los cambios gestionados y excluir ese título.

### Detección de ajustes
- NEXUS reconoce más perfiles de calidad, configuraciones anidadas, JSON con comentarios y archivos YAML sencillos. Los resultados nuevos distinguen archivos y secciones que usan el mismo nombre de ajuste.
- Si el juego crea su archivo al abrirlo por primera vez, NEXUS puede detectarlo después de ese inicio. El juego puede ignorar una opción aunque aparezca en el archivo.

### Estado de la Beta
Probamos la nueva optimización con sesiones simuladas y copias de configuraciones. Falta validar las mejoras de FPS en partidas reales en distintos equipos.

## Novedades de la 0.42

La 0.42.0 es la primera versión pública desde la 0.40.1. Junta dos versiones hechas seguidas: la 0.41 (NEXUS conoce tu PC y pregunta antes de los cambios con riesgo) y la 0.42 (AUTO AI se queda solo con lo que de verdad ayuda en tu PC).

**AUTO AI que conoce tu PC**
- Antes de tocar un juego, AUTO AI lee tu tarjeta gráfica, procesador, memoria, disco y temperaturas.
- Cuando juegas con NEXUS abierto, mide qué limita a cada juego y te lo dice con palabras sencillas: «Tu tarjeta gráfica es la que marca los FPS», «Tu procesador podría estar limitando el rendimiento. Se necesitan más mediciones para confirmarlo», «La memoria gráfica está cerca de su capacidad»… Un uso alto por sí solo no cuenta como problema confirmado: hace falta que sea constante y, en la memoria, que vaya con bajones.
- Hasta que mide alrededor de un minuto de juego real, dice que no hay datos suficientes en vez de adivinar.
- AUTO AI parte de los ajustes gráficos que el juego ya tiene. No sube ni baja la calidad sin un motivo medido (FPS bajos, margen de sobra) o porque las texturas no caben en la memoria de tu gráfica. Si el juego ya va bien, su calidad se queda como está. Los ajustes seguros fuera del juego (controlador de la gráfica y Windows) funcionan como antes.

**Solo lo que ayuda de verdad**
- Cuando AUTO AI prueba un cambio, compara antes y después: FPS de media, el 1 % más lento, el peor fotograma y cuánto trabajan la gráfica, el procesador y la memoria.
- El cambio se queda solo si ayuda claramente. Si suben los FPS pero empeoran los bajones, si aparecen tirones o si la imagen pierde más de lo que permite tu objetivo (MAX FPS es el que más permite; ULTRA QUALITY, nada), NEXUS lo deshace y te dice por qué.
- AUTO AI ya no prueba cambios que bajarían la calidad más de lo que permite tu objetivo.
- La guía de ajustes te avisa cuando una mejora trae bajones, tirones o demasiada pérdida de calidad. En la guía, aplicar sigue siendo decisión tuya.

**Cómo va cada juego en tu PC**
- En la página de cada juego, **Cómo va este juego en tu PC** enseña lo que NEXUS ha visto, lo que conviene cambiar (con lo que se notaría en la imagen, y si está medido en tu PC o es una estimación) y el antes y después medido, solo cuando los datos valen.
- **Tu PC** en PC Control: tu hardware, las temperaturas y lo que admite tu gráfica (DLSS, FSR, XeSS y generación de fotogramas, según la tarjeta).

**Permisos y avisos para los cambios fuera del menú**
- Los cambios fuera del menú del propio juego (Engine.ini) llevan un aviso: alteran lo que se ve, y algunos antitrampas o reglas de juego pueden considerar los cambios visuales una ventaja. NEXUS no afirma que estén permitidos ni que no tengan riesgo.
- Aceptas o rechazas cada uno, por juego y por cambio. Si el cambio o lo que se sabe de él cambia, NEXUS vuelve a preguntar. Que un juego tenga antitrampas no se toma nunca, por sí solo, como prueba de que algo esté prohibido.
- **Permisos de este juego** enseña lo que aceptaste, te deja retirarlo y dice lo que espera tu decisión. Retirar no deshace lo aplicado: eso lo hace «Restaurar todo».
- Un panel en vez de hasta tres ventanas seguidas. AUTO AI, Optimizar y la guía de ajustes piden permiso en un solo panel: qué hará NEXUS, qué puede cambiar, el aviso que corresponda y «Autorizo a NEXUS a realizar estos cambios en <juego>». «Autorizar» no se activa hasta que la marcas, y Cancelar no cambia nada.
- No se junta nada para ahorrar ventanas: los permisos del archivo de ajustes y de Engine.ini son casillas aparte y desmarcadas; los cambios con aviso tienen su propia casilla (si no la marcas, se aplica todo lo demás sin ellos); lo que el desarrollador prohíbe se muestra y no se ofrece nunca. Un permiso vale solo para ese juego.

**Mejorar futuras optimizaciones**
- NEXUS puede recordar lo que ha medido en tu PC, juego por juego, para acertar más la próxima vez. Los resultados de otro equipo nunca cuentan como tuyos.
- Se queda en este PC: no va en el contador anónimo de uso ni en el diagnóstico que puedes exportar.
- Apágalo o bórralo (todo o de un juego) en Smart Graphics AI. Apagado, AUTO AI sigue optimizando igual; solo deja de guardar. Al desinstalar NEXUS se conserva tu carpeta de datos (como las copias de seguridad): bórralo antes si quieres que desaparezca.

**Detección de juegos**
- NEXUS busca también juegos de Battle.net.
- Los juegos que Steam tiene descargándose o actualizándose, o cuya carpeta no tiene ningún programa, salen como «Detección probable».
- Arreglado: NEXUS dejaba de ver los juegos de Steam cuando otro programa cambiaba dónde dice Windows que está Steam.

**Todavía sin probar en equipos reales**
- Battle.net, las gráficas AMD e Intel y los portátiles se han probado con datos simulados, no en equipos reales.
- La señal de calor que confirma un límite térmico solo la dan las tarjetas NVIDIA.

## Novedades de la 0.40.1

Cuatro arreglos pequeños sobre la 0.40.

- **Objetivo de FPS con interruptor.** Al lado del objetivo de FPS de cada juego hay ahora un botón Encendido/Apagado. Apagado: NEXUS no limita los FPS de ese juego y deja el límite que el juego ya tenga. Con el deslizador en MAX FPS el objetivo no se usa, y el campo lo dice.
- **El objetivo ahora limita el juego.** El número que escribes es el límite de FPS que NEXUS pone al optimizar; sin número, usa los Hz de tu pantalla, como antes. Con V-Sync activado un juego no pasa de los Hz de tu pantalla: si tu número es mayor, el límite se queda en los Hz de la pantalla y NEXUS te lo avisa. AUTO AI ya no sigue bajando la calidad para perseguir un objetivo que con V-Sync no se puede alcanzar.
- **Arreglo del V-Sync en AUTO AI.** Cuando la tarjeta gráfica era lo que limitaba un juego, AUTO AI apagaba V-Sync en el controlador y a la vez lo dejaba activado en el juego. Ahora el controlador lo deja en manos del juego. MAX FPS, cuando lo eliges tú, funciona como antes.
- **Versiones nuevas, en minutos.** NEXUS busca ahora una versión nueva cada vez que lo abres y cada 30 minutos mientras está abierto, en vez de una vez al día.

## Novedades de la 0.40

Estas son las notas completas de esta versión; la app enseña una versión más corta.

- **Más lanzadores.** Además de Steam y Epic Games, NEXUS encuentra ahora tus juegos de **Xbox** (app de Xbox, PC Game Pass y Microsoft Store), **GOG**, **EA app**, **Ubisoft Connect**, **Amazon Games** y **Riot Games**, y los juegos que no son de Steam que hayas añadido a Steam. Cada tarjeta dice de qué lanzador es y puedes filtrar la lista. Si un juego está en dos lanzadores, sale una sola vez.
- **Añadir un juego a mano.** Para lo que ningún lanzador conoce (Battle.net, emuladores, juegos sueltos): botón «Añadir un juego», eliges su .exe y listo.
- **Antitrampas conocidos por más vías.** Además de mirar la carpeta del juego, NEXUS sabe que un juego lleva antitrampas por su lanzador (los de Riot usan Vanguard) y por la lista pública de Are We Anti-Cheat Yet?, que descarga como mucho una vez por semana (no envía nada). En esos juegos, como siempre, solo cambia el controlador de la gráfica y Windows salvo que tú des permiso.
- **Nada se deshace solo.** Si NEXUS se entera de que un juego usa antitrampas cuando ya le había cambiado algo, lo deja como está, te avisa y no cambia nada más en sus archivos sin tu permiso. «Restaurar todo» sigue devolviéndolo todo a como estaba.
- **La guía de ajustes prueba también el controlador de la gráfica y Windows.** Después de los ajustes del juego mide opciones que no tocan sus archivos: en NVIDIA, la optimización multihilo y la caché de sombreadores sin límite; en Intel, la baja latencia; en Windows, las optimizaciones para juegos en ventana y la frecuencia de actualización variable. Así la guía sirve también en juegos con antitrampas. Y al optimizar, NEXUS activa las optimizaciones de Windows para juegos en ventana.
- **Una pregunta, una sola vez.** Después de tu primera partida medida, NEXUS te pregunta si esta versión te funciona mejor, igual o peor que la anterior. Solo se cuenta qué botón se pulsó (de forma anónima, y solo si tienes encendidas las estadísticas); si quieres contar más, se abre el formulario de opinión de siempre y nada sale de tu PC hasta que lo envías. Puedes cerrarla sin responder y no vuelve a salir.

**Tarjetas gráficas**

- **NVIDIA:** soporte completo.
- **Intel:** temperatura, ventilador y ajustes del controlador, nuevo y sin probar todavía en gráficas Intel reales.
- **AMD:** temperatura, ventilador y consumo; los ajustes del controlador llegan en una próxima versión.
- En Intel (Arc y gráficas integradas recientes) NEXUS cambia el controlador solo para cada juego (baja latencia, sincronización y Endurance Gaming) y lo devuelve a como estaba; nunca toca los ajustes generales de Intel. En AMD los ajustes del controlador (Anti-Lag, Chill y otros) están preparados, pero no van en esta versión; mientras tanto NEXUS sigue optimizando los ajustes del juego y Windows.

**Arreglos**

- **Documentos en OneDrive.** Si Windows tiene tu carpeta Documentos en OneDrive (lo normal con su copia de seguridad activada), NEXUS ya busca ahí los ajustes de tus juegos. Antes no los encontraba ni los reconocía como tuyos.
- **La lista de juegos carga más rápido** y un lanzador que falle ya no esconde los juegos de los demás.
- **El diagnóstico reconoce cualquier tarjeta gráfica** (NVIDIA, AMD o Intel), no solo las NVIDIA, y «Exportar diagnóstico» incluye ahora cómo le va a NEXUS con el controlador de tu gráfica.
- NEXUS acierta mejor con el ejecutable de cada juego, usando el que indica su lanzador.

**Instalador**

- El instalador de la Beta ya no incluye los componentes de las funciones del teléfono (Sunshine y Tailscale), así que pesa menos: 39,7 MB frente a los 66,4 MB de la 0.39.0. Game Streaming y Acceso remoto siguen como «Próximamente». Al actualizar se quitan las copias que dejó la versión anterior.

**Sin probar todavía**

- Solo Steam y Epic Games están probados con juegos reales. De Xbox, NEXUS encontró un juego real de Microsoft Store en el PC de pruebas; abrir y medir un juego de PC Game Pass está sin probar. EA app y Ubisoft Connect se detectan, pero sin probar con un juego instalado. GOG, Amazon Games, Riot y los juegos añadidos a Steam, solo con datos de ejemplo.
- «Añadir un juego», el filtro por lanzador y lo nuevo del controlador NVIDIA y de Windows solo han pasado pruebas automáticas.
- Lo de las tarjetas Intel y los datos de las AMD no se ha podido probar en esas tarjetas: no tenemos ninguna. Antes de cada cambio en el controlador NEXUS guarda cómo estaba y después lo comprueba; si algo no va, «Restaurar todo» lo deshace.
- Documentos en OneDrive: la carpeta se encuentra en el PC de pruebas; falta probarlo con un juego que guarde ahí sus ajustes.

**¿Tienes una gráfica AMD o Intel? Necesitamos tu ayuda**

- Cuéntanos cómo te va con el botón «Dar mi opinión». Si falla algo de lo que está sin probar, también.
- Si puedes, manda además el diagnóstico: «Conexión y seguridad» → «Ayuda» → «Exportar diagnóstico» guarda un .zip sin tu nombre de usuario, sin el nombre del PC y sin rutas completas. NEXUS nunca lo envía: lo adjuntas tú a un aviso nuevo en github.com/Haitianleo/nexus-beta/issues.
- Los Issues de GitHub son públicos: quien adjunta ahí el .zip lo está publicando. El archivo nombra tus juegos, así que míralo antes.

NEXUS no está firmado: Windows puede mostrar SmartScreen («Más información» → «Ejecutar de todas formas») y el aviso de Control de cuentas con «Editor desconocido».

</details>
