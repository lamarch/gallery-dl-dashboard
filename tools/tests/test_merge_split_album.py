import os
import sys
import time

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))

import merge_split_album as tool  # noqa: E402

OURS = "# managed by gallery-dl-dashboard (tools/apply_albumprops.py): x\noverride_name: \"Trip\"\n"


def write(path, data, age=3600):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(data)
    t = time.time() - age
    os.utime(path, (t, t))


def lib(tmp_path):
    root = tmp_path / "facebook"
    old = root / "Acc" / "Appel vocal (a.1)"
    new = root / "Acc" / "Trip 2019 (a.1)"
    for i in (1, 2, 3):
        write(str(old / f"2019_{i}.jpg"), b"jpg%d" % i)
        write(str(old / f"2019_{i}.jpg.json"), b"{}")
    write(str(old / "2019_3.jpg"), b"jpg3")                       # also in the new folder, identical
    write(str(old / "2019_9.jpg"), b"old")                        # also in the new folder, different
    write(str(old / "2019_8.jpg.part"), b"partial")
    write(str(old / ".albumprops"), OURS.encode())
    for i in (3, 4):
        write(str(new / f"2019_{i}.jpg"), b"jpg%d" % i)
        write(str(new / f"2019_{i}.jpg.json"), b"{}")
    write(str(new / "2019_9.jpg"), b"new")
    write(str(root / "Acc" / "Other (a.2)" / "x.jpg"), b"x")     # not split
    os.utime(new / "2019_4.jpg", None)                            # written last: the kept folder
    return root, old, new


def snap(root):
    return {os.path.relpath(os.path.join(d, n), root): open(os.path.join(d, n), "rb").read()
            for d, _, ns in os.walk(root) for n in ns}


def test_dry_run_moves_nothing(tmp_path, capsys):
    root, old, new = lib(tmp_path)
    before = snap(root)
    assert tool.main(["--root", str(root), "--into", "Trip 2019 (a.1)", "--set", "a.1"]) == 0
    assert snap(root) == before
    out = capsys.readouterr().out
    assert "KEEP “Acc/Trip 2019 (a.1)”: 3 photo(s)" in out and "DRY RUN" in out
    assert "same     2019_3.jpg" in out and "differs  2019_9.jpg" in out and "move     4 file(s)" in out


def test_write_merges_without_overwriting(tmp_path, capsys):
    root, old, new = lib(tmp_path)
    assert tool.main(["--root", str(root), "--set", "a.1", "--into", "Trip 2019 (a.1)", "--write", "--force"]) == 0
    after = snap(root)
    # moved, content unchanged
    assert after["Acc/Trip 2019 (a.1)/2019_1.jpg"] == b"jpg1" and "Acc/Trip 2019 (a.1)/2019_2.jpg.json" in after
    # never overwritten: the different file stays in both folders
    assert after["Acc/Trip 2019 (a.1)/2019_9.jpg"] == b"new" and after["Acc/Appel vocal (a.1)/2019_9.jpg"] == b"old"
    assert "Acc/Appel vocal (a.1)/2019_3.jpg" in after                 # identical copy kept without the flag
    assert "Acc/Appel vocal (a.1)/2019_8.jpg.part" in after
    assert os.path.isdir(old)                                         # not empty: kept
    assert after["Acc/Other (a.2)/x.jpg"] == b"x"


def test_remove_identical_and_empty_folder(tmp_path):
    root, old, new = lib(tmp_path)
    os.remove(old / "2019_9.jpg")
    os.remove(old / "2019_8.jpg.part")
    tool.main(["--root", str(root), "--set", "a.1", "--into", "Trip 2019 (a.1)", "--write",
               "--remove-identical", "--force"])
    assert not os.path.exists(old)                                    # only our .albumprops was left
    assert open(new / "2019_3.jpg", "rb").read() == b"jpg3"
    assert sorted(os.listdir(new)) == sorted(
        ["2019_1.jpg", "2019_1.jpg.json", "2019_2.jpg", "2019_2.jpg.json",
         "2019_3.jpg", "2019_3.jpg.json", "2019_4.jpg", "2019_4.jpg.json", "2019_9.jpg"])


def test_foreign_albumprops_keeps_the_folder(tmp_path):
    root, old, new = lib(tmp_path)
    for n in ("2019_9.jpg", "2019_8.jpg.part", "2019_3.jpg", "2019_3.jpg.json"):
        os.remove(old / n)
    write(str(old / ".albumprops"), b"override_name: mine\n")
    tool.main(["--root", str(root), "--set", "a.1", "--into", "Trip 2019 (a.1)", "--write", "--force"])
    assert os.listdir(old) == [".albumprops"]


def test_refuses_while_gallery_dl_writes(tmp_path):
    root, old, new = lib(tmp_path)
    write(str(new / "2019_5.jpg"), b"fresh", age=0)
    with pytest.raises(SystemExit, match="gallery-dl running"):
        tool.main(["--root", str(root), "--write"])
    assert os.path.exists(old / "2019_1.jpg")


def test_default_target_is_the_folder_written_last(tmp_path):
    root, old, new = lib(tmp_path)
    folders = tool.album_folders(str(root))["a.1"]
    real = tool.last_write
    tool.last_write = lambda f: 2.0 if f.endswith("Trip 2019 (a.1)") else 1.0
    try:
        target, _ = tool.plan_album(folders)
    finally:
        tool.last_write = real
    assert target.endswith("Trip 2019 (a.1)")


def test_nothing_to_merge(tmp_path, capsys):
    root = tmp_path / "facebook"
    write(str(root / "Acc" / "One (a.3)" / "x.jpg"), b"x")
    assert tool.main(["--root", str(root), "--set", "a.3"]) == 0
    out = capsys.readouterr().out
    assert "already in one folder" in out and "Nothing to merge" in out
