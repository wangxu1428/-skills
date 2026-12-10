#!/usr/bin/env python3
"""DST asset pipeline auditor (pure Python standard library).

Audits:
1. ``.scml`` Spriter animation files:
   - Referenced image files exist on disk
   - Numeric validity (NaN / Inf / negative duration / negative key time / out-of-bounds)
   - Animation naming convention and duplicate checks
   - Broken folder/file ID references
2. ``.xml`` Atlas files:
   - ``<Texture filename="..."/>`` target ``.tex`` exists
   - ``<Element>`` UV coordinate bounds in ``[0, 1]`` and non-degenerate ``u1 < u2``, ``v1 < v2``
   - Missing/duplicate element names
3. ``images/`` and part ``.png`` files (stdlib PNG IHDR + chunk header inspection):
   - PNG signature & IHDR dimensions / bit depth / color type
   - RGBA / transparency channel presence reminder
   - Power-of-two and texture size-limit (>2048 / >4096) reminders
"""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
import json
import math
from pathlib import Path
import re
import struct
import sys
from typing import Any, Sequence
import xml.etree.ElementTree as ET


SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
VALID_BIT_DEPTHS: dict[int, tuple[int, ...]] = {
    0: (1, 2, 4, 8, 16),  # Grayscale
    2: (8, 16),           # RGB
    3: (1, 2, 4, 8),      # Indexed
    4: (8, 16),           # Grayscale + Alpha
    6: (8, 16),           # RGBA
}
COLOR_TYPE_NAMES: dict[int, str] = {
    0: "Grayscale",
    2: "RGB",
    3: "Indexed",
    4: "Grayscale+Alpha",
    6: "RGBA",
}


@dataclass(slots=True)
class AssetIssue:
    code: str
    severity: str  # "error" | "warning" | "info"
    file: str
    category: str  # "scml" | "xml_atlas" | "png"
    message: str
    detail: str | None = None

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        if self.detail is None:
            data.pop("detail", None)
        return data


@dataclass(slots=True)
class PngInfo:
    width: int
    height: int
    bit_depth: int
    color_type: int
    color_name: str
    has_alpha: bool
    is_power_of_two: bool


def _is_power_of_two(n: int) -> bool:
    return n > 0 and (n & (n - 1)) == 0


def _parse_finite_float(raw: str | None, default: float | None = None) -> tuple[float | None, bool]:
    """Return ``(value, is_valid)``. Missing attribute returns ``(default, True)`` if default set."""
    if raw is None:
        return (default, default is not None)
    try:
        val = float(raw)
    except (ValueError, TypeError):
        return (None, False)
    if not math.isfinite(val):
        return (None, False)
    return (val, True)


# ---------------------------------------------------------------------------
# Pure Stdlib PNG IHDR & Chunk Inspector
# ---------------------------------------------------------------------------


def parse_png_info(png_path: Path) -> PngInfo:
    """Parse PNG signature, IHDR header, and check for tRNS transparency chunk."""
    with png_path.open("rb") as fh:
        sig = fh.read(8)
        if sig != PNG_SIGNATURE:
            raise ValueError("Invalid PNG signature (not a valid PNG file)")

        chunk_hdr = fh.read(8)
        if len(chunk_hdr) < 8:
            raise ValueError("Truncated PNG before IHDR chunk")
        ihdr_len, ihdr_type = struct.unpack(">I4s", chunk_hdr)
        if ihdr_type != b"IHDR" or ihdr_len < 13:
            raise ValueError(f"Missing or invalid IHDR chunk (type={ihdr_type!r}, len={ihdr_len})")

        ihdr_data = fh.read(ihdr_len)
        if len(ihdr_data) < 13:
            raise ValueError("Truncated IHDR payload")
        _crc = fh.read(4)
        if len(_crc) < 4:
            raise ValueError("Truncated IHDR CRC")

        width, height, bit_depth, color_type, _comp, _filt, _inter = struct.unpack(
            ">IIBBBBB", ihdr_data[:13]
        )
        if width <= 0 or height <= 0:
            raise ValueError(f"Invalid PNG dimensions {width}x{height}")
        if color_type not in VALID_BIT_DEPTHS:
            raise ValueError(f"Unsupported PNG color_type={color_type}")
        if bit_depth not in VALID_BIT_DEPTHS[color_type]:
            raise ValueError(f"Invalid bit_depth={bit_depth} for color_type={color_type}")

        has_trns = False
        # Walk remaining chunk headers (cheaply seeking past payloads) to find tRNS / IEND
        while True:
            hdr = fh.read(8)
            if not hdr:
                break
            if len(hdr) < 8:
                raise ValueError("Truncated PNG chunk header")
            clen, ctype = struct.unpack(">I4s", hdr)
            if ctype == b"tRNS":
                has_trns = True
            if ctype == b"IEND":
                break
            # Seek over payload + 4-byte CRC
            fh.seek(clen + 4, 1)

    has_alpha = color_type in (4, 6) or (color_type == 3 and has_trns)
    return PngInfo(
        width=width,
        height=height,
        bit_depth=bit_depth,
        color_type=color_type,
        color_name=COLOR_TYPE_NAMES.get(color_type, f"Unknown({color_type})"),
        has_alpha=has_alpha,
        is_power_of_two=_is_power_of_two(width) and _is_power_of_two(height),
    )


