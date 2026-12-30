"""Zero-delay Linux StatusNotifierItem + com.canonical.dbusmenu server via libdbus-1.

Intentionally omits `Activate` on org.kde.StatusNotifierItem so Ubuntu's GNOME
`ubuntu-appindicators` extension sets `supportsActivation = false` and opens the
dropdown menu instantly (0 ms) on LEFT-click instead of waiting for its hardcoded
400 ms double-click timer.

Uses zero external pip packages (stdlib ctypes + system libdbus-1.so.3).
"""

from __future__ import annotations

import ctypes
import ctypes.util
import os
import queue
import threading
from typing import Callable

from PyQt5.QtCore import QObject, pyqtSignal

DBUS_BUS_SESSION = 0
DBUS_TYPE_INVALID = 0
DBUS_TYPE_BOOLEAN = ord("b")
DBUS_TYPE_INT32 = ord("i")
DBUS_TYPE_UINT32 = ord("u")
DBUS_TYPE_STRING = ord("s")
DBUS_TYPE_OBJECT_PATH = ord("o")
DBUS_TYPE_ARRAY = ord("a")
DBUS_TYPE_VARIANT = ord("v")
DBUS_TYPE_STRUCT = ord("r")
DBUS_TYPE_DICT_ENTRY = ord("e")

_ITER_SIZE = 128  # Generous padding for DBusMessageIter (80 bytes on x86_64)

_SNI_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="org.kde.StatusNotifierItem">
    <property name="Category" type="s" access="read"/>
    <property name="Id" type="s" access="read"/>
    <property name="Title" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="WindowId" type="i" access="read"/>
    <property name="IconThemePath" type="s" access="read"/>
    <property name="IconName" type="s" access="read"/>
    <property name="OverlayIconName" type="s" access="read"/>
    <property name="AttentionIconName" type="s" access="read"/>
    <property name="AttentionMovieName" type="s" access="read"/>
    <property name="Menu" type="o" access="read"/>
    <property name="ItemIsMenu" type="b" access="read"/>
    <method name="SecondaryActivate">
      <arg name="x" type="i" direction="in"/>
      <arg name="y" type="i" direction="in"/>
    </method>
    <method name="XAyatanaSecondaryActivate">
      <arg name="timestamp" type="u" direction="in"/>
    </method>
    <signal name="NewIcon"/>
    <signal name="NewTitle"/>
    <signal name="NewStatus">
      <arg name="status" type="s"/>
    </signal>
  </interface>
  <interface name="org.freedesktop.DBus.Properties">
    <method name="Get">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="property_name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="GetAll">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="properties" type="a{sv}" direction="out"/>
    </method>
  </interface>
  <interface name="org.freedesktop.DBus.Introspectable">
    <method name="Introspect">
      <arg name="xml_data" type="s" direction="out"/>
    </method>
  </interface>
  <interface name="org.freedesktop.DBus.Peer">
    <method name="Ping"/>
  </interface>
</node>"""

_MENU_XML = """<!DOCTYPE node PUBLIC "-//freedesktop//DTD D-BUS Object Introspection 1.0//EN"
 "http://www.freedesktop.org/standards/dbus/1.0/introspect.dtd">
