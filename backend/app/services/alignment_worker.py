"""Isolated optional WhisperX runtime. Never loads Torch into the web server."""
from __future__ import annotations

import json
import sys
import time
import wave
from pathlib import Path


def main() -> None:
    # The log is a file: without this, lines sit in an 8 KB buffer and a
    # working aligner looks exactly like a stuck one.
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(line_buffering=True)
        except (AttributeError, ValueError):
            pass
    import numpy as np
    import torch
    from whisperx.alignment import align, load_align_model

    torch.set_num_threads(2)
    request = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
    with wave.open(request["audio"], "rb") as wav:
        if wav.getframerate() != 16000 or wav.getnchannels() != 1 or wav.getsampwidth() != 2:
            raise ValueError("Alignment requires 16 kHz mono PCM16 audio")
        audio = np.frombuffer(wav.readframes(wav.getnframes()), dtype=np.int16).astype(np.float32) / 32768
    # Short interactive clips stay on CPU. Long episode maintenance uses the
    # small alignment model on the GPU after Whisper has released its model,
    # falling back cleanly to CPU if VRAM is temporarily unavailable.
    device = "cuda" if not request.get("cpu_only") and len(audio) > 16000 * 600 and torch.cuda.is_available() else "cpu"
    try:
        model, metadata = load_align_model(request["language"], device)
    except RuntimeError:
        if device == "cuda":
            device = "cpu"
            torch.cuda.empty_cache()
            model, metadata = load_align_model(request["language"], device)
        else:
            raise
    print(f"aligning {len(request['segments'])} stretches of speech on {device}")

    # WhisperX's own progress print counts a text clean-up loop that takes
    # milliseconds, not the alignment. The model is run once per stretch of
    # speech, so counting its runs is the real progress. The caller reads the
    # count from a small file beside the request.
    total = max(1, len(request["segments"]))
    progress_file = Path(sys.argv[1]).with_name("progress.txt")
    state = {"done": 0, "written": 0.0, "logged": 0}

    def placed(*_args: object) -> None:
        state["done"] = min(total, state["done"] + 1)
        now = time.monotonic()
        if now - state["written"] >= .5 or state["done"] == total:
            state["written"] = now
            try:
                progress_file.write_text(f"{state['done']} {total}", encoding="utf-8")
            except OSError:
                pass     # a progress read-out must never stop the alignment
        tenth = state["done"] * 10 // total
        if tenth > state["logged"]:
            state["logged"] = tenth
            print(f"placed {state['done']} of {total} stretches")

    hook = model.register_forward_hook(placed) if hasattr(model, "register_forward_hook") else None
    try:
        # Interpolation affects sentence boundaries only. Unalignable WORDS still
        # omit start/end; the caller retains their original timing and flags them.
        result = align(request["segments"], model, metadata, audio, device, interpolate_method="nearest")
    finally:
        if hook is not None:
            hook.remove()
    result["device"] = device
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
