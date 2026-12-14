"""Opt-in Windows pointer candidates for an isolated trajectory replay."""


def normalize_pixel(pixel, origin, extent):
    """Encode the center of a physical pixel in the 16-bit desktop range."""
    if not 1 <= extent <= 65536 or not origin <= pixel < origin + extent:
        raise ValueError("pixel outside representable virtual desktop")
    return ((2 * (pixel - origin) + 1) * 65536) // (2 * extent)


class PointerCandidate:
    def __init__(self, mode, read, set_position, inject):
        if mode not in ("W0", "W1", "W2", "W3"):
            raise ValueError("unknown Windows pointer candidate")
        self.mode = mode
        self.read = read
        self.set_position = set_position
        self.inject = inject
        self.position = None

    def begin(self):
        self.position = None

    def move(self, dx, dy, *, virtual, clip, external_base=None):
        """Return the target and native admission status, without retrying."""
        if self.mode == "W3":
            return None, self.inject(dx, dy, 0x0001)
        if self.mode == "W0":
            x, y = self.read()
            target = x + dx, y + dy
            return target, self.set_position(*target)
        base = external_base if external_base is not None else self.position
        x, y = self.read() if base is None else base
        left, top, right, bottom = virtual
        if clip is not None:
            left, top = max(left, clip[0]), max(top, clip[1])
            right, bottom = min(right, clip[2]), min(bottom, clip[3])
        if left >= right or top >= bottom:
            raise ValueError("empty pointer bounds")
        target = min(max(x + dx, left), right - 1), min(max(y + dy, top), bottom - 1)
        if self.mode == "W1":
            result = self.set_position(*target)
        else:
            vx, vy, vr, vb = virtual
            result = self.inject(
                normalize_pixel(target[0], vx, vr - vx),
                normalize_pixel(target[1], vy, vb - vy),
                0x0001 | 0x4000 | 0x8000,
            )
        self.position = target if result[0] else None
        return target, result


class OwnedAbsolutePointer:
    def __init__(self, api):
        self.api = api
        self.submission = None
        self.executor = PointerCandidate("W2", api.get_cursor_pos, api.set_cursor_pos, self._inject)
        self.submission_unconfirmed = False

    def _inject(self, x, y, flags):
        result = self.api.inject_motion(x, y, flags)
        self.submission = (x, y, flags, *result)
        return result

    def begin(self):
        self.cancel()
        if self.submission_unconfirmed:
            return
        origin = self.api.get_cursor_pos()
        self.geometry = self.api.environment(origin)
        if self.geometry["dpi"] == "per_monitor":
            self.executor.position = origin

    def cancel(self):
        self.executor.begin()

    def move(self, dx, dy, trace=None):
        self.submission = None
        pos = self.api.get_cursor_pos()
        post = pos
        target = None
        reason = "confirmed"
        if self.executor.position is None:
            reason = "inactive"
        elif pos != self.executor.position:
            reason = "coordinate_changed"
        elif self.api.environment(pos) != self.geometry:
            reason = "geometry_changed"
        else:
            left, top, right, bottom = self.geometry["monitor"] or (0, 0, 0, 0)
            if not (left <= pos[0] + dx < right and top <= pos[1] + dy < bottom):
                reason = "monitor_boundary"
            else:
                target, (accepted, _) = self.executor.move(
                    dx, dy, virtual=self.geometry["virtual"], clip=self.geometry["clip"],
                )
                post = self.api.get_cursor_pos()
                if not accepted:
                    reason = "native_rejected"
                elif post != target:
                    self.submission_unconfirmed = True
                    reason = "submission_unconfirmed"
        if reason != "confirmed":
            self.cancel()
        if trace is not None:
            trace(reason=reason, pre=pos, target=target, post=post, submission=self.submission)
        return reason == "confirmed"
