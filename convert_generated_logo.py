from pathlib import Path
from PIL import Image, ImageDraw

src = Path(r"C:\Users\User\.gemini\antigravity\brain\740ee0a3-f1b9-45dd-814b-2b70d0a9a12d\torah_audio_app_icon_1797112779505.jpg")
app_dir = Path(r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive\portable_transfer_app")

img = Image.open(src).convert("RGBA")
w, h = img.size
px = img.load()

# Find tight bounding box of the navy squircle (non-white pixels)
min_x, min_y, max_x, max_y = w, h, 0, 0
for y in range(h):
    for x in range(w):
        r, g, b, _ = px[x, y]
        if r < 235 or g < 235 or b < 235:
            if x < min_x: min_x = x
            if y < min_y: min_y = y
            if x > max_x: max_x = x
            if y > max_y: max_y = y

cropped = img.crop((min_x, min_y, max_x + 1, max_y + 1))
sq = cropped.resize((256, 256), Image.Resampling.LANCZOS)

# Apply smooth anti-aliased rounded-square alpha mask (Windows 11 squircle corner radius ~56px at 256px)
mask_hi = Image.new("L", (1024, 1024), 0)
md = ImageDraw.Draw(mask_hi)
md.rounded_rectangle((8, 8, 1015, 1015), radius=220, fill=255)
mask = mask_hi.resize((256, 256), Image.Resampling.LANCZOS)

out = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
out.paste(sq, (0, 0), mask)

png_path = app_dir / "rav_app_logo.png"
ico_path = app_dir / "app_icon.ico"
out.save(png_path, format="PNG")
out.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("Saved crisp transparent-corner logo:", png_path, "|", ico_path)
