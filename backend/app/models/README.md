# Local camera models

Clipzzz runs these small OpenCV models entirely on this PC. No clip frames are
uploaded for camera tracking.

| File | Purpose | Upstream | Licence | SHA-256 |
|---|---|---|---|---|
| `face_detection_yunet_2023mar.onnx` | YuNet face detection for automatic direction | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_detection_yunet) | MIT (see the upstream model folder) | `8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4` |
| `face_recognition_sface_2021dec.onnx` | SFace face embeddings for matching subjects | [OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/face_recognition_sface) | Apache-2.0 (see upstream model folder) | `0ba9fbfa01b5270c96627c4ef784da859931e02f04419c829e83484087c34e79` |
| `object_tracking_vittrack_2023sep.onnx` | ViTTrack for a user-selected face, body, object or region | [OpenCV model page](https://huggingface.co/opencv/object_tracking_vittrack) | Apache-2.0 (see upstream model card) | `2990f0b7cd44d92afa48cd97db6de7be113fc1d9594fddb74e2725c10478e91d` |

The OpenCV Haar cascades used as offline fallbacks are supplied by the installed
OpenCV package.
