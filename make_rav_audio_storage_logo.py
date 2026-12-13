r"""
make_rav_audio_storage_logo.py

Creates a crisp, official 1024x1024 -> 256x256 transparent-corner Windows 11 squircle app logo
combining:
  1. Real verified portrait of Rav David Amitai (folder_01.jpg) in a burnished-gold medallion
  2. Clean golden acoustic sound-wave arcs (audio element)
  3. Sleek burnished-gold USB/SD storage badge with transfer arrow (storage element)
Saves rav_app_logo.png and multi-resolution app_icon.ico (256..16).
"""
import math
from pathlib import Path
from PIL import Image, ImageDraw

base = Path(r"C:\Users\User\.gemini\antigravity\scratch\rav-david-amitai-archive")
app_dir = base / "portable_transfer_app"
src = base / "assets" / "portraits" / "folder_01.jpg"

S = 1024  # 4x supersampling for razor-sharp anti-aliasing!
canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# 1. Royal navy gradient squircle background
bg = Image.new("RGBA", (S, S), (0, 0, 0, 0))
bg_draw = ImageDraw.Draw(bg)
for y in range(S):
    t = y / S
    r = int(14 + 16 * (1 - t))
    g = int(38 + 34 * (1 - t))
    b = int(76 + 50 * (1 - t))
    bg_draw.line([(0, y), (S, y)], fill=(r, g, b, 255))

sq_mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(sq_mask).rounded_rectangle((16, 16, S - 17, S - 17), radius=220, fill=255)
canvas.paste(bg, (0, 0), sq_mask)

draw = ImageDraw.Draw(canvas)
# Subtle inner gold border on squircle
draw.rounded_rectangle((28, 28, S - 29, S - 29), radius=208, outline=(218, 170, 62, 220), width=14)

# 2. Golden acoustic sound-wave arcs (upper-left & upper-right behind/around portrait)
GOLD_BRIGHT = (244, 200, 88, 255)
GOLD_MID = (212, 162, 56, 255)
NAVY_DARK = (12, 31, 60, 255)

# Three crisp golden audio wave arcs radiating to top-right
cx_w, cy_w = 500, 470
for rad, w_arc, alpha in [(395, 22, 235), (455, 18, 180)]:
    bbox = (cx_w - rad, cy_w - rad, cx_w + rad, cy_w + rad)
    draw.arc(bbox, start=305, end=355, fill=(244, 200, 88, alpha), width=w_arc)
    draw.arc(bbox, start=185, end=235, fill=(244, 200, 88, alpha), width=w_arc)

# 3. Real portrait of Rav David Amitai in large central-upper circular medallion
portrait = Image.open(src).convert("RGBA")
pw, ph = portrait.size
side = int(min(pw, ph) * 0.90)
left = (pw - side) // 2
top = max(0, int((ph - side) * 0.22))
p_crop = portrait.crop((left, top, left + side, top + side))

med_d = 680
med_x = (S - med_d) // 2 - 20
med_y = 115
p_res = p_crop.resize((med_d, med_d), Image.Resampling.LANCZOS)

med_mask = Image.new("L", (med_d, med_d), 0)
ImageDraw.Draw(med_mask).ellipse((0, 0, med_d - 1, med_d - 1), fill=255)
canvas.paste(p_res, (med_x, med_y), med_mask)

# Crisp double gold ring around Rav's medallion
draw.ellipse((med_x - 10, med_y - 10, med_x + med_d + 10, med_y + med_d + 10), outline=NAVY_DARK, width=22)
draw.ellipse((med_x - 4, med_y - 4, med_x + med_d + 4, med_y + med_d + 4), outline=GOLD_BRIGHT, width=18)

# 4. Sleek Audio+Storage Badge at bottom-right (microSD / USB storage card + golden equalizer bars!)
bx, by = 600, 590
bw, bh = 345, 345
# Dark navy circular badge backing with gold ring so it pops cleanly over the portrait
draw.ellipse((bx, by, bx + bw, by + bh), fill=(13, 35, 68, 255), outline=GOLD_BRIGHT, width=16)

# Draw stylized microSD / USB storage card inside the badge (left side of badge)
# Card silhouette with notched top-right corner
card_pts = [
    (bx + 76, by + 84),
    (bx + 186, by + 84),
    (bx + 226, by + 124),
    (bx + 226, by + 266),
    (bx + 76, by + 266),
]
draw.polygon(card_pts, fill=GOLD_BRIGHT, outline=(255, 232, 160, 255))
# Contact pins on storage card (navy cutouts)
for px_off in [98, 124, 150, 176]:
    draw.rounded_rectangle((bx + px_off, by + 104, bx + px_off + 16, by + 150), radius=4, fill=NAVY_DARK)
# Audio equalizer waveform bars embossed inside the lower half of the storage card!
bars = [(100, 42), (124, 72), (148, 54), (172, 82), (196, 46)]
base_y = by + 246
for x_off, h_bar in bars:
    draw.rounded_rectangle((bx + x_off, base_y - h_bar, bx + x_off + 14, base_y), radius=6, fill=NAVY_DARK)

# Plus a crisp little sound-wave arc right next to the card inside the badge
draw.arc((bx + 218, by + 135, bx + 286, by + 225), start=300, end=60, fill=GOLD_BRIGHT, width=14)
draw.arc((bx + 246, by + 115, bx + 318, by + 245), start=305, end=55, fill=(244, 200, 88, 210), width=12)

# Downscale smoothly to 256x256 PNG + multi-size Windows ICO
final_256 = canvas.resize((256, 256), Image.Resampling.LANCZOS)
png_path = app_dir / "rav_app_logo.png"
ico_path = app_dir / "app_icon.ico"
final_256.save(png_path, format="PNG")
final_256.save(ico_path, format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("Created custom Rav + Audio + Storage logo:", png_path, "|", ico_path)
