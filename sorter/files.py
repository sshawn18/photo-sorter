"""Browse and rearrange the sorted output folders: thumbnails, full photos, move/copy, undo."""
import hashlib
import json
import shutil
from pathlib import Path

import cv2

from . import job as J
from .faces import IMG_EXT, VID_EXT, read_image, sample_video
from .store import DATA


def _event(store, slug):
    ev = store.load_event(slug)
    if not ev:
        raise ValueError("Event not found.")
    return ev, Path(ev["out"])


def _inside(base, rel):
    b = base.resolve()
    p = (b / rel).resolve() if rel else b
    if p != b and b not in p.parents:
        raise ValueError("Path not allowed.")
    return p


def _media(d):
    return sorted((p for p in d.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXT | VID_EXT),
                  key=lambda p: p.name.lower())


def list_folders(store, slug):
    ev, out = _event(store, slug)
    found = {}
    if out.is_dir():
        for d in out.rglob("*"):
            if d.is_dir() and len(d.relative_to(out).parts) <= 2:
                files = _media(d)
                if files or not any(x.is_dir() for x in d.iterdir()):
                    found[d.relative_to(out).as_posix()] = [{"name": f.name, "video": f.suffix.lower() in VID_EXT} for f in files]
    for fam in {c["family"] for c in store.children}:
        found.setdefault(J.safe_name(fam), [])
    key = lambda n: (n.startswith("_"), n.lower())
    return {"slug": slug, "name": ev["name"], "out": str(out),
            "folders": [{"name": n, "files": found[n]} for n in sorted(found, key=key)]}


def _frame(path):
    if path.suffix.lower() in VID_EXT:
        fr = sample_video(path, max_samples=1)
        return fr[0] if fr else None
    return read_image(path)


def _resize(img, side):
    s = side / max(img.shape[:2])
    return cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA) if s < 1 else img


def full_jpeg(path, side=1800):
    img = _frame(Path(path))
    if img is None:
        return None
    return cv2.imencode(".jpg", _resize(img, side), [cv2.IMWRITE_JPEG_QUALITY, 88])[1].tobytes()


def thumb_path(store, slug, folder, name):
    ev, out = _event(store, slug)
    src = _inside(out, folder) / Path(name).name
    if not src.is_file():
        raise ValueError("File not found.")
    st = src.stat()
    key = hashlib.md5(f"{src}|{st.st_mtime_ns}|{st.st_size}".encode()).hexdigest()
    dst = DATA / "thumbs" / J.safe_name(slug) / "browse" / f"{key}.jpg"
    if not dst.exists():
        img = _frame(src)
        if img is None:
            return None
        dst.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(dst), _resize(img, 320), [cv2.IMWRITE_JPEG_QUALITY, 80])
    return dst


