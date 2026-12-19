#!/usr/bin/env python3
"""Merge the folders of an album that gallery-dl split in two (or more).

gallery-dl names an album's folder "<title> (<set_id>)". When the title it
reads changes between two passes (a Facebook rename, or a title bug fixed in
a newer gallery-dl), the next pass writes into a new folder: the album is
split. This moves the photos (and their .json) of every other folder into one.

Safety:
  * DRY RUN by default: prints the plan. --write to move.
  * Never overwrites: a file whose name exists in both folders stays where
    it is and is reported, saying whether both copies are identical.
    --remove-identical deletes the extra copy when it is byte-identical.
  * Only moves files (rename on the same disk: dates and owners are kept);
    never touches the photos' content. Unfinished ".part" files stay.
  * Refuses while gallery-dl seems to be writing into one of the folders
    (a file changed in the last 2 minutes): stop it first (or --force).
  * The emptied folder is removed only when nothing is left in it but an
    .albumprops written by tools/apply_albumprops.py.

Which folder is kept: the one gallery-dl wrote into last (it keeps writing
there), unless --into names another one.

In Immich, a moved photo is a new asset (assets are identified by their
path): rescan the library, then "Remove offline files"; faces or favorites
set on the moved photos are lost. The download archive is not affected.

Usage:
  python3 merge_split_album.py --root ./downloads/facebook [--set a.123] [--write]
Standard library only.
"""
import argparse
import hashlib
import os
import re
import sys
import time

SID_IN_DIR = re.compile(r"\(([^()]+)\)\s*$")
MARKER = "# managed by gallery-dl-dashboard"
RECENT = 120          # seconds: a file changed this recently means gallery-dl is writing


def album_folders(root):
    """{set_id: [folder path, ...]} for every "<title> (<set_id>)" folder."""
    out = {}
    for acc in sorted(os.listdir(root)):
        ap = os.path.join(root, acc)
        if not os.path.isdir(ap) or os.path.islink(ap):
            continue
        for alb in sorted(os.listdir(ap)):
            p = os.path.join(ap, alb)
            m = SID_IN_DIR.search(alb)
            if m and os.path.isdir(p) and not os.path.islink(p):
                out.setdefault(m.group(1), []).append(p)
    return out


def files_of(folder):
    out = {}
    with os.scandir(folder) as it:
        for e in it:
            if e.is_file(follow_symlinks=False):
                out[e.name] = e.stat(follow_symlinks=False)
    return out


def last_write(folder):
    """Newest ctime of a photo or .json in the folder (ctime: fix_order.py rewrites mtimes)."""
    t = 0.0
    for name, st in files_of(folder).items():
        if not name.startswith("."):
            t = max(t, st.st_ctime)
    return t


def same_content(a, b):
    if os.path.getsize(a) != os.path.getsize(b):
        return False
    ha, hb = hashlib.sha256(), hashlib.sha256()
    for path, h in ((a, ha), (b, hb)):
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                h.update(chunk)
    return ha.digest() == hb.digest()


def is_ours(path):
    try:
        with open(path, encoding="utf-8") as fh:
            return fh.read().startswith(MARKER)
    except (OSError, UnicodeDecodeError):
        return False


def plan_album(folders, into=None):
    """-> (target, [(action, src, dst, detail)])"""
    if into:
        named = [f for f in folders if os.path.basename(f) == into or f == into]
        if not named:
            raise SystemExit(f"--into: no folder named {into!r} for this album "
                             f"({', '.join(os.path.basename(f) for f in folders)})")
        target = named[0]
    else:
        target = max(folders, key=lambda f: (last_write(f), len(files_of(f))))
    have = files_of(target)
    actions = []
    for src_dir in folders:
        if src_dir == target:
            continue
        for name in sorted(files_of(src_dir)):
            src, dst = os.path.join(src_dir, name), os.path.join(target, name)
            if name == ".albumprops":
                actions.append(("keep", src, None, "its .albumprops (the kept folder has its own)"))
            elif name.endswith(".part"):
                actions.append(("keep", src, None, "unfinished download (.part)"))
            elif name in have:
                same = same_content(src, dst)
                actions.append(("same" if same else "differs", src, dst,
                                "identical copy in both folders" if same else
                                "same name, different content in both folders"))
            else:
                actions.append(("move", src, dst, ""))
    return target, actions


