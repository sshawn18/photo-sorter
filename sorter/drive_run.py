"""One-button run: every booking that still needs photos (sent by the CMS) + the day folders in
Google Drive  ->  ONE Drive folder per booking, named after its children, holding COPIES of
their photos, plus a share link for each.

How it behaves:
  * The day folder for each photo day of each stay is found by the date in its name
    (20261205, 2026-12-05, 12月5日 ... e.g. "20261205稲毛海浜公園"), also inside sub-folders.
  * Faces are matched against the reference photos the CMS holds; staff are ignored.
  * Originals are never moved or changed (copies are made inside Drive; nothing is uploaded from
    this PC). A copy that is already in the booking folder (same name and size) is not made again,
    so running twice, or from two PCs, never doubles anything.
  * Photos are downloaded one at a time only to find faces (Drive's 1600px preview when it can),
    then discarded.
  * Anything unsure goes to "_Needs review" in that day's folder and is listed in the report.
"""
import json
import re
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2

from . import gdrive
from .faces import read_image
from .job import JOB, match_face, safe_name
from .store import DATA

RUNS = DATA / "drive_runs"
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
REVIEW_NAME, GUESTS_NAME = "Needs review", "Guest folders"
# Everything this tool creates lives under ONE folder of its own in My Drive. Google then only needs
# permission to read photos and to manage files THIS app made, never to see-and-delete the rest of Drive.
OUT_NAME = "Magma Photo Sorter"
BIG_FACE = 60  # px: smaller faces are background people and are not counted as "unknown people"
MAX_BOOKINGS, MAX_DATES = 400, 62


class RunError(Exception):
    def __init__(self, kind, msg, candidates=None):
        super().__init__(msg)
        self.kind, self.candidates = kind, candidates or []


# ---- the day's folder -------------------------------------------------------------------------
def day_matches(name, date):
    """True when a folder name carries this date, however it is usually written."""
    y, m, d = (int(x) for x in date.split("-"))
    full = [f"{y}-{m:02d}-{d:02d}", f"{y}{m:02d}{d:02d}", f"{y}-{m}-{d}", f"{m}月{d}日", f"{y}年{m}月{d}日"]
    short = [f"{m:02d}-{d:02d}", f"{m}-{d}", f"{y % 100:02d}{m:02d}{d:02d}", f"{y % 100:02d}-{m:02d}-{d:02d}"]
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


# ---- per-day memory (a speed-up only: Drive itself is the source of truth) -----------------------
def _state_path(date):
    return RUNS / f"{date}.json"


def load_state(date):
    try:
        return json.loads(_state_path(date).read_text(encoding="utf-8"))
    except Exception:
        return {"folder_id": None, "files": {}, "sig": None}


def save_state(date, st):
    RUNS.mkdir(parents=True, exist_ok=True)
    tmp = _state_path(date).with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    tmp.replace(_state_path(date))


# ---- naming ------------------------------------------------------------------------------------
def booking_names(bookings):
    """Folder name per booking: its children (or the family) + the check-in day, e.g.
    'Emma & Ben 20261205'. Unique, sorts by date, and the same on every PC."""
    used, out = set(), {}
    for b in bookings:
        kids = [m["name"] for m in b["members"] if m.get("is_child")]
        base = safe_name(" & ".join(kids) if kids else b["family"], "Guest")
        stamp = b["check_in"].replace("-", "") if b.get("check_in") else ""
        name = safe_name(f"{base} {stamp}".strip())
        if name.lower() in used:
            name = safe_name(f"{base} {stamp} (#{b['visit_id']})")
        used.add(name.lower())
        out[b["visit_id"]] = name
    return out


# ---- the review screen: unsure photos, decided by a person -----------------------------------------------
def _remember_bookings(book):
    """Which bookings the review screen can file a photo under (kept between runs, any PC re-derives it)."""
    path = RUNS / "bookings.json"
    try:
        cur = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        cur = {}
    for vid, b in book.items():
        cur[str(vid)] = {"visit_id": vid, "family": b["family"], "household_id": b["household_id"], "name": b["name"], "dates": b["dates"], "t": time.time()}
    keep = dict(sorted(cur.items(), key=lambda kv: -kv[1].get("t", 0))[:300])
    RUNS.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(keep, ensure_ascii=False), encoding="utf-8")


