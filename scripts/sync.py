#!/usr/bin/env python3
"""Mirror free PrestaShop modules and publish the file manifest of each version.

Sources:
  - PrestaShop Addons, list of the "native" (free, official and partner) modules offered to a shop:
    one list per PrestaShop version in ADDONS_PS_VERSIONS; it only gives the current version of each
    module, so a daily run keeps every version as it comes out;
  - GitHub releases of the PrestaShop and PrestaShopCorp organisations that carry the module zip
    (full history of the "ps_*" modules).

For every (source, module, version) not seen yet:
  1. download the zip;
  2. check it (one folder named after the module, version read in the module) and build its manifest;
  3. upload <module>-<version>.zip and manifest-<module>-<version>.json.gz to the release "<module>"
     of this repository (created when missing);
  4. record it in index.json. What could not be used is recorded too ("seen") and not retried.

Env: GITHUB_TOKEN, GITHUB_REPOSITORY (owner/name).
Usage: sync.py [--limit N] [--only MODULE ...] [--source all|addons|github] [--dry-run]
Stdlib only.
"""
import argparse
import datetime
import json
import os
import re
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import build_manifest  # noqa: E402

ADDONS_API = "https://api.addons.prestashop.com/"
# one PrestaShop version per branch: Addons answers with the module versions made for it
ADDONS_PS_VERSIONS = ["1.6.1.24", "1.7.8.11", "8.2.0", "9.0.0"]
GITHUB_ORGS = ["PrestaShop", "PrestaShopCorp"]
API = "https://api.github.com"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INDEX_PATH = os.path.join(ROOT, "index.json")
UNSTABLE = re.compile(r"(alpha|beta|rc|dev)", re.I)
USER_AGENT = "prestashop-module-manifests-sync"


def log(msg):
    print(msg, flush=True)


def now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0).strftime("%Y-%m-%dT%H:%M:%SZ")


def vkey(v):
    """Sort key of a version string ("1.10.2" after "1.9")."""
    return [(0, int(p), "") if p.isdigit() else (1, 0, p) for p in re.split(r"[.\-+_]", str(v))]


def http(url, data=None, method=None, headers=None, token=None, retries=4, timeout=300):
    hdrs = {"User-Agent": USER_AGENT}
    if token:
        hdrs["Authorization"] = "Bearer " + token
        hdrs["Accept"] = "application/vnd.github+json"
    hdrs.update(headers or {})
    err = None
    for attempt in range(retries):
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            if e.code < 500 and e.code != 429:
                return e.code, e.read()
            err = e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            err = e
        time.sleep(5 * (attempt + 1))
    raise RuntimeError("HTTP failure on %s: %s" % (url, err))


def download(url, dest, token=None):
    hdrs = {"User-Agent": USER_AGENT}
    if token:
        hdrs["Authorization"] = "Bearer " + token
        hdrs["Accept"] = "application/octet-stream"
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers=hdrs)
            with urllib.request.urlopen(req, timeout=600) as r, open(dest, "wb") as f:
                while True:
                    block = r.read(1024 * 1024)
                    if not block:
                        break
                    f.write(block)
            return
        except urllib.error.HTTPError as e:
            if e.code in (403, 404, 410):
                raise build_manifest.BadZip("download refused: HTTP %s" % e.code)
            log("  download retry %d: %s" % (attempt + 1, e))
        except Exception as e:  # noqa: BLE001
            log("  download retry %d: %s" % (attempt + 1, e))
        time.sleep(10 * (attempt + 1))
    raise RuntimeError("download failed: " + url)


# ------------------------------------------------------------------- sources

