"""Link to the MAGMA CMS (https://.../api/sorter). Standard library only.

Photos and face data never leave this PC. What goes OUT to the CMS is only the
Google Drive folder link for a stay. What comes IN is the day's guest list
(family name, member names, which are children) and the CMS's face photos for
those members, which are turned into face numbers here and then discarded."""
import json
import urllib.error
import urllib.request
from datetime import date as _date

from .faces import crop_face, read_image
from .store import DATA


class CmsError(Exception):
    pass


def configured(store):
    return bool(store.settings.get("cms_url") and store.settings.get("cms_token"))


def _call(store, path, method="GET", body=None, raw=False, timeout=30):
    if not configured(store):
        raise CmsError("The CMS is not connected yet (Settings -> CMS connection).")
    url = store.settings["cms_url"].rstrip("/") + "/api/sorter" + path
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": "Bearer " + store.settings["cms_token"],
        "Content-Type": "application/json", "User-Agent": "PhotoSorter"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            payload = r.read()
    except urllib.error.HTTPError as e:
        if e.code == 401:
            raise CmsError("The CMS refused the key. Make a new key in the CMS (AI agents screen) with the Photo Sorter option ticked.")
        if e.code == 404 and path.startswith("/guests"):
            raise CmsError("The CMS has the Photo Sorter connection switched off (SORTER_API_ENABLED), or the address is wrong.")
        raise CmsError(f"The CMS answered with an error ({e.code}).")
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise CmsError(f"Could not reach the CMS: {getattr(e, 'reason', e)}")
    return payload if raw else json.loads(payload.decode("utf-8"))


def connect(store, url, token):
    url = (url or "").strip().rstrip("/")
    token = (token or "").strip()
    if not url.startswith(("https://", "http://127.0.0.1", "http://localhost")):
        raise CmsError("The CMS address must start with https:// (e.g. https://cms.magma-resort.com).")
    if not token:
        raise CmsError("Paste the key from the CMS.")
    old = (store.settings.get("cms_url"), store.settings.get("cms_token"))
    store.settings["cms_url"], store.settings["cms_token"] = url, token
    try:
        r = _call(store, "/guests")
    except CmsError:
        store.settings["cms_url"], store.settings["cms_token"] = old
        raise
    store.save_settings()
    return len(r.get("stays", []))


def disconnect(store):
    for k in ("cms_url", "cms_token"):
        store.settings.pop(k, None)
    store.save_settings()


def guests(store, day=None):
    return _call(store, "/guests" + (f"?date={day}" if day else ""))


def push_links(store, links):
    return _call(store, "/links", "POST", {"links": links}).get("results", [])


def _stay_map(store):
    return store._load("cms_stays.json", {})


def stay_for(store, family):
    return _stay_map(store).get(family)


def sync(store, engine, day=None):
    """Bring the day's guests in. Every member that has a CMS face photo becomes an
    enrolled person (folder = the family name), so photos are recognised with no typing."""
    r = guests(store, day or _date.today().isoformat())
    stays = r.get("stays", [])
    have = {(c.get("cms") or {}).get("person_id"): c for c in store.children if c.get("cms")}
    stay_map, added, known, nophoto, failed = _stay_map(store), 0, 0, 0, 0
    families = set()
    for st in stays:
        fam = st["family"]
        families.add(fam)
        prev = stay_map.get(fam)
        if not prev or st["check_in"] >= prev.get("check_in", ""):
            stay_map[fam] = {"visit_id": st["visit_id"], "household_id": st["household_id"],
                             "check_in": st["check_in"], "check_out": st["check_out"], "link": st.get("photo_link")}
        for m in st["members"]:
            if m["person_id"] in have:
                known += 1
                continue
            if not m["photo_ids"]:
                nophoto += 1
                continue
            embs, crops = [], []
            for pid in m["photo_ids"]:
                try:
                    tmp = DATA / "_cms.tmp"
                    tmp.write_bytes(_call(store, f"/photos/{pid}", raw=True))
                    img = read_image(tmp)
                    tmp.unlink(missing_ok=True)  # the CMS photo itself is never kept
                    faces, small = engine.faces(img, min_px=48) if img is not None else ([], None)
                except Exception:
                    faces = []
                if not faces:
                    continue
                big = max(faces, key=lambda x: x.box[2] * x.box[3])
                embs.append(big.emb)
                crops.append(crop_face(small, big.box))
            if not embs:
                failed += 1
                continue
            c = store.add_child(m["name"], fam, "", "child")
            c["cms"] = {"person_id": m["person_id"], "household_id": st["household_id"]}
            store.add_faces(c["id"], embs, crops)  # also saves the children list
            have[m["person_id"]] = c
            added += 1
    store._save("cms_stays.json", stay_map)
    return {"date": r.get("date"), "families": len(families), "added": added, "already": known,
            "no_photo": nophoto, "unreadable": failed}