<node>
  <interface name="com.canonical.dbusmenu">
    <property name="Version" type="u" access="read"/>
    <property name="TextDirection" type="s" access="read"/>
    <property name="Status" type="s" access="read"/>
    <property name="IconThemePath" type="as" access="read"/>
    <method name="GetLayout">
      <arg type="i" name="parentId" direction="in"/>
      <arg type="i" name="recursionDepth" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="u" name="revision" direction="out"/>
      <arg type="(ia{sv}av)" name="layout" direction="out"/>
    </method>
    <method name="GetGroupProperties">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="as" name="propertyNames" direction="in"/>
      <arg type="a(ia{sv})" name="properties" direction="out"/>
    </method>
    <method name="GetProperty">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="name" direction="in"/>
      <arg type="v" name="value" direction="out"/>
    </method>
    <method name="Event">
      <arg type="i" name="id" direction="in"/>
      <arg type="s" name="eventId" direction="in"/>
      <arg type="v" name="data" direction="in"/>
      <arg type="u" name="timestamp" direction="in"/>
    </method>
    <method name="EventGroup">
      <arg type="a(isvu)" name="events" direction="in"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <method name="AboutToShow">
      <arg type="i" name="id" direction="in"/>
      <arg type="b" name="needUpdate" direction="out"/>
    </method>
    <method name="AboutToShowGroup">
      <arg type="ai" name="ids" direction="in"/>
      <arg type="ai" name="updatesNeeded" direction="out"/>
      <arg type="ai" name="idErrors" direction="out"/>
    </method>
    <signal name="LayoutUpdated">
      <arg type="u" name="revision"/>
      <arg type="i" name="parent"/>
    </signal>
    <signal name="ItemsPropertiesUpdated">
      <arg type="a(ia{sv})" name="updatedProps"/>
      <arg type="a(ias)" name="removedProps"/>
    </signal>
  </interface>
  <interface name="org.freedesktop.DBus.Properties">
    <method name="Get">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="property_name" type="s" direction="in"/>
      <arg name="value" type="v" direction="out"/>
    </method>
    <method name="GetAll">
      <arg name="interface_name" type="s" direction="in"/>
      <arg name="properties" type="a{sv}" direction="out"/>
    </method>
  </interface>
  <interface name="org.freedesktop.DBus.Introspectable">
    <method name="Introspect">
      <arg name="xml_data" type="s" direction="out"/>
    </method>
  </interface>
  <interface name="org.freedesktop.DBus.Peer">
    <method name="Ping"/>
  </interface>
