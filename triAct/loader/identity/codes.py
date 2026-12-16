"""Canonical 12.277 mm QR labels and independent native-pixel decoding."""

import binascii
import hashlib
import re
import secrets
from pathlib import Path
import cv2
import numpy as np

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
MODULE_MM = 25.4 / 600 * 10
SIDE_MM = 29 * MODULE_MM


class Refused(ValueError):
    pass


def require(ok, message):
    if not ok:
        raise Refused(message)


def payload(uid):
    require(
        isinstance(uid, str) and len(uid) == 8 and all(c in ALPHABET for c in uid),
        "Expected eight Crockford base32 slide UID characters",
    )
    text = "T1-" + uid
    return f"{text}-{binascii.crc_hqx(text.encode('ascii'),0xffff):04X}"


def parse(text):
    require(
        isinstance(text, str) and re.fullmatch(r"T1-[0-9A-Z]{8}-[0-9A-F]{4}", text),
        "Unrecognized slide label namespace",
    )
    uid = text[3:11]
    require(payload(uid) == text, "Slide token checksum disagrees")
    return uid


def new_uid():
    return "".join(secrets.choice(ALPHABET) for _ in range(8))


def matrix(uid):
    p = cv2.QRCodeEncoder_Params()
    p.version = 1
    p.mode = cv2.QRCodeEncoder_MODE_ALPHANUMERIC
    p.correction_level = cv2.QRCodeEncoder_CORRECT_LEVEL_M
    im = cv2.QRCodeEncoder_create(p).encode(payload(uid))
    y, x = np.where(im < 128)
    inner = im[y.min() : y.max() + 1, x.min() : x.max() + 1]
    require(inner.shape == (21, 21), "Unexpected QR encoder layout")
    return np.pad(inner, 4, constant_values=255)


