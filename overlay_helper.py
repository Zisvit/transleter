#!/usr/bin/env python3
"""
Overlay helper — runs as a separate process on XWayland.
Creates a fullscreen transparent overlay with X11 SHAPE click-through.
Receives render commands via Unix socket from the main app.
"""

import os
os.environ["QT_QPA_PLATFORM"] = "xcb"

import sys
import json
import socket
import threading
import tempfile
import ctypes

from PyQt5.QtWidgets import QApplication, QWidget
from PyQt5.QtCore import Qt, QRectF, QPointF, pyqtSignal, QObject
from PyQt5.QtGui import (
    QPainter, QColor, QFont, QFontMetrics, QPen, QPainterPath
)


class OverlaySignals(QObject):
    cmd_show = pyqtSignal(list)
    cmd_status = pyqtSignal(str)
    cmd_hide = pyqtSignal()
    cmd_quit = pyqtSignal()


class OverlayWindow(QWidget):
    def __init__(self):
        super().__init__()
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_NoSystemBackground)
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
        )

        self._items: list = []
        self._status: str = ""
        self._font_cache: dict = {}
        self._font_family = self._find_font()
        self._visible = False

        self._signals = OverlaySignals()
        self._signals.cmd_show.connect(self._on_show)
        self._signals.cmd_status.connect(self._on_status)
        self._signals.cmd_hide.connect(self._on_hide)
        self._signals.cmd_quit.connect(lambda: QApplication.quit())

    def _find_font(self) -> str:
        for p in ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
                  "/usr/share/fonts/truetype/liberation/"
                  "LiberationSans-Bold.ttf"]:
            if os.path.exists(p):
                return p
        return ""

    def _get_qfont(self, size: float) -> QFont:
        key = round(size, 1)
        if key not in self._font_cache:
            family = self._font_family or "monospace"
            f = QFont(family)
            f.setPointSizeF(key)
            f.setBold(True)
            self._font_cache[key] = f
        return self._font_cache[key]

    def _on_show(self, items: list):
        self._items = [(it, it.get("text", "")) for it in items]
        if not self._visible:
            self._visible = True
            screen = QApplication.instance().primaryScreen().geometry()
            self.setGeometry(screen)
            self.showFullScreen()
            self.raise_()
            self._apply_clickthrough()
        else:
            self.update()

    def _apply_clickthrough(self):
        try:
            x11 = ctypes.CDLL("libX11.so.6")
            xext = ctypes.CDLL("libXext.so.6")
            display = x11.XOpenDisplay(None)
            if not display:
                return
            wid = int(self.winId())
            xext.XShapeCombineRectangles(display, wid, 2, 0, 0, None, 0, 0)
            x11.XFlush(display)
            x11.XCloseDisplay(display)
            print("[overlay] Click-through active (SHAPE)", flush=True)
        except Exception as e:
            print(f"[overlay] SHAPE failed: {e}", flush=True)

    def _on_hide(self):
        self._visible = False
        self._status = ""
        self.hide()
        self._items = []
        self.update()

    def _on_status(self, text: str):
        self._status = text
        self.update()

    def _fit_font(self, text: str, box_w: int, box_h: int) -> QFont:
        box_w = max(box_w, 20)
        box_h = max(box_h, 14)
        lo, hi = 4.0, float(box_h)
        best = self._get_qfont(lo)
        for _ in range(30):
            mid = (lo + hi) / 2
            font = self._get_qfont(mid)
            fm = QFontMetrics(font)
            if fm.height() <= box_h and fm.horizontalAdvance(text) <= box_w:
                best = font
                lo = mid
            else:
                hi = mid
            if hi - lo < 0.5:
                break
        return best

    def paintEvent(self, event):
        if not self._visible:
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setRenderHint(QPainter.TextAntialiasing)

        for block, translated in self._items:
            x1, y1, x2, y2 = block["bbox"]
            bw = x2 - x1
            bh = y2 - y1
            if bw < 8 or bh < 8:
                continue

            font = self._fit_font(translated, bw, bh)
            fm = QFontMetrics(font)

            p.setClipRect(QRectF(float(x1) - 2, float(y1) - 2,
                                 float(bw) + 4, float(bh) + 4))

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 200))
            p.drawRect(QRectF(float(x1), float(y1), float(bw), float(bh)))

            tx = float(x1)
            ty = float(y1) + fm.ascent()
            path = QPainterPath()
            path.addText(QPointF(tx, ty), font, translated)

            pen = QPen(QColor(0, 0, 0, 255))
            pen.setWidthF(max(1.0, font.pointSizeF() / 10))
            pen.setCapStyle(Qt.RoundCap)
            pen.setJoinStyle(Qt.RoundJoin)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawPath(path)

            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 255, 136))
            p.drawPath(path)

        if self._status:
            sf = QFont(self._font_family or "monospace", 11)
            sf.setBold(True)
            sfm = QFontMetrics(sf)
            sw = sfm.horizontalAdvance(self._status)
            sh = sfm.height()
            sx = self.width() - sw - 12
            sy = 12
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 160))
            p.drawRoundedRect(QRectF(float(sx - 6), float(sy - 2),
                                     float(sh + 12), float(sh + 8)), 4, 4)
            p.setPen(QColor(0, 255, 136))
            p.setBrush(Qt.NoBrush)
            p.setFont(sf)
            p.drawText(QPointF(float(sx), float(sy + sh - 3)), self._status)

        p.setClipping(False)
        p.end()


class SocketServer(threading.Thread):
    def __init__(self, overlay: OverlayWindow, sock_path: str):
        super().__init__(daemon=True)
        self._overlay = overlay
        self._sock_path = sock_path

    def run(self):
        if os.path.exists(self._sock_path):
            os.unlink(self._sock_path)
        srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        srv.bind(self._sock_path)
        srv.listen(1)
        while True:
            try:
                conn, _ = srv.accept()
                data = b""
                while True:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                conn.close()
                if not data:
                    continue
                msg = json.loads(data.decode())
                cmd = msg.get("cmd")
                if cmd == "show":
                    items_raw = msg.get("items", [])
                    self._overlay._signals.cmd_show.emit(items_raw)
                elif cmd == "status":
                    self._overlay._signals.cmd_status.emit(msg.get("text", ""))
                elif cmd == "hide":
                    self._overlay._signals.cmd_hide.emit()
                elif cmd == "quit":
                    self._overlay._signals.cmd_quit.emit()
                    return
            except Exception as e:
                print(f"[overlay] socket error: {e}", flush=True)


def main():
    sock_path = sys.argv[1] if len(sys.argv) > 1 else tempfile.mktemp(suffix=".sock")

    app = QApplication(sys.argv)
    overlay = OverlayWindow()

    print(f"[overlay] sock={sock_path}", flush=True)

    server = SocketServer(overlay, sock_path)
    server.start()

    try:
        app.exec_()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