</node>"""


class _DBusIter(ctypes.Structure):
    _fields_ = [("_raw", ctypes.c_byte * _ITER_SIZE)]


class _DBusError(ctypes.Structure):
    _fields_ = [
        ("name", ctypes.c_char_p),
        ("message", ctypes.c_char_p),
        ("dummy", ctypes.c_uint32),
        ("padding1", ctypes.c_void_p),
    ]


def _load_libdbus():
    path = ctypes.util.find_library("dbus-1")
    if not path:
        raise RuntimeError("libdbus-1 not found")
    lib = ctypes.CDLL(path)

    vp = ctypes.c_void_p
    cp = ctypes.c_char_p
    ip = ctypes.POINTER(_DBusIter)
    ep = ctypes.POINTER(_DBusError)

    lib.dbus_threads_init_default.restype = ctypes.c_int
    lib.dbus_error_init.argtypes = [ep]
    lib.dbus_error_is_set.argtypes = [ep]
    lib.dbus_error_is_set.restype = ctypes.c_int
    lib.dbus_error_free.argtypes = [ep]

    lib.dbus_bus_get_private.argtypes = [ctypes.c_int, ep]
    lib.dbus_bus_get_private.restype = vp
    lib.dbus_connection_set_exit_on_disconnect.argtypes = [vp, ctypes.c_int]
    lib.dbus_bus_request_name.argtypes = [vp, cp, ctypes.c_uint32, ep]
    lib.dbus_bus_request_name.restype = ctypes.c_int
    lib.dbus_connection_read_write.argtypes = [vp, ctypes.c_int]
    lib.dbus_connection_read_write.restype = ctypes.c_int
    lib.dbus_connection_pop_message.argtypes = [vp]
    lib.dbus_connection_pop_message.restype = vp
    lib.dbus_connection_send.argtypes = [vp, vp, ctypes.POINTER(ctypes.c_uint32)]
    lib.dbus_connection_send.restype = ctypes.c_int
    lib.dbus_connection_flush.argtypes = [vp]
    lib.dbus_connection_close.argtypes = [vp]
    lib.dbus_connection_unref.argtypes = [vp]

    lib.dbus_message_new_method_return.argtypes = [vp]
    lib.dbus_message_new_method_return.restype = vp
    lib.dbus_message_new_method_call.argtypes = [cp, cp, cp, cp]
    lib.dbus_message_new_method_call.restype = vp
    lib.dbus_message_new_signal.argtypes = [cp, cp, cp]
    lib.dbus_message_new_signal.restype = vp
    lib.dbus_message_new_error.argtypes = [vp, cp, cp]
    lib.dbus_message_new_error.restype = vp
    lib.dbus_message_unref.argtypes = [vp]
    lib.dbus_message_get_type.argtypes = [vp]
    lib.dbus_message_get_type.restype = ctypes.c_int
    lib.dbus_message_get_path.argtypes = [vp]
    lib.dbus_message_get_path.restype = cp
    lib.dbus_message_get_interface.argtypes = [vp]
    lib.dbus_message_get_interface.restype = cp
    lib.dbus_message_get_member.argtypes = [vp]
    lib.dbus_message_get_member.restype = cp
    lib.dbus_message_get_no_reply.argtypes = [vp]
    lib.dbus_message_get_no_reply.restype = ctypes.c_int

    lib.dbus_message_iter_init.argtypes = [vp, ip]
    lib.dbus_message_iter_init.restype = ctypes.c_int
    lib.dbus_message_iter_get_arg_type.argtypes = [ip]
    lib.dbus_message_iter_get_arg_type.restype = ctypes.c_int
    lib.dbus_message_iter_get_basic.argtypes = [ip, vp]
    lib.dbus_message_iter_recurse.argtypes = [ip, ip]
    lib.dbus_message_iter_next.argtypes = [ip]
    lib.dbus_message_iter_next.restype = ctypes.c_int

    lib.dbus_message_iter_init_append.argtypes = [vp, ip]
    lib.dbus_message_iter_open_container.argtypes = [ip, ctypes.c_int, cp, ip]
    lib.dbus_message_iter_open_container.restype = ctypes.c_int
    lib.dbus_message_iter_close_container.argtypes = [ip, ip]
    lib.dbus_message_iter_close_container.restype = ctypes.c_int
    lib.dbus_message_iter_append_basic.argtypes = [ip, ctypes.c_int, vp]
    lib.dbus_message_iter_append_basic.restype = ctypes.c_int

    lib.dbus_threads_init_default()
    return lib


class _MainThreadBridge(QObject):
    sig_action = pyqtSignal(int)

    def __init__(self, callbacks: dict[int, Callable]):
        super().__init__()
        self._callbacks = callbacks
        self.sig_action.connect(self._dispatch)

    def _dispatch(self, item_id: int) -> None:
        cb = self._callbacks.get(item_id)
        if cb is not None:
            cb()


class InstantDBusTray:
    """Thread-safe zero-delay StatusNotifierItem + DBusMenu backed by libdbus-1."""

    def __init__(
        self,
        icon_dir: str,
        icon_names: dict[str, str],
        on_show: Callable,
        on_toggle_mute: Callable,
        on_quit: Callable,
        on_toggle_dictation: Callable | None = None,
    ):
        self._lib = _load_libdbus()
        self._icon_dir = icon_dir
        self._icon_names = dict(icon_names)
        self._service_name = f"org.kde.StatusNotifierItem-{os.getpid()}-1"
        self._state_key = "disconnected"
        self._title = "Virtual Mic — Offline"
        self._muted = False
        self._revision = 1
        self._visible = False
        self._stop_event = threading.Event()
        self._sig_queue: queue.SimpleQueue[tuple[str, object]] = queue.SimpleQueue()
        self._state_lock = threading.Lock()
        self._thread: threading.Thread | None = None

        items: list[tuple[int, dict[str, tuple[str, object]], Callable | None]] = [
            (1, {"label": ("s", "Open Virtual Mic"), "enabled": ("b", True), "visible": ("b", True)}, on_show),
        ]
        if on_toggle_dictation is not None:
            items.append((
                2,
                {"label": ("s", "Toggle Whisper Dictation"), "enabled": ("b", True), "visible": ("b", True)},
                on_toggle_dictation,
            ))
        items.append((
            3,
            {
                "label": ("s", "Mute Output"),
                "enabled": ("b", True),
                "visible": ("b", True),
                "toggle-type": ("s", "checkmark"),
                "toggle-state": ("i", 0),
            },
            on_toggle_mute,
        ))
        items.append((4, {"type": ("s", "separator"), "visible": ("b", True)}, None))
        items.append((5, {"label": ("s", "Quit"), "enabled": ("b", True), "visible": ("b", True)}, on_quit))

        self._items = items
        self._callbacks = {iid: cb for iid, _p, cb in items if cb is not None}
        # Reserve id 0 for middle-click SecondaryActivate -> Open Virtual Mic
        self._callbacks[0] = on_show
        self._bridge = _MainThreadBridge(self._callbacks)

        err = _DBusError()
        self._lib.dbus_error_init(ctypes.byref(err))
        conn = self._lib.dbus_bus_get_private(DBUS_BUS_SESSION, ctypes.byref(err))
        if not conn or self._lib.dbus_error_is_set(ctypes.byref(err)):
            msg = err.message.decode("utf-8", "replace") if err.message else "session bus failed"
            self._lib.dbus_error_free(ctypes.byref(err))
            raise RuntimeError(msg)
        self._lib.dbus_connection_set_exit_on_disconnect(conn, 0)
        rc = self._lib.dbus_bus_request_name(conn, self._service_name.encode("utf-8"), 0, ctypes.byref(err))
        if self._lib.dbus_error_is_set(ctypes.byref(err)) or rc < 1:
            msg = err.message.decode("utf-8", "replace") if err.message else f"request_name rc={rc}"
            self._lib.dbus_error_free(ctypes.byref(err))
            self._lib.dbus_connection_close(conn)
            self._lib.dbus_connection_unref(conn)
            raise RuntimeError(msg)
        self._conn = conn

    # ---- low-level libdbus append helpers ----
    def _append_basic(self, it: _DBusIter, dtype: int, val: object) -> None:
        if dtype == DBUS_TYPE_STRING or dtype == DBUS_TYPE_OBJECT_PATH:
            c_str = ctypes.c_char_p(str(val).encode("utf-8"))
            self._lib.dbus_message_iter_append_basic(ctypes.byref(it), dtype, ctypes.byref(c_str))
        elif dtype == DBUS_TYPE_INT32:
            c_val = ctypes.c_int32(int(val))
            self._lib.dbus_message_iter_append_basic(ctypes.byref(it), dtype, ctypes.byref(c_val))
        elif dtype == DBUS_TYPE_UINT32:
            c_val = ctypes.c_uint32(int(val))
            self._lib.dbus_message_iter_append_basic(ctypes.byref(it), dtype, ctypes.byref(c_val))
        elif dtype == DBUS_TYPE_BOOLEAN:
            c_val = ctypes.c_uint32(1 if val else 0)
            self._lib.dbus_message_iter_append_basic(ctypes.byref(it), dtype, ctypes.byref(c_val))

    def _append_variant(self, it: _DBusIter, sig: str, val: object) -> None:
        sub = _DBusIter()
        self._lib.dbus_message_iter_open_container(ctypes.byref(it), DBUS_TYPE_VARIANT, sig.encode("ascii"), ctypes.byref(sub))
        if sig == "s":
            self._append_basic(sub, DBUS_TYPE_STRING, val)
        elif sig == "o":
            self._append_basic(sub, DBUS_TYPE_OBJECT_PATH, val)
        elif sig == "b":
            self._append_basic(sub, DBUS_TYPE_BOOLEAN, val)
        elif sig == "i":
            self._append_basic(sub, DBUS_TYPE_INT32, val)
        elif sig == "u":
            self._append_basic(sub, DBUS_TYPE_UINT32, val)
        elif sig == "as":
            arr = _DBusIter()
            self._lib.dbus_message_iter_open_container(ctypes.byref(sub), DBUS_TYPE_ARRAY, b"s", ctypes.byref(arr))
            for item in val:
                self._append_basic(arr, DBUS_TYPE_STRING, item)
            self._lib.dbus_message_iter_close_container(ctypes.byref(sub), ctypes.byref(arr))
        self._lib.dbus_message_iter_close_container(ctypes.byref(it), ctypes.byref(sub))

    def _append_dict_sv(self, it: _DBusIter, mapping: dict[str, tuple[str, object]]) -> None:
        arr = _DBusIter()
        self._lib.dbus_message_iter_open_container(ctypes.byref(it), DBUS_TYPE_ARRAY, b"{sv}", ctypes.byref(arr))
        for k, (sig, v) in mapping.items():
            entry = _DBusIter()
            self._lib.dbus_message_iter_open_container(ctypes.byref(arr), DBUS_TYPE_DICT_ENTRY, None, ctypes.byref(entry))
            self._append_basic(entry, DBUS_TYPE_STRING, k)
            self._append_variant(entry, sig, v)
            self._lib.dbus_message_iter_close_container(ctypes.byref(arr), ctypes.byref(entry))
        self._lib.dbus_message_iter_close_container(ctypes.byref(it), ctypes.byref(arr))

    def _append_menu_node(self, it: _DBusIter, node_id: int, props: dict[str, tuple[str, object]], children: list) -> None:
        st = _DBusIter()
        self._lib.dbus_message_iter_open_container(ctypes.byref(it), DBUS_TYPE_STRUCT, None, ctypes.byref(st))
        self._append_basic(st, DBUS_TYPE_INT32, node_id)
        self._append_dict_sv(st, props)
        av = _DBusIter()
        self._lib.dbus_message_iter_open_container(ctypes.byref(st), DBUS_TYPE_ARRAY, b"v", ctypes.byref(av))
        for ch_id, ch_props in children:
            v = _DBusIter()
            self._lib.dbus_message_iter_open_container(ctypes.byref(av), DBUS_TYPE_VARIANT, b"(ia{sv}av)", ctypes.byref(v))
            self._append_menu_node(v, ch_id, ch_props, [])
            self._lib.dbus_message_iter_close_container(ctypes.byref(av), ctypes.byref(v))
        self._lib.dbus_message_iter_close_container(ctypes.byref(st), ctypes.byref(av))
        self._lib.dbus_message_iter_close_container(ctypes.byref(it), ctypes.byref(st))

    # ---- reading incoming arguments ----
    def _read_basic(self, it: _DBusIter) -> object:
        t = self._lib.dbus_message_iter_get_arg_type(ctypes.byref(it))
        if t in (DBUS_TYPE_STRING, DBUS_TYPE_OBJECT_PATH):
            p = ctypes.c_char_p()
            self._lib.dbus_message_iter_get_basic(ctypes.byref(it), ctypes.byref(p))
            return p.value.decode("utf-8", "replace") if p.value else ""
        if t == DBUS_TYPE_INT32:
            v = ctypes.c_int32()
            self._lib.dbus_message_iter_get_basic(ctypes.byref(it), ctypes.byref(v))
            return v.value
        if t == DBUS_TYPE_UINT32:
            v = ctypes.c_uint32()
            self._lib.dbus_message_iter_get_basic(ctypes.byref(it), ctypes.byref(v))
            return v.value
        if t == DBUS_TYPE_BOOLEAN:
            v = ctypes.c_uint32()
            self._lib.dbus_message_iter_get_basic(ctypes.byref(it), ctypes.byref(v))
            return bool(v.value)
        return None

    def _read_int_array(self, it: _DBusIter) -> list[int]:
        out: list[int] = []
        if self._lib.dbus_message_iter_get_arg_type(ctypes.byref(it)) != DBUS_TYPE_ARRAY:
            return out
        sub = _DBusIter()
        self._lib.dbus_message_iter_recurse(ctypes.byref(it), ctypes.byref(sub))
        while self._lib.dbus_message_iter_get_arg_type(ctypes.byref(sub)) == DBUS_TYPE_INT32:
            out.append(int(self._read_basic(sub)))
            if not self._lib.dbus_message_iter_next(ctypes.byref(sub)):
                break
        return out

    # ---- property maps ----
    def _sni_props(self) -> dict[str, tuple[str, object]]:
        with self._state_lock:
            icon_name = self._icon_names.get(self._state_key, "virtualmic-tray-disconnected")
            title = self._title
        return {
            "Category": ("s", "ApplicationStatus"),
            "Id": ("s", "VirtualMic"),
            "Title": ("s", title),
            "Status": ("s", "Active"),
            "WindowId": ("i", 0),
            "IconThemePath": ("s", self._icon_dir),
            "IconName": ("s", icon_name),
            "OverlayIconName": ("s", ""),
            "AttentionIconName": ("s", ""),
            "AttentionMovieName": ("s", ""),
            "Menu": ("o", "/MenuBar"),
            "ItemIsMenu": ("b", True),
        }

    @staticmethod
    def _menu_props() -> dict[str, tuple[str, object]]:
        return {
            "Version": ("u", 3),
            "TextDirection": ("s", "ltr"),
            "Status": ("s", "normal"),
            "IconThemePath": ("as", []),
        }

    # ---- public API ----
    def show(self) -> None:
        if self._visible:
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._serve_loop, name="vmic-dbus-tray", daemon=True)
        self._thread.start()
        self._visible = True

    def isVisible(self) -> bool:
        return self._visible

    def set_icon_state(self, state_key: str) -> None:
        with self._state_lock:
            if state_key == self._state_key:
                return
            self._state_key = state_key
        self._sig_queue.put(("NewIcon", None))

    def set_title(self, title: str) -> None:
        with self._state_lock:
            if title == self._title:
                return
            self._title = title
        self._sig_queue.put(("NewTitle", None))

    def set_muted(self, muted: bool) -> None:
        with self._state_lock:
            if muted == self._muted:
                return
            self._muted = muted
            for iid, p, _cb in self._items:
                if iid == 3:
                    p["toggle-state"] = ("i", 1 if muted else 0)
                    break
            self._revision += 1
            rev = self._revision
        self._sig_queue.put(("MenuMuted", (rev, 1 if muted else 0)))

    def hide(self) -> None:
        if not self._visible:
            return
        self._visible = False
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        if self._conn:
            try:
                self._lib.dbus_connection_close(self._conn)
                self._lib.dbus_connection_unref(self._conn)
            except Exception:
                pass
            self._conn = None

    # ---- D-Bus event loop ----
    def _register_with_watcher(self) -> None:
        call = self._lib.dbus_message_new_method_call(
            b"org.kde.StatusNotifierWatcher",
            b"/StatusNotifierWatcher",
            b"org.kde.StatusNotifierWatcher",
            b"RegisterStatusNotifierItem",
        )
        if not call:
            return
        it = _DBusIter()
        self._lib.dbus_message_iter_init_append(call, ctypes.byref(it))
        self._append_basic(it, DBUS_TYPE_STRING, self._service_name)
        self._lib.dbus_connection_send(self._conn, call, None)
        self._lib.dbus_connection_flush(self._conn)
        self._lib.dbus_message_unref(call)

    def _emit_signal(self, path: bytes, iface: bytes, name: bytes, setup=None) -> None:
        sig = self._lib.dbus_message_new_signal(path, iface, name)
        if not sig:
            return
        if setup is not None:
            it = _DBusIter()
            self._lib.dbus_message_iter_init_append(sig, ctypes.byref(it))
            setup(it)
        self._lib.dbus_connection_send(self._conn, sig, None)
        self._lib.dbus_message_unref(sig)

    def _flush_signals(self) -> None:
        dirty = False
        while True:
            try:
                kind, payload = self._sig_queue.get_nowait()
            except queue.Empty:
                break
            dirty = True
            if kind == "NewIcon":
                self._emit_signal(b"/StatusNotifierItem", b"org.kde.StatusNotifierItem", b"NewIcon")
            elif kind == "NewTitle":
                self._emit_signal(b"/StatusNotifierItem", b"org.kde.StatusNotifierItem", b"NewTitle")
            elif kind == "MenuMuted":
                rev, state_val = payload

                def _props_sig(it: _DBusIter) -> None:
                    arr = _DBusIter()
                    self._lib.dbus_message_iter_open_container(ctypes.byref(it), DBUS_TYPE_ARRAY, b"(ia{sv})", ctypes.byref(arr))
                    st = _DBusIter()
                    self._lib.dbus_message_iter_open_container(ctypes.byref(arr), DBUS_TYPE_STRUCT, None, ctypes.byref(st))
                    self._append_basic(st, DBUS_TYPE_INT32, 3)
                    self._append_dict_sv(st, {"toggle-state": ("i", state_val)})
                    self._lib.dbus_message_iter_close_container(ctypes.byref(arr), ctypes.byref(st))
                    self._lib.dbus_message_iter_close_container(ctypes.byref(it), ctypes.byref(arr))
                    rem = _DBusIter()
                    self._lib.dbus_message_iter_open_container(ctypes.byref(it), DBUS_TYPE_ARRAY, b"(ias)", ctypes.byref(rem))
                    self._lib.dbus_message_iter_close_container(ctypes.byref(it), ctypes.byref(rem))

                def _layout_sig(it: _DBusIter) -> None:
                    self._append_basic(it, DBUS_TYPE_UINT32, rev)
                    self._append_basic(it, DBUS_TYPE_INT32, 0)

                self._emit_signal(b"/MenuBar", b"com.canonical.dbusmenu", b"ItemsPropertiesUpdated", _props_sig)
                self._emit_signal(b"/MenuBar", b"com.canonical.dbusmenu", b"LayoutUpdated", _layout_sig)
        if dirty:
            self._lib.dbus_connection_flush(self._conn)

    def _send_reply(self, msg, setup=None) -> None:
        if self._lib.dbus_message_get_no_reply(msg):
            return
        reply = self._lib.dbus_message_new_method_return(msg)
        if not reply:
            return
        if setup is not None:
            it = _DBusIter()
            self._lib.dbus_message_iter_init_append(reply, ctypes.byref(it))
            setup(it)
        self._lib.dbus_connection_send(self._conn, reply, None)
        self._lib.dbus_connection_flush(self._conn)
        self._lib.dbus_message_unref(reply)

    def _send_error(self, msg, name: bytes, text: bytes) -> None:
        if self._lib.dbus_message_get_no_reply(msg):
            return
        err = self._lib.dbus_message_new_error(msg, name, text)
        if err:
            self._lib.dbus_connection_send(self._conn, err, None)
            self._lib.dbus_connection_flush(self._conn)
            self._lib.dbus_message_unref(err)

    def _handle_message(self, msg) -> None:
        # DBUS_MESSAGE_TYPE_METHOD_CALL == 1
        if self._lib.dbus_message_get_type(msg) != 1:
            return
        path_raw = self._lib.dbus_message_get_path(msg)
        iface_raw = self._lib.dbus_message_get_interface(msg)
        member_raw = self._lib.dbus_message_get_member(msg)
        path = path_raw.decode("utf-8", "replace") if path_raw else ""
        iface = iface_raw.decode("utf-8", "replace") if iface_raw else ""
        member = member_raw.decode("utf-8", "replace") if member_raw else ""

        if iface == "org.freedesktop.DBus.Peer" and member == "Ping":
            self._send_reply(msg)
            return

        if iface == "org.freedesktop.DBus.Introspectable" and member == "Introspect":
            xml = _SNI_XML if path == "/StatusNotifierItem" else (_MENU_XML if path == "/MenuBar" else "")
            if xml:
                self._send_reply(msg, lambda it: self._append_basic(it, DBUS_TYPE_STRING, xml))
            else:
                self._send_error(msg, b"org.freedesktop.DBus.Error.UnknownObject", b"Unknown path")
            return

        if iface == "org.freedesktop.DBus.Properties":
            it = _DBusIter()
            has_arg = bool(self._lib.dbus_message_iter_init(msg, ctypes.byref(it)))
            target_iface = str(self._read_basic(it)) if has_arg else ""
            if target_iface == "org.kde.StatusNotifierItem" and path == "/StatusNotifierItem":
                props = self._sni_props()
            elif target_iface == "com.canonical.dbusmenu" and path == "/MenuBar":
                props = self._menu_props()
            else:
                props = {}

            if member == "GetAll":
                self._send_reply(msg, lambda r: self._append_dict_sv(r, props))
                return
            if member == "Get":
                prop_name = ""
                if has_arg and self._lib.dbus_message_iter_next(ctypes.byref(it)):
                    prop_name = str(self._read_basic(it))
                if prop_name in props:
                    sig, val = props[prop_name]
                    self._send_reply(msg, lambda r: self._append_variant(r, sig, val))
                else:
                    self._send_error(msg, b"org.freedesktop.DBus.Error.InvalidArgs", b"Unknown property")
                return

        if path == "/StatusNotifierItem" and iface == "org.kde.StatusNotifierItem":
            if member in ("SecondaryActivate", "XAyatanaSecondaryActivate"):
                self._bridge.sig_action.emit(0)
                self._send_reply(msg)
                return
            self._send_error(msg, b"org.freedesktop.DBus.Error.UnknownMethod", b"Unknown method")
            return

        if path == "/MenuBar" and iface == "com.canonical.dbusmenu":
            if member == "GetLayout":
                it = _DBusIter()
                parent_id = 0
                depth = -1
                if self._lib.dbus_message_iter_init(msg, ctypes.byref(it)):
                    parent_id = int(self._read_basic(it) or 0)
                    if self._lib.dbus_message_iter_next(ctypes.byref(it)):
                        depth = int(self._read_basic(it) if self._read_basic(it) is not None else -1)
                with self._state_lock:
                    rev = self._revision
                    items_snapshot = [(iid, dict(p)) for iid, p, _cb in self._items]

                def _write_layout(r: _DBusIter) -> None:
                    self._append_basic(r, DBUS_TYPE_UINT32, rev)
                    if parent_id == 0:
                        children = [] if depth == 0 else items_snapshot
                        self._append_menu_node(r, 0, {"children-display": ("s", "submenu")}, children)
                    else:
                        found = next(((iid, p) for iid, p in items_snapshot if iid == parent_id), None)
                        self._append_menu_node(r, parent_id, found[1] if found else {}, [])

                self._send_reply(msg, _write_layout)
                return

            if member == "GetGroupProperties":
                it = _DBusIter()
                ids: list[int] = []
                if self._lib.dbus_message_iter_init(msg, ctypes.byref(it)):
                    ids = self._read_int_array(it)
                id_set = set(ids)
                with self._state_lock:
                    items_snapshot = [
                        (iid, dict(p)) for iid, p, _cb in self._items
                        if not id_set or iid in id_set
                    ]

                def _write_group(r: _DBusIter) -> None:
                    arr = _DBusIter()
                    self._lib.dbus_message_iter_open_container(ctypes.byref(r), DBUS_TYPE_ARRAY, b"(ia{sv})", ctypes.byref(arr))
                    for iid, p in items_snapshot:
                        st = _DBusIter()
                        self._lib.dbus_message_iter_open_container(ctypes.byref(arr), DBUS_TYPE_STRUCT, None, ctypes.byref(st))
                        self._append_basic(st, DBUS_TYPE_INT32, iid)
                        self._append_dict_sv(st, p)
                        self._lib.dbus_message_iter_close_container(ctypes.byref(arr), ctypes.byref(st))
                    self._lib.dbus_message_iter_close_container(ctypes.byref(r), ctypes.byref(arr))

                self._send_reply(msg, _write_group)
                return

            if member == "GetProperty":
                it = _DBusIter()
                item_id = 0
                prop_name = ""
                if self._lib.dbus_message_iter_init(msg, ctypes.byref(it)):
                    item_id = int(self._read_basic(it) or 0)
                    if self._lib.dbus_message_iter_next(ctypes.byref(it)):
                        prop_name = str(self._read_basic(it) or "")
                found_prop = None
                with self._state_lock:
                    for iid, p, _cb in self._items:
                        if iid == item_id and prop_name in p:
                            found_prop = p[prop_name]
                            break
                if found_prop is not None:
                    sig, val = found_prop
                    self._send_reply(msg, lambda r: self._append_variant(r, sig, val))
                else:
                    self._send_reply(msg, lambda r: self._append_variant(r, "s", ""))
                return

            if member == "AboutToShow":
                self._send_reply(msg, lambda r: self._append_basic(r, DBUS_TYPE_BOOLEAN, False))
                return

            if member == "AboutToShowGroup":
                def _write_abg(r: _DBusIter) -> None:
                    for _ in range(2):
                        arr = _DBusIter()
                        self._lib.dbus_message_iter_open_container(ctypes.byref(r), DBUS_TYPE_ARRAY, b"i", ctypes.byref(arr))
                        self._lib.dbus_message_iter_close_container(ctypes.byref(r), ctypes.byref(arr))

                self._send_reply(msg, _write_abg)
                return

            if member == "Event":
                it = _DBusIter()
                item_id = -1
                event_id = ""
                if self._lib.dbus_message_iter_init(msg, ctypes.byref(it)):
                    item_id = int(self._read_basic(it) or -1)
                    if self._lib.dbus_message_iter_next(ctypes.byref(it)):
                        event_id = str(self._read_basic(it) or "")
                if event_id == "clicked" and item_id in self._callbacks:
                    self._bridge.sig_action.emit(item_id)
                self._send_reply(msg)
                return

            if member == "EventGroup":
                def _write_eg(r: _DBusIter) -> None:
                    arr = _DBusIter()
                    self._lib.dbus_message_iter_open_container(ctypes.byref(r), DBUS_TYPE_ARRAY, b"i", ctypes.byref(arr))
                    self._lib.dbus_message_iter_close_container(ctypes.byref(r), ctypes.byref(arr))

                self._send_reply(msg, _write_eg)
                return

            self._send_error(msg, b"org.freedesktop.DBus.Error.UnknownMethod", b"Unknown method")
            return

        self._send_error(msg, b"org.freedesktop.DBus.Error.UnknownObject", b"Unknown object")

    def _serve_loop(self) -> None:
        self._register_with_watcher()
        while not self._stop_event.is_set():
            self._flush_signals()
            self._lib.dbus_connection_read_write(self._conn, 150)
            while not self._stop_event.is_set():
                msg = self._lib.dbus_connection_pop_message(self._conn)
                if not msg:
                    break
                try:
                    self._handle_message(msg)
                except Exception as exc:
                    print(f"[dbus-tray] handler error: {exc}")
                finally:
                    self._lib.dbus_message_unref(msg)
