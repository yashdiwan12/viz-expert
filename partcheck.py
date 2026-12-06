"""partcheck - decide which CAD parts are physically present in a real photo.

Inputs (one "case"): a real photo, the CAD render, a part-ID mask rendered from
the same CAD view and a JSON that maps mask pixel values to part names.

Per part, two colour-independent cues are measured around the part's mask region:
  * structure - does the photo's gradient map correlate with the CAD render's
                (hex outlines, washer rims) within a small alignment window?
  * texture   - is there bolt-like detail inside, or just flat surface?
A part is PRESENT when both cues are strong, ABSENT when either is clearly
missing, UNCERTAIN in between, and NOT_VERIFIABLE when the CAD view shows too
few pixels of it to judge (occluded or tiny).

usage: python partcheck.py CASE_DIR [--real PHOTO] [--out DIR]
"""
import argparse
import csv
import fnmatch
import json
import os
import re
import sys
from dataclasses import asdict, dataclass

import cv2
import numpy as np

# Pipeline runs on a copy scaled to this long side so thresholds transfer
# between photos of different native resolution.
WORK_LONG_SIDE = 2000
MIN_AREA = 500            # native px below which a part is NOT_VERIFIABLE
LOW_CONF_AREA = 2500      # native px below which a verdict is low confidence
STRUCTURAL_FRAC = 0.02    # parts bigger than this share of the frame are panels
GLOBAL_RADIUS = 60        # work px searched when centring the CAD on the photo
LOCAL_RADIUS = 10         # work px of per-part alignment search (wider only finds noise)
# Thresholds were set by looking at the five supplied photos: treat as a starting point.
NCC_ABSENT, NCC_PRESENT = 0.05, 0.18   # gradient correlation with the CAD render
TEX_ABSENT, TEX_PRESENT = 0.50, 0.60   # texture in the part as a share of the object's overall contrast
STRUCT_NCC_MIN = 0.10     # large panels only need a faint structural match

PRESENT, ABSENT, UNCERTAIN, NOT_VERIFIABLE = "PRESENT", "ABSENT", "UNCERTAIN", "NOT_VERIFIABLE"
# BGR
COLOURS = {PRESENT: (60, 200, 60), ABSENT: (50, 50, 235), UNCERTAIN: (0, 170, 255), NOT_VERIFIABLE: (150, 150, 150)}


@dataclass
class PartResult:
    stencil: int
    name: str
    area_px: int
    status: str
    confidence: str
    score: float
    ncc_score: float
    texture_rel: float
    structural: bool
    reason: str


@dataclass
class CaseFiles:
    real: str
    cad: str
    mask: str
    json: str


def _pick(case_dir, patterns, what, explicit=None):
    if explicit:
        return explicit
    names = sorted(os.listdir(case_dir))
    for pat in patterns:
        for n in names:
            if fnmatch.fnmatch(n.lower(), pat):
                return os.path.join(case_dir, n)
    raise FileNotFoundError(f"no {what} file found in {case_dir} (tried {patterns}); pass it explicitly")


def find_case_files(case_dir, real=None, cad=None, mask=None, json_path=None):
    return CaseFiles(
        real=_pick(case_dir, ["*_real.*", "bg_00.*", "bg_*"], "real photo", real),
        cad=_pick(case_dir, ["*_cad.*", "fg_00.*", "fg_*"], "CAD render", cad),
        mask=_pick(case_dir, ["*_mask.*", "mask_*"], "mask", mask),
        json=_pick(case_dir, ["*partnamestopixelmap.json", "*.json"], "part-name JSON", json_path),
    )


def load_mask(path):
    m = cv2.imread(path, cv2.IMREAD_UNCHANGED)
    if m is None:
        raise FileNotFoundError(path)
    if m.ndim == 3:
        m = m[..., 2] if m[..., 2].any() else m[..., :3].max(axis=2)  # stencil lives in R (BGR index 2)
    return m


def load_part_names(path, mask_name):
    meta = json.load(open(path, encoding="utf-8"))
    key = mask_name if mask_name in meta else next(iter(meta))
    return {int(d["StencilValue"]): d["Name"] for d in meta[key]}


def _largest_cc(binary):
    n, lab, st, _ = cv2.connectedComponentsWithStats(binary.astype(np.uint8), connectivity=8)
    if n <= 1:
        return binary
    return lab == 1 + int(np.argmax(st[1:, cv2.CC_STAT_AREA]))


def _outline(binary):
    b = binary.astype(np.uint8)
    return np.argwhere(b - cv2.erode(b, np.ones((3, 3), np.uint8)) > 0)


