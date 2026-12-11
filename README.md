# PrestaShop module manifests

Untouched copies of the zips of the free PrestaShop modules (official modules and the free modules that
PrestaShop Addons offers to every shop) and the file manifest of each version: every file of the module
with its SHA-1 and size.

They let a tool tell which files of an installed module are those of its official version, and fetch
that exact version again later (for instance to rebuild a shop from a differential backup).
Companion of [prestashop-release-manifests](https://github.com/librasoft-fr/prestashop-release-manifests).

## Content

- `index.json`: every module and every version, with the URLs and SHA-256 of their two assets.
- One GitHub release per module (tag = module name), with two assets per version:
  - `<module>-<version>.zip`: the zip as published, byte for byte (check `zip.sha256`);
  - `manifest-<module>-<version>.json.gz`: the manifest.

A version can have several zips (Addons gives a different build per PrestaShop branch): the extra ones
are named `<module>-<version>-<sha256 prefix>.zip`.

## Sources

| Source | What | History |
|---|---|---|
| PrestaShop Addons (`api.addons.prestashop.com`, list `native`) | free modules offered to a shop, asked for PrestaShop 1.6.1.24, 1.7.8.11, 8.2.0 and 9.0.0 | current version only: kept from the first run on |
| GitHub releases of `PrestaShop` and `PrestaShopCorp` | repositories `ps_*` and the modules known from Addons, releases with a `<module>.zip` asset | full |

Paid modules and modules of other authors are not here.

## index.json

```json
{"format": 1, "repository": "librasoft-fr/prestashop-module-manifests", "updated_at": "...",
 "modules": {
  "ps_facetedsearch": [{"version": "5.1.0", "sources": ["github", "addons"], "upstream_url": "...",
    "published_at": "...", "file_count": 412, "total_size": 2345678, "addons_ps": ["8.2.0", "9.0.0"],
    "zip": {"name": "ps_facetedsearch-5.1.0.zip", "url": "...", "size": 123, "sha256": "..."},
    "manifest": {"name": "manifest-ps_facetedsearch-5.1.0.json.gz", "url": "...", "size": 12, "sha256": "..."}}]
 },
 "seen": {"addons|ps_facetedsearch|5.1.0": "ok ps_facetedsearch 5.1.0 0123456789ab"}}
```

`version` is the version written in the module (main class, its `VERSION` constant, or `config.xml`), as a
shop reads it; `declared` is added when the source announced another one. `seen` records every
(source, module, version) already handled, used or rejected (with the reason), so it is not downloaded again.

## Manifest format

```json
{"format": 1, "module": "ps_facetedsearch", "version": "5.1.0", "source": "github", "source_url": "...",
 "zip_sha256": "...", "zip_size": 123, "file_count": 412, "total_size": 2345678,
 "files": {"ps_facetedsearch.php": ["<sha1>", 12345]}}
```

Paths are relative to the module folder (`modules/<module>/` in a shop).

## Updates

`.github/workflows/sync.yml` runs every day at 05:47 UTC (and by hand, with a limit, a list of modules or one
source): it downloads what is new, checks it (one folder named after the module, version found), builds the
manifest, uploads both assets and commits `index.json`. Only open licences are mirrored (AFL, OSL, MIT, GPL/LGPL,
Apache, BSD, MPL, EUPL: `@license` of the main class, else the LICENSE file); the others are noted as rejected in
`seen` (the input `retry_rejected` processes them again after a change of these rules). When two runs push at the
same time, their indexes are merged (`scripts/merge_index.py`) instead of failing.

## Licences

Scripts: MIT. The modules keep the licence of their authors (mostly AFL-3.0 / MIT / Academic Free License);
the zips are not modified.
