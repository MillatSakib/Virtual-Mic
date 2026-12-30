import time

from app.whisper.hotkey import DictationIpcServer, qt_hotkey_to_gnome, send_ipc_command
from app.whisper.model_manager import WHISPER_MODELS, list_models_status


def test_qt_hotkey_conversion():
    assert qt_hotkey_to_gnome("Ctrl+Alt+Space") == "<Primary><Alt>space"
    assert qt_hotkey_to_gnome("Ctrl+Shift+D") == "<Primary><Shift>d"
    assert qt_hotkey_to_gnome("Super+Shift+M") == "<Super><Shift>m"
    assert qt_hotkey_to_gnome("<Primary><Alt>space") == "<Primary><Alt>space"


def test_model_catalog_and_status():
    ids = {m.id for m in WHISPER_MODELS}
    assert {"tiny", "base", "small", "medium", "large-v3-turbo", "large-v3"}.issubset(ids)
    statuses = list_models_status()
    assert len(statuses) == len(WHISPER_MODELS)
    assert all("downloaded" in s and "size_text" in s for s in statuses)


def test_ipc_toggle_roundtrip():
    calls = []
    srv = DictationIpcServer(on_toggle=lambda: calls.append("toggle"))
    srv.start()
    try:
        time.sleep(0.05)
        assert send_ipc_command("TOGGLE") is True
        time.sleep(0.05)
        assert calls == ["toggle"]
    finally:
        srv.stop()


def test_download_model_progress_tqdm_compat():
    from app.whisper.model_manager import download_model, is_model_downloaded
    if is_model_downloaded("tiny"):
        events = []
        path = download_model("tiny", on_progress=lambda pct, msg: events.append((pct, msg)))
        assert path.exists()
        assert events[-1][0] == 100
