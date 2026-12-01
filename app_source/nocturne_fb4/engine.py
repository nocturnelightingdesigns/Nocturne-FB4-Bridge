"""
Nocturne FB4 Bridge engine: grandMA (Art-Net / sACN) -> emulated Pangolin FB4 (39-ch) -> Capture laser feeds.

Runs in its own thread. The window (app.py) reads engine.snapshot() and calls
engine.apply_settings() / engine.apply_patch(). Nothing here touches tkinter.
"""
import json
import logging
import logging.handlers
import math
import os
import random
import socket
import struct
import sys
import threading
import time

from . import fb4_content as content
from .ilda import IldaLibrary

APP_NAME = "Nocturne FB4 Bridge"
APP_VERSION = "1.0.0"
ARTNET_PORT = 6454
SACN_PORT = 5568
CITP_GROUP, CITP_PORT = "224.0.0.180", 4809
DMX_TIMEOUT = 3.0
SETUP_HOLD = 2.0
CHANNELS = 39
PER_UNIVERSE = 512 // CHANNELS          # 13 lasers fit in one universe

log = logging.getLogger("fb4")

DEFAULT_SETTINGS = {
    "input_protocol": "both",           # artnet | sacn | both
    "adapter": "",                      # "" = all adapters, else one local IPv4
    "universe_offset": 1,               # Art-Net universe = MA universe - offset (grandMA: 1)
    "capture_mode": "auto",             # auto | manual
    "capture_host": "",
    "capture_port": 0,
    "source_name": APP_NAME,
    "max_fps": 30,
    "max_points": 700,
    "preview_fps": 8,
    "ilda_folder": "",
    "use_ilda": True,
    "ilda_fps": 30,
    "start_with_windows": False,
    "start_minimized": False,
}


# =============================================================================== storage
def app_dir():
    return os.path.dirname(os.path.abspath(sys.executable if getattr(sys, "frozen", False) else sys.argv[0]))


def data_dir():
    """%APPDATA%\\Nocturne FB4 Bridge (or next to the exe if a file named 'portable' is there)."""
    here = app_dir()
    if os.path.exists(os.path.join(here, "portable")):
        d = here
    elif os.name == "nt":
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), APP_NAME)
    else:
        d = os.path.join(os.path.expanduser("~"), ".nocturne_fb4_bridge")
    os.makedirs(os.path.join(d, "logs"), exist_ok=True)
    return d


def _path(name):
    return os.path.join(data_dir(), name)


def _load_json(name, default):
    try:
        with open(_path(name), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(name, obj):
    tmp = _path(name) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2)
    os.replace(tmp, _path(name))


def load_settings():
    s = dict(DEFAULT_SETTINGS)
    s.update(_load_json("settings.json", {}))
    return s


def save_settings(s):
    _save_json("settings.json", s)


def make_patch(count, start_universe=1, start_address=1, prefix="FB4 Laser", per_universe=PER_UNIVERSE,
               first_number=1):
    """count lasers, 39 ch each, never crossing a universe boundary, at most per_universe per universe."""
    lasers, u, a, in_this = [], int(start_universe), int(start_address), 0
    per_universe = max(1, min(PER_UNIVERSE, int(per_universe)))
    for i in range(int(count)):
        if a + CHANNELS - 1 > 512 or in_this >= per_universe:
            u, a, in_this = u + 1, 1, 0
        lasers.append({"name": "%s %d" % (prefix, first_number + i), "universe": u, "address": a})
        a += CHANNELS
        in_this += 1
    return lasers


def _migrate_old_config():
    """First run: pick up laser_config.json from the script-era bridge, if there is one."""
    candidates = [os.path.join(app_dir(), "laser_config.json")]
    home = os.path.expanduser("~")
    candidates.append(os.path.join(home, "Desktop", "FB4_Beam_Content_Pack_1.0", "Nocturne FB4 Bridge",
                                   "laser_config.json"))
    for c in candidates:
        try:
            with open(c, encoding="utf-8") as f:
                old = json.load(f)
        except (OSError, ValueError):
            continue
        lasers = []
        for i, L in enumerate(old.get("lasers", [])):
            u_s, _, a_s = str(L.get("ma_patch", "1.001")).partition(".")
            art = L.get("artnet_universe")
            lasers.append({"name": L.get("name", "FB4 Laser %d" % (i + 1)),
                           "universe": (int(art) + 1) if art is not None else int(u_s or 1),
                           "address": int(a_s or 1)})
        if lasers:
            state = {}
            try:
                with open(os.path.join(os.path.dirname(c), "laser_setup_state.json"), encoding="utf-8") as f:
                    state = json.load(f)
            except (OSError, ValueError):
                pass
            return lasers, state, c
    return None, None, None


def load_patch():
    p = _load_json("patch.json", None)
    if p and p.get("lasers"):
        return p["lasers"]
    lasers, state, src = _migrate_old_config()
    if lasers:
        _save_json("patch.json", {"lasers": lasers})
        if state:
            _save_json("setup_state.json", state)
        log.info("Imported %d lasers from %s", len(lasers), src)
        return lasers
    lasers = make_patch(10)
    _save_json("patch.json", {"lasers": lasers})
    return lasers


