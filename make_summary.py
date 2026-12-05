"""Stack the side-by-side result images of every run in outputs/ into one screenshot.

usage: python make_summary.py   ->  outputs/results_summary.jpg
Left of each row is the CAD image, right is the real photo.
"""
import os

import cv2
import numpy as np

RUNS = [
    ("case1_baseline", "Case 1 - original photo (all visible parts expected present)"),
    ("case1_erased_bolt", "Case 1 - top-right bolt erased (expect washer #10 + head #24 absent)"),
    ("case1_altered_bolt", "Case 1 - top-right bolt altered (present, but scores drop)"),
    ("case1_defaced_bolt", "Case 1 - top-left bolt head defaced (present, flagged uncertain)"),
    ("case2_missing_bolts", "Case 2 - two plate bolts missing (expect #30 and #31 absent)"),
]
WIDTH = 1800
BANNER = 44


def main():
    rows = []
    for folder, title in RUNS:
        img = cv2.imread(os.path.join("outputs", folder, "side_by_side.jpg"))
        if img is None:
            raise FileNotFoundError(f"run partcheck for {folder} first")
        img = cv2.resize(img, (WIDTH, round(img.shape[0] * WIDTH / img.shape[1])), interpolation=cv2.INTER_AREA)
        banner = np.full((BANNER, WIDTH, 3), 30, np.uint8)
        cv2.putText(banner, title, (14, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (255, 255, 255), 2, cv2.LINE_AA)
        rows += [banner, img]
    out = os.path.join("outputs", "results_summary.jpg")
    cv2.imwrite(out, np.vstack(rows), [cv2.IMWRITE_JPEG_QUALITY, 85])
    print("wrote", out)


if __name__ == "__main__":
    main()