def _bookings():
    try:
        return json.loads((RUNS / "bookings.json").read_text(encoding="utf-8"))
    except Exception:
        return {}


def _states():
    RUNS.mkdir(parents=True, exist_ok=True)
    for p in sorted(RUNS.glob("????-??-??.json")):
        yield p.stem, load_state(p.stem)


def review_list(store):
    book = _bookings()
    items, done = [], []
    for date, st in _states():
        for fid, e in st.get("files", {}).items():
            if e.get("s") == "review" and e.get("n"):
                sug = [{"visit_id": v, "score": s, "name": book.get(str(v), {}).get("name", ""), "family": book.get(str(v), {}).get("family", "")} for v, s in e.get("sug", []) if str(v) in book]
                items.append({"id": fid, "date": e.get("d", date), "name": e["n"], "sug": sug})
            elif e.get("s") in ("manual", "dismissed") and e.get("n"):
                done.append({"id": fid, "date": e.get("d", date), "name": e["n"], "action": e["s"], "visit_id": (e.get("v") or [None])[0], "t": e.get("t", 0)})
    done.sort(key=lambda x: -x["t"])
    day_books = [{"visit_id": b["visit_id"], "family": b["family"], "name": b["name"], "dates": b["dates"]} for b in book.values()]
    return {"items": items[:400], "total": len(items), "done": done[:20], "bookings": day_books}


def _find_entry(file_id):
    if not ID_RE.match(str(file_id)):
        raise ValueError("Bad photo id.")
    for date, st in _states():
        if file_id in st.get("files", {}):
            return date, st, st["files"][file_id]
    raise ValueError("That photo is no longer in the list.")


def review_assign(store, file_id, visit_id):
    date, st, e = _find_entry(file_id)
    b = _bookings().get(str(visit_id))
    if not b:
        raise ValueError("That booking is not known to this PC yet. Press Sort photos once, then try again.")
    out = gdrive.find_folder(store, OUT_NAME) or gdrive.create_folder(store, OUT_NAME, "root")
    parent = gdrive.find_folder(store, GUESTS_NAME, out) or gdrive.create_folder(store, GUESTS_NAME, out)
    fid = gdrive.find_folder(store, b["name"], parent) or gdrive.create_folder(store, b["name"], parent)
    have = _names(gdrive.list_children(store, fid, "image", 2000))
    copy_id = None
    if (e.get("n"), e.get("z", "")) not in have:
        copy_id = gdrive.copy_file(store, file_id, fid, e.get("n"))
    link = gdrive.share_link(store, fid)
    e.update(s="manual", v=[int(visit_id)], copy=copy_id, t=time.time())
    save_state(date, st)
    return {"ok": True, "link": link, "visit_id": int(visit_id), "family": b["family"], "name": b["name"]}


def review_dismiss(file_id):
    date, st, e = _find_entry(file_id)
    e.update(s="dismissed", t=time.time())
    save_state(date, st)
    return {"ok": True}


def review_undo(store, file_id):
    date, st, e = _find_entry(file_id)
    if e.get("s") == "manual" and e.get("copy"):
        try:
            gdrive.trash_file(store, e["copy"])
        except gdrive.DriveError:
            pass  # already gone: nothing left to undo in Drive
    e.update(s="review")
    e.pop("copy", None)
    e.pop("v", None)
    save_state(date, st)
    return {"ok": True}


