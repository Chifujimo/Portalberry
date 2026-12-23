#!/usr/bin/env python3
# Portalberry: Raspberry Pi 4B port of the Pico W firmware from Skylanders Portal Emulator
# Original firmware (C) 2026 Alexander Shaffer
# Raspberry Pi port (C) 2026 Chifujimo, modified December 2026
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Install so it starts at every boot:  sudo python3 portalberry.py --install
# Run by hand:                         sudo python3 portalberry.py

import argparse
import os
import queue
import signal
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

TCP_PORT, UDP_PORT = 4242, 8282
SLOT_COUNT, DUMP_SIZE, REPORT_SIZE = 16, 1024, 32
HELLO, REPLY = b"PORTALBERRY?", b"PORTALBERRY!"

VALIDATE, LOAD, UNLOAD = 0, 1, 2
STATE_LOADING, STATE_UNLOADED = 0, 3

GADGET = Path("/sys/kernel/config/usb_gadget/portalberry")
FFS_DIR = Path("/dev/ffs-portalberry")

# Copied from the original firmware (captured from a PS3 Traptanium portal)
REPORT_DESC = bytes.fromhex(
    "0600ff0901a101"
    "19012940150026ff00750895208100"
    "190129ff9100"
    "c0"
)
HID_DESC = struct.pack("<BBHBBBH", 9, 0x21, 0x0111, 0, 1, 0x22, len(REPORT_DESC))


# ---------------------------------------------------------------- portal logic

class Portal:
    def __init__(self):
        self.host = None  # set when the laptop connects
        self.client = None
        self.packet_lock = threading.Lock()
        self.loaded = [False] * SLOT_COUNT
        self.dumps = [bytearray(DUMP_SIZE) for _ in range(SLOT_COUNT)]
        self.status = bytearray([ord("S"), 0, 0, 0, 0, 0, 1])
        self.status_lock = threading.Lock()
        self.reports = queue.Queue(maxsize=64)  # reports waiting for the console
        self.queued_audio = 0
        self.last_music = 0.0
        self.next_datagram = 0.0
        self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp.bind(("0.0.0.0", UDP_PORT))

    # --- towards the console

    def report(self, data):
        try:
            self.reports.put_nowait(bytes(data).ljust(REPORT_SIZE, b"\0"))
        except queue.Full:
            pass  # console isn't reading, same as the Pico dropping it

    def send_status(self):
        with self.status_lock:
            self.status[5] = (self.status[5] + 1) & 0xFF
            self.report(self.status)

    def set_slot_bits(self, slot, value):
        with self.status_lock:
            index, shift = 1 + slot // 4, (slot % 4) * 2
            self.status[index] = (self.status[index] & ~(0b11 << shift) & 0xFF) | (value << shift)

    def change_slot(self, slot, first, final):
        self.set_slot_bits(slot, first)
        for _ in range(5):
            self.send_status()
            time.sleep(0.023)
        self.set_slot_bits(slot, final)
        self.send_status()

    def load(self, slot):
        self.change_slot(slot, 0b11, 0b01)
        self.loaded[slot] = True

    def unload(self, slot):
        self.change_slot(slot, 0b10, 0b00)
        self.loaded[slot] = False

    # --- from the console

    def send_udp(self, data):
        if not self.host:
            return
        try:
            self.udp.sendto(data, (self.host, UDP_PORT))
        except OSError:
            pass  # network down

    def from_console(self, data):
        if not data:
            return

        if len(data) == REPORT_SIZE and time.monotonic() - self.last_music < 0.5:
            self.forward_audio(data)
            return

        data = data.ljust(REPORT_SIZE, b"\0")
        command = chr(data[0])

        if command == "A":
            self.report([data[0], data[1], 0xFF, 0x77])
        elif command == "R":
            self.report(b"R\x02\x18")
        elif command == "J":
            self.report(b"J")
        elif command == "M":
            self.report([data[0], data[1], 0x00, 0x19])
            self.last_music = time.monotonic()
        elif command in "QW":
            slot, start = data[1] & 0x0F, data[2] * 16
            if start + 16 > DUMP_SIZE:
                return
            response = bytearray(data[:3])
            if command == "Q":
                response += self.dumps[slot][start:start + 16]
            else:
                self.dumps[slot][start:start + 16] = data[3:19]
            self.report(response)
        elif command == "S":
            self.send_status()

    def forward_audio(self, data):
        # Slow down when the PC has plenty buffered, speed up when it's low
        us_per_datagram = 1_000_000 // (16 * 1024 // REPORT_SIZE)
        us = 5 * self.queued_audio + us_per_datagram - 5 * 4096
        us = max(0, min(us, 100_000))
        current = self.next_datagram
        self.next_datagram = time.monotonic() + us / 1_000_000
        self.send_udp(data)
        time.sleep(max(0.0, current - time.monotonic()))
        self.last_music = time.monotonic()

    # --- network threads

    def udp_loop(self):
        # Answers the laptop when it searches the network for the Pi
        while True:
            try:
                data, address = self.udp.recvfrom(64)
                if data == HELLO:
                    self.udp.sendto(REPLY, address)
                elif len(data) == 4:
                    self.queued_audio = struct.unpack("<i", data)[0]
            except OSError:
                time.sleep(1)

    def tcp_loop(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("0.0.0.0", TCP_PORT))
        server.listen()
        while True:
            sock, address = server.accept()
            if self.client:  # one laptop at a time
                sock.close()
                continue
            # Notice within seconds if the laptop sleeps or drops off Wi-Fi
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            for option, value in (("TCP_KEEPIDLE", 5), ("TCP_KEEPINTVL", 2),
                                  ("TCP_KEEPCNT", 3), ("TCP_USER_TIMEOUT", 10000)):
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)
            self.client, self.host = sock, address[0]
            threading.Thread(target=self.serve, args=(sock,), daemon=True).start()

    def serve(self, sock):
        print(f"Laptop connected: {self.host}", flush=True)
        try:
            with sock, sock.makefile("rb") as stream:
                while True:
                    header = stream.read(2)
                    if len(header) != 2:
                        break
                    size = struct.unpack(">H", header)[0] - 2
                    body = stream.read(size)
                    if size < 1 or len(body) != size:
                        break
                    with self.packet_lock:
                        self.handle_packet(sock, body)
        except OSError:
            pass
        self.client = self.host = None
        print("Laptop disconnected", flush=True)

    @staticmethod
    def send_tcp(sock, body):
        sock.sendall(struct.pack(">H", len(body) + 2) + body)

    def handle_packet(self, sock, body):
        kind = body[0]

        if kind == VALIDATE and len(body) >= 1 + SLOT_COUNT:
            for slot in range(SLOT_COUNT):
                if body[1 + slot] in (STATE_LOADING, STATE_UNLOADED) and self.loaded[slot]:
                    self.unload(slot)
            self.send_tcp(sock, bytes([VALIDATE, *self.loaded]))
        elif kind == LOAD and len(body) == 2 + DUMP_SIZE and body[1] < SLOT_COUNT:
            slot = body[1]
            self.dumps[slot][:] = body[2:]
            self.load(slot)
            self.send_tcp(sock, bytes([LOAD, slot]))
        elif kind == UNLOAD and len(body) >= 2 and body[1] < SLOT_COUNT:
            slot = body[1]
            self.unload(slot)
            self.send_tcp(sock, bytes([UNLOAD, slot]) + self.dumps[slot])


