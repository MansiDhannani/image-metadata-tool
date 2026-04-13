#!/usr/bin/env python3
"""
Image Metadata Pipeline
-----------------------
Edit and embed metadata (EXIF, IPTC-style fields) into JPEG, PNG, and WEBP images.

Usage:
    python metadata_pipeline.py <image_path> [options]

Examples:
    # Set basic fields
    python metadata_pipeline.py photo.jpg --title "Sunset at Marina" --author "Priya S."

    # Set GPS coordinates
    python metadata_pipeline.py photo.jpg --lat 13.0827 --lon 80.2707 --alt 10

    # Full metadata update
    python metadata_pipeline.py photo.jpg \
        --title "My Photo" \
        --author "Your Name" \
        --description "A beautiful shot" \
        --copyright "© 2026 Your Name" \
        --keywords "travel,sunset,india" \
        --date "2026:04:11 18:30:00" \
        --rating 5 \
        --lat 13.0827 --lon 80.2707 \
        --output "output.jpg"

    # Read/view existing metadata
    python metadata_pipeline.py photo.jpg --read

    # Strip all metadata
    python metadata_pipeline.py photo.jpg --strip --output "clean.jpg"
"""

import argparse
import json
import os
import sys
from datetime import datetime
from pathlib import Path

try:
    from PIL import Image
    from PIL.PngImagePlugin import PngInfo
    import piexif
except ImportError:
    print("Missing libraries. Run:  pip install pillow piexif")
    sys.exit(1)

# Configure console for UTF-8 to handle emojis on Windows
if sys.stdout.encoding.lower() != 'utf-8':
    try:
        sys.stdout.reconfigure(encoding='utf-8')
    except (AttributeError, Exception):
        pass


# ── Helpers ────────────────────────────────────────────────────────────────────

def to_rational(value: float):
    """Convert a float to a (numerator, denominator) rational tuple."""
    d = 1_000_000
    return (int(abs(value) * d), d)

def deg_to_dms(decimal_deg: float):
    """Convert decimal degrees → degrees, minutes, seconds rationals."""
    d = int(decimal_deg)
    m_float = (decimal_deg - d) * 60
    m = int(m_float)
    s = (m_float - m) * 60
    return [to_rational(d), to_rational(m), to_rational(s)]

def read_metadata(path: str) -> dict:
    """Read and return all readable metadata from an image."""
    img = Image.open(path)
    info = {
        "file": os.path.basename(path),
        "format": img.format,
        "mode": img.mode,
        "size": f"{img.width} × {img.height} px",
        "file_size": f"{os.path.getsize(path) / 1024:.1f} KB",
    }

    raw_exif = img.info.get("exif")
    if not raw_exif:
        info["exif"] = "No EXIF data found"
        return info

    try:
        exif = piexif.load(raw_exif)
    except Exception:
        info["exif"] = "Could not parse EXIF"
        return info

    tag_map = {
        piexif.ImageIFD.ImageDescription: "Description",
        piexif.ImageIFD.Artist:           "Author/Artist",
        piexif.ImageIFD.Copyright:        "Copyright",
        piexif.ImageIFD.Software:         "Software",
        piexif.ImageIFD.Make:             "Camera Make",
        piexif.ImageIFD.Model:            "Camera Model",
        piexif.ImageIFD.XResolution:      "X Resolution",
        piexif.ImageIFD.YResolution:      "Y Resolution",
    }
    exif_tag_map = {
        piexif.ExifIFD.DateTimeOriginal:  "Date Taken",
        piexif.ExifIFD.UserComment:       "User Comment",
        piexif.ExifIFD.ISOSpeedRatings:   "ISO",
        piexif.ExifIFD.FNumber:           "F-Number",
        piexif.ExifIFD.ExposureTime:      "Exposure Time",
        piexif.ExifIFD.FocalLength:       "Focal Length",
        piexif.ExifIFD.LensMake:          "Lens Make",
        piexif.ExifIFD.LensModel:         "Lens Model",
    }

    exif_data = {}
    for tag, label in tag_map.items():
        val = exif.get("0th", {}).get(tag)
        if val:
            exif_data[label] = val.decode("utf-8", errors="replace") if isinstance(val, bytes) else str(val)

    for tag, label in exif_tag_map.items():
        val = exif.get("Exif", {}).get(tag)
        if val:
            if isinstance(val, bytes):
                # Handle EXIF UserComment which may have a prefix (e.g., b'UNICODE\x00...')
                if label == "User Comment" and val.startswith(b"UNICODE\x00"):
                    try:
                        decoded = val[8:].decode("utf-16le")
                    except UnicodeDecodeError:
                        decoded = val[8:].decode("utf-8", errors="replace")
                else:
                    decoded = val.decode("utf-8", errors="replace").strip("\x00")
                exif_data[label] = decoded
            elif isinstance(val, tuple) and len(val) == 2:
                exif_data[label] = f"{val[0]}/{val[1]}"
            else:
                exif_data[label] = str(val)

    gps = exif.get("GPS", {})
    if gps:
        def dms_to_dec(dms, ref):
            d, m, s = [x[0] / x[1] for x in dms]
            dec = d + m / 60 + s / 3600
            if ref in (b"S", b"W"):
                dec = -dec
            return round(dec, 6)
        try:
            lat = dms_to_dec(gps[piexif.GPSIFD.GPSLatitude],  gps.get(piexif.GPSIFD.GPSLatitudeRef,  b"N"))
            lon = dms_to_dec(gps[piexif.GPSIFD.GPSLongitude], gps.get(piexif.GPSIFD.GPSLongitudeRef, b"E"))
            exif_data["GPS Latitude"]  = str(lat)
            exif_data["GPS Longitude"] = str(lon)
        except Exception:
            pass

    info["exif"] = exif_data

    # Read PNG text chunks if applicable
    if img.format == "PNG":
        png_meta = {}
        for k, v in img.info.items():
            if isinstance(v, (str, bytes)) and k not in ("exif", "icc_profile", "dpi"):
                png_meta[k] = v if isinstance(v, str) else v.decode("utf-8", errors="ignore")
        if png_meta:
            info["png_text"] = png_meta

    return info


