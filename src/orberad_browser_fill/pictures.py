"""The pictures of a fill: at most 3 MB each and 40 a fill, the oldest `step` pictures dropped
first. A mixin of `store.Store`."""

from __future__ import annotations

import io
import os
import stat
from pathlib import Path

from orberad_browser_fill.record import (
    FillError,
    _append_event,
    atomic_bytes,
)

SHOT_KINDS = ("step", "needs_you", "review")
MAX_SHOTS, MAX_SHOT_BYTES = 40, 3_000_000


class Pictures:
    def add_shot(self, fid: str, png: bytes, kind: str) -> int:
        """Store `shots/NNN.png`; over 3 MB it is re-encoded once, else dropped; at 40 pictures
        only the oldest `step` ones give way, and with none the new one is refused. Returns its
        number, 0 when dropped."""
        if kind not in SHOT_KINDS:
            raise FillError(400, "bad_request", "unknown picture kind")
        data = bytes(png)
        with self._flock(fid):
            fill = self.load(fid)
            now = self._now()
            if len(data) > MAX_SHOT_BYTES:
                smaller = _reencode(data)
                if smaller is None or len(smaller) > MAX_SHOT_BYTES:
                    return self._dropped(fill, "picture dropped: larger than 3 MB", now)
                data = smaller
            shots = list(fill.get("shots") or [])
            n = max([int(s.get("n") or 0) for s in shots] + [0]) + 1
            need = len(shots) - (MAX_SHOTS - 1)
            if need > 0:
                old = sorted((s for s in shots if s.get("kind") == "step"), key=lambda s: s["n"])
                if len(old) < need:
                    return self._dropped(fill, "picture dropped: too many pictures", now)
                gone = {s["n"] for s in old[:need]}
                for number in gone:
                    (self.shot_dir(fid) / f"{number:03d}.png").unlink(missing_ok=True)
                shots = [s for s in shots if s["n"] not in gone]
            w, h = png_size(data)
            atomic_bytes(self.shot_dir(fid) / f"{n:03d}.png", data)
            shots.append({"n": n, "at": now, "kind": kind, "bytes": len(data), "w": w, "h": h})
            fill.update(shots=shots, updated=now)
            self._write(fill)
            return n

    def _dropped(self, fill: dict, why: str, now: float) -> int:
        _append_event(fill, "shot", why, now)
        fill["updated"] = now
        self._write(fill)
        return 0

    def shot_path(self, fid: str, n: object) -> Path:
        """The regular (never a link) picture file; 404 when it is not there."""
        missing = FillError(404, "not_found", "There is no such picture.")
        if isinstance(n, str) and n.isdigit() and len(n) <= 3:
            n = int(n)
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= 999:
            raise missing
        path = self.shot_dir(fid) / f"{n:03d}.png"
        try:
            found = os.lstat(path)
        except OSError:
            raise missing from None
        if not stat.S_ISREG(found.st_mode):
            raise missing
        return path


def _reencode(png: bytes) -> bytes | None:
    """Re-encode at 0.75 scale when Pillow is available; None means drop the picture."""
    try:
        from PIL import Image

        img = Image.open(io.BytesIO(png))
        w, h = img.size
        buf = io.BytesIO()
        img.resize((max(1, int(w * 0.75)), max(1, int(h * 0.75)))).save(buf, format="PNG")
        return buf.getvalue()
    except Exception:  # no Pillow, or not a picture it reads
        return None


def png_size(data: bytes) -> tuple[int, int]:
    if len(data) >= 24 and data[:8] == b"\x89PNG\r\n\x1a\n" and data[12:16] == b"IHDR":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    return 0, 0
