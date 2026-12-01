#!/usr/bin/env python3
"""
Nocturne FB4 -> Capture  (stage 2)

grandMA2 -> Art-Net -> THIS APP (acts like a Pangolin FB4, 39-channel profile) -> Capture laser feed

  * Reads the FB4 39-channel block for each laser from MA's Art-Net.
  * Copies the FB4's behaviour: channel 1 mode (240 held 2 s = setup, 251 = playback,
    anything else = blackout), setup channels 2-13 only in setup mode, player channels
    14-39 only in playback mode, setup limits applied on top of the player, 3 s DMX timeout.
  * Setup values are saved to laser_setup_state.json (like the FB4 keeps them on its card).
  * Streams each laser to Capture as a laser feed (CITP/CAEX). In Capture, give the laser
    fixture ONLY the Media feed; do not DMX-patch it.

No BEYOND. Python standard library only.

Files next to this script:
  laser_config.json         which lasers to read (created on first run; edit to add lasers)
  laser_setup_state.json    saved setup-mode values per laser
  nocturne_fb4_log.txt      log of the last run
"""
import argparse
import json
import logging
import math
import os
import random
import socket
import struct
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fb4_content as content  # noqa: E402

APP_NAME = "Nocturne FB4 Bridge"
CONFIG_PATH = os.path.join(HERE, "laser_config.json")
STATE_PATH = os.path.join(HERE, "laser_setup_state.json")
LOG_PATH = os.path.join(HERE, "nocturne_fb4_log.txt")

ARTNET_PORT = 6454
CITP_GROUP, CITP_PORT = "224.0.0.180", 4809
DMX_TIMEOUT = 3.0
SETUP_HOLD = 2.0

log = logging.getLogger("fb4")

DEFAULT_CONFIG = {
    "_help": [
        "One entry per FB4 laser. 'ma_patch' is the address of the SETUP fixture in MA (universe.address).",
        "'artnet_universe' is the Art-Net universe MA sends that MA universe on. MA2 default: MA universe minus 1.",
        "If the laser does not react, check the log: it lists every Art-Net universe the app hears.",
    ],
    "lasers": [
        {"name": "FB4 Laser 1", "ma_patch": "1.001", "artnet_universe": 0},
    ],
    "max_fps": 30,
}


# =============================================================================== config / state
def load_config():
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, indent=2)
        log.info("Created %s with one laser at MA patch 1.001 (Art-Net universe 0).", os.path.basename(CONFIG_PATH))
    with open(CONFIG_PATH, encoding="utf-8") as f:
        cfg = json.load(f)
    lasers = []
    for i, L in enumerate(cfg.get("lasers", [])):
        uni_s, _, addr_s = str(L.get("ma_patch", "1.001")).partition(".")
        addr = int(addr_s or 1)
        art = L.get("artnet_universe")
        if art is None:
            art = int(uni_s) - 1
        lasers.append({"name": L.get("name", "FB4 Laser %d" % (i + 1)), "ma_patch": L.get("ma_patch"),
                       "universe": int(art), "address": addr})
    if not lasers:
        raise SystemExit("laser_config.json has no lasers.")
    return lasers, int(cfg.get("max_fps", 30))


def load_state():
    try:
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def save_state(state):
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)
    os.replace(tmp, STATE_PATH)


# =============================================================================== Art-Net input
SACN_PORT = 5568


def local_ipv4():
    ips = {"127.0.0.1"}
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ":" not in ip:
                ips.add(ip)
    except OSError:
        pass
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        ips.add(s.getsockname()[0])
        s.close()
    except OSError:
        pass
    return sorted(ips)


