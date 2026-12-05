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

## How it works

1. **Work size.** Everything runs on a copy scaled to a 2000 px long side, so thresholds carry
   across photos of different resolution.
2. **Alignment.** The CAD view and the photo are only roughly registered. The outline of all
   mask regions is slid over the photo's edge map to find one global shift (found to be under
   10 px here; scale and rotation fits were ~1.00 and ~0.3 degrees). Each part then gets a
   small ±10 px search around it. Wider searches were tried and only matched background clutter.
3. **Per-part cues** (both ignore colour, since the CAD is teal/yellow and the real part is grey):
   - **Structure:** normalised cross-correlation between the CAD render's gradient map and the
     photo's gradient map, in a window around the part's mask (hex outlines, washer rims).
   - **Texture:** standard deviation of intensity inside the part. A missing bolt leaves flat paint.
4. **Verdict.**
   - ABSENT: structure < 0.05 or texture < 9
   - PRESENT: structure >= 0.18 and texture >= 12
   - UNCERTAIN: anything in between (the tool declines to commit)
   - NOT_VERIFIABLE: fewer than 500 px visible in the CAD view, or none at all.
     The JSON lists 32 parts but only 29 (Case 1) / 22 (Case 2) have any pixels in the mask,
     so the other parts cannot be judged from this single view and are reported as such rather
     than called absent. Parts under 2500 px are marked low confidence.
   - Very large panels (box, side cover) are judged on structure only and marked low confidence.

## Results on the supplied data

Labels are in `eval/ground_truth.json` (what I know is true of each photo). 52 labelled part-verdicts:

| | count |
|---|---|
| correct | 35 |
| uncertain (declined) | 17 |
| wrong | 0 |

- Case 1, erased top-right bolt: washer 10 and head 24 both reported ABSENT.
- Case 2, two missing plate bolts: #30 ABSENT, #31 UNCERTAIN (texture 10.6 is just above the
  absent cut-off), and the two bolts that are present are PRESENT.
- Case 1, altered top-right bolt (`TestImage2`): counted as present for this task; its scores drop
  clearly versus the baseline (structure 0.36 -> 0.14 on the washer) and it ends up UNCERTAIN.
  Telling a wrong or modified part from the right one is the Problem 2 question.
- Case 1, defaced top-left head (`TestImage3`): UNCERTAIN, as intended.

## Limitations (read before trusting a number)

- **Thresholds were set by looking at these five photos.** The 52 verdicts above are therefore
  optimistic. There is no held-out photo.
- Three of the five photos are edits of one scene (and the erase is perfectly flat, which is
  easier than a real missing bolt). Only Case 2 is a genuinely different scene.
- Several present bolts (e.g. #22, #23, #26) are UNCERTAIN: the shiny real bolt heads correlate
  weakly with the dark CAD render.
- Small and heavily occluded parts cannot be judged; they are listed as NOT_VERIFIABLE.
- Alignment is translation only. A different camera pose or strong perspective error would need
  a fitted homography.
- No check that a present part is the *right* part or in the right place (Problem 2).
