"""Photo Sorter - local web app. Binds to 127.0.0.1 only; nothing leaves this PC."""
import csv
import io
import os
import re
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path

from flask import Flask, abort, jsonify, request, send_file, send_from_directory

from flask import Response

from sorter import cluster, cms, drive_run, dupes, files, gdrive, job
from sorter.faces import FaceEngine, crop_face, read_image
from sorter.store import DATA, Store

PORT = int(os.environ.get("PHOTOSORTER_PORT", 5757))
app = Flask(__name__, template_folder="templates")
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
store = Store()
engine = FaceEngine()
OK_HOSTS = {f"127.0.0.1:{PORT}", f"localhost:{PORT}"}


def paired_origins():
    o = set(store.settings.get("cms_origins", []))
    try:  # written by the installer that was downloaded from the CMS itself
        f = DATA / "cms_origin.txt"
        c = clean_origin(f.read_text(encoding="utf-8-sig").strip()) if f.exists() else None
        if c:
            o.add(c)
    except OSError:
        pass
    return o


def clean_origin(o):
    """'https://cms.example.com' or http://localhost:3111 - scheme + host[:port] only, else None."""
    from urllib.parse import urlsplit
    try:
        u = urlsplit((o or "").strip())
    except ValueError:
        return None
    if u.scheme not in ("http", "https") or not u.hostname or u.path not in ("", "/") or u.query or u.fragment or u.username:
        return None
    if u.scheme == "http" and u.hostname not in ("localhost", "127.0.0.1"):
        return None  # a plain-http CMS is only allowed on this PC
    return f"{u.scheme}://{u.netloc}"


@app.before_request
def guard():
    # Blocks other websites from talking to this local app (CSRF / DNS rebinding).
    # The ONLY exception: a CMS address you confirmed yourself on the /pair page.
    if request.host not in OK_HOSTS:
        abort(403)
    o = request.headers.get("Origin")
    ok_origin = (not o) or o.split("//", 1)[-1] in OK_HOSTS or o in paired_origins()
    if request.method == "OPTIONS":
        if not (o and o in paired_origins()):
            abort(403)
        return Response(status=204)
    if request.method != "GET" and not ok_origin:
        abort(403)


@app.after_request
def cors(resp):
    resp.headers["X-Frame-Options"] = "DENY"  # nobody may frame this app (clickjacking the /pair button)
    o = request.headers.get("Origin")
    if o and o in paired_origins():
        resp.headers["Access-Control-Allow-Origin"] = o
        resp.headers["Vary"] = "Origin"
        resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
        resp.headers["Access-Control-Allow-Methods"] = "GET, POST, DELETE, OPTIONS"
        resp.headers["Access-Control-Allow-Private-Network"] = "true"
    return resp


def err(msg, code=400):
    return jsonify({"error": msg}), code


@app.get("/")
def index():
    return (Path(app.root_path) / "templates" / "index.html").read_text(encoding="utf-8")


@app.get("/api/state")
def state():
    kids = [{**c, "crops": store.face_files(c["id"])} for c in store.children]
    pub = {k: v for k, v in store.settings.items() if k not in ("cms_token", "gd_client_secret")}
    link = {"cms": {"connected": cms.configured(store), "url": store.settings.get("cms_url", ""), "paired": sorted(paired_origins())},
            "drive": {"configured": gdrive.configured(store), "connected": gdrive.connected(store), "pass": gdrive.pass_valid(), "root": store.settings.get("gd_root_name", "")}}
    return jsonify(children=kids, settings=pub, link=link, events=store.list_events(),
                   families=sorted({c["family"] for c in store.children if c.get("role") != "staff"}), job=job.JOB, platform=sys.platform)