class ArtNetIn:
    """DMX input: Art-Net (port 6454) and sACN / E1.31 (port 5568, multicast).

    Universe numbers inside the app follow Art-Net (0-based): MA universe 1 = 0.
    sACN universe N is stored as N-1, so either protocol lands in the same place.

    Other apps (Capture) may also listen on 6454. Windows hands a unicast packet to the
    most specific socket, so the app also binds 6454 on each local address. sACN is
    multicast, so every listener gets its own copy.
    """

    def __init__(self, sacn_universes=range(1, 9)):
        self.lock = threading.Lock()
        self.data = {}       # universe -> bytearray(512)
        self.stamp = {}      # universe -> last receive time
        self.sources = {}    # universe -> set of "proto ip"
        self.packets = 0
        self.other = {}      # non-DMX Art-Net opcodes seen -> count
        self.binds = []
        ips = local_ipv4()
        # Art-Net: wildcard (broadcasts) + each local address (unicast wins over Capture's wildcard)
        for ip in [""] + ips:
            s = self._udp(ip, ARTNET_PORT)
            if s:
                threading.Thread(target=self._run_artnet, args=(s,), daemon=True).start()
        # sACN multicast
        s = self._udp("", SACN_PORT)
        if s:
            joined = 0
            for u in sacn_universes:
                grp = socket.inet_aton("239.255.%d.%d" % ((u >> 8) & 0xFF, u & 0xFF))
                for ip in ips:
                    try:
                        s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, grp + socket.inet_aton(ip))
                        joined += 1
                    except OSError:
                        pass
            threading.Thread(target=self._run_sacn, args=(s,), daemon=True).start()
            log.info("Listening for sACN on UDP %d, universes %d-%d (%d joins).", SACN_PORT,
                     min(sacn_universes), max(sacn_universes), joined)
        log.info("Listening for Art-Net on UDP %d: %s", ARTNET_PORT, ", ".join(self.binds) or "FAILED")

    def _udp(self, ip, port):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
            s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            except OSError:
                pass
            s.bind((ip, port))
            if port == ARTNET_PORT:
                self.binds.append(ip or "all")
            return s
        except OSError as e:
            log.info("Could not listen on %s:%d (%s)", ip or "all", port, e)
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
        while True:
            try:
                pkt, addr = sock.recvfrom(1024)
            except OSError:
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
        while True:
            try:
                pkt, addr = sock.recvfrom(1024)
            except OSError:
                time.sleep(0.2)
                continue
            if len(pkt) < 126 or pkt[4:16] != b"ASC-E1.17\x00\x00\x00":
                continue
            if struct.unpack_from(">I", pkt, 18)[0] != 4 or struct.unpack_from(">I", pkt, 40)[0] != 2:
                continue
            if pkt[112] & 0x40:          # stream terminated
                continue
            if pkt[125] != 0:            # start code must be 0 (dimmer data)
                continue
            u = struct.unpack_from(">H", pkt, 113)[0]
            count = struct.unpack_from(">H", pkt, 123)[0] - 1
            if u < 1:
                continue
            self._store(u - 1, pkt[126:126 + max(0, min(count, 512))], "sACN " + addr[0])

    def block(self, uni, address, count=39):
        with self.lock:
            buf = self.data.get(uni)
            age = time.time() - self.stamp[uni] if uni in self.stamp else None
            if buf is None:
                return None, age
            start = address - 1
            return bytes(buf[start:start + count]).ljust(count, b"\x00"), age

    def heard(self):
        with self.lock:
            now = time.time()
            return {u: (round(now - t, 1), sorted(self.sources.get(u, ()))) for u, t in self.stamp.items()}


# =============================================================================== FB4 emulation
MAX_POINTS = 700          # points per frame sent to Capture (plenty for a visualiser; real FB4 ~1000)
_SHAPES = {}


def base_points(page, cue, beat, test=None):
    """Rendered cue/test-frame points, cached and shared by every laser."""
    if test is not None:
        key = ("t", test)
    elif 1 <= page <= 4:
        key = (page, cue)                            # static pages
    else:
        key = (page, cue, int(beat * 30) % 120)      # animated: 30 steps per beat, 4-beat loop
    pts = _SHAPES.get(key)
    if pts is None:
        if test is not None:
            strokes = content.test_frame_strokes(test)
        else:
            strokes = content.cue_strokes(page, cue, (key[2] / 30.0) if len(key) == 3 else beat)
        pts = content.render_points(strokes, MAX_POINTS) if strokes else []
        if len(_SHAPES) > 4000:
            _SHAPES.clear()
        _SHAPES[key] = pts
    return pts


def u16(b, ch):
    """16-bit value of channel pair starting at 1-based channel ch."""
    return (b[ch - 1] << 8) | b[ch]


def bipolar(v16):
    """0 = -100 %, 32768 = 0, 65535 = +100 %  ->  -1..1"""
    return max(-1.0, min(1.0, (v16 - 32768) / 32767.0))


