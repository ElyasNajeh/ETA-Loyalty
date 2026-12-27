import re
from io import BytesIO
from pathlib import Path
from uuid import UUID

from anyio import CapacityLimiter, to_thread
from fastapi import HTTPException, UploadFile
from PIL import Image, ImageOps

from app.core.config import settings
from app.core.request_limits import MAX_IMAGE_BYTES

_image_slots = CapacityLimiter(2)
_managed_name = re.compile(r"[0-9a-f]{32}\.png")
_FORMATS = ("PNG", "JPEG")


def image_path(collection: str, merchant_id: UUID, reference: str) -> Path:
    if not _managed_name.fullmatch(reference):
        raise ValueError("Invalid managed image reference.")
    root = Path(settings.UPLOAD_DIR).resolve()
    path = root / collection / merchant_id.hex / reference
    if path.resolve() != path:
        raise ValueError("Unsafe managed image path.")
    return path


def _encode_image(raw: bytes, label: str, max_dimension: int) -> bytes:
    try:
        with Image.open(BytesIO(raw), formats=_FORMATS) as original:
            if (
                getattr(original, "is_animated", False)
                or max(original.size) > max_dimension
                or original.width * original.height > 16_000_000
            ):
                raise ValueError
            original.verify()
        with Image.open(BytesIO(raw), formats=_FORMATS) as original:
            clean = ImageOps.exif_transpose(original).convert("RGBA")
            clean.info.clear()
            output = BytesIO()
            clean.save(output, format="PNG")
    except (OSError, SyntaxError, ValueError, Image.DecompressionBombError):
        raise HTTPException(
            422, f"Upload a valid, single-frame PNG or JPEG {label}."
        ) from None
    if output.getbuffer().nbytes > MAX_IMAGE_BYTES:
        raise HTTPException(413, f"The processed {label} exceeds the size limit.")
    return output.getvalue()


async def normalize_upload(
    file: UploadFile, label: str, *, max_dimension: int = 16_000_000
) -> bytes:
    raw = await file.read(MAX_IMAGE_BYTES + 1)
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(413, f"The {label} exceeds the size limit.")
    return await to_thread.run_sync(
        _encode_image, raw, label, max_dimension, limiter=_image_slots
    )


def write_image(
    collection: str, merchant_id: UUID, reference: str, payload: bytes
) -> None:
    path = image_path(collection, merchant_id, reference)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("xb") as destination:
        destination.write(payload)


def read_image(collection: str, merchant_id: UUID, reference: str) -> bytes:
    with image_path(collection, merchant_id, reference).open("rb") as source:
        data = source.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Invalid stored image size.")
    return data


def remove_image(collection: str, merchant_id: UUID, reference: str) -> None:
    image_path(collection, merchant_id, reference).unlink(missing_ok=True)