@app.post("/api/children")
def add_child():
    name = request.form.get("name", "").strip()
    family = request.form.get("family", "").strip() or name  # default: the child's name is also the folder name
    email = request.form.get("email", "").strip()
    cid = request.form.get("id")
    if not cid and not name:
        return err("Name is required.")
    embs, crops, bad = [], [], 0
    for f in request.files.getlist("photos"):
        tmp = DATA / "_upload.tmp"
        f.save(tmp)
        img = read_image(tmp)
        tmp.unlink(missing_ok=True)  # the reference photo itself is never kept
        faces, small = engine.faces(img, min_px=48) if img is not None else ([], None)
        if not faces:
            bad += 1
            continue
        big = max(faces, key=lambda x: x.box[2] * x.box[3])
        embs.append(big.emb)
        crops.append(crop_face(small, big.box))
    if not embs:
        return err("No clear face found in the photo(s). Use a sharp, front-facing photo.")
    role = "staff" if request.form.get("role") == "staff" else "child"
    c = store.get(cid) if cid else store.add_child(name, family, email, role)
    if c is None:
        return err("Unknown child", 404)
    if request.form.get("cms_person_id", "").isdigit():
        sig = request.form.get("cms_photo_sig", "")
        c["cms"] = {"person_id": int(request.form["cms_person_id"]), "household_id": int(request.form.get("cms_household_id") or 0),
                    "sig": sig if re.fullmatch(r"[0-9,]{0,100}", sig) else ""}  # which CMS photos this was made from (so a changed photo is re-read)
    if re.fullmatch(r"[a-f0-9]{32}", request.form.get("cms_staff_id", "")):
        c["cms_staff"] = request.form["cms_staff_id"]  # this staff member comes from the CMS list
    store.add_faces(c["id"], embs, crops)
    return jsonify(ok=True, added=len(embs), skipped=bad)


@app.delete("/api/children/<cid>")
def del_child(cid):
    store.delete_child(cid)
    return jsonify(ok=True)


@app.get("/faces/<name>")
def face_img(name):
    return send_from_directory(DATA / "faces", name)


@app.post("/api/settings")
def set_settings():
    d = request.get_json(force=True)
    for k, lo, hi in (("auto", 0.3, 0.9), ("review", 0.1, 0.8), ("margin", 0.0, 0.3)):
        if k in d:
            store.settings[k] = min(hi, max(lo, float(d[k])))
    if "cluster" in d:
        store.settings["cluster"] = min(0.8, max(0.25, float(d["cluster"])))
    if "staff_groups" in d:
        store.settings["staff_groups"] = bool(d["staff_groups"])
    if d.get("lang") in ("en", "ja"):
        store.settings["lang"] = d["lang"]
    store.save_settings()
    return jsonify(ok=True)


def open_path(path):
    """Open a folder in Explorer (Windows), Finder (Mac) or the file manager (Linux)."""
    if sys.platform.startswith("win"):
        os.startfile(path)
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def choose_folder():
    if sys.platform == "darwin":  # native Finder dialog; doesn't need Tk
        p = subprocess.run(["osascript", "-e", "tell me to activate", "-e", 'POSIX path of (choose folder with prompt "Photo Sorter")'],
                           capture_output=True, text=True)
        return p.stdout.strip().rstrip("/") if p.returncode == 0 else ""
    code = ("import tkinter as t, tkinter.filedialog as d; r=t.Tk(); r.withdraw(); r.attributes('-topmost',True);"
            "print(d.askdirectory() or '')")
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    return p.stdout.strip().replace("/", os.sep)


@app.post("/api/pick-folder")
def pick_folder():
    try:
        return jsonify(path=choose_folder())
    except Exception:
        return err("Couldn't open the folder picker. Type or paste the folder path instead.")


@app.post("/api/sort")
def sort():
    d = request.get_json(force=True)
    try:
        slug = job.start_sort(store, engine, d.get("name") or "event", d.get("srcs") or d.get("src", ""), d.get("out", ""), bool(d.get("videos")),
                              dupes.level(d.get("skip_dupes")))
    except (ValueError, RuntimeError) as e:
        return err(str(e))
    return jsonify(ok=True, slug=slug)


