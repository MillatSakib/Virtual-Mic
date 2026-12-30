"""Catalog, local HuggingFace cache inspection, download progress, and deletion for faster-whisper models."""

from __future__ import annotations

from dataclasses import dataclass
import io
from pathlib import Path
import shutil
import threading
from typing import Callable


@dataclass(frozen=True)
class WhisperModelSpec:
    id: str
    repo_id: str
    label: str
    approx_size: str
    notes: str


WHISPER_MODELS: list[WhisperModelSpec] = [
    WhisperModelSpec(
        id="tiny",
        repo_id="Systran/faster-whisper-tiny",
        label="Tiny",
        approx_size="~75 MB",
        notes="Fastest, English-focused (very weak for Bengali)",
    ),
    WhisperModelSpec(
        id="base",
        repo_id="Systran/faster-whisper-base",
        label="Base",
        approx_size="~145 MB",
        notes="Fast for English; weak accuracy for Bengali (use Small or Large v3 Turbo for Bangla)",
    ),
    WhisperModelSpec(
        id="small",
        repo_id="Systran/faster-whisper-small",
        label="Small",
        approx_size="~480 MB",
        notes="Good multilingual accuracy (decent for Bengali + English)",
    ),
    WhisperModelSpec(
        id="medium",
        repo_id="Systran/faster-whisper-medium",
        label="Medium",
        approx_size="~1.5 GB",
        notes="High accuracy for Bengali + English",
    ),
    WhisperModelSpec(
        id="large-v3-turbo",
        repo_id="deepdml/faster-whisper-large-v3-turbo-ct2",
        label="Large v3 Turbo",
        approx_size="~1.6 GB",
        notes="BEST for Bengali + English (recommended on 16-core CPU)",
    ),
    WhisperModelSpec(
        id="large-v3",
        repo_id="Systran/faster-whisper-large-v3",
        label="Large v3",
        approx_size="~3.1 GB",
        notes="Highest accuracy, slowest on CPU",
    ),
]

MODEL_BY_ID: dict[str, WhisperModelSpec] = {m.id: m for m in WHISPER_MODELS}


def hf_cache_dir() -> Path:
    try:
        from huggingface_hub.constants import HF_HUB_CACHE
        return Path(HF_HUB_CACHE)
    except Exception:
        return Path.home() / ".cache" / "huggingface" / "hub"


def _repo_cache_folder(repo_id: str) -> Path:
    return hf_cache_dir() / ("models--" + repo_id.replace("/", "--"))


def get_downloaded_snapshot_path(model_id: str) -> Path | None:
    spec = MODEL_BY_ID.get(model_id)
    if not spec:
        return None
    repo_dir = _repo_cache_folder(spec.repo_id)
    snaps_dir = repo_dir / "snapshots"
    if not snaps_dir.is_dir():
        return None
    for snap in sorted(snaps_dir.iterdir(), reverse=True):
        if snap.is_dir() and (snap / "model.bin").exists() and (snap / "config.json").exists():
            return snap
    return None


def is_model_downloaded(model_id: str) -> bool:
    return get_downloaded_snapshot_path(model_id) is not None


def get_model_disk_size_bytes(model_id: str) -> int:
    snap = get_downloaded_snapshot_path(model_id)
    if not snap:
        return 0
    seen_targets: set[Path] = set()
    total = 0
    for item in snap.iterdir():
        try:
            real = item.resolve(strict=True)
            if real in seen_targets or not real.is_file():
                continue
            seen_targets.add(real)
            total += real.stat().st_size
        except OSError:
            pass
    return total


def format_bytes(num_bytes: int) -> str:
    if num_bytes <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB")
    val = float(num_bytes)
    for u in units:
        if val < 1024.0 or u == units[-1]:
            return f"{val:.1f} {u}" if u in ("MB", "GB") else f"{int(val)} {u}"
        val /= 1024.0
    return f"{num_bytes} B"