class FB4:
    """One emulated FB4 running the 39-channel profile."""

    def __init__(self, cfg, saved):
        self.name = cfg["name"]
        self.universe = cfg["universe"]
        self.address = cfg["address"]
        self.mode = "blackout"
        self.ch1_240_since = None
        self.setup = dict(saved or {})
        self.setup.setdefault("master", 255)
        self.setup.setdefault("size_x", 65535)
        self.setup.setdefault("size_y", 65535)
        self.setup.setdefault("pos_x", 32768)
        self.setup.setdefault("pos_y", 32768)
        self.setup.setdefault("rot_z", 0)
        self.test_frame = 0
        self.beat = 0.0
        self.spin = 0.0
        self.last_t = time.time()
        self.player = None
        self.last_report = ""
        self.setup_dirty = False

    # --------------------------------------------------------------- DMX -> state
    def update(self, block, age, now):
        dt = max(0.0, min(0.2, now - self.last_t))
        self.last_t = now
        if block is None or age is None or age > DMX_TIMEOUT:
            self._set_mode("no-data" if block is None else "timeout")
            self.ch1_240_since = None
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
            self.spin += rate * 60.0 / 60.0 * 2 * math.pi * dt   # +-60 RPM at 100 %
        else:
            self.player = None

    def _set_mode(self, m):
        if m != self.mode:
            log.info("[%s] mode: %s -> %s", self.name, self.mode, m)
            self.mode = m

    # --------------------------------------------------------------- state -> points
    def frame_key(self, now):
        """Everything frame() depends on. Lasers with the same key get the same frame (computed once)."""
        s = self.setup
        sk = (s["master"], s["size_x"], s["size_y"], s["pos_x"], s["pos_y"], s["rot_z"])
        if self.mode == "setup":
            return ("s", self.test_frame, sk)
        if self.mode != "playback" or not self.player:
            return None
        p = self.player
        page = p["page"]
        bk = 0 if 1 <= page <= 4 else int(self.beat * 30) % 120
        strobe_on = True
        if p["strobe"]:
            hz = 1.0 + (p["strobe"] - 1) * 19.0 / 254.0
            strobe_on = (now * hz) % 1.0 < 0.5
        return ("p", tuple(p.values()), round(self.spin, 3), bk, strobe_on, sk)

    def frame(self, now):
        s = self.setup
        master = s["master"] / 255.0
        if self.mode == "setup":
            pts = base_points(0, 0, 0, test=self.test_frame)
            return self._transform(pts, 1.0, 1.0, 0.0, 0.0, 0.0, 0, None, master)
        if self.mode != "playback" or not self.player:
            return []
        p = self.player
        pts = base_points(p["page"], p["cue"], self.beat)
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
        # Visible points: ch37 = first visible point, ch38 = last visible point (0..255 across the frame).
        # MA "All Visible" = 0 / 255. An end of 0 (nothing set) also means all visible.
        first = int(n * p["vis_start"] / 255.0)
        last = n if p["vis_end"] in (0, 255) else int(math.ceil(n * p["vis_end"] / 255.0))
        return self._transform(pts, bipolar(p["size_x"]) * zoom, bipolar(p["size_y"]) * zoom,
                               p["angle"] / 65535.0 * 2 * math.pi + self.spin,
                               bipolar(p["pos_x"]), bipolar(p["pos_y"]),
                               (first, last) if (first > 0 or last < n) else 0, tint, level * master)

    def _transform(self, pts, sx, sy, ang, px, py, vis, tint, k):
        """Player transform then setup transform, fused into one affine pass, plus colour and clipping."""
        s = self.setup
        ca, sa = math.cos(ang), math.sin(ang)
        gx, gy = bipolar(s["size_x"]), bipolar(s["size_y"])
        a2 = s["rot_z"] / 65535.0 * 2 * math.pi
        cb, sb = math.cos(a2), math.sin(a2)
        ox, oy = bipolar(s["pos_x"]), bipolar(s["pos_y"])
        # player: x1 = A x + B y + C ; y1 = D x + E y + F
        A, B, C, D, E, F = sx * ca, -sy * sa, px, sx * sa, sy * ca, py
        # setup: x2 = gx*cb*x1 - gy*sb*y1 + ox ; y2 = gx*sb*x1 + gy*cb*y1 + oy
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

    def describe(self):
        if self.mode == "setup":
            s = self.setup
            return ("SETUP  test frame %d  master %d%%  geo size %+.0f%%/%+.0f%%  pos %+.0f%%/%+.0f%%  rot %.0f deg"
                    % (self.test_frame, round(s["master"] / 2.55), bipolar(s["size_x"]) * 100,
                       bipolar(s["size_y"]) * 100, bipolar(s["pos_x"]) * 100, bipolar(s["pos_y"]) * 100,
                       s["rot_z"] / 65535 * 360))
        if self.mode == "playback" and self.player:
            p = self.player
            return ("PLAY  page %d cue %d (%s)  dimmer %d%%  speed %d  zoom %+.0f%%  size %+.0f%%/%+.0f%%  "
                    "pos %+.0f%%/%+.0f%%  RGBA %d/%d/%d/%d  strobe %d"
                    % (p["page"], p["cue"], content.cue_name(p["page"], p["cue"]), round(p["dimmer"] / 2.55),
                       p["speed"], bipolar(p["zoom"]) * 100, bipolar(p["size_x"]) * 100, bipolar(p["size_y"]) * 100,
                       bipolar(p["pos_x"]) * 100, bipolar(p["pos_y"]) * 100, p["r"], p["g"], p["b"], p["alpha"],
                       p["strobe"]))
        return self.mode.upper()


