# Third-party software

Photo Sorter bundles or uses the following open-source components. Their licences allow business use.

| Component | Use | Licence |
|---|---|---|
| YuNet face detector (`models/face_detection_yunet_2023mar.onnx`), OpenCV Zoo, by Shiqi Yu | finds faces | MIT - `models/LICENSE-yunet-MIT.txt` |
| SFace face recogniser (`models/face_recognition_sface_2021dec.onnx`), OpenCV Zoo | turns a face into numbers | Apache-2.0 - `models/LICENSE-sface-Apache-2.0.txt` |
| OpenCV (`opencv-python-headless`) | image/video reading, model runtime | Apache-2.0 |
| NumPy, SciPy | maths, clustering | BSD-3-Clause |
| Flask | local web page | BSD-3-Clause |
| Pillow, pillow-heif | image formats incl. iPhone HEIC | HPND, BSD-3-Clause (pillow-heif bundles libheif, LGPL-3.0) |

No model is trained or fine-tuned on your photos, and nothing is sent over the network.