def save_patch(lasers):
    _save_json("patch.json", {"lasers": lasers})


def setup_logging(gui_handler=None):
    log.setLevel(logging.INFO)
    for h in list(log.handlers):
        log.removeHandler(h)
    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S")
    fh = logging.handlers.RotatingFileHandler(os.path.join(data_dir(), "logs", "bridge_log.txt"),
                                              maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(fh)
    if gui_handler:
        gui_handler.setFormatter(fmt)
        log.addHandler(gui_handler)
    if sys.stdout and not getattr(sys, "frozen", False):
        sh = logging.StreamHandler(sys.stdout)
        sh.setFormatter(fmt)
        log.addHandler(sh)


# =============================================================================== network
def local_ipv4():
    ips = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    ips.discard("0.0.0.0")
    return sorted(ips)


class DmxInput:
    """Art-Net (6454) and/or sACN (5568). Internal universe numbers are Art-Net style (0-based);
    sACN universe N is stored as N-1, so MA universe 1 lands on 0 either way."""

    def __init__(self, protocol="both", adapter="", sacn_universes=range(1, 9)):
        self.lock = threading.Lock()
        self.data, self.stamp, self.sources = {}, {}, {}
        self.packets = 0
        self.other = {}
        self.binds = []
        self.socks = []
        self.alive = True
        ips = [adapter] if adapter else local_ipv4()
        loop_ips = sorted(set(ips) | ({"127.0.0.1"} if not adapter else set()))
        if protocol in ("artnet", "both"):
            # wildcard (broadcasts) + each local address (unicast wins over another app's wildcard socket)
            for ip in ([""] if not adapter else []) + loop_ips:
                s = self._udp(ip, ARTNET_PORT)
                if s:
                    threading.Thread(target=self._run_artnet, args=(s,), daemon=True).start()
        if protocol in ("sacn", "both"):
            s = self._udp("", SACN_PORT)
            if s:
                joined = 0
                for u in sacn_universes:
                    grp = socket.inet_aton("239.255.%d.%d" % ((u >> 8) & 0xFF, u & 0xFF))
                    for ip in loop_ips:
                        try:
                            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, grp + socket.inet_aton(ip))
                            joined += 1
                        except OSError:
                            pass
                threading.Thread(target=self._run_sacn, args=(s,), daemon=True).start()
                self.binds.append("sACN %d universes" % len(list(sacn_universes)))
        log.info("DMX input: %s", ", ".join(self.binds) or "NOTHING (check settings)")

    def close(self):
        self.alive = False
        for s in self.socks:
            try:
                s.close()
            except OSError:
                pass

    def _udp(self, ip, port):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            s.bind((ip, port))
            s.settimeout(0.5)
            self.socks.append(s)
            if port == ARTNET_PORT:
                self.binds.append("Art-Net %s" % (ip or "all"))
            return s
        except OSError as e:
            log.warning("Could not listen on %s:%d (%s)", ip or "all", port, e)
            return None

    def _store(self, uni, dmx, src):
        with self.lock:
            buf = self.data.get(uni)
            if buf is None:
                buf = self.data[uni] = bytearray(512)
                log.info("Hearing universe %d (MA universe %d) via %s", uni, uni + 1, src)
            buf[:len(dmx)] = dmx
            self.stamp[uni] = time.time()
            self.sources.setdefault(uni, set()).add(src)
            self.packets += 1

    def _run_artnet(self, sock):
        while self.alive:
            try:
                pkt, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                if not self.alive:
                    return
                time.sleep(0.2)
                continue
            if len(pkt) < 10 or pkt[:8] != b"Art-Net\x00":
                continue
            op = struct.unpack_from("<H", pkt, 8)[0]
            if op != 0x5000 or len(pkt) < 18:
                with self.lock:
                    self.other[op] = self.other.get(op, 0) + 1
                continue
            uni = pkt[14] | (pkt[15] << 8)
            length = struct.unpack_from(">H", pkt, 16)[0]
            self._store(uni, pkt[18:18 + min(length, 512)], "Art-Net " + addr[0])

    def _run_sacn(self, sock):
        while self.alive:
            try:
                pkt, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                if not self.alive:
                    return
                time.sleep(0.2)
                continue
            if len(pkt) < 126 or pkt[4:16] != b"ASC-E1.17\x00\x00\x00":
                continue
            if struct.unpack_from(">I", pkt, 18)[0] != 4 or struct.unpack_from(">I", pkt, 40)[0] != 2:
                continue
            if pkt[112] & 0x40 or pkt[125] != 0:
                continue
            u = struct.unpack_from(">H", pkt, 113)[0]
            count = struct.unpack_from(">H", pkt, 123)[0] - 1
            if u >= 1:
                self._store(u - 1, pkt[126:126 + max(0, min(count, 512))], "sACN " + addr[0])

    def block(self, uni, address, count=CHANNELS):
        with self.lock:
            buf = self.data.get(uni)
            age = time.time() - self.stamp[uni] if uni in self.stamp else None
            if buf is None:
                return None, age
            start = address - 1
            return bytes(buf[start:start + count]).ljust(count, b"\x00"), age

    def universe(self, uni):
        with self.lock:
            buf = self.data.get(uni)
            age = time.time() - self.stamp[uni] if uni in self.stamp else None
            return (bytes(buf) if buf is not None else None), age

    def heard(self):
        with self.lock:
            now = time.time()
            return {u: (round(now - t, 1), sorted(self.sources.get(u, ()))) for u, t in self.stamp.items()}