def small_jpeg(path, side=300):
    img = _frame(Path(path))
    if img is None:
        return None
    return cv2.imencode(".jpg", _resize(img, side), [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def full_path(store, slug, folder, name):
    ev, out = _event(store, slug)
    src = _inside(out, folder) / Path(name).name
    if not src.is_file():
        raise ValueError("File not found.")
    return src


UNDO_FILE = DATA / "undo.json"
MAX_UNDO = 50


def _journal():
    try:
        return json.loads(UNDO_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def _push(entry):
    UNDO_FILE.write_text(json.dumps((_journal() + [entry])[-MAX_UNDO:], ensure_ascii=False), encoding="utf-8")


def undo_info():
    """What 'Undo' would reverse right now, or None."""
    j = _journal()
    if not j:
        return None
    e = j[-1]
    return {"op": e["op"], "count": e.get("count", 0), "dest": e.get("dest", ""), "old": e.get("old", ""), "new": e.get("new", ""), "steps": len(j)}


def _within(out, p):
    p, b = Path(p).resolve(), Path(out).resolve()
    if p != b and b not in p.parents:
        raise ValueError("Path not allowed.")
    return p


def undo_last(store):
    """Reverse the newest move / copy / new folder / rename. Only touches files inside the
    event's output folder; a copy is undone by removing the copies this app made."""
    j = _journal()
    if not j:
        raise ValueError("Nothing to undo.")
    e, n, ev = j[-1], 0, None
    if e["op"] == "rename":
        n = rename_family(store, e["new"], e["old"], log=False)  # raises (and keeps the step) if it can't
    else:
        ev, out = _event(store, e["slug"])
        if e["op"] == "move":
            for src, target in e["pairs"]:
                src, target = _within(out, src), _within(out, target)
                if target.is_file() and not src.exists():
                    src.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(target), str(src))
                    n += 1
        elif e["op"] == "copy":
            for f in e["files"]:
                p = _within(out, f)
                if p.is_file():
                    p.unlink()
                    n += 1
        elif e["op"] == "mkdir":
            try:
                _within(out, e["path"]).rmdir()  # only if still empty
                n = 1
            except OSError:
                pass
    _journal_pop()
    if ev:
        J.write_share_csv(store, ev)
    return {"op": e["op"], "count": n}


def _journal_pop():
    UNDO_FILE.write_text(json.dumps(_journal()[:-1], ensure_ascii=False), encoding="utf-8")


def rename_family(store, old, new, log=True):
    """Rename a child's folder in every event and update the saved records, so the old
    name does not linger."""
    new = J.safe_name(new, "")
    if not new:
        raise ValueError("Give the folder a name.")
    if new == old:
        raise ValueError("That is already the name.")
    if not any(c["family"] == old for c in store.children):
        raise ValueError("Unknown child")
    if any(c["family"] == new for c in store.children):
        raise ValueError("A child or folder with that name already exists. Pick another name.")
    evs = [store.load_event(e["slug"]) for e in store.list_events()]
    evs = [e for e in evs if e]
    for e in evs:  # check everything first so we never half-rename
        if (Path(e["out"]) / J.safe_name(new)).exists():
            raise ValueError("A child or folder with that name already exists. Pick another name.")
    done = []
    try:
        for e in evs:
            d = Path(e["out"]) / J.safe_name(old)
            if d.is_dir():
                d.rename(d.with_name(new))
                done.append(d)
    except OSError:
        for d in done:  # undo
            d.with_name(new).rename(d)
        raise ValueError("Couldn't rename the folder. Close it in Explorer / wait for Drive to finish syncing, then try again.")
    for c in store.children:
        if c["family"] == old:
            if c["name"] == old:
                c["name"] = new
            c["family"] = new
    store.save_children()
    for e in evs:
        for it in e.get("items", []):
            it["families"] = [new if f == old else f for f in it.get("families", [])]
        store.save_event(e)
        J.write_share_csv(store, e)
    if log:
        _push({"op": "rename", "old": old, "new": new})
    return len(done)


def create_folder(store, slug, name):
    ev, out = _event(store, slug)
    name = J.safe_name(name, "")
    if not name:
        raise ValueError("Give the folder a name.")
    existed = (out / name).exists()
    (out / name).mkdir(parents=True, exist_ok=True)
    if not existed:
        _push({"op": "mkdir", "slug": slug, "path": str(out / name), "dest": name})
    return name


def transfer(store, slug, items, dest, mode):
    """Copy or move files between folders inside the event's output folder only."""
    ev, out = _event(store, slug)
    if mode not in ("copy", "move"):
        raise ValueError("Bad mode.")
    dst = _inside(out, dest)
    if dst == out.resolve():
        raise ValueError("Pick a folder.")
    done, moved, copied = 0, [], []
    for it in items:
        src = _inside(out, it.get("folder", "")) / Path(it.get("name", "")).name
        if not src.is_file():
            continue
        if src.parent == dst:
            continue
        if mode == "copy":
            copied.append(str(J.copy_unique(src, dst)))
        else:
            dst.mkdir(parents=True, exist_ok=True)
            target, i = dst / src.name, 1
            while target.exists():
                target = dst / f"{src.stem}_{i}{src.suffix}"
                i += 1
            shutil.move(str(src), str(target))
            moved.append([str(src), str(target)])
        done += 1
    J.write_share_csv(store, ev)
    if moved:
        _push({"op": "move", "slug": slug, "dest": dest, "count": len(moved), "pairs": moved})
    if copied:
        _push({"op": "copy", "slug": slug, "dest": dest, "count": len(copied), "files": copied})
    return done