def sheet(dest, uids):
    require(
        len(uids) > 0 and len(uids) == len(set(uids)), "Physical slide label UIDs must be unique"
    )
    dest = Path(dest)
    dest.mkdir(exist_ok=True, parents=True)
    rows = []
    for i, uid in enumerate(uids):
        grid = matrix(uid)
        xy = np.argwhere(grid == 0)
        # Per-label SVG sets physical dimensions for direct glass marking or qualified film stock.
        paths = "".join(f"M{x} {y}h1v1h-1z" for y, x in xy)
        svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{SIDE_MM:.6f}mm" height="{SIDE_MM:.6f}mm" viewBox="0 0 29 29"><rect width="29" height="29" fill="white"/><path d="{paths}"/></svg>\n'
        path = dest / (uid + ".svg")
        path.write_text(svg)
        rows.append(
            dict(
                uid=uid,
                encoded=payload(uid),
                symbol_svg=path.name,
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
        )
    return rows


def decode(pixels, bits, window, *, min_module=3.5, registration=None):
    require(
        pixels.ndim == 2
        and pixels.dtype.kind == "u"
        and bits in (8, 10, 12, 14, 16)
        and pixels.max() < (1 << bits),
        "Expected unpacked native monochrome or Bayer pixels",
    )
    # Keep the complete sensor field for ambiguity detection. Rescale native counts monotonically.
    low, high = np.percentile(pixels, [0.5, 99.5])
    require(high - low >= 0.10 * ((1 << bits) - 1), "Insufficient native label contrast")
    gray = np.asarray(
        np.clip((pixels.astype(np.float32) - low) * (255 / (high - low)), 0, 255), dtype=np.uint8
    )
    det = cv2.QRCodeDetector()
    # The detector reports undecodable candidates too. A second candidate has no authority to be ignored.
    candidates = []

    def collect(view, inv=None):
        found, quads = det.detectMulti(view)
        if found:
            for quad in quads:
                src = quad if inv is None else cv2.transform(quad[None], inv)[0]
                center = src.mean(axis=0)
                match = next(
                    (
                        i
                        for i, (p, t, code) in enumerate(candidates)
                        if np.linalg.norm(center - p.mean(axis=0))
                        < 0.15 * np.linalg.norm(p[0] - p[1])
                    ),
                    None,
                )
                text, straight = det.decode(view, quad[None])
                if match is None:
                    candidates.append((src, text, straight))
                elif text:
                    require(
                        not candidates[match][1] or candidates[match][1] == text,
                        "Overlapping contradictory symbols",
                    )
                    candidates[match] = (src, text, straight)

    collect(gray)
    if registration is not None:
        # An affine view of the entire native sensor undoes oblique presentation. All
        # original pixels remain eligible for ambiguity detection; the surveyed corners
        # provide only orientation/scale, never a candidate payload or a cropped search ROI.
        r = np.float32(registration)
        edge = np.linalg.norm(r - np.roll(r, 1, axis=0), axis=1).min()
        affine = cv2.getAffineTransform(r[[0, 1, 3]], np.float32([[0, 0], [edge, 0], [0, edge]]))
        height, width = gray.shape
        bound = cv2.transform(
            np.float32([[[0, 0], [width, 0], [width, height], [0, height]]]), affine
        )[0]
        dims = np.ceil(bound.max(0) - bound.min(0)).astype(int) + 4
        require(
            min(dims) > 0 and max(dims) <= 4 * max(width, height), "Invalid registration projection"
        )
        affine[:, 2] += 2 - bound.min(0)
        view = cv2.warpAffine(gray, affine, tuple(dims), borderValue=160)
        collect(view, cv2.invertAffineTransform(affine))
    require(len(candidates) == 1, "Expected one unambiguous QR candidate in the native field")
    quad, text, straight = candidates[0]
    uid = parse(text)
    require(
        straight is not None and straight.shape == (21, 21),
        "Only the qualified 21×21 slide layout is accepted",
    )
    width, height = pixels.shape[1], pixels.shape[0]
    center = quad.mean(0)
    require(
        window[0] <= center[0] / width <= window[2]
        and window[1] <= center[1] / height <= window[3],
        "Decoded label is outside the calibrated stage window",
    )
    edges = np.linalg.norm(quad - np.roll(quad, 1, axis=0), axis=1)
    # A sheared module can have long edges while its resolvable width is small.
    # Find the minimum altitude to an opposite endpoint over all 441 projected cells.
    coordinates = np.float32([[0, 0], [21, 0], [21, 21], [0, 21]])
    to_sensor = cv2.getPerspectiveTransform(coordinates, quad)
    y, x = np.mgrid[:22, :22]
    lattice = cv2.perspectiveTransform(np.stack((x, y), axis=-1).astype(np.float32), to_sensor)
    cell = np.stack(
        [lattice[:-1, :-1], lattice[:-1, 1:], lattice[1:, 1:], lattice[1:, :-1]], axis=2
    )
    direction = np.roll(cell, -1, axis=2) - cell
    pitch = float("inf")
    for shift in (-2, -3):
        opposite = np.roll(cell, shift, axis=2) - cell
        cross = np.abs(direction[..., 0] * opposite[..., 1] - direction[..., 1] * opposite[..., 0])
        pitch = min(pitch, float((cross / np.linalg.norm(direction, axis=-1)).min()))
    require(
        pitch >= min_module and edges.max() / edges.min() < 2.4,
        "Label sampling or foreshortening exceeds the qualified envelope",
    )
    # Warp actual image into modules, then compare every module and the surrounding quiet zone.
    corners = np.float32([[32, 32], [200, 32], [200, 200], [32, 200]])
    H = cv2.getPerspectiveTransform(quad, corners)
    warp = cv2.warpPerspective(gray, H, (232, 232), borderValue=0)
    cells = np.median(warp.reshape(29, 8, 29, 8)[:, 2:6, :, 2:6], axis=(1, 3))
    expected = matrix(uid) > 0
    inner = np.s_[4:-4, 4:-4]
    black = cells[inner][~expected[inner]]
    white = cells[inner][expected[inner]]
    dark = float(np.percentile(black, 95))
    light = float(np.percentile(white, 5))
    native_modulation = (light - dark) / 255.0 * (high - low) / ((1 << bits) - 1)
    require(
        light - dark >= 70 and native_modulation >= 0.12,
        "Unreadable print, glare or optical contrast",
    )
    classification = cells > (light + dark) / 2
    quiet = np.ones((29, 29), bool)
    quiet[inner] = False
    errors = int(np.sum(classification[inner] != expected[inner]))
    require(
        errors <= 3 and np.all(classification[quiet]),
        "Canonical module pattern or four-module white quiet zone failed",
    )
    return dict(
        slide_uid=uid,
        payload=text,
        corners_px=quad.tolist(),
        center_px=center.tolist(),
        min_pixels_per_module=pitch,
        normalized_contrast=(light - dark) / 255.0,
        native_modulation=float(native_modulation),
        module_errors=errors,
    )
