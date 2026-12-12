"""One-button run: today's bookings (from the CMS) + the day's photo folder in Google Drive
-> one Drive folder per booking, named after its children, holding copies of their photos,
plus a share link for each.

Photos are downloaded one at a time ONLY to find faces, then discarded; only small face numbers
leave the photo. The originals in the day folder are never changed or moved (copies are made inside
Drive, so nothing is uploaded from this PC). Anything unsure goes to a "_Needs review" folder and
is listed in the report for staff to handle by hand."""
import json
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np

from . import gdrive
from .faces import read_image
from .job import JOB, match_face, safe_name
from .store import DATA

RUNS = DATA / "drive_runs"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
REVIEW_NAME, GUESTS_NAME = "_Needs review", "_Guest folders"
BIG_FACE = 60  # px: smaller faces are background people and are not counted as "unknown people"


# ---- the day's folder -------------------------------------------------------------------------
def day_tokens(date):
    y, m, d = (int(x) for x in date.split("-"))
    full = [f"{y}-{m:02d}-{d:02d}", f"{y}{m:02d}{d:02d}", f"{y}-{m}-{d}", f"{m}月{d}日", f"{y}年{m}月{d}日"]
    short = [f"{m:02d}-{d:02d}", f"{m}-{d}", f"{y % 100:02d}{m:02d}{d:02d}", f"{y % 100:02d}-{m:02d}-{d:02d}"]
    return y, full, short


def day_matches(name, date):
    """True when a folder name carries this date, in the common ways people write it."""
    y, full, short = day_tokens(date)
    n = re.sub(r"[._/\\s　,]+", "-", name.replace("－", "-"))
    n = re.sub(r"-+", "-", n)

    def has(tok):
        return re.search(r"(?<!\d)" + re.escape(tok) + r"(?!\d)", n) is not None

    if any(has(t) for t in full):
        return True
    years = re.findall(r"(?<!\d)((?:19|20)\d{2})(?!\d)", n)
    if years and str(y) not in years:
        return False  # a short date next to a different year is another day
    return any(has(t) for t in short)


def find_day_folder(store, date, folder_id=None):
    root = store.settings.get("gd_root_id")
    if folder_id:
        f = gdrive.get_file(store, folder_id)
        return {"id": f["id"], "name": f["name"]}, []
    if not root:
        raise RunError("no_root", "Tell Photo Sorter where the daily photo folders are (the setup box on this page).")
    folders = gdrive.list_children(store, root, "folder")
    hits = [f for f in folders if day_matches(f["name"], date)]
    if len(hits) == 1:
        return hits[0], []
    cands = sorted(folders, key=lambda f: f.get("modifiedTime", ""), reverse=True)[:60]
    if not hits:
        raise RunError("no_folder", f"No folder for {date} was found in Drive.", [{"id": f["id"], "name": f["name"]} for f in cands])
    raise RunError("many_folders", f"Several folders look like {date}. Choose the right one.",
                   [{"id": f["id"], "name": f["name"]} for f in hits])


class RunError(Exception):
    def __init__(self, kind, msg, candidates=None):
        super().__init__(msg)
        self.kind, self.candidates = kind, candidates or []


# ---- state (so a re-run only looks at NEW photos) --------------------------------------------
def _state_path(date):
    return RUNS / f"{date}.json"


def load_state(date):
    try:
        return json.loads(_state_path(date).read_text(encoding="utf-8"))
    except Exception:
        return {"folder_id": None, "files": {}, "folders": {}, "copies": {}}


def save_state(date, st):
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = _state_path(date).with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_state_path(date))


# ---- naming ------------------------------------------------------------------------------------
def booking_names(stays):
    """Folder name per visit: its children's names (or the family name), kept unique for the day."""
    used, out = {}, {}
    for s in stays:
        kids = [m["name"] for m in s["members"] if m.get("is_child")]
        base = safe_name(" & ".join(kids) if kids else s["family"], "Guest")
        name = base
        if name.lower() in used:
            name = safe_name(f"{base} ({s['family']})")
        if name.lower() in used:
            name = safe_name(f"{base} (#{s['visit_id']})")
        used[name.lower()] = s["visit_id"]
        out[s["visit_id"]] = name
    return out


# ---- the run ---------------------------------------------------------------------------------
def start(store, engine, req):
    if JOB["running"]:
        raise RuntimeError("A sort is already running.")
    date = str(req.get("date", ""))
    if not DATE_RE.match(date):
        raise ValueError("Bad date.")
    stays = [s for s in (req.get("stays") or []) if isinstance(s.get("visit_id"), int) and s.get("members") is not None]
    folder_id = req.get("folder_id")
    if folder_id and not ID_RE.match(str(folder_id)):
        raise ValueError("Bad folder.")
    if not gdrive.connected(store):
        raise ValueError("Connect Google Drive first.")
    JOB.update(running=True, mode="drive", total=0, done=0, current="Starting", error=None, slug=date, result=None, cancel=False)
    threading.Thread(target=_run, args=(store, engine, date, stays, folder_id, bool(req.get("force"))), daemon=True).start()


