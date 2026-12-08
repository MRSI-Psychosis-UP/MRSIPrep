"""Synthetic data for the MRSIPrep pipeline animation.

Everything here is fake: one procedurally generated axial brain slice, its
tissue maps, five metabolite maps on a coarse MRSI grid with their quality
maps, and the result of every pipeline stage the animation shows. Each stage
is a miniature of the real algorithm (local-median spike repair, harmonic
in-painting, quality masking, tissue-fraction PVC, parcel extraction,
CRLB-scaled Monte Carlo perturbation, Spearman similarity), so the pictures in
the video are computed, not drawn. No subject data is involved.
"""

from __future__ import annotations

import warnings
from dataclasses import dataclass
from functools import lru_cache

import matplotlib
import numpy as np
from scipy import ndimage

N = 384                # anatomical grid (pixels per side)
BLOCK = 12             # anatomical pixels per MRSI voxel
M = N // BLOCK         # MRSI grid (32 x 32)
METABOLITES = ["tNAA", "tCr", "tCho", "Glx", "Ins"]
PSF_SIGMA = 0.55 * BLOCK  # MRSI point-spread function (anatomical pixels)
METABOLITE_CMAPS = {"tNAA": "plasma", "tCr": "inferno", "tCho": "viridis", "Glx": "YlGn_r", "Ins": "RdPu_r"}
REF_MET = "tCr"

# Typical fit precision differs by metabolite: singlets fit tightly, coupled spin systems less so.
CRLB_BASE = {"tNAA": 1.5, "tCr": 2.0, "tCho": 4.0, "Glx": 7.0, "Ins": 5.0}

# Quality thresholds: MRSIPrep's 1H nucleus defaults (config/nuclei.json).
CRLB_MAX = 20.0
SNR_MIN = 4.0
FWHM_MAX_PPM = 0.1

# Connectivity defaults (config/settings.py).
N_PERTURBATIONS = 50
SIGMA_SCALE = 2.0

BG, SCALP, SKULL, CSF, GM, WM, DGM = range(7)


# --------------------------------------------------------------------------- geometry
def ellipse_radius(phi, a, b):
    return a * b / np.sqrt((b * np.cos(phi)) ** 2 + (a * np.sin(phi)) ** 2)


def envelope_radius(phi):
    """Smooth outer brain envelope (no gyri): wider posteriorly, slightly asymmetric."""
    return ellipse_radius(phi, 0.62, 0.80) * (1 - 0.045 * np.sin(phi) + 0.015 * np.cos(phi) + 0.02 * np.sin(3 * phi + 0.4))


def subject_brain_radius(phi):
    """Pial surface of the subject: envelope plus gyral bumps."""
    return 0.97 * envelope_radius(phi) * (1 + 0.012 * np.sin(17 * phi + 1.1) + 0.008 * np.sin(29 * phi + 2.0))


def template_brain_radius(phi):
    """MNI-like template outline: symmetric, smoother and rounder than the subject."""
    return ellipse_radius(phi, 0.71, 0.79) * (1 - 0.04 * np.sin(phi)) * (1 + 0.004 * np.cos(4 * phi))


WARP_A = 0.09


def warp_profile(u, phi):
    """Interior part of the subject->template warp along each ray: u in [0, 1] -> [0, 1].

    Fixes the centre and the outline (u = 0, 1) and pushes the interior in or
    out depending on direction, so the deformation is visibly nonlinear.
    Monotonic in u since WARP_A * pi < 1.
    """
    return u + WARP_A * np.sin(np.pi * u) * np.cos(2 * phi + 0.5)


def inverse_warp_profile(v, phi, iters: int = 8):
    u = np.array(v, dtype=float)
    c = np.cos(2 * phi + 0.5)
    for _ in range(iters):
        u = u - (u + WARP_A * np.sin(np.pi * u) * c - v) / (1 + WARP_A * np.pi * np.cos(np.pi * u) * c)
    return u