@app.post("/api/cluster")
def cluster_start():
    d = request.get_json(force=True)
    try:
        slug = cluster.start_cluster(store, engine, d.get("name") or "event", d.get("srcs") or d.get("src", ""), d.get("out", ""), bool(d.get("videos")),
                                     dupes.level(d.get("skip_dupes")))
    except (ValueError, RuntimeError) as e:
        return err(str(e))
    return jsonify(ok=True, slug=slug)


@app.get("/api/cluster")
def cluster_list():
    return jsonify(sessions=cluster.list_sessions())


@app.get("/api/cluster/<slug>")
def cluster_view(slug):
    try:
        return jsonify(cluster.view(store, slug))
    except ValueError as e:
        return err(str(e), 404)


@app.get("/ccrop/<slug>/<int:k>.jpg")
def cluster_crop(slug, k):
    return send_from_directory(cluster.crop_dir(slug), f"{k}.jpg")


@app.get("/cnf/<slug>/<int:i>.jpg")
def cluster_nf(slug, i):
    p = cluster.nf_dir(slug) / f"{i}.jpg"
    if not p.exists():  # sessions made before previews existed: build it now
        try:
            data = files.small_jpeg(cluster.file_source(slug, i))
        except ValueError:
            abort(404)
        if data is None:
            abort(404)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    return send_file(p, mimetype="image/jpeg")


@app.post("/api/cluster/<slug>/apply")
def cluster_apply(slug):
    try:
        return jsonify(ok=True, **cluster.apply(store, slug, (d := request.get_json(force=True)).get("groups", []), d.get("manual", [])))
    except Exception as e:
        return err(str(e))


@app.delete("/api/cluster/<slug>")
def cluster_discard(slug):
    cluster.discard(slug)
    return jsonify(ok=True)


@app.get("/api/job")
def job_state():
    return jsonify(job.JOB)


@app.get("/api/events/<slug>")
def event(slug):
    ev = store.load_event(slug)
    if not ev:
        return err("Not found", 404)
    ev = {**ev, "share": job.share_rows(store, ev)}
    return jsonify(ev)


@app.get("/thumb/<slug>/<int:i>.jpg")
def thumb(slug, i):
    return send_from_directory(DATA / "thumbs" / job.safe_name(slug), f"{i}.jpg")


@app.post("/api/events/<slug>/review/<int:i>")
def review(slug, i):
    try:
        job.resolve_review(store, slug, i, request.get_json(force=True).get("families", []))
    except Exception as e:
        return err(str(e))
    return jsonify(ok=True)


@app.get("/api/events/<slug>/share.csv")
def share_csv(slug):
    p = DATA / "events" / f"{job.safe_name(slug)}_share.csv"
    if not p.exists():
        abort(404)
    return send_file(p, as_attachment=True, download_name=p.name)


def jpeg_response(data):
    if data is None:
        abort(404)
    return Response(data, mimetype="image/jpeg", headers={"Cache-Control": "private, max-age=300"})


@app.get("/api/events/<slug>/folders")
def folders(slug):
    try:
        return jsonify(files.list_folders(store, slug))
    except ValueError as e:
        return err(str(e), 404)


@app.get("/bthumb/<slug>.jpg")
def bthumb(slug):
    try:
        p = files.thumb_path(store, slug, request.args.get("f", ""), request.args.get("n", ""))
    except ValueError:
        abort(404)
    return send_file(p, mimetype="image/jpeg") if p else abort(404)


@app.get("/bfull/<slug>.jpg")
def bfull(slug):
    try:
        p = files.full_path(store, slug, request.args.get("f", ""), request.args.get("n", ""))
    except ValueError:
        abort(404)
    return jpeg_response(files.full_jpeg(p))


@app.post("/api/events/<slug>/files")
def move_files(slug):
    d = request.get_json(force=True)
    try:
        n = files.transfer(store, slug, d.get("items", []), d.get("dest", ""), d.get("mode", "move"))
    except ValueError as e:
        return err(str(e))
    return jsonify(ok=True, done=n)


@app.get("/api/undo")
def undo_state():
    return jsonify(undo=files.undo_info())