def audit_png_file(png_path: Path, mod_root: Path) -> tuple[list[AssetIssue], dict[str, Any]]:
    rel = png_path.relative_to(mod_root).as_posix()
    issues: list[AssetIssue] = []
    try:
        info = parse_png_info(png_path)
    except Exception as exc:
        issues.append(
            AssetIssue(
                code="PNG_CORRUPT_OR_INVALID",
                severity="error",
                file=rel,
                category="png",
                message=f"Invalid PNG file: {exc}",
            )
        )
        return issues, {"file": rel, "valid": False, "error": str(exc)}

    if not info.has_alpha:
        issues.append(
            AssetIssue(
                code="PNG_NO_ALPHA_CHANNEL",
                severity="warning",
                file=rel,
                category="png",
                message=f"PNG uses {info.color_name} (bit_depth={info.bit_depth}) without alpha transparency channel (RGBA recommended for DST assets)",
            )
        )

    is_images_dir = rel.startswith("images/") or "/images/" in rel
    if not info.is_power_of_two:
        issues.append(
            AssetIssue(
                code="PNG_NON_POWER_OF_TWO",
                severity="warning" if is_images_dir else "info",
                file=rel,
                category="png",
                message=f"PNG dimensions {info.width}x{info.height} are not powers of two (recommended for DST atlas/textures)",
            )
        )

    max_dim = max(info.width, info.height)
    if max_dim > 4096:
        issues.append(
            AssetIssue(
                code="PNG_EXCEEDS_MAX_TEXTURE_SIZE",
                severity="error",
                file=rel,
                category="png",
                message=f"PNG dimensions {info.width}x{info.height} exceed 4096px GPU/DST texture ceiling",
            )
        )
    elif max_dim > 2048:
        issues.append(
            AssetIssue(
                code="PNG_LARGE_TEXTURE_WARNING",
                severity="warning",
                file=rel,
                category="png",
                message=f"PNG dimensions {info.width}x{info.height} exceed 2048px recommended limit",
            )
        )

    meta = {
        "file": rel,
        "valid": True,
        "width": info.width,
        "height": info.height,
        "bit_depth": info.bit_depth,
        "color_type": info.color_name,
        "has_alpha": info.has_alpha,
        "is_power_of_two": info.is_power_of_two,
    }
    return issues, meta


# ---------------------------------------------------------------------------
# XML Atlas Auditor
# ---------------------------------------------------------------------------


