#!/usr/bin/env python3
"""Headless-проверка Verilator через общие FIFO."""

import os
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.dirname(HERE)
SIM = os.path.join(HERE, "obj_dir", "Vclock")
CMD = os.path.join(COMMON, "verilator_test_cmd.fifo")
DISP = os.path.join(COMMON, "verilator_test_disp.fifo")
SRCS = ["interface.sv", "bcd_alu.sv", "seg7_enc.sv",
        "clock_core.sv", "tb_clock.sv"]

SEG = {0: 0x3F, 1: 0x06, 2: 0x5B, 3: 0x4F, 4: 0x66,
       5: 0x6D, 6: 0x7D, 7: 0x07, 8: 0x7F, 9: 0x6F}


def expected(hh, mm, ss):
    vals = [hh // 10, hh % 10, mm // 10, mm % 10, ss // 10, ss % 10]
    return [SEG[v] for v in vals]


def main():
    if not os.path.exists(SIM):
        subprocess.run(
            ["verilator", "--binary", "--timing", "-Wno-fatal",
             "-Wno-TIMESCALEMOD", "--top", "tb_clock", "-o", "Vclock"] + SRCS,
            cwd=HERE, check=True)

    for path in (CMD, DISP):
        if os.path.exists(path):
            os.unlink(path)
        os.mkfifo(path)

    sim = subprocess.Popen(
        [SIM, "+CMD=" + CMD, "+DISP=" + DISP],
        cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    cmd_fd = os.open(CMD, os.O_WRONLY)
    disp_fd = os.open(DISP, os.O_RDWR | os.O_NONBLOCK)
    buffer = ""

    def send(code):
        os.write(cmd_fd, (code + "\n").encode("ascii"))

    def wait_frame(hh, mm, ss, timeout=3.0, buzzer=0, alarm=None):
        nonlocal buffer
        want = expected(hh, mm, ss)
        deadline = time.monotonic() + timeout
        seen = []
        while time.monotonic() < deadline:
            try:
                data = os.read(disp_fd, 65536)
            except BlockingIOError:
                data = b""
            if data:
                buffer += data.decode("ascii", "replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    if not line.startswith("S "):
                        continue
                    parts = line.split()[1:]
                    if len(parts) != 11 or parts[6] != "B" or parts[8] != "A" or any("x" in p.lower() for p in parts[:6]):
                        continue
                    frame = [int(x, 16) for x in parts[:6]]
                    if frame == want and parts[7] == str(buzzer) and (alarm is None or tuple(parts[9:11]) == alarm):
                        return
                    seen.append(line)
            time.sleep(0.005)
        raise AssertionError("ожидался %02d:%02d:%02d, кадры: %s" %
                             (hh, mm, ss, seen[-4:]))

    try:
        send("R")
        wait_frame(0, 0, 0)

        for _ in range(59):
            send("T")
        wait_frame(0, 0, 59)

        send("T")
        wait_frame(0, 1, 0)

        send("H")
        wait_frame(1, 1, 0)

        send("M")
        wait_frame(1, 2, 0)

        # Полный оборот суток: настройка + ход времени + переход 23->00.
        send("R")
        wait_frame(0, 0, 0)
        for _ in range(23):
            send("H")
        wait_frame(23, 0, 0)
        for _ in range(59):
            send("M")
        wait_frame(23, 59, 0)
        for _ in range(59):
            send("T")
        wait_frame(23, 59, 59)
        send("T")
        wait_frame(0, 0, 0)

        send("R")
        wait_frame(0, 0, 0, alarm=("000000", "0"))
        send("K")
        wait_frame(0, 0, 0, alarm=("000100", "0"))
        send("A")
        wait_frame(0, 0, 0, alarm=("000100", "1"))
        for _ in range(60):
            send("T")
        wait_frame(0, 1, 0, buzzer=1)
        send("T")
        wait_frame(0, 1, 1)
        send("A")
        wait_frame(0, 1, 1, alarm=("000100", "0"))
        send("J")
        wait_frame(0, 1, 1, alarm=("010100", "0"))
        send("R")
        wait_frame(0, 0, 0)
        send("HD")
        wait_frame(23, 0, 0)
        send("MD")
        wait_frame(23, 59, 0)
        send("SD")
        wait_frame(23, 59, 59)
        send("S")
        wait_frame(23, 59, 0)
        send("JD")
        wait_frame(23, 59, 0, alarm=("230000", "0"))
        send("KD")
        wait_frame(23, 59, 0, alarm=("235900", "0"))
        send("LD")
        wait_frame(23, 59, 0, alarm=("235959", "0"))
        send("L")
        wait_frame(23, 59, 0, alarm=("235900", "0"))
        send("R")
        wait_frame(0, 0, 0)
        send("L")
        wait_frame(0, 0, 0, alarm=("000001", "0"))
        send("A")
        wait_frame(0, 0, 0, alarm=("000001", "1"))
        send("T")
        wait_frame(0, 0, 1, buzzer=1)
        print("alarm selftest: OK")

        print("verilator selftest: OK (reset / carry / H+ / M+ / 23:59:59 wrap)")
    finally:
        send("Q")
        try:
            out, _ = sim.communicate(timeout=3)
        except subprocess.TimeoutExpired:
            sim.kill()
            out, _ = sim.communicate()
        os.close(cmd_fd)
        os.close(disp_fd)
        for path in (CMD, DISP):
            if os.path.exists(path):
                os.unlink(path)
        if sim.returncode != 0:
            print("simulator output:\n" + out, file=sys.stderr)
            sys.exit(1)


if __name__ == "__main__":
    main()