def addons_candidates():
    """Current version of every native module, for each PrestaShop branch."""
    out = []
    for psv in ADDONS_PS_VERSIONS:
        q = urllib.parse.urlencode({"format": "json", "iso_lang": "en", "iso_code": "FR", "version": psv,
                                    "method": "listing", "action": "native"})
        status, body = http(ADDONS_API + "?" + q)
        if status != 200:
            log("addons %s: HTTP %s (skipped)" % (psv, status))
            continue
        try:
            mods = json.loads(body).get("modules", [])
        except ValueError:
            log("addons %s: not JSON (skipped)" % psv)
            continue
        for m in mods:
            name, version = m.get("name", ""), str(m.get("version", ""))
            if m.get("product_type", "module") != "module" or not build_manifest.NAME_RX.match(name) or not version:
                continue
            prices = m.get("price") or {}
            if isinstance(prices, dict) and any(float(p or 0) > 0 for p in prices.values()):
                continue
            q = urllib.parse.urlencode({"method": "module", "id_module": m.get("id"), "version": psv})
            compat = m.get("compatibility") if isinstance(m.get("compatibility"), dict) else None
            out.append({"source": "addons", "module": name, "declared": version, "url": ADDONS_API + "?" + q,
                        "published_at": None, "addons_ps": psv, "addons_id": str(m.get("id")),
                        "compat": {"from": compat.get("from"), "to": compat.get("to")} if compat else None})
        log("addons %s: %d modules" % (psv, len(mods)))
    return out


def github_candidates(token, known_names):
    """Releases of the module repositories (ps_* or a module known from Addons) that carry the module zip."""
    repos = []
    for org in GITHUB_ORGS:
        page = 1
        while True:
            status, body = http("%s/orgs/%s/repos?per_page=100&type=public&page=%d" % (API, org, page), token=token)
            if status != 200:
                log("github %s repos: HTTP %s (skipped)" % (org, status))
                break
            batch = json.loads(body)
            if not batch:
                break
            for r in batch:
                if not r.get("fork") and (r["name"].startswith("ps_") or r["name"] in known_names):
                    repos.append(r["full_name"])
            page += 1
    out = []
    for full in sorted(set(repos)):
        repo = full.split("/", 1)[1]
        page = 1
        while True:
            status, body = http("%s/repos/%s/releases?per_page=100&page=%d" % (API, full, page), token=token)
            if status != 200:
                break
            rels = json.loads(body)
            if not rels:
                break
            for r in rels:
                tag = r["tag_name"]
                if r["draft"] or r["prerelease"] or UNSTABLE.search(tag):
                    continue
                zips = [a for a in r["assets"] if a["name"] == repo + ".zip"]
                if not zips:
                    continue
                out.append({"source": "github", "module": repo, "declared": re.sub(r"^v", "", tag),
                            "url": zips[0]["browser_download_url"], "published_at": r.get("published_at"),
                            "repo": full, "compat": None})
            page += 1
    log("github: %d module repositories, %d releases with a zip" % (len(set(repos)), len(out)))
    return out


# ------------------------------------------------------------ our repository

def load_index():
    if os.path.exists(INDEX_PATH):
        with open(INDEX_PATH) as f:
            return json.load(f)
    return {"format": 1, "modules": {}, "seen": {}}


def save_index(index, repo):
    """One line per module and per "seen" key: small diffs, and the file stays readable."""
    index["repository"] = repo
    index["updated_at"] = now()
    mods = {k: sorted(v, key=lambda e: vkey(e["version"])) for k, v in sorted(index["modules"].items())}
    lines = ['{"format": 1, "repository": %s, "updated_at": %s,' % (json.dumps(repo), json.dumps(index["updated_at"])),
             ' "modules": {']
    lines.append(",\n".join("  %s: %s" % (json.dumps(k), json.dumps(v, separators=(",", ":"))) for k, v in mods.items()))
    lines.append(' },\n "seen": {')
    lines.append(",\n".join("  %s: %s" % (json.dumps(k), json.dumps(v)) for k, v in sorted(index["seen"].items())))
    lines.append(" }\n}\n")
    tmp = INDEX_PATH + ".tmp"
    with open(tmp, "w") as f:
        f.write("\n".join(lines))
    os.replace(tmp, INDEX_PATH)


def seen_key(c):
    return "%s|%s|%s" % (c["source"], c["module"], c["declared"])