def recently_written(folders, now):
    for f in folders:
        for name, st in files_of(f).items():
            if now - st.st_mtime < RECENT and now - st.st_ctime < RECENT:
                return os.path.join(f, name)
    return None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Merge the folders of split albums (dry run unless --write).")
    ap.add_argument("--root", required=True, help="the folder holding the account folders, e.g. ./downloads/facebook")
    ap.add_argument("--set", action="append", default=[], metavar="SET_ID",
                    help="only this album (repeatable); default: every split album")
    ap.add_argument("--into", help="name of the folder to keep (with --set, one album)")
    ap.add_argument("--remove-identical", action="store_true",
                    help="delete the extra copy of a file present, byte-identical, in both folders")
    ap.add_argument("--force", action="store_true", help="even if a file changed in the last 2 minutes")
    ap.add_argument("--write", action="store_true", help="really move")
    args = ap.parse_args(argv)
    for s in (sys.stdout, sys.stderr):
        try:
            s.reconfigure(errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    if not os.path.isdir(args.root):
        sys.exit(f"{args.root}: not a folder")
    if args.into and len(args.set) != 1:
        sys.exit("--into needs exactly one --set")
    albums = album_folders(args.root)
    split = {sid: fs for sid, fs in albums.items() if len(fs) > 1 and (not args.set or sid in args.set)}
    for sid in args.set:
        if sid not in albums:
            print(f"{sid}: no folder for this album")
        elif len(albums[sid]) < 2:
            print(f"{sid}: already in one folder ({os.path.basename(albums[sid][0])})")
    if not split:
        print("Nothing to merge.")
        return 0
    busy = recently_written([f for fs in split.values() for f in fs], time.time())
    if busy and args.write and not args.force:
        sys.exit(f"A file changed less than 2 minutes ago ({busy}): is gallery-dl running? "
                 f"Stop it first (docker compose stop fb-dl), or use --force.")
    counts = {}
    for sid, folders in sorted(split.items()):
        target, actions = plan_album(folders, args.into)
        rel = lambda p: os.path.relpath(p, args.root)  # noqa: E731
        print(f"\n{sid}: {len(folders)} folders")
        for f in folders:
            n = sum(1 for x in files_of(f) if not x.startswith(".") and not x.endswith((".json", ".part")))
            when = time.strftime("%Y-%m-%d %H:%M", time.localtime(last_write(f))) if last_write(f) else "?"
            print(f"  {'KEEP' if f == target else 'from'} “{rel(f)}”: {n} photo(s), last written {when}")
        if not args.into:
            print("  (kept: the folder written last, where gallery-dl writes now; "
                  "choose another with --set SET_ID --into \"FOLDER NAME\")")
        for act, src, dst, detail in actions:
            counts[act] = counts.get(act, 0) + 1
            if act != "move":
                print(f"  {act:8} {os.path.basename(src)}  {detail}")
        moves = [a for a in actions if a[0] == "move"]
        print(f"  move     {len(moves)} file(s)")
        if not args.write:
            continue
        for act, src, dst, _ in actions:
            if act == "move":
                if os.path.exists(dst):              # appeared meanwhile: never overwrite
                    print(f"  skipped  {os.path.basename(src)}: now exists in the kept folder")
                    continue
                os.rename(src, dst)
            elif act == "same" and args.remove_identical and same_content(src, dst):
                os.remove(src)
                print(f"  removed  {os.path.basename(src)} (identical copy kept in “{rel(target)}”)")
        for f in folders:
            if f == target:
                continue
            left = set(files_of(f)) | {e.name for e in os.scandir(f) if e.is_dir()}
            props = os.path.join(f, ".albumprops")
            if left == {".albumprops"} and is_ours(props):
                os.remove(props)
                left = set()
            if not left:
                os.rmdir(f)
                print(f"  removed the empty folder “{rel(f)}”")
            else:
                print(f"  “{rel(f)}” kept: {len(left)} item(s) left in it")
    print("\nsummary:", ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if not args.write:
        print("DRY RUN: nothing moved. Stop gallery-dl, then re-run with --write.")
    else:
        print("Done. In Immich: rescan the library, then Remove offline files.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
