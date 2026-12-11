"""Cut time-stamped views of the rim directly from local review media."""

import base64
from contextlib import contextmanager
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore


MAX_FRAMES = 8
MAX_SPAN = 5
MAX_QUEUE_CARDS = 5
MAX_QUEUE_GAP = 4
RELEASE_FRAMES = 9
MAX_RELEASE_RADIUS = 1.2
_decoders = BoundedSemaphore(2)
_base = re.compile(r"config in time_base: (\d+)/(\d+)")
_frame = re.compile(r"\bn:\s*(\d+)\s+pts:\s*(-?\d+).*?\bs:(\d+)x(\d+)")


class EvidenceUnreadable(ValueError):
    pass


class EvidenceBusy(RuntimeError):
    pass


def _sample_filter(times, duration):
    candidates = ["isnan(prev_t)"]
    for seconds in times:
        # Select both sides at ordinary camera rates. For sparse variable-rate
        # video, also keep the first frame crossing each requested point.
        target = f"{seconds:.6f}"
        candidates.extend((f"between(t,{seconds - .03:.6f},{seconds + .03:.6f})",
                           f"gte(t,{target})*lt(prev_t,{target})"))
    if times[-1] >= duration - .12:
        candidates.append(f"gte(t,{duration - .18:.6f})")
    return f"select='{'+'.join(candidates)}'"


def _sample_frames(decoded, times):
    return [(seconds, *min(decoded, key=lambda frame: (abs(frame[0] - seconds), frame[0]))) for seconds in times]


def _unique_sample_frames(decoded, times):
    return list({index: (seconds, pts, index)
                 for seconds, pts, index in _sample_frames(decoded, times)}.values())


def _rim_crop(x, y):
    return (
        "crop=w='max(2,trunc(min(iw*0.56,560)/2)*2)':"
        "h='max(2,trunc(min(ih*0.72,ow*1.05)/2)*2)':"
        f"x='min(max(iw*{x:.8f}-ow/2,0),iw-ow)':"
        f"y='min(max(ih*{y:.8f}-oh*0.58,0),ih-oh)'"
    )


def render_strip(media, duration, times, x, y):
    """Return timestamped rim crops from a single bounded decode."""
    filters = f"{_sample_filter(times, duration)},{_rim_crop(x, y)}"
    return _render_evidence(media, max(0, times[0] - .24), times[-1] + .22, filters,
                            lambda decoded: _sample_frames(decoded, times))


