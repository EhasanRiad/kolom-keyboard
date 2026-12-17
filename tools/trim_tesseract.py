"""Trim the staged Tesseract bundle to its DLL dependency closure.

v2.1.7 installer-size work: staging copied EVERY *.dll from the
UB Mannheim install dir (ffmpeg, ICU, curl, training libs...),
which is what pushed the installer from ~73 MB to 178 MB.
tesseract.exe only needs the DLLs it actually imports
(transitively, including delay-load imports).  This script
walks the PE import tables with pefile, keeps that closure,
deletes the rest, and prints kept/removed sizes.

Safety: the workflow runs `tesseract.exe --version` right after
this and the bundled-OCR smoke test (light + dark images, hard
fail) later, so a wrongly trimmed DLL fails CI, never the user.
If pefile is unavailable or anything looks off, nothing is
deleted (fail soft, installer just stays big).

Usage: python tools/trim_tesseract.py <bundle-dir>
"""

import os
import sys


def dll_closure(bundle, pefile_module):
    """Lowercase filenames reachable from tesseract.exe imports."""
    by_lower = {}
    for name in os.listdir(bundle):
        if name.lower().endswith(".dll"):
            by_lower[name.lower()] = name
    keep = set()
    stack = ["tesseract.exe"]
    seen = set()
    while stack:
        current = stack.pop()
        if current.lower() in seen:
            continue
        seen.add(current.lower())
        path = os.path.join(bundle, current)
        if not os.path.isfile(path):
            continue
        try:
            pe = pefile_module.PE(path, fast_load=True)
            pe.parse_data_directories(directories=[
                pefile_module.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"],
                pefile_module.DIRECTORY_ENTRY[
                    "IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"],
            ])
        except Exception as exc:
            print(f"trim: cannot parse {current}: {exc}")
            return None
        imports = []
        for attr in ("DIRECTORY_ENTRY_IMPORT",
                     "DIRECTORY_ENTRY_DELAY_IMPORT"):
            for entry in getattr(pe, attr, []) or []:
                try:
                    imports.append(entry.dll.decode("utf-8", "replace"))
                except Exception:
                    continue
        pe.close()
        for dll in imports:
            low = dll.lower()
            if low in by_lower and low not in keep:
                keep.add(low)
                stack.append(by_lower[low])
            # api-ms-win-* and system DLLs are not in the bundle:
            # Windows provides them.
    return keep, by_lower


def main(argv):
    if len(argv) != 2:
        print(__doc__)
        return 2
    bundle = argv[1]
    exe = os.path.join(bundle, "tesseract.exe")
    if not os.path.isfile(exe):
        print(f"trim: {exe} missing, nothing done")
        return 0
    try:
        import pefile
    except ImportError:
        print("trim: pefile not installed, bundle kept whole")
        return 0
    result = dll_closure(bundle, pefile)
    if result is None:
        print("trim: closure failed, bundle kept whole")
        return 0
    keep, by_lower = result
    if not keep:
        print("trim: empty closure (suspicious), bundle kept whole")
        return 0
    kept_bytes = removed_bytes = 0
    for low, name in sorted(by_lower.items()):
        path = os.path.join(bundle, name)
        size = os.path.getsize(path)
        if low in keep:
            kept_bytes += size
            print(f"  keep   {name} {size / 1e6:.1f} MB")
        else:
            removed_bytes += size
            print(f"  remove {name} {size / 1e6:.1f} MB")
            os.unlink(path)
    print(f"trim: kept {kept_bytes / 1e6:.1f} MB of DLLs, "
          f"removed {removed_bytes / 1e6:.1f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