# =============================================================================== content
class Content:
    """Built-in drawings plus optional ILDA library. Results are cached and shared by all lasers."""

    def __init__(self, settings):
        self.max_points = int(settings.get("max_points", 700))
        self.use_ilda = bool(settings.get("use_ilda", True))
        self.ilda_fps = float(settings.get("ilda_fps", 30) or 30)
        self.ilda = IldaLibrary(settings.get("ilda_folder", ""), self.max_points)
        self._shapes = {}

    def _ilda_frames(self, page, cue):
        if self.use_ilda and self.ilda.has(page, cue):
            return self.ilda.frames(page, cue)
        return None

    def key(self, page, cue, beat, test=None):
        if test is not None:
            return ("t", test)
        fr = self._ilda_frames(page, cue)
        if fr:
            idx = int(beat * 0.6 * self.ilda_fps) % len(fr) if len(fr) > 1 else 0
            return ("i", page, cue, idx)
        if 1 <= page <= 4:
            return ("b", page, cue)
        return ("b", page, cue, int(beat * 30) % 120)      # 30 steps per beat, 4-beat loop

    def points(self, key):
        pts = self._shapes.get(key)
        if pts is not None:
            return pts
        kind = key[0]
        if kind == "t":
            strokes = content.test_frame_strokes(key[1])
            pts = content.render_points(strokes, self.max_points) if strokes else []
        elif kind == "i":
            fr = self._ilda_frames(key[1], key[2]) or [[]]
            pts = fr[key[3] % len(fr)]
        else:
            beat = key[3] / 30.0 if len(key) == 4 else 0.0
            strokes = content.cue_strokes(key[1], key[2], beat)
            pts = content.render_points(strokes, self.max_points) if strokes else []
        if len(self._shapes) > 5000:
            self._shapes.clear()
        self._shapes[key] = pts
        return pts

    def name(self, page, cue):
        if self.use_ilda and self.ilda.has(page, cue):
            return "ILDA " + os.path.basename(self.ilda.mapping.get((page, cue), ""))
        return content.cue_name(page, cue)


# =============================================================================== FB4 emulation
def u16(b, ch):
    """16-bit value of the channel pair starting at 1-based channel ch."""
    return (b[ch - 1] << 8) | b[ch]


def bipolar(v16):
    """0 = -100 %, 32768 = 0, 65535 = +100 %  ->  -1..1"""
    return max(-1.0, min(1.0, (v16 - 32768) / 32767.0))