def _coverage(pts, dt, dy, dx, sigma=3.0):
    ys = np.clip(pts[:, 0] + dy, 0, dt.shape[0] - 1)
    xs = np.clip(pts[:, 1] + dx, 0, dt.shape[1] - 1)
    return float(np.exp(-dt[ys, xs] / sigma).mean())


def _search(pts, dt, cy, cx, radius, step):
    """Best (coverage, dy, dx) over a square window of shifts around (cy, cx)."""
    best = (-1.0, cy, cx)
    for dy in range(cy - radius, cy + radius + 1, step):
        for dx in range(cx - radius, cx + radius + 1, step):
            c = _coverage(pts, dt, dy, dx)
            if c > best[0]:
                best = (c, dy, dx)
    return best


def _grad_mag(gray_f32):
    g = cv2.GaussianBlur(gray_f32, (0, 0), 2.0)
    return np.hypot(cv2.Sobel(g, cv2.CV_32F, 1, 0, ksize=3), cv2.Sobel(g, cv2.CV_32F, 0, 1, ksize=3))


def _best_ncc(g_cad, g_real, M, box, centre, step):
    """Best normalised cross-correlation of CAD vs photo gradient maps around a part.

    The comparison window is the part's mask grown by ~15% of its size per side, so the
    surrounding rim/outline counts too. Returns (ncc, dy, dx) of the best shift.
    """
    y0, y1, x0, x1 = box
    h, w = g_cad.shape
    m = int(0.3 * max(y1 - y0, x1 - x0)) + 4
    r = LOCAL_RADIUS
    cy, cx = centre
    Y0, Y1 = max(y0 - m, r + 1 + abs(cy)), min(y1 + m, h - r - 1 - abs(cy))
    X0, X1 = max(x0 - m, r + 1 + abs(cx)), min(x1 + m, w - r - 1 - abs(cx))
    if Y1 - Y0 < 8 or X1 - X0 < 8:
        return 0.0, cy, cx
    k = max(3, m | 1)
    win = cv2.dilate(M.astype(np.uint8), cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k)))[Y0:Y1, X0:X1] > 0
    a = g_cad[Y0:Y1, X0:X1][win]
    a = a - a.mean()
    na = float(np.sqrt((a * a).sum()))
    best = (-1.0, cy, cx)
    for dy in range(cy - r, cy + r + 1, step):
        for dx in range(cx - r, cx + r + 1, step):
            b = g_real[Y0 + dy:Y1 + dy, X0 + dx:X1 + dx][win]
            b = b - b.mean()
            d = na * float(np.sqrt((b * b).sum()))
            c = float((a * b).sum() / d) if d > 1e-6 else 0.0
            if c > best[0]:
                best = (c, dy, dx)
    return best


