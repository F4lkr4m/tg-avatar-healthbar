"""Prepare the same private JPEG for preview and publication."""

import tempfile
from io import BytesIO
from pathlib import Path

from PIL import Image, ImageChops, ImageStat

from health.config import Settings
from scripts.render import face_for, face_set, overlay, square


class AvatarError(RuntimeError):
    pass


def render(settings: Settings, hp: int) -> bytes:
    path = settings.avatar_path
    try:
        if path.is_dir():
            path = face_for(face_set(path), hp)
        with Image.open(path) as source:
            base = square(source.convert("RGB"))
        if base.width > 1024:
            base = base.resize((1024, 1024), Image.Resampling.LANCZOS)
        hud = overlay(
            base.width,
            hp,
            settings.shape,
            settings.palette,
            settings.place,
            settings.show_digit,
        )
        base.paste(hud, mask=hud)
        output = BytesIO()
        base.save(output, "JPEG", quality=94)
        return output.getvalue()
    except (SystemExit, OSError, ValueError, Image.DecompressionBombError):
        raise AvatarError("Cannot render source avatar") from None


def decode(data: bytes) -> Image.Image:
    try:
        with Image.open(BytesIO(data), formats=["JPEG"]) as image:
            if (
                image.width != image.height
                or not 64 <= image.width <= 4096
                or len(data) > 10_000_000
            ):
                raise AvatarError("Invalid avatar size")
            return image.convert("RGB")
    except (OSError, ValueError, Image.DecompressionBombError):
        raise AvatarError("Invalid JPEG avatar") from None


def matches(data: bytes, visible: bytes) -> bool:
    sent, received = decode(data), decode(visible)
    if received.width < sent.width:
        sent = sent.resize(received.size)
    images = [
        image.resize((128, 128), Image.Resampling.LANCZOS) for image in (sent, received)
    ]
    # Downsample color before comparison to tolerate JPEG chroma subsampling.
    color = ImageChops.difference(*(image.resize((64, 64)) for image in images))
    if max(ImageStat.Stat(color).mean) >= 6:
        return False
    # Check local color too. A digit can occupy only part of one color
    # tile, so compare brightness in finer tiles without averaging it away.
    diff = ImageChops.difference(*images)
    brightness = ImageChops.difference(*(image.convert("L") for image in images))
    local = brightness.resize((64, 64), Image.Resampling.BOX)
    return local.getextrema()[1] < 35 and all(
        high < 35
        for _, high in diff.resize((16, 16), Image.Resampling.BOX).getextrema()
    )


def preview(settings: Settings, hp: int) -> Path:
    data = render(settings, hp)
    decode(data)
    path = settings.output_path
    temporary = None
    try:
        if (
            path.resolve() == settings.avatar_path.resolve()
            or path.resolve().is_relative_to(settings.data_dir.resolve())
            or path.resolve().is_relative_to(settings.avatar_path.resolve())
        ):
            raise AvatarError("Keep preview separate from state and source images")
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            stream.write(data)
        temporary.replace(path)
        return path
    except OSError:
        raise AvatarError("Cannot save preview") from None
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