@app.post("/api/undo")
def undo():
    try:
        return jsonify(ok=True, **files.undo_last(store))
    except ValueError as e:
        return err(str(e))


@app.post("/api/rename")
def rename():
    d = request.get_json(force=True)
    try:
        return jsonify(ok=True, folders=files.rename_family(store, d.get("old", ""), d.get("new", "")))
    except ValueError as e:
        return err(str(e))


@app.post("/api/events/<slug>/folder")
def new_folder(slug):
    try:
        return jsonify(ok=True, name=files.create_folder(store, slug, request.get_json(force=True).get("name", "")))
    except ValueError as e:
        return err(str(e))


@app.get("/cphoto/<slug>/<int:k>.jpg")
def cluster_photo(slug, k):
    try:
        return jpeg_response(files.full_jpeg(cluster.face_source(slug, k)))
    except ValueError:
        abort(404)


@app.get("/cnfphoto/<slug>/<int:i>.jpg")
def cluster_nf_photo(slug, i):
    try:
        return jpeg_response(files.full_jpeg(cluster.file_source(slug, i)))
    except ValueError:
        abort(404)


@app.get("/ephoto/<slug>/<int:i>.jpg")
def event_photo(slug, i):
    ev = store.load_event(job.safe_name(slug))
    it = next((x for x in (ev or {}).get("items", []) if x["id"] == i), None)
    if not it:
        abort(404)
    return jpeg_response(files.full_jpeg(job.file_path(ev, it["rel"], it.get("path"))))


@app.post("/api/open")
def open_folder():
    path = Path(request.get_json(force=True).get("path", ""))
    allowed = [Path(e["out"]).resolve() for e in map(lambda s: store.load_event(s["slug"]), store.list_events()) if e]
    if not path.is_dir() or not any(a == path.resolve() or a in path.resolve().parents for a in allowed):
        return err("Not allowed")
    open_path(path)
    return jsonify(ok=True)


@app.get("/pair")
def pair_page():
    from markupsafe import escape
    o = clean_origin(request.args.get("origin"))
    if not o:
        return "<!doctype html><meta charset=utf-8><body style='font-family:sans-serif;padding:40px'>Missing or invalid CMS address.", 400
    done = o in paired_origins()
    body = (f"<p><b>{escape(o)}</b> is already allowed. You can close this tab.</p>" if done else
            f"<p>Allow the CMS at <b>{escape(o)}</b> to use Photo Sorter on this PC?</p>"
            "<p style='color:#555'>It will be able to start sorts and add faces here, only while you are signed in to that CMS in this browser. "
            "Photos and face data still never leave this PC.</p>"
            "<button id=ok style='padding:10px 18px;font-size:16px'>Allow</button> <span id=m></span>"
            f"<script>document.getElementById('ok').onclick=async()=>{{const r=await fetch('/api/pair',{{method:'POST',headers:{{'Content-Type':'application/json'}},body:JSON.stringify({{origin:{__import__('json').dumps(o)}}})}});"
            "document.getElementById('m').textContent=r.ok?'Done. Go back to the CMS tab and reload it.':'Could not save.';}</script>")
    return f"<!doctype html><meta charset=utf-8><body style='font-family:sans-serif;padding:40px;max-width:560px'><h2>Photo Sorter</h2>{body}"


@app.post("/api/pair")
def pair():
    o = clean_origin((request.get_json(force=True, silent=True) or {}).get("origin"))
    if not o:
        return err("Invalid CMS address.")
    store.settings["cms_origins"] = sorted(paired_origins() | {o})
    store.save_settings()
    return jsonify(ok=True)


@app.post("/api/pair/remove")
def unpair():
    o = (request.get_json(force=True, silent=True) or {}).get("origin")
    store.settings["cms_origins"] = sorted(paired_origins() - {o})
    store.save_settings()
    return jsonify(ok=True)