def _run(store, engine, date, stays, folder_id, force):
    rep = {"date": date, "ok": False, "error": None, "candidates": [], "day_folder": None, "counts": {}, "bookings": [], "attention": []}
    try:
        _do(store, engine, date, stays, folder_id, force, rep)
        rep["ok"] = True
    except RunError as e:
        rep["error"], rep["candidates"] = {"kind": e.kind, "text": str(e)}, e.candidates
    except gdrive.DriveError as e:
        rep["error"] = {"kind": "drive", "text": str(e)}
    except Exception as e:  # never leave the page waiting
        rep["error"] = {"kind": "internal", "text": f"Unexpected problem: {e}"}
    JOB["result"] = rep
    JOB.update(running=False, current="")


def _prefetch(store, files, window=6):
    """Download ahead on a few threads (in order) so matching never waits on the network."""
    with ThreadPoolExecutor(4) as ex:
        futs = []
        it = iter(files)
        for f in it:
            futs.append((f, ex.submit(gdrive.download, store, f["id"])))
            if len(futs) >= window:
                break
        nxt = 0
        while nxt < len(futs):
            f, fut = futs[nxt]
            nxt += 1
            try:
                nf = next(it)
                futs.append((nf, ex.submit(gdrive.download, store, nf["id"])))
            except StopIteration:
                pass
            try:
                yield f, fut.result()
            except Exception as e:
                yield f, e
            futs[nxt - 1] = None