def existing_releases(repo, token):
    out, page = {}, 1
    while True:
        status, body = http("%s/repos/%s/releases?per_page=100&page=%d" % (API, repo, page), token=token)
        if status != 200:
            raise RuntimeError("own releases: HTTP %s" % status)
        rels = json.loads(body)
        if not rels:
            return out
        for r in rels:
            out[r["tag_name"]] = r
        page += 1


def get_release(module, repo, token, releases):
    release = releases.get(module)
    if release is not None:
        return release
    notes = ("Untouched copies of the zips of the PrestaShop module `%s` and the file manifest of each version.\n\n"
             "The module is distributed by its authors under its own licence; these copies are not modified." % module)
    payload = json.dumps({"tag_name": module, "name": "Module " + module, "body": notes,
                          "make_latest": "false"}).encode()
    status, body = http("%s/repos/%s/releases" % (API, repo), data=payload, method="POST", token=token,
                        headers={"Content-Type": "application/json"})
    if status != 201:
        raise RuntimeError("create release %s: HTTP %s %s" % (module, status, body[:300]))
    release = json.loads(body)
    release.setdefault("assets", [])
    releases[module] = release
    return release


def upload_asset(release, path, name, content_type, token):
    for a in list(release.get("assets", [])):
        if a["name"] == name:
            if a.get("state") == "uploaded":
                return a
            http(a["url"], method="DELETE", token=token)  # partial upload of an earlier run
            release["assets"].remove(a)
    upload_url = release["upload_url"].split("{")[0]
    with open(path, "rb") as f:
        data = f.read()
    status, body = http("%s?name=%s" % (upload_url, urllib.parse.quote(name)), data=data, method="POST", token=token,
                        headers={"Content-Type": content_type, "Content-Length": str(len(data))})
    if status != 201:
        raise RuntimeError("upload %s: HTTP %s %s" % (name, status, body[:300]))
    asset = json.loads(body)
    release.setdefault("assets", []).append(asset)
    return asset


def safe(v):
    return re.sub(r"[^A-Za-z0-9._-]", "_", v)


