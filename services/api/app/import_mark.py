"""Import a hand-dropped PNG or SVG into instance storage."""

import argparse
import asyncio
import hashlib
import re
import shutil
import struct
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from tempfile import NamedTemporaryFile

from app.core.database import async_session_maker
from app.core.marks import marks_root
from app.models.brand import Brand
from app.models.store import Store
from app.repositories.catalog import CatalogRepository

MAX_BYTES = 1024 * 1024
MAX_EDGE = 2048
MARK_EDGE = 256
SVG_NS = "http://www.w3.org/2000/svg"
SVG_ELEMENTS = {
    "svg",
    "g",
    "path",
    "rect",
    "circle",
    "ellipse",
    "polygon",
    "polyline",
    "line",
    "defs",
    "linearGradient",
    "radialGradient",
    "stop",
    "clipPath",
    "mask",
    "title",
    "desc",
}
SVG_ATTRIBUTES = {
    "width",
    "height",
    "viewBox",
    "preserveAspectRatio",
    "id",
    "d",
    "transform",
    "points",
    "x",
    "y",
    "x1",
    "y1",
    "x2",
    "y2",
    "cx",
    "cy",
    "r",
    "rx",
    "ry",
    "fx",
    "fy",
    "fill",
    "fill-rule",
    "fill-opacity",
    "opacity",
    "stroke",
    "stroke-width",
    "stroke-opacity",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-dasharray",
    "stroke-dashoffset",
    "clip-path",
    "clip-rule",
    "mask",
    "maskUnits",
    "maskContentUnits",
    "gradientUnits",
    "gradientTransform",
    "spreadMethod",
    "offset",
    "stop-color",
    "stop-opacity",
}


def validate_svg(data: bytes) -> bytes:
    # Permit only static SVG artwork and fragment-local paint references.
    source = data.decode("utf-8-sig")
    if re.search(r"<!\s*(doctype|entity)", source, re.I):
        raise ValueError("SVG document types and entities are unsupported")
    root = ET.fromstring(source)
    if root.tag != f"{{{SVG_NS}}}svg":
        raise ValueError("Expected an SVG document")
    for node in root.iter():
        if not node.tag.startswith(f"{{{SVG_NS}}}") or node.tag.split("}")[-1] not in SVG_ELEMENTS:
            raise ValueError(f"Unsupported SVG element: {node.tag}")
        for key, value in node.attrib.items():
            if key not in SVG_ATTRIBUTES:
                raise ValueError(f"Unsupported SVG attribute: {key}")
            if key in {"fill", "stroke", "clip-path", "mask"} and not re.fullmatch(
                r"[#a-zA-Z0-9.,%\s-]+|(?:rgb|rgba)\([0-9.,%\s]+\)|url\(#[\w.-]+\)", value
            ):
                raise ValueError("SVG paint references must be local fragments")
    return serialize_svg(root)


def serialize_svg(root: ET.Element) -> bytes:
    # Emit a default namespace for SVG renderers, with validated bare attributes.
    for node in root.iter():
        node.tag = node.tag.split("}")[-1]
    root.set("xmlns", SVG_NS)
    return ET.tostring(root, encoding="utf-8")


def normalize(path: Path) -> bytes:
    with path.open("rb") as file:
        data = file.read(MAX_BYTES + 1)
    if not data or len(data) > MAX_BYTES:
        raise ValueError("Mark must be between 1 byte and 1 MiB")

    suffix = path.suffix.lower()
    if suffix == ".png":
        if len(data) < 24 or data[:16] != b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR":
            raise ValueError("Expected a PNG image")
        w, h = struct.unpack(">II", data[16:24])
        if not (0 < w <= MAX_EDGE and 0 < h <= MAX_EDGE):
            raise ValueError("PNG dimensions must be at most 2048 × 2048")
        decoder = "PNG:-[0]"
    elif suffix == ".svg":
        data = validate_svg(data)
        decoder = "MSVG:-"
    else:
        raise ValueError("Use a .png or .svg file")

    converter = shutil.which("magick") or shutil.which("convert")
    if converter is None:
        raise ValueError("ImageMagick is required to import marks")
    try:
        result = subprocess.run(
            [
                converter,
                "-limit",
                "memory",
                "64MiB",
                "-limit",
                "map",
                "64MiB",
                "-limit",
                "disk",
                "0",
                "-limit",
                "width",
                str(MAX_EDGE),
                "-limit",
                "height",
                str(MAX_EDGE),
                "-background",
                "none",
                decoder,
                "-resize",
                f"{MARK_EDGE}x{MARK_EDGE}",
                "-gravity",
                "center",
                "-extent",
                f"{MARK_EDGE}x{MARK_EDGE}",
                "-strip",
                "PNG32:-",
            ],
            input=data,
            capture_output=True,
            check=True,
            timeout=10,
        )
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise ValueError("Image could not be rendered within the import limits") from exc
    return result.stdout


async def import_mark(kind: str, name: str, path: Path) -> str:
    model = Store if kind == "store" else Brand
    async with async_session_maker() as session:
        repo = CatalogRepository(session, model)
        row = await repo.get_by_name(name)
        if row is None:
            raise ValueError(f"Unknown {kind}: {name}")
        png = normalize(path)
        ref = f"{hashlib.sha256(png).hexdigest()}.png"
        root = marks_root()
        root.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=root, delete=False) as target:
            temporary = Path(target.name)
        try:
            temporary.write_bytes(png)
            temporary.replace(root / ref)
        finally:
            temporary.unlink(missing_ok=True)
        await repo.update(row.id, {"mark_ref": ref})
        return ref


def main() -> None:
    parser = argparse.ArgumentParser(prog="import-mark")
    parser.add_argument("--kind", choices=["store", "brand"], required=True)
    parser.add_argument("--name", required=True)
    parser.add_argument("--file", type=Path, required=True)
    args = parser.parse_args()
    try:
        print(asyncio.run(import_mark(args.kind, args.name, args.file)))
    except (ValueError, OSError, ET.ParseError) as exc:
        parser.exit(1, f"import-mark: {exc}\n")


if __name__ == "__main__":
    main()