def _do(store, engine, date, stays, folder_id, force, rep):
    cfg = store.settings
    JOB.update(current="Finding the day's folder in Drive")
    day, _ = find_day_folder(store, date, folder_id)
    rep["day_folder"] = {"id": day["id"], "name": day["name"]}
    st = load_state(date)
    if force or st.get("folder_id") != day["id"]:
        st = {"folder_id": day["id"], "files": {}, "folders": {}, "copies": {}}

    # who can be recognised today
    by_person = {}
    for s in stays:
        for m in s["members"]:
            by_person[m["person_id"]] = (s, m)
    gal = []
    for g in store.gallery():
        if g.get("role") == "staff":
            gal.append(g)
        elif g.get("cms") and g["cms"].get("person_id") in by_person:
            s, _ = by_person[g["cms"]["person_id"]]
            gal.append({**g, "family": f"v{s['visit_id']}"})
    have = {g["cms"]["person_id"] for g in gal if g.get("cms")}
    names = booking_names(stays)
    book = {s["visit_id"]: {"visit_id": s["visit_id"], "family": s["family"], "household_id": s.get("household_id"),
                            "name": names[s["visit_id"]], "children": [{"name": m["name"], "is_child": bool(m.get("is_child")),
                                                                         "reference": m["person_id"] in have} for m in s["members"]],
                            "folder_id": st["folders"].get(str(s["visit_id"])), "link": None, "photos": 0, "thumbs": []}
            for s in stays}
    for b in book.values():
        for c in b["children"]:
            if c["is_child"] and not c["reference"]:
                rep["attention"].append({"kind": "no_reference", "visit_id": b["visit_id"], "household_id": b["household_id"],
                                         "text": f"{c['name']} ({b['family']}): no usable reference photo, so their photos can't be found."})
    if not stays:
        rep["attention"].append({"kind": "no_bookings", "text": "There are no bookings for this day in the CMS."})

    JOB.update(current="Listing the photos")
    files = [f for f in gdrive.list_children(store, day["id"], "image", limit=5000)]
    new = [f for f in files if f["id"] not in st["files"]]
    skipped_video = len([f for f in gdrive.list_children(store, day["id"], "any", limit=5000) if f["mimeType"].startswith("video/")])
    JOB.update(total=len(new), done=0)
    guests_parent = review_parent = None

    def folder_for(vid):
        nonlocal guests_parent
        b = book[vid]
        if not b["folder_id"]:
            if not guests_parent:
                guests_parent = st.get("guests_parent") or gdrive.find_folder(store, GUESTS_NAME, day["id"]) or gdrive.create_folder(store, GUESTS_NAME, day["id"])
                st["guests_parent"] = guests_parent
            b["folder_id"] = gdrive.find_folder(store, b["name"], guests_parent) or gdrive.create_folder(store, b["name"], guests_parent)
            st["folders"][str(vid)] = b["folder_id"]
        return b["folder_id"]

    def review_folder():
        nonlocal review_parent
        if not review_parent:
            review_parent = st.get("review_parent") or gdrive.find_folder(store, REVIEW_NAME, day["id"]) or gdrive.create_folder(store, REVIEW_NAME, day["id"])
            st["review_parent"] = review_parent
        return review_parent

    c = {"photos": len(files), "new": len(new), "matched": 0, "review": 0, "noface": 0, "staff_only": 0, "unreadable": 0, "videos_skipped": skipped_video}
    unknown = []  # embeddings of big unmatched faces, to estimate how many strangers appear
    tmpdir = Path(tempfile.mkdtemp(prefix="ps_drive_"))
    thumbdir = RUNS / date / "thumbs"
    thumbdir.mkdir(parents=True, exist_ok=True)
    try:
        for i, (f, blob) in enumerate(_prefetch(store, new)):
            if JOB.get("cancel"):
                raise RunError("cancelled", "Stopped.")
            JOB.update(done=i, current=f["name"])
            if isinstance(blob, Exception):
                c["unreadable"] += 1
                st["files"][f["id"]] = {"s": "error"}
                continue
            p = tmpdir / ("x" + (Path(f["name"]).suffix.lower() or ".jpg"))
            p.write_bytes(blob)
            img = read_image(p)
            p.unlink(missing_ok=True)  # the photo itself is never kept
            if img is None:
                c["unreadable"] += 1
                st["files"][f["id"]] = {"s": "error"}
                continue
            faces, small = engine.faces(img)
            if not faces:
                c["noface"] += 1
                st["files"][f["id"]] = {"s": "noface"}
                continue
            auto, maybe, staff, nomatch = {}, {}, False, False
            for fc in faces:
                m = match_face(fc.emb, gal, cfg)
                if m["kind"] == "auto":
                    auto[m["family"]] = max(auto.get(m["family"], 0), m["score"])
                elif m["kind"] == "maybe":
                    maybe[m["family"]] = max(maybe.get(m["family"], 0), m["score"])
                elif m["kind"] == "staff":
                    staff = True
                else:
                    nomatch = True
                    if fc.box[2] >= BIG_FACE:
                        unknown.append(fc.emb)
            vids = sorted(int(k[1:]) for k in auto if k[1:].isdigit() and int(k[1:]) in book)
            if vids:
                thumb = thumbdir / f"{f['id']}.jpg"
                sc = 320 / max(small.shape[:2])
                cv2.imwrite(str(thumb), cv2.resize(small, None, fx=min(1, sc), fy=min(1, sc), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 75])
                for vid in vids:
                    key = f"{vid}:{f['id']}"
                    if key not in st["copies"]:
                        gdrive.copy_file(store, f["id"], folder_for(vid))
                        st["copies"][key] = True
                    book[vid]["photos"] += 1
                    if len(book[vid]["thumbs"]) < 8:
                        book[vid]["thumbs"].append(f["id"])
                c["matched"] += 1
                st["files"][f["id"]] = {"s": "matched", "v": vids}
            elif maybe or nomatch:
                if f"r:{f['id']}" not in st["copies"]:
                    gdrive.copy_file(store, f["id"], review_folder())
                    st["copies"][f"r:{f['id']}"] = True
                c["review"] += 1
                st["files"][f["id"]] = {"s": "review"}
            elif staff:
                c["staff_only"] += 1
                st["files"][f["id"]] = {"s": "staff"}
            if i % 10 == 9:
                save_state(date, st)
        JOB.update(done=len(new), current="Making share links")
        bk = st.setdefault("bk", {})  # running totals, so a later run still shows the whole folder
        for b in book.values():
            prior = bk.get(str(b["visit_id"]), {"photos": 0, "thumbs": []})
            b["photos"] += prior["photos"]
            b["thumbs"] = (prior["thumbs"] + [t for t in b["thumbs"] if t not in prior["thumbs"]])[:8]
            bk[str(b["visit_id"])] = {"photos": b["photos"], "thumbs": b["thumbs"]}
            if b["folder_id"]:
                b["link"] = gdrive.share_link(store, b["folder_id"])
        save_state(date, st)
    finally:
        for p in tmpdir.glob("*"):
            p.unlink(missing_ok=True)
        try:
            tmpdir.rmdir()
        except OSError:
            pass

    # what staff must look at
    for b in book.values():
        kids_ref = [x for x in b["children"] if x["is_child"] and x["reference"]]
        if kids_ref and not b["photos"] and st["files"]:
            rep["attention"].append({"kind": "no_photos", "visit_id": b["visit_id"], "household_id": b["household_id"],
                                     "text": f"{b['name']}: no photos were found. Check the folder by hand."})
    if c["review"]:
        rep["attention"].append({"kind": "review", "text": f"{c['review']} photo(s) could not be matched. They were copied to '{REVIEW_NAME}' in the day's folder, for staff to sort by hand."})
    people = _count_people(unknown, cfg.get("cluster", 0.45))
    if people:
        rep["attention"].append({"kind": "unknown_people", "text": f"About {people} other person/people in the photos matched no booking (extra guests, or someone without a reference photo)."})
    if c["unreadable"]:
        rep["attention"].append({"kind": "unreadable", "text": f"{c['unreadable']} file(s) could not be read."})
    if c["videos_skipped"]:
        rep["attention"].append({"kind": "videos", "text": f"{c['videos_skipped']} video(s) were skipped (photos only)."})
    rep["counts"] = {**c, "unknown_people": people}
    rep["bookings"] = [b for b in book.values()]


def _count_people(embs, thr):
    """Rough number of distinct people among unmatched faces (greedy grouping)."""
    centers = []
    for e in embs:
        for ctr in centers:
            if float(ctr @ e) >= thr:
                break
        else:
            centers.append(e)
    return len(centers)
