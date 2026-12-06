# Problem 2: checking position and dimensions against the CAD

Problem 1 answers *is each part there?* This document sketches how to also answer *is it in the
right place and the right size?*. It is a high-level architecture, not an implementation. Where a
claim rests on the supplied data it says so; everything else is a design proposal.

**In short:** estimate the assembly's 3-D pose, re-render the CAD at that pose, reuse the Problem 1
presence check as a gate, refine each surviving part's pose, measure deviation in millimetres
(using fiducial markers or depth for scale), and compare with per-part tolerances while carrying
uncertainty through, so weak evidence yields "uncertain" and not a confident wrong verdict.

## What Problem 1 taught us (the constraints this design has to respect)

| Observation from the supplied data | Consequence for Problem 2 |
|---|---|
| CAD view and photo are nearly registered (global shift < 10 px, scale 0.99-1.00, rotation under 0.5 degrees) but per-part searches wider than about 10 px only matched background clutter | A rough overlay cannot give trustworthy per-part offsets. Offsets need a real pose model, not a wider search. |
| Only 29 of 32 (Case 1) and 22 of 32 (Case 2) parts have any pixel in the CAD mask | One camera can never verify position of hidden parts. Multi-view is part of the design, not an extra. |
| CAD is teal or yellow and flat-lit, the real part is grey and shiny | Comparison must use shape and structure, not colour. |
| `TestImage2` has a bolt that is present but altered | Presence is not enough: a variant / wrong-part check is needed. |
| Pixels are not millimetres | Tolerances must be stated in mm, so metric scale must come from somewhere. |

Illustrative scale (assumed, not measured): a phone camera at ~0.5 m with a focal length around
3000 px sees ~0.17 mm per pixel. The +/-10 px alignment noise seen in Problem 1 would be ~1.7 mm,
too coarse for a bolt-position tolerance of 1 mm or less (an assumed, plausible figure).

## Pipeline

```mermaid
flowchart TD
    A["Inputs: photo(s), CAD model, part list"] --> B["1. Capture and calibration<br/>intrinsics, fiducial markers, scale"]
    B --> C["2. Assembly pose<br/>keypoints + PnP, then render-and-compare"]
    C --> D["3. Re-render CAD at estimated pose<br/>part-ID mask, depth, expected silhouettes"]
    D --> E["4. Presence check<br/>(Problem 1 module)"]
    E -->|not verifiable| G["Request another view"]
    G --> B
    E -->|absent| H
    E -->|present or uncertain| F["5. Per-part pose refinement<br/>6-DoF in the assembly frame"]
    F --> I["6. Dimension and variant check<br/>size, type, orientation"]
    I --> H["7. Tolerance decision<br/>pass / fail / uncertain"]
    H --> J["8. Report and overlays"]
```

### 1. Capture and calibration

- Calibrate intrinsics once per camera (ChArUco board) and undistort.
- Put 2-4 fiducial markers (ArUco) on the fixture. They give a metric scale and a pose prior, and
  they make the system independent of the bedsheet-style clutter seen in the test photos.

- Fixed lighting or diffuse light reduces the specular highlights on bolt heads that weakened the
  Problem 1 structure score.

- Optionally add depth (stereo pair or a depth camera) to resolve distance along the optical
  axis, which a single image cannot separate from scale.

### 2. Assembly pose

Estimate the 6-DoF pose of the whole assembly relative to the camera.

- Initialise from a learned keypoint model (trained on CAD renders) plus `cv2.solvePnP`, or from
  the markers.

- Refine by render-and-compare: render the CAD at the candidate pose and maximise silhouette
  overlap and edge/gradient agreement with the photo (the same cues Problem 1 already uses).
  Optimise with a robust loss so clutter does not pull it away.

- Output: pose plus a covariance, which later steps carry into the decision.

### 3. Re-render at the estimated pose