def audit_xml_file(xml_path: Path, mod_root: Path) -> list[AssetIssue]:
    rel = xml_path.relative_to(mod_root).as_posix()
    issues: list[AssetIssue] = []

    try:
        tree = ET.parse(xml_path)
    except ET.ParseError as exc:
        issues.append(
            AssetIssue(
                code="XML_PARSE_ERROR",
                severity="error",
                file=rel,
                category="xml_atlas",
                message=f"Malformed XML: {exc}",
            )
        )
        return issues

    root = tree.getroot()
    if root.tag != "Atlas" and root.find("Texture") is None and root.find("Elements") is None:
        return issues

    tex_elem = root.find("Texture")
    if tex_elem is None or not tex_elem.get("filename"):
        issues.append(
            AssetIssue(
                code="ATLAS_MISSING_TEXTURE_TAG",
                severity="error",
                file=rel,
                category="xml_atlas",
                message="Atlas XML is missing <Texture filename='...'/> declaration",
            )
        )
    else:
        tex_name = tex_elem.get("filename", "").strip()
        candidates = [
            xml_path.parent / tex_name,
            mod_root / tex_name,
            mod_root / "images" / tex_name,
        ]
        if not any(c.is_file() for c in candidates):
            issues.append(
                AssetIssue(
                    code="ATLAS_MISSING_TEX_FILE",
                    severity="error",
                    file=rel,
                    category="xml_atlas",
                    message=f"Atlas references missing texture file '{tex_name}'",
                    detail=f"Checked relative to {xml_path.parent.relative_to(mod_root).as_posix() or '.'}",
                )
            )

    seen_names: set[str] = set()
    elements = root.findall(".//Element")
    if not elements:
        issues.append(
            AssetIssue(
                code="ATLAS_NO_ELEMENTS",
                severity="warning",
                file=rel,
                category="xml_atlas",
                message="Atlas XML contains no <Element> entries",
            )
        )

    for idx, elem in enumerate(elements, start=1):
        name = (elem.get("name") or "").strip()
        if not name:
            issues.append(
                AssetIssue(
                    code="ATLAS_EMPTY_ELEMENT_NAME",
                    severity="error",
                    file=rel,
                    category="xml_atlas",
                    message=f"Atlas <Element> #{idx} has empty 'name' attribute",
                )
            )
        elif name in seen_names:
            issues.append(
                AssetIssue(
                    code="ATLAS_DUPLICATE_ELEMENT",
                    severity="warning",
                    file=rel,
                    category="xml_atlas",
                    message=f"Duplicate Atlas <Element name='{name}'/>",
                )
            )
        else:
            seen_names.add(name)

        uv_vals: dict[str, float] = {}
        uv_bad = False
        for attr in ("u1", "u2", "v1", "v2"):
            val, valid = _parse_finite_float(elem.get(attr))
            if not valid or val is None:
                issues.append(
                    AssetIssue(
                        code="ATLAS_INVALID_UV",
                        severity="error",
                        file=rel,
                        category="xml_atlas",
                        message=f"Element '{name or idx}' has missing/non-finite UV '{attr}={elem.get(attr)!r}'",
                    )
                )
                uv_bad = True
            else:
                uv_vals[attr] = val
                if val < 0.0 or val > 1.0:
                    issues.append(
                        AssetIssue(
                            code="ATLAS_UV_OUT_OF_RANGE",
                            severity="error",
                            file=rel,
                            category="xml_atlas",
                            message=f"Element '{name or idx}' has {attr}={val} outside [0, 1]",
                        )
                    )
        if not uv_bad:
            if uv_vals["u1"] >= uv_vals["u2"] or uv_vals["v1"] >= uv_vals["v2"]:
                issues.append(
                    AssetIssue(
                        code="ATLAS_DEGENERATE_UV",
                        severity="error",
                        file=rel,
                        category="xml_atlas",
                        message=(
                            f"Element '{name or idx}' has inverted/zero UV bounds "
                            f"(u1={uv_vals['u1']}, u2={uv_vals['u2']}, v1={uv_vals['v1']}, v2={uv_vals['v2']})"
                        ),
                    )
                )

    return issues


# ---------------------------------------------------------------------------
# SCML Spriter Auditor
# ---------------------------------------------------------------------------

_ANIM_NAME_RE = re.compile(r"^[A-Za-z0-9_.-]+$")


