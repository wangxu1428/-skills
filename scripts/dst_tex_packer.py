#!/usr/bin/env python3
"""Build uncompressed RGBA KTEX inventory icons from PNG using stdlib only."""
from __future__ import annotations

import argparse
import json
import math
import re
import shutil
import struct
import sys
import zlib
from pathlib import Path
from typing import Sequence
import xml.etree.ElementTree as ET

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
MAX_DIMENSION = 8192


def decode_png(path: Path) -> tuple[int, int, bytes]:
    """Decode non-interlaced 8-bit RGB, RGBA, grayscale, gray-alpha or indexed PNG."""
    data = path.read_bytes()
    if not data.startswith(PNG_SIGNATURE):
        raise ValueError("invalid PNG signature")
    pos = len(PNG_SIGNATURE)
    ihdr = None
    palette = None
    transparency = None
    idat = bytearray()
    seen_iend = False
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError("truncated PNG chunk")
        length = struct.unpack_from(">I", data, pos)[0]
        kind = data[pos + 4:pos + 8]
        start, end = pos + 8, pos + 8 + length
        if end + 4 > len(data):
            raise ValueError("truncated PNG chunk payload")
        payload = data[start:end]
        expected_crc = struct.unpack_from(">I", data, end)[0]
        if zlib.crc32(kind + payload) & 0xffffffff != expected_crc:
            raise ValueError(f"bad CRC in {kind.decode('ascii', 'replace')} chunk")
        if kind == b"IHDR":
            if ihdr is not None or length != 13:
                raise ValueError("invalid IHDR")
            ihdr = struct.unpack(">IIBBBBB", payload)
        elif kind == b"PLTE":
            if length == 0 or length % 3 or length > 768:
                raise ValueError("invalid PLTE")
            palette = [tuple(payload[i:i + 3]) for i in range(0, length, 3)]
        elif kind == b"tRNS":
            transparency = payload
        elif kind == b"IDAT":
            idat.extend(payload)
            if len(idat) > 256 * 1024 * 1024:
                raise ValueError("PNG compressed data exceeds safety limit")
        elif kind == b"IEND":
            if length:
                raise ValueError("invalid IEND")
            seen_iend = True
            pos = end + 4
            break
        pos = end + 4
    if ihdr is None or not seen_iend:
        raise ValueError("missing IHDR or IEND")
    width, height, depth, color_type, compression, filtering, interlace = ihdr
    if not width or not height or width > MAX_DIMENSION or height > MAX_DIMENSION:
        raise ValueError(f"PNG dimensions must be between 1 and {MAX_DIMENSION}")
    channels_by_type = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}
    if depth != 8 or color_type not in channels_by_type:
        raise ValueError("only 8-bit grayscale, RGB, indexed, gray-alpha and RGBA PNG are supported")
    if (compression, filtering, interlace) != (0, 0, 0):
        raise ValueError("unsupported PNG compression, filter method, or interlacing")
    if color_type == 3 and palette is None:
        raise ValueError("indexed PNG is missing PLTE")
    if transparency is not None:
        if color_type == 3 and (palette is None or len(transparency) > len(palette)):
            raise ValueError("invalid indexed PNG tRNS")
        if color_type == 0 and len(transparency) != 2:
            raise ValueError("invalid grayscale tRNS")
        if color_type == 2 and len(transparency) != 6:
            raise ValueError("invalid RGB tRNS")
        if color_type in (4, 6):
            raise ValueError("tRNS is not valid for PNGs with alpha channels")
    bpp = channels_by_type[color_type]
    stride = width * bpp
    try:
        expected_size = (stride + 1) * height
        inflater = zlib.decompressobj()
        raw = inflater.decompress(bytes(idat), expected_size + 1)
        if len(raw) > expected_size or inflater.unconsumed_tail:
            raise ValueError("decompressed PNG data exceeds its expected size")
        raw += inflater.flush()
    except zlib.error as exc:
        raise ValueError(f"invalid PNG image data: {exc}") from exc
    if len(raw) != expected_size or not inflater.eof or inflater.unused_data:
        raise ValueError("decompressed PNG data has an unexpected size or trailing stream")
    rows: list[bytearray] = []
    offset = 0
    for _ in range(height):
        filter_type = raw[offset]
        offset += 1
        scan = bytearray(raw[offset:offset + stride])
        offset += stride
        prior = rows[-1] if rows else bytearray(stride)
        if filter_type > 4:
            raise ValueError(f"unknown PNG filter {filter_type}")
        for i in range(stride):
            left = scan[i - bpp] if i >= bpp else 0
            up = prior[i]
            upper_left = prior[i - bpp] if i >= bpp else 0
            if filter_type == 1:
                scan[i] = (scan[i] + left) & 255
            elif filter_type == 2:
                scan[i] = (scan[i] + up) & 255
            elif filter_type == 3:
                scan[i] = (scan[i] + ((left + up) >> 1)) & 255
            elif filter_type == 4:
                p = left + up - upper_left
                pa, pb, pc = abs(p - left), abs(p - up), abs(p - upper_left)
                predictor = left if pa <= pb and pa <= pc else up if pb <= pc else upper_left
                scan[i] = (scan[i] + predictor) & 255
        rows.append(scan)
    rgba = bytearray(width * height * 4)
    gray_transparent = struct.unpack(">H", transparency)[0] if color_type == 0 and transparency else None
    rgb_transparent = struct.unpack(">HHH", transparency) if color_type == 2 and transparency else None
    out = 0
    for row in rows:
        for x in range(width):
            i = x * bpp
            if color_type == 6:
                r, g, b, a = row[i:i + 4]
            elif color_type == 2:
                r, g, b = row[i:i + 3]
                a = 0 if rgb_transparent == (r, g, b) else 255
            elif color_type == 0:
                r = g = b = row[i]
                a = 0 if gray_transparent == r else 255
            elif color_type == 4:
                r = g = b = row[i]
                a = row[i + 1]
            else:
                idx = row[i]
                if idx >= len(palette or ()):
                    raise ValueError("indexed PNG pixel references missing palette entry")
                r, g, b = palette[idx]
                a = transparency[idx] if transparency and idx < len(transparency) else 255
            rgba[out:out + 4] = bytes((r, g, b, a))
            out += 4
    return width, height, bytes(rgba)


