# Nocturne FB4 Bridge: User Guide

v1.0.0 · Nocturne Designs

The bridge lets grandMA2 or MA3 play Pangolin FB4 lasers in Capture without BEYOND. It listens to the console's Art-Net or sACN and runs a copy of the FB4's 39-channel profile for each laser. The frames go to Capture as CITP/CAEX laser feeds.

```
grandMA2 / MA3  --Art-Net / sACN-->  Nocturne FB4 Bridge  --CITP/CAEX laser feeds-->  Capture
                                     (one emulated FB4 per laser)
```

The bridge only feeds Capture, so real lasers still need BEYOND or real FB4s. The FB4 Beam Content Pack is encrypted, so the bridge redraws its cues in code. To show the real cues, load ILDA files (see [Content](#7-content)).

---

## Contents
0. [Get the bridge](#0-get-the-bridge)
1. [Quick start](#1-quick-start)
2. [grandMA2 setup](#2-grandma2-setup)
3. [Bridge patch](#3-bridge-patch)
4. [Capture setup](#4-capture-setup)
5. [Playing a laser from MA](#5-playing-a-laser-from-ma)
6. [Setup mode (projection limits)](#6-setup-mode-projection-limits)
7. [Content](#7-content)
8. [The window](#8-the-window)
9. [Settings](#9-settings)
10. [Files and data folder](#10-files-and-data-folder)
11. [Troubleshooting](#11-troubleshooting)
12. [Nocturne Hub](#12-nocturne-hub)
13. [Run from source / build the exe](#13-run-from-source--build-the-exe)
14. [Channel reference](#14-channel-reference)

---

## 0. Get the bridge

The bridge runs on your own Windows PC next to grandMA2 and Capture. You build the exe once, which takes about a minute.

You need:
- Windows 10 or 11
- grandMA2 onPC, with Pangolin's grandMA2 FB4 fixture profiles from **pangolin.com/pages/dmx-profiles**
- Capture. The licence sets how many lasers you can show: Solo 1, Duet 2, Quartet 4. Without a licence, Capture runs with every feature for 90 minutes but can't save.

Steps:
1. **Install Python 3** from **python.org → Downloads**. Keep the installer's default options, which also install the `py` launcher that the build script uses.
2. **Download the bridge.** On **https://github.com/nocturnelightingdesigns/Nocturne-FB4-Bridge**, click the green **Code** button → **Download ZIP**, then unzip it anywhere, for example your Desktop.
3. **Build the exe.** Open the unzipped folder → `app_source` → double-click **`build_exe.bat`**. If Windows shows "Windows protected your PC", click **More info → Run anyway**. Wait for **Done**.
4. **`Nocturne FB4 Bridge.exe`** is now in the unzipped top folder, next to `README.md`. Double-click it to start.

If the build fails, send **`app_source\build_log.txt`** from the unzipped folder.

To update, download the ZIP again and repeat steps 2–4. Your patch, settings and setup values are kept in `%APPDATA%\Nocturne FB4 Bridge`, so they carry over.

---

## 1. Quick start

1. In MA, open **Setup → Network → Network Protocols → Art-Net tab**. Light **Art-Net Output Active** and **Network DMX if Alone**. Right-click the **Mode** cell and pick **OutputBroadcast**.
2. In MA, patch each laser as **FB4 Setup** (13 ch) at address A and **FB4 Player** (26 ch) at A + 13.
3. Double-click **`Nocturne FB4 Bridge.exe`**. If you don't have it yet, see [0. Get the bridge](#0-get-the-bridge).
4. Click **Patch… → Generate**, enter the laser count and start universe, then click **Replace list → Save and apply**.
5. Open your Capture project. The bridge connects by itself, and the status bar reads **Capture: connected**.
6. In Capture, select a laser fixture. Under **Selected Items → Media**, pick **Nocturne FB4 Bridge – FB4 Laser N**.
7. In MA, set the Setup fixture's Fixture Mode to **Enabled** (DMX 251). On the Player fixture, set **Page 1, Cue 1, Dimmer 100 %, Zoom / Size X / Size Y at full, Position at centre, Speed 100**.
8. Check the tile. It should show **PLAY** with the shape, and Capture should draw the beam.

If something doesn't work, go to [Troubleshooting](#11-troubleshooting).

---

## 2. grandMA2 setup

### 2.1 Art-Net output

**Setup → Network → Network Protocols → Art-Net tab**

| Item | Set to |
|---|---|
| Art-Net Output Active | lit |
| Network DMX if Alone | lit (required for onPC on its own) |
| Mode of the universe line | **OutputBroadcast**. Right-click the Mode cell to change it. |
| Universes | include every MA universe that has lasers on it |

- Don't use **OutputAuto** or **Unicast**. With Capture on the same PC, Capture's socket on port 6454 takes the packets and the bridge gets nothing.
- Some show files load with Mode back on **OutputAuto**. Check it after every show load.
- sACN works as well. The bridge listens to both by default. See [Settings → Network](#network-tab).

### 2.2 Fixture types

Import Pangolin's grandMA2 fixture definitions from **pangolin.com/pages/dmx-profiles**. The FB4 39-channel profile is two MA fixtures per laser:

| MA fixture | Channels | Address |
|---|---|---|
| FB4 Setup | 13 (ch 1–13) | A |
| FB4 Player | 26 (ch 14–39) | A + 13 |

### 2.3 Addresses

One laser takes 39 channels, so **13 lasers fit in one universe** (13 × 39 = 507). A laser can't cross into the next universe.

| Laser in universe | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Setup address | 1 | 40 | 79 | 118 | 157 | 196 | 235 | 274 | 313 | 352 | 391 | 430 | 469 |
| Player address | 14 | 53 | 92 | 131 | 170 | 209 | 248 | 287 | 326 | 365 | 404 | 443 | 482 |

### 2.4 Numbering convention ("Nocturne 50 Laser Stage")

| What | IDs |
|---|---|
| FB4 Setup fixtures (MA FixID / ChaID) | 101–150 |
| FB4 Player fixtures (MA FixID / ChaID) | 201–250 |
| Capture laser fixtures (Channel) | 201–250, matching the Players |
| Patch | lasers 1–13 on MA universe 1, 14–26 on 2, 27–39 on 3, 40–50 on 4 |

Keep new lasers on this scheme. Selection Bridge matches lasers by these numbers (Capture channel 201 selects MA Player 201).

---

## 3. Bridge patch

Click **Patch…**. Each row is one emulated FB4.

| Column | Meaning |
|---|---|
| Feed | Capture feed number. Laser 1 is feed 1. |
| Name | the feed name Capture shows. Names must be unique. |
| MA patch | MA universe.address of the **Setup** fixture |
| Art-Net uni | what the bridge listens on: MA universe − offset |
| Now | live mode for that laser (PLAY, SETUP, NO DATA…) |

**Generate (right panel)**
- **Number of lasers**, **Start MA universe**, **Start address**, **Lasers per universe** (max 13), **Name** prefix.
- **Replace list** builds a new list. **Add to list** continues after the last laser.

**Buttons**
- **Auto-detect from DMX** scans every universe it hears for channel 1 = 240 or 251, and offers to replace the list with what it finds. Before you run it, set every FB4 Setup in MA to Laser Mode **Setup** or **Enabled**.
- **Edit…** (or double-click) changes a laser's name, MA universe or address.
- **Remove**, **Move up**, **Move down**.
- **Save and apply** checks for overlaps and bad addresses, saves, then reconnects to Capture so Capture gets the new feed list.

Capture links feeds by number. Moving lasers in the list moves them between Capture fixtures, so keep the order the same as your Capture fixtures.

---

## 4. Capture setup

1. Open Capture with a project loaded. The bridge finds it on its own over CITP multicast, and the status bar reads **Capture: connected <ip:port> | N feeds live**.
2. Go to **Universes tab → Project console link** and set it to **Nocturne FB4 Bridge**.
3. Drag a laser fixture from the **Library** into the scene, one per laser.
4. Select it and set **Selected Items → Media** to **Nocturne FB4 Bridge – <laser name>**.
5. **Don't DMX-patch the Capture laser.** It only takes the Media feed.
6. Set the laser's Channel to its MA Player ID (201–250).

Notes
- Capture remembers feeds by source name plus feed number. If you change **Settings → Capture → Name shown in Capture**, pick Media again on every laser.
- Capture only asks for feeds that are in use. Until a fixture uses a feed, its tile shows **feed N (idle)**.
- Frame rate is whatever Capture asks for (usually 25 fps), capped by **Max frames per second** in [Settings](#performance-tab).

---

## 5. Playing a laser from MA

### 5.1 Fixture Mode (Setup fixture, channel 1)

| DMX | Mode |
|---|---|
| 251 (Enabled) | **Playback**: Player channels 14–39 are live |
| 240 held 2 s (Setup) | **Setup mode**: see [section 6](#6-setup-mode-projection-limits) |
| anything else | Blackout |

### 5.2 Getting a beam

On the **Player** fixture:

| Attribute | Value |
|---|---|
| Page / Cue | e.g. Page 1, Cue 1 |
| Dimmer | 100 % |
| Zoom, Size X, Size Y | **full** (DMX 255 / top of range) |
| Position X / Y | centre |
| Speed | 100 |

These three channels catch most people out:
- **Zoom, Size X and Size Y run from −100 % to +100 %.** Top = +100 %, **middle = 0 (nothing drawn)**, bottom = −100 % (mirrored). Final size = Size × Zoom.
- **Speed is BPM.** 100 = the cue's normal speed, and 0 freezes it.
- **Rotation:** 0 means no spin. Centre holds the current angle. Below centre spins one way and above spins the other, up to 60 RPM at the ends.

All channels are listed in the [channel reference](#14-channel-reference).

---

## 6. Setup mode (projection limits)

This works like setting projection limits on a real FB4.

1. Hold the Setup fixture's Fixture Mode at **240 for 2 seconds**. The tile goes **SETUP…**, then **SETUP**.
2. Pick a **Test frame** (ch 3):

   | Test frame | Shows |
   |---|---|
   | 1, 5, 9… | white border + centre cross |
   | 2, 6, 10… | circle + green **up arrow** (checks orientation) |
   | 3, 7, 11… | blue grid |
   | 4, 8, 12… | yellow box with an X |
   | 0 | nothing |

3. Set **Master**, **Size X/Y**, **Position X/Y** and **Rotation Z** (ch 2, 4–13).
4. Set Fixture Mode back to **251**.

- Setup values save per laser on their own (`setup_state.json`) and survive restarts.
- They apply on top of everything the Player does, in playback too. **Setup Master** scales brightness for that laser.
- Setup Size works like Player Size: **middle = 0**. A laser that draws a flat line or nothing in playback usually has a setup size near the middle.

---

## 7. Content

### 7.1 Built-in cues

The bridge redraws the FB4 Beam Content Pack 1.0 layout in code:

| Page | Name | Cues | Content |
|---|---|---|---|
| 1 | Simples | 1–240 | 20 shapes × 12 colour blocks, smooth |
| 2 | Simples Textured | 1–240 | same, textured |
| 3 | Simples Lined Points | 1–240 | same, lined points |
| 4 | Simples Points | 1–240 | same, points |
| 5 | Sheets | 1–100 | 10 colour rows × 10 steps (approximation) |
| 6 | Waves | 1–100 | approximation |
| 7 | Cones | 1–100 | approximation |
| 8 | Spokes | 1–100 | approximation |
| 9 | Points | 1–100 | approximation |
| 10 | Mixed | 1–100 | approximation |

Pages 1–4 colour blocks, 20 cues each, in order: White, Red, Orange, Yellow, Teal, Cyan, Light Blue, Dark Blue, Purple, Magenta, Pink, Negative Space White.
The 20 shapes in each block: Circle, Line, Triangle, Square, Sine 1, Sine 4, Square wave, Zigzag, Dots row, Dots cross, Bars, Open square, Plus, X, Star, Crosshair, Round X, Sharp X, Flower, Spirograph.

`cue_preview.png` in the repo shows how the cues look. Page 0, cue 0 and anything past the ranges above draw nothing.

### 7.2 ILDA files (real cues)

Click **Content…**:
1. Click **Browse…** and pick the folder of `.ild` files, then click **Scan**.
2. Tick **Use ILDA where a file exists**.
3. Set **Animation rate at speed 100** (frames/s), then click **Apply**.
4. Check any cue with **Preview page / cue**.

File names map to page and cue. The first rule that matches wins:
- page and cue in the name: `P001C023.ild`, `p1_c23.ild`, `Page 1 Cue 23.ild`, `1-23.ild`, `01_023.ild`
- inside a page folder (`Page 5`, `P005`, `05 Waves`, `5`): the cue is the first number in the file name

Supported formats: ILDA 0, 1, 2 (palette), 4 and 5. Any cue without a file falls back to the built-in drawing. The scan summary lists mapped files, unmapped files and read errors.

---

## 8. The window

**Toolbar:** **Patch…**, **Content…**, **Settings…**, **Data folder** (opens the data folder), **Pause output** (sends blank frames to Capture until you click **Resume output**), **About**.

**Status bar (right side)**
- `Capture: connected <ip:port> | N feeds live`. Any other text (searching, retrying) means the bridge isn't linked to Capture yet.
- `DMX: <sources> | MA universes x-y | N pkt/s`. **DMX: nothing received** in red means no console data is arriving.
- `N lasers | fps | loop ms`

**Laser tiles:** name, MA patch, a mode badge, the feed number, a live preview, page/cue/cue name and a dimmer bar. Click a tile to show it in the detail panel.

| Badge | Meaning |
|---|---|
| PLAY (green) | playback, ch 1 = 251 |
| SETUP (orange) | setup mode |
| SETUP… (yellow) | ch 1 = 240, under 2 s so far |
| BLACKOUT (grey) | data arriving, ch 1 is neither 240 nor 251 |
| NO DATA (red) | the laser's universe has never been heard |
| TIMEOUT (orange) | the universe was heard, but nothing for over 3 s |

**Detail panel:** MA patch, Art-Net universe, channel range, feed number, a one-line summary, a large preview, and all 39 channels with their DMX value and meaning.

**Log** (bottom): connections, mode changes and saved setup values. Every 30 s it adds a status line showing which universes are heard and what each laser is doing.

Only one copy runs at a time. Opening the exe again brings the running window to the front.

---

## 9. Settings

### Network tab
- **Listen for:** Art-Net and sACN (default), Art-Net only, or sACN only.
- **Network adapter:** **All adapters** (default) or one local IP.
- **Universe offset:** Art-Net universe = MA universe − offset. MA2/MA3 send MA universe 1 as Art-Net 0, so **keep 1**. sACN always matches by number.

### Capture tab
- **Find Capture automatically** (recommended), or **Connect to this address** with the IP and **CITP TCP port** from Capture's CITP settings.
- **Name shown in Capture:** if you change it, pick Media again on every laser in Capture.

### Performance tab
- **Max frames per second to Capture** (default 30. Capture usually asks for 25.)
- **Max points per frame** (default 700. More points means smoother curves but more CPU.)
- **Window preview rate** (default 8 fps. Lower it if the PC is busy.)

### Windows tab
- **Start with Windows**, **Start minimized**

Clicking **Save** restarts the engine with the new settings.

---

## 10. Files and data folder

Click **Data folder** to open it. It's at **`%APPDATA%\Nocturne FB4 Bridge`**.

| File | Holds |
|---|---|
| `settings.json` | the Settings dialog values |
| `patch.json` | the laser list |
| `setup_state.json` | saved setup-mode values per laser |
| `logs\bridge_log.txt` | the log (rotates at 2 MB, keeps 3 old copies) |

- **Portable mode:** put an empty file named `portable` next to the exe, and the data then lives next to the exe.
- **First start:** if there's no patch yet, the bridge imports `laser_config.json` and `laser_setup_state.json` from next to the exe, or from `Desktop\FB4_Beam_Content_Pack_1.0\Nocturne FB4 Bridge\`. If neither exists it makes 10 lasers starting at 1.001.

---

## 11. Troubleshooting

| Symptom | Fix |
|---|---|
| **DMX: nothing received** | 1. **Disconnect any VPN** (Proton VPN: tray icon → Disconnect; also turn off **Settings → Connection → Kill Switch**). A full-tunnel VPN swallows broadcast Art-Net. 2. In MA, set **Network Protocols → Art-Net → Mode** to **OutputBroadcast** (a show load can reset it to OutputAuto). 3. Check that **Art-Net Output Active** and **Network DMX if Alone** are lit. 4. Set **Settings → Network → Network adapter** to **All adapters**. Then restart the bridge. |
| DMX is heard but a laser shows **NO DATA** | The laser's MA universe isn't among the universes being received. Compare the patch with the status bar's **MA universes** and the log line `Hearing universe X (MA universe Y)`. Keep **Universe offset = 1**. |
| **TIMEOUT** | MA stopped sending that universe for over 3 s. |
| **BLACKOUT** | The Setup fixture's Fixture Mode isn't 251. Set it to **Enabled**. |
| **PLAY** but the preview is empty | Check that Dimmer > 0, that **Zoom / Size X / Size Y aren't at the middle**, that the cue exists ([7.1](#71-built-in-cues)), and that Visible start/end aren't cutting the frame. Also look at the laser's setup values: Master > 0, and setup size not at the middle. |
| Tile draws, but Capture shows nothing | 1. The Capture fixture's **Media** isn't set to this feed (the tile reads **feed N (idle)**). 2. **Pause output** is on. 3. The status bar doesn't read **Capture: connected**. 4. **Universes → Project console link** isn't set to the bridge. |
| Capture stays at **searching** | Open Capture with a project loaded. Disconnect any VPN. Try **Settings → Capture → Connect to this address** with Capture's IP and CITP TCP port. |
| Lasers lost their Media in Capture | The source name changed, or the patch order changed. Pick **Media** again on each laser. |
| Wrong laser in Capture | Feed order ≠ Capture fixture order. Fix it with **Patch… → Move up/down**. |
| Laser points the wrong way | Use setup mode with **test frame 2** (the up arrow), then adjust **Rotation Z** or flip the size sign. |
| Double-clicking the exe opens nothing new | It's already running, and that click brought the existing window to the front. |

### Sending a problem report
Send these:
1. **`bridge_log.txt`** from **Data folder → logs**
2. A screenshot (Win+Shift+S) of the bridge window with the status bar and the affected laser selected, so the detail panel shows its 39 channels
3. A screenshot of MA's **Setup → Network → Network Protocols → Art-Net tab**
4. What Capture shows for that laser (beam, nothing, or wrong shape)

---

## 12. Nocturne Hub

The bridge also runs as the **FB4 Lasers** page inside **Nocturne Hub**, which shares one Capture link with Selection Bridge (Capture click → MA select).

- The hub and the standalone exe share `%APPDATA%\Nocturne FB4 Bridge`, so the patch, content and setup values carry over.
- Run only one of them. **Close `Nocturne FB4 Bridge.exe` before starting the hub.**
- In Capture, set **Universes → Project console link** to the hub. It shows up as **Nocturne FB4 Bridge**, so your lasers keep their Media.

---

## 13. Run from source / build the exe

Requirements: Windows and Python 3 (`py` launcher). The app uses only the standard library (tkinter).

**Run from source**
```
cd app_source
py run_app.py
```

**Build `Nocturne FB4 Bridge.exe`**
- Double-click `app_source\build_exe.bat`. It installs/updates PyInstaller, builds a single-file windowed exe, and copies it to the repo root (the folder above `app_source`). The log is `app_source\build_log.txt`.

**Command-line options**
| Option | Effect |
|---|---|
| `--minimized` | start minimized |
| `--console` | no window; log to the console (Ctrl+C to stop) |

**Repo layout**
- `app_source/nocturne_fb4/`: `app.py` (window), `engine.py` (DMX in, FB4 emulation, CITP/CAEX out), `fb4_content.py` (built-in cues), `ilda.py` (ILDA reader)
- `nocturne_fb4_capture.py` + `fb4_content.py` (root): the original script version, replaced by the app
- `laser_config.json` / `laser_setup_state.json`: the 50-laser patch and setup values the app imports on first start

---

## 14. Channel reference

FB4 39-channel profile, as the bridge reads it. 16-bit channels are coarse/fine. "±" means 0 = −100 %, 32768 = 0, 65535 = +100 %.

**Setup fixture (ch 1–13).** Ch 2–13 are read only in setup mode.

| Ch | Function | Values |
|---|---|---|
| 1 | Fixture mode | 251 playback · 240 held 2 s setup · else blackout |
| 2 | Setup master | 0–255, scales brightness in every mode |
| 3 | Test frame | 0 off, 1–4 repeating (see [6](#6-setup-mode-projection-limits)) |
| 4–5 | Setup size X | ± |
| 6–7 | Setup size Y | ± |
| 8–9 | Setup position X | ±, centre = 32768 |
| 10–11 | Setup position Y | ±, centre = 32768 |
| 12–13 | Setup rotation Z | 0–65535 = 0–360° |

**Player fixture (ch 14–39).** Read only in playback mode.

| Ch | Function | Values |
|---|---|---|
| 14 | Page | 1–10 built-in, more with ILDA |
| 15 | Cue | pages 1–4: 1–240 · pages 5–10: 1–100 |
| 16 | Speed | BPM, 100 = normal, 0 = frozen |
| 17 | Dimmer | 0–255 |
| 18–19 | Zoom | ±, multiplies Size X/Y |
| 20–21 | Size X | ± (middle = nothing drawn) |
| 22–23 | Size Y | ± (middle = nothing drawn) |
| 24–25 | Angle Z | 0–65535 = 0–360° |
| 26–27 | Rotation Z | 0 no spin · 32768 hold · below/above = spin either way, up to 60 RPM |
| 28–29 | Position X | ±, centre = 32768 |
| 30–31 | Position Y | ±, centre = 32768 |
| 32 | Scan rate | read and shown in the detail panel; doesn't change the drawing |
| 33–35 | Red / Green / Blue | 0–255 tint colour |
| 36 | Alpha | 0 = cue's own colours · 255 = fully the RGB tint |
| 37 | Visible start | first visible point, 0–255 across the frame |
| 38 | Visible end | last visible point. 0 or 255 = all visible |
| 39 | Strobe | 0 off · 1–255 = 1–20 Hz |
