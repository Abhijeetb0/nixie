"""Screen tools — capture and UNDERSTAND the user's screen.

The screenshot can be overlaid with a labeled grid (A1..H6) so the vision
model can answer questions like "what is at the top-right?" with cell
references ("the button is in cell D2, top-right corner of it").
"""
from __future__ import annotations

import base64
import io

from . import tool

GRID_COLS = 8
GRID_ROWS = 6


def _capture(monitor: int = 1):
    import mss
    from PIL import Image

    with mss.mss() as sct:
        idx = int(monitor) if 0 < int(monitor) < len(sct.monitors) else 1
        raw = sct.grab(sct.monitors[idx])
        return Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")


def _with_grid(img):
    from PIL import ImageDraw, ImageFont

    img = img.copy()
    draw = ImageDraw.Draw(img, "RGBA")
    w, h = img.size
    try:
        font = ImageFont.truetype(
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", max(16, w // 90)
        )
    except Exception:
        font = ImageFont.load_default()

    for c in range(1, GRID_COLS):
        x = int(w * c / GRID_COLS)
        draw.line([(x, 0), (x, h)], fill=(255, 255, 255, 70), width=2)
    for r in range(1, GRID_ROWS):
        y = int(h * r / GRID_ROWS)
        draw.line([(0, y), (w, y)], fill=(255, 255, 255, 70), width=2)

    cell_w, cell_h = w / GRID_COLS, h / GRID_ROWS
    for ci in range(GRID_COLS):
        for ri in range(GRID_ROWS):
            label = f"{chr(65 + ci)}{ri + 1}"
            x, y = int(ci * cell_w) + 8, int(ri * cell_h) + 6
            draw.text((x + 1, y + 1), label, fill=(0, 0, 0, 220), font=font)
            draw.text((x, y), label, fill=(255, 230, 60, 255), font=font)
    return img


def _to_b64(img, max_width: int = 1400, quality: int = 72) -> str:
    import base64
    from PIL import Image

    if img.width > max_width:
        ratio = max_width / img.width
        img = img.resize((max_width, int(img.height * ratio)), Image.LANCZOS)
    buf = io.BytesIO()
    img.convert("RGB").save(buf, "JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


def _vision_ctx(ctx):
    binding = ctx.settings.get("vision_binding") or {}
    provider = ctx.providers.get(binding.get("provider", ""))
    if not provider or not provider.has_key:
        return None, None, {
            "ok": False,
            "error": "No vision provider configured. Add a vision-capable model in Settings → Providers.",
        }
    return provider, binding.get("model"), None


@tool(
    "screen_capture",
    "Capture a screenshot of the user's screen. Optionally overlay a labeled grid (A1..H6) so positions can be referenced.",
    {
        "type": "object",
        "properties": {
            "grid": {"type": "boolean", "description": "Overlay grid coordinates (default true)"},
        },
    },
)
def screen_capture(ctx, grid: bool = True):
    try:
        img = _capture(ctx.settings.get("screen_monitor", 1))
    except Exception as e:
        return {"ok": False, "error": f"Screen capture failed: {e}"}
    if grid:
        img = _with_grid(img)
    return {
        "ok": True,
        "image_b64": _to_b64(img),
        "size": [img.width, img.height],
        "grid": "columns A-H left to right, rows 1-6 top to bottom",
    }


@tool(
    "screen_ask",
    "Look at the user's screen and answer a question about what is visible — e.g. 'what is at the top right?', 'which window is focused?', 'where is the search bar?'.",
    {
        "type": "object",
        "properties": {
            "question": {"type": "string", "description": "Question about what's on screen"},
        },
        "required": ["question"],
    },
)
async def screen_ask(ctx, question: str):
    provider, model, err = _vision_ctx(ctx)
    if err:
        return err
    try:
        img = _capture(ctx.settings.get("screen_monitor", 1))
    except Exception as e:
        return {"ok": False, "error": f"Screen capture failed: {e}"}
    b64 = _to_b64(_with_grid(img))
    prompt = (
        "This is a screenshot of the user's screen with a coordinate grid overlay: "
        "columns A-H (left to right), rows 1-6 (top to bottom). "
        f"Answer the user's question precisely. Reference grid cells (like C4) and positions "
        f"(top-left, center, bottom-right...) when describing where things are.\n\n"
        f"Question: {question}"
    )
    try:
        answer = await provider.vision(prompt, [b64], model=model)
    except Exception as e:
        return {"ok": False, "error": f"Vision call failed: {e}"}
    return {"ok": True, "answer": answer}