_GYR_RNG = np.random.default_rng(5)
_GYR_K = np.arange(13, 37)
_GYR_A = _GYR_RNG.uniform(0.25, 1.0, len(_GYR_K)) / np.sqrt(_GYR_K / 13)
_GYR_P = _GYR_RNG.uniform(0, 2 * np.pi, len(_GYR_K))
_PHI_FINE = np.linspace(-np.pi, np.pi, 4096, endpoint=False)


def _gyri_raw(phi):
    phi = np.asarray(phi)
    return sum(a * np.sin(k * phi + p) for k, a, p in zip(_GYR_K, _GYR_A, _GYR_P))


_GYR_MAX = np.abs(_gyri_raw(_PHI_FINE)).max()


def gyri(phi):
    """Irregular gyral pattern in [-1, 1] around the brain (crowns > 0, fundi < 0)."""
    return _gyri_raw(phi) / _GYR_MAX


def sulcus_angles():
    g = gyri(_PHI_FINE)
    is_min = (g < np.roll(g, 1)) & (g < np.roll(g, -1)) & (g < -0.05)
    return _PHI_FINE[is_min]


def wm_radius(phi):
    return subject_brain_radius(phi) * (0.815 + 0.105 * gyri(phi))


def grid(n: int = N):
    c = (np.arange(n) + 0.5) / n * 2 - 1
    x, y = np.meshgrid(c, -c)  # row 0 is the top of the image (anterior)
    return x, y


def _rot_ellipse(x, y, cx, cy, a, b, angle_deg):
    t = np.deg2rad(angle_deg)
    dx, dy = x - cx, y - cy
    u = dx * np.cos(t) + dy * np.sin(t)
    v = -dx * np.sin(t) + dy * np.cos(t)
    return (u / a) ** 2 + (v / b) ** 2 < 1


def _bilateral(x, y, cx, cy, a, b, angle_deg):
    return _rot_ellipse(x, y, cx, cy, a, b, angle_deg) | _rot_ellipse(x, y, -cx, cy, a, b, -angle_deg)


# Deep grey matter: (name, cx, cy, a, b, angle) for the right hemisphere (x > 0).
DEEP_NUCLEI = [
    ("caudate", 0.135, 0.165, 0.040, 0.085, -20),
    ("putamen", 0.265, 0.020, 0.048, 0.140, 8),
    ("thalamus", 0.085, -0.115, 0.068, 0.105, 0),
]
VENTRICLES = [
    (0.072, 0.170, 0.034, 0.135, -18),   # frontal horns
    (0.150, -0.305, 0.030, 0.105, 28),   # occipital horns / trigone
]


@lru_cache(maxsize=None)
def anatomy():
    x, y = grid()
    r, phi = np.hypot(x, y), np.arctan2(y, x)
    env = envelope_radius(phi)
    pial = subject_brain_radius(phi)
    labels = np.zeros((N, N), np.uint8)
    labels[r < env * 1.21] = SCALP
    labels[r < env * 1.12] = SKULL
    labels[r < env * 1.04] = CSF
    brain = r < pial
    labels[brain] = GM
    labels[brain & (r < wm_radius(phi))] = WM

    # medial cortex and the interhemispheric fissure
    medial = brain & ((y > 0.30) | (y < -0.50))
    labels[medial & (np.abs(x) < 0.075)] = GM
    labels[(r < env * 1.04) & ((y > 0.28) | (y < -0.48)) & (np.abs(x) < 0.011)] = CSF

    # sulci: thin CSF clefts from the pial surface down to each gyral fundus
    dphi = np.abs(np.angle(np.exp(1j * (phi[..., None] - sulcus_angles()[None, None, :])))).min(axis=-1)
    depth = np.clip((r - wm_radius(phi)) / np.maximum(pial - wm_radius(phi), 1e-3), 0, 1)
    sulci = brain & (dphi * r < 0.003 + 0.006 * depth) & (r > wm_radius(phi) + 0.010) & (np.abs(x) > 0.08)
    labels[sulci] = CSF
    diploe = (r > env * 1.065) & (r < env * 1.085)

    deep = np.zeros((N, N), np.uint8)  # 1..3 right, 4..6 left
    for k, (_, cx, cy, a, b, ang) in enumerate(DEEP_NUCLEI):
        right = _rot_ellipse(x, y, cx, cy, a, b, ang)
        left = _rot_ellipse(x, y, -cx, cy, a, b, -ang)
        labels[right | left] = DGM
        deep[right] = k + 1
        deep[left] = k + 4
    ventricles = np.zeros((N, N), bool)
    for cx, cy, a, b, ang in VENTRICLES:
        ventricles |= _bilateral(x, y, cx, cy, a, b, ang)
    ventricles |= _rot_ellipse(x, y, 0.0, -0.06, 0.011, 0.085, 0)  # third ventricle
    labels[ventricles] = CSF
    deep[ventricles] = 0

    brainmask = r < pial
    return x, y, labels, brainmask, deep, diploe