def audit_scml_file(scml_path: Path, mod_root: Path) -> list[AssetIssue]:
    rel = scml_path.relative_to(mod_root).as_posix()
    issues: list[AssetIssue] = []

    try:
        tree = ET.parse(scml_path)
    except ET.ParseError as exc:
        issues.append(
            AssetIssue(
                code="SCML_PARSE_ERROR",
                severity="error",
                file=rel,
                category="scml",
                message=f"Malformed SCML XML: {exc}",
            )
        )
        return issues

    root = tree.getroot()
    if root.tag != "spriter_data":
        issues.append(
            AssetIssue(
                code="SCML_INVALID_ROOT",
                severity="error",
                file=rel,
                category="scml",
                message=f"Expected <spriter_data> root tag in SCML, got <{root.tag}>",
            )
        )
        return issues

    # Index <folder><file .../></folder> and verify image paths exist
    file_table: dict[tuple[str, str], str] = {}
    for folder in root.findall("folder"):
        fid = folder.get("id", "")
        for fnode in folder.findall("file"):
            file_id = fnode.get("id", "")
            img_name = (fnode.get("name") or "").strip()
            file_table[(fid, file_id)] = img_name

            if not img_name:
                issues.append(
                    AssetIssue(
                        code="SCML_EMPTY_FILE_NAME",
                        severity="error",
                        file=rel,
                        category="scml",
                        message=f"<folder id='{fid}'><file id='{file_id}'/> has empty 'name'",
                    )
                )
            else:
                candidates = [
                    scml_path.parent / img_name,
                    mod_root / img_name,
                ]
                if not any(c.is_file() for c in candidates):
                    issues.append(
                        AssetIssue(
                            code="SCML_MISSING_IMAGE",
                            severity="error",
                            file=rel,
                            category="scml",
                            message=f"SCML references missing image '{img_name}' (folder={fid}, file={file_id})",
                        )
                    )

            for attr in ("width", "height", "pivot_x", "pivot_y"):
                if fnode.get(attr) is not None:
                    val, ok = _parse_finite_float(fnode.get(attr))
                    if not ok or val is None:
                        issues.append(
                            AssetIssue(
                                code="SCML_INVALID_NUMBER",
                                severity="error",
                                file=rel,
                                category="scml",
                                message=f"Non-numeric/NaN '{attr}={fnode.get(attr)!r}' in <file id='{file_id}'/>",
                            )
                        )
                    elif attr in ("width", "height") and val <= 0:
                        issues.append(
                            AssetIssue(
                                code="SCML_INVALID_DIMENSIONS",
                                severity="error",
                                file=rel,
                                category="scml",
                                message=f"Non-positive {attr}={val} in <file id='{file_id}'/>",
                            )
                        )

    # Audit <entity>/<animation>/<timeline>/<key>/<object>
    for entity in root.findall("entity"):
        entity_name = entity.get("name", "<unnamed>")
        seen_anims: set[str] = set()
        for anim in entity.findall("animation"):
            anim_name = (anim.get("name") or "").strip()
            if not anim_name:
                issues.append(
                    AssetIssue(
                        code="SCML_EMPTY_ANIM_NAME",
                        severity="error",
                        file=rel,
                        category="scml",
                        message=f"Animation in entity '{entity_name}' has empty name",
                    )
                )
            else:
                if anim_name in seen_anims:
                    issues.append(
                        AssetIssue(
                            code="SCML_DUPLICATE_ANIM_NAME",
                            severity="error",
                            file=rel,
                            category="scml",
                            message=f"Duplicate animation name '{anim_name}' in entity '{entity_name}'",
                        )
                    )
                seen_anims.add(anim_name)
                if not _ANIM_NAME_RE.match(anim_name):
                    issues.append(
                        AssetIssue(
                            code="SCML_INVALID_ANIM_NAME",
                            severity="warning",
                            file=rel,
                            category="scml",
                            message=f"Animation name '{anim_name}' contains spaces or unsupported characters (use ASCII [A-Za-z0-9_.-])",
                        )
                    )

            length_val, length_ok = _parse_finite_float(anim.get("length"))
            if not length_ok or length_val is None:
                issues.append(
                    AssetIssue(
                        code="SCML_INVALID_NUMBER",
                        severity="error",
                        file=rel,
                        category="scml",
                        message=f"Animation '{anim_name}' has invalid length={anim.get('length')!r}",
                    )
                )
            elif length_val <= 0:
                issues.append(
                    AssetIssue(
                        code="SCML_NEGATIVE_DURATION",
                        severity="error",
                        file=rel,
                        category="scml",
                        message=f"Animation '{anim_name}' has non-positive duration length={length_val}",
                    )
                )

            for timeline in anim.findall("timeline"):
                tl_name = timeline.get("name", timeline.get("id", "?"))
                for key in timeline.findall("key"):
                    t_val, t_ok = _parse_finite_float(key.get("time"), default=0.0)
                    if not t_ok or t_val is None:
                        issues.append(
                            AssetIssue(
                                code="SCML_INVALID_NUMBER",
                                severity="error",
                                file=rel,
                                category="scml",
                                message=f"Animation '{anim_name}' timeline '{tl_name}' has invalid key time={key.get('time')!r}",
                            )
                        )
                    else:
                        if t_val < 0:
                            issues.append(
                                AssetIssue(
                                    code="SCML_NEGATIVE_TIME",
                                    severity="error",
                                    file=rel,
                                    category="scml",
                                    message=f"Animation '{anim_name}' timeline '{tl_name}' has negative key time={t_val}",
                                )
                            )
                        elif length_ok and length_val is not None and length_val > 0 and t_val > length_val:
                            issues.append(
                                AssetIssue(
                                    code="SCML_TIME_EXCEEDS_LENGTH",
                                    severity="warning",
                                    file=rel,
                                    category="scml",
                                    message=f"Animation '{anim_name}' timeline '{tl_name}' key time={t_val} exceeds animation length={length_val}",
                                )
                            )

                    for obj in list(key.findall("object")) + list(key.findall("bone")):
                        for attr in ("x", "y", "pivot_x", "pivot_y", "scale_x", "scale_y", "angle"):
                            if obj.get(attr) is not None:
                                v, v_ok = _parse_finite_float(obj.get(attr))
                                if not v_ok or v is None:
                                    issues.append(
                                        AssetIssue(
                                            code="SCML_INVALID_NUMBER",
                                            severity="error",
                                            file=rel,
                                            category="scml",
                                            message=f"Animation '{anim_name}' timeline '{tl_name}' has non-finite {attr}={obj.get(attr)!r}",
                                        )
                                    )
                        if obj.tag == "object":
                            fid = obj.get("folder")
                            file_id = obj.get("file")
                            if fid is not None and file_id is not None and (fid, file_id) not in file_table:
                                issues.append(
                                    AssetIssue(
                                        code="SCML_BROKEN_FILE_REF",
                                        severity="error",
                                        file=rel,
                                        category="scml",
                                        message=f"Animation '{anim_name}' references nonexistent folder={fid}, file={file_id}",
                                    )
                                )

    return issues


