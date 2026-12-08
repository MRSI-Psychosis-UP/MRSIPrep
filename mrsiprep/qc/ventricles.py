"""Ventricle visibility QC: is each metabolite map dark where the lateral
ventricles are?

CSF holds almost no metabolites, so in an intact map the lateral ventricles
show up as a dark region; motion blurs, displaces or erases them.

Detection runs in each recording's native MRSI grid. The Harvard-Oxford
lateral-ventricle prior is carried into that grid, then a local
darker-than-surroundings threshold keeps what actually looks like ventricle in
each metabolite's own signal.

The prior is placed through the run's registrations (MNI -> T1w -> MRSI) when a
T1w-to-template transform exists. Otherwise it falls back to a translation and
per-axis scale matched from brain extents, which ignores head tilt: on a 7T
motion pilot the head was pitched 15-42 degrees against the MRSI axes and that
placement missed the ventricles by several slices.

The darkness of the detected region is not used as a score: the detector
always finds the darkest nearby voxels, and a damaged map has more of them.
Each detection is scored instead by its Dice overlap with the subject's own
ventricles (SynthSeg lateral ventricles moved into MRSI space through the
MRSI->T1w transform), minus the mean Dice of the same detector on the map with
its brain voxels shuffled. The prior and the reference go through the same
registration, so even a structureless map overlaps the ventricles somewhat;
the shuffled Dice measures that and the difference (the excess Dice) is what
the map's own contrast adds.

Residual MRSI->T1w misregistration of a slice or two is common at ~5 mm and
would otherwise read as "ventricles not visible". The prior and reference are
therefore moved together by up to :data:`MAX_OFFSET` voxels and the best
overlap is kept; the shuffled maps get the same search, so chance stays
matched. The best offset is reported: a consistent one of 2 slices points at
the registration rather than the map.

On the 7T pilot (4 subjects, each scanned still and while moving, 11
metabolites, MRSIPrep's own registrations) the median excess Dice was
0.092-0.193 for the still scans and -0.027-0.061 for the moving ones
(:data:`CALIBRATION_STILL`, :data:`CALIBRATION_MOVING`), and
:data:`DICE_EXCESS_GOOD` (0.075) sits between the two. Four subjects is a small
sample: read the verdict as a flag to look at the maps, not a hard cut.
Scrambled maps score about 0 and heavy blur (sigma 1.5 voxels) fails 3 of 4
still scans; a whole-map shift within :data:`MAX_OFFSET` is absorbed by design
and shows up as the reported offset instead. The threshold applies only to the
registered placement; with the fallback placement the scores are reported
without a verdict.

Typical use outside the pipeline::

    from mrsiprep.qc.ventricles import run_ventricle_qc
    result = run_ventricle_qc({"CrPCr": cr_map, "Glu": glu_map}, reference_ventricles=mask)
    result.median_dice, result.passed
"""

from __future__ import annotations

import csv
import itertools
import os
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# Harvard-Oxford subcortical atlas channels of the left and right lateral ventricles.
_LEFT_LATERAL_VENTRICLE_IDX = 2
_RIGHT_LATERAL_VENTRICLE_IDX = 13
_HO_ATLAS_RELATIVE = Path("data/atlases/HarvardOxford/HarvardOxford-sub-prob-2mm.nii.gz")
_MNI_BRAIN_MASK_RELATIVE = Path("data/standard/MNI152_T1_2mm_brain_mask.nii.gz")
# SynthSeg / FreeSurfer aseg labels of the left and right lateral ventricles.
SYNTHSEG_LATERAL_VENTRICLE_LABELS = (4, 43)
# Median excess Dice at or above this counts as "ventricles resolved" (see the
# module docstring for where the value comes from).
DICE_EXCESS_GOOD = 0.075
CALIBRATION_STILL = "0.092-0.193"
CALIBRATION_MOVING = "-0.027-0.061"
# Largest offset (canonical x, y, z voxels) the reference may be moved by.
MAX_OFFSET = (1, 1, 2)
# Shuffled copies per map for the chance-level Dice, and the prior threshold.
N_SHUFFLES = 20
PRIOR_THRESHOLD = 50.0
PLACEMENT_REGISTRATION = "registration"
PLACEMENT_HEADER = "header"