class FB4:
    """One emulated FB4 running the 39-channel profile."""

    def __init__(self, index, cfg, saved, art_universe):
        self.index = index
        self.name = cfg["name"]
        self.ma_universe = int(cfg["universe"])
        self.universe = art_universe
        self.address = int(cfg["address"])
        self.mode = "no-data"
        self.ch1_240_since = None
        self.setup = dict(saved or {})
        for k, v in (("master", 255), ("size_x", 65535), ("size_y", 65535), ("pos_x", 32768),
                     ("pos_y", 32768), ("rot_z", 0)):
            self.setup.setdefault(k, v)
        self.test_frame = 0
        self.beat = 0.0
        self.spin = 0.0
        self.last_t = time.time()
        self.player = None
        self.setup_dirty = False
        self.block = None
        self.age = None
        self.last_frame = []

    def update(self, block, age, now):
        dt = max(0.0, min(0.2, now - self.last_t))
        self.last_t = now
        self.block, self.age = block, age
        if block is None or age is None or age > DMX_TIMEOUT:
            self._set_mode("no-data" if block is None else "timeout")
            self.ch1_240_since = None
            self.player = None
            return
        ch1 = block[0]
        if ch1 == 240:
            if self.ch1_240_since is None:
                self.ch1_240_since = now
            if now - self.ch1_240_since >= SETUP_HOLD or self.mode == "setup":
                self._set_mode("setup")
            else:
                self._set_mode("entering-setup")
        else:
            self.ch1_240_since = None
            self._set_mode("playback" if ch1 == 251 else "blackout")

        if self.mode == "setup":
            new = {"master": block[1], "size_x": u16(block, 4), "size_y": u16(block, 6),
                   "pos_x": u16(block, 8), "pos_y": u16(block, 10), "rot_z": u16(block, 12)}
            if any(self.setup.get(k) != v for k, v in new.items()):
                self.setup.update(new)
                self.setup_dirty = True
            self.test_frame = block[2]
            self.player = None
        elif self.mode == "playback":
            b = block
            self.player = {
                "page": b[13], "cue": b[14], "speed": b[15], "dimmer": b[16],
                "zoom": u16(b, 18), "size_x": u16(b, 20), "size_y": u16(b, 22),
                "angle": u16(b, 24), "rotation": u16(b, 26), "pos_x": u16(b, 28), "pos_y": u16(b, 30),
                "scanrate": b[31], "r": b[32], "g": b[33], "b": b[34], "alpha": b[35],
                "vis_start": b[36], "vis_end": b[37], "strobe": b[38],
            }
            p = self.player
            self.beat += dt * p["speed"] / 60.0          # speed value = BPM (100 = original)
            rv = p["rotation"]
            if rv == 0 or rv == 32768:
                rate = 0.0                              # 0 = original, 32768 = hold angle
                if rv == 0:
                    self.spin = 0.0
            elif rv < 32768:
                rate = -(32768 - rv) / 32767.0
            else:
                rate = (rv - 32768) / 32767.0
            self.spin += rate * 2 * math.pi * dt         # +-60 RPM at 100 %
        else:
            self.player = None

    def _set_mode(self, m):
        if m != self.mode:
            log.info("[%s] mode: %s -> %s", self.name, self.mode, m)
            self.mode = m

    def frame_key(self, lib, now):
        s = self.setup
        sk = (s["master"], s["size_x"], s["size_y"], s["pos_x"], s["pos_y"], s["rot_z"])
        if self.mode == "setup":
            return ("s", lib.key(0, 0, 0, test=self.test_frame), sk)
        if self.mode != "playback" or not self.player:
            return None
        p = self.player
        strobe_on = True
        if p["strobe"]:
            hz = 1.0 + (p["strobe"] - 1) * 19.0 / 254.0
            strobe_on = (now * hz) % 1.0 < 0.5
        return ("p", tuple(p.values()), round(self.spin, 3), lib.key(p["page"], p["cue"], self.beat), strobe_on, sk)

    def frame(self, lib, now):
        master = self.setup["master"] / 255.0
        if self.mode == "setup":
            pts = lib.points(lib.key(0, 0, 0, test=self.test_frame))
            return self._transform(pts, 1.0, 1.0, 0.0, 0.0, 0.0, 0, None, master)
        if self.mode != "playback" or not self.player:
            return []
        p = self.player
        pts = lib.points(lib.key(p["page"], p["cue"], self.beat))
        if not pts:
            return []
        zoom = bipolar(p["zoom"])
        level = p["dimmer"] / 255.0
        if p["strobe"]:
            hz = 1.0 + (p["strobe"] - 1) * 19.0 / 254.0
            if (now * hz) % 1.0 >= 0.5:
                level = 0.0
        a = p["alpha"] / 255.0
        tint = (p["r"] / 255.0, p["g"] / 255.0, p["b"] / 255.0, a) if a else None
        n = len(pts)
        # Visible points: ch37 = first visible point, ch38 = last (0..255 across the frame).
        # MA "All Visible" = 0 / 255; an end of 0 also means all visible.
        first = int(n * p["vis_start"] / 255.0)
        last = n if p["vis_end"] in (0, 255) else int(math.ceil(n * p["vis_end"] / 255.0))
        return self._transform(pts, bipolar(p["size_x"]) * zoom, bipolar(p["size_y"]) * zoom,
                               p["angle"] / 65535.0 * 2 * math.pi + self.spin,
                               bipolar(p["pos_x"]), bipolar(p["pos_y"]),
                               (first, last) if (first > 0 or last < n) else 0, tint, level * master)

    def _transform(self, pts, sx, sy, ang, px, py, vis, tint, k):
        """Player transform then setup transform, fused into one pass, plus colour and clipping."""
        s = self.setup
        ca, sa = math.cos(ang), math.sin(ang)
        gx, gy = bipolar(s["size_x"]), bipolar(s["size_y"])
        a2 = s["rot_z"] / 65535.0 * 2 * math.pi
        cb, sb = math.cos(a2), math.sin(a2)
        ox, oy = bipolar(s["pos_x"]), bipolar(s["pos_y"])
        A, B, C, D, E, F = sx * ca, -sy * sa, px, sx * sa, sy * ca, py
        P, Q, R, S = gx * cb, -gy * sb, gx * sb, gy * cb
        a11, a12, a13 = P * A + Q * D, P * B + Q * E, P * C + Q * F + ox
        a21, a22, a23 = R * A + S * D, R * B + S * E, R * C + S * F + oy
        out = []
        app = out.append
        first, last = vis if vis else (0, len(pts))
        if tint:
            tr, tg, tb, ta = tint
            ia = 1.0 - ta
        for i, (x, y, r, g, b) in enumerate(pts):
            X = a11 * x + a12 * y + a13
            Y = a21 * x + a22 * y + a23
            if (r or g or b) and first <= i < last and -1.0 <= X <= 1.0 and -1.0 <= Y <= 1.0 and k:
                if tint:
                    r, g, b = r * ia + tr * ta, g * ia + tg * ta, b * ia + tb * ta
                app((X, Y, r * k, g * k, b * k))
            else:
                app((X if -1.0 <= X <= 1.0 else (1.0 if X > 1 else -1.0),
                     Y if -1.0 <= Y <= 1.0 else (1.0 if Y > 1 else -1.0), 0.0, 0.0, 0.0))
        return out

    def summary(self, lib):
        """Short dict for the window."""
        d = {"mode": self.mode, "page": None, "cue": None, "dimmer": None, "cue_name": "", "test": None}
        if self.mode == "setup" or self.mode == "entering-setup":
            d["test"] = self.test_frame
        if self.player:
            p = self.player
            d.update(page=p["page"], cue=p["cue"], dimmer=p["dimmer"], cue_name=lib.name(p["page"], p["cue"]))
        return d

    def describe(self, lib):
        if self.mode == "setup":
            s = self.setup
            return ("SETUP  test frame %d  master %d%%  size %+.0f%%/%+.0f%%  pos %+.0f%%/%+.0f%%  rot %.0f deg"
                    % (self.test_frame, round(s["master"] / 2.55), bipolar(s["size_x"]) * 100,
                       bipolar(s["size_y"]) * 100, bipolar(s["pos_x"]) * 100, bipolar(s["pos_y"]) * 100,
                       s["rot_z"] / 65535 * 360))
        if self.mode == "playback" and self.player:
            p = self.player
            return ("PLAY  page %d cue %d (%s)  dimmer %d%%  speed %d  zoom %+.0f%%  size %+.0f%%/%+.0f%%  "
                    "pos %+.0f%%/%+.0f%%  RGBA %d/%d/%d/%d  strobe %d"
                    % (p["page"], p["cue"], lib.name(p["page"], p["cue"]), round(p["dimmer"] / 2.55),
                       p["speed"], bipolar(p["zoom"]) * 100, bipolar(p["size_x"]) * 100, bipolar(p["size_y"]) * 100,
                       bipolar(p["pos_x"]) * 100, bipolar(p["pos_y"]) * 100, p["r"], p["g"], p["b"], p["alpha"],
                       p["strobe"]))
        return self.mode.upper()


