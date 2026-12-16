"""Visual previews of the built-in Studio artwork, without Telegram publication.

TGS preview rasterizes the generated vector rectangles and samples its scale
keyframes. Video preview uses the same source artwork and pulse formula as the
WEBM generator. This is a local approximation, not a Telegram renderer.
"""
from io import BytesIO
import gzip
import json
import math
from PIL import Image, ImageDraw, ImageFont
from services import cmu_emoji_pack as legacy
from services import cmu_emoji_studio as studio

CELL = 112
COLS = 5
BG = "#142034"


def _tgs_tile(item):
    doc=json.loads(gzip.decompress(studio.tgs_art(item)))
    layer=doc["layers"][0]
    tile=Image.new("RGBA",(512,512))
    draw=ImageDraw.Draw(tile)
    # Lottie draws the first group in front of the later groups.
    for group in reversed(layer["shapes"]):
        fill=next(s for s in group["it"] if s["ty"]=="fl")
        color=tuple(round(v*255) for v in fill["c"]["k"])
        for shape in group["it"]:
            if shape["ty"]!="rc":
                continue
            x,y=shape["p"]["k"]
            w,h=shape["s"]["k"]
            radius=shape["r"]["k"]
            bounds=(256+x-w/2,256+y-h/2,256+x+w/2,256+y+h/2)
            draw.rounded_rectangle(bounds,radius=radius,fill=color)
    return tile.resize((100,100),Image.Resampling.LANCZOS),layer["ks"]["s"]["k"]


def _scale(keys, frame):
    for a,b in zip(keys,keys[1:]):
        if a["t"]<=frame<=b["t"]:
            fraction=(frame-a["t"])/(b["t"]-a["t"])
            # Smooth approximation of the generated bezier easing.
            fraction=fraction*fraction*(3-2*fraction)
            return (a["s"][0]+(b["s"][0]-a["s"][0])*fraction)/100
    return keys[-1]["s"][0]/100


def _tiles(spec,fmt):
    result=[]
    for item in spec.items:
        if fmt=="animated":
            result.append(_tgs_tile(item))
        else:
            with Image.open(BytesIO(legacy.artwork(item))) as image:
                result.append((image.convert("RGBA"),None))
    return result


def _sheet(tiles,fmt,phase):
    rows=(len(tiles)+COLS-1)//COLS
    canvas=Image.new("RGB",(COLS*CELL,rows*CELL),BG)
    for i,(tile,keys) in enumerate(tiles):
        if fmt=="animated":
            scale=_scale(keys,phase*90)
        elif fmt=="video":
            scale=(86+14*(1-math.cos(2*math.pi*phase))/2)/100
        else:
            scale=1
        size=round(100*scale)
        image=tile.resize((size,size),Image.Resampling.LANCZOS)
        x=(i%COLS)*CELL+(CELL-size)//2
        y=(i//COLS)*CELL+(CELL-size)//2
        canvas.paste(image,(x,y),image)
    return canvas


def render(spec,fmt):
    """Return a PNG or looping GIF showing all items, without API calls."""
    if fmt not in ("static","animated","video"):
        raise ValueError("Unknown preview format.")
    tiles=_tiles(spec,fmt)
    output=BytesIO()
    if fmt=="static":
        _sheet(tiles,fmt,0).save(output,"PNG")
        output.name=f"cmu_{spec.slug}_preview.png"
    else:
        frames=[_sheet(tiles,fmt,i/18) for i in range(18)]
        frames[0].save(output,"GIF",save_all=True,append_images=frames[1:],
                       duration=83,loop=0,disposal=2,optimize=True)
        output.name=f"cmu_{spec.slug}_{fmt}_preview.gif"
    output.seek(0)
    return output
