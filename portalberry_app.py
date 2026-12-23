#!/usr/bin/env python3
# Portalberry: laptop text menu for portalberry.py.
# Copyright (c) 2026 Chifujimo
# SPDX-License-Identifier: MIT
#
# Permission is hereby granted, free of charge, to any person obtaining a copy
# of this software and associated documentation files (the "Software"), to deal
# in the Software without restriction, including without limitation the rights
# to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
# copies of the Software, and to permit persons to whom the Software is
# furnished to do so, subject to the following conditions:
#
# The above copyright notice and this permission notice shall be included in all
# copies or substantial portions of the Software.
#
# THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
# IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
# FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
# AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
# LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
# OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
# SOFTWARE.
#
# Put figure files (.sky .dump .bin .dmp) in a "Figures" folder next to this file.
import os
import queue
import shutil
import socket
import struct
import sys
import threading
import time
from pathlib import Path

PORT, SLOTS, SIZE = 4242, 16, 1024
FOLDER = Path(__file__).resolve().parent / "Figures"
TYPES = {".sky", ".dump", ".bin", ".dmp"}
UDP_PORT = 8282
HELLO, REPLY = b"PORTALBERRY?", b"PORTALBERRY!"
VALIDATE, LOAD, UNLOAD = 0, 1, 2
LOADED, UNLOADED = 1, 3


def find_pi():
    """Shout on every network adapter and see which address answers."""
    try:
        local = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        local = []
    sockets = []
    try:
        for address in ["0.0.0.0", *local]:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sockets.append(sock)
            try:
                sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
                sock.bind((address, 0))
                sock.sendto(HELLO, ("255.255.255.255", UDP_PORT))
                sock.setblocking(False)
            except OSError:
                pass
        end = time.monotonic() + 1.5
        while time.monotonic() < end:
            for sock in sockets:
                try:
                    data, sender = sock.recvfrom(64)
                    if data == REPLY:
                        return sender[0]
                except OSError:
                    pass
            time.sleep(0.05)
    finally:
        for sock in sockets:
            sock.close()


class Link:
    MESSAGE_SECONDS = 3

    @property
    def message(self):
        """The latest pop-up message, empty once it has been shown long enough."""
        if time.monotonic() - self.message_time < self.MESSAGE_SECONDS:
            return self.message_text
        return ""

    @message.setter
    def message(self, text):
        self.message_text, self.message_time = text, time.monotonic()

    def __init__(self, address=None):
        self.address = address       # None means search for the Pi
        self.slots = {}              # figure path -> slot number
        self.jobs = queue.Queue()    # ("load" or "unload", path)
        self.connected = False
        self.status = "Searching for the Pi..."
        self.message = ""
        threading.Thread(target=self.run, daemon=True).start()

    def run(self):
        while True:
            host = self.address or find_pi()
            if host:
                try:
                    with socket.create_connection((host, PORT), timeout=10) as conn:
                        with conn.makefile("rb") as stream:
                            self.serve(conn, stream, host)
                except (OSError, struct.error):
                    pass
            self.connected = False
            self.status = "Searching for the Pi..."
            while not self.jobs.empty():
                self.jobs.get()
            time.sleep(1)

    def ask(self, conn, stream, body):
        conn.sendall(struct.pack(">H", len(body) + 2) + body)
        size = struct.unpack(">H", stream.read(2))[0] - 2
        reply = stream.read(size)
        if len(reply) != size or reply[0] != body[0]:
            raise OSError("bad reply from the Pi")
        return reply

    def serve(self, conn, stream, host):
        used = set(self.slots.values())
        states = [LOADED if i in used else UNLOADED for i in range(SLOTS)]
        reply = self.ask(conn, stream, bytes([VALIDATE, *states]))
        for path, slot in list(self.slots.items()):
            if not reply[1 + slot]:  # the Pi restarted, so send it again
                self.load(conn, stream, path, slot)
        self.status = f"Connected to the Pi ({host})"
        self.connected = True

        while True:
            try:
                action, path = self.jobs.get(timeout=1)
            except queue.Empty:
                conn.setblocking(False)
                try:
                    if not conn.recv(1, socket.MSG_PEEK):
                        return  # Pi closed the connection
                except BlockingIOError:
                    pass
                finally:
                    conn.settimeout(10)
                continue

            if action == "load" and path not in self.slots:
                free = sorted(set(range(SLOTS)) - set(self.slots.values()))
                if free:
                    try:
                        self.load(conn, stream, path, free[0])
                    except FileNotFoundError:
                        self.message = f"File not found: {path.name}"
                else:
                    self.message = "The portal is full (16 figures)"
            elif action == "unload" and path in self.slots:
                slot = self.slots[path]
                data = self.ask(conn, stream, bytes([UNLOAD, slot]))[2:]
                if len(data) == SIZE:
                    self.save(path, data)
                    del self.slots[path]

    def load(self, conn, stream, path, slot):
        data = path.read_bytes()
        if len(data) != SIZE:
            self.message = f"Skipped {path.name}: not a {SIZE} byte figure file"
            return
        self.ask(conn, stream, bytes([LOAD, slot]) + data)
        self.slots[path] = slot

    @staticmethod
    def save(path, data):
        backup = path.with_name(path.name + ".bak")
        if not backup.exists():
            shutil.copy2(path, backup)  # keep the untouched original
        temp = path.with_name(path.name + ".tmp")
        temp.write_bytes(data)
        temp.replace(path)