# ---- request checking --------------------------------------------------------------------------
def _clean(req):
    today = str(req.get("today", ""))
    if not DATE_RE.match(today):
        raise ValueError("Bad date.")
    bookings = []
    for b in (req.get("bookings") or [])[:MAX_BOOKINGS]:
        if not isinstance(b.get("visit_id"), int) or not isinstance(b.get("members"), list):
            continue
        dates = [d for d in (b.get("dates") or []) if isinstance(d, str) and DATE_RE.match(d)][:31]
        members = [{"person_id": int(m["person_id"]), "name": str(m.get("name", ""))[:80], "is_child": bool(m.get("is_child"))}
                   for m in b["members"] if isinstance(m.get("person_id"), int)]
        bookings.append({"visit_id": b["visit_id"], "family": str(b.get("family", ""))[:80], "household_id": b.get("household_id"),
                         "check_in": b["check_in"] if DATE_RE.match(str(b.get("check_in", ""))) else "",
                         "check_out": b["check_out"] if DATE_RE.match(str(b.get("check_out", ""))) else "",
                         "dates": dates, "members": members, "consent_no": bool(b.get("consent_no")),
                         "photo_link": b.get("photo_link") or None})
    root = req.get("root_id") or gdrive.PASS.get("root")
    if not root or not ID_RE.match(str(root)):
        raise ValueError("The daily photo folder is not set. Ask an admin to set it in the CMS.")
    over = {d: i for d, i in (req.get("folder_overrides") or {}).items() if DATE_RE.match(str(d)) and ID_RE.match(str(i))}
    return {"today": today, "bookings": bookings, "root": str(root), "overrides": over,
            "parents": bool(req.get("include_parents")), "force": bool(req.get("force"))}


def start(store, engine, req):
    if JOB["running"]:
        raise RuntimeError("A sort is already running.")
    cleaned = _clean(req)
    if not gdrive.connected(store):
        raise ValueError("Google Drive is not connected. Ask an admin to connect it in the CMS.")
    JOB.update(running=True, mode="drive", total=0, done=0, current="Starting", error=None, slug="drive", result=None, cancel=False)
    threading.Thread(target=_run, args=(store, engine, cleaned), daemon=True).start()


def _run(store, engine, c):
    rep = {"ok": False, "error": None, "candidates": [], "dates": [], "counts": {}, "bookings": [], "attention": []}
    try:
        _do(store, engine, c, rep)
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
        it = iter(files)
        pending = []
        for f in it:
            pending.append((f, ex.submit(gdrive.fetch_for_match, store, f)))
            if len(pending) >= window:
                break
        i = 0
        while i < len(pending):
            f, fut = pending[i]
            pending[i] = None
            i += 1
            try:
                nf = next(it)
                pending.append((nf, ex.submit(gdrive.fetch_for_match, store, nf)))
            except StopIteration:
                pass
            try:
                yield f, fut.result()
            except Exception as e:
                yield f, e


def _names(files):
    return {(f["name"], str(f.get("size", ""))) for f in files}