def write_metadata(path: str, output: str, args) -> None:
    """Write metadata fields into the image and save to output path."""
    img = Image.open(path)

    # Load existing EXIF or start fresh
    raw_exif = img.info.get("exif")
    try:
        exif = piexif.load(raw_exif) if raw_exif else {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}}
    except Exception:
        exif = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}}

    zeroth = exif.setdefault("0th", {})
    exif_ifd = exif.setdefault("Exif", {})
    gps_ifd = exif.setdefault("GPS", {})

    # ── Basic fields ────────────────────────────────────────────────────────────
    if args.title:
        zeroth[piexif.ImageIFD.ImageDescription] = args.title.encode("utf-8")
        zeroth[piexif.ImageIFD.XPTitle]          = args.title.encode("utf-16le")

    if args.author:
        zeroth[piexif.ImageIFD.Artist]   = args.author.encode("utf-8")
        zeroth[piexif.ImageIFD.XPAuthor] = args.author.encode("utf-16le")

    if args.copyright:
        zeroth[piexif.ImageIFD.Copyright] = args.copyright.encode("utf-8")

    if args.software:
        zeroth[piexif.ImageIFD.Software] = args.software.encode("utf-8")

    if args.make:
        zeroth[piexif.ImageIFD.Make] = args.make.encode("utf-8")

    if args.model:
        zeroth[piexif.ImageIFD.Model] = args.model.encode("utf-8")

    if hasattr(args, 'lens_make') and args.lens_make:
        exif_ifd[piexif.ExifIFD.LensMake] = args.lens_make.encode("utf-8")

    if hasattr(args, 'lens_model') and args.lens_model:
        exif_ifd[piexif.ExifIFD.LensModel] = args.lens_model.encode("utf-8")

    if args.description:
        exif_ifd[piexif.ExifIFD.UserComment] = (
            b"UNICODE\x00" + args.description.encode("utf-16le")
        )
        zeroth[piexif.ImageIFD.XPComment] = args.description.encode("utf-16le")

    if args.keywords:
        zeroth[piexif.ImageIFD.XPKeywords] = args.keywords.encode("utf-16le")

    if args.date:
        date_str = args.date  # expected: "YYYY:MM:DD HH:MM:SS"
        zeroth[piexif.ImageIFD.DateTime]         = date_str.encode("utf-8")
        exif_ifd[piexif.ExifIFD.DateTimeOriginal] = date_str.encode("utf-8")

    if args.rating is not None:
        rating = max(0, min(5, int(args.rating)))
        # Windows rating mapping: 0=unrated, 1=1★, 25=2★, 50=3★, 75=4★, 99=5★
        win_rating_map = {0: 0, 1: 1, 2: 25, 3: 50, 4: 75, 5: 99}
        zeroth[piexif.ImageIFD.Rating]           = rating
        zeroth[piexif.ImageIFD.RatingPercent]    = win_rating_map[rating]

    # ── GPS fields ──────────────────────────────────────────────────────────────
    if args.lat is not None and args.lon is not None:
        lat, lon = float(args.lat), float(args.lon)
        gps_ifd[piexif.GPSIFD.GPSLatitudeRef]   = b"N" if lat >= 0 else b"S"
        gps_ifd[piexif.GPSIFD.GPSLatitude]      = deg_to_dms(abs(lat))
        gps_ifd[piexif.GPSIFD.GPSLongitudeRef]  = b"E" if lon >= 0 else b"W"
        gps_ifd[piexif.GPSIFD.GPSLongitude]     = deg_to_dms(abs(lon))
        gps_ifd[piexif.GPSIFD.GPSMapDatum]      = b"WGS-84"
        if args.alt is not None:
            alt = float(args.alt)
            gps_ifd[piexif.GPSIFD.GPSAltitudeRef] = b"\x00" if alt >= 0 else b"\x01"
            gps_ifd[piexif.GPSIFD.GPSAltitude]    = to_rational(abs(alt))

    # ── Serialize & save ────────────────────────────────────────────────────────
    exif_bytes = piexif.dump(exif)
    out_path = output or path
    ext = Path(out_path).suffix.lower()
    
    # Determine format from extension or fallback to input format
    fmt_map = {".jpg": "JPEG", ".jpeg": "JPEG", ".png": "PNG", ".webp": "WEBP", ".tif": "TIFF", ".tiff": "TIFF"}
    fmt = fmt_map.get(ext, img.format or "JPEG")

    # Ensure output dir exists
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)

    if fmt == "JPEG":
        img.save(out_path, "JPEG", exif=exif_bytes, quality=95)
    elif fmt == "PNG" or out_path.lower().endswith(".png"):
        # PNG: embed via pnginfo
        from PIL.PngImagePlugin import PngInfo
        pnginfo = PngInfo()
        if args.title:       pnginfo.add_text("Title",       args.title)
        if args.author:      pnginfo.add_text("Author",      args.author)
        if args.description: pnginfo.add_text("Description", args.description)
        if args.copyright:   pnginfo.add_text("Copyright",   args.copyright)
        if args.keywords:    pnginfo.add_text("Keywords",    args.keywords)
        if args.date:        pnginfo.add_text("Creation Time", args.date)
        img.save(out_path, "PNG", pnginfo=pnginfo)
    elif fmt == "WEBP" or out_path.lower().endswith(".webp"):
        img.save(out_path, "WEBP", exif=exif_bytes, quality=95)
    else:
        img.save(out_path, exif=exif_bytes)

    print(f"✅  Saved: {out_path}")