# ---------------------------------------------------------------- ACR122U reader

def key_a(uid, sector):
    """The key that unlocks one sector of a Skylanders tag."""
    if sector == 0:
        return bytes.fromhex("4B0B20107CCB")
    crc = 0x9AE903260CC4
    for byte in bytes(uid) + bytes([sector]):
        crc ^= byte << 40
        for _ in range(8):
            crc <<= 1
            if crc & (1 << 48):
                crc ^= 0x42F0E1EBA9EA3693
            crc &= 0xFFFFFFFFFFFF
    return crc.to_bytes(6, "little")


def apdu(card, command):
    data, sw1, sw2 = card.transmit(list(command))
    if (sw1, sw2) != (0x90, 0x00):
        raise OSError("Read failed. Keep the figure still on the reader and try again.")
    return bytes(data)


def find_reader():
    """Returns the ACR122U, or raises OSError saying why it can't be used."""
    try:
        from smartcard.System import readers
    except ImportError:
        raise OSError("Reader support missing. Run: pip install pyscard") from None
    try:
        found = readers()
    except Exception:  # Windows stops its smart card service with no readers
        found = []
    # Laptops often have a built-in smart card reader, so match the name
    for reader in found:
        if "ACR122" in str(reader):
            return reader
    raise OSError("ACR122U not found. Is it plugged in?")


def read_figure():
    """Returns (uid, 1024 byte dump) for the figure on the reader. Never writes to it."""
    reader = find_reader()
    card = reader.createConnection()
    try:
        card.connect()
    except Exception:
        raise OSError("No figure on the reader") from None

    try:
        uid = apdu(card, [0xFF, 0xCA, 0x00, 0x00, 0x00])
        if len(uid) != 4:
            raise OSError("That tag is not a Skylanders figure")
        dump = bytearray()
        for sector in range(16):
            key = key_a(uid, sector)
            first = sector * 4
            apdu(card, [0xFF, 0x82, 0x00, 0x00, 0x06, *key])  # load key
            apdu(card, [0xFF, 0x86, 0x00, 0x00, 0x05, 0x01, 0x00, first, 0x60, 0x00])
            for block in range(first, first + 4):
                dump += apdu(card, [0xFF, 0xB0, 0x00, block, 0x10])
            dump[-16:-10] = key  # tags never give the key back, so fill it in
        return uid, bytes(dump)
    except OSError:
        raise
    except Exception as error:
        raise OSError(f"Reader error: {error}") from None
    finally:
        card.disconnect()


def identity(dump):
    """Character and variant numbers, the same for every copy of a figure."""
    return dump[0x10:0x12], dump[0x1C:0x1E]


