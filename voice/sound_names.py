"""Names a sound that isn't speech ("Dog", "Knock"): CED-small, 527 AudioSet classes (mispeech/ced-small, Apache-2.0).

12-22 on 22 household classes of ESC-50 (880 real clips): at MIN_P it names 79% of them and 90% of those names are right;
~0.1 s on one CPU core. Weak on creaking doors, breaking glass, washing machines. Under MIN_P it says nothing.
The model lives outside the repo; sherpa-onnx publishes it (k2-fsa/sherpa-onnx-ced-small-audio-tagging-2024-04-19).
"""
import csv
import functools
import os
from pathlib import Path

import numpy as np

DIR = Path(os.environ.get("IRIS_SOUND_MODEL", "/data/models/ced_small"))
MIN_P = 0.3
VAGUE = {"Animal", "Inside, small room", "Inside, large room or hall", "Inside, public space", "Outside, rural or natural",
         "Outside, urban or manmade", "Sound effect", "Silence", "Speech", "Noise", "Environmental noise", "White noise", "Pink noise",
         "Hum", "Mains hum", "Static", "Vehicle", "Echo", "Reverberation", "Vibration", "Hiss"}


@functools.lru_cache(1)
def _model():
    import onnxruntime as ort
    import torchaudio.transforms as T
    opt = ort.SessionOptions()
    opt.intra_op_num_threads = 1
    with open(DIR / "class_labels_indices.csv", encoding="utf-8") as f:
        labels = [r["display_name"] for r in csv.DictReader(f)]
    return (ort.InferenceSession(str(DIR / "model.int8.onnx"), opt, providers=["CPUExecutionProvider"]), labels,
            T.MelSpectrogram(16000, n_fft=512, win_length=512, hop_length=160, f_min=0, f_max=8000, n_mels=64), T.AmplitudeToDB(top_db=120))


def name(audio) -> "str | None":
    """The clearest sound in the last 10 s of 16 kHz mono audio, or None when it can't tell."""
    import torch
    net, labels, mel, db = _model()
    x = np.asarray(audio, np.float32)[-160000:]
    x = np.pad(x, (0, max(0, 16000 - x.size)))
    p = net.run(None, {"feats": db(mel(torch.from_numpy(x)))[None].numpy()})[0][0]
    p[[i for i, s in enumerate(labels) if s in VAGUE]] = 0
    i = int(p.argmax())
    return labels[i] if p[i] >= MIN_P else None
