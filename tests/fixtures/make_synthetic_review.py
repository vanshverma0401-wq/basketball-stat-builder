"""Draw the original, no-footage portrait fixture for the browser acceptance."""

import argparse
from pathlib import Path
import subprocess


WIDTH, HEIGHT, FPS, SECONDS = 288, 512, 24, 7
RIM_X, RIM_Y = 144, 224
BALL_COLOR = bytes((197, 102, 42))


def rectangle(frame, left, top, right, bottom, rgb):
    row = bytes(rgb) * (right - left)
    for y in range(top, bottom):
        start = (y * WIDTH + left) * 3
        frame[start:start + len(row)] = row


def line(frame, x1, y1, x2, y2, rgb):
    steps = max(abs(x2 - x1), abs(y2 - y1))
    for step in range(steps + 1):
        x = round(x1 + (x2 - x1) * step / steps)
        y = round(y1 + (y2 - y1) * step / steps)
        rectangle(frame, x, y, x + 2, y + 2, rgb)


def draw_court():
    frame = bytearray(bytes((37, 53, 63)) * WIDTH * HEIGHT)
    rectangle(frame, 0, 376, WIDTH, HEIGHT, (74, 89, 89))
    rectangle(frame, 0, 376, WIDTH, 380, (130, 146, 143))
    rectangle(frame, 94, 171, 197, 216, (239, 242, 230))
    rectangle(frame, 97, 174, 194, 213, (65, 83, 93))
    rectangle(frame, 130, 193, 160, 215, (204, 219, 219))
    rectangle(frame, 132, 195, 158, 213, (65, 83, 93))
    for x in (123, 131, 139, 147, 155, 163):
        line(frame, x, 225, 137 + (x - 123) // 3, 245, (186, 202, 202))
    rectangle(frame, 120, 222, 168, 226, (235, 147, 92))
    return frame


def ball_position(frame_index):
    """Synthetic made release at 2 s and uncued miss release at 5 s."""
    if 2 * FPS <= frame_index <= 3 * FPS + 4:
        progress = (frame_index - 2 * FPS) / 20
        if progress <= 1:
            return 72 + 72 * progress, 239 - 15 * progress - 155 * progress * (1 - progress)
        return RIM_X + 8 * (progress - 1), RIM_Y + 110 * (progress - 1)
    if 5 * FPS <= frame_index <= 6 * FPS + 4:
        progress = (frame_index - 5 * FPS) / 20
        return 188 + 42 * progress, 239 - 15 * progress - 110 * progress * (1 - progress)
    return None


def draw_ball(frame, center):
    x, y = map(round, center)
    radius = 6
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            if dx * dx + dy * dy <= radius * radius:
                start = ((y + dy) * WIDTH + x + dx) * 3
                frame[start:start + 3] = BALL_COLOR


def generate(output):
    command = [
        "ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-n",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{WIDTH}x{HEIGHT}",
        "-r", str(FPS), "-i", "pipe:0", "-an", "-map_metadata", "-1",
        "-c:v", "libx264", "-crf", "16", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart", str(output),
    ]
    court = draw_court()
    with subprocess.Popen(command, stdin=subprocess.PIPE) as encoder:
        for index in range(SECONDS * FPS):
            frame = court.copy()
            center = ball_position(index)
            if center is not None:
                draw_ball(frame, center)
            encoder.stdin.write(frame)
        encoder.stdin.close()
        if encoder.wait():
            raise SystemExit("FFmpeg could not encode the synthetic review fixture.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "output", nargs="?", type=Path,
        default=Path(__file__).with_name("synthetic-portrait-review.mp4"),
    )
    generate(parser.parse_args().output)