def resize_rgba(width: int, height: int, pixels: bytes, size: int, method: str = "bilinear") -> bytes:
    if size <= 0 or size > 4096 or size & (size - 1):
        raise ValueError("target size must be a power of two between 1 and 4096")
    if method not in ("nearest", "bilinear"):
        raise ValueError("resize method must be nearest or bilinear")
    if width == size and height == size:
        return pixels
    result = bytearray(size * size * 4)
    for y in range(size):
        sy = (y + 0.5) * height / size - 0.5
        if method == "nearest":
            y0 = min(height - 1, max(0, int(sy + 0.5)))
            for x in range(size):
                sx = (x + 0.5) * width / size - 0.5
                x0 = min(width - 1, max(0, int(sx + 0.5)))
                src = (y0 * width + x0) * 4
                dst = (y * size + x) * 4
                result[dst:dst + 4] = pixels[src:src + 4]
        else:
            sy = min(height - 1.0, max(0.0, sy))
            y0 = int(math.floor(sy))
            y1 = min(height - 1, y0 + 1)
            fy = sy - y0
            for x in range(size):
                sx = (x + 0.5) * width / size - 0.5
                sx = min(width - 1.0, max(0.0, sx))
                x0 = int(math.floor(sx))
                x1 = min(width - 1, x0 + 1)
                fx = sx - x0
                dst = (y * size + x) * 4
                samples = (
                    (pixels[(y0 * width + x0) * 4:(y0 * width + x0) * 4 + 4], (1 - fx) * (1 - fy)),
                    (pixels[(y0 * width + x1) * 4:(y0 * width + x1) * 4 + 4], fx * (1 - fy)),
                    (pixels[(y1 * width + x0) * 4:(y1 * width + x0) * 4 + 4], (1 - fx) * fy),
                    (pixels[(y1 * width + x1) * 4:(y1 * width + x1) * 4 + 4], fx * fy),
                )
                alpha = sum(pixel[3] * weight for pixel, weight in samples)
                result[dst + 3] = round(alpha)
                for c in range(3):
                    premultiplied = sum(pixel[c] * pixel[3] / 255 * weight for pixel, weight in samples)
                    result[dst + c] = round(min(255.0, premultiplied * 255 / alpha)) if alpha else 0
    return bytes(result)


