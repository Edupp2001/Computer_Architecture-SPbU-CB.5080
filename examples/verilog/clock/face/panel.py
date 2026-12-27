#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "windows-curses; sys_platform == 'win32'",
# ]
# ///
"""Пульт часов: curses + два named pipe

cmd.fifo  ->  vvp / Vclock (команды T/R/H/M/Q)
disp.fifo <-  vvp / Vclock ("S <6 hex-масок сегментов>")

curses_portable: stdlib на Unix, пакет windows-curses на Windows.
"""

import argparse
import curses
import os
import sys
import time
import secrets
import shutil
import subprocess
from pathlib import Path

# seg[0]=a, 1=b, 2=c, 3=d, 4=e, 5=f, 6=g
SEG_ORDER = "abcdefg"


def glyph(mask):
    """Одна цифра 5x5 символов по маске сегментов."""
    lit = {name: bool(mask & (1 << i)) for i, name in enumerate(SEG_ORDER)}
    a, b, c, d = (lit[x] for x in ("a", "b", "c", "d"))
    e, f, g = (lit[x] for x in ("e", "f", "g"))
    return [
        " " + ("---" if a else "   ") + " ",
        ("|" if f else " ") + "   " + ("|" if b else " "),
        " " + ("---" if g else "   ") + " ",
        ("|" if e else " ") + "   " + ("|" if c else " "),
        " " + ("---" if d else "   ") + " ",
    ]


def draw(stdscr, masks, auto, period, help_on, alarm, enabled, buzzer, challenge, typed):
    height, width = stdscr.getmaxyx()

    def put(y, x, text):
        if 0 <= y < height and 0 <= x < width:
            try:
                stdscr.addnstr(y, x, text, width - x - 1)
            except curses.error:
                pass

    stdscr.clear()
    put(0, 1, "BCD CLOCK  -  Icarus / Verilator + named pipes")

    digits = [glyph(m) for m in masks]
    for row in range(5):
        line = ""
        for i in range(6):
            if i in (2, 4):                      # разделители HH:MM:SS
                line += (":" if row in (1, 3) else " ") + " "
            line += digits[i][row] + " "
        put(2 + row, 2, line)

    state = "auto tick: %s  period: %.2fs" % ("ON " if auto else "OFF", period)
    put(8, 1, state)
    put(9, 1, "Clock: h/H hour +/- | m/M min +/- | s/S sec +/-")
    put(10, 1, f"Alarm {alarm[:2]}:{alarm[2:4]}:{alarm[4:]} {'ON' if enabled else 'OFF'}")
    put(11, 1, "Alarm: j/J hour +/- | k/K min +/- | l/L sec +/- | a toggle")
    put(12, 1, "q quit | r reset | p auto | space step | ? help")
    if challenge:
        put(14, 1, "ALARM! Type this code exactly: " + challenge)
        put(15, 1, "Input: " + typed + "  (Backspace to correct)")
    elif help_on:
        put(14, 1, "Uppercase (Shift) decreases a field; lowercase increases it.")
    stdscr.refresh()


def run(stdscr, args):
    stdscr.nodelay(True)
    stdscr.timeout(0)
    try:
        curses.curs_set(0)
    except curses.error:
        pass

    cmd_fd = os.open(args.cmd, os.O_WRONLY)              # ждёт reader (vvp)
    # O_RDWR, чтобы не ловить EOF, когда vvp закрывает кадр после записи.
    disp_fd = os.open(args.disp, os.O_RDWR | os.O_NONBLOCK)

    def send(cmd):
        os.write(cmd_fd, (cmd + "\n").encode("ascii"))

    masks = [0] * 6
    buffer = ""
    auto = not args.no_auto
    period = args.period
    next_tick = time.monotonic() + period
    help_on = False
    dirty = True

    alarm, enabled, buzzer = "000000", False, False
    challenge = typed = ""
    player = None
    next_sound = 0.0
    audio = shutil.which("paplay") or shutil.which("aplay")
    sound = str(Path(__file__).with_name("alarm.wav"))
    commands = {"h":"H", "H":"HD", "m":"M", "M":"MD", "s":"S", "S":"SD",
                "j":"J", "J":"JD", "k":"K", "K":"KD", "l":"L", "L":"LD", "a":"A"}

    def stop_sound():
        nonlocal player
        if player is not None:
            if player.poll() is None:
                player.terminate()
                try:
                    player.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    player.kill()
                    player.wait()
            player = None
    send("R")  # сбросить X-состояние регистров DUT

    try:
        while True:
            now = time.monotonic()
            if auto and now >= next_tick:
                send("T")
                next_tick = now + period

            ch = stdscr.getch()
            if ch != -1:
                key = chr(ch) if 0 <= ch < 256 else ""
                if challenge:
                    if ch in (curses.KEY_BACKSPACE, 127, 8):
                        typed = typed[:-1]
                    elif key and key in "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789":
                        typed += key
                        if typed == challenge:
                            challenge = typed = ""
                            stop_sound()
                        elif len(typed) >= len(challenge):
                            typed = ""
                    dirty = True
                elif key == "q":
                    send("Q")
                    break
                elif key == "r":
                    send("R")
                elif key in commands:
                    send(commands[key])
                elif key == "p":
                    auto = not auto
                    next_tick = now + period
                    dirty = True
                elif ch == ord(" "):
                    send("T")
                elif key == "?":
                    help_on = not help_on
                    dirty = True

            try:
                data = os.read(disp_fd, 65536)
            except BlockingIOError:
                data = b""

            if data:
                buffer += data.decode("ascii", "replace")
                while "\n" in buffer:
                    line, buffer = buffer.split("\n", 1)
                    parts = line.split()
                    if len(parts) == 12 and parts[0] == "S" and parts[7] == "B" and parts[9] == "A":
                        try:
                            frame = [int(x, 16) for x in parts[1:7]]
                        except ValueError:
                            continue
                        new_buzzer = parts[8] == "1"
                        new_alarm = parts[10]
                        new_enabled = parts[11] == "1"
                        if new_buzzer and not buzzer and not challenge:
                            challenge = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(8))
                            typed = ""
                            next_sound = 0.0
                            dirty = True
                        if (new_alarm, new_enabled, new_buzzer) != (alarm, enabled, buzzer):
                            alarm, enabled, buzzer = new_alarm, new_enabled, new_buzzer
                            dirty = True
                        if frame != masks:
                            masks = frame
                            dirty = True

            if challenge and now >= next_sound:
                if player is None or player.poll() is not None:
                    if audio:
                        try:
                            player = subprocess.Popen([audio, sound], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                        except OSError:
                            audio = None
                    if not audio or (player is not None and player.poll() not in (None, 0)):
                        curses.beep()
                    next_sound = now + 0.4
            if dirty:
                draw(stdscr, masks, auto, period, help_on, alarm, enabled, buzzer, challenge, typed)
                dirty = False

            time.sleep(0.02)
    finally:
        stop_sound()
        os.close(cmd_fd)
        os.close(disp_fd)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cmd", default="cmd.fifo")
    parser.add_argument("--disp", default="disp.fifo")
    parser.add_argument("--period", type=float, default=1.0,
                        help="период автоматического такта, секунды")
    parser.add_argument("--no-auto", action="store_true",
                        help="не тикать автоматически, только по пробелу")
    args = parser.parse_args()

    try:
        curses.wrapper(lambda stdscr: run(stdscr, args))
    except FileNotFoundError as exc:
        print("panel: нет FIFO (%s). Запустите run.sh или создайте их." % exc,
              file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
