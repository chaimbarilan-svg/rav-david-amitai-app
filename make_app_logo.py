import base64
from pathlib import Path
from PIL import Image, ImageDraw

base = Path(r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive")
app_dir = base / "portable_transfer_app"
src = base / "assets" / "portraits" / "folder_01.jpg"

img = Image.open(src).convert("RGBA")
w, h = img.size
# Tight square crop centered slightly toward top so face & kippah fill the icon nicely
side = min(w, h)
left = (w - side) // 2
top = max(0, int((h - side) * 0.25))
sq = img.crop((left, top, left + side, top + side)).resize((256, 256), Image.Resampling.LANCZOS)

# Circular mask with sleek royal navy & gold border
out = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
mask = Image.new("L", (256, 256), 0)
md = ImageDraw.Draw(mask)
md.ellipse((10, 10, 245, 245), fill=255)
out.paste(sq, (0, 0), mask)

draw = ImageDraw.Draw(out)
# Outer navy ring + inner gold ring for crisp visibility on both light & dark Windows taskbars
draw.ellipse((4, 4, 251, 251), outline=(20, 51, 92, 255), width=7)
draw.ellipse((10, 10, 245, 245), outline=(212, 162, 56, 255), width=6)

png_path = app_dir / "rav_app_logo.png"
ico_path = app_dir / "app_icon.ico"
out.save(png_path, format="PNG")
out.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("Created crisp circular Rav logo:", png_path, "|", ico_path)