def render_release_evidence(media, duration, center, radius):
    """Return full frame context for browsing and consecutive native frames for refinement."""
    full_frame = "scale=w='min(960,iw)':h='min(960,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    if not radius:
        def neighbors(decoded):
            middle = min(range(len(decoded)), key=lambda i: abs(decoded[i][0] - center))
            begin = max(0, min(middle - RELEASE_FRAMES // 2, len(decoded) - RELEASE_FRAMES))
            return [(pts, pts, index) for pts, index in decoded[begin:begin + RELEASE_FRAMES]]

        return _render_evidence(media, max(0, center - .42), center + .42, full_frame, neighbors)

    start = max(0, center - radius)
    end = min(duration, center + radius)
    samples = [start + i * (end - start) / (RELEASE_FRAMES - 1) for i in range(RELEASE_FRAMES)]

    filters = f"{_sample_filter(samples, duration)},{full_frame}"
    return _render_evidence(media, max(0, start - .24), end + .22, filters,
                            lambda decoded: _unique_sample_frames(decoded, samples))


def render_queue_evidence(media, duration, cards, x, y):
    """Keep successful cards visible if another card needs retry."""
    rendered = []
    for key, release, outcome in cards:
        try:
            rendered.append({"key": key, **render_queue_card(media, duration, release, outcome, x, y)})
        except (EvidenceBusy, EvidenceUnreadable) as exc:
            rendered.append({"key": key, "error": str(exc)})
    return {"cards": rendered}


def render_queue_card(media, duration, release, outcome, x, y):
    """Read wide and rim thumbnails from separate branches of one short decode."""
    wide = [min(duration, max(0, release + offset)) for offset in (-.24, 0, .24)]
    center = release + 1.07 if outcome is None else outcome
    rim = [min(duration, max(0, center + offset)) for offset in (-.24, 0, .24, .48, .76)]
    wide_scale = "scale=w='min(480,iw)':h='min(480,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2"
    rim_scale = "scale=w='min(360,iw)':h=-2"
    branches = (
        "[0:v:0]split=2[wide_in][rim_in];"
        f"[wide_in]{_sample_filter(wide, duration)},{wide_scale},showinfo@wide[wide];"
        f"[rim_in]{_sample_filter(rim, duration)},{_rim_crop(x, y)},{rim_scale},showinfo@rim[rim]"
    )
    outputs = {"wide": wide, "rim": rim}

    def arguments(output):
        command = ["-filter_complex_threads", "1", "-filter_complex", branches]
        for name in outputs:
            command.extend(_jpeg_output(f"[{name}]", output / f"{name}-%03d.jpg"))
        return command

    start, stop = max(0, min(wide[0], rim[0]) - .24), max(wide[-1], rim[-1]) + .22
    with _decode_evidence(media, start, stop, arguments) as (output, log):
        rendered = {}
        for name, times in outputs.items():
            branch_log = "\n".join(line for line in log.splitlines() if f"[showinfo@{name} " in line)
            rendered[name] = _read_jpegs(output, branch_log, lambda decoded: _unique_sample_frames(decoded, times),
                                         prefix=f"{name}-")
        return rendered


def _render_evidence(media, start, stop, filters, choose_frames):
    def arguments(output):
        return ["-vf", f"{filters},showinfo", *_jpeg_output("0:v:0", output / "%03d.jpg")]

    with _decode_evidence(media, start, stop, arguments) as (output, log):
        return _read_jpegs(output, log, choose_frames)


def _jpeg_output(stream, destination):
    return ["-map", stream, "-an", "-fps_mode", "passthrough", "-frames:v", "192",
            "-c:v", "mjpeg", "-threads", "1", "-q:v", "3", str(destination)]


def _read_jpegs(output, log, choose_frames, prefix=""):
    base = _base.search(log)
    matches = _frame.findall(log)
    if not base or not matches:
        raise EvidenceUnreadable("No frame evidence could be read here. Use the main film.")
    ratio = int(base[1]) / int(base[2])
    decoded = [(int(pts) * ratio, int(index) + 1) for index, pts, _, _ in matches]
    frames = []
    for seconds, presentation, index in choose_frames(decoded):
        jpeg = (output / f"{prefix}{index:03d}.jpg").read_bytes()
        frames.append({"requested_seconds": seconds, "time_seconds": presentation,
                       "jpeg_base64": base64.b64encode(jpeg).decode("ascii")})
    return {"frames": frames, "width": int(matches[0][2]), "height": int(matches[0][3])}


@contextmanager
def _decode_evidence(media, start, stop, arguments):
    if not _decoders.acquire(timeout=.5):
        raise EvidenceBusy("The frame evidence reader is busy. Try again.")
    try:
        with TemporaryDirectory(prefix="outcome-evidence-") as work:
            output = Path(work)
            command = [
                "ffmpeg", "-hide_banner", "-nostdin", "-nostats", "-loglevel", "info", "-filter_threads", "1",
                "-copyts", "-start_at_zero", "-ss", f"{start:.6f}", "-t", f"{stop - start:.6f}",
                "-threads", "2", "-i", str(media), *arguments(output),
            ]
            run = subprocess.run(command, capture_output=True, text=True, check=True, timeout=6)
            yield output, run.stderr
    except FileNotFoundError as exc:
        if exc.filename == "ffmpeg":
            raise EvidenceBusy("Install ffmpeg to see frame evidence. You can use the main film.") from exc
        raise EvidenceUnreadable("The frame evidence could not be read. Use the main film.") from exc
    except (OSError, subprocess.CalledProcessError, subprocess.TimeoutExpired) as exc:
        raise EvidenceUnreadable("The frame evidence could not be read. Use the main film.") from exc
    finally:
        _decoders.release()
