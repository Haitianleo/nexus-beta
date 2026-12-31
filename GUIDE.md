# NEXUS 0.60.0 beta for Windows

**English** · [Español](GUIA.md) · [Release notes](https://github.com/Haitianleo/nexus-beta/releases/tag/v0.60.0-beta)

## 1. Install or update

If an update is available, select **Update now**. In 0.60.0, you can also choose **When the game closes** while playing. Your profiles and backups are kept.

1. For a manual installation, download [NEXUS-Setup-0.60.0.exe](https://github.com/Haitianleo/nexus-beta/releases/download/v0.60.0-beta/NEXUS-Setup-0.60.0.exe) (47.6 MB) and the [SHA-256 checksum](https://github.com/Haitianleo/nexus-beta/releases/download/v0.60.0-beta/NEXUS-Setup-0.60.0.exe.sha256) from the same release.
2. The installer is unsigned. Windows may show an unknown publisher warning. To check the download, open PowerShell in your download folder and run `Get-FileHash .\NEXUS-Setup-0.60.0.exe -Algorithm SHA256`. If the result differs from the checksum, stop.
3. Run the installer. Windows requests administrator approval to install or update the local sensor service.
4. On a new installation, sharing installation and usage statistics is optional and off by default. You can change it under **Settings → Privacy**. Updates keep your previous choice.

After updating, open **What’s new**. If you are playing, the prompt waits. Reopen it from the sidebar. In **Community**, find the shared chat, game profiles and transparency information.

Community chat and the release poll are optional and independent of usage statistics. Other participants can see chat messages for up to seven days. The poll uses a separate random identifier. Votes expire after 90 days. Choose **Not now** to dismiss the poll without sending a vote. Avoid posting personal information or diagnostic archives. [Privacy details](source/0.60.0/PRIVACY.md).

## 2. Language

NEXUS supports English and Spanish. The first launch uses your Windows language when available. Use the language selector to switch.

## 3. First use

1. Open **Games**. If a game is missing, select **Add game** and choose its executable.
2. Select **Configure** next to **Play**. Choose **More FPS**, **Balanced**, **Higher quality** or **Automatic**. You can set an FPS target for the game.
3. Under **Smoothness and automation**, select **Measure first** for a reference session or **Optimize now** if a suggested change is available.
4. Play a similar route or scene for each comparison. Open **View measurements** to check the results.

| Mode | What happens |
|---|---|
| Recommendations only | NEXUS suggests changes when you exit. You choose what to apply. |
| On exit | NEXUS can test a compatible setting after you close the game. |
| Live | NEXUS can make verified, reversible adjustments during play. Other supported changes may wait until you exit. |

Live support depends on the game and hardware. Some settings take effect on the next launch. Live changes to shadows and textures still need validation in commercial games.

![Graphics profile, FPS target and automation options in the 0.59.0 beta](images/profile-059.png)

## 4. Settings guide

It measures what each setting costs on your PC, one at a time, and lets you choose.

1. On the game's page, find **Settings guide** and press **Start the guide**.
2. Play a normal session and close the game. That is the reference.
3. NEXUS lowers one setting one level. Play another session and close the game: NEXUS measures it, puts the setting back and moves on to the next one. Each result appears in the guide's table.
4. After the game's own settings it also tries a few graphics driver and Windows options (for example, Windows' optimizations for windowed games). They don't touch the game's files, so the guide can test them in games with anti-cheat too.
5. When it finishes, tick the settings that are worth it to you and press **Apply selected**. **Restore settings** undoes it.

Tips: play in similar areas in every session, and don't change graphics in the game's menu while the guide runs. AUTO AI waits until the guide is finished. **Stop guide** ends it at any moment; whatever was on trial goes back the way it was.

## 5. Undo

On the game's page, **Restore settings** puts the game's settings, the graphics driver and Windows back the way they were, and stops AUTO AI for that game.

## 6. Games with anti-cheat

In games where NEXUS knows there is an anti-cheat (Easy Anti-Cheat, BattlEye, Riot Vanguard, NCGuard and others), it **only** changes the graphics driver and Windows and does not touch the game's files.

When you review a proposal for one of these games, check the permissions panel for **Extend permissions (optional, at your own risk)** with two boxes, both unticked:

1. **The game's settings file**: the same file the game's own graphics menu writes.
2. **Engine.ini**: it can change things the menu doesn't allow, like fog. In an online game that may be seen as cheating. If you tick it, NEXUS shows a warning and asks again (**I understand the risk**).

**In this beta, leave both unticked in online games.** If you turn them on, the risk to your account is yours alone. **Remove permissions**, on the game's page, takes them back and puts back what was changed with them.

If NEXUS learns that a game uses anti-cheat after it had already changed something, it undoes nothing on its own: it tells you and changes nothing else in the game's files without your permission.

## 7. Graphics cards

- **NVIDIA** has been tested on an RTX 3080.
- **Intel:** temperature, fan and driver settings; new and not yet tested on real Intel cards.
- **AMD:** temperature, fan and power draw; driver settings arrive in a coming version.

With any card NEXUS can change supported game settings and Windows' graphics options for that game, and it measures your FPS the same way.

**AMD or Intel?** If a reading is missing, report the graphics card model, game and symptom. Keep your diagnostic archive private.

## 8. What to expect

Compare average FPS, 1% lows and the number of frames over 50 ms per minute. A higher average can still come with more stuttering. If NEXUS lacks comparable frame timings, the comparison stays pending. Keep the same game settings between measurements except for the option under test.

## 9. Uninstall

Open **Windows Settings → Apps → Installed apps → NEXUS → Uninstall**. Leave **Put my games back the way they were** selected if you want NEXUS to restore managed settings before removal.

## 10. If something goes wrong

| What happens | What to try |
|---|---|
| A game does not show up | Select **Games → Add game** and choose the executable. If it is still missing, report the game title and launcher in [Issues](https://github.com/Haitianleo/nexus-beta/issues). |
| AUTO AI says it cannot change anything | That game stores its settings in a way NEXUS cannot write. It tells you what to change in the game's own menu. |
| The notification does not arrive | Check whether Windows has "Do not disturb" on (the bell next to the clock), and that this kind of notification is on in **Settings → Windows notifications**. |
| The game runs worse | **Restore settings** and tell me in the [feedback form](https://forms.gle/orRMRurHcRCdbiBRA) (no account needed) or in Issues. |
| Something looks wrong with an AMD or Intel card | Use **Restore settings**. Describe the problem without attaching diagnostic files. |
