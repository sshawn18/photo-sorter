"""Matching and sorting. Originals are never modified or moved - only copied."""
import csv
import re
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path

import cv2

from .faces import IMG_EXT, VID_EXT, read_image, sample_video
from .store import DATA

JOB = {"running": False, "mode": "sort", "total": 0, "done": 0, "current": "", "error": None, "slug": None}


def safe_name(s, default="untitled"):
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", (s or "").strip()).strip(" .")
    return s[:80] or default


def match_face(emb, gallery, cfg):
    """kind: auto (confident) | maybe (suggest to a human) | none."""
    scored = sorted(((float((g["embs"] @ emb).max()), g) for g in gallery), key=lambda t: -t[0])
    if not scored:
        return {"kind": "none"}
    s, g = scored[0]
    other = next((s2 for s2, g2 in scored[1:] if g2["family"] != g["family"]), -1.0)
    base = {"child_id": g["id"], "name": g["name"], "family": g["family"], "score": round(s, 3)}
    if s >= cfg["auto"] and s - other >= cfg["margin"]:
        return {"kind": "auto", **base}
    if s >= cfg["review"]:
        return {"kind": "maybe", **base}
    return {"kind": "none"}


def analyze(path, is_video, engine, gallery, cfg):
    frames = sample_video(path) if is_video else [read_image(path)]
    frames = [f for f in frames if f is not None]
    if not frames:
        return {"status": "error"}, None
    fam_hits, maybe, nfaces = {}, {}, 0
    best = None  # frame with most faces, kept for the review thumbnail
    for fr in frames:
        faces, small = engine.faces(fr)
        nfaces += len(faces)
        marks = []
        for f in faces:
            m = match_face(f.emb, gallery, cfg)
            marks.append((f.box, m["kind"]))
            if m["kind"] == "auto":
                h = fam_hits.setdefault(m["family"], {"hits": 0, **m})
                h["hits"] += 1
                h["score"] = max(h["score"], m["score"])
            elif m["kind"] == "maybe":
                if m["child_id"] not in maybe or m["score"] > maybe[m["child_id"]]["score"]:
                    maybe[m["child_id"]] = m
        if faces and (best is None or len(faces) > len(best[1])):
            best = (small, marks)
    # a video match needs 2+ sightings, so one bad frame can't send a clip to the wrong family
    need = 2 if is_video and len(frames) >= 4 else 1
    confirmed = sorted(f for f, v in fam_hits.items() if v["hits"] >= need)
    sugg = dict(maybe)
    for fam, v in fam_hits.items():
        if v["hits"] < need and v["child_id"] not in sugg:
            sugg[v["child_id"]] = v
    suggestions = sorted(
        ({k: s[k] for k in ("child_id", "name", "family", "score")} for s in sugg.values() if s["family"] not in confirmed),
        key=lambda s: -s["score"])[:5]
    if nfaces == 0:
        status = "noface"
    elif confirmed:
        status = "sorted"
    elif suggestions:
        status = "review"
    else:
        status = "nomatch"
    return {"status": status, "families": confirmed, "suggestions": suggestions,
            "review": bool(suggestions)}, best


