"""Build custom_seed.json from a saved-messages file.

Usage:
    python tools/import_custom.py INPUT.json [OUTPUT.json]
    python tools/import_custom.py INPUT.tsv  [OUTPUT.json]

OUTPUT defaults to custom_seed.json in the repo root -- the file the
app seeds from on first run (and the one PyInstaller bundles), so
dropping the owner's ~172 iDesk saved messages in is: convert, then
build.  Nothing else to edit.

Accepted INPUT shapes:
  * JSON {"entries": [{"name": "...", "text": "..."}, ...]}
    (the app's own export format)
  * JSON [{"name": "...", "text": "..."}, ...]
  * JSON {"নাম": "পুরো মেসেজ", ...}          (name -> text mapping)
  * TSV, one entry per line:  নাম<TAB>মেসেজ
    Inside the message, the two characters \\n mean a line break
    and \\t a tab, so multi-line messages fit on one TSV line.

Duplicate names keep the last text; rows without a name or text are
skipped and reported.  Exit code is non-zero if nothing valid was
found, so a bad drop-in fails loudly instead of seeding examples.
"""

import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from custom import export_payload, parse_entries  # noqa: E402


def read_input(path):
    with open(path, encoding="utf-8-sig") as fh:
        raw = fh.read()
    if path.lower().endswith(".tsv") or path.lower().endswith(".txt"):
        rows = []
        for line in raw.splitlines():
            if not line.strip() or "\t" not in line:
                continue
            name, text = line.split("\t", 1)
            text = text.replace("\\n", "\n").replace("\\t", "\t")
            rows.append({"name": name, "text": text})
        return rows
    return json.loads(raw)


def main(argv):
    if len(argv) not in (2, 3):
        print(__doc__)
        return 2
    src = argv[1]
    dst = argv[2] if len(argv) == 3 else os.path.join(
        os.path.dirname(__file__), "..", "custom_seed.json")
    entries = parse_entries(read_input(src))
    if not entries:
        print(f"no valid entries in {src} (need name + text per entry)")
        return 1
    with open(dst, "w", encoding="utf-8") as fh:
        json.dump(export_payload(entries), fh,
                  ensure_ascii=False, indent=2)
        fh.write("\n")
    print(f"{len(entries)} entries -> {os.path.normpath(dst)}")
    for entry in entries[:5]:
        first = entry["text"].split("\n")[0][:60]
        print(f"  {entry['name']}: {first}")
    if len(entries) > 5:
        print(f"  ... and {len(entries) - 5} more")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
