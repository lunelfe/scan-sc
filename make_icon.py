"""Construit l'icone du .exe a partir du drapeau."""
from pathlib import Path

from PIL import Image

ICI = Path(__file__).resolve().parent

with Image.open(ICI / "drapeau.png") as image:
    carre = image.convert("RGBA").resize((256, 256), Image.LANCZOS)
carre.save(ICI / "scan_sc.ico", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
