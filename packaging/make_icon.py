"""Genera packaging/icon.ico (velas verde/roja sobre fondo oscuro). Requiere Pillow."""
from pathlib import Path

from PIL import Image, ImageDraw

S = 256
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
d = ImageDraw.Draw(img)
d.rounded_rectangle([8, 8, S - 8, S - 8], radius=48, fill=(19, 23, 34, 255))
candles = [(60, 70, 190, 95, 165, (8, 153, 129)), (128, 40, 150, 60, 120, (242, 54, 69)),
           (196, 30, 200, 50, 150, (8, 153, 129))]
for x, hi, lo, top, bot, col in candles:
    d.line([x, hi, x, lo], fill=col + (255,), width=8)
    d.rectangle([x - 20, top, x + 20, bot], fill=col + (255,))
out = Path(__file__).with_name("icon.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("ok", out)
