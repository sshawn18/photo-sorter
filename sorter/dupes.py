"""Find duplicate and near-identical photos (burst shots, the same photo saved twice) so only
the sharpest of each set is sorted. Everything is computed locally from a tiny grayscale
fingerprint of each photo; nothing is stored and nothing leaves the PC."""
import cv2
import numpy as np

from .faces import IMG_EXT, read_image

# A photo counts as a duplicate when at most this many of its 256 fingerprint bits differ.
# exact: the same photo re-saved, resized or slightly brightened. similar: also burst shots
# taken a moment apart (tested: mirrored photos and different photos are >100 bits away).
LEVELS = {"exact": 10, "similar": 50}


def level(mode):
    """'exact' / 'similar' (or True, meaning similar) -> threshold; anything else -> None (off)."""
    if mode is True:
        mode = "similar"
    return LEVELS.get(mode)


def fingerprint(path):
    img = read_image(path)
    if img is None:
        return None
    g = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    s = 512 / max(g.shape[:2])
    if s < 1:
        g = cv2.resize(g, None, fx=s, fy=s, interpolation=cv2.INTER_AREA)
    sharp = float(cv2.Laplacian(g, cv2.CV_64F).var())
    small = cv2.resize(g, (17, 16), interpolation=cv2.INTER_AREA).astype(np.int16)
    bits = (small[:, 1:] > small[:, :-1]).ravel()
    return bits, sharp, float(small.mean()), g.shape[1] > g.shape[0]


def _same(a, b, threshold):
    return (a[3] == b[3] and abs(a[2] - b[2]) < 25 and int(np.count_nonzero(a[0] != b[0])) <= threshold)


def split(items, threshold, progress=None):
    """items: [(path, display_name)]. Returns (kept, skipped) where skipped is
    [(path, display_name, display_name_of_the_photo_kept_instead)]. The sharpest photo of each
    set is kept. Videos are never skipped."""
    fps = []
    for i, (p, _rel) in enumerate(items):
        if progress:
            progress(i, len(items), p)
        fp = None
        if p.suffix.lower() in IMG_EXT:
            try:
                fp = fingerprint(p)
            except Exception:
                fp = None
        fps.append(fp)
    groups = []  # each a list of item indexes; the first one is what the others are compared to
    for i, fp in enumerate(fps):
        if fp is None:
            continue
        for g in groups:
            if _same(fps[g[0]], fp, threshold):
                g.append(i)
                break
        else:
            groups.append([i])
    skip = {}
    for g in groups:
        if len(g) > 1:
            keep = max(g, key=lambda i: fps[i][1])
            skip.update({i: keep for i in g if i != keep})
    kept = [it for i, it in enumerate(items) if i not in skip]
    skipped = [(items[i][0], items[i][1], items[k][1]) for i, k in sorted(skip.items())]
    return kept, skipped