@dataclass
class MetaboliteVentricles:
    """Detection result for one metabolite map, on its canonical-oriented grid."""

    metabolite: str
    signal: np.ndarray
    prior: np.ndarray
    detected: np.ndarray
    brainmask: np.ndarray


@dataclass
class VentricleDice:
    """Overlap of one metabolite's detection with the subject's ventricles."""

    metabolite: str
    dice: float
    n_detected: int
    n_reference: int
    dice_shuffled: float = 0.0
    offset: tuple[int, int, int] = (0, 0, 0)

    @property
    def excess(self) -> float:
        """Dice beyond what the same detector reaches on the shuffled map."""
        return self.dice - self.dice_shuffled


@dataclass
class VentricleQC:
    """Detections for every metabolite, plus Dice scores when a reference was given."""

    detections: list[MetaboliteVentricles] = field(default_factory=list)
    dice: list[VentricleDice] = field(default_factory=list)
    placement: str = PLACEMENT_HEADER

    @property
    def median_dice(self) -> float | None:
        return float(np.median([d.dice for d in self.dice])) if self.dice else None

    @property
    def median_excess(self) -> float | None:
        return float(np.median([d.excess for d in self.dice])) if self.dice else None

    @property
    def median_offset(self) -> tuple[float, float, float] | None:
        """Median best offset (canonical x, y, z voxels) across metabolites."""
        if not self.dice:
            return None
        return tuple(float(np.median([d.offset[axis] for d in self.dice])) for axis in range(3))

    @property
    def calibrated(self) -> bool:
        """The threshold applies: the prior was placed through the registrations."""
        return self.placement == PLACEMENT_REGISTRATION

    @property
    def passed(self) -> bool | None:
        """Median excess Dice at or above :data:`DICE_EXCESS_GOOD`.

        None without a reference, or when the prior was placed from the header
        (the threshold was calibrated with the registered placement).
        """
        median = self.median_excess
        if median is None or not self.calibrated:
            return None
        return median >= DICE_EXCESS_GOOD


def _fsl_standard_path(relative: Path) -> Path | None:
    fsl_dir = os.environ.get("FSLDIR")
    if not fsl_dir:
        return None
    candidate = Path(fsl_dir) / relative
    return candidate if candidate.exists() else None


def load_canonical(path: Path) -> tuple[np.ndarray, np.ndarray]:
    """Load a volume reoriented to the closest canonical (RAS) axes; 4-D -> first frame."""
    import nibabel as nib

    img = nib.as_closest_canonical(nib.load(str(path)))
    data = np.asarray(img.get_fdata())
    if data.ndim == 4:
        data = data[..., 0]
    return data, img.affine


def lateral_ventricle_prior() -> tuple[np.ndarray, np.ndarray] | None:
    """Combined left+right lateral-ventricle probability (0-100), from
    FSL's Harvard-Oxford subcortical atlas. Returns None if FSLDIR or the
    atlas data isn't available, so callers can skip this QC gracefully
    rather than fail the whole run over an optional check.
    """
    atlas_path = _fsl_standard_path(_HO_ATLAS_RELATIVE)
    if atlas_path is None:
        return None
    import nibabel as nib

    img = nib.as_closest_canonical(nib.load(str(atlas_path)))
    data = np.asarray(img.get_fdata())
    combined = np.clip(data[..., _LEFT_LATERAL_VENTRICLE_IDX] + data[..., _RIGHT_LATERAL_VENTRICLE_IDX], 0, 100)
    return combined, img.affine