def decode_channels(block):
    """All 39 channels as labelled values for the detail panel."""
    if not block:
        return []
    b = block
    rows = [("1 Fixture mode", b[0], {240: "setup", 251: "playback"}.get(b[0], "blackout" if b[0] < 240 else "?")),
            ("2 Setup master", b[1], "%d%%" % round(b[1] / 2.55)),
            ("3 Setup test frame", b[2], str(b[2])),
            ("4-5 Setup size X", u16(b, 4), "%+.0f%%" % (bipolar(u16(b, 4)) * 100)),
            ("6-7 Setup size Y", u16(b, 6), "%+.0f%%" % (bipolar(u16(b, 6)) * 100)),
            ("8-9 Setup pos X", u16(b, 8), "%+.0f%%" % (bipolar(u16(b, 8)) * 100)),
            ("10-11 Setup pos Y", u16(b, 10), "%+.0f%%" % (bipolar(u16(b, 10)) * 100)),
            ("12-13 Setup rot Z", u16(b, 12), "%.0f deg" % (u16(b, 12) / 65535 * 360)),
            ("14 Page", b[13], str(b[13])), ("15 Cue", b[14], str(b[14])),
            ("16 Speed (BPM)", b[15], str(b[15])), ("17 Dimmer", b[16], "%d%%" % round(b[16] / 2.55)),
            ("18-19 Zoom", u16(b, 18), "%+.0f%%" % (bipolar(u16(b, 18)) * 100)),
            ("20-21 Size X", u16(b, 20), "%+.0f%%" % (bipolar(u16(b, 20)) * 100)),
            ("22-23 Size Y", u16(b, 22), "%+.0f%%" % (bipolar(u16(b, 22)) * 100)),
            ("24-25 Angle Z", u16(b, 24), "%.0f deg" % (u16(b, 24) / 65535 * 360)),
            ("26-27 Rotation Z", u16(b, 26), "%+.0f%%" % (bipolar(u16(b, 26)) * 100 if u16(b, 26) else 0)),
            ("28-29 Pos X", u16(b, 28), "%+.0f%%" % (bipolar(u16(b, 28)) * 100)),
            ("30-31 Pos Y", u16(b, 30), "%+.0f%%" % (bipolar(u16(b, 30)) * 100)),
            ("32 Scan rate", b[31], str(b[31])),
            ("33-35 RGB", "%d/%d/%d" % (b[32], b[33], b[34]), ""), ("36 Alpha", b[35], "%d%%" % round(b[35] / 2.55)),
            ("37 Visible start", b[36], str(b[36])), ("38 Visible end", b[37], str(b[37])),
            ("39 Strobe", b[38], "off" if not b[38] else "%.1f Hz" % (1 + (b[38] - 1) * 19 / 254))]
    return rows


# =============================================================================== CITP / CAEX output
HDR = struct.Struct("<4sBBHIHH4s")
CAEX_GET_LIST, CAEX_LIST, CAEX_CONTROL, CAEX_FRAME = 0x00030100, 0x00030101, 0x00030102, 0x00030200


