"""Local storage for enrolled children. Only face embeddings (numbers) and a small
face crop for display are kept - never the full reference photos."""
import json
import os
import shutil
import uuid
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
DATA = Path(os.environ.get("PHOTOSORTER_DATA", ROOT / "data"))

DEFAULT_SETTINGS = {"auto": 0.50, "review": 0.30, "margin": 0.05, "cluster": 0.45, "lang": "en", "staff_groups": True}


class Store:
    def __init__(self):
        for d in ("emb", "faces", "events", "thumbs", "clusters"):
            (DATA / d).mkdir(parents=True, exist_ok=True)
        self.children = self._load("children.json", [])
        self.settings = {**DEFAULT_SETTINGS, **self._load("settings.json", {})}

    def _load(self, name, default):
        p = DATA / name
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                pass
        return default

    def _save(self, name, obj):
        tmp = DATA / (name + ".tmp")
        tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(DATA / name)

    def save_children(self):
        self._save("children.json", self.children)

    def save_settings(self):
        self._save("settings.json", self.settings)

    def get(self, cid):
        return next((c for c in self.children if c["id"] == cid), None)

    def add_child(self, name, family, email, role="child"):
        """role: "child" (sorted into a family folder) or "staff" (never a family; gets its own _Staff folder)."""
        c = {"id": uuid.uuid4().hex[:10], "name": name, "family": family, "email": email, "faces": 0,
             "role": "staff" if role == "staff" else "child"}
        self.children.append(c)
        self.save_children()
        return c

    def add_faces(self, cid, embs, crops):
        c = self.get(cid)
        p = DATA / "emb" / f"{cid}.npy"
        old = np.load(p) if p.exists() else np.zeros((0, 128), np.float32)
        np.save(p, np.vstack([old, np.array(embs, np.float32)]))
        for crop in crops:
            (DATA / "faces" / f"{cid}_{uuid.uuid4().hex[:6]}.jpg").write_bytes(crop)
        c["faces"] = int(len(old) + len(embs))
        self.save_children()

    def face_files(self, cid):
        return sorted(p.name for p in (DATA / "faces").glob(f"{cid}_*.jpg"))

    def gallery(self):
        out = []
        for c in self.children:
            p = DATA / "emb" / f"{c['id']}.npy"
            if p.exists():
                out.append({"id": c["id"], "name": c["name"], "family": c["family"], "role": c.get("role", "child"), "cms": c.get("cms"), "embs": np.load(p)})
        return out

    def delete_child(self, cid):
        self.children = [c for c in self.children if c["id"] != cid]
        self.save_children()
        (DATA / "emb" / f"{cid}.npy").unlink(missing_ok=True)
        for p in (DATA / "faces").glob(f"{cid}_*.jpg"):
            p.unlink()

    def wipe_all(self):
        """Delete every child, face embedding, thumbnail and event record."""
        self.children = []
        (DATA / "cms_stays.json").unlink(missing_ok=True)
        for d in ("emb", "faces", "events", "thumbs", "clusters"):
            shutil.rmtree(DATA / d, ignore_errors=True)
            (DATA / d).mkdir(parents=True, exist_ok=True)
        self.save_children()

    # events ---------------------------------------------------------------
    def event_path(self, slug):
        return DATA / "events" / f"{slug}.json"

    def save_event(self, ev):
        self.event_path(ev["slug"]).write_text(json.dumps(ev, ensure_ascii=False, indent=1), encoding="utf-8")

    def load_event(self, slug):
        p = self.event_path(slug)
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None

    def list_events(self):
        evs = []
        for p in sorted((DATA / "events").glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                e = json.loads(p.read_text(encoding="utf-8"))
                evs.append({k: e.get(k) for k in ("slug", "name", "out", "counts", "created")})
            except Exception:
                pass
        return evs