def mni_brain_mask() -> tuple[np.ndarray, np.ndarray] | None:
    """Brain mask of the run's reference template.

    Taken from the same template the pipeline normalizes into
    (:mod:`mrsiprep.config.templates`) rather than from FSL's ``$FSLDIR``
    standard directory: FSL ships the MNI152NLin6Asym lineage, so the old
    source described a different space than the data being checked. Falls back
    to FSL's copy only if TemplateFlow cannot provide one, so the QC degrades
    rather than disappearing.
    """
    import nibabel as nib

    from mrsiprep.config.templates import TemplateError, template_brain_mask

    try:
        img = nib.as_closest_canonical(template_brain_mask())
        return np.asarray(img.get_fdata()) > 0, img.affine
    except (TemplateError, OSError):
        mask_path = _fsl_standard_path(_MNI_BRAIN_MASK_RELATIVE)
        if mask_path is None:
            return None
        data, affine = load_canonical(mask_path)
        return data > 0, affine


def _world_bbox_center_and_extent(mask: np.ndarray, affine: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    import nibabel as nib

    idx = np.argwhere(mask)
    world = nib.affines.apply_affine(affine, idx)
    return world.mean(axis=0), world.max(axis=0) - world.min(axis=0)


def mni_to_native_placement(
    native_mask: np.ndarray, native_affine: np.ndarray, mni_mask: np.ndarray, mni_affine: np.ndarray
) -> tuple[np.ndarray, np.ndarray, np.ndarray] | None:
    """Cheap translation + per-axis-scale placement from brainmask
    centroid/extent, no optimization. Per-axis (not isotropic) scaling
    matters because whole-brain MRSI's z-FOV is often heavily truncated
    relative to a full MNI head, so a single averaged scale factor
    mismatches z badly and can place the prior outside the true ventricle
    location entirely.
    """
    if not native_mask.any() or not mni_mask.any():
        return None
    mni_center, mni_extent = _world_bbox_center_and_extent(mni_mask, mni_affine)
    native_center, native_extent = _world_bbox_center_and_extent(native_mask, native_affine)
    if np.any(mni_extent <= 0):
        return None
    scale = native_extent / mni_extent
    return mni_center, native_center, scale


def warp_prior_to_native(
    mni_prob: np.ndarray,
    mni_affine: np.ndarray,
    native_shape: tuple[int, int, int],
    native_affine: np.ndarray,
    mni_center: np.ndarray,
    native_center: np.ndarray,
    scale: np.ndarray,
    threshold: float = 50.0,
) -> np.ndarray:
    import nibabel as nib
    from scipy.ndimage import map_coordinates

    native_idx = np.array(np.meshgrid(*(np.arange(dim) for dim in native_shape), indexing="ij")).reshape(3, -1).T
    native_world = nib.affines.apply_affine(native_affine, native_idx)
    mni_world = mni_center + (native_world - native_center) / scale
    mni_vox = nib.affines.apply_affine(np.linalg.inv(mni_affine), mni_world)
    sampled = map_coordinates(mni_prob, mni_vox.T, order=1, mode="constant", cval=0.0)
    return (sampled >= threshold).reshape(native_shape)


def _search_and_shell(prior_roi: np.ndarray, brainmask: np.ndarray, search_dilate: int = 2) -> tuple[np.ndarray, np.ndarray]:
    """Where detection looks (the dilated prior) and the shell it is compared with."""
    from scipy.ndimage import binary_dilation

    search_region = binary_dilation(prior_roi, iterations=search_dilate) & brainmask
    reference_shell = binary_dilation(search_region, iterations=1) & ~search_region & brainmask
    return search_region, reference_shell


def _detect(signal: np.ndarray, search_region: np.ndarray, reference_shell: np.ndarray, threshold_percentile: float = 35.0) -> np.ndarray:
    if not reference_shell.any():
        return np.zeros_like(search_region)
    threshold = np.percentile(signal[reference_shell], threshold_percentile)
    return search_region & (signal <= threshold)


def detect_ventricle_mask(
    signal: np.ndarray, prior_roi: np.ndarray, brainmask: np.ndarray, search_dilate: int = 2, threshold_percentile: float = 35.0
) -> np.ndarray:
    """Data-driven detection within a dilation of the warped prior: keep
    voxels darker than a percentile of the local reference shell, so the
    result adapts to each recording's own signal/noise floor instead of
    trusting the prior placement alone. If nothing nearby is actually
    darker than its surroundings, this comes back empty/small -- itself
    informative, not a failure.
    """
    search_region, reference_shell = _search_and_shell(prior_roi, brainmask, search_dilate)
    return _detect(signal, search_region, reference_shell, threshold_percentile)


def _offsets(max_offset: tuple[int, int, int] = MAX_OFFSET) -> list[tuple[int, int, int]]:
    """Every offset within `max_offset`, smallest first so ties keep the smallest."""
    grid = itertools.product(*(range(-m, m + 1) for m in max_offset))
    return sorted(grid, key=lambda o: (sum(abs(v) for v in o), o))


def _shifted(mask: np.ndarray, offset: tuple[int, int, int]) -> np.ndarray:
    """`mask` moved by `offset` voxels, without wrapping around."""
    out = np.zeros_like(mask)
    src = tuple(slice(max(0, -k), n - max(0, k)) for k, n in zip(offset, mask.shape))
    dst = tuple(slice(max(0, k), n - max(0, -k)) for k, n in zip(offset, mask.shape))
    out[dst] = mask[src]
    return out


def _crop_box(masks: list[np.ndarray], margin: int) -> tuple[slice, ...]:
    """Bounding box of the masks' union, grown by `margin` voxels."""
    union = np.logical_or.reduce(masks)
    if not union.any():
        return tuple(slice(0, n) for n in union.shape)
    idx = np.argwhere(union)
    return tuple(slice(max(0, lo - margin), min(n, hi + margin + 1)) for lo, hi, n in zip(idx.min(0), idx.max(0), union.shape))


def offset_tolerant_dice(
    signal: np.ndarray, prior_roi: np.ndarray, brainmask: np.ndarray, reference: np.ndarray,
    n: int = N_SHUFFLES, seed: int = 0, max_offset: tuple[int, int, int] = MAX_OFFSET,
) -> tuple[float, float, tuple[int, int, int]]:
    """Best Dice over offsets of the prior and reference, its chance level, and the offset.

    The prior and reference are moved together by every offset within
    `max_offset`; detection runs in each moved prior and is scored against the
    reference moved the same way. The chance level is the mean, over `n`
    copies of the map with its brain voxels shuffled, of the same best-of
    search. Work is cropped to the region the offsets can reach.
    """
    if not brainmask.any():
        return 0.0, 0.0, (0, 0, 0)
    box = _crop_box([prior_roi, reference], margin=max(max_offset) + 4)
    prior_c, brain_c, ref_c = prior_roi[box], brainmask[box], reference[box]
    offsets = _offsets(max_offset)
    regions = [_search_and_shell(_shifted(prior_c, o) & brain_c, brain_c) for o in offsets]
    refs = [_shifted(ref_c, o) & brain_c for o in offsets]

    def best(values: np.ndarray) -> tuple[float, int]:
        scores = [dice(_detect(values, *region), ref) for region, ref in zip(regions, refs)]
        index = int(np.argmax(scores))
        return scores[index], index

    observed, index = best(signal[box])
    rng = np.random.default_rng(seed)
    brain_values = signal[brainmask]
    shuffled = signal.copy()
    chance = []
    for _ in range(n):
        shuffled[brainmask] = rng.permutation(brain_values)
        chance.append(best(shuffled[box])[0])
    return observed, float(np.mean(chance)), offsets[index]


def shuffled_dice(
    signal: np.ndarray, prior_roi: np.ndarray, brainmask: np.ndarray, reference: np.ndarray, n: int = N_SHUFFLES, seed: int = 0
) -> float:
    """Mean Dice with `reference` of the detector run on `signal` with its brain voxels shuffled.

    The chance level for this prior and reference: what an image with the
    same values but no spatial structure would score.
    """
    if not brainmask.any():
        return 0.0
    rng = np.random.default_rng(seed)
    search_region, reference_shell = _search_and_shell(prior_roi, brainmask)
    values = signal[brainmask]
    shuffled = signal.copy()
    scores = []
    for _ in range(n):
        shuffled[brainmask] = rng.permutation(values)
        scores.append(dice(_detect(shuffled, search_region, reference_shell), reference))
    return float(np.mean(scores))


def dice(a: np.ndarray, b: np.ndarray) -> float:
    """Dice overlap of two boolean masks; 0 (not NaN) when both are empty."""
    total = int(a.sum() + b.sum())
    return float(2 * (a & b).sum() / total) if total else 0.0


def _registered_prior(prior_probability: Path | None) -> np.ndarray | None:
    """The registered prior (0-100 on the MRSI grid) as a mask, or None if absent."""
    if prior_probability is None or not Path(prior_probability).exists():
        return None
    return load_canonical(Path(prior_probability))[0] >= PRIOR_THRESHOLD


def detect_ventricles(raw_maps: dict[str, Path], prior_probability: Path | None = None) -> tuple[list[MetaboliteVentricles], str] | None:
    """Place the prior and run detection on every metabolite map.

    `prior_probability` is the atlas prior already on the MRSI grid (see
    :func:`ventricle_prior`); without it, or for a map on another grid, the
    prior is placed from brain extents. Metabolites are processed in sorted
    order. A map with no valid placement is skipped; one with nothing
    detected is kept (an empty detection is the result). Returns the
    detections and the placement used ("registration" only if every map used
    it), or None when the atlas prior or the template brain mask is
    unavailable.
    """
    prior = lateral_ventricle_prior()
    mni_brain = mni_brain_mask()
    if prior is None or mni_brain is None:
        return None
    mni_vent_prob, mni_vent_affine = prior
    mni_mask, mni_affine = mni_brain
    registered = _registered_prior(prior_probability)

    detections: list[MetaboliteVentricles] = []
    placements = set()
    for met in sorted(raw_maps):
        signal, affine = load_canonical(raw_maps[met])
        brainmask = np.isfinite(signal) & (signal > 0)
        if registered is not None and registered.shape == signal.shape:
            prior_roi = registered & brainmask
            placements.add(PLACEMENT_REGISTRATION)
        else:
            placement = mni_to_native_placement(brainmask, affine, mni_mask, mni_affine)
            if placement is None:
                continue
            mni_center, native_center, scale = placement
            prior_roi = warp_prior_to_native(mni_vent_prob, mni_vent_affine, signal.shape, affine, mni_center, native_center, scale)
            prior_roi &= brainmask
            placements.add(PLACEMENT_HEADER)
        detected = detect_ventricle_mask(signal, prior_roi, brainmask)
        detections.append(MetaboliteVentricles(met, signal, prior_roi, detected, brainmask))
    return detections, (PLACEMENT_REGISTRATION if placements == {PLACEMENT_REGISTRATION} else PLACEMENT_HEADER)


def score_detections(detections: list[MetaboliteVentricles], reference: np.ndarray) -> list[VentricleDice]:
    """Offset-tolerant Dice of each map's detection with a reference ventricle
    mask on the same grid, its chance level and best offset
    (:func:`offset_tolerant_dice`).

    The reference is restricted to each map's own brainmask, so voxels a map
    does not cover are not counted against it. Maps on a different grid than
    the reference are skipped.
    """
    scores = []
    for det in detections:
        if reference.shape != det.signal.shape:
            continue
        ref = reference & det.brainmask
        observed, chance, offset = offset_tolerant_dice(det.signal, det.prior, det.brainmask, ref)
        scores.append(VentricleDice(det.metabolite, observed, int(det.detected.sum()), int(ref.sum()), chance, offset))
    return scores


def run_ventricle_qc(
    raw_maps: dict[str, Path], reference_ventricles: Path | None = None, prior_probability: Path | None = None
) -> VentricleQC | None:
    """Detect ventricles in every metabolite map and, given the subject's own
    ventricles as a mask on the same native grid (see
    :func:`ventricle_reference_mask`), score each detection.
    `prior_probability` is the registered atlas prior (see
    :func:`ventricle_prior`). Returns None when the atlas prior or template
    brain mask is unavailable.
    """
    found = detect_ventricles(raw_maps, prior_probability)
    if found is None:
        return None
    detections, placement = found
    result = VentricleQC(detections=detections, placement=placement)
    if reference_ventricles is not None and Path(reference_ventricles).exists():
        result.dice = score_detections(detections, load_canonical(reference_ventricles)[0] > 0.5)
    return result


def resample_ventricle_prior(
    raw_t1: Path, mrsi_reference: Path, mni_to_t1: list[Path], t1_to_mrsi: list[Path], out_path: Path, scratch_dir: Path,
    threads: int | None = None,
) -> Path | None:
    """The Harvard-Oxford lateral-ventricle probability (0-100) on the MRSI grid,
    carried MNI -> T1w -> MRSI with the run's own transforms.

    Two resamplings, as in the calibration: onto the T1w grid with the inverse
    T1w-to-template transform, then onto the MRSI grid with the inverse
    MRSI-to-T1w transform. Returns None when FSL's atlas is unavailable.
    """
    import nibabel as nib

    from mrsiprep.registration.transforms import apply_image_transform

    prior = lateral_ventricle_prior()
    if prior is None:
        return None
    scratch_dir.mkdir(parents=True, exist_ok=True)
    prior_mni = scratch_dir / "latventprior_space-MNI_probseg.nii.gz"
    prior_t1 = scratch_dir / "latventprior_space-T1w_probseg.nii.gz"
    nib.save(nib.Nifti1Image(prior[0].astype(np.float32), prior[1]), str(prior_mni))
    apply_image_transform(raw_t1, prior_mni, mni_to_t1, prior_t1, interpolation="linear", threads=threads)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    return apply_image_transform(mrsi_reference, prior_t1, t1_to_mrsi, out_path, interpolation="linear", threads=threads)


def ventricle_prior(
    config, subject: str, session: str | None, raw_t1: Path, mrsi_reference: Path, mni_to_t1: list[Path], t1_to_mrsi: list[Path]
) -> Path | None:
    """Pipeline wrapper around :func:`resample_ventricle_prior`, written to the
    work directory and reused unless ``--overwrite``. Returns None when a
    transform or input is missing, so the QC falls back to header placement.
    """
    if not mni_to_t1 or not t1_to_mrsi or raw_t1 is None or mrsi_reference is None:
        return None
    from mrsiprep.io.naming import resampling_work_path

    out = resampling_work_path(config.work_dir, subject, session, label="latventprior", suffix_override="probseg")
    if out.exists() and not getattr(config, "overwrite", False):
        return out
    try:
        return resample_ventricle_prior(
            raw_t1, mrsi_reference, mni_to_t1, t1_to_mrsi, out, out.parent / "latventprior", threads=getattr(config, "nthreads", None)
        )
    except (FileNotFoundError, RuntimeError, OSError):
        return None


def resample_reference_ventricles(
    labels: np.ndarray, t1_img, mrsi_reference: Path, t1_to_mrsi: list[Path], out_path: Path, scratch_dir: Path, threads: int | None = None
) -> Path:
    """SynthSeg lateral ventricles on the native MRSI grid, from explicit inputs.

    ``labels`` is a SynthSeg label array on ``t1_img``'s grid. The left + right
    lateral-ventricle labels become a binary T1w-space mask, resampled through
    ``t1_to_mrsi`` (the inverse MRSI->T1w transform) with linear interpolation
    and thresholded at 0.5. Intermediate files go to ``scratch_dir``.
    """
    import nibabel as nib

    from mrsiprep.registration.transforms import apply_image_transform
    from mrsiprep.utils.images import save_nifti

    scratch_dir.mkdir(parents=True, exist_ok=True)
    t1_mask = scratch_dir / "latvent_space-T1w_mask.nii.gz"
    fraction = scratch_dir / "latvent_space-mrsi_probseg.nii.gz"
    save_nifti(np.isin(labels, SYNTHSEG_LATERAL_VENTRICLE_LABELS).astype(np.uint8), t1_img, t1_mask, dtype=np.uint8)
    apply_image_transform(mrsi_reference, t1_mask, t1_to_mrsi, fraction, interpolation="linear", threads=threads)
    frac_img = nib.load(str(fraction))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    save_nifti(np.asarray(frac_img.dataobj) > 0.5, frac_img, out_path, dtype=np.uint8)
    return out_path


def ventricle_reference_mask(config, subject: str, session: str | None, raw_t1: Path, mrsi_reference: Path, t1_to_mrsi: list[Path]) -> Path | None:
    """Pipeline wrapper around :func:`resample_reference_ventricles`.

    Loads the run's cached SynthSeg labels and writes the result as the
    ``space-mrsi_label-latvent_mask`` confound (reused on later runs unless
    ``--overwrite``). Returns None, so the caller simply omits the Dice
    scores, when no SynthSeg labels or transform exist (e.g. the CAT12
    tissue backend).
    """
    if not t1_to_mrsi or raw_t1 is None or mrsi_reference is None:
        return None
    import nibabel as nib

    from mrsiprep.io.naming import mrsi_derivative, resampling_work_path
    from mrsiprep.tissue.synthseg_fast import run_or_load_synthseg_labels

    out = mrsi_derivative(config.derivative_dir, subject, session, space="mrsi", label="latvent", suffix_override="mask")
    if out.exists() and not getattr(config, "overwrite", False):
        return out
    try:
        labels = run_or_load_synthseg_labels(config, subject, session, raw_t1)
    except (FileNotFoundError, RuntimeError, OSError):
        return None
    scratch = resampling_work_path(config.work_dir, subject, session, label="latvent", suffix_override="mask").parent
    return resample_reference_ventricles(
        labels, nib.load(str(raw_t1)), mrsi_reference, t1_to_mrsi, out, scratch, threads=getattr(config, "nthreads", None)
    )


def write_ventricle_qc_tsv(result: VentricleQC, out_path: Path) -> Path:
    """One row per metabolite plus a median row.

    Columns: excess Dice (the score), Dice, shuffled-map Dice, the best
    offset (canonical x/y/z voxels), detected and reference voxel counts, and
    the prior placement used.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", newline="") as handle:
        writer = csv.writer(handle, delimiter="\t", lineterminator="\n")
        writer.writerow([
            "metabolite", "dice_excess", "dice", "dice_shuffled", "offset_x", "offset_y", "offset_z",
            "n_detected", "n_reference", "placement",
        ])
        for row in result.dice:
            writer.writerow([
                row.metabolite, round(row.excess, 4), round(row.dice, 4), round(row.dice_shuffled, 4), *row.offset,
                row.n_detected, row.n_reference, result.placement,
            ])
        if result.dice:
            median_shuffled = float(np.median([row.dice_shuffled for row in result.dice]))
            writer.writerow([
                "median", round(result.median_excess, 4), round(result.median_dice, 4), round(median_shuffled, 4),
                *(f"{v:g}" for v in result.median_offset), "", "", result.placement,
            ])
    return out_path