# ---------------------------------------------------------------------------
# Main Asset Pipeline Orchestration
# ---------------------------------------------------------------------------


def audit_mod_assets(mod_dir: str | Path) -> dict[str, Any]:
    """Run full asset audit across .scml, .xml atlas, and .png files in ``mod_dir``."""
    mod_root = Path(mod_dir).resolve()
    if not mod_root.is_dir():
        raise FileNotFoundError(f"Mod directory does not exist: {mod_root}")

    scml_files = sorted(p for p in mod_root.rglob("*.scml") if p.is_file())
    xml_files = sorted(p for p in mod_root.rglob("*.xml") if p.is_file())
    png_files = sorted(p for p in mod_root.rglob("*.png") if p.is_file())

    issues: list[AssetIssue] = []
    png_summary: list[dict[str, Any]] = []

    for scml in scml_files:
        issues.extend(audit_scml_file(scml, mod_root))

    for xml in xml_files:
        issues.extend(audit_xml_file(xml, mod_root))

    for png in png_files:
        p_issues, p_meta = audit_png_file(png, mod_root)
        issues.extend(p_issues)
        png_summary.append(p_meta)

    issues.sort(key=lambda i: (SEVERITY_ORDER.get(i.severity, 9), i.file, i.code))
    counts = {
        "error": sum(1 for i in issues if i.severity == "error"),
        "warning": sum(1 for i in issues if i.severity == "warning"),
        "info": sum(1 for i in issues if i.severity == "info"),
    }

    return {
        "ok": counts["error"] == 0,
        "mod_dir": str(mod_root),
        "scanned": {
            "scml": len(scml_files),
            "xml": len(xml_files),
            "png": len(png_files),
        },
        "counts": counts,
        "png_details": png_summary,
        "issues": [i.to_dict() for i in issues],
    }


def _format_human_report(result: dict[str, Any]) -> str:
    s = result["scanned"]
    c = result["counts"]
    lines = [
        f"DST Asset Audit: {'PASS' if result['ok'] else 'FAIL'}",
        f"Mod: {result['mod_dir']}",
        f"Scanned: {s['scml']} .scml | {s['xml']} .xml | {s['png']} .png",
        f"Errors: {c['error']} | Warnings: {c['warning']} | Info: {c['info']}",
    ]
    for issue in result["issues"]:
        lines.append(
            f"  [{issue['severity'].upper()}] {issue['file']} ({issue['category']}) "
            f"{issue['code']} - {issue['message']}"
        )
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="DST Mod asset pipeline auditor (SCML/XML/PNG)")
    parser.add_argument("mod_dir", help="Path to DST mod directory")
    parser.add_argument("--json", action="store_true", help="Emit JSON output")
    args = parser.parse_args(argv)

    try:
        result = audit_mod_assets(args.mod_dir)
    except (FileNotFoundError, OSError, ImportError) as exc:
        result = {"ok": False, "status": "UNKNOWN", "code": "ENV_MISSING_MOD_FILES", "error": str(exc),
                  "hint": "Provide an existing, readable mod directory."}
        if args.json:
            print(json.dumps(result, ensure_ascii=False))
        else:
            print(f"DST Asset Audit: UNKNOWN\nError: {exc}\nHint: {result['hint']}", file=sys.stderr)
        return 2

    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(_format_human_report(result))

    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