def strip_metadata(path: str, output: str) -> None:
    """Remove all metadata from the image."""
    img = Image.open(path)
    data = img.getdata()
    clean = Image.new(img.mode, img.size)
    clean.putdata(data)
    out = output or path
    clean.save(out)
    print(f"✅  Stripped metadata → {out}")


def batch_apply(folder: str, args) -> None:
    """Apply the same metadata to all images in a folder."""
    exts = {".jpg", ".jpeg", ".png", ".webp", ".tiff", ".tif"}
    files = [f for f in Path(folder).iterdir() if f.suffix.lower() in exts]
    if not files:
        print("No image files found in folder.")
        return
    out_dir = Path(args.output) if args.output else Path(folder) / "output"
    out_dir.mkdir(exist_ok=True)
    for f in files:
        out = str(out_dir / f.name)
        args_copy = argparse.Namespace(**vars(args))
        args_copy.output = out
        write_metadata(str(f), out, args_copy)
    print(f"\n✅  Batch done — {len(files)} file(s) processed → {out_dir}")


# ── CLI ────────────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="Image Metadata Pipeline — read, write, or strip image metadata",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__
    )
    parser.add_argument("path", help="Image file or folder (for batch mode)")

    # Actions
    parser.add_argument("--read",  action="store_true", help="Read and print existing metadata")
    parser.add_argument("--strip", action="store_true", help="Strip all metadata from image")
    parser.add_argument("--batch", action="store_true", help="Apply metadata to all images in a folder")

    # Write fields
    parser.add_argument("--title",       help="Image title")
    parser.add_argument("--author",      help="Author / Artist name")
    parser.add_argument("--description", help="Image description / caption")
    parser.add_argument("--copyright",   help='Copyright notice e.g. "© 2026 Name"')
    parser.add_argument("--software",    help="Software used e.g. Lightroom")
    parser.add_argument("--keywords",    help="Comma-separated keywords e.g. travel,sunset")
    parser.add_argument("--date",        help='Date taken — format "YYYY:MM:DD HH:MM:SS"')
    parser.add_argument("--rating",      type=int, choices=range(6), metavar="0-5", help="Star rating 0–5")

    # GPS
    parser.add_argument("--lat", type=float, help="GPS latitude  (decimal degrees, e.g. 13.0827)")
    parser.add_argument("--lon", type=float, help="GPS longitude (decimal degrees, e.g. 80.2707)")
    parser.add_argument("--alt", type=float, help="GPS altitude in metres")

    # Device
    parser.add_argument("--make",       help="Camera Manufacturer (e.g., Apple, Canon)")
    parser.add_argument("--model",      help="Camera Model (e.g., iPhone 15 Pro, EOS R5)")
    parser.add_argument("--lens-make",  help="Lens Manufacturer")
    parser.add_argument("--lens-model", help="Lens Model")

    # Output
    parser.add_argument("--output", "-o", help="Output file (or folder for batch). Defaults to overwrite.")
    parser.add_argument("--json",   action="store_true", help="Print metadata as JSON (use with --read)")

    args = parser.parse_args()

    if not os.path.exists(args.path):
        print(f"❌  Path not found: {args.path}")
        sys.exit(1)

    # ── Read mode ──────────────────────────────────────────────────────────────
    if args.read:
        meta = read_metadata(args.path)
        if args.json:
            print(json.dumps(meta, indent=2, default=str))
        else:
            filename = meta.pop('file')
            term_width = 60
            
            print(f"\n\033[1m{'═'*term_width}\033[0m")
            print(f"  \033[1;36mIMAGE METADATA:\033[0m \033[1m{filename}\033[0m")
            print(f"\033[1m{'═'*term_width}\033[0m")
            
            # Print core info
            core_fields = ["format", "mode", "size", "file_size"]
            for field in core_fields:
                if field in meta:
                    val = meta.pop(field)
                    print(f"  \033[33m{field.replace('_', ' ').title():<18}\033[0m {val}")
            
            # Print nested data (EXIF, etc.)
            for section, data in meta.items():
                if not data: continue
                print(f"\n  \033[1;32m[{section.upper()}]\033[0m")
                print(f"  {'─'*(term_width-4)}")
                
                if isinstance(data, dict):
                    for k, v in data.items():
                        print(f"    \033[37m{k:<22}\033[0m {v}")
                else:
                    print(f"    {data}")
            
            print(f"\n\033[1m{'═'*term_width}\033[0m\n")
        return

    # ── Strip mode ────────────────────────────────────────────────────────────
    if args.strip:
        strip_metadata(args.path, args.output)
        return

    # ── Batch mode ────────────────────────────────────────────────────────────
    if args.batch or os.path.isdir(args.path):
        batch_apply(args.path, args)
        return

    # ── Single file write ─────────────────────────────────────────────────────
    has_write_field = any([
        args.title, args.author, args.description, args.copyright,
        args.software, args.keywords, args.date, args.rating is not None,
        args.lat is not None, args.lon is not None, args.output,
        args.make, args.model, args.lens_make, args.lens_model
    ])
    if not has_write_field:
        parser.print_help()
        return

    write_metadata(args.path, args.output or args.path, args)


if __name__ == "__main__":
    main()
