"""Rotate image-edge coordinates, never the 16-bit measurement raster."""
from dataclasses import dataclass, field
import math

import numpy as np

from wb.geometry import Affine, Rect


def angle_of(transform: Affine) -> float:
    c, s = transform.matrix[:2, 0]
    return round(math.degrees(math.atan2(s, c)), 10)


@dataclass(frozen=True)
class RoiFrame:
    raw_shape: tuple[int, int]
    degrees: float = 0
    frame_id: str = 'RAW'
    transform: Affine = field(init=False, repr=False)
    to_raw: Affine = field(init=False, repr=False)
    width: int = field(init=False)
    height: int = field(init=False)

    def __post_init__(self):
        h, w = self.raw_shape
        turn = Affine.rotation_about((0, 0), self.degrees, self.frame_id, 'QUANT_ROI')
        corners = turn.apply(Rect(0, 0, w, h).corners())
        x, y = corners.min(axis=0)
        width, height = np.ceil(np.ptp(corners, axis=0)).astype(int)
        forward = Affine.translation(-x, -y, turn.to_frame_id, turn.to_frame_id) @ turn
        object.__setattr__(self, 'transform', forward)
        object.__setattr__(self, 'to_raw', forward.inverse())
        object.__setattr__(self, 'width', int(width))
        object.__setattr__(self, 'height', int(height))

    def y_limits(self, x: int, width: int, height: int) -> tuple[int, int]:
        """Integer top edges keeping all four ROI corners inside the RAW image."""
        lo, hi = 0, self.height - height
        for (a, b, c), length in zip(self.to_raw.matrix[:2], reversed(self.raw_shape)):
            shifts = [a * dx + b * dy + c for dx in (x, x + width) for dy in (0, height)]
            left, right = -min(shifts), length - max(shifts)
            if b != 0:
                lower, upper = sorted((left / b, right / b))
                if left > right:
                    return 1, 0
                lo, hi = max(lo, lower), min(hi, upper)
            elif left > 1e-8 or right < -1e-8:
                return 1, 0
        return math.ceil(lo - 1e-8), math.floor(hi + 1e-8)

    def pixels(self, raw: np.ndarray, x: int, y: int, w: int, h: int) -> np.ndarray:
        if not self.degrees:
            return raw[y:y+h, x:x+w]
        corners = self.to_raw.apply(Rect(x, y, x+w, y+h).corners())
        x0, y0 = np.maximum(0, np.floor(corners.min(axis=0)).astype(int))
        x1, y1 = np.minimum(raw.shape[::-1], np.ceil(corners.max(axis=0)).astype(int))
        sub = raw[y0:y1, x0:x1]
        if self.degrees % 90 == 0:
            return sub
        # Count each original pixel at most once. A fractional turn can change
        # the number of centers inside a box, so use the actual band count.
        yy, xx = np.ogrid[y0:y1, x0:x1]
        (a, b, c), (d, e, f) = self.transform.matrix[:2]
        rx = a*(xx+.5) + b*(yy+.5) + c
        ry = d*(xx+.5) + e*(yy+.5) + f
        return sub[(rx >= x) & (rx < x+w) & (ry >= y) & (ry < y+h)]

    def view_info(self, visible_degrees: float) -> dict:
        info: dict = dict(width=self.width, height=self.height)
        if self.degrees or visible_degrees:
            view = RoiFrame(self.raw_shape, visible_degrees, self.frame_id)
            raw_h, raw_w = self.raw_shape
            info['view'] = dict(width=view.width, height=view.height, raw_width=raw_w, raw_height=raw_h,
                                raw_matrix=view.transform.matrix.tolist(),
                                roi_matrix=(view.transform @ self.to_raw).matrix.tolist(),
                                rotation_deg=visible_degrees)
        return info
