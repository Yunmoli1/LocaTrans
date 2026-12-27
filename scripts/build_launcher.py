"""生成多分辨率 LocaTrans 图标（src/icons/app.ico）并编译轻量原生启动器 LocaTrans.exe。

优点:
  - 体积 < 20 KB，自带高清 LT 图标，双击启动无任何黑框闪现
  - 直接运行工作区 .venv + src/app.py，修改代码无需重复打包数百 MB 的 PyInstaller
"""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PIL import Image
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parent.parent
SVG_PATH = ROOT / "src" / "icons" / "app.svg"
ICO_PATH = ROOT / "src" / "icons" / "app.ico"
EXE_PATH = ROOT / "LocaTrans.exe"

LAUNCHER_CS = r"""using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Program {
    [STAThread]
    static void Main(string[] args) {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        string pyw = Path.Combine(root, ".venv", "Scripts", "pythonw.exe");
        string script = Path.Combine(root, "src", "app.py");
        if (!File.Exists(pyw)) {
            MessageBox.Show(
                "未找到 Python 运行环境:\n" + pyw,
                "LocaTrans 启动失败",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }
        if (!File.Exists(script)) {
            MessageBox.Show(
                "未找到主程序入口:\n" + script,
                "LocaTrans 启动失败",
                MessageBoxButtons.OK,
                MessageBoxIcon.Error
            );
            return;
        }
        var psi = new ProcessStartInfo {
            FileName = pyw,
            Arguments = "\"" + script + "\"",
            WorkingDirectory = root,
            UseShellExecute = false,
            CreateNoWindow = true
        };
        Process.Start(psi);
    }
}
"""


def build_ico() -> None:
    app = QApplication.instance() or QApplication([])
    icon = QIcon(str(SVG_PATH))
    sizes = [16, 24, 32, 48, 64, 128, 256]
    pil_imgs: list[Image.Image] = []
    for sz in sizes:
        pm = icon.pixmap(sz, sz)
        ba = QByteArray()
        buf = QBuffer(ba)
        buf.open(QIODevice.WriteOnly)
        pm.save(buf, "PNG")
        buf.close()
        import io

        im = Image.open(io.BytesIO(bytes(ba.data()))).convert("RGBA")
        pil_imgs.append(im)

    ICO_PATH.parent.mkdir(parents=True, exist_ok=True)
    pil_imgs[-1].save(
        str(ICO_PATH),
        format="ICO",
        sizes=[(s, s) for s in sizes],
        append_images=pil_imgs[:-1],
    )
    print(f"[1] 图标生成完成: {ICO_PATH} ({ICO_PATH.stat().st_size} bytes)")


def compile_exe() -> None:
    candidates = sorted(
        Path(r"C:\Windows\Microsoft.NET\Framework64").glob("v4*/csc.exe"),
        reverse=True,
    )
    if not candidates:
        raise RuntimeError("未找到 Windows 内置 csc.exe (.NET Framework 4.x)")
    csc = candidates[0]

    with tempfile.TemporaryDirectory() as td:
        cs_file = Path(td) / "launcher.cs"
        cs_file.write_text(LAUNCHER_CS, encoding="utf-8")
        cmd = [
            str(csc),
            "/nologo",
            "/optimize+",
            "/target:winexe",
            f"/win32icon:{ICO_PATH}",
            "/r:System.Windows.Forms.dll",
            f"/out:{EXE_PATH}",
            str(cs_file),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(f"csc 编译失败:\n{res.stdout}\n{res.stderr}")
    print(f"[2] 启动器编译完成: {EXE_PATH} ({EXE_PATH.stat().st_size} bytes)")


if __name__ == "__main__":
    build_ico()
    compile_exe()
