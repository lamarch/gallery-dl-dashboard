#!/usr/bin/env python3
"""Delete the given Immich albums (by album ID), e.g. the ones the dashboard's
Immich tab lists as having an outdated name, so that
immich-folder-album-creator creates them again under the name from
.albumprops (it never renames an album: it finds albums by name).

Safety:
  * DRY RUN by default: prints each album's name and photo count. --write to
    delete.
  * Only the album IDs given on the command line; nothing else.
  * Deleting an album never deletes its photos (Immich removes the album and
    its shared links only).

The API key is read from a file (--api-key-file, chmod 600), never from the
command line. It needs album.read and album.delete.

Usage:
  python3 delete_immich_albums.py --url https://immich.example \\
      --api-key-file immich.key ALBUM_ID... [--write]
Standard library only.
"""
import argparse
import json
import os
import re
import stat
import sys
import urllib.error
import urllib.request

UUID = re.compile(r"^[0-9a-fA-F-]{36}$")


def read_key_file(path):
    try:
        st = os.stat(path)
    except OSError as e:
        sys.exit(f"cannot read the API key file: {e.strerror}")
    if os.name == "posix" and st.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        sys.exit(f"{path} can be read by other users: run  chmod 600 {path}  first")
    with open(path, encoding="utf-8") as fh:
        key = fh.read().strip()
    if not key or any(c.isspace() for c in key):
        sys.exit(f"{path} must contain the API key only")
    return key


def call(base, key, method, path):
    req = urllib.request.Request(base + path, method=method,
                                 headers={"x-api-key": key, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=30) as r:
        raw = r.read()
        return json.loads(raw) if raw else None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Delete Immich albums by ID (photos are kept). Dry run unless --write.")
    ap.add_argument("--url", default=os.environ.get("IMMICH_URL"), help="Immich URL (or IMMICH_URL)")
    ap.add_argument("--api-key-file", required=True, help="file holding the API key (chmod 600)")
    ap.add_argument("--write", action="store_true", help="really delete")
    ap.add_argument("ids", nargs="+", metavar="ALBUM_ID")
    args = ap.parse_args(argv)
    if not args.url:
        sys.exit("set --url (or IMMICH_URL)")
    bad = [i for i in args.ids if not UUID.match(i)]
    if bad:
        sys.exit(f"not an album ID: {' '.join(bad)}")
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    base = args.url.rstrip("/") + "/api"
    key = read_key_file(args.api_key_file)
    done = failed = 0
    for aid in dict.fromkeys(args.ids):
        try:
            a = call(base, key, "GET", f"/albums/{aid}") or {}
        except urllib.error.HTTPError as e:
            print(f"skip     {aid}  Immich answered {e.code} (already deleted?)")
            continue
        except urllib.error.URLError as e:
            sys.exit(f"cannot reach Immich: {e.reason}")
        label = f"“{a.get('albumName')}” ({a.get('assetCount', '?')} photos)"
        if not args.write:
            print(f"would delete {label}")
            continue
        try:
            call(base, key, "DELETE", f"/albums/{aid}")
            print(f"deleted  {label}")
            done += 1
        except urllib.error.HTTPError as e:
            print(f"FAILED   {label}: Immich answered {e.code}"
                  + (" (not the owner, or the key lacks album.delete)" if e.code in (401, 403) else ""))
            failed += 1
    if not args.write:
        print("DRY RUN: nothing deleted. Re-run with --write to delete (photos are kept).")
    else:
        print(f"deleted {done} album(s), {failed} failed. Now let immich-folder-album-creator run: "
              f"it creates them again under their .albumprops name.")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
