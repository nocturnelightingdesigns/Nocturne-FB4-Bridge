# Nocturne FB4 Bridge

grandMA2 → Art-Net/sACN → emulated Pangolin FB4 (39-channel profile) → Capture laser feeds over CITP/CAEX. Lasers show in Capture straight from MA, no BEYOND in the chain.

v1.0.0

**[User guide](docs/USER_GUIDE.md)**: setup in MA and Capture, patching, content, the window, settings, troubleshooting, and the full channel reference.

## Layout
- `app_source/`: the Windows app (window, engine, ILDA import, built-in FB4 content)
  - `run_app.py`: run from source: `py run_app.py`
  - `build_exe.bat`: builds `Nocturne FB4 Bridge.exe` (one file, no Python needed) and copies it to the repo root
- `nocturne_fb4_capture.py` + `fb4_content.py`: the original script-era bridge (stage 2)
- `laser_config.json` / `laser_setup_state.json`: 50-laser patch + saved setup values; the app imports these on first start if they sit next to the exe
- `cue_preview.png`: built-in cue preview sheet

## Patch convention ("Nocturne 50 Laser Stage")
Setup fixtures FixID/ChaID 101-150, player fixtures 201-250. Capture lasers numbered as the player fixtures (201-250). In Capture give the laser fixture only the media feed; do not DMX-patch it.

## Settings
`%APPDATA%\Nocturne FB4 Bridge`. Put an empty file named `portable` next to the exe to keep them beside the exe instead.