@lru_cache(maxsize=None)
def t1w():
    x, y, labels, _, _, diploe = anatomy()
    lut = np.array([0.0, 0.72, 0.06, 0.10, 0.50, 0.84, 0.60])
    img = lut[labels]
    img[diploe & (labels == SKULL)] = 0.32
    rng = np.random.default_rng(1)
    texture = ndimage.gaussian_filter(rng.normal(0, 1, img.shape), 6)
    img = img * (1 + 0.6 * texture / texture.std() * 0.04)
    img = ndimage.gaussian_filter(img, 0.8)
    img *= 1 + 0.07 * x - 0.05 * y
    img += rng.normal(0, 0.012, img.shape) * (labels > 0)
    return np.clip(img, 0, 1)


@lru_cache(maxsize=None)
def t1w_brain():
    return t1w() * ndimage.gaussian_filter(anatomy()[3].astype(float), 0.8)


@lru_cache(maxsize=None)
def tissue_probmaps():
    """High-resolution GM/WM/CSF probabilities (CSF only inside the skull)."""
    _, _, labels, _, _, _ = anatomy()
    gm = ndimage.gaussian_filter(np.isin(labels, (GM, DGM)).astype(float), 1.0)
    wm = ndimage.gaussian_filter((labels == WM).astype(float), 1.0)
    csf = ndimage.gaussian_filter((labels == CSF).astype(float), 1.0)
    total = gm + wm + csf
    total[total == 0] = 1
    return {"GM": gm / total * (labels >= CSF), "WM": wm / total * (labels >= CSF), "CSF": csf / total * (labels >= CSF)}


