#!/usr/bin/env python3
"""Merges two index.json (this run's and the one pushed meanwhile by another run), written as sync.py writes it:
module versions united by zip SHA-256 (sources and PrestaShop branches put together), "seen" united ("ok" or "dup"
wins over "rejected").

    python scripts/merge_index.py OURS THEIRS   (writes index.json)
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sync  # noqa: E402


def merge(ours, theirs):
    out = {"format": 1, "modules": {}, "seen": dict(theirs.get("seen", {}))}
    for k, v in ours.get("seen", {}).items():
        if k not in out["seen"] or out["seen"][k].startswith("rejected"):
            out["seen"][k] = v
    for src in (theirs, ours):
        for name, entries in src.get("modules", {}).items():
            dest = out["modules"].setdefault(name, [])
            for e in entries:
                same = [d for d in dest if d["zip"]["sha256"] == e["zip"]["sha256"]]
                if not same:
                    dest.append(json.loads(json.dumps(e)))
                    continue
                d = same[0]
                for key in ("sources", "addons_ps"):
                    for x in e.get(key, []):
                        if x not in d.setdefault(key, []):
                            d[key].append(x)
    return out


def main():
    with open(sys.argv[1]) as f:
        ours = json.load(f)
    with open(sys.argv[2]) as f:
        theirs = json.load(f)
    sync.save_index(merge(ours, theirs), theirs.get("repository") or ours.get("repository"))


if __name__ == "__main__":
    main()