@app.post("/api/import/stays")
def import_stays():
    """The CMS page hands over today's stays (family -> stay id), so links can be attached later."""
    m = store._load("cms_stays.json", {})
    for s in (request.get_json(force=True, silent=True) or {}).get("stays", []):
        fam, vid = str(s.get("family", "")).strip(), s.get("visit_id")
        if fam and isinstance(vid, int):
            m[fam] = {"visit_id": vid, "household_id": s.get("household_id"), "check_in": s.get("check_in", ""), "check_out": s.get("check_out", ""), "link": s.get("link")}
    store._save("cms_stays.json", m)
    return jsonify(ok=True, stays=len(m))


@app.post("/api/cms/connect")
def cms_connect():
    d = request.get_json(force=True)
    try:
        n = cms.connect(store, d.get("url"), d.get("token"))
    except cms.CmsError as e:
        return err(str(e))
    return jsonify(ok=True, stays=n)


@app.post("/api/cms/disconnect")
def cms_disconnect():
    cms.disconnect(store)
    return jsonify(ok=True)


@app.post("/api/cms/sync")
def cms_sync():
    if job.JOB["running"]:
        return err("A sort is running. Try again when it is done.")
    d = request.get_json(force=True, silent=True) or {}
    try:
        return jsonify(ok=True, **cms.sync(store, engine, d.get("date") or None))
    except cms.CmsError as e:
        return err(str(e))


@app.post("/api/drive/connect")
def drive_connect():
    d = request.get_json(force=True)
    cid, sec = (d.get("client_id") or "").strip(), (d.get("client_secret") or "").strip()
    if cid and sec:
        store.settings["gd_client_id"], store.settings["gd_client_secret"] = cid, sec
        store.save_settings()
    if not gdrive.configured(store):
        return err("Paste the Google client ID and client secret first.")
    return jsonify(ok=True, url=gdrive.auth_url(store, request.host_url + "oauth/google", "ps"))


@app.get("/oauth/google")
def oauth_google():
    code = request.args.get("code", "")
    try:
        if request.args.get("state") != "ps" or not code:
            raise gdrive.DriveError("Sign-in was cancelled.")
        gdrive.exchange(store, code, request.host_url + "oauth/google")
        msg = "Google Drive is connected. You can close this tab and go back to Photo Sorter."
    except gdrive.DriveError as e:
        msg = str(e)
    from markupsafe import escape
    return f"<!doctype html><meta charset=utf-8><body style='font-family:sans-serif;padding:40px'><h2>Photo Sorter</h2><p>{escape(msg)}</p>"


@app.post("/api/drive/disconnect")
def drive_disconnect():
    gdrive.disconnect(store)
    return jsonify(ok=True)


@app.post("/api/events/<slug>/publish")
def publish(slug):
    """Find each family's folder in Google Drive, turn on its share link, and write the link onto the stay in the CMS."""
    ev = store.load_event(slug)
    if not ev:
        return err("Unknown event", 404)
    if not gdrive.connected(store):
        return err("Connect Google Drive first (Settings & privacy -> Google Drive).")
    rows, push = [], []
    try:
        root = gdrive.find_folder(store, Path(ev["out"]).name)
        for r in job.share_rows(store, ev):
            fam = r["family"]
            stay = cms.stay_for(store, fam)
            if not stay:
                rows.append({"family": fam, "status": "no_stay"})
                continue
            fid = gdrive.find_folder(store, job.safe_name(fam), root) if root else None
            if not fid:
                rows.append({"family": fam, "status": "not_in_drive"})
                continue
            link = gdrive.share_link(store, fid)
            push.append({"visit_id": stay["visit_id"], "url": link})
            rows.append({"family": fam, "status": "linked", "link": link, "visit_id": stay["visit_id"]})
        if push and cms.configured(store):  # with a key Photo Sorter writes the links itself; otherwise the CMS page does
            res = {x["visit_id"]: x for x in cms.push_links(store, push)}
            for r in rows:
                if r["status"] == "linked" and not res.get(r["visit_id"], {}).get("ok"):
                    r["status"] = "cms_refused"
    except (gdrive.DriveError, cms.CmsError) as e:
        return err(str(e))
    return jsonify(ok=True, rows=rows, drive_folder_found=bool(root))


