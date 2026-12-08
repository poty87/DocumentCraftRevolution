"""Disegna assets/icon.ico e icon.png: un documento con le righe colorate (le categorie) e una lente.

Stesso fondo dell'icona di PresetCraftAppLicator e CleanCraftNas (quadrato arrotondato con sfumatura), così le app
della suite si riconoscono insieme. Serve Pillow (è in requirements-build.txt): build.ps1 lo lancia se l'icona manca.
"""

import os

from PIL import Image, ImageDraw

S = 1024  # si disegna grande e si riduce, per bordi morbidi
img = Image.new("RGBA", (S, S), (0, 0, 0, 0))

# fondo: quadrato arrotondato con sfumatura verticale, come le altre app della suite
bg = Image.new("RGBA", (S, S))
top, bottom = (45, 55, 72), (17, 24, 39)
for y in range(S):
    k = y / (S - 1)
    bg.paste(tuple(int(a + (b - a) * k) for a, b in zip(top, bottom)) + (255,), (0, y, S, y + 1))
mask = Image.new("L", (S, S), 0)
ImageDraw.Draw(mask).rounded_rectangle((40, 40, S - 40, S - 40), radius=210, fill=255)
img.paste(bg, (0, 0), mask)
d = ImageDraw.Draw(img)

white = (243, 244, 246, 255)
dark = (17, 24, 39, 255)
# il foglio con l'angolo piegato
x0, y0, x1, y1, fold = 250, 170, 700, 830, 150
d.rounded_rectangle((x0, y0, x1, y1), radius=48, fill=white)
# l'angolo in alto a destra si taglia rimettendo il fondo, poi si disegna la piega
cut = Image.new("L", (S, S), 0)
ImageDraw.Draw(cut).polygon([(x1 - fold, y0 - 4), (x1 + 4, y0 - 4), (x1 + 4, y0 + fold)], fill=255)
img.paste(bg, (0, 0), cut)
d.polygon([(x1 - fold, y0), (x1 - fold, y0 + fold - 30), (x1 - fold + 30, y0 + fold), (x1, y0 + fold)],
          fill=(203, 213, 225, 255))
# righe di testo colorate: le categorie dell'archivio
colors = [(96, 165, 250), (74, 222, 128), (251, 191, 36), (248, 113, 113), (192, 132, 252)]
for i, color in enumerate(colors):
    y = 360 + i * 82
    right = x1 - 70 if i else x1 - fold - 30
    d.rounded_rectangle((x0 + 70, y, right if i % 2 == 0 else right - 110, y + 36), radius=18, fill=color + (255,))
# la lente della ricerca, in basso a destra
cx, cy, r = 690, 700, 120
d.line((cx + 70, cy + 70, cx + 175, cy + 175), fill=dark, width=96)
d.line((cx + 70, cy + 70, cx + 170, cy + 170), fill=(96, 165, 250, 255), width=58)
d.ellipse((cx - r - 34, cy - r - 34, cx + r + 34, cy + r + 34), fill=dark)
d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=(96, 165, 250, 255))
d.ellipse((cx - r + 26, cy - r + 26, cx + r - 26, cy + r - 26), fill=(30, 41, 59, 255))
d.ellipse((cx - 70, cy - 70, cx - 20, cy - 20), fill=(255, 255, 255, 170))

out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "icon.ico")
img.save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
img.resize((256, 256), Image.LANCZOS).save(out.replace(".ico", ".png"))
print(out)