def process(c, index, repo, token, releases):
    tmp = tempfile.mkdtemp(prefix="modsync-")
    zip_path = os.path.join(tmp, "module.zip")
    man_path = os.path.join(tmp, "manifest.json.gz")
    try:
        log("[%s %s %s] download %s" % (c["source"], c["module"], c["declared"], c["url"]))
        download(c["url"], zip_path, token if c["source"] == "github" else None)
        # Addons: the zip must be the asked module; GitHub: the repository may be named otherwise
        m = build_manifest.build(zip_path, c["module"] if c["source"] == "addons" else None, c["source"], c["url"])
        name, version, sha = m["module"], m["version"], m["zip_sha256"]
        entries = index["modules"].setdefault(name, [])
        same = [e for e in entries if e["zip"]["sha256"] == sha]
        if same:
            e = same[0]
            if c["source"] not in e["sources"]:
                e["sources"].append(c["source"])
            if c.get("addons_ps") and c["addons_ps"] not in e.get("addons_ps", []):
                e.setdefault("addons_ps", []).append(c["addons_ps"])
            log("  same zip as %s %s already indexed" % (name, e["version"]))
            return "dup %s %s" % (name, e["version"])
        base = "%s-%s" % (name, safe(version))
        release = get_release(name, repo, token, releases)
        # an asset of that name that is not this zip (another build of the version, for another PrestaShop
        # branch, or a zip changed upstream): the name gets the start of the SHA-256. The same zip, uploaded by a
        # run whose index was not saved, is used again.
        other = [a for a in release.get("assets", []) if a["name"] == base + ".zip" and a.get("state") == "uploaded"
                 and a.get("size") != m["zip_size"]]
        if other or any(e["version"] == version for e in entries):
            base += "-" + sha[:8]
        build_manifest.write_manifest(m, man_path)
        zip_asset = upload_asset(release, zip_path, base + ".zip", "application/zip", token)
        man_asset = upload_asset(release, man_path, "manifest-%s.json.gz" % base, "application/gzip", token)
        entry = {
            "version": version,
            "sources": [c["source"]],
            "upstream_url": c["url"] if c["source"] == "github" else None,
            "published_at": c.get("published_at") or now(),
            "licence": m["licence"],
            "file_count": m["file_count"],
            "total_size": m["total_size"],
            "zip": {"name": zip_asset["name"], "url": zip_asset["browser_download_url"],
                    "size": m["zip_size"], "sha256": sha},
            "manifest": {"name": man_asset["name"], "url": man_asset["browser_download_url"],
                         "size": man_asset["size"], "sha256": build_manifest.sha256_file(man_path)},
        }
        if version != c["declared"]:
            entry["declared"] = c["declared"]
        if c.get("addons_ps"):
            entry["addons_ps"] = [c["addons_ps"]]
        if c.get("compat"):
            entry["compat"] = c["compat"]
        entries.append(entry)
        log("  %s %s: %d files, zip %d bytes" % (name, version, m["file_count"], m["zip_size"]))
        return "ok %s %s %s" % (name, version, sha[:12])
    finally:
        for p in (zip_path, man_path):
            if os.path.exists(p):
                os.remove(p)
        os.rmdir(tmp)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--limit", type=int, default=0, help="max downloads in this run (0 = all)")
    ap.add_argument("--only", nargs="*", help="only these modules")
    ap.add_argument("--source", default="all", choices=["all", "addons", "github"])
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--retry-rejected", action="store_true", help="process again the versions rejected for their licence")
    a = ap.parse_args()

    token = os.environ.get("GITHUB_TOKEN")
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not token or not repo:
        raise SystemExit("GITHUB_TOKEN and GITHUB_REPOSITORY are required")

    index = load_index()
    if a.retry_rejected:
        again = [k for k, v in index["seen"].items() if v.startswith("rejected: licence")]
        for k in again:
            del index["seen"][k]
        log("versions rejected for their licence, processed again: %d" % len(again))
    cands = addons_candidates() if a.source in ("all", "addons") else []
    if a.source in ("all", "github"):
        known = {c["module"] for c in cands} | set(index["modules"])
        cands += github_candidates(token, known)

    # the same module version listed for several PrestaShop branches: one download, the branches are noted
    todo, keys = [], set()
    for c in cands:
        k = seen_key(c)
        if a.only and c["module"] not in a.only:
            continue
        if k in index["seen"]:
            for e in index["modules"].get(c["module"], []):
                if c.get("addons_ps") and e["version"] == c["declared"] and c["addons_ps"] not in e.get("addons_ps", []):
                    e.setdefault("addons_ps", []).append(c["addons_ps"])
            continue
        if k in keys:
            continue
        keys.add(k)
        todo.append(c)
    # GitHub history first by version, so that the oldest come first in the index
    todo.sort(key=lambda c: (c["source"] != "addons", c["module"], vkey(c["declared"])))
    if a.limit:
        todo = todo[:a.limit]
    log("candidates: %d, already seen: %d, to process now: %d" % (len(cands), len(index["seen"]), len(todo)))
    if a.dry_run:
        for c in todo:
            log("  %-7s %-40s %s" % (c["source"], c["module"], c["declared"]))
        return

    releases = existing_releases(repo, token)
    failures = []
    for c in todo:
        k = seen_key(c)
        try:
            index["seen"][k] = process(c, index, repo, token, releases)
        except build_manifest.BadZip as e:
            log("  rejected: %s" % e)
            index["seen"][k] = "rejected: %s" % e
        except Exception as e:  # noqa: BLE001
            log("  FAILED (retried next run): %s" % e)
            failures.append(k)
        save_index(index, repo)  # after each module: a crash keeps what is done
    save_index(index, repo)
    if failures:
        log("failed: " + ", ".join(failures))
        sys.exit(1)


if __name__ == "__main__":
    main()
