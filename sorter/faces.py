"""Local face detection + embedding using OpenCV's YuNet (MIT) and SFace (Apache-2.0).
Nothing here touches the network."""
import threading
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

try:  # HEIC support for iPhone photos
    import pillow_heif
    pillow_heif.register_heif_opener()
except Exception:
    pass

MODELS = Path(__file__).resolve().parent.parent / "models"
IMG_EXT = {".jpg", ".jpeg", ".png", ".bmp", ".webp", ".heic", ".heif", ".tif", ".tiff"}
VID_EXT = {".mp4", ".mov", ".m4v", ".avi", ".mkv", ".mts", ".m2ts", ".3gp", ".wmv"}


@dataclass
class Face:
    box: tuple  # x, y, w, h in the (possibly downscaled) working image
    det: float
    emb: np.ndarray  # unit-length 128-d vector


def read_image(path):
    """BGR image (EXIF-rotated) or None. Handles unicode paths and HEIC."""
    try:
        img = cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)
        if img is not None:
            return img
    except Exception:
        pass
    try:
        from PIL import Image, ImageOps
        im = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2BGR)
    except Exception:
        return None


def sample_video(path, step_s=1.5, max_samples=60):
    """Evenly spaced frames from a video."""
    cap = cv2.VideoCapture(str(path))
    frames = []
    try:
        if not cap.isOpened():
            return frames
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        n = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0
        dur = n / fps if n > 0 else 0
        if dur <= 0:
            ok, fr = cap.read()
            return [fr] if ok else []
        count = max(1, min(max_samples, int(dur / step_s) + 1))
        for i in range(count):
            cap.set(cv2.CAP_PROP_POS_MSEC, (i + 0.5) * dur / count * 1000)
            ok, fr = cap.read()
            if ok:
                frames.append(fr)
    finally:
        cap.release()
    return frames


class FaceEngine:
    def __init__(self, max_side=1920, det_score=0.7):
        self.max_side = max_side
        self._lock = threading.Lock()
        self.det = cv2.FaceDetectorYN.create(
            str(MODELS / "face_detection_yunet_2023mar.onnx"), "", (320, 320), det_score, 0.3, 5000)
        self.rec = cv2.FaceRecognizerSF.create(
            str(MODELS / "face_recognition_sface_2021dec.onnx"), "")

    def faces(self, img, min_px=36):
        """Returns (faces, working_image). Faces smaller than min_px are ignored as unreliable."""
        h, w = img.shape[:2]
        s = min(1.0, self.max_side / max(h, w))
        if s < 1:
            img = cv2.resize(img, (int(w * s), int(h * s)), interpolation=cv2.INTER_AREA)
        h, w = img.shape[:2]
        out = []
        with self._lock:
            self.det.setInputSize((w, h))
            _, res = self.det.detect(img)
            if res is None:
                return out, img
            for r in res:
                if r[2] < min_px or r[3] < min_px:
                    continue
                f = self.rec.feature(self.rec.alignCrop(img, r)).flatten().astype(np.float32)
                f /= np.linalg.norm(f) + 1e-9
                out.append(Face(tuple(int(v) for v in r[:4]), float(r[14]), f))
        return out, img


def crop_face(img, box, size=96, pad=0.35):
    x, y, w, h = box
    px, py = int(w * pad), int(h * pad)
    x0, y0 = max(0, x - px), max(0, y - py)
    x1, y1 = min(img.shape[1], x + w + px), min(img.shape[0], y + h + py)
    c = cv2.resize(img[y0:y1, x0:x1], (size, size), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", c, [cv2.IMWRITE_JPEG_QUALITY, 85])[1].tobytes()