# =============================================================================== CITP / CAEX output
HDR = struct.Struct("<4sBBHIHH4s")
CAEX_NACK, CAEX_GET_LIST, CAEX_LIST, CAEX_CONTROL, CAEX_FRAME = 0xFFFFFFFF, 0x00030100, 0x00030101, 0x00030102, 0x00030200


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


def local_ipv4s():
    ips = {"127.0.0.1"}
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ips)


def find_capture():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.bind(("", CITP_PORT))
    for ip in local_ipv4s():
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, socket.inet_aton(CITP_GROUP) + socket.inet_aton(ip))
        except OSError:
            pass
    s.settimeout(1.0)
    t0, warned = time.time(), False
    log.info("Looking for Capture...")
    try:
        while True:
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


class CaptureLink:
    def __init__(self, host, port, feed_names, udp_target=None):
        self.names = feed_names
        self.key = random.getrandbits(32) or 1
        self.rates = {}
        self.alive = True
        self.tcp = socket.create_connection((host, port), timeout=5)
        self.tcp.settimeout(None)
        local = self.tcp.getsockname()[0]
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        try:
            self.udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(local))
        except OSError:
            pass
        self.target = udp_target or (CITP_GROUP, CITP_PORT)
        self.seq = [0] * len(feed_names)
        self.tcp.sendall(citp(b"PINF", b"PNam" + APP_NAME.encode("latin-1") + b"\x00"))
        threading.Thread(target=self._reader, daemon=True).start()
        log.info("Connected to Capture at %s:%d", host, port)

    def send_list(self):
        body = struct.pack("<IB", self.key, len(self.names))
        for n in self.names:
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
                        log.info("Capture asked for laser feeds -> sent: %s", ", ".join(self.names))
                    elif code == CAEX_CONTROL and len(body) >= 6:
                        self.rates[body[4]] = body[5]
                        if body[4] < len(self.names):
                            log.info("Capture %s feed '%s'%s", "started" if body[5] else "stopped",
                                     self.names[body[4]], (" at %d fps" % body[5]) if body[5] else "")
        except OSError:
            pass
        self.alive = False
        log.warning("Capture connection closed.")

    def send_frame(self, feed, points, packed=None):
        if packed is None:
            packed = b"".join(pack_point(*p) for p in points)
        body = struct.pack("<IBIH", self.key, feed, self.seq[feed] & 0xFFFFFFFF, len(points)) + packed
        self.seq[feed] += 1
        self.udp.sendto(caex(CAEX_FRAME, body), self.target)

    def close(self):
        self.alive = False
        for s in (self.tcp, self.udp):
            try:
                s.close()
            except OSError:
                pass


# =============================================================================== main loop
def ranges(nums):
    """[1,2,3,5,7,8] -> '1-3,5,7-8'"""
    out, start, prev = [], None, None
    for n in nums + [None]:
        if start is None:
            start = prev = n
        elif n is not None and n == prev + 1:
            prev = n
        else:
            out.append(str(start) if start == prev else "%d-%d" % (start, prev))
            start = prev = n
    return ",".join(out)


