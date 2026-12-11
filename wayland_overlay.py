#!/usr/bin/env python3
"""
Native Wayland layer-shell overlay.
Pure Python, no Qt/GTK/X11 — uses raw Wayland wire protocol via ctypes.
Creates an overlay surface at the OVERLAY layer (above everything) with
empty input region (click-through).

Critical: after wl_display_connect, we NEVER call wl_display_roundtrip/dispatch.
The C library's internal event buffer conflicts with raw socket reads.
All I/O is done directly on the socket fd.
"""

import ctypes
import json
import mmap
import os
import select
import socket
import struct
import sys
import tempfile
import time

from PIL import Image, ImageDraw, ImageFont


def align4(n):
    return (n + 3) & ~3


class WaylandClient:
    def __init__(self):
        self._next_id = 1
        self._sock = None
        self._d = None
        self._wl = None
        self._in_data = bytearray()

    def connect(self):
        self._wl = ctypes.CDLL('libwayland-client.so.0')
        self._wl.wl_display_connect.restype = ctypes.c_void_p
        self._wl.wl_display_connect.argtypes = [ctypes.c_char_p]
        self._wl.wl_display_get_fd.restype = ctypes.c_int
        self._wl.wl_display_get_fd.argtypes = [ctypes.c_void_p]
        self._wl.wl_display_disconnect.restype = None
        self._wl.wl_display_disconnect.argtypes = [ctypes.c_void_p]

        self._d = self._wl.wl_display_connect(None)
        if not self._d:
            raise RuntimeError("wl_display_connect failed")
        fd = self._wl.wl_display_get_fd(self._d)
        self._sock = socket.fromfd(fd, socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.setblocking(False)
        print(f"[wl] connected, fd={fd}", flush=True)

    def disconnect(self):
        if self._wl and self._d:
            self._wl.wl_display_disconnect(self._d)
            self._d = None

    def _alloc_id(self):
        self._next_id += 1
        return self._next_id

    def _send(self, obj_id, opcode, payload, fds=None):
        size = 8 + len(payload)
        msg = struct.pack('=II', obj_id, (size << 16) | opcode) + payload
        if fds is not None:
            anc = [(socket.SOL_SOCKET, socket.SCM_RIGHTS,
                     b''.join(struct.pack('=i', fd) for fd in fds))]
            self._sock.sendmsg([msg], anc)
        else:
            self._sock.sendall(msg)

    def _recv_one(self):
        """Receive one complete Wayland message. Returns (obj_id, opcode, payload) or None."""
        buf = self._in_data
        while True:
            if len(buf) >= 8:
                size_op = struct.unpack_from('=I', buf, 4)[0]
                msg_size = (size_op >> 16) & 0xFFFF
                opcode = size_op & 0xFFFF
                if msg_size < 8:
                    return None
                if len(buf) >= msg_size:
                    obj_id = struct.unpack_from('=I', buf, 0)[0]
                    payload = bytes(buf[8:msg_size])
                    self._in_data = bytearray(buf[msg_size:])
                    return (obj_id, opcode, payload)
            try:
                chunk = self._sock.recv(65536)
            except BlockingIOError:
                return None
            if not chunk:
                raise ConnectionError("Wayland socket closed")
            buf += chunk

    def read_events(self, timeout=2.0):
        """Read and yield Wayland events until timeout."""
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self._recv_one()
            if msg is None:
                remain = deadline - time.time()
                if remain <= 0:
                    return
                try:
                    select.select([self._sock], [], [], min(0.05, remain))
                except (ValueError, OSError):
                    return
                continue
            yield msg

    def sync_roundtrip(self):
        """Raw roundtrip: send wl_display.sync, wait for wl_callback.done."""
        cb_id = self._alloc_id()
        self._send(1, 0, struct.pack('=I', cb_id))  # wl_display.sync
        for obj_id, opcode, payload in self.read_events(timeout=3):
            if obj_id == cb_id and opcode == 0:  # wl_callback.done
                return

    # -- String encoding --
    @staticmethod
    def _str(s):
        b = s.encode('utf-8') + b'\x00'
        return struct.pack('=I', len(b)) + b + b'\x00' * ((-(len(b))) % 4)

    # -- wl_registry --
    def get_registry(self):
        reg_id = self._alloc_id()
        self._send(1, 1, struct.pack('=I', reg_id))  # wl_display.get_registry
        return reg_id

    def registry_bind(self, reg_id, name, interface, version):
        new_id = self._alloc_id()
        payload = (
            struct.pack('=I', name) +
            self._str(interface) +
            struct.pack('=I', version) +
            struct.pack('=I', new_id)
        )
        self._send(reg_id, 0, payload)  # wl_registry.bind
        return new_id

    # -- wl_compositor --
    def create_surface(self, comp_id):
        new_id = self._alloc_id()
        self._send(comp_id, 0, struct.pack('=I', new_id))
        return new_id

    def create_region(self, comp_id):
        new_id = self._alloc_id()
        self._send(comp_id, 1, struct.pack('=I', new_id))
        return new_id

    # -- wl_region --
    def region_add(self, reg_id, x, y, w, h):
        self._send(reg_id, 0, struct.pack('=iiii', x, y, w, h))

    # -- wl_surface --
    def surface_attach(self, surf_id, buf_id, x, y):
        self._send(surf_id, 1, struct.pack('=Iii', buf_id, x, y))

    def surface_damage_buffer(self, surf_id, x, y, w, h):
        self._send(surf_id, 9, struct.pack('=iiii', x, y, w, h))

    def surface_commit(self, surf_id):
        self._send(surf_id, 6, b'')

    def surface_set_input_region(self, surf_id, reg_id):
        self._send(surf_id, 5, struct.pack('=I', reg_id))

    # -- wl_shm --
    def shm_create_pool(self, shm_id, fd, size):
        new_id = self._alloc_id()
        self._send(shm_id, 0, struct.pack('=Ii', new_id, size), fds=[fd])
        return new_id

    # -- wl_shm_pool --
    def shm_pool_create_buffer(self, pool_id, offset, w, h, stride, fmt):
        new_id = self._alloc_id()
        self._send(pool_id, 0, struct.pack('=IiiIII', new_id, offset, w, h, stride, fmt))
        return new_id

    # -- zwlr_layer_shell_v1 --
    def layer_shell_get_layer_surface(self, ls_id, surf_id, output_id, layer, ns):
        new_id = self._alloc_id()
        payload = struct.pack('=I', new_id) + struct.pack('=III', surf_id, output_id, layer) + self._str(ns)
        self._send(ls_id, 0, payload)
        return new_id

    # -- zwlr_layer_surface_v1 --
    def layer_surface_set_anchor(self, ls_id, anchor):
        self._send(ls_id, 1, struct.pack('=I', anchor))

    def layer_surface_set_exclusive_zone(self, ls_id, zone):
        self._send(ls_id, 2, struct.pack('=i', zone))

    def layer_surface_set_keyboard_interactivity(self, ls_id, mode):
        self._send(ls_id, 4, struct.pack('=I', mode))

    def layer_surface_ack_configure(self, ls_id, serial):
        self._send(ls_id, 6, struct.pack('=I', serial))


# ---------------------------------------------------------------------------
# SHM buffer
# ---------------------------------------------------------------------------
class ShmBuffer:
    def __init__(self, wl, shm_id, width, height):
        self.width = width
        self.height = height
        self.stride = width * 4
        self.size = self.stride * height

        self._fd_path = tempfile.mktemp(suffix='.shm')
        fd = os.open(self._fd_path, os.O_RDWR | os.O_CREAT | os.O_TRUNC)
        os.ftruncate(fd, self.size)
        self._mm = mmap.mmap(fd, self.size)
        os.close(fd)

        real_fd = os.open(self._fd_path, os.O_RDWR)
        pool_id = wl.shm_create_pool(shm_id, real_fd, self.size)
        self.buffer_id = wl.shm_pool_create_buffer(pool_id, 0, width, height, self.stride, 0)
        os.close(real_fd)

    def fill_rect(self, x, y, w, h, r, g, b, a=255):
        argb = struct.pack('=I', (a << 24) | (r << 16) | (g << 8) | b)
        x1, y1 = max(0, x), max(0, y)
        x2, y2 = min(self.width, x + w), min(self.height, y + h)
        for row in range(y1, y2):
            off = row * self.stride + x1 * 4
            for _ in range(x1, x2):
                self._mm[off:off + 4] = argb
                off += 4

    def draw_text(self, x, y, text, r=0, g=255, b=136, font_size=3):
        CHARS = {
            'A': [0b01110, 0b10001, 0b11111, 0b10001, 0b10001],
            'B': [0b11110, 0b10001, 0b11110, 0b10001, 0b11110],
            'C': [0b01110, 0b10001, 0b10000, 0b10001, 0b01110],
            'D': [0b11100, 0b10010, 0b10001, 0b10010, 0b11100],
            'E': [0b11111, 0b10000, 0b11110, 0b10000, 0b11111],
            'F': [0b11111, 0b10000, 0b11110, 0b10000, 0b10000],
            'G': [0b01110, 0b10001, 0b10011, 0b10001, 0b01110],
            'H': [0b10001, 0b10001, 0b11111, 0b10001, 0b10001],
            'I': [0b01110, 0b00100, 0b00100, 0b00100, 0b01110],
            'J': [0b00001, 0b00001, 0b00001, 0b10001, 0b01110],
            'K': [0b10001, 0b10010, 0b11100, 0b10010, 0b10001],
            'L': [0b10000, 0b10000, 0b10000, 0b10000, 0b11111],
            'M': [0b10001, 0b11011, 0b10101, 0b10001, 0b10001],
            'N': [0b10001, 0b11001, 0b10101, 0b10011, 0b10001],
            'O': [0b01110, 0b10001, 0b10001, 0b10001, 0b01110],
            'P': [0b11110, 0b10001, 0b11110, 0b10000, 0b10000],
            'Q': [0b01110, 0b10001, 0b10101, 0b01110, 0b00001],
            'R': [0b11110, 0b10001, 0b11110, 0b10010, 0b10001],
            'S': [0b01110, 0b10000, 0b01110, 0b00001, 0b11110],
            'T': [0b11111, 0b00100, 0b00100, 0b00100, 0b00100],
            'U': [0b10001, 0b10001, 0b10001, 0b10001, 0b01110],
            'V': [0b10001, 0b10001, 0b10001, 0b01010, 0b00100],
            'W': [0b10001, 0b10001, 0b10101, 0b11011, 0b10001],
            'X': [0b10001, 0b01010, 0b00100, 0b01010, 0b10001],
            'Y': [0b10001, 0b01010, 0b00100, 0b00100, 0b00100],
            'Z': [0b11111, 0b00010, 0b00100, 0b01000, 0b11111],
            '0': [0b01110, 0b10011, 0b10101, 0b11001, 0b01110],
            '1': [0b00100, 0b01100, 0b00100, 0b00100, 0b01110],
            '2': [0b01110, 0b10001, 0b00110, 0b01000, 0b11111],
            '3': [0b01110, 0b00001, 0b00110, 0b00001, 0b01110],
            '4': [0b00010, 0b00110, 0b01010, 0b11111, 0b00010],
            '5': [0b11111, 0b10000, 0b11110, 0b00001, 0b11110],
            '6': [0b01110, 0b10000, 0b11110, 0b10001, 0b01110],
            '7': [0b11111, 0b00001, 0b00010, 0b00100, 0b00100],
            '8': [0b01110, 0b10001, 0b01110, 0b10001, 0b01110],
            '9': [0b01110, 0b10001, 0b01111, 0b00001, 0b01110],
            ' ': [0b00000] * 5,
            '.': [0b00000, 0b00000, 0b00000, 0b00000, 0b00100],
            ',': [0b00000, 0b00000, 0b00000, 0b00100, 0b01000],
            ':': [0b00000, 0b00100, 0b00000, 0b00100, 0b00000],
            '!': [0b00100, 0b00100, 0b00100, 0b00000, 0b00100],
            '?': [0b01110, 0b10001, 0b00110, 0b00000, 0b00100],
            '-': [0b00000, 0b00000, 0b11111, 0b00000, 0b00000],
            '+': [0b00000, 0b00100, 0b01110, 0b00100, 0b00000],
            '/': [0b00001, 0b00010, 0b00100, 0b01000, 0b10000],
            '(': [0b00010, 0b00100, 0b00100, 0b00100, 0b00010],
            ')': [0b01000, 0b00100, 0b00100, 0b00100, 0b01000],
            "'": [0b00100, 0b00100, 0b00000, 0b00000, 0b00000],
            '"': [0b01010, 0b01010, 0b00000, 0b00000, 0b00000],
            '_': [0b00000, 0b00000, 0b00000, 0b00000, 0b11111],
            '\n': [],
        }
        cx = x
        for ch in text.upper():
            if ch == '\n':
                cx = x
                y += 7 * font_size
                continue
            bitmap = CHARS.get(ch, CHARS['?'])
            for row_idx, bits in enumerate(bitmap):
                for col_idx in range(5):
                    if bits & (1 << (4 - col_idx)):
                        self.fill_rect(
                            cx + col_idx * font_size,
                            y + row_idx * font_size,
                            font_size, font_size, r, g, b)
            cx += 6 * font_size
        return cx - x

    def commit(self):
        self._mm.flush()

    def destroy(self):
        self._mm.close()
        try:
            os.unlink(self._fd_path)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Overlay
# ---------------------------------------------------------------------------
class WaylandOverlay:
    def __init__(self):
        self.wl = WaylandClient()
        self.width = 1920
        self.height = 1080
        self.shm_id = -1
        self.comp_id = -1
        self.layer_shell_id = -1
        self.surface_id = -1
        self.layer_surface_id = -1
        self.buffer = None
        self._items = []
        self._status = ""
        self._font_path = self._find_font()

    def _find_font(self) -> str:
        for p in [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
            "/usr/share/fonts/TTF/DejaVuSans.ttf",
        ]:
            if os.path.exists(p):
                return p
        return ""

    def init(self):
        self.wl.connect()

        # 1. Discover globals via raw protocol
        self._discover_globals()

        # 2. Create surface
        self.surface_id = self.wl.create_surface(self.comp_id)
        print(f"[wl] surface {self.surface_id}", flush=True)

        # 3. Create layer surface (size 0,0 = output size)
        self.layer_surface_id = self.wl.layer_shell_get_layer_surface(
            self.layer_shell_id, self.surface_id, 0, 3, "transleter")
        print(f"[wl] layer_surface {self.layer_surface_id}", flush=True)

        # 4. Set layer surface properties
        self.wl.layer_surface_set_anchor(self.layer_surface_id, 15)
        self.wl.layer_surface_set_exclusive_zone(self.layer_surface_id, -1)
        self.wl.layer_surface_set_keyboard_interactivity(self.layer_surface_id, 0)

        # 5. Set empty input region for click-through
        region_id = self.wl.create_region(self.comp_id)
        self.wl.surface_set_input_region(self.surface_id, region_id)

        # 6. Commit → compositor sends configure
        self.wl.surface_commit(self.surface_id)

        # 7. Wait for configure event with actual screen size
        configure = self._wait_configure()
        if configure:
            serial, w, h = configure
            self.wl.layer_surface_ack_configure(self.layer_surface_id, serial)
            if w > 0 and h > 0:
                self.width, self.height = w, h
            print(f"[wl] configure: {self.width}x{self.height}", flush=True)
        else:
            print("[wl] no configure, using default", flush=True)

        # 8. Create SHM buffer
        self.buffer = ShmBuffer(self.wl, self.shm_id, self.width, self.height)

        # 9. Draw initial empty frame
        self.hide()

    def _discover_globals(self):
        registry = self.wl.get_registry()
        print(f"[wl] registry {registry}", flush=True)

        found = {}
        deadline = time.time() + 3
        while time.time() < deadline:
            msg = self.wl.read_events(timeout=min(1, deadline - time.time()))
            for obj_id, opcode, payload in msg:
                if obj_id == 1:
                    # wl_display events
                    if opcode == 0:  # error
                        target, code = struct.unpack_from('=II', payload, 0)
                        msg_off = 8
                        msg_len = struct.unpack_from('=I', payload, msg_off)[0]
                        err_msg = payload[msg_off + 4:msg_off + msg_len - 1].decode('utf-8', errors='replace')
                        print(f"[wl] ERROR obj={target} code={code}: {err_msg}", flush=True)
                    continue

                if obj_id == registry and opcode == 0:
                    # wl_registry.global
                    name = struct.unpack_from('=I', payload, 0)[0]
                    iface_len = struct.unpack_from('=I', payload, 4)[0]
                    iface = payload[8:8 + iface_len - 1].decode('utf-8')
                    ver = struct.unpack_from('=I', payload, 8 + align4(iface_len))[0]
                    print(f"[wl] global {name}: {iface} v{ver}", flush=True)
                    found[name] = (iface, ver)

        # Bind globals we need
        for name, (iface, ver) in found.items():
            if iface == 'wl_shm':
                self.shm_id = self.wl.registry_bind(registry, name, iface, min(ver, 1))
                print(f"[wl] bound wl_shm -> {self.shm_id}", flush=True)
            elif iface == 'wl_compositor':
                self.comp_id = self.wl.registry_bind(registry, name, iface, min(ver, 4))
                print(f"[wl] bound wl_compositor -> {self.comp_id}", flush=True)
            elif iface == 'zwlr_layer_shell_v1':
                self.layer_shell_id = self.wl.registry_bind(registry, name, iface, min(ver, 4))
                print(f"[wl] bound layer_shell -> {self.layer_shell_id}", flush=True)

        if self.shm_id < 0 or self.comp_id < 0 or self.layer_shell_id < 0:
            raise RuntimeError(f"Missing globals: shm={self.shm_id} comp={self.comp_id} "
                               f"layer_shell={self.layer_shell_id}")

    def _wait_configure(self):
        deadline = time.time() + 3
        while time.time() < deadline:
            for obj_id, opcode, payload in self.wl.read_events(timeout=min(0.5, deadline - time.time())):
                if obj_id == self.layer_surface_id and opcode == 0:
                    return struct.unpack_from('=III', payload, 0)
        return None

    def push_items(self, items):
        self._items = items
        self._render()

    def set_status(self, text: str):
        self._status = text
        self._render()

    def _load_font(self, size: int):
        if self._font_path:
            try:
                return ImageFont.truetype(self._font_path, max(8, size))
            except Exception:
                pass
        return ImageFont.load_default()

    def _render(self):
        b = self.buffer
        img = Image.new('RGBA', (self.width, self.height), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)

        for item in self._items:
            bbox, text, font_size = item
            x1, y1, x2, y2 = bbox
            w, h = x2 - x1, y2 - y1
            if w < 4 or h < 4 or not text:
                continue

            font = self._load_font(int(font_size) if font_size else max(8, h))
            bbox_font = font.getbbox(text)
            top = bbox_font[1]

            tx = x1
            ty = y1 - top + 2

            draw.rectangle([x1, y1, x2, y2], fill=(0, 0, 0, 200))
            draw.text((tx, ty), text, font=font, fill=(0, 255, 136, 255))

        if self._status:
            sf = self._load_font(14)
            sb = draw.textbbox((0, 0), self._status, font=sf)
            sw = sb[2] - sb[0]
            sh = sb[3] - sb[1]
            sx = self.width - sw - 18
            sy = 10
            draw.rounded_rectangle(
                [sx - 6, sy - 4, sx + sw + 6, sy + sh + 6],
                radius=4,
                fill=(0, 0, 0, 160),
            )
            draw.text((sx, sy), self._status, font=sf, fill=(0, 255, 136, 255))

        raw = img.tobytes('raw', 'BGRA')
        b._mm[:] = raw

        b.commit()
        self.wl.surface_damage_buffer(self.surface_id, 0, 0, self.width, self.height)
        self.wl.surface_attach(self.surface_id, self.buffer.buffer_id, 0, 0)
        self.wl.surface_commit(self.surface_id)
        self.wl.sync_roundtrip()

    def hide(self):
        self._items = []
        self._status = ""
        b = self.buffer
        b._mm[:] = b'\x00' * (b.stride * b.height)
        b.commit()
        self.wl.surface_damage_buffer(self.surface_id, 0, 0, self.width, self.height)
        self.wl.surface_attach(self.surface_id, self.buffer.buffer_id, 0, 0)
        self.wl.surface_commit(self.surface_id)
        self.wl.sync_roundtrip()

    def cleanup(self):
        if self.buffer:
            self.buffer.destroy()
        self.wl.disconnect()


# ---------------------------------------------------------------------------
# Socket server + main
# ---------------------------------------------------------------------------
def main():
    sock_path = sys.argv[1] if len(sys.argv) > 1 else tempfile.mktemp(suffix=".sock")

    overlay = WaylandOverlay()
    overlay.init()

    print(f"[wl] overlay ready: {overlay.width}x{overlay.height}", flush=True)
    print(f"[wl] sock={sock_path}", flush=True)

    if os.path.exists(sock_path):
        os.unlink(sock_path)
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind(sock_path)
    srv.listen(1)
    srv.setblocking(False)

    try:
        while True:
            ready = select.select([srv], [], [], 0.5)
            if not ready[0]:
                # Drain Wayland events during idle
                for _ in overlay.wl.read_events(timeout=0.01):
                    pass
                continue
            try:
                conn, _ = srv.accept()
            except Exception:
                continue
            conn.setblocking(True)
            conn.settimeout(2)
            data = b""
            while True:
                try:
                    chunk = conn.recv(65536)
                except socket.timeout:
                    break
                if not chunk:
                    break
                data += chunk
            conn.close()
            if not data:
                continue
            try:
                msg = json.loads(data.decode())
            except Exception:
                continue

            cmd = msg.get("cmd")
            if cmd == "show":
                items = [(it.get("bbox", [0, 0, 0, 0]), it.get("text", ""), it.get("font_size", 0))
                         for it in msg.get("items", [])]
                overlay.push_items(items)
            elif cmd == "hide":
                overlay.hide()
            elif cmd == "quit":
                break
            elif cmd == "status":
                overlay.set_status(msg.get("text", ""))
    except KeyboardInterrupt:
        pass
    finally:
        overlay.cleanup()
        srv.close()
        try:
            os.unlink(sock_path)
        except OSError:
            pass


if __name__ == "__main__":
    main()