# ---------------------------------------------------------------- USB gadget

def descriptors():
    def speed(interval):
        return (
            struct.pack("<9B", 9, 4, 0, 0, 2, 3, 0, 0, 0)        # HID interface
            + HID_DESC
            + struct.pack("<BBBBHB", 7, 5, 0x81, 3, 64, interval)  # interrupt IN
            + struct.pack("<BBBBHB", 7, 5, 0x02, 3, 64, interval)  # interrupt OUT
        )

    # full speed: 1 ms. high speed: 2^(4-1) * 125 us = 1 ms
    body = struct.pack("<II", 4, 4) + speed(1) + speed(4)
    return struct.pack("<III", 3, 12 + len(body), 1 | 2) + body


def remove_gadget():
    def attempt(action):
        try:
            action()
        except OSError:
            pass

    attempt(lambda: (GADGET / "UDC").write_text("\n"))
    subprocess.run(["umount", "-l", str(FFS_DIR)], stderr=subprocess.DEVNULL)
    attempt((GADGET / "configs/c.1/ffs.portal").unlink)
    for name in ("configs/c.1", "functions/ffs.portal", "strings/0x409", ""):
        attempt((GADGET / name).rmdir)


def create_gadget(full_speed):
    subprocess.run(["modprobe", "libcomposite"], check=True)
    remove_gadget()

    for name in ("strings/0x409", "configs/c.1", "functions/ffs.portal"):
        (GADGET / name).mkdir(parents=True, exist_ok=True)

    values = {
        "idVendor": "0x1430",
        "idProduct": "0x0150",
        "bcdUSB": "0x0200",
        "bcdDevice": "0x0100",
        "strings/0x409/manufacturer": "Activision",
        "strings/0x409/product": "Spyro Porta",
        "configs/c.1/bmAttributes": "0x80",
        "configs/c.1/MaxPower": "500",
    }
    if full_speed:
        values["max_speed"] = "full-speed"
    for name, value in values.items():
        (GADGET / name).write_text(value)

    os.symlink(GADGET / "functions/ffs.portal", GADGET / "configs/c.1/ffs.portal")
    FFS_DIR.mkdir(exist_ok=True)
    subprocess.run(["mount", "-t", "functionfs", "portal", str(FFS_DIR)], check=True)

    ep0 = os.open(FFS_DIR / "ep0", os.O_RDWR)
    os.write(ep0, descriptors())
    os.write(ep0, struct.pack("<IIII", 2, 16, 0, 0))  # no interface strings
    return ep0