def import_figure(uid, dump):
    """Saves a scanned figure in Figures/Scanned and returns its path."""
    name = None
    for path in sorted(FOLDER.rglob("*")):
        # Borrow the name from a matching file you already have
        if (path.suffix.lower() in TYPES and path.is_file()
                and path.parent.name != "Scanned" and path.stat().st_size == SIZE):
            if identity(path.read_bytes()) == identity(dump):
                name = path.stem
                break
    if not name:
        character, variant = (int.from_bytes(part, "little") for part in identity(dump))
        name = f"Figure {character}-{variant}"

    folder = FOLDER / "Scanned"
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{name} [{uid.hex().upper()}]"
    path, number = folder / f"{stem}.sky", 2
    while path.exists():
        if path.read_bytes() == dump:
            return path  # already imported, nothing changed
        path, number = folder / f"{stem} ({number}).sky", number + 1
    path.write_bytes(dump)
    return path


# ---------------------------------------------------------------- favorites

# A favorite is a tiny .link text file holding the path of the real figure,
# relative to Figures, so the whole Figures folder can be copied or moved.

def read_link(link):
    """The figure a favorite points to. Finds it again if it was moved."""
    target = FOLDER / link.read_text(encoding="utf-8").strip()
    if not target.is_file():
        matches = [p for p in FOLDER.rglob("*") if p.name == target.name and p.is_file()]
        if len(matches) == 1:
            target = matches[0]
            write_link(link, target)
    return target


def write_link(link, target):
    link.write_text(target.relative_to(FOLDER).as_posix(), encoding="utf-8")


def favorites():
    """Favorite figure -> its .link file."""
    return {read_link(link): link for link in sorted((FOLDER / "Favorites").glob("*.link"))}


def toggle_favorite(target):
    existing = favorites().get(target)
    if existing:
        existing.unlink()
        return f"Removed {target.stem} from favorites"
    folder = FOLDER / "Favorites"
    folder.mkdir(exist_ok=True)
    link, number = folder / f"{target.stem}.link", 2
    while link.exists():
        link, number = folder / f"{target.stem} ({number}).link", number + 1
    write_link(link, target)
    return f"Added {target.stem} to favorites"


# ---------------------------------------------------------------- menu

