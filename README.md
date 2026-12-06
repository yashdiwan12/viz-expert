# Part presence check: CAD vs real photo

Given a real photo of an assembly, the CAD render of it, a part-ID mask rendered from the same
CAD view and the JSON that names each mask value, decide for every listed part whether it is
physically **present**, **absent**, **uncertain** or **not verifiable** in the photo, and draw the
result on both the real image and the CAD image.

## Run

```
pip install -r requirements.txt
python partcheck.py <case_folder> [--real <photo>] [--out <folder>]
```

Examples with the supplied data:

```
python partcheck.py . --real BG_00_TestImage.png --out outputs/case1_erased_bolt
python partcheck.py TestCase2 --real TestCase2/BG_00.png --out outputs/case2_missing_bolts
python evaluate.py          # scores all five photos against eval/ground_truth.json
```

The case folder is searched for `*_Real.*` / `BG_00.*` (photo), `*_CAD.*` / `FG_*` (CAD),
`*_Mask.*` / `Mask_*` (mask) and `*PartNamesToPixelMap.json` / `*.json`. Any of them can be
passed explicitly with `--real --cad --mask --json`.

Outputs per run: `real_overlay.jpg`, `cad_overlay.jpg`, `side_by_side.jpg`, `report.csv`, `report.json`.
Green = present, red = absent, amber = uncertain, grey outline = not verifiable.
All five supplied photos are shown together in `outputs/results_summary.jpg`
(CAD on the left, real photo on the right). Rebuild it with `python make_summary.py` after
running the five commands that fill `outputs/`; per-run reports are in `outputs/<run>/report.csv`.

Problem 2 (position and dimension checks, high-level architecture): [docs/problem2_architecture.md](docs/problem2_architecture.md).

**Data.** The company's images are not in this repo. Put each case (photo, CAD render, mask, JSON)
in a folder and pass it as `<case_folder>`; the examples above assume the supplied layout.
**Stack.** Python 3 with OpenCV and NumPy only, no machine-learning models (developed on Python 3.14,
OpenCV 4.13, Windows).

**How this maps to the brief.** Problem 1: every part in the JSON gets a status, and the overlays
highlight present parts (green) and absent parts (red) on both the real and the CAD image.
Problem 2: the architecture document.

## How it works

1. **Work size.** Everything runs on a copy scaled to a 2000 px long side, so thresholds do not
   depend on a photo's native resolution (checked by down- and up-scaling one photo).
2. **Alignment.** The CAD view and the photo are only roughly registered. The outline of all
   mask regions is slid over the photo's edge map to find one global shift (found to be under
   10 px on both scenes; in an exploratory similarity fit, scale came out 0.99-1.00 and rotation
   under 0.5 degrees, so a plain translation was kept). Each part then gets a
   small ±10 px search around it. Wider searches were tried and only matched background clutter.
3. **Per-part cues** (both ignore colour, since the CAD is teal/yellow and the real part is grey):
   - **Structure:** normalised cross-correlation between the CAD render's gradient map and the
     photo's gradient map, in a window around the part's mask (hex outlines, washer rims).
   - **Texture:** standard deviation of intensity inside the part, as a share of the whole object's
     contrast so that dim or low-contrast photos are not penalised. A missing bolt leaves flat paint.
4. **Verdict.**
   - ABSENT: structure < 0.05 or texture < 0.50
   - PRESENT: structure >= 0.18 and texture >= 0.60
   - UNCERTAIN: anything in between (the tool declines to commit)
   - NOT_VERIFIABLE: fewer than 500 px visible in the CAD view, or none at all.
     The JSON lists 32 parts but only 29 (Case 1) / 22 (Case 2) have any pixels in the mask,
     so the other parts cannot be judged from this single view and are reported as such rather
     than called absent. Parts under 2500 px are marked low confidence.
   - Very large panels (box, side cover) are judged on structure only and marked low confidence.

## Results on the supplied data

Labels are in `eval/ground_truth.json` (what I know is true of each photo; the unmodified Case 1
photo is assumed complete). 52 labelled part-verdicts:

| | count |
|---|---|
| correct | 34 |
| uncertain (declined) | 18 |
| wrong | 0 |

"Wrong" means a confident wrong call (PRESENT for a missing part or ABSENT for a present one);
the tool declines with UNCERTAIN instead of guessing when the evidence is weak.

- Case 1, erased top-right bolt: washer 10 and head 24 both reported ABSENT.
- Case 2, two missing plate bolts (#30, #31): **both reported UNCERTAIN, not ABSENT.** The two plate
  bolts that are present are PRESENT. #30 is the closest call: its relative texture is 0.51 against
  the 0.50 ABSENT cut-off; #31 has structure 0.15, between the 0.05 and 0.18 cut-offs. The tool
  flags both for a human look but does not confirm them missing. The side bolt #15 is also UNCERTAIN.
- Case 1, altered top-right bolt (`TestImage2`): counted as present for this task; its scores drop
  clearly versus the baseline (structure 0.36 -> 0.14 on the washer) and it ends up UNCERTAIN.
  Telling a wrong or modified part from the right one is the Problem 2 question.
- Case 1, defaced top-left head (`TestImage3`): the head (#25) is UNCERTAIN, a reasonable outcome for a
  damaged but present part.

## Robustness checks run on Case 1

Each row re-runs the tool on a modified copy of `BG_00.png`; the 13 non-panel verifiable parts are counted.

| Input | Present | Uncertain | Absent |
|---|---|---|---|
| original (control) | 10 | 3 | 0 |
| brightness x0.4 to x1.4, contrast x0.5, darker + blur | 10-11 | 2-3 | 0 |
| photo shifted 8, 20 or 40 px | 10 | 3 | 0 |
| half or quarter resolution (downscaled then restored), JPEG quality 30 | 10-11 | 2-3 | 0 |
| blank grey image, pure noise, wrong scene (Case 2 photo) | 0 | 0 | 13 |

Two defects were found and fixed while building this table: texture was judged in absolute grey
levels (present bolts turned ABSENT at x0.4 brightness), and the contrast normaliser was measured
under an unaligned silhouette (a shifted photo flipped the weakest present part to ABSENT). The
numbers above are from the fixed code.

## Limitations (read before trusting a number)

- **Thresholds were set by looking at these five photos.** The 52 verdicts above are therefore
  optimistic. There is no held-out photo.
- Three of the five photos are edits of one scene (and the erase is perfectly flat, which is
  easier than a real missing bolt). Only Case 2 is a genuinely different scene.
- **The Case 2 missing bolts are not confirmed ABSENT.** #30 sat on the cut-off (0.48 to 0.51) and
  flipped between ABSENT and UNCERTAIN when I fixed the normaliser bug above. I did not move the
  threshold to restore it, because that would be fitting the cut-off to the one image it fails on.
- Several present bolts (e.g. #22, #23, #26) are UNCERTAIN: the shiny real bolt heads correlate
  weakly with the dark CAD render.
- Small and heavily occluded parts cannot be judged; they are listed as NOT_VERIFIABLE.
- Alignment is translation only. A different camera pose or strong perspective error would need
  a fitted homography.
- It expects a real photograph. Fed the clean CAD render itself as the "photo", only 4 of 14 parts
  come out PRESENT, because smooth synthetic shading has no grain for the texture cue to see.
- No check that a present part is the *right* part or in the right place (Problem 2).
