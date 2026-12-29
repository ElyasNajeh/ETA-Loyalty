from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageOps

# The order matches the existing Lucide icons in the card editor.
_ICONS = (
    "coffee",
    "croissant",
    "burger",
    "pizza",
    "iceCream",
    "cake",
    "shoppingBag",
    "shirt",
    "gift",
    "scissors",
    "car",
    "star",
    "heart",
    "stamp",
)


@lru_cache(maxsize=1)
def _masks() -> dict[str, Image.Image]:
    with Image.open(Path(__file__).with_name("stamp-icons.png")) as sheet:
        alpha = sheet.getchannel("A")
        return {
            name: alpha.crop((index * 64, 0, (index + 1) * 64, 64))
            for index, name in enumerate(_ICONS)
        }


def stamp_rows(positions: int, layout: str) -> tuple[int, ...]:
    if positions > 1 and (positions > 5 or layout == "two_rows"):
        return ((positions + 1) // 2, positions // 2)
    return (positions,)


def stamp_artwork(
    size: tuple[int, int],
    background: str,
    style: dict | None,
    balance: int,
    stamp: Image.Image | None = None,
) -> Image.Image:
    style = style or {}
    positions = style.get("visible_positions", 10)
    rows = stamp_rows(positions, style.get("layout", "balanced"))
    icons = style.get("icons") or ["stamp"]
    width, height = size
    step = min(width // (max(rows) + 1), height // len(rows))
    radius = step * (100 - style.get("spacing_percent", 20)) // 200
    icon_size = radius * 2 * style.get("icon_size_percent", 65) // 100
    image = Image.new("RGBA", size, background)
    draw = ImageDraw.Draw(image)
    red, green, blue, _ = image.getpixel((0, 0))
    dark = 299 * red + 587 * green + 114 * blue < 128_000
    colors = (
        style.get("unearned_color", "#94A3B8" if dark else "#64748B"),
        style.get("earned_color", "#F8FAFC" if dark else "#1E3A5F"),
    )
    uploaded = (
        ImageOps.contain(stamp, (icon_size, icon_size), Image.Resampling.LANCZOS)
        if stamp is not None
        else None
    )
    masks = _masks()
    index = 0
    for row, count in enumerate(rows):
        y = (height + (2 * row - len(rows) + 1) * step) // 2
        for column in range(count):
            x = (width + (2 * column - count + 1) * step) // 2
            earned = index < balance
            color = colors[earned]
            box = (x - radius, y - radius, x + radius, y + radius)
            border = {
                "outline": style.get("border_color") or color,
                "fill": style.get("background_color"),
                "width": max(2, radius // (7 if earned else 13)),
            }
            if style.get("shape") == "rounded_square":
                draw.rounded_rectangle(box, radius=radius // 3, **border)
            else:
                draw.ellipse(box, **border)
            if uploaded is not None and earned:
                symbol = uploaded
            else:
                icon = icons[index % len(icons)]
                mask = (
                    uploaded.getchannel("A").point(lambda alpha: alpha * 2 // 3)
                    if uploaded is not None
                    else masks[icon].resize(
                        (icon_size, icon_size), Image.Resampling.LANCZOS
                    )
                )
                symbol = Image.new("RGBA", mask.size, color)
                symbol.putalpha(mask)
            image.alpha_composite(
                symbol, (x - symbol.width // 2, y - symbol.height // 2)
            )
            index += 1
    return image