This produces an updated part-ID mask, depth map and per-part expected silhouette: exactly the
format of the supplied `FG`, `Mask` and JSON files, so the Problem 1 module plugs in unchanged.

### 4. Presence check

The existing module. Its three outcomes route the flow: absent parts go straight to the report;
"not verifiable" parts trigger another viewpoint (loop back to step 1) instead of being guessed;
present and uncertain parts continue.

### 5. Per-part pose refinement

For each surviving part, refine its pose inside its region of interest with the assembly pose
held fixed, then express the result in the assembly frame. This separates "the whole thing is
rotated" from "this bolt is shifted". Optimise in 3D (render-and-compare again), not by sliding
the 2D mask over a wide window, which only matched clutter in Problem 1.

### 6. Dimension and variant check

| Quantity | How it is measured |
|---|---|
| Position (mm) | Part pose in the assembly frame minus the CAD pose, scaled by marker or depth |
| Orientation | Rotation difference, symmetry-aware (a hex head repeats every 60 degrees) |
| Diameters (washer, head) | Sub-pixel ellipse fit to the rim, converted with calibrated depth |
| Length / height (bolt) | Silhouette extent along the part axis versus the rendered expectation |
| Variant (M8 vs M10, wrong or altered part) | Crop classifier or metric-learning embedding trained on CAD renders; this is the `TestImage2` case |

### 7. Tolerance decision

Per-part tolerances come from a table (ideally derived from the CAD's GD&T). Compare the
measurement with its tolerance **and its uncertainty**: a clear pass or fail is reported as such,
and a measurement whose interval straddles the limit is reported as "uncertain", the same three-way
logic as Problem 1. This avoids a confident wrong answer where the evidence is weak.

### 8. Output

Overlay (pass green, fail red, uncertain amber), a per-part table with measured deviation in mm,
the tolerance and the verdict, and a machine-readable JSON for integration.

## Learning components and data

- **Synthetic first.** The CAD plus the mask renderer can generate unlimited labelled images
  (part masks, poses, depth) with randomised lighting, textures and backgrounds. This trains the
  keypoint and variant models without hand labelling.

- **Small real fine-tune.** A few dozen real photos with induced defects (bolt moved by a known
  distance, wrong size bolt, missing bolt) close the CAD-to-photo gap.

- The supplied photos are useful as hard negatives (flat erase, defaced head, altered bolt).
  **None of them contains a displaced part**, so position checks cannot be validated on this data;
  inducing known displacements is the first thing to build.

## Failure modes and mitigations

| Risk | Mitigation |
|---|---|
| Hidden parts in one view | Multi-view capture (turntable or 2-3 fixed cameras), merge verdicts per part |
| Monocular scale / depth ambiguity | Markers, stereo or depth sensor; report uncertainty |
| Specular, shiny parts | Diffuse lighting, polarisers, edge-based rather than intensity-based cues |
| Rotational symmetry (hex heads, washers) | Symmetry-aware metrics; use features that break symmetry (markings, slots) |
| Clutter and wrong matches | Robust losses, marker-based pose prior, reject low-confidence fits |
| Tiny parts (< ~500 px) | Higher resolution or a close-up pass on that region |

## Validation plan

- **Presence:** precision and recall for "missing" over a set of photos with known removed parts.
- **Position and size:** compare against caliper or CMM ground truth on a defect set with known
  offsets; report mean error and 95th percentile in mm.

- **Repeatability:** same assembly re-photographed several times; the verdict and the measurement
  spread must be stable (a simple gauge repeatability check).

- Report the unevaluated cases explicitly, as the Problem 1 README does.

## Suggested build order

1. **MVP:** one camera, markers for scale, in-plane offset and diameter checks for bolts on a flat
   face (Case 2 style), using ellipse and centroid fits on the Problem 1 regions.
2. **v2:** full render-and-compare 6-DoF pose per assembly and per part.
3. **v3:** multi-view fusion, learned variant classifier, tolerance table from the CAD.
