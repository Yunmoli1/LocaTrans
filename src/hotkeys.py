"""Windows 原生全局热键管理（零第三方依赖，基于 Win32 RegisterHotKey + Qt NativeEventFilter）。

采用线程级注册（hwnd=None），窗口最小化到托盘或切换置顶标志重建 HWND 时热键依然有效。
提供可用热键自动探测（is_available / find_available）与多开实例冲突排查。
非 Windows 平台或离屏模式下安全降级为无操作。
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import os
import sys
from pathlib import Path

from PySide6.QtCore import QAbstractNativeEventFilter, QObject, Signal
from PySide6.QtWidgets import QApplication

WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409

SHOW_CANDIDATES = [
    "Alt+Shift+Q",
    "Alt+Shift+Z",
    "Ctrl+Alt+G",
    "Ctrl+Shift+Z",
    "Ctrl+Alt+Q",
    "F9",
]
CLIPBOARD_CANDIDATES = [
    "Alt+Shift+T",
    "Ctrl+Alt+T",
    "Alt+Shift+Y",
    "Ctrl+Shift+Y",
    "Ctrl+Alt+Y",
    "F10",
]
SNIP_CANDIDATES = [
    "Alt+Shift+S",
    "Alt+Shift+A",
    "Alt+Shift+D",
    "Ctrl+Shift+S",
    "Ctrl+Alt+S",
    "F11",
]

_USER32 = (
    ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None
)

_SPECIAL_VKS: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "RETURN": 0x0D,
    "ENTER": 0x0D,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "BACKSPACE": 0x08,
    "INSERT": 0x2D,
    "INS": 0x2D,
    "DELETE": 0x2E,
    "DEL": 0x2E,
    "HOME": 0x24,
    "END": 0x23,
    "PGUP": 0x21,
    "PAGEUP": 0x21,
    "PGDOWN": 0x22,
    "PAGEDOWN": 0x22,
    "UP": 0x26,
    "DOWN": 0x28,
    "LEFT": 0x25,
    "RIGHT": 0x27,
    "`": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}
for _n in range(1, 13):
    _SPECIAL_VKS[f"F{_n}"] = 0x6F + _n


def parse_hotkey(sequence: str) -> tuple[int, int] | None:
    """把类似 'Ctrl+Alt+T' / 'Ctrl+Alt+Z' / 'F9' 的快捷键字符串解析为 (modifiers, vk)。

    要求非功能键（非 F1~F12）必须带至少一个修饰键，防止误劫持普通打字。
    """
    raw = (sequence or "").strip()
    if not raw:
        return None
    parts = [p.strip() for p in raw.split("+") if p.strip()]
    if not parts:
        return None

    mods = 0
    key_token = ""
    for part in parts:
        up = part.upper()
        if up in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif up == "ALT":
            mods |= MOD_ALT
        elif up == "SHIFT":
            mods |= MOD_SHIFT
        elif up in ("META", "WIN", "SUPER"):
            mods |= MOD_WIN
        else:
            key_token = up

    if not key_token:
        return None

    vk: int | None = None
    if len(key_token) == 1 and ("A" <= key_token <= "Z" or "0" <= key_token <= "9"):
        vk = ord(key_token)
    elif key_token in _SPECIAL_VKS:
        vk = _SPECIAL_VKS[key_token]
    if vk is None:
        return None

    is_fn_key = 0x70 <= vk <= 0x7B  # F1~F12
    if mods == 0 and not is_fn_key:
        return None
    return mods | MOD_NOREPEAT, vk


def has_other_app_instance() -> bool:
    """检测后台是否已存在另一个 LocaTrans 进程实例（兼容源码运行与独立 exe 运行）。"""
    try:
        import psutil

        ignore_pids = {os.getpid(), os.getppid()}
        frozen = bool(getattr(sys, "frozen", False))
        exe_name = Path(sys.executable).name.lower() if frozen else ""
        app_path = str((Path(__file__).resolve().parent / "app.py")).lower()
        for proc in psutil.process_iter(["pid", "ppid", "name", "cmdline"]):
            pid = proc.info["pid"]
            if pid in ignore_pids or proc.info.get("ppid") in ignore_pids:
                continue
            if frozen:
                if (proc.info.get("name") or "").lower() == exe_name:
                    return True
            else:
                cmdline = proc.info.get("cmdline") or []
                joined = " ".join(str(a) for a in cmdline).lower()
                if app_path in joined or (("locatrans" in joined or "zcode-translation" in joined) and "app.py" in joined):
                    return True
    except Exception:
        pass
    return False


class _WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, on_hotkey_id) -> None:
        super().__init__()
        self._on_hotkey_id = on_hotkey_id

    def nativeEventFilter(self, eventType, message):
        if eventType in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            try:
                msg = wt.MSG.from_address(int(message))
                if msg.message == WM_HOTKEY:
                    self._on_hotkey_id(int(msg.wParam))
                    return True, 0
            except Exception:
                pass
        return False, 0


class GlobalHotkeyManager(QObject):
    """管理多个全局热键的注册、注销、冲突诊断与可用键探测。"""

    triggered = Signal(str)  # 动作名（如 "show" / "clipboard"）

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._enabled = (
            _USER32 is not None
            and os.environ.get("QT_QPA_PLATFORM", "").lower() != "offscreen"
        )
        self._id_to_name: dict[int, str] = {}
        self._name_to_id: dict[str, int] = {}
        self._next_id = 0x5A01
        self._filter: _WinHotkeyFilter | None = None

        if self._enabled:
            app = QApplication.instance()
            if app is not None:
                self._filter = _WinHotkeyFilter(self._dispatch)
                app.installNativeEventFilter(self._filter)

    def _dispatch(self, hotkey_id: int) -> None:
        name = self._id_to_name.get(hotkey_id)
        if name:
            self.triggered.emit(name)

    def unregister_all(self) -> None:
        if self._enabled and _USER32 is not None:
            for hid in list(self._id_to_name):
                try:
                    _USER32.UnregisterHotKey(None, hid)
                except Exception:
                    pass
        self._id_to_name.clear()
        self._name_to_id.clear()

    def is_available(self, sequence: str) -> bool:
        """试探指定热键当前在系统内是否空闲（瞬时注册并立即释放）。"""
        parsed = parse_hotkey(sequence)
        if parsed is None:
            return False
        if not self._enabled or _USER32 is None:
            return True
        mods, vk = parsed
        probe_id = 0x5F99
        ok = bool(_USER32.RegisterHotKey(None, probe_id, mods, vk))
        if ok:
            _USER32.UnregisterHotKey(None, probe_id)
        return ok

    def find_available(
        self, candidates: list[str], exclude: set[tuple[int, int]] | None = None
    ) -> str | None:
        """从候选列表中找出首个未被占用且不与 exclude 重复的可用热键。"""
        excl = exclude or set()
        for seq in candidates:
            parsed = parse_hotkey(seq)
            if parsed is None or parsed in excl:
                continue
            if self.is_available(seq):
                return seq
        return None

    def register(self, name: str, sequence: str) -> tuple[bool, str]:
        """注册一条热键，返回 (是否成功, 状态说明)。"""
        seq = (sequence or "").strip()
        if not seq:
            return True, "未设置"
        parsed = parse_hotkey(seq)
        if parsed is None:
            return False, "格式无效（需含 Ctrl/Alt/Shift 或使用 F1-F12）"
        if not self._enabled or _USER32 is None:
            return True, "当前环境跳过注册"

        mods, vk = parsed
        hid = self._next_id
        self._next_id += 1
        ctypes.set_last_error(0)
        ok = bool(_USER32.RegisterHotKey(None, hid, mods, vk))
        if not ok:
            err = ctypes.get_last_error()
            if err == ERROR_HOTKEY_ALREADY_REGISTERED:
                if has_other_app_instance():
                    return False, f"「{seq}」冲突：后台似乎已多开另一个 LocaTrans"
                return (
                    False,
                    f"「{seq}」已被外部程序占用（Windows 不支持查询具体进程，可点下方自动换键）",
                )
            return False, f"「{seq}」注册失败（错误码 {err}）"
        self._id_to_name[hid] = name
        self._name_to_id[name] = hid
        return True, f"已生效（{seq}）"

    def shutdown(self) -> None:
        self.unregister_all()
        if self._filter is not None:
            app = QApplication.instance()
            if app is not None:
                try:
                    app.removeNativeEventFilter(self._filter)
                except Exception:
                    pass
            self._filter = None
