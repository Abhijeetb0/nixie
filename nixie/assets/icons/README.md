# App icons (optional)

The desktop app window icon (`nixie app`, pywebview) is a **nice-to-have**:
Nixie runs perfectly without these files — `cli.py` checks for the icon and
falls back to the default window decoration when it is absent.

Because the icons are binary files (.png / .ico / .icns) they are not
committed. `install.sh` generates them automatically when missing (via
`make_icons.py` below), or manually:

```bash
python nixie/assets/icons/make_icons.py
```

That draws the neon-N icon with Pillow and writes `nixie-icon-512.png`,
`nixie-icon.png` and `nixie-icon.ico` — only files that are missing, so a
hand-drawn icon you placed yourself is never overwritten.

(.icns for macOS needs an extra step, e.g.
`png2icns nixie-icon.icns nixie-icon-512.png` from libicns.)

Windows uses `nixie-icon.ico`; macOS uses `nixie-icon.icns`; everything else
uses `nixie-icon.png`.