def in_loop(portal):
    fd = os.open(FFS_DIR / "ep1", os.O_WRONLY)
    while True:
        report = portal.reports.get()
        try:
            os.write(fd, report)
        except OSError:
            time.sleep(0.05)


def out_loop(portal):
    fd = os.open(FFS_DIR / "ep2", os.O_RDONLY)
    while True:
        try:
            portal.from_console(os.read(fd, 64))
        except OSError:
            time.sleep(0.05)


def handle_setup(portal, ep0, request_type, request, value, length):
    device_to_host = bool(request_type & 0x80)

    if request_type == 0x81 and request == 6:  # GET_DESCRIPTOR
        descriptor = {0x22: REPORT_DESC, 0x21: HID_DESC}.get(value >> 8)
        if descriptor:
            os.write(ep0, descriptor[:length])
            return
    elif request_type == 0x21 and request == 9:  # SET_REPORT
        portal.from_console(os.read(ep0, length))
        return
    elif request_type == 0x21 and request in (10, 11):  # SET_IDLE, SET_PROTOCOL
        os.read(ep0, 0)
        return

    # Anything else: stall (done by doing I/O in the wrong direction)
    if device_to_host:
        os.read(ep0, 0)
    else:
        os.write(ep0, b"")


def ep0_loop(portal, ep0):
    while True:
        event = os.read(ep0, 12)
        request_type, request, value, _, length, kind = struct.unpack("<BBHHHB", event[:9])
        if kind == 2:
            print("Console enabled the portal", flush=True)
        elif kind == 3:
            print("Console disabled the portal", flush=True)
        elif kind == 4:
            try:
                handle_setup(portal, ep0, request_type, request, value, length)
            except OSError:
                pass  # expected after a stall or a cancelled request


def install():
    target = Path("/usr/local/bin/portalberry.py")
    source = Path(__file__).resolve()
    if source != target:
        target.write_bytes(source.read_bytes())
    Path("/etc/systemd/system/portalberry.service").write_text(
        "[Unit]\nDescription=Portalberry\n\n"
        f"[Service]\nExecStart=/usr/bin/python3 -u {target}\n"
        "Restart=on-failure\nRestartSec=2\n\n"
        "[Install]\nWantedBy=multi-user.target\n")
    # Remove the service installed under the old project name
    old = Path("/etc/systemd/system/skyportal.service")
    if old.exists():
        subprocess.run(["systemctl", "disable", "--now", "skyportal"], check=True)
        old.unlink()
        Path("/usr/local/bin/skyportal.py").unlink(missing_ok=True)
    for command in (["daemon-reload"], ["enable", "portalberry"], ["restart", "portalberry"]):
        subprocess.run(["systemctl", *command], check=True)
    print("Installed. The portal now starts whenever the Pi boots.")


def main():
    parser = argparse.ArgumentParser(description="Portalberry: Skylanders portal for Raspberry Pi 4B")
    parser.add_argument("--install", action="store_true", help="start automatically at boot")
    parser.add_argument("--full-speed", action="store_true",
                        help="connect at USB full speed, like a real portal")
    args = parser.parse_args()

    if os.geteuid() != 0:
        sys.exit("Run with sudo.")
    if args.install:
        install()
        return
    controllers = os.listdir("/sys/class/udc")
    if not controllers:
        sys.exit("No USB device controller. Add dtoverlay=dwc2,dr_mode=peripheral "
                 "to /boot/firmware/config.txt and reboot.")

    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
    portal = Portal()

    try:
        ep0 = create_gadget(args.full_speed)
        for target in (portal.udp_loop, portal.tcp_loop):
            threading.Thread(target=target, daemon=True).start()
        for target in (in_loop, out_loop):
            threading.Thread(target=target, args=(portal,), daemon=True).start()
        (GADGET / "UDC").write_text(controllers[0])
        print("Portal ready.", flush=True)
        ep0_loop(portal, ep0)
    except KeyboardInterrupt:
        pass
    finally:
        remove_gadget()


if __name__ == "__main__":
    main()