def citp(ctype, body, req=0):
    return HDR.pack(b"CITP", 1, 0, req, HDR.size + len(body), 1, 0, ctype) + body


def caex(code, body=b""):
    return citp(b"CAEX", struct.pack("<I", code) + body)


def pack_point(x, y, r, g, b):
    xi = max(0, min(4095, int(round((x + 1.0) * 2047.5))))
    yi = max(0, min(4095, int(round((y + 1.0) * 2047.5))))
    col = (max(0, min(31, int(round(r * 31)))) | (max(0, min(63, int(round(g * 63)))) << 5)
           | (max(0, min(31, int(round(b * 31)))) << 11))
    return struct.pack("<BBBH", xi & 0xFF, yi & 0xFF, ((xi >> 8) & 0x0F) | (((yi >> 8) & 0x0F) << 4), col)


def find_capture(stop_event, adapter=""):
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", CITP_PORT))
    for ip in ([adapter] if adapter else local_ipv4() + ["127.0.0.1"]):
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(CITP_GROUP) + socket.inet_aton(ip))
        except OSError:
            pass
    s.settimeout(0.5)
    log.info("Looking for Capture...")
    t0, warned = time.time(), False
    try:
        while not stop_event.is_set():
            if not warned and time.time() - t0 > 10:
                warned = True
                log.warning("No Capture found yet. Is Capture open with a project loaded?")
            try:
                data, addr = s.recvfrom(65535)
            except socket.timeout:
                continue
            if len(data) < 26 or data[:4] != b"CITP" or data[16:20] != b"PINF" or data[20:24] != b"PLoc":
                continue
            port = struct.unpack_from("<H", data, 24)[0]
            fields = data[26:].split(b"\x00")
            kind = fields[0].decode("latin-1", "replace") if fields else ""
            name = fields[1].decode("latin-1", "replace") if len(fields) > 1 else ""
            if port and kind.lower().startswith("visual"):
                return addr[0], port, name
    finally:
        s.close()
    return None


class CaptureLink:
    def __init__(self, host, port, feed_names, source_name, adapter="", udp_target=None):
        self.names = feed_names
        self.source_name = source_name
        self.key = random.getrandbits(32) or 1
        self.rates = {}
        self.alive = True
        self.host, self.port = host, port
        self.tcp = socket.create_connection((host, port), timeout=5)
        self.tcp.settimeout(None)
        local = adapter or self.tcp.getsockname()[0]
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        try:
            self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
        except OSError:
            pass
        self.target = udp_target or (CITP_GROUP, CITP_PORT)
        self.seq = [0] * len(feed_names)
        self.tcp.sendall(citp(b"PINF", b"PNam" + source_name.encode("latin-1", "replace") + b"\x00"))
        threading.Thread(target=self._reader, daemon=True).start()
        log.info("Connected to Capture at %s:%d", host, port)

    def send_list(self):
        body = struct.pack("<IB", self.key, min(255, len(self.names)))
        for n in self.names[:255]:
            body += n.encode("utf-16-le") + b"\x00\x00"
        self.tcp.sendall(caex(CAEX_LIST, body))

    def _reader(self):
        buf = b""
        try:
            while self.alive:
                chunk = self.tcp.recv(65536)
                if not chunk:
                    break
                buf += chunk
                while len(buf) >= HDR.size:
                    if buf[:4] != b"CITP":
                        buf = b""
                        break
                    size = HDR.unpack_from(buf)[4]
                    if size < HDR.size or len(buf) < size:
                        break
                    ctype, body, buf = HDR.unpack_from(buf)[7], buf[HDR.size:size], buf[size:]
                    if ctype != b"CAEX" or len(body) < 4:
                        continue
                    code = struct.unpack_from("<I", body)[0]
                    if code == CAEX_GET_LIST:
                        self.send_list()
                        log.info("Capture asked for laser feeds -> sent %d feeds", len(self.names))
                    elif code == CAEX_CONTROL and len(body) >= 6:
                        self.rates[body[4]] = body[5]
        except OSError:
            pass
        if self.alive:
            log.warning("Capture connection closed.")
        self.alive = False

    def send_frame(self, feed, n_points, packed):
        body = struct.pack("<IBIH", self.key, feed, self.seq[feed] & 0xFFFFFFFF, n_points) + packed
        self.seq[feed] += 1
        self.udp.sendto(caex(CAEX_FRAME, body), self.target)

    def close(self):
        self.alive = False
        for s in (self.tcp, self.udp):
            try:
                s.close()
            except OSError:
                pass


# =============================================================================== engine
def ranges(nums):
    """[1,2,3,5,7,8] -> '1-3,5,7-8'"""
    out, start, prev = [], None, None
    for n in list(nums) + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = prev = n
    return ",".join(out)


