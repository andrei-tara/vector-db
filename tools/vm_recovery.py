"""Abrupt guest power cuts with a volatile, flush-aware private 48 MiB block device.

Run from the comparison directory. Set VM_ROOT to an extracted Ubuntu QEMU,
SeaBIOS and kernel tree. No host disk, network adapter or guest shared folder.
"""
from pathlib import Path
from tempfile import TemporaryDirectory
import hashlib
import json
import os
import queue
import re
import shutil
import socket
import struct
import subprocess as sp
import sys
import threading
import time

ROOT = Path(os.environ.get("VM_ROOT", "vm/root")).resolve()
USR = ROOT / "usr"
SIZE = 48 * 1024 * 1024
BUSY = Path("/bin/busybox")
HERE = Path(__file__).resolve()
KERNEL, = (ROOT / "boot").glob("vmlinuz-*")


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def receive(s, n):
    result = bytearray()
    while len(result) < n:
        chunk = s.recv(n - len(result))
        if not chunk:
            raise EOFError
        result.extend(chunk)
    return result


class Disk:
    """Minimal local NBD target. Only FLUSH or an FUA write advances durable bytes."""
    def __init__(self, image):
        self.durable = bytearray(image)
        self.volatile = bytearray(image)
        self.pending = []
        self.flushes = self.writes = self.fuas = 0
        self.armed = False
        self.stopped = threading.Event()
        self.events = queue.Queue()

    def serve(self, server):
        try:
            sock, _ = server.accept()
            with sock:
                # Fixed newstyle negotiation. Only simple replies, flush and FUA.
                magic = 0x49484156454F5054
                sock.sendall(struct.pack(">8sQH", b"NBDMAGIC", magic, 3))
                flags, = struct.unpack(">I", receive(sock, 4))
                export = struct.pack(">QH", SIZE, 1 | 4 | 8)
                while True:
                    tag, opt, n = struct.unpack(">QII", receive(sock, 16))
                    require(tag == magic and n < 65536, "invalid option")
                    receive(sock, n)
                    if opt == 1:
                        sock.sendall(export + (b"" if flags & 2 else bytes(124)))
                        break
                    def reply(code, payload=b""):
                        sock.sendall(struct.pack(">QIII", 0x3E889045565A9, opt, code, len(payload)) + payload)
                    if opt in (6, 7):
                        reply(3, b"\x00\x00" + export)
                        reply(3, struct.pack(">HIII", 3, 512, 4096, 32 << 20))
                        reply(1)
                        if opt == 7:
                            break
                    else:
                        reply(0x80000001)
                while True:
                    sig, flags, op, handle, off, n = struct.unpack(">IHHQQI", receive(sock, 28))
                    require(sig == 0x25609513 and off+n <= SIZE, "invalid block request")
                    result = b""
                    if op == 2:
                        break
                    if op == 0:
                        result = self.volatile[off:off+n]
                    elif op == 1:
                        data = receive(sock, n)
                        self.writes += 1
                        self.volatile[off:off+n] = data
                        if flags & 1:
                            self.fuas += 1
                            self.durable[off:off+n] = data
                        else:
                            self.pending.append((off, n))
                    elif op == 3:
                        self.flushes += 1
                        for start, length in self.pending:
                            self.durable[start:start+length] = self.volatile[start:start+length]
                        self.pending.clear()
                    else:
                        raise ValueError(f"unsupported NBD request {op}")
                    if self.armed and op == 1 and sum(length for _, length in self.pending) >= 65536:
                        self.events.put("CUT_PENDING")
                        self.stopped.wait(60)
                        return
                    sock.sendall(struct.pack(">IIQ", 0x67446698, 0, handle) + result)
        except (EOFError, BrokenPipeError, ConnectionResetError):
            pass
        except Exception as error:
            self.events.put("ERROR " + repr(error))


def initrd(tmp, arm):
    tree = tmp / "tree"
    for directory in ("bin", "dev", "proc", "sys", "mnt", "lib", "lib64"):
        (tree / directory).mkdir(parents=True, exist_ok=True)
    shutil.copyfile(BUSY, tree / "bin/busybox")
    (tree / "bin/busybox").chmod(0o755)
    (tree / "vdb-guest-only").touch()
    for path in ("/lib/x86_64-linux-gnu/libm.so.6", "/lib/x86_64-linux-gnu/libc.so.6"):
        shutil.copy(path, tree / "lib")
    shutil.copy("/lib64/ld-linux-x86-64.so.2", tree / "lib64")
    shutil.copy(Path(arm) / "libvector_db.so", tree / "lib/libvector_db.so.1")
    sp.run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-I", "work/include",
            str(HERE.with_name("guest_recovery.c")), "-L", arm, "-lvector_db",
            "-o", str(tree / "probe")], check=True)
    (tree / "init").write_text("""#!/bin/busybox sh
set -eu
/bin/busybox mount -t devtmpfs devtmpfs /dev
/bin/busybox mount -t proc proc /proc
/bin/busybox mount -t sysfs sysfs /sys
exec </dev/ttyS0 >/dev/ttyS0 2>&1
/bin/busybox mount -t ext4 -o data=ordered /dev/vda /mnt
echo GUEST_MOUNTED
/probe "$scenario"
echo FAIL_PROBE
""")
    (tree / "init").chmod(0o755)
    image = tmp / "initrd.gz"
    sp.run(["bash", "-o", "pipefail", "-c",
            'find . -print0 | cpio --null -o -H newc --quiet --owner=0:0 | gzip -1 > "$1"',
            "pack", str(image)], cwd=tree, check=True)
    return image


