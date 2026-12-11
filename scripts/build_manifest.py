#!/usr/bin/env python3
"""Build the file manifest of a PrestaShop module zip.

A module zip holds one top-level folder named after the module ("ps_facetedsearch/...").
The manifest lists every file of that folder (paths relative to it): {"path": [sha1, size]}.
The version is read from the module itself (main class, then config.xml), as a shop would.

Usage: build_manifest.py ZIP OUT.json.gz [--module NAME]
Stdlib only.
"""
import argparse
import gzip
import hashlib
import json
import os
import re
import sys
import zipfile

CHUNK = 1024 * 1024
NAME_RX = re.compile(r"^[A-Za-z0-9_-]+$")
# entries added by archivers, not part of the module
JUNK_RX = re.compile(r"(^|/)(__MACOSX|\.DS_Store|Thumbs\.db)(/|$)")


class BadZip(Exception):
    """The zip is not a usable module zip (the reason is kept in the index, the zip is not retried)."""


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(CHUNK), b""):
            h.update(block)
    return h.hexdigest()


def norm(name):
    return re.sub(r"/+", "/", name.replace("\\", "/")).lstrip("/")


def module_folder(zf):
    tops = set()
    for n in zf.namelist():
        n = norm(n)
        if not n or JUNK_RX.search(n):
            continue
        tops.add(n.split("/", 1)[0] if "/" in n else "")
    if len(tops) != 1 or "" in tops:
        raise BadZip("not one top-level folder: %s" % sorted(tops)[:5])
    name = tops.pop()
    if not NAME_RX.match(name):
        raise BadZip("bad module folder name: %r" % name)
    return name


def read_text(zf, names, path):
    if path not in names:
        return None
    return zf.read(names[path]).decode("utf-8", "replace")


def detect_version(zf, module):
    """Version of the module: $this->version = '...' in the main class, its VERSION constant, or config.xml."""
    names = {norm(n): n for n in zf.namelist()}
    main = read_text(zf, names, "%s/%s.php" % (module, module))
    if main:
        m = re.search(r"\$this->version\s*=\s*['\"]([^'\"]+)['\"]", main)
        if m:
            return m.group(1).strip()
        m = re.search(r"const\s+VERSION\s*=\s*['\"]([^'\"]+)['\"]", main)
        if m:
            return m.group(1).strip()
    xml = read_text(zf, names, "%s/config.xml" % module)
    if xml:
        m = re.search(r"<version>\s*(?:<!\[CDATA\[)?\s*([^\]<\s]+)", xml)
        if m:
            return m.group(1).strip()
    return None


OPEN_LICENCE_RX = re.compile(
    r"\b(AFL|Academic Free|OSL|Open Software Licen[cs]e|MIT|L?GPL(?:-?v?[0-9.]+)?|(?:Lesser |Library )?General Public Licen[cs]e"
    r"|Apache|BSD|MPL|Mozilla Public|EUPL|European Union Public|joinup\.ec\.europa\.eu/software/page/eupl)\b", re.I)


def detect_licence(zf, module):
    """Licence of the module: @license of its main class, else the first lines of a LICENSE file."""
    names = {norm(n): n for n in zf.namelist()}
    found = []
    main = read_text(zf, names, "%s/%s.php" % (module, module))
    if main:
        m = re.search(r"@license\s+(.+)", main[:20000])
        if m:
            found.append(m.group(1).strip()[:200])
    # a LICENSE file too: "@license see file LICENSE.txt", or a header that names no licence
    for f in ("LICENSE", "LICENSE.md", "LICENSE.txt", "license.txt", "Licence.txt", "LICENSE.TXT", "COPYING"):
        text = read_text(zf, names, "%s/%s" % (module, f))
        if text:
            found.append(" ".join(text.split()[:30])[:200])
            break
    for lic in found:
        if is_open(lic):
            return lic
    return found[0] if found else None


def is_open(licence):
    return bool(licence and OPEN_LICENCE_RX.search(licence))


def build(zip_path, module=None, source=None, source_url=None):
    try:
        zf = zipfile.ZipFile(zip_path)
    except zipfile.BadZipFile as e:
        raise BadZip("not a zip: %s" % e)
    with zf:
        name = module_folder(zf)
        if module and name != module:
            raise BadZip("folder %r is not the module %r" % (name, module))
        version = detect_version(zf, name)
        if not version:
            raise BadZip("version not found in the module")
        licence = detect_licence(zf, name)
        if not is_open(licence):
            # this repository is public: only modules that may be redistributed
            raise BadZip("licence not open or not found: %s" % (licence or "none"))
        files = {}
        prefix = name + "/"
        for info in zf.infolist():
            path = norm(info.filename)
            if path.endswith("/") or JUNK_RX.search(path) or not path.startswith(prefix):
                continue
            rel = path[len(prefix):]
            if not rel:
                continue
            h = hashlib.sha1()
            with zf.open(info) as f:
                for block in iter(lambda: f.read(CHUNK), b""):
                    h.update(block)
            files[rel] = [h.hexdigest(), info.file_size]
    if not files:
        raise BadZip("empty module")
    return {
        "format": 1,
        "module": name,
        "version": version,
        "source": source,
        "source_url": source_url,
        "licence": licence,
        "zip_sha256": sha256_file(zip_path),
        "zip_size": os.path.getsize(zip_path),
        "file_count": len(files),
        "total_size": sum(v[1] for v in files.values()),
        "files": dict(sorted(files.items())),
    }


def write_manifest(manifest, out_path):
    data = json.dumps(manifest, separators=(",", ":")).encode("utf-8")
    with gzip.GzipFile(out_path, "wb", mtime=0) as f:
        f.write(data)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("zip")
    ap.add_argument("out")
    ap.add_argument("--module")
    a = ap.parse_args()
    m = build(a.zip, a.module)
    write_manifest(m, a.out)
    print("%s: %s %s, %d files" % (a.out, m["module"], m["version"], m["file_count"]), file=sys.stderr)


if __name__ == "__main__":
    main()
