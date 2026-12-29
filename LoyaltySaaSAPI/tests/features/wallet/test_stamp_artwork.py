from PIL import Image
import pytest

from app.features.wallet.stamp_artwork import stamp_artwork, stamp_rows


@pytest.mark.parametrize(
    ("count", "rows"),
    [(5, (5,)), (6, (3, 3)), (7, (4, 3)), (8, (4, 4)), (12, (6, 6))],
)
def test_balanced_rows_preserve_all_configured_positions(count, rows):
    assert stamp_rows(count, "balanced") == rows


def test_provider_artwork_uses_selected_symbols_and_custom_artwork_in_both_states():
    style = {
        "icons": ["coffee"],
        "visible_positions": 8,
        "shape": "rounded_square",
        "earned_color": "#0000FF",
        "unearned_color": "#666666",
    }
    empty = stamp_artwork((375, 123), "#FFFFFF", style, 0)
    earned = stamp_artwork((375, 123), "#FFFFFF", style, 1)
    assert empty.size == (375, 123)
    assert empty.tobytes() != earned.tobytes()
    assert (
        empty.tobytes()
        != stamp_artwork(
            (375, 123), "#FFFFFF", {**style, "icons": ["burger"]}, 0
        ).tobytes()
    )
    custom = Image.new("RGBA", (24, 24), (255, 0, 0, 255))
    with_custom = stamp_artwork((375, 123), "#FFFFFF", style, 1, custom)
    assert with_custom.getpixel((96, 31)) == (255, 0, 0, 255)
    assert with_custom.tobytes() != earned.tobytes()
    assert (
        stamp_artwork((375, 123), "#FFFFFF", style, 8).tobytes()
        == stamp_artwork((375, 123), "#FFFFFF", style, 800).tobytes()
    )