def boot(tmp, ramdisk, image, scenario):
    disk = Disk(image)
    with socket.socket(socket.AF_UNIX) as server:
        address = tmp / f"{scenario}.sock"
        server.bind(str(address))
        server.listen(1)
        server.settimeout(25)
        thread = threading.Thread(target=disk.serve, args=(server,), daemon=True)
        thread.start()
        args = [USR / "bin/qemu-system-x86_64", "-nodefaults", "-no-user-config",
                "-machine", "pc,accel=kvm", "-cpu", "host", "-m", "1536M", "-smp", "1",
                "-nic", "none", "-no-reboot", "-display", "none", "-serial", "stdio",
                "-L", USR / "share/qemu", "-bios", USR / "share/seabios/bios-256k.bin",
                "-kernel", KERNEL, "-initrd", ramdisk,
                "-append", f"console=ttyS0 loglevel=3 panic=-1 scenario={scenario}",
                "-drive", f"file=nbd:unix:{address},if=virtio,format=raw,cache=writeback"]
        env = dict(os.environ, LD_LIBRARY_PATH=str(USR / "lib/x86_64-linux-gnu"))
        proc = sp.Popen(args, stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.STDOUT, env=env)

        def serial():
            for b in proc.stdout:
                disk.events.put(b.decode(errors="replace").strip())
            disk.events.put("GUEST_EXIT")

        console = threading.Thread(target=serial, daemon=True)
        console.start()
        transcript = []
        target = dict(after="ACK 8448", during="CUT_PENDING", space="SPACE_OK", recover="RECOVERED",
                      full="CUT_FULL", resume="REPAIRED")[scenario]
        deadline = time.monotonic()+60
        try:
            while True:
                line = disk.events.get(timeout=max(.1, deadline-time.monotonic()))
                transcript.append(line)
                if line.startswith(("FAIL", "ERROR", "UNEXPECTED", "GUEST_EXIT")):
                    raise RuntimeError("guest failed")
                if line == "ARM":
                    disk.armed = True
                    proc.stdin.write(b"\n")
                    proc.stdin.flush()
                if line == target:
                    break
        except Exception:
            print(transcript[-75:], file=sys.stderr, flush=True)
            raise
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
            disk.stopped.set()
            console.join(5)
            thread.join(5)
        require(not thread.is_alive() and proc.returncode == -9, "guest did not stop as expected")
        require(disk.flushes > 0, "no storage flush")
        if scenario == "during":
            require(disk.pending and disk.durable != disk.volatile, "no volatile data lost")
        evidence = dict(scenario=scenario, writes=disk.writes, flushes=disk.flushes, fua=disk.fuas,
                        pending_bytes=sum(n for _, n in disk.pending), events=transcript,
                        durable_sha256=hashlib.sha256(disk.durable).hexdigest())
        return disk.durable, evidence


def run(arm, scenario, trial):
    with TemporaryDirectory(prefix="vdb-recovery-") as directory:
        tmp = Path(directory)
        ramdisk = initrd(tmp, arm)
        path = tmp / "blank.img"
        with path.open("xb") as f:
            f.truncate(SIZE)
        sp.run(["mkfs.ext4", "-q", "-F", "-m", "0", "-b", "4096",
                "-E", "lazy_itable_init=0,lazy_journal_init=0", str(path)], check=True)
        first, fault = boot(tmp, ramdisk, path.read_bytes(), scenario)
        repair = None
        if scenario == "full":
            first, repair = boot(tmp, ramdisk, first, "resume")
            require(any(re.match(r"VERIFIED rows=\d+ tail=[1-9]", line)
                        for line in repair["events"]), "missing partial frame after power loss")
        _, replay = boot(tmp, ramdisk, first, "recover")
        checks = [(int(n), int(t)) for n, t in re.findall(r"VERIFIED rows=(\d+) tail=(\d+)",
                                                         "\n".join(replay["events"]))]
        require(len(checks) == 2 and checks[1] == (checks[0][0]+1, 0), checks)
        if scenario in ("after", "space", "full"):
            require(checks[0] == (8448, 0), checks)
        if scenario in ("space", "full"):
            require(any(l.startswith("ENOSPC") for l in fault["events"]), "disk did not fill")
        print(json.dumps(dict(arm=arm, trial=trial, kernel=KERNEL.name, fault=fault, repair=repair, recovery=replay)),
              flush=True)


if __name__ == "__main__":
    for trial in range(int(sys.argv[1])):
        for case in (sys.argv[2:] or ("after", "during", "space", "full")):
            for build in ("old", "new"):
                run(build, case, trial)