class Engine:
    def __init__(self, udp_target=None):
        self.settings = load_settings()
        self.patch = load_patch()
        self.state = _load_json("setup_state.json", {})
        self.udp_target = udp_target
        self.lock = threading.Lock()
        self.stop_event = threading.Event()
        self.thread = None
        self.paused = False
        self.lasers = []
        self.lib = None
        self.dmx = None
        self.link = None
        self.status = {"capture": "Starting", "capture_host": "", "feeds_requested": 0,
                       "fps": 0.0, "loop_ms": 0.0, "dmx_pps": 0, "sources": [], "universes": []}
        self._frame_cache = {}
        self._empty = ([], b"")

    # --------------------------------------------------------------- lifecycle
    def start(self):
        self._build()
        self.stop_event.clear()
        self.thread = threading.Thread(target=self._run, name="engine", daemon=True)
        self.thread.start()
        log.info("%s %s started. Data folder: %s", APP_NAME, APP_VERSION, data_dir())

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=3)
        if self.link:
            self.link.close()
            self.link = None
        if self.dmx:
            self.dmx.close()
            self.dmx = None
        self._save_state(force=True)

    def restart(self):
        self.stop()
        self.start()

    def _art_universe(self, ma_universe):
        return int(ma_universe) - int(self.settings.get("universe_offset", 1))

    def _build(self):
        s = self.settings
        self.lib = Content(s)
        self.lasers = [FB4(i, c, self.state.get(c["name"]), self._art_universe(c["universe"]))
                       for i, c in enumerate(self.patch)]
        sacn = sorted(set(range(1, 9)) | {L.universe + 1 for L in self.lasers if L.universe >= 0})
        self.dmx = DmxInput(s.get("input_protocol", "both"), s.get("adapter", ""), sacn)
        log.info("Patch: %d lasers on MA universes %s", len(self.lasers),
                 ranges(sorted({L.ma_universe for L in self.lasers})) or "-")

    def apply_settings(self, new):
        self.settings.update(new)
        save_settings(self.settings)
        log.info("Settings saved, restarting engine.")
        self.restart()

    def apply_patch(self, lasers):
        self._save_state(force=True)
        self.patch = [dict(name=L["name"], universe=int(L["universe"]), address=int(L["address"])) for L in lasers]
        save_patch(self.patch)
        log.info("Patch saved: %d lasers. Reconnecting to Capture so it sees the new feed list.", len(self.patch))
        self.restart()

    def set_ilda_folder(self, folder, use_ilda=None, fps=None):
        self.settings["ilda_folder"] = folder or ""
        if use_ilda is not None:
            self.settings["use_ilda"] = bool(use_ilda)
        if fps:
            self.settings["ilda_fps"] = float(fps)
        save_settings(self.settings)
        with self.lock:
            self.lib = Content(self.settings)
        s = self.lib.ilda.summary()
        log.info("ILDA folder: %s -> %d files, %d cues mapped, %d not mapped", folder or "(none)",
                 s["files"], s["mapped"], len(s["unmapped"]))
        return s

    def _save_state(self, force=False):
        dirty = [L for L in self.lasers if L.setup_dirty]
        if not dirty and not force:
            return
        for L in self.lasers:
            self.state[L.name] = L.setup
            L.setup_dirty = False
        try:
            _save_json("setup_state.json", self.state)
            for L in dirty:
                log.info("[%s] setup values saved: %s", L.name, L.describe(self.lib))
        except OSError as e:
            log.warning("Could not save setup values: %s", e)

    # --------------------------------------------------------------- detection
    def detect_lasers(self):
        """Find FB4 blocks (channel 1 = 240 or 251) in every universe heard right now."""
        found = []
        off = int(self.settings.get("universe_offset", 1))
        for uni in sorted(self.dmx.heard()):
            buf, age = self.dmx.universe(uni)
            if buf is None or age is None or age > DMX_TIMEOUT:
                continue
            a = 1
            while a <= 512 - CHANNELS + 1:
                if buf[a - 1] in (240, 251):
                    found.append({"universe": uni + off, "address": a})
                    a += CHANNELS
                else:
                    a += 1
        for i, f in enumerate(found):
            f["name"] = "FB4 Laser %d" % (i + 1)
        return found

    # --------------------------------------------------------------- loop
    def _connect(self):
        s = self.settings
        if s.get("capture_mode") == "manual" and s.get("capture_host"):
            target = (s["capture_host"], int(s.get("capture_port") or 0), "manual")
            if not target[1]:
                log.error("Manual Capture address needs a TCP port (see Capture's CITP settings).")
                time.sleep(2)
                return None
        else:
            self.status["capture"] = "Searching"
            target = find_capture(self.stop_event, s.get("adapter", ""))
            if not target:
                return None
        try:
            link = CaptureLink(target[0], target[1], [L.name for L in self.lasers],
                               s.get("source_name") or APP_NAME, s.get("adapter", ""), self.udp_target)
        except OSError as e:
            log.error("Could not connect to Capture at %s:%s (%s), retrying.", target[0], target[1], e)
            self.status["capture"] = "Retrying"
            self.stop_event.wait(3)
            return None
        self.status.update(capture="Connected", capture_host="%s:%d" % (target[0], target[1]))
        return link

    def _link_manager(self):
        while not self.stop_event.is_set():
            link = self.link
            if link is not None and link.alive:
                self.stop_event.wait(0.5)
                continue
            if link is not None:
                link.close()
                self.link = None
            self.status.update(capture="Searching", capture_host="", feeds_requested=0)
            new = self._connect()
            if new is not None:
                new.connected_at = time.time()
                new.list_sent = False
                self.link = new

    def _run(self):
        threading.Thread(target=self._link_manager, name="capture-link", daemon=True).start()
        last_status = last_save = 0.0
        next_tick = time.time()
        frames_sent, fps_t0, pkts0 = 0, time.time(), 0
        while not self.stop_event.is_set():
            try:
                link = self.link
                if link is not None and not link.alive:
                    link = None
                now = time.time()
                t_loop = time.perf_counter()
                if link is not None and not link.list_sent and now - link.connected_at > 3:
                    link.list_sent = True
                    try:
                        link.send_list()
                    except OSError:
                        pass
                with self.lock:
                    lib = self.lib
                for L in self.lasers:
                    blk, age = self.dmx.block(L.universe, L.address) if L.universe >= 0 else (None, None)
                    L.update(blk, age, now)
                if now - last_save > 0.5:
                    last_save = now
                    self._save_state()
                max_fps = int(self.settings.get("max_fps", 30))
                rates = link.rates if link is not None else {}
                fps = min(max_fps, max([r for r in rates.values() if r] or [max_fps])) if link else 15
                memo = self._frame_cache
                if len(memo) > 3000 or memo.get("_lib") is not lib:
                    memo.clear()
                    memo["_lib"] = lib
                for i, L in enumerate(self.lasers):
                    key = L.frame_key(lib, now)
                    got = memo.get(key) if key is not None else self._empty
                    if got is None:
                        fr = L.frame(lib, now)
                        got = memo[key] = (fr, b"".join(pack_point(*q) for q in fr))
                    if self.paused:
                        got = self._empty
                    L.last_frame = got[0]
                    if link is not None and rates.get(i):
                        try:
                            link.send_frame(i, len(got[0]), got[1])
                            frames_sent += 1
                        except OSError as e:
                            log.error("Sending to Capture failed: %s", e)
                            link.alive = False
                            break
                loop_ms = (time.perf_counter() - t_loop) * 1000
                if now - fps_t0 >= 1.0:
                    with self.dmx.lock:
                        pk = self.dmx.packets
                    heard = self.dmx.heard()
                    srcs = sorted({x for _a, ss in heard.values() for x in ss})
                    n_req = sum(1 for r in rates.values() if r)
                    self.status.update(fps=(frames_sent / n_req / (now - fps_t0)) if n_req else 0.0,
                                       loop_ms=loop_ms, dmx_pps=int((pk - pkts0) / (now - fps_t0)), sources=srcs,
                                       universes=sorted(u for u, (a, _s) in heard.items() if a <= DMX_TIMEOUT),
                                       feeds_requested=n_req)
                    frames_sent, fps_t0, pkts0 = 0, now, pk
                if now - last_status > 30:
                    last_status = now
                    self._log_status(lib)
                next_tick = max(next_tick + 1.0 / max(1, fps), time.time() - 0.5)
                self.stop_event.wait(max(0.0, next_tick - time.time()))
            except Exception:                       # keep running, but say what happened
                log.exception("Engine error (continuing)")
                self.stop_event.wait(1)

    def _log_status(self, lib):
        heard = self.dmx.heard()
        log.info("DMX heard: %s", ", ".join("universe %d (%.1fs ago, from %s)" % (u, a, "/".join(s))
                                            for u, (a, s) in sorted(heard.items())) or "NOTHING")
        groups = {}
        for L in self.lasers:
            groups.setdefault(L.describe(lib), []).append(L.index + 1)
        for line, nums in groups.items():
            log.info("  [Laser %s] %s", ranges(nums), line)

    # --------------------------------------------------------------- for the window
    def snapshot(self):
        with self.lock:
            lib = self.lib
        rates = self.link.rates if self.link else {}
        lasers = []
        for L in self.lasers:
            d = L.summary(lib)
            d.update(index=L.index, name=L.name, universe=L.ma_universe, address=L.address,
                     age=L.age, frame=L.last_frame, requested=bool(rates.get(L.index)))
            lasers.append(d)
        return {"status": dict(self.status), "lasers": lasers, "paused": self.paused}

    def laser_detail(self, index):
        if not (0 <= index < len(self.lasers)):
            return None
        L = self.lasers[index]
        with self.lock:
            lib = self.lib
        return {"name": L.name, "universe": L.ma_universe, "art_universe": L.universe, "address": L.address,
                "describe": L.describe(lib), "channels": decode_channels(L.block), "frame": L.last_frame,
                "setup": dict(L.setup), "mode": L.mode}

    def preview_points(self, page, cue, beat=0.0):
        with self.lock:
            lib = self.lib
        return lib.points(lib.key(page, cue, beat)), lib.name(page, cue)