def encode_ktex_rgba(size: int, pixels: bytes) -> bytes:
    if size <= 0 or size > 4096 or len(pixels) != size * size * 4:
        raise ValueError("invalid RGBA dimensions or data length")
    levels: list[tuple[int, bytes]] = []
    mip_size = size
    mip_pixels = pixels
    while True:
        levels.append((mip_size, mip_pixels))
        if mip_size == 1:
            break
        mip_size //= 2
        mip_pixels = resize_rgba(levels[-1][0], levels[-1][0], levels[-1][1], mip_size)
    mip_count = len(levels)
    # Header fields: platform=Default, compression=RGBA, type=2D, full mip chain,
    # flags=3, fill=0xfff. Klei mipmap record: u16 w/h/pitch, u32 data size.
    header = (4 << 4) | (1 << 9) | (mip_count << 13) | (3 << 18) | (0xfff << 20)
    metadata = bytearray()
    data = bytearray()
    for mip_size, mip_pixels in levels:
        bottom_up = b"".join(mip_pixels[y * mip_size * 4:(y + 1) * mip_size * 4] for y in range(mip_size - 1, -1, -1))
        metadata.extend(struct.pack("<HHHI", mip_size, mip_size, mip_size * 4, len(bottom_up)))
        data.extend(bottom_up)
    return b"KTEX" + struct.pack("<I", header) + bytes(metadata) + bytes(data)


def atlas_xml(name: str) -> bytes:
    root = ET.Element("Atlas")
    ET.SubElement(root, "Texture", {"filename": f"{name}.tex"})
    elements = ET.SubElement(root, "Elements")
    ET.SubElement(elements, "Element", {"name": f"{name}.tex", "u1": "0", "u2": "1", "v1": "0", "v2": "1"})
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(root, encoding="utf-8") + b"\n"


def pack(input_png: Path, out_dir: Path, name: str, size: int = 64, inject_mod: Path | None = None) -> dict[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}", name) or name in (".", ".."):
        raise ValueError("name must contain only letters, digits, underscore, dot, or hyphen")
    width, height, pixels = decode_png(input_png)
    scaled = resize_rgba(width, height, pixels, size)
    out_dir.mkdir(parents=True, exist_ok=True)
    tex_path = out_dir / f"{name}.tex"
    xml_path = out_dir / f"{name}.xml"
    tex_path.write_bytes(encode_ktex_rgba(size, scaled))
    xml_path.write_bytes(atlas_xml(name))
    if inject_mod is not None:
        target = inject_mod / "images" / "inventoryimages"
        target.mkdir(parents=True, exist_ok=True)
        for src in (tex_path, xml_path):
            dest = target / src.name
            if src.resolve() != dest.resolve():
                shutil.copy2(src, dest)
    return {"tex": str(tex_path), "xml": str(xml_path), "atlas": f"images/inventoryimages/{name}.xml", "element": f"{name}.tex", "lua": f'Assets([\n    Asset("IMAGE", "images/inventoryimages/{name}.tex"),\n    Asset("ATLAS", "images/inventoryimages/{name}.xml"),\n])\nRegisterInventoryItemAtlas("images/inventoryimages/{name}.xml", "{name}.tex")'}


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("pack", help="build a DST inventory icon")
    p.add_argument("input_png", type=Path)
    p.add_argument("--out-dir", required=True, type=Path)
    p.add_argument("--name", required=True)
    p.add_argument("--size", type=int, default=64)
    p.add_argument("--inject-mod", type=Path)
    p.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    try:
        result = pack(args.input_png, args.out_dir, args.name, args.size, args.inject_mod)
    except (OSError, ValueError) as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False) if args.json else f"error: {exc}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps({"ok": True, **result}, ensure_ascii=False, indent=2))
    else:
        print(f"Created {result['tex']} and {result['xml']}\n\nAdd to modmain.lua:\n{result['lua']}")
        if args.inject_mod:
            print(f"Copied assets into {args.inject_mod / 'images' / 'inventoryimages'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
