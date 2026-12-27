# App icons (optional)

The desktop app window icon (`nixie app`, pywebview) is a **nice-to-have**:
Nixie runs perfectly without these files — `cli.py` checks for the icon and
falls back to the default window decoration when it is absent.

Because the icons are binary files (.png / .ico / .icns) they are generated
locally and intentionally not committed. If you want the branded window icon:

1. Install Pillow: `pip install Pillow`
2. Draw or download a 512x512 PNG and save it here as `nixie-icon-512.png`
3. Derive the other sizes:

```python
from PIL import Image
img = Image.open("nixie-icon-512.png").convert("RGBA")
img.resize((256, 256), Image.LANCZOS).save("nixie-icon.png")
img.resize((256, 256), Image.LANCZOS).save("nixie-icon.ico", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
# .icns (macOS) — e.g. `png2icns nixie-icon.icns nixie-icon-512.png` (libicns)
```

Windows uses `nixie-icon.ico`; macOS uses `nixie-icon.icns`; everything else
uses `nixie-icon.png`.