def list_models_status() -> list[dict]:
    result = []
    for spec in WHISPER_MODELS:
        downloaded = is_model_downloaded(spec.id)
        size_bytes = get_model_disk_size_bytes(spec.id) if downloaded else 0
        result.append({
            "id": spec.id,
            "repo_id": spec.repo_id,
            "label": spec.label,
            "approx_size": spec.approx_size,
            "notes": spec.notes,
            "downloaded": downloaded,
            "size_bytes": size_bytes,
            "size_text": format_bytes(size_bytes) if downloaded else spec.approx_size,
        })
    return result


def download_model(
    model_id: str,
    on_progress: Callable[[int, str], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> Path:
    """Download a faster-whisper CTranslate2 model from HuggingFace with byte progress callbacks."""
    spec = MODEL_BY_ID.get(model_id)
    if not spec:
        raise ValueError(f"Unknown Whisper model: {model_id}")

    from huggingface_hub import HfApi, snapshot_download
    from tqdm.auto import tqdm as BaseTqdm

    progress_cb = on_progress or (lambda _pct, _msg: None)
    progress_cb(0, f"Checking files for {spec.label}...")

    # Query expected total bytes so progress bar reflects real download completion
    total_expected = 0
    try:
        info = HfApi().model_info(spec.repo_id, files_metadata=True)
        allowed_suffixes = (".bin", ".json", ".txt")
        for sibling in info.siblings or []:
            if sibling.rfilename.endswith(allowed_suffixes) and sibling.size:
                total_expected += int(sibling.size)
    except Exception:
        pass

    lock = threading.Lock()
    downloaded_so_far = 0
    last_pct_emitted = -1

    # Subclass real tqdm so huggingface_hub's xet progress reporter gets format_dict/refresh/locks natively!
    class ProgressTqdm(BaseTqdm):
        def __init__(self, *args, **kwargs):
            kwargs.setdefault("file", io.StringIO())
            kwargs["disable"] = False
            super().__init__(*args, **kwargs)

        def update(self, n=1):
            nonlocal downloaded_so_far, last_pct_emitted
            if cancel_event and cancel_event.is_set():
                raise RuntimeError("Download cancelled.")
            res = super().update(n)
            step = n or 0
            if self.total and self.total > 10000 and step > 0:
                with lock:
                    downloaded_so_far += step
                    denom = max(total_expected, downloaded_so_far, 1)
                    pct = min(99, int((downloaded_so_far / denom) * 100))
                    if pct != last_pct_emitted:
                        last_pct_emitted = pct
                        progress_cb(
                            pct,
                            f"Downloading {spec.label}: {format_bytes(downloaded_so_far)} / {format_bytes(denom)} ({pct}%)",
                        )
            return res

        def display(self, msg=None, pos=None):
            return True

    path_str = snapshot_download(
        repo_id=spec.repo_id,
        allow_patterns=["config.json", "model.bin", "tokenizer.json", "vocabulary.*", "preprocessor_config.json"],
        tqdm_class=ProgressTqdm,
    )
    progress_cb(100, f"{spec.label} ready!")
    return Path(path_str)


def delete_model(model_id: str) -> bool:
    spec = MODEL_BY_ID.get(model_id)
    if not spec:
        return False
    repo_dir = _repo_cache_folder(spec.repo_id)
    if not repo_dir.exists():
        return False

    # Also remove unreferenced blob targets belonging to this repo's snapshots
    snap = get_downloaded_snapshot_path(model_id)
    cache_root = hf_cache_dir().resolve()
    blob_targets: list[Path] = []
    if snap:
        for item in snap.iterdir():
            try:
                if item.is_symlink():
                    real = item.resolve(strict=True)
                    if real.exists() and real.is_relative_to(cache_root):
                        blob_targets.append(real)
            except (OSError, ValueError):
                pass

    shutil.rmtree(repo_dir, ignore_errors=True)
    for blob in blob_targets:
        try:
            blob.unlink(missing_ok=True)
        except OSError:
            pass
    return True