def make_thumb(best, out_path):
    small, marks = best
    img = small.copy()
    th = max(2, img.shape[1] // 300)
    for (x, y, w, h), kind in marks:
        col = {"auto": (80, 170, 60), "maybe": (0, 150, 255)}.get(kind, (160, 160, 160))
        cv2.rectangle(img, (x, y), (x + w, y + h), col, th)
    s = 560 / max(img.shape[:2])
    if s < 1:
        img = cv2.resize(img, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    cv2.imwrite(str(out_path), img, [cv2.IMWRITE_JPEG_QUALITY, 80])


def copy_unique(src, dst_dir):
    dst_dir.mkdir(parents=True, exist_ok=True)
    dst = dst_dir / src.name
    i = 1
    while dst.exists():
        dst = dst_dir / f"{src.stem}_{i}{src.suffix}"
        i += 1
    shutil.copy2(src, dst)


def prepare(name, src, out_root, videos=False):
    """Validate folders and list media files. Returns (slug, src, out, files)."""
    src, out_root = Path(src), Path(out_root)
    if not src.is_dir():
        raise ValueError("The photo folder doesn't exist.")
    if not str(out_root).strip() or str(out_root) == ".":
        raise ValueError("Choose where to put the sorted folders.")
    slug = safe_name(name, "event")
    out = out_root / slug
    if out.resolve() == src.resolve() or src.resolve() in out.resolve().parents or out.resolve() in src.resolve().parents:
        raise ValueError("Choose an output folder that is separate from the photo folder.")
    files = sorted(p for p in src.rglob("*") if p.is_file() and p.suffix.lower() in (IMG_EXT | VID_EXT if videos else IMG_EXT))
    if not files:
        raise ValueError("No photos found in that folder." if not videos else "No photos or videos found in that folder.")
    return slug, src, out, files


def start_sort(store, engine, name, src, out_root, videos=False):
    if JOB["running"]:
        raise RuntimeError("A sort is already running.")
    slug, src, out, files = prepare(name, src, out_root, videos)
    gallery = store.gallery()
    if not gallery:
        raise ValueError("Add at least one child with a face photo first.")
    JOB.update(running=True, mode="sort", total=len(files), done=0, current="", error=None, slug=slug)
    t = threading.Thread(target=_run, args=(store, engine, gallery, slug, name, src, out, files), daemon=True)
    t.start()
    return slug


def _run(store, engine, gallery, slug, name, src, out, files):
    try:
        cfg = store.settings
        thumbs = DATA / "thumbs" / slug
        shutil.rmtree(thumbs, ignore_errors=True)
        items, counts = [], {"sorted": 0, "review": 0, "noface": 0, "nomatch": 0, "error": 0}
        fam_files = {}
        for i, p in enumerate(files):
            JOB.update(done=i, current=p.name)
            rel = str(p.relative_to(src))
            try:
                res, best = analyze(p, p.suffix.lower() in VID_EXT, engine, gallery, cfg)
            except Exception as e:  # one bad file must not stop the run
                res, best = {"status": "error", "error": str(e)}, None
            item = {"id": i, "rel": rel, "video": p.suffix.lower() in VID_EXT, "resolved": False, **res}
            st = res["status"]
            counts[st] += 1
            for fam in res.get("families", []):
                copy_unique(p, out / safe_name(fam))
                fam_files[fam] = fam_files.get(fam, 0) + 1
            if res.get("review"):
                copy_unique(p, out / "_Review")
                if best:
                    make_thumb(best, thumbs / f"{i}.jpg")
                    item["thumb"] = True
            elif st in ("noface", "nomatch"):
                copy_unique(p, out / "_Unsorted" / ("No face" if st == "noface" else "No match"))
            items.append(item)
        JOB.update(done=len(files), current="")
        ev = {"slug": slug, "name": name, "src": str(src), "out": str(out), "counts": counts,
              "created": datetime.now().isoformat(timespec="seconds"), "items": items}
        store.save_event(ev)
        write_share_csv(store, ev)
    except Exception as e:
        JOB["error"] = str(e)
    finally:
        JOB["running"] = False


def family_emails(store):
    fams = {}
    for c in store.children:
        f = fams.setdefault(c["family"], {"emails": set(), "children": []})
        if c.get("email"):
            f["emails"].add(c["email"])
        f["children"].append(c["name"])
    return fams


def share_rows(store, ev):
    fams = family_emails(store)
    out = Path(ev["out"])
    rows = []
    for fam, info in sorted(fams.items()):
        d = out / safe_name(fam)
        n = len(list(d.iterdir())) if d.is_dir() else 0
        if n:
            rows.append({"family": fam, "folder": str(d), "files": n,
                         "emails": "; ".join(sorted(info["emails"])), "children": ", ".join(info["children"])})
    return rows


def write_share_csv(store, ev):
    with open(DATA / "events" / f"{ev['slug']}_share.csv", "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, fieldnames=["family", "children", "emails", "files", "folder"])
        w.writeheader()
        w.writerows(share_rows(store, ev))


def resolve_review(store, slug, item_id, families):
    ev = store.load_event(slug)
    item = next((i for i in ev["items"] if i["id"] == item_id), None)
    if item is None:
        raise ValueError("Unknown item")
    src = Path(ev["src"]) / item["rel"]
    out = Path(ev["out"])
    known = {c["family"] for c in store.children}
    for fam in families:
        if fam in known and fam not in item["families"]:
            copy_unique(src, out / safe_name(fam))
            item["families"].append(fam)
    item["resolved"] = True
    # remove our own review copy (never the original)
    rv = out / "_Review" / src.name
    if rv.is_file():
        rv.unlink()
    store.save_event(ev)
    write_share_csv(store, ev)