class Menu:
    def __init__(self, link):
        self.link = link
        self.folder = FOLDER
        self.cursor = 0
        self.scanning = False

    def scan(self):
        try:
            path = import_figure(*read_figure())
            self.link.message = f"Imported {path.stem}"
            if self.link.connected:
                self.link.jobs.put(("load", path))
        except OSError as error:
            self.link.message = str(error)
        self.scanning = False

    def start_scan(self):
        if not self.scanning:
            self.scanning = True
            threading.Thread(target=self.scan, daemon=True).start()

    def items(self):
        """Rows that can be selected, as (kind, label, path)."""
        rows = []
        if self.folder == FOLDER:
            rows += [("remove", p.stem, p) for p in list(self.link.slots)]
        try:
            entries = sorted(self.folder.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            entries = []
        if self.folder != FOLDER:
            rows.append(("back", ".. Back", None))
        favorite_folder = FOLDER / "Favorites"
        if self.folder == FOLDER:
            rows.append(("folder", "Favorites/", favorite_folder))
            rows.append(("folder", "Scanned/", FOLDER / "Scanned"))
        pinned = [favorite_folder, FOLDER / "Scanned"]
        rows += [("folder", p.name + "/", p) for p in entries
                 if p.is_dir() and p not in pinned]
        marked = favorites()
        if self.folder == favorite_folder:
            rows += [("figure", p.stem if p.is_file() else f"{p.stem} (missing)", p)
                     for p in marked]
        else:
            rows += [("figure", f"{p.stem} *" if p in marked else p.stem, p)
                     for p in entries if p.is_file() and p.suffix.lower() in TYPES]
        return rows

    def draw(self, rows, height):
        self.cursor = max(0, min(self.cursor, len(rows) - 1))
        # "Reading" stays up for as long as the scan takes
        message = "Reading, keep the figure on the reader..." if self.scanning else self.link.message
        lines = ["PORTALBERRY", self.link.status, message, ""]
        top = sum(kind == "remove" for kind, _, _ in rows)

        def row(i):
            return f"{'>' if i == self.cursor else ' '} {rows[i][1]}"

        if self.folder == FOLDER:
            lines.append("On the portal (select to remove):")
            lines += [row(i) for i in range(top)] or ["  (nothing)"]
            lines.append("")
        where = "" if self.folder == FOLDER else "/" + self.folder.relative_to(FOLDER).as_posix()
        lines.append(f"Figures{where}")

        room = max(3, height - len(lines) - 3)
        first = max(0, self.cursor - top - room + 1)
        lines += [row(i) for i in range(top + first, min(len(rows), top + first + room))]
        lines += ["", "Up/Down move   Enter select   Backspace back\nF favorite   S scan   Ctrl+Q quit"]
        return "\n".join(lines)

    def back(self):
        if self.folder != FOLDER:
            child, self.folder = self.folder, self.folder.parent
            paths = [path for _, _, path in self.items()]
            self.cursor = paths.index(child) if child in paths else 0

    def press(self, key):
        """Handle one key. Returns False when the app should close."""
        rows = self.items()
        if key == "up":
            self.cursor = (self.cursor - 1) % max(1, len(rows))
        elif key == "down":
            self.cursor = (self.cursor + 1) % max(1, len(rows))
        elif key == "back":
            self.back()
        elif key == "scan":
            self.start_scan()
        elif key == "favorite" and rows:
            kind, _, path = rows[min(self.cursor, len(rows) - 1)]
            if kind in ("figure", "remove"):
                self.link.message = toggle_favorite(path)
        elif key == "quit":
            return False
        elif key == "enter" and rows:
            kind, _, path = rows[min(self.cursor, len(rows) - 1)]
            self.link.message = ""
            if kind == "back":
                self.back()
            elif kind == "folder":
                self.folder, self.cursor = path, 0
            elif not self.link.connected:
                self.link.message = "Not connected to the Pi yet"
            elif kind == "remove":
                self.link.jobs.put(("unload", path))
            else:
                self.link.jobs.put(("load", path))
                self.folder, self.cursor = FOLDER, 0  # back to the main menu
        return True


def read_key():
    import msvcrt
    if not msvcrt.kbhit():
        return None
    key = msvcrt.getwch()
    if key in ("\x00", "\xe0"):
        return {"H": "up", "P": "down", "K": "back"}.get(msvcrt.getwch())
    return {"\r": "enter", "\x08": "back", "\x1b": "back", "\x03": "quit",
            "f": "favorite", "F": "favorite",
            "s": "scan", "S": "scan", "\x11": "quit"}.get(key)


def save_all(link):
    if link.connected and link.slots:
        print("Saving figures...")
        for path in list(link.slots):
            link.jobs.put(("unload", path))
        end = time.monotonic() + 15
        while link.slots and link.connected and time.monotonic() < end:
            time.sleep(0.1)
    if link.slots:
        print("Could not save:", ", ".join(p.stem for p in link.slots))
        input("Press Enter to close.")


def main():
    if os.name != "nt":
        sys.exit("This menu is for Windows.")
    FOLDER.mkdir(exist_ok=True)
    os.system("")  # turns on ANSI codes in the Windows console
    # An IP address can be given as a fallback if the search fails
    link = Link(sys.argv[1] if len(sys.argv) > 1 else None)
    menu = Menu(link)
    shown = None
    print("\x1b[?1049h\x1b[?25l", end="")
    try:
        running = True
        while running:
            screen = menu.draw(menu.items(), shutil.get_terminal_size().lines)
            if screen != shown:
                print("\x1b[H\x1b[2J" + screen, end="", flush=True)
                shown = screen
            key = read_key()
            if key:
                running = menu.press(key)
            else:
                time.sleep(0.03)
    except KeyboardInterrupt:
        pass
    finally:
        print("\x1b[?25h\x1b[?1049l", end="", flush=True)
        save_all(link)


if __name__ == "__main__":
    main()