def warp_to_template(img: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Resample a hi-res subject image into the template outline.

    The warp scales every ray from the centre so the subject's pial outline
    lands on the template outline; it is the image-space inverse of the
    point warp the animation applies to the deformation grid.
    """
    x, y = grid()
    r, phi = np.hypot(x, y), np.arctan2(y, x)
    v = r / template_brain_radius(phi)
    u = inverse_warp_profile(np.clip(v, 0, 1), phi)
    src = u * subject_brain_radius(phi)
    col = (src * np.cos(phi) + 1) / 2 * N - 0.5
    row = (1 - src * np.sin(phi)) / 2 * N - 0.5
    out = ndimage.map_coordinates(img, [row, col], order=1, mode="constant")
    inside = v <= 1
    out[~inside] = 0
    return out, inside


def upsample_smooth(lowres: np.ndarray) -> np.ndarray:
    """MRSI grid -> anatomical grid with linear interpolation (what 'resampling' produces)."""
    return ndimage.zoom(lowres, BLOCK, order=1, mode="nearest")


def block_mean(a: np.ndarray, block: int = BLOCK) -> np.ndarray:
    n = a.shape[0] // block
    return a.reshape(n, block, n, block).mean(axis=(1, 3))


# --------------------------------------------------------------------------- MRSI
# Relative concentrations per tissue for (tNAA, tCr, tCho, Glx, Ins).
CONC = {
    GM: np.array([9.0, 8.0, 1.5, 10.5, 5.4]),
    WM: np.array([8.6, 5.6, 2.1, 6.4, 6.2]),
    DGM: np.array([8.2, 8.8, 2.2, 8.6, 4.6]),
}


@lru_cache(maxsize=None)
def true_maps():
    """Noise-free high-resolution metabolite distribution."""
    x, y, labels, _, _, _ = anatomy()
    fields = [
        1 + 0.10 * y + 0.04 * x,
        1 - 0.16 * y + 0.06 * np.sin(3 * x),
        1 + 0.28 * y - 0.06 * x,
        1 - 0.24 * y + 0.10 * np.cos(4 * y),
        1 + 0.12 * x - 0.14 * y + 0.12 * np.abs(x),
    ]
    out = {}
    for m, met in enumerate(METABOLITES):
        img = np.zeros((N, N))
        for tissue, conc in CONC.items():
            img[labels == tissue] = conc[m]
        out[met] = img * fields[m]
    return out


@lru_cache(maxsize=None)
def mrsi_geometry():
    _, _, _, brainmask, _, _ = anatomy()
    frac = block_mean(brainmask.astype(float))
    mask = frac > 0.45
    probs = tissue_probmaps()
    fractions = {k: block_mean(v) for k, v in probs.items()}
    xs, ys = grid(M)
    edge = ndimage.distance_transform_edt(mask)
    return mask, fractions, xs, ys, edge


@lru_cache(maxsize=None)
def raw_mrsi():
    """Simulated acquisition: PSF blur, MRSI-grid sampling, noise, spikes, failed fits."""
    mask, _, xs, ys, edge = mrsi_geometry()
    rng = np.random.default_rng(7)
    maps, crlb = {}, {}
    inside = np.argwhere(mask & (edge > 2))
    lipid = rng.uniform(0, 1, mask.shape) ** 1.5 * 34 * np.exp(-(edge - 1) / 0.6)
    spike_vox = inside[rng.choice(len(inside), 7, replace=False)]
    hole_vox = inside[rng.choice(len(inside), 4, replace=False)]
    for met in METABOLITES:
        hr = ndimage.gaussian_filter(true_maps()[met], PSF_SIGMA)
        lr = block_mean(hr)
        mean = lr[mask].mean()
        lr = lr + rng.normal(0, 0.035 * mean, lr.shape)
        lr[~mask] = 0
        for i, j in spike_vox[rng.permutation(len(spike_vox))[:5]]:
            lr[i, j] *= rng.uniform(2.3, 3.4)
        for i, j in hole_vox:
            lr[i, j] = np.nan
        maps[met] = lr
        c = CRLB_BASE[met] + 2.5 * mean / np.clip(np.nan_to_num(lr, nan=mean), 0.2 * mean, None) + lipid
        c = c + rng.normal(0, 0.6, c.shape)
        c[~mask] = 0
        crlb[met] = np.clip(c, 1, 60)
    clean_ref = block_mean(ndimage.gaussian_filter(true_maps()[REF_MET], PSF_SIGMA))
    snr = 15 * np.clip(clean_ref / clean_ref[mask].mean(), 0, 1.5) * rng.uniform(0.85, 1.15, mask.shape)
    snr *= 1 - 0.55 * np.exp(-(edge - 1) / 0.7)
    snr[~mask] = 0
    fwhm = 0.055 + 0.075 * np.exp(-((xs / 0.22) ** 2 + ((ys - 0.66) / 0.12) ** 2)) + 0.03 * np.exp(-(edge - 1) / 0.8)
    fwhm[~mask] = 0
    return maps, crlb, snr, fwhm, spike_vox, hole_vox


def _harmonic_inpaint(img: np.ndarray, holes: np.ndarray, iters: int = 300) -> np.ndarray:
    out = img.copy()
    out[holes] = np.nanmean(img)
    kernel = np.array([[0, 1, 0], [1, 0, 1], [0, 1, 0]]) / 4.0
    for _ in range(iters):
        out[holes] = ndimage.convolve(out, kernel, mode="nearest")[holes]
    return out


def _masked_smooth(img: np.ndarray, mask: np.ndarray, sigma: float) -> np.ndarray:
    num = ndimage.gaussian_filter(np.where(mask, img, 0.0), sigma)
    den = ndimage.gaussian_filter(mask.astype(float), sigma)
    return np.where(mask, num / np.maximum(den, 1e-6), 0.0)


@dataclass
class SpikeFilterResult:
    raw: np.ndarray
    spikes: np.ndarray        # bool: voxels flagged as spikes
    holes: np.ndarray         # bool: voxels with missing fits
    repaired: np.ndarray      # after local-median spike repair
    inpainted: np.ndarray     # after in-painting the holes
    smoothed: np.ndarray      # after masked smoothing (final)


@lru_cache(maxsize=None)
def spike_filter(met: str) -> SpikeFilterResult:
    mask = mrsi_geometry()[0]
    raw = raw_mrsi()[0][met]
    holes = np.isnan(raw) & mask
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # all-NaN windows outside the brain
        local_med = ndimage.generic_filter(np.where(mask, raw, np.nan), np.nanmedian, size=3, mode="constant", cval=np.nan)
    vals = raw[mask & ~holes]
    mad = np.median(np.abs(vals - np.median(vals)))
    spikes = mask & ~holes & (raw - local_med > 4 * 1.4826 * mad)
    repaired = raw.copy()
    repaired[spikes] = local_med[spikes]
    inpainted = _harmonic_inpaint(np.where(mask, repaired, 0.0), holes)
    inpainted[~mask] = 0
    smoothed = _masked_smooth(inpainted, mask, 0.55)
    return SpikeFilterResult(raw, spikes, holes, repaired, inpainted, smoothed)


# --------------------------------------------------------------------------- T1 saturation correction
# mrsiprep.mrsi.t1_correction. Acquisition values are those of a short-TR FID-MRSI
# protocol; T1s are the 3 T entries of mrsiprep/config/t1_literature.json
# (NAANAAG, CrPCr, GPCPCh, GluGln, Ins).
ACQ_TR_S = 0.45
ACQ_FLIP_DEG = 27.0
ACQ_B0_T = 3.0
T1_LITERATURE_S = {"tNAA": 1.38, "tCr": 1.38, "tCho": 1.06, "Glx": 0.96, "Ins": 1.01}


def ernst_factor(tr_s, flip_deg, t1_s):
    """S0 / S for the spoiled steady state (mrsiprep.mrsi.t1_correction.ernst_saturation_factor)."""
    alpha = np.radians(flip_deg)
    e1 = np.exp(-tr_s / t1_s)
    return (1 - np.cos(alpha) * e1) / (np.sin(alpha) * (1 - e1))


@lru_cache(maxsize=None)
def b1_flip_map() -> np.ndarray:
    """Measured flip angle (B1+) on the MRSI grid: centre-bright, as at high field."""
    mask, _, xs, ys, _ = mrsi_geometry()
    rel = 1.12 - 0.36 * ((xs / 0.78) ** 2 + ((ys + 0.04) / 0.86) ** 2) + 0.05 * xs
    return np.where(mask, ACQ_FLIP_DEG * rel, 0.0)


def t1_correction(met: str, mode: str = "literature"):
    """(factor, corrected map): a scalar factor in 'literature' mode, a map in 'voxelwise' mode."""
    mask = mrsi_geometry()[0]
    t1 = T1_LITERATURE_S[met]
    if mode == "literature":
        factor = float(ernst_factor(ACQ_TR_S, ACQ_FLIP_DEG, t1))
    else:
        with np.errstate(divide="ignore", invalid="ignore"):
            factor = np.where(mask, ernst_factor(ACQ_TR_S, b1_flip_map(), t1), 0.0)
    return factor, spike_filter(met).smoothed * factor


@lru_cache(maxsize=None)
def quality_masks():
    mask = mrsi_geometry()[0]
    _, crlb, snr, fwhm, _, _ = raw_mrsi()
    fail_crlb = mask & (crlb[REF_MET] > CRLB_MAX)
    fail_snr = mask & (snr < SNR_MIN)
    fail_fwhm = mask & (fwhm > FWHM_MAX_PPM)
    keep = mask & ~(fail_crlb | fail_snr | fail_fwhm)
    return fail_crlb, fail_snr, fail_fwhm, keep


def lateral_ventricles_hr() -> np.ndarray:
    x, y = grid()
    lv = np.zeros((N, N), bool)
    for cx, cy, a, b, ang in VENTRICLES:
        lv |= _bilateral(x, y, cx, cy, a, b, ang)
    return lv


@dataclass
class VentricleQC:
    reference: np.ndarray       # subject's own lateral ventricles on the MRSI grid
    prior: np.ndarray           # coarse atlas prior placed in native space
    search: np.ndarray          # dilated prior: where dark voxels are looked for
    detected: dict              # metabolite -> detected dark voxels
    dice: dict                  # metabolite -> Dice(detected, reference)

    @property
    def median_dice(self) -> float:
        return float(np.median(list(self.dice.values())))


DICE_GOOD = 0.15  # mrsiprep.qc.ventricles.DICE_GOOD


@lru_cache(maxsize=None)
def ventricle_qc() -> VentricleQC:
    """Mirror of mrsiprep.qc.ventricles: in each raw map, keep voxels darker
    than the 35th percentile of a shell around a dilated ventricle prior, then
    score them by Dice against the subject's own (SynthSeg) lateral ventricles."""
    mask = mrsi_geometry()[0]
    reference = (block_mean(lateral_ventricles_hr().astype(float)) >= 0.3) & mask
    prior = (ndimage.shift(reference.astype(float), (0.6, -0.5), order=0) > 0.5) & mask  # coarse, slightly misplaced
    search = ndimage.binary_dilation(prior, iterations=2) & mask
    shell = ndimage.binary_dilation(search, iterations=1) & ~search & mask
    detected, scores = {}, {}
    for met in METABOLITES:
        raw = raw_mrsi()[0][met]
        signal = np.where(np.isnan(raw), np.nanmedian(raw[mask]), raw)
        found = search & (signal <= np.percentile(signal[shell], 35))
        detected[met] = found
        total = found.sum() + reference.sum()
        scores[met] = float(2 * (found & reference).sum() / total) if total else 0.0
    return VentricleQC(reference, prior, search, detected, scores)


@lru_cache(maxsize=None)
def pvc_maps():
    """Partial-volume correction in the spirit of RBV/GTM: divide out the
    PSF-blurred tissue (GM+WM) fraction, so CSF dilution and edge blurring
    are undone; voxels that are mostly CSF are dropped."""
    keep = quality_masks()[3]
    _, _, labels, _, _, _ = anatomy()
    tissue = np.isin(labels, (GM, WM, DGM)).astype(float)
    ftis_psf = block_mean(ndimage.gaussian_filter(tissue, PSF_SIGMA))
    valid = keep & (ftis_psf >= 0.4)
    gain = 1 / np.clip(ftis_psf, 0.7, 1.0)  # bounded, as MRSIPrep bounds PETPVC overshoot
    out = {}
    for met in METABOLITES:
        corr = np.where(valid, preproc_maps()[met] * gain, 0.0)
        out[met] = _masked_smooth(corr, valid, 0.35)
    return out


@lru_cache(maxsize=None)
def preproc_maps():
    """Spike-filtered, QC-masked maps (pre-PVC)."""
    keep = quality_masks()[3]
    return {met: np.where(keep, spike_filter(met).smoothed, 0.0) for met in METABOLITES}


# --------------------------------------------------------------------------- parcellation
N_SECTORS = 8
DEEP_NAMES = [d[0] for d in DEEP_NUCLEI]


@lru_cache(maxsize=None)
def parcellation():
    """Cortical sectors (8 per hemisphere, front to back) plus 3 deep nuclei per hemisphere.

    Returns (hi-res label map, parcel names, parcel RGB colours). Parcel ids run
    1..22: left cortex 1-8, left deep 9-11, right cortex 12-19, right deep 20-22.
    """
    x, y, labels, _, deep, _ = anatomy()
    phi = np.arctan2(y, x)
    parc = np.zeros((N, N), np.int32)
    cortex = labels == GM
    left = x < 0
    # angle measured from anterior (0) to posterior (pi) on each side
    ang = np.mod(np.where(left, np.mod(phi, 2 * np.pi) - np.pi / 2, np.pi / 2 - phi), 2 * np.pi)
    sector = np.clip((ang / np.pi * N_SECTORS).astype(int), 0, N_SECTORS - 1)
    parc[cortex & left] = 1 + sector[cortex & left]
    parc[cortex & ~left] = 12 + sector[cortex & ~left]
    for k in range(3):
        parc[deep == k + 4] = 9 + k    # left deep
        parc[deep == k + 1] = 20 + k   # right deep
    lobes = ["frontal pole", "sup. frontal", "mid. frontal", "precentral", "postcentral", "parietal", "lat. occipital", "occipital pole"]
    names = [f"L {n}" for n in lobes] + [f"L {n}" for n in DEEP_NAMES] + [f"R {n}" for n in lobes] + [f"R {n}" for n in DEEP_NAMES]
    cmap = matplotlib.colormaps["turbo"]
    cortical = [cmap(0.08 + 0.84 * k / (N_SECTORS - 1))[:3] for k in range(N_SECTORS)]
    deep_cols = [(0.55, 0.85, 1.0), (1.0, 0.55, 0.8), (0.6, 1.0, 0.6)]
    shade = lambda c, f: tuple(min(1.0, v * f) for v in c)
    colors = [shade(c, 0.92) for c in cortical] + [shade(c, 0.92) for c in deep_cols] + [shade(c, 1.08) for c in cortical] + [shade(c, 1.08) for c in deep_cols]
    return parc, names, np.array(colors)


@lru_cache(maxsize=None)
def mrsi_parcellation():
    """Majority vote of the anatomical parcellation inside each MRSI voxel."""
    parc, _, _ = parcellation()
    keep = quality_masks()[3]
    n_parc = parc.max()
    blocks = parc.reshape(M, BLOCK, M, BLOCK).transpose(0, 2, 1, 3).reshape(M, M, -1)
    out = np.zeros((M, M), np.int32)
    for i in range(M):
        for j in range(M):
            counts = np.bincount(blocks[i, j], minlength=n_parc + 1)
            counts[0] = 0
            if counts.max() >= 0.12 * BLOCK * BLOCK:
                out[i, j] = counts.argmax()
    out[~mrsi_geometry()[0]] = 0
    return out


def parcel_centroids_hr():
    """Parcel centroids in normalised (x, y) coordinates."""
    parc, _, _ = parcellation()
    x, y = grid()
    ids = np.arange(1, parc.max() + 1)
    cx = ndimage.mean(x, parc, ids)
    cy = ndimage.mean(y, parc, ids)
    return np.stack([cx, cy], axis=1)


# --------------------------------------------------------------------------- profiles & connectivity
@lru_cache(maxsize=None)
def sampling_voxel() -> tuple[int, int]:
    """An interior (lipid-free) voxel in left frontal white matter, used to show the draws."""
    edge = mrsi_geometry()[4]
    xs, ys = grid(M)
    cand = np.argwhere(quality_masks()[3] & (edge >= 4))
    d = [(xs[i, j] + 0.25) ** 2 + (ys[i, j] - 0.35) ** 2 for i, j in cand]
    i, j = cand[int(np.argmin(d))]
    return int(i), int(j)


@lru_cache(maxsize=None)
def metabolic_profiles(n_perturbations: int = N_PERTURBATIONS, seed: int = 3):
    """Mirror of mrsiprep.connectivity.compute_metabolic_profiles on the MRSI grid.

    Returns (features [P x (n_met * K)] ordered metabolite-major, one example
    perturbed tCr map per k for the first few k, and every draw at
    sampling_voxel() as an array [n_met x K]).
    """
    signals = np.stack([pvc_maps()[m] for m in METABOLITES])
    crlbs = np.stack([raw_mrsi()[1][m] for m in METABOLITES])
    keep = pvc_maps()[REF_MET] > 0
    atlas = np.where(keep, mrsi_parcellation(), 0)
    ids = np.arange(1, parcellation()[0].max() + 1)
    rng = np.random.default_rng(seed)
    samples, examples, draws = [], [], []
    vi, vj = sampling_voxel()
    for k in range(n_perturbations):
        pert = []
        for s, c in zip(signals, crlbs):
            sigma = np.clip(s * c / 100 * SIGMA_SCALE, 0, None)
            noisy = np.clip(rng.normal(s, sigma), 0, s.mean() + 3 * s.std())
            noisy[~keep] = 0
            pert.append(noisy)
        pert = np.stack(pert)
        draws.append(pert[:, vi, vj])
        if k < 6:
            examples.append(pert[METABOLITES.index(REF_MET)])
        z = (pert - pert.mean(axis=(1, 2), keepdims=True)) / pert.std(axis=(1, 2), keepdims=True)
        means = np.stack([ndimage.mean(zm, atlas, ids) for zm in z])  # (n_met, P)
        samples.append(means)
    stacked = np.stack(samples)                       # (K, n_met, P)
    features = stacked.transpose(2, 1, 0).reshape(len(ids), -1)
    return features, examples, np.stack(draws, axis=1)


def spearman(features: np.ndarray) -> np.ndarray:
    ranks = np.argsort(np.argsort(features, axis=1), axis=1).astype(float)
    return np.corrcoef(ranks)


@lru_cache(maxsize=None)
def similarity():
    return spearman(metabolic_profiles()[0])


# --------------------------------------------------------------------------- rendering helpers
def to_rgba(data: np.ndarray, cmap: str = "gray", vmin: float | None = None, vmax: float | None = None,
            mask: np.ndarray | None = None, alpha: float = 1.0) -> np.ndarray:
    """Colour-map an array into uint8 RGBA; voxels outside ``mask`` are transparent."""
    data = np.nan_to_num(np.asarray(data, float), nan=0.0)
    if mask is None:
        mask = np.ones(data.shape, bool)
    vals = data[mask] if mask.any() else data.ravel()
    vmin = np.percentile(vals, 1) if vmin is None else vmin
    vmax = np.percentile(vals, 99) if vmax is None else vmax
    norm = np.clip((data - vmin) / max(vmax - vmin, 1e-9), 0, 1)
    rgba = matplotlib.colormaps[cmap](norm)
    rgba[..., 3] = np.where(mask, alpha, 0.0)
    return (rgba * 255).astype(np.uint8)


def solid_rgba(mask: np.ndarray, rgb, alpha: float = 1.0) -> np.ndarray:
    out = np.zeros(mask.shape + (4,), np.uint8)
    out[..., :3] = (np.array(rgb[:3]) * 255).astype(np.uint8)
    out[..., 3] = np.where(mask, int(alpha * 255), 0)
    return out


def label_rgba(labels: np.ndarray, colors: np.ndarray, alpha: float = 1.0) -> np.ndarray:
    out = np.zeros(labels.shape + (4,), np.uint8)
    lut = np.vstack([[0, 0, 0], colors])
    out[..., :3] = (lut[labels] * 255).astype(np.uint8)
    out[..., 3] = np.where(labels > 0, int(alpha * 255), 0)
    return out


def met_range(met: str):
    """Shared display range for one metabolite across all stages."""
    base = preproc_maps()[met]
    vals = base[base > 0]
    return np.percentile(vals, 2), np.percentile(vals, 99.5)
