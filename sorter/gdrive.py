"""Google Drive links. Standard library only.

The sorted family folders sit inside Google Drive for desktop, which uploads them
by itself. This module only finds those folders in Drive and turns on "anyone
with the link can view" so a share link exists. One-time sign-in (OAuth) with the
user's own Google client; the refresh token stays in data/gdrive.json on this PC."""
import json
import time
import urllib.error
import urllib.parse
import urllib.request

from .store import DATA

SCOPE = "https://www.googleapis.com/auth/drive"
AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/drive/v3"
TOKEN_FILE = DATA / "gdrive.json"


class DriveError(Exception):
    pass


# A short-lived access token handed over by the CMS (its ONE shared Google sign-in). Kept in
# memory only: never written to disk, gone when Photo Sorter closes.
PASS = {"token": None, "exp": 0.0, "root": None}


def set_pass(token, expires_at_ms, root=None):
    if not isinstance(token, str) or not (20 <= len(token) <= 4096) or not token.isprintable() or " " in token:
        raise DriveError("The Drive pass from the CMS is not valid.")
    exp = float(expires_at_ms) / 1000.0
    if exp < time.time() + 120:
        raise DriveError("The Drive pass from the CMS has already expired.")
    PASS.update(token=token, exp=exp, root=root)


def pass_valid():
    return bool(PASS["token"]) and PASS["exp"] > time.time() + 30


def configured(store):
    return bool(store.settings.get("gd_client_id") and store.settings.get("gd_client_secret"))


def _tok():
    try:
        return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def connected(store):
    return pass_valid() or (configured(store) and bool(_tok().get("refresh_token")))