def estimate_global_shift(mask, dt):
    """Translation that best lays the CAD silhouette outline onto photo edges."""
    pts = _outline(mask > 0)
    if len(pts) > 6000:
        pts = pts[:: len(pts) // 6000]
    _, dy, dx = _search(pts, dt, 0, 0, GLOBAL_RADIUS, 3)
    _, dy, dx = _search(pts, dt, dy, dx, 3, 1)
    return dy, dx


def analyze(files, verbose=False):
    mask_full = load_mask(files.mask)
    H, W = mask_full.shape
    names = load_part_names(files.json, os.path.basename(files.mask))
    real = cv2.imread(files.real)
    cad = cv2.imread(files.cad)
    if real is None or cad is None:
        raise FileNotFoundError("could not read real/CAD image")
    if real.shape[:2] != (H, W):
        print(f"warning: photo is {real.shape[1]}x{real.shape[0]}, mask {W}x{H}; resizing photo", file=sys.stderr)
        real = cv2.resize(real, (W, H), interpolation=cv2.INTER_AREA)
    if cad.shape[:2] != (H, W):
        cad = cv2.resize(cad, (W, H), interpolation=cv2.INTER_AREA)

    s = min(1.0, WORK_LONG_SIDE / max(H, W))
    size = (round(W * s), round(H * s))
    mask = cv2.resize(mask_full, size, interpolation=cv2.INTER_NEAREST)
    real_w = cv2.resize(real, size, interpolation=cv2.INTER_AREA)
    cad_w = cv2.resize(cad, size, interpolation=cv2.INTER_AREA)

    gray = cv2.cvtColor(real_w, cv2.COLOR_BGR2GRAY)
    g_edge = cv2.GaussianBlur(gray, (0, 0), 1.2)
    med = np.median(g_edge)
    edges = cv2.Canny(g_edge, 0.66 * med, 1.33 * med)
    dt = cv2.distanceTransform((edges == 0).astype(np.uint8), cv2.DIST_L2, 3)
    g_tex = cv2.GaussianBlur(gray.astype(np.float32), (0, 0), 2.0)
    g_real = _grad_mag(gray.astype(np.float32))
    g_cad = _grad_mag(cv2.cvtColor(cad_w, cv2.COLOR_BGR2GRAY).astype(np.float32))

    gdy, gdx = estimate_global_shift(mask, dt)
    if verbose:
        print(f"global CAD->photo shift: dx={gdx / s:+.0f}px dy={gdy / s:+.0f}px (native)")

    # Texture is judged relative to the whole object's contrast (measured under the aligned
    # silhouette) so a dim or flat-lit photo does not make every part look featureless.
    sy, sx = np.nonzero(mask > 0)
    contrast = max(float(g_tex[np.clip(sy + gdy, 0, size[1] - 1), np.clip(sx + gdx, 0, size[0] - 1)].std()), 5.0)

    frame_area = size[0] * size[1]
    results, shapes = [], {}
    for sid in sorted(names):
        name = names[sid]
        binary = mask == sid
        if not binary.any():
            results.append(PartResult(sid, name, 0, NOT_VERIFIABLE, "n/a", 0.0, 0.0, 0.0, False,
                                      "no pixels in CAD view (hidden or out of frame)"))
            continue
        M = _largest_cc(binary)
        area_native = int(M.sum() / (s * s))
        ys, xs = np.nonzero(M)
        y0, y1, x0, x1 = ys.min(), ys.max() + 1, xs.min(), xs.max() + 1
        shapes[sid] = (y0, x0, M[y0:y1, x0:x1])
        if area_native < MIN_AREA:
            results.append(PartResult(sid, name, area_native, NOT_VERIFIABLE, "n/a", 0.0, 0.0, 0.0, False,
                                      f"only {area_native}px visible in CAD view (< {MIN_AREA})"))
            continue

        structural = bool(M.sum() / frame_area >= STRUCTURAL_FRAC)
        ncc, dy, dx = _best_ncc(g_cad, g_real, M, (y0, y1, x0, x1), (gdy, gdx), 4 if structural else 2)

        inner = cv2.erode(M.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
        iy, ix = np.nonzero(inner if inner.sum() >= 5 else M)
        tex = float(g_tex[np.clip(iy + dy, 0, size[1] - 1), np.clip(ix + dx, 0, size[0] - 1)].std()) / contrast

        if structural:
            score = float(np.clip((ncc - NCC_ABSENT) / (NCC_PRESENT - NCC_ABSENT), 0, 1))
            status = PRESENT if ncc >= STRUCT_NCC_MIN else ABSENT
            conf, reason = "low", "large panel: judged on structural match only"
        else:
            score = float(min(np.clip((ncc - NCC_ABSENT) / (NCC_PRESENT - NCC_ABSENT), 0, 1),
                              np.clip((tex - TEX_ABSENT) / (TEX_PRESENT - TEX_ABSENT), 0, 1)))
            if ncc < NCC_ABSENT or tex < TEX_ABSENT:
                status = ABSENT
            elif ncc >= NCC_PRESENT and tex >= TEX_PRESENT:
                status = PRESENT
            else:
                status = UNCERTAIN
            conf = "high" if area_native >= LOW_CONF_AREA else "low"
            reason = "" if conf == "high" else "small visible area: low confidence"
        results.append(PartResult(sid, name, area_native, status, conf, round(score, 3),
                                  round(ncc, 3), round(tex, 3), structural, reason))
    return {"results": results, "shapes": shapes, "real": real_w, "cad": cad_w,
            "global_shift_native": (gdx / s, gdy / s), "global_shift_work": (gdy, gdx), "scale": s}


def _paint(canvas_bool, layer, crop, y0, x0, colour, dy=0, dx=0):
    h, w = crop.shape
    Y0, X0 = y0 + dy, x0 + dx
    ya, xa = max(Y0, 0), max(X0, 0)
    yb, xb = min(Y0 + h, canvas_bool.shape[0]), min(X0 + w, canvas_bool.shape[1])
    if yb <= ya or xb <= xa:
        return
    sub = crop[ya - Y0:yb - Y0, xa - X0:xb - X0]
    canvas_bool[ya:yb, xa:xb] |= sub
    layer[ya:yb, xa:xb][sub] = colour


def _contours(img, crop, y0, x0, colour, thickness, dy=0, dx=0):
    cs, _ = cv2.findContours(np.pad(crop, 1).astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    off = np.array([[[x0 + dx - 1, y0 + dy - 1]]])
    cv2.drawContours(img, [c + off for c in cs], -1, colour, thickness, cv2.LINE_AA)


def _text(img, txt, org, scale):
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), 4, cv2.LINE_AA)
    cv2.putText(img, txt, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (255, 255, 255), 1, cv2.LINE_AA)


def render(analysis, base_key, shift):
    base = analysis[base_key].copy()
    scale = base.shape[1] / 2000.0
    by_id = {r.stencil: r for r in analysis["results"]}
    seen = np.zeros(base.shape[:2], bool)
    layer = np.zeros_like(base)
    for sid, (y0, x0, crop) in analysis["shapes"].items():
        r = by_id[sid]
        if r.structural or r.status == NOT_VERIFIABLE:
            continue
        _paint(seen, layer, crop, y0, x0, COLOURS[r.status], *shift)
    out = base.copy()
    out[seen] = (0.55 * base[seen] + 0.45 * layer[seen]).astype(np.uint8)
    for sid, (y0, x0, crop) in analysis["shapes"].items():
        r = by_id[sid]
        thick = 3 if r.structural else 1 if r.status == NOT_VERIFIABLE else 2
        _contours(out, crop, y0, x0, COLOURS[r.status], max(1, round(thick * scale)), *shift)
    for sid, (y0, x0, crop) in analysis["shapes"].items():
        r = by_id[sid]
        if r.status in (ABSENT, UNCERTAIN) and not r.structural:
            label = f"#{sid} {r.name}" if len(r.name) <= 20 else f"#{sid}"
            _text(out, label, (max(0, x0 + shift[1]), max(15, y0 + shift[0] - 6)), 0.55 * scale)
    counts = {k: sum(r.status == k for r in analysis["results"]) for k in COLOURS}
    panel = out[:int(4 * 28 * scale + 20 * scale), :int(300 * scale)]
    panel[:] = (0.35 * panel).astype(np.uint8)
    for i, k in enumerate(COLOURS):
        y = int((26 + 28 * i) * scale)
        cv2.rectangle(out, (int(12 * scale), y - int(16 * scale)), (int(34 * scale), y + int(2 * scale)), COLOURS[k], -1)
        _text(out, f"{k.replace('_', ' ').title()}: {counts[k]}", (int(42 * scale), y), 0.6 * scale)
    return out


def write_outputs(analysis, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    real_o = render(analysis, "real", analysis["global_shift_work"])
    cad_o = render(analysis, "cad", (0, 0))
    jpg = [cv2.IMWRITE_JPEG_QUALITY, 90]
    cv2.imwrite(os.path.join(out_dir, "real_overlay.jpg"), real_o, jpg)
    cv2.imwrite(os.path.join(out_dir, "cad_overlay.jpg"), cad_o, jpg)
    h = 900
    pair = [cv2.resize(i, (round(i.shape[1] * h / i.shape[0]), h), interpolation=cv2.INTER_AREA) for i in (cad_o, real_o)]
    cv2.imwrite(os.path.join(out_dir, "side_by_side.jpg"), np.hstack(pair), jpg)
    rows = [asdict(r) for r in analysis["results"]]
    with open(os.path.join(out_dir, "report.json"), "w", encoding="utf-8") as f:
        json.dump({"global_shift_native_px": [round(v, 1) for v in analysis["global_shift_native"]], "parts": rows}, f, indent=2)
    with open(os.path.join(out_dir, "report.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("case_dir", help="folder holding the photo, CAD render, mask and JSON")
    ap.add_argument("--real", help="photo to test (default: *_Real.* or BG_00.* in the case folder)")
    ap.add_argument("--cad", help="CAD render (default: *_CAD.* or FG_00.*)")
    ap.add_argument("--mask", help="part-ID mask (default: *_Mask.* or Mask_*)")
    ap.add_argument("--json", help="stencil-to-name JSON (default: *PartNamesToPixelMap.json or *.json)")
    ap.add_argument("--out", help="output folder (default: outputs/<photo name>)")
    a = ap.parse_args(argv)
    files = find_case_files(a.case_dir, a.real, a.cad, a.mask, a.json)
    print(f"photo: {files.real}\ncad:   {files.cad}\nmask:  {files.mask}\njson:  {files.json}")
    analysis = analyze(files, verbose=True)
    stem = re.sub(r"[^\w.-]+", "_", os.path.splitext(os.path.basename(files.real))[0])
    out_dir = a.out or os.path.join("outputs", os.path.basename(os.path.abspath(a.case_dir)) + "_" + stem)
    write_outputs(analysis, out_dir)
    print(f"\n{'id':>3}  {'part':<34} {'area':>7}  {'status':<15} {'conf':<5} {'score':>5}   ncc   tex")
    for r in analysis["results"]:
        print(f"{r.stencil:>3}  {r.name[:34]:<34} {r.area_px:>7}  {r.status:<15} {r.confidence:<5} {r.score:>5.2f} "
              f"{r.ncc_score:>5.2f} {r.texture_rel:>5.2f}")
    print(f"\noutputs written to {out_dir}")


if __name__ == "__main__":
    main()
