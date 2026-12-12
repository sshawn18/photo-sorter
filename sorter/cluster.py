"""Group faces without reference photos: find every face in an event, cluster similar
faces into 'people', let a human name each group once, then sort into family folders.
Face data for a session is deleted as soon as it is applied or discarded."""
import json
import shutil
import threading
from datetime import datetime
from pathlib import Path

import cv2
import numpy as np
from scipy.cluster.hierarchy import fcluster, linkage

from . import job as J
from .faces import VID_EXT, crop_face, read_image, sample_video
from .store import DATA

CDIR = DATA / "clusters"


def _paths(slug):
    slug = J.safe_name(slug)
    return CDIR / slug, CDIR / f"{slug}.json"


def start_cluster(store, engine, name, srcs, out_root, videos=False, dup_level=None):
    if J.JOB["running"]:
        raise RuntimeError("A job is already running.")
    slug, srcs, out, items = J.prepare(name, srcs, out_root, videos)
    J.JOB.update(running=True, mode="cluster", total=len(items), done=0, current="", error=None, slug=slug)
    threading.Thread(target=_run, args=(store, engine, slug, name, srcs, out, items, dup_level), daemon=True).start()
    return slug


def _run(store, engine, slug, name, srcs, out, items, dup_level=None):
    try:
        skipped = []
        if dup_level is not None:
            items, skipped = J.drop_duplicates(items, dup_level)
        d, meta = _paths(slug)
        shutil.rmtree(d, ignore_errors=True)
        (d / "crops").mkdir(parents=True)
        (d / "nf").mkdir()
        embs, faces, nframes, vids = [], [], [], []
        for i, (p, _rel) in enumerate(items):
            J.JOB.update(done=i, current=p.name)
            vid = p.suffix.lower() in VID_EXT
            vids.append(vid)
            try:
                frames = sample_video(p, step_s=2.0, max_samples=12) if vid else [read_image(p)]
            except Exception:
                frames = []
            frames = [f for f in frames if f is not None]
            nframes.append(len(frames))
            got = 0
            for fr in frames:
                fs, small = engine.faces(fr, min_px=48)
                for f in fs:
                    k = len(embs)
                    embs.append(f.emb)
                    (d / "crops" / f"{k}.jpg").write_bytes(crop_face(small, f.box))
                    faces.append({"fi": i, "k": k, "q": f.box[2] * f.box[3] * f.det})
                    got += 1
            if got == 0 and frames:  # thumbnail so a human can place it by hand
                im = frames[0]
                s = 300 / max(im.shape[:2])
                if s < 1:
                    im = cv2.resize(im, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
                cv2.imwrite(str(d / "nf" / f"{i}.jpg"), im, [cv2.IMWRITE_JPEG_QUALITY, 80])
        E = np.array(embs, np.float32).reshape(-1, 128)
        if len(E) >= 2:
            labels = fcluster(linkage(E, "average", metric="cosine"), t=1 - store.settings["cluster"], criterion="distance")
        else:
            labels = np.ones(len(E), int)
        np.save(d / "emb.npy", E)
        groups = {}
        for f, lab in zip(faces, labels):
            groups.setdefault(int(lab), []).append(f["k"])
        gallery = store.gallery()
        clusters = []
        for cid, ks in groups.items():
            c = {"id": cid, "faces": ks, "suggest": None}
            cen = E[ks].mean(0)
            cen /= np.linalg.norm(cen) + 1e-9
            best = max(((float((g["embs"] @ cen).max()), g) for g in gallery), key=lambda t: t[0], default=None)
            if best and best[0] >= store.settings["review"]:
                c["suggest"] = {"child_id": best[1]["id"], "name": best[1]["name"], "score": round(best[0], 3)}
            clusters.append(c)
        meta.write_text(json.dumps({
            "slug": slug, "name": name, "src": str(srcs[0]), "srcs": [str(s) for s in srcs], "out": str(out),
            "created": datetime.now().isoformat(timespec="seconds"),
            "files": [rel for _p, rel in items], "paths": [str(p) for p, _rel in items],
            "dups": [{"path": str(p), "rel": rel, "of": of} for p, rel, of in skipped], "vids": vids, "nframes": nframes,
            "faces": faces, "clusters": clusters}), encoding="utf-8")
    except Exception as e:
        J.JOB["error"] = str(e)
    finally:
        J.JOB["running"] = False


def list_sessions():
    out = []
    for p in sorted(CDIR.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
        try:
            m = json.loads(p.read_text(encoding="utf-8"))
            out.append({"slug": m["slug"], "name": m["name"], "created": m["created"], "clusters": len(m["clusters"])})
        except Exception:
            pass
    return out


def _load(slug):
    d, meta = _paths(slug)
    if not meta.exists():
        raise ValueError("Grouping session not found.")
    return json.loads(meta.read_text(encoding="utf-8"))


def view(store, slug):
    m = _load(slug)
    q = {f["k"]: f for f in m["faces"]}
    auto = store.settings["auto"]
    cl = []
    for c in m["clusters"]:
        fis = {q[k]["fi"] for k in c["faces"]}
        ks = sorted(c["faces"], key=lambda k: -q[k]["q"])
        cl.append({"id": c["id"], "faces": ks[:40], "n_faces": len(ks), "n_files": len(fis),
                   "suggest": c["suggest"], "prefill": bool(c["suggest"] and c["suggest"]["score"] >= auto)})
    cl.sort(key=lambda c: (-c["n_files"], -c["n_faces"]))
    d, _ = _paths(slug)
    withface = {f["fi"] for f in m["faces"]}
    nofaces = [{"fi": i, "rel": rel, "thumb": True}
               for i, rel in enumerate(m["files"]) if i not in withface]
    return {"slug": m["slug"], "name": m["name"], "total": len(m["files"]), "noface": len(nofaces),
            "nofaces": nofaces, "out_dir": m["out"], "clusters": cl, "dups": len(m.get("dups", []))}


def crop_dir(slug):
    return _paths(slug)[0] / "crops"


def _fpath(m, i):
    return J.file_path(m, m["files"][i], m["paths"][i] if m.get("paths") else None)


def file_source(slug, fi):
    m = _load(slug)
    if not 0 <= fi < len(m["files"]):
        raise ValueError("Unknown file")
    return _fpath(m, fi)


def face_source(slug, k):
    m = _load(slug)
    f = next((f for f in m["faces"] if f["k"] == k), None)
    if f is None:
        raise ValueError("Unknown face")
    return _fpath(m, f["fi"])


def nf_dir(slug):
    return _paths(slug)[0] / "nf"


def discard(slug):
    d, meta = _paths(slug)
    shutil.rmtree(d, ignore_errors=True)
    meta.unlink(missing_ok=True)


def apply(store, slug, groups, manual=()):
    """groups: [{cluster_ids, child_id | (name, family, email), drop:[face ids]}]"""
    m = _load(slug)
    d, _ = _paths(slug)
    E = np.load(d / "emb.npy")
    by_id = {c["id"]: c for c in m["clusters"]}
    face_family, face_staff = {}, {}
    new_kids = 0
    for g in groups:
        drop = set(g.get("drop", []))
        ks = [k for cid in g.get("cluster_ids", []) if cid in by_id for k in by_id[cid]["faces"] if k not in drop]
        if not ks:
            continue
        child = store.get(g["child_id"]) if g.get("child_id") else None
        if child is None:
            name = (g.get("name") or "").strip()
            if not name:
                continue  # unnamed groups are skipped
            child = store.add_child(name, name, (g.get("email") or "").strip(), "staff" if g.get("staff") else "child")
            new_kids += 1
        sub = E[ks]
        cen = sub.mean(0)
        cen /= np.linalg.norm(cen) + 1e-9
        pick = np.argsort(-(sub @ cen))[:6]  # most typical faces become the reference samples
        store.add_faces(child["id"], sub[pick], [(d / "crops" / f"{ks[i]}.jpg").read_bytes() for i in pick])
        for k in ks:
            if child.get("role") == "staff":
                face_staff[k] = child["name"]
            else:
                face_family[k] = child["family"]
    per_file, has_face, staff_in = {}, set(), {}
    for f in m["faces"]:
        has_face.add(f["fi"])
        if f["k"] in face_staff:
            staff_in.setdefault(f["fi"], set()).add(face_staff[f["k"]])
        fam = face_family.get(f["k"])
        if fam:
            per_file.setdefault(f["fi"], {}).setdefault(fam, 0)
            per_file[f["fi"]][fam] += 1
    known = {c["family"] for c in store.children if c.get("role") != "staff"}
    hand = {}  # file index -> families chosen by hand for photos the AI could not read
    for x in manual:
        fams = sorted({f for f in x.get("families", []) if f in known})
        if fams and 0 <= x.get("fi", -1) < len(m["files"]):
            hand[x["fi"]] = fams
    out = Path(m["out"])
    counts = {"sorted": 0, "review": 0, "noface": 0, "nomatch": 0, "error": 0, "staff": 0, "duplicate": 0}
    make_staff = store.settings.get("staff_groups", True)
    for dp in m.get("dups", []):  # skipped as duplicates: kept aside, never sent to a family
        if Path(dp["path"]).is_file():
            J.copy_unique(Path(dp["path"]), out / "_Skipped duplicates")
            counts["duplicate"] += 1
    for i, rel in enumerate(m["files"]):
        need = 2 if m["vids"][i] and m["nframes"][i] >= 4 else 1
        fams = sorted(f for f, n in per_file.get(i, {}).items() if n >= need)
        p = _fpath(m, i)
        if make_staff:
            for sname in sorted(staff_in.get(i, ())):
                J.copy_unique(p, out / "_Staff" / J.safe_name(sname))
        if i in hand and i not in has_face:
            for f in hand[i]:
                J.copy_unique(p, out / J.safe_name(f))
            counts["sorted"] += 1
        elif fams:
            for f in fams:
                J.copy_unique(p, out / J.safe_name(f))
            counts["sorted"] += 1
        elif i in staff_in:  # only staff recognised: ignored for families, not an unknown face
            counts["staff"] += 1
        elif i in has_face:
            J.copy_unique(p, out / "_Unsorted" / "No match")
            counts["nomatch"] += 1
        else:
            J.copy_unique(p, out / "_Unsorted" / "No face")
            counts["noface"] += 1
    ev = {"slug": m["slug"], "name": m["name"], "src": m["src"], "srcs": m.get("srcs", [m["src"]]), "out": m["out"], "counts": counts,
          "created": datetime.now().isoformat(timespec="seconds"), "items": []}
    store.save_event(ev)
    J.write_share_csv(store, ev)
    discard(slug)  # face crops + embeddings for this session are deleted now
    return {"counts": counts, "new_children": new_kids}