def _do(store, engine, c, rep):
    cfg = store.settings
    today, root = c["today"], c["root"]
    JOB.update(current="Finding the day folders in Drive")

    # ---- who is in scope ---------------------------------------------------------------------
    bookings = [b for b in c["bookings"] if b["dates"]]
    declined = [b for b in bookings if b["consent_no"]]
    active = [b for b in bookings if not b["consent_no"]]
    for b in declined:
        rep["attention"].append({"kind": "consent", "visit_id": b["visit_id"], "household_id": b["household_id"], "family": b["family"],
                                 "text": f"{b['family']}: the family said No to photo use, so nothing was sorted for them."})
    if not active:
        rep["attention"].append({"kind": "no_bookings", "text": "No bookings need photos right now."})
        rep["counts"] = {"photos": 0, "new": 0, "matched": 0, "review": 0, "noface": 0, "staff_only": 0, "unreadable": 0, "videos_skipped": 0, "unknown_people": 0}
        return
    names = booking_names(active)
    dates = sorted({d for b in active for d in b["dates"]})[:MAX_DATES]

    # ---- the day folder of every photo day -----------------------------------------------------
    folders = gdrive.list_children(store, root, "folder")
    by_date, missing, ambiguous = {}, [], []
    for d in dates:
        if d in c["overrides"]:
            by_date[d] = {"id": c["overrides"][d], "name": gdrive.get_file(store, c["overrides"][d])["name"]}
            continue
        hits = [f for f in folders if not f["name"].startswith("_") and day_matches(f["name"], d)]
        if len(hits) == 1:
            by_date[d] = hits[0]
        elif not hits:
            missing.append(d)
        else:
            ambiguous.append((d, hits))
    recent = [{"id": f["id"], "name": f["name"]} for f in sorted(folders, key=lambda f: f.get("modifiedTime", ""), reverse=True)[:60]]
    for d, hits in ambiguous:
        rep["attention"].append({"kind": "many_folders", "date": d, "candidates": [{"id": h["id"], "name": h["name"]} for h in hits],
                                 "text": f"Several folders look like {d}: " + ", ".join(h["name"] for h in hits[:4]) + ". Choose the right one."})
    if not by_date and not ambiguous:
        raise RunError("no_folder", "No photo folder was found for " + ", ".join(dates[:4]) + (" ..." if len(dates) > 4 else "")
                       + " in the daily photos folder in Drive. Folder names need the date, like 20261205.", recent)
    if not by_date:
        d, hits = ambiguous[0]
        raise RunError("many_folders", f"Several folders look like {d}. Choose the right one.", [{"id": h["id"], "name": h["name"]} for h in hits])
    for d in missing:
        who = [b["family"] for b in active if d in b["dates"]]
        if d < today:
            rep["attention"].append({"kind": "no_folder", "date": d, "families": who[:6], "candidates": recent[:40],
                                     "text": f"No photo folder for {d} (guests that day: {', '.join(who[:4])}{' ...' if len(who) > 4 else ''}). Name it with the date, like {d.replace('-', '')}."})

    # ---- who can be recognised ---------------------------------------------------------------
    gallery_all = store.gallery()
    staff = [g for g in gallery_all if g.get("role") == "staff"]
    by_person = {g["cms"]["person_id"]: g for g in gallery_all if g.get("cms")}
    book = {}
    for b in active:
        cand = [m for m in b["members"] if m["is_child"] or c["parents"]]
        kids = [m for m in b["members"] if m["is_child"]]
        book[b["visit_id"]] = {
            "visit_id": b["visit_id"], "family": b["family"], "household_id": b["household_id"], "name": names[b["visit_id"]],
            "check_in": b["check_in"], "check_out": b["check_out"], "photo_link": b["photo_link"],
            "children": [{"name": m["name"], "is_child": m["is_child"], "reference": m["person_id"] in by_person} for m in b["members"]],
            "folder_id": None, "link": None, "photos": 0, "added": 0, "thumbs": [], "dates": b["dates"], "_cand": cand,
        }
        for m in kids:
            if m["person_id"] not in by_person:
                rep["attention"].append({"kind": "no_reference", "visit_id": b["visit_id"], "household_id": b["household_id"], "who": m["name"], "family": b["family"],
                                         "text": f"{m['name']} ({b['family']}): no usable reference photo, so their photos can't be found."})

    def gallery_for(date):
        """Staff + the in-scope people of the bookings staying that day (the later check-in wins a shared person)."""
        who = {}
        for b in sorted((x for x in active if date in x["dates"]), key=lambda x: x["check_in"]):
            for m in book[b["visit_id"]]["_cand"]:
                if m["person_id"] in by_person:
                    who[m["person_id"]] = b["visit_id"]
        g = list(staff)
        for pid, vid in who.items():
            g.append({**by_person[pid], "family": f"v{vid}"})
        return g, sorted(who)

    # ---- Drive folders already made (any PC, any earlier run) ---------------------------------------
    out_root = gdrive.find_folder(store, OUT_NAME)
    guests_parent = gdrive.find_folder(store, GUESTS_NAME, out_root) if out_root else None
    have = {}  # visit_id -> {(name, size)}
    if guests_parent:
        for vid, b in book.items():
            fid = gdrive.find_folder(store, b["name"], guests_parent)
            if fid:
                b["folder_id"] = fid
                have[vid] = _names(gdrive.list_children(store, fid, "image", 2000))
    review_have = {}  # day folder id -> names
    review_id = {}

    def our_root():
        nonlocal out_root
        if not out_root:
            out_root = gdrive.create_folder(store, OUT_NAME, "root")
        return out_root

    def folder_for(vid):
        nonlocal guests_parent
        b = book[vid]
        if not b["folder_id"]:
            if not guests_parent:
                guests_parent = gdrive.create_folder(store, GUESTS_NAME, our_root())
            b["folder_id"] = gdrive.find_folder(store, b["name"], guests_parent) or gdrive.create_folder(store, b["name"], guests_parent)
            have.setdefault(vid, set())
        return b["folder_id"]

    def review_for(day):
        day_id = day["id"]
        rname = f"{REVIEW_NAME} {day.get('name') or day_id}"
        if day_id not in review_id:
            rid = gdrive.find_folder(store, rname, out_root) if out_root else None
            if rid:
                review_have[day_id] = _names(gdrive.list_children(store, rid, "image", 2000))
            else:
                review_have[day_id] = set()
            review_id[day_id] = rid
        if not review_id[day_id]:
            review_id[day_id] = gdrive.create_folder(store, rname, our_root())
        return review_id[day_id]

    # ---- list the photos of every day ---------------------------------------------------------------
    JOB.update(current="Listing the photos")
    plan = []
    for d in sorted(by_date):
        day = by_date[d]
        st = load_state(d)
        gal, persons = gallery_for(d)
        sig = ",".join(str(p) for p in persons)
        if c["force"] or st.get("folder_id") != day["id"]:
            st = {"folder_id": day["id"], "files": {}, "sig": sig}
        elif st.get("sig") != sig:  # a reference photo was added/changed: look at the unsure ones again
            st["files"] = {k: v for k, v in st["files"].items() if v.get("s") != "review"}
            st["sig"] = sig
        files = gdrive.list_images_deep(store, day["id"])
        new = [f for f in files if f["id"] not in st["files"]]
        videos = len([f for f in gdrive.list_children(store, day["id"], "any", 5000) if str(f.get("mimeType", "")).startswith("video/")])
        plan.append({"date": d, "day": day, "st": st, "gal": gal, "files": files, "new": new, "videos": videos})
    total_new = sum(len(p["new"]) for p in plan)
    JOB.update(total=total_new, done=0)

    cnt = {"photos": sum(len(p["files"]) for p in plan), "new": total_new, "matched": 0, "review": 0, "noface": 0, "staff_only": 0,
           "unreadable": 0, "videos_skipped": sum(p["videos"] for p in plan), "unknown_people": 0}
    unknown = []
    tmpdir = Path(tempfile.mkdtemp(prefix="ps_drive_"))
    thumbdir = RUNS / "thumbs"
    thumbdir.mkdir(parents=True, exist_ok=True)
    done = 0
    try:
        for p in plan:
            st, day, gal, d = p["st"], p["day"], p["gal"], p["date"]
            in_scope = {b["visit_id"] for b in active if d in b["dates"]}
            for f, got in _prefetch(store, p["new"]):
                if JOB.get("cancel"):
                    raise RunError("cancelled", "Stopped.")
                JOB.update(done=done, current=f"{d}  {f['name']}")
                done += 1
                if isinstance(got, Exception):
                    cnt["unreadable"] += 1
                    st["files"][f["id"]] = {"s": "error"}
                    continue
                blob, is_thumb = got
                tp = tmpdir / ("x" + (".jpg" if is_thumb else (Path(f["name"]).suffix.lower() or ".jpg")))
                tp.write_bytes(blob)
                img = read_image(tp)
                tp.unlink(missing_ok=True)  # the photo itself is never kept
                if img is None:
                    cnt["unreadable"] += 1
                    st["files"][f["id"]] = {"s": "error"}
                    continue
                faces, small = engine.faces(img)
                if not faces:
                    cnt["noface"] += 1
                    st["files"][f["id"]] = {"s": "noface"}
                    continue
                auto, maybe, staff_seen, nomatch = {}, {}, False, False
                for fc in faces:
                    m = match_face(fc.emb, gal, cfg)
                    if m["kind"] == "auto":
                        auto[m["family"]] = max(auto.get(m["family"], 0), m["score"])
                    elif m["kind"] == "maybe":
                        maybe[m["family"]] = max(maybe.get(m["family"], 0), m["score"])
                    elif m["kind"] == "staff":
                        staff_seen = True
                    else:
                        nomatch = True
                        if fc.box[2] >= BIG_FACE:
                            unknown.append(fc.emb)
                vids = sorted(int(k[1:]) for k in auto if k[1:].isdigit() and int(k[1:]) in in_scope)
                size = str(f.get("size", ""))
                if vids or maybe or nomatch:
                    sc = 320 / max(small.shape[:2])
                    cv2.imwrite(str(thumbdir / f"{f['id']}.jpg"),
                                cv2.resize(small, None, fx=min(1, sc), fy=min(1, sc), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 75])
                if vids:
                    for vid in vids:
                        key = (f["name"], size)
                        fid = folder_for(vid)
                        if key not in have[vid]:
                            gdrive.copy_file(store, f["id"], fid, f["name"])
                            have[vid].add(key)
                            book[vid]["added"] += 1
                        if len(book[vid]["thumbs"]) < 8:
                            book[vid]["thumbs"].append(f["id"])
                    cnt["matched"] += 1
                    st["files"][f["id"]] = {"s": "matched", "v": vids}
                elif maybe or nomatch:
                    rid = review_for(day)
                    key = (f["name"], size)
                    if key not in review_have[day["id"]]:
                        gdrive.copy_file(store, f["id"], rid, f["name"])
                        review_have[day["id"]].add(key)
                    cnt["review"] += 1
                    sug = sorted(((int(k[1:]), round(float(v), 2)) for k, v in maybe.items() if k[1:].isdigit() and int(k[1:]) in in_scope), key=lambda x: -x[1])[:3]
                    st["files"][f["id"]] = {"s": "review", "d": d, "n": f["name"], "z": size, "sug": sug, "rid": rid}
                elif staff_seen:
                    cnt["staff_only"] += 1
                    st["files"][f["id"]] = {"s": "staff"}
                if done % 10 == 0:
                    save_state(d, st)
            save_state(d, st)
        JOB.update(done=total_new, current="Making share links")
        for vid, b in book.items():
            b["photos"] = len(have.get(vid, ()))
            if b["folder_id"] and b["photos"]:
                b["link"] = gdrive.share_link(store, b["folder_id"])
        _remember_bookings(book)
    finally:
        for fp in tmpdir.glob("*"):
            fp.unlink(missing_ok=True)
        try:
            tmpdir.rmdir()
        except OSError:
            pass

    # ---- what staff must look at -----------------------------------------------------------------------
    for b in book.values():
        has_kid_ref = any(x["is_child"] and x["reference"] for x in b["children"])
        ended = b["check_out"] and b["check_out"] < today
        if has_kid_ref and not b["photos"] and (ended or any(d in by_date and d < today for d in b["dates"])):
            rep["attention"].append({"kind": "no_photos", "visit_id": b["visit_id"], "household_id": b["household_id"], "name": b["name"],
                                     "text": f"{b['name']}: no photos of them were found in the day folder(s). Check by hand."})
    if cnt["review"]:
        rep["attention"].append({"kind": "review", "text": f"{cnt['review']} photo(s) could not be matched. They were copied to the '{REVIEW_NAME} …' folders inside '{OUT_NAME}' in your My Drive, for staff to sort by hand."})
    cnt["unknown_people"] = _count_people(unknown, cfg.get("cluster", 0.45))
    if cnt["unknown_people"]:
        rep["attention"].append({"kind": "unknown_people", "text": f"About {cnt['unknown_people']} other person/people in the photos matched no booking (extra guests, or someone without a reference photo)."})
    if cnt["unreadable"]:
        rep["attention"].append({"kind": "unreadable", "text": f"{cnt['unreadable']} file(s) could not be read."})
    if cnt["videos_skipped"]:
        rep["attention"].append({"kind": "videos", "text": f"{cnt['videos_skipped']} video(s) were skipped (photos only)."})
    rep["counts"] = cnt
    rep["dates"] = [{"date": p["date"], "folder": p["day"]["name"], "photos": len(p["files"]), "new": len(p["new"])} for p in plan]
    for b in book.values():
        b.pop("_cand", None)
    rep["bookings"] = list(book.values())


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