def main():
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument("--capture", help="skip discovery: Capture IP:port")
    ap.add_argument("--udp-target", help=argparse.SUPPRESS)
    args = ap.parse_args()

    fmt = logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s", "%H:%M:%S")
    log.setLevel(logging.INFO)
    for h in (logging.StreamHandler(sys.stdout), logging.FileHandler(LOG_PATH, mode="w", encoding="utf-8")):
        h.setFormatter(fmt)
        log.addHandler(h)
    log.info("%s starting (Python %s). Folder: %s", APP_NAME, sys.version.split()[0], HERE)

    cfg_lasers, max_fps = load_config()
    state = load_state()
    lasers = [FB4(c, state.get(c["name"])) for c in cfg_lasers]
    for L in lasers:
        log.info("Laser '%s': MA patch %s -> Art-Net universe %d, channels %d-%d",
                 L.name, next(c["ma_patch"] for c in cfg_lasers if c["name"] == L.name),
                 L.universe, L.address, L.address + 38)

    art = ArtNetIn(sorted(set(range(1, 9)) | {L.universe + 1 for L in lasers}))
    feed_names = [L.name for L in lasers]
    link = None
    last_status = 0.0
    last_save = 0.0
    t_connect, sent_list = time.time(), True
    next_tick = time.time()
    while True:
        if link is None or not link.alive:
            if link:
                link.close()
            try:
                if args.capture:
                    h, _, p = args.capture.partition(":")
                    target = (h, int(p), "manual")
                else:
                    target = find_capture()
                udp_t = None
                if args.udp_target:
                    uh, _, up = args.udp_target.partition(":")
                    udp_t = (uh, int(up))
                link = CaptureLink(target[0], target[1], feed_names, udp_t)
                t_connect = time.time()
                sent_list = False
            except OSError as e:
                log.error("Could not connect to Capture: %s (retry in 3 s)", e)
                time.sleep(3)
                continue
        now = time.time()
        if not sent_list and now - t_connect > 3:
            sent_list = True
            try:
                link.send_list()
            except OSError:
                pass

        for L in lasers:
            blk, age = art.block(L.universe, L.address)
            L.update(blk, age, now)

        if any(L.setup_dirty for L in lasers) and now - last_save > 0.5:
            last_save = now
            try:
                save_state({L.name: L.setup for L in lasers})
                for L in lasers:
                    if L.setup_dirty:
                        log.info("[%s] setup values saved: %s", L.name, L.describe())
                    L.setup_dirty = False
            except OSError as e:
                log.warning("Could not save setup values: %s", e)

        fps = min(max_fps, max([r for r in link.rates.values() if r] or [max_fps]))
        memo = {}
        for i, L in enumerate(lasers):
            if link.rates.get(i):
                key = L.frame_key(now)
                got = memo.get(key) if key is not None else ([], b"")
                if got is None:
                    fr = L.frame(now)
                    got = memo[key] = (fr, b"".join(pack_point(*q) for q in fr))
                try:
                    link.send_frame(i, got[0], got[1])
                except OSError as e:
                    log.error("Sending to Capture failed: %s", e)
                    link.alive = False
                    break

        if now - last_status > 5:
            last_status = now
            heard = art.heard()
            with art.lock:
                other = dict(art.other)
            log.info("DMX heard: %s%s", ", ".join("universe %d (%.1fs ago, from %s)" % (u, a, "/".join(s))
                                                for u, (a, s) in sorted(heard.items())) or "NOTHING yet",
                     ("  | other Art-Net packets: " + ", ".join("0x%04X x%d" % kv for kv in sorted(other.items())))
                     if other else "")
            groups = {}
            for i, L in enumerate(lasers):
                blk, age = art.block(L.universe, L.address)
                fr = L.frame(now)
                lit = sum(1 for q in fr if q[2] or q[3] or q[4])
                line = "%s | pts=%d lit=%d | to Capture: %s" % (L.describe(), len(fr), lit,
                                                                 "yes" if link.rates.get(i) else "no")
                groups.setdefault(line, []).append(i + 1)
                if L.universe not in heard or heard[L.universe][0] > DMX_TIMEOUT:
                    for u, (u_age, _) in heard.items():
                        if u == L.universe or u_age > DMX_TIMEOUT:
                            continue
                        b2, _ = art.block(u, L.address)
                        if b2 and b2[0] in (240, 251):
                            log.warning("  [%s] no data on universe %d, but universe %d has %d on channel %d. "
                                        "Set artnet_universe to %d in laser_config.json.",
                                        L.name, L.universe, u, b2[0], L.address, u)
            for line, nums in groups.items():
                log.info("  [Laser %s] %s", ranges(nums), line)
        next_tick = max(next_tick + 1.0 / max(1, fps), time.time() - 0.5)
        time.sleep(max(0.0, next_tick - time.time()))


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        log.info("Stopped.")
    except SystemExit:
        raise
    except Exception:
        log.exception("Crashed")
        input("Press Enter to close...")
