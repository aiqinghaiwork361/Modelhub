"""Generate ModelHub icons (warm-white M) at build time; binaries stay out of git."""
from PIL import Image, ImageDraw, ImageFont
import pathlib
d = pathlib.Path(__file__).resolve().parent.parent / "src-tauri" / "icons"
d.mkdir(parents=True, exist_ok=True)
for size, name in [(32, "32x32.png"), (128, "128x128.png"), (256, "128x128@2x.png")]:
    im = Image.new("RGBA", (size, size), (0, 0, 0, 0)); dr = ImageDraw.Draw(im)
    dr.rounded_rectangle([0, 0, size-1, size-1], radius=size//5, fill=(248, 244, 236, 255),
                         outline=(191, 90, 54, 255), width=max(2, size//32))
    font = None
    for cand in ["C:/Windows/Fonts/georgiab.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf"]:
        try: font = ImageFont.truetype(cand, int(size*0.62)); break
        except Exception: pass
    dr.text((size/2, size/2), "M", font=font or ImageFont.load_default(), fill=(191, 90, 54, 255), anchor="mm")
    im.save(d / name)
Image.open(d / "128x128@2x.png").save(d / "icon.ico", sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
print("icons generated:", d)