@app.post("/api/drive/setup")
def drive_setup():
    """Where the daily photo folders live in Drive: paste the folder's link (or its exact name)."""
    import re
    raw = ((request.get_json(force=True, silent=True) or {}).get("root") or "").strip()
    if not raw:
        return err("Paste the link of the Drive folder that holds the daily photo folders.")
    m = re.search(r"folders/([A-Za-z0-9_-]{10,})", raw) or re.search(r"[?&]id=([A-Za-z0-9_-]{10,})", raw)
    try:
        fid = m.group(1) if m else (raw if re.fullmatch(r"[A-Za-z0-9_-]{25,}", raw) else gdrive.find_folder(store, raw))
        if not fid:
            return err("No folder with that name was found in Drive. Paste the folder's link instead.")
        f = gdrive.get_file(store, fid)
    except gdrive.DriveError as e:
        return err(str(e))
    if f.get("mimeType") != gdrive.FOLDER:
        return err("That is not a folder.")
    store.settings["gd_root_id"], store.settings["gd_root_name"] = f["id"], f["name"]
    store.save_settings()
    return jsonify(ok=True, name=f["name"])


@app.post("/api/run")
def run_day():
    """The one-button run (see sorter/drive_run.py). The CMS page sends the day's bookings; progress is on /api/job."""
    try:
        drive_run.start(store, engine, request.get_json(force=True, silent=True) or {})
    except (ValueError, RuntimeError) as e:
        return err(str(e))
    return jsonify(ok=True)


@app.post("/api/run/cancel")
def run_cancel():
    job.JOB["cancel"] = True
    return jsonify(ok=True)


@app.get("/api/run/thumb/<fid>.jpg")
def run_thumb(fid):
    if not drive_run.ID_RE.match(fid):
        abort(404)
    return send_from_directory((drive_run.RUNS / "thumbs").resolve(), f"{fid}.jpg")


@app.get("/api/review")
def review_items():
    """Photos the run was unsure about, with the bookings they most likely belong to."""
    return jsonify(drive_run.review_list(store))


def _review(fn, *a):
    if job.JOB.get("running"):
        return err("A sort is running. Try again when it has finished.")
    try:
        return jsonify(fn(*a))
    except (ValueError, gdrive.DriveError) as e:
        return err(str(e))


@app.post("/api/review/assign")
def review_assign():
    d = request.get_json(force=True, silent=True) or {}
    if not isinstance(d.get("visit_id"), int):
        return err("Choose a booking.")
    return _review(drive_run.review_assign, store, str(d.get("file_id", "")), d["visit_id"])


@app.post("/api/review/dismiss")
def review_dismiss():
    d = request.get_json(force=True, silent=True) or {}
    return _review(drive_run.review_dismiss, str(d.get("file_id", "")))


@app.post("/api/review/undo")
def review_undo():
    d = request.get_json(force=True, silent=True) or {}
    return _review(drive_run.review_undo, store, str(d.get("file_id", "")))


@app.post("/api/drive/pass")
def drive_pass():
    """The CMS's shared Google sign-in, as a short-lived token (kept in memory only)."""
    d = request.get_json(force=True, silent=True) or {}
    try:
        gdrive.set_pass(d.get("access_token"), d.get("expires_at"), d.get("root_id"))
    except (gdrive.DriveError, TypeError, ValueError) as e:
        return err(str(e))
    return jsonify(ok=True)


@app.post("/api/wipe")
def wipe():
    if request.get_json(force=True).get("confirm") != "DELETE":
        return err("Type DELETE to confirm.")
    store.wipe_all()
    return jsonify(ok=True)


if __name__ == "__main__":
    if "--no-browser" not in sys.argv:
        threading.Timer(1.2, lambda: webbrowser.open(f"http://127.0.0.1:{PORT}/")).start()
    app.run(host="127.0.0.1", port=PORT, threaded=True)