def auth_url(store, redirect, state):
    q = {"client_id": store.settings["gd_client_id"], "redirect_uri": redirect, "response_type": "code",
         "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state}
    return AUTH + "?" + urllib.parse.urlencode(q)


def _post(url, form):
    req = urllib.request.Request(url, data=urllib.parse.urlencode(form).encode(), method="POST")
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise DriveError("Google refused the sign-in (" + str(e.code) + "). Check the client ID and secret.")
    except OSError as e:
        raise DriveError(f"Could not reach Google: {e}")


def exchange(store, code, redirect):
    t = _post(TOKEN, {"code": code, "client_id": store.settings["gd_client_id"],
                      "client_secret": store.settings["gd_client_secret"], "redirect_uri": redirect,
                      "grant_type": "authorization_code"})
    if not t.get("refresh_token"):
        raise DriveError("Google did not return a long-lived sign-in. Try Connect again.")
    TOKEN_FILE.write_text(json.dumps({"refresh_token": t["refresh_token"], "access_token": t.get("access_token"),
                                      "expires": time.time() + int(t.get("expires_in", 3000)) - 60}), encoding="utf-8")


def disconnect(store):
    TOKEN_FILE.unlink(missing_ok=True)
    for k in ("gd_client_id", "gd_client_secret"):
        store.settings.pop(k, None)
    store.save_settings()


def _access(store):
    if pass_valid():
        return PASS["token"]
    if PASS["token"] and not (configured(store) and _tok().get("refresh_token")):
        raise DriveError("The Google Drive pass from the CMS has expired. Press Sort photos again.")
    t = _tok()
    if t.get("access_token") and t.get("expires", 0) > time.time():
        return t["access_token"]
    if not t.get("refresh_token"):
        raise DriveError("Google Drive is not connected yet (Settings -> Google Drive).")
    n = _post(TOKEN, {"client_id": store.settings["gd_client_id"], "client_secret": store.settings["gd_client_secret"],
                      "refresh_token": t["refresh_token"], "grant_type": "refresh_token"})
    t.update(access_token=n["access_token"], expires=time.time() + int(n.get("expires_in", 3000)) - 60)
    TOKEN_FILE.write_text(json.dumps(t), encoding="utf-8")
    return t["access_token"]


def _open(store, path, params=None, method="GET", body=None, timeout=60):
    """One Drive request with a few retries for rate limits / hiccups. Returns the raw bytes."""
    url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
    data = json.dumps(body).encode() if body is not None else None
    last = None
    for attempt in range(4):
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": "Bearer " + _access(store), "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = DriveError(f"Google Drive answered with an error ({e.code}).")
            if e.code not in (429, 500, 502, 503, 504):
                raise last
        except OSError as e:
            last = DriveError(f"Could not reach Google Drive: {e}")
        time.sleep(1.5 * (attempt + 1))
    raise last


def _api(store, path, params=None, method="GET", body=None):
    return json.loads(_open(store, path, params, method, body).decode() or "{}")


ALL = {"supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
FOLDER = "application/vnd.google-apps.folder"


def _q(s):
    return s.replace("\\", "\\\\").replace("'", "\\'")


def list_children(store, parent, kind="any", limit=1000):
    """Direct children of a folder: kind 'folder' | 'image' | 'any'. Pages through the results."""
    q = f"'{parent}' in parents and trashed = false"
    if kind == "folder":
        q += f" and mimeType = '{FOLDER}'"
    elif kind == "image":
        q += " and mimeType contains 'image/'"
    out, token = [], None
    while len(out) < limit:
        p = {"q": q, "fields": "nextPageToken,files(id,name,mimeType,modifiedTime,size,thumbnailLink)", "pageSize": 200,
             "orderBy": "name", **ALL}
        if token:
            p["pageToken"] = token
        r = _api(store, "/files", p)
        out += r.get("files", [])
        token = r.get("nextPageToken")
        if not token:
            break
    return out[:limit]


def get_file(store, fid):
    return _api(store, f"/files/{fid}", {"fields": "id,name,mimeType,webViewLink", "supportsAllDrives": "true"})


def download(store, fid):
    return _open(store, f"/files/{fid}", {"alt": "media", "supportsAllDrives": "true"}, timeout=120)


def fetch_for_match(store, f):
    """Bytes to find faces in -> (bytes, is_jpeg_thumbnail). Prefers Drive's own 1600px preview
    (far smaller than the original); any trouble falls back to the original file."""
    link = f.get("thumbnailLink")
    if link and link.startswith("https://"):
        try:
            import re
            url = re.sub(r"=s\d+(-[a-z0-9-]+)?$", "", link) + "=s1600"
            req = urllib.request.Request(url, headers={"Authorization": "Bearer " + _access(store)})
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read()
            if len(data) > 2000:
                return data, True
        except Exception:
            pass
    return download(store, f["id"]), False


def list_images_deep(store, folder, depth=2, limit=5000):
    """Photos in a folder and in its sub-folders (cameras / photographers), skipping any folder
    whose name starts with "_" (our own _Guest folders / _Needs review)."""
    out = list_children(store, folder, "image", limit)
    if depth > 0:
        for sub in list_children(store, folder, "folder", 200):
            if sub["name"].startswith("_"):
                continue
            out += list_images_deep(store, sub["id"], depth - 1, limit - len(out))
            if len(out) >= limit:
                break
    return out[:limit]


def create_folder(store, name, parent):
    r = _api(store, "/files", {"supportsAllDrives": "true", "fields": "id"}, "POST",
             {"name": name, "mimeType": FOLDER, "parents": [parent]})
    return r["id"]


def copy_file(store, fid, parent, name=None):
    body = {"parents": [parent]}
    if name:
        body["name"] = name  # keep the original name (Drive's own default can be "Copy of ...")
    r = _api(store, f"/files/{fid}/copy", {"supportsAllDrives": "true", "fields": "id"}, "POST", body)
    return r["id"]


def trash_file(store, fid):
    """Move a file this app made to the Drive bin (used to undo a copy)."""
    _api(store, f"/files/{fid}", {"supportsAllDrives": "true", "fields": "id"}, "PATCH", {"trashed": True})


def find_folder(store, name, parent=None):
    """Newest folder called `name` (inside `parent` when given), or None."""
    esc = name.replace("\\", "\\\\").replace("'", "\\'")
    q = f"name = '{esc}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
    if parent:
        q += f" and '{parent}' in parents"
    r = _api(store, "/files", {"q": q, "fields": "files(id,name)", "orderBy": "modifiedTime desc",
                               "pageSize": 5, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"})
    fs = r.get("files", [])
    return fs[0]["id"] if fs else None


def share_link(store, folder_id):
    """Turn on 'anyone with the link can view' and return the link."""
    _api(store, f"/files/{folder_id}/permissions", {"supportsAllDrives": "true"}, "POST", {"role": "reader", "type": "anyone"})
    f = _api(store, f"/files/{folder_id}", {"fields": "webViewLink", "supportsAllDrives": "true"})
    link = f.get("webViewLink")
    if not link:
        raise DriveError("Google did not return a link.")
    return link
