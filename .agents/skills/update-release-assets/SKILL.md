---
name: update-release-assets
description: Change a file under third_party/, an upstream pin or an upstream patch without breaking the provenance checks — checksums, PROVENANCE notes and pin tables.
---

# Change a release asset

Files under `third_party/` ship in the release and are checksummed in
`dependencies/ASSETS.json`. Upstream checkouts in `dependencies/` are downloads: never edit
them in place.

## A derived runner or a patch

1. Edit the file under `third_party/`. To change upstream behaviour, edit or add a diff in
   `third_party/patches/` instead of touching `dependencies/<repo>/`; setup applies the
   patches listed in `harness2/install.py`.
2. Recompute the checksum of each file you changed and replace its value in
   `dependencies/ASSETS.json`: `sha256sum third_party/<path>`. Add an entry for a new
   shipped file and remove the entry of a deleted one. Keep the keys sorted as they are.
3. If the change alters what was derived from upstream, update that runner's
   `PROVENANCE.md`; describe a new patch in `dependencies/PINNED.md`.
4. Run `python3 scripts/check_provenance.py`; it must print `PASS`.

## An upstream pin or tool version

1. Change it in `harness2/config.py` (`DEPENDENCY_PINS`, `CODEX_VERSION`), the single
   authority.
2. Mirror it in `dependencies/PINNED.md`.
3. Check that every patch for that repository still applies to the new commit; a pin whose
   patch no longer applies fails `harness2-check`.

Finish with the `verify-change` skill. Never update a checksum to silence the check without
knowing which edit changed the file.
