"""MRSIPrep pipeline animation (Manim Community Edition >= 0.19).

One scene per chapter, plus ``MRSIPrepPipeline`` which plays them all in a
single take. Chapter scenes start and end on identical frames, so rendering
them separately and concatenating (see ``render.sh``) gives the same video.

    manim -ql mrsiprep_pipeline.py Ch06Registration   # quick preview of one chapter
    manim -qh mrsiprep_pipeline.py MRSIPrepPipeline   # whole film, 1080p60

All images are a synthetic phantom computed in ``phantom.py``; no subject data.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import numpy as np  # noqa: E402
from manim import *  # noqa: E402,F403

import phantom as P  # noqa: E402

# --------------------------------------------------------------------------- style
FONT = "Lato"
MONO = "DejaVu Sans Mono"
BG_COLOR = "#0d1117"
TXT = "#e6edf3"
MUTED = "#8b949e"
ANAT = "#79a8f0"      # anatomical preprocessing (blue, as in the docs schematic)
MRSI = "#f2c14e"      # MRSI preprocessing (amber, as in the docs schematic)
OUTC = "#56d4c2"      # derived outputs
NEUTRAL = "#c9d1d9"
RED = "#ff5c5c"
CYAN = "#4dd0e1"
GM_C, WM_C, CSF_C = "#f4a259", "#eef1f4", "#4cc9f0"
POS_C, NEG_C = "#ff7b72", "#58a6ff"
PANEL = "#161b22"

config.background_color = BG_COLOR

IMG_H = 4.6     # brain / MRSI panels
HEAD_H = 4.0    # full-head T1 (chapters 1-2)
LEFT_C = np.array([-3.5, -0.4, 0.0])
RIGHT_C = np.array([3.5, -0.4, 0.0])

CHAPTERS = [
    ("Inputs", NEUTRAL, ["prepare", "mrsi_load"]),
    ("Tissue", ANAT, ["tissue_seg", "anatprep"]),
    ("Spike filter", MRSI, ["spike_filter"]),
    ("T1 correction", MRSI, ["t1_saturation_correction"]),
    ("Quality", MRSI, ["mrsi_quality"]),
    ("Registration", ANAT, ["mrsi_reference", "registration", "resampling", "leakage_qc"]),
    ("PVC", MRSI, ["tissue_probmaps", "tissue_qc", "pvc"]),
    ("Parcellation", ANAT, ["anat_parcellation_qc", "mrsi_parcellation"]),
    ("Profiles", OUTC, ["regional", "metprofiles"]),
    ("Connectivity", OUTC, ["connectivity"]),
    ("Reports", OUTC, ["reports"]),
]
CHAPTER_INDEX = {name: k for k, (name, _, _) in enumerate(CHAPTERS)}
# Shown in a chapter heading next to its steps: work that is not a step of its own
# (ventricle QC is computed with the reports, from the raw maps).
CHAPTER_EXTRA = {"Quality": "+ ventricle QC"}
# mrsiprep/workflows/nipype_engine/nodes.py: STEP_SEQUENCE
STEP_SEQUENCE = [
    "prepare", "tissue_seg", "anatprep", "mrsi_load", "spike_filter", "t1_saturation_correction",
    "mrsi_reference", "mrsi_quality", "registration", "tissue_probmaps", "tissue_qc", "pvc",
    "resampling", "leakage_qc", "anat_parcellation_qc", "mrsi_parcellation", "regional",
    "connectivity", "metprofiles", "reports",
]
STEP_CHAPTER = {step: k for k, (_, _, steps) in enumerate(CHAPTERS) for step in steps}
assert set(STEP_CHAPTER) == set(STEP_SEQUENCE)

HIGHLIGHT_PARCEL = 2    # "L sup. frontal" (1-based parcel id)
PARTNER_PARCEL = 13     # "R sup. frontal"


# --------------------------------------------------------------------------- helpers
# Text is laid out at 2x and scaled down: at small sizes Pango's spacing is
# visibly off ("maps ," / "Inputs :"), and ligatures break glyph spacing.
def T(s: str, size: float = 24, color=TXT, **kw) -> Text:
    return Text(s, font=FONT, font_size=size * 2, color=color, disable_ligatures=True, **kw).scale(0.5)


def M(s: str, size: float = 18, color=MUTED, **kw) -> Text:
    return Text(s, font=MONO, font_size=size * 2, color=color, disable_ligatures=True, **kw).scale(0.5)


def rgb(hex_color: str) -> np.ndarray:
    return np.array(ManimColor(hex_color).to_rgb())


def img(rgba: np.ndarray, height: float, smooth: bool = False) -> ImageMobject:
    m = ImageMobject(rgba)
    m.set_resampling_algorithm(RESAMPLING_ALGORITHMS["bilinear" if smooth else "nearest"])
    m.height = height
    return m


def upsample_nearest(a: np.ndarray, k: int = P.BLOCK) -> np.ndarray:
    return np.repeat(np.repeat(a, k, axis=0), k, axis=1)


def met_rgba(data, met, mask=None, alpha=1.0, vrange=None, cmap=None):
    vmin, vmax = vrange or P.met_range(met)
    data = np.asarray(data, float)
    if mask is None:
        mask = np.nan_to_num(data) > 0
    return P.to_rgba(data, cmap or P.METABOLITE_CMAPS[met], vmin, vmax, mask, alpha)


def prob_rgba(prob: np.ndarray, color: str, gain: float = 1.0) -> np.ndarray:
    out = np.zeros(prob.shape + (4,), np.uint8)
    out[..., :3] = (rgb(color) * 255).astype(np.uint8)
    out[..., 3] = (np.clip(prob * gain, 0, 1) * 255).astype(np.uint8)
    return out


def vox_pos(mob: Mobject, i: int, j: int, n: int = P.M) -> np.ndarray:
    c, w, h = mob.get_center(), mob.width, mob.height
    return c + np.array([((j + 0.5) / n - 0.5) * w, (0.5 - (i + 0.5) / n) * h, 0.0])


def visible_box(mob: Mobject, mask: np.ndarray) -> Rectangle:
    """Invisible rectangle around the non-transparent part of an image showing ``mask``."""
    rows, cols = np.flatnonzero(mask.any(axis=1)), np.flatnonzero(mask.any(axis=0))
    n_r, n_c = mask.shape
    top = mob.get_top()[1] - rows[0] / n_r * mob.height
    bottom = mob.get_top()[1] - (rows[-1] + 1) / n_r * mob.height
    left = mob.get_left()[0] + cols[0] / n_c * mob.width
    right = mob.get_left()[0] + (cols[-1] + 1) / n_c * mob.width
    box = Rectangle(width=right - left, height=top - bottom, stroke_width=0, fill_opacity=0)
    return box.move_to(np.array([(left + right) / 2, (top + bottom) / 2, 0.0]))


MRSI_MASK = P.mrsi_geometry()[0]
BRAIN_MASK = P.anatomy()[3]


def norm_pos(mob: Mobject, x: float, y: float) -> np.ndarray:
    return mob.get_center() + np.array([x * mob.width / 2, y * mob.height / 2, 0.0])


def polar_curve(center, scale, rfunc, color=TXT, width=3.0) -> ParametricFunction:
    center = np.asarray(center, float)
    return ParametricFunction(
        lambda t: center + scale * rfunc(t) * np.array([np.cos(t), np.sin(t), 0.0]),
        t_range=[-PI, PI, 0.01], color=color, stroke_width=width,
    )


def make_warp(center, scale):
    """Point warp taking the subject outline onto the template outline (see phantom.warp_to_template)."""
    center = np.asarray(center, float)

    def f(p):
        v = (p - center) / scale
        r, phi = np.hypot(v[0], v[1]), np.arctan2(v[1], v[0])
        rs, rt = P.subject_brain_radius(phi), P.template_brain_radius(phi)
        u = r / rs
        if u <= 1:
            rn = rt * P.warp_profile(u, phi)
        else:  # fade the warp out beyond the brain so the grid edge stays put
            w = max(0.0, 1 - (u - 1) / 0.45)
            rn = r * (1 + (rt / rs - 1) * w * w * (3 - 2 * w))
        return center + np.array([np.cos(phi), np.sin(phi), 0.0]) * rn * scale

    return f


def histogram(values, edges, width, height, ref_max, color=MRSI, highlight=None, hl_color=CYAN) -> VGroup:
    counts, _ = np.histogram(values, bins=edges)
    bw = width / len(counts)
    bars = VGroup()
    for k, c in enumerate(counts):
        h = max(np.sqrt(c) / np.sqrt(ref_max) * height, 0.004)
        bar = Rectangle(width=bw * 0.86, height=h, stroke_width=0)
        bar.set_fill(hl_color if highlight is not None and highlight[k] else color, 0.9 if c else 0)
        bar.move_to(np.array([k * bw + bw / 2, h / 2, 0.0]))
        bars.add(bar)
    return bars


def met_color(met: str) -> ManimColor:
    return ManimColor.from_rgb(np.array(matplotlib_color(P.METABOLITE_CMAPS[met], 0.7)))


def mask_outline(mob: Mobject, mask: np.ndarray, color, width: float = 3.0, dashed: bool = False) -> VGroup:
    """Voxel-edge outline of a boolean MRSI-grid mask drawn over the image ``mob``."""
    n = mask.shape[0]
    half = mob.height / n / 2
    padded = np.pad(mask, 1)
    sides = ((-1, 0, UL, UR), (1, 0, DL, DR), (0, -1, UL, DL), (0, 1, UR, DR))
    segs = VGroup()
    for i, j in np.argwhere(mask):
        c = vox_pos(mob, i, j, n)
        for di, dj, a, b in sides:
            if not padded[i + 1 + di, j + 1 + dj]:
                if dashed:
                    seg = DashedLine(c + a * half, c + b * half, dash_length=half * 0.55, color=color, stroke_width=width)
                else:
                    seg = Line(c + a * half, c + b * half, color=color, stroke_width=width)
                segs.add(seg)
    return segs


def bar_chart(values, labels, colors, width, height, vmax, fmt="{:.2f}", size=15) -> VGroup:
    """Bars standing on a baseline from ORIGIN to (width, 0): VGroup(axis, bars, values, names)."""
    slot = width / len(values)
    axis = Line(ORIGIN, RIGHT * width, stroke_width=1.5, color=MUTED)
    bars, vals, names = VGroup(), VGroup(), VGroup()
    for k, (v, lab, col) in enumerate(zip(values, labels, colors)):
        h = max(v / vmax * height, 0.01)
        x = slot * (k + 0.5)
        bars.add(Rectangle(width=slot * 0.58, height=h, stroke_width=0).set_fill(col, 0.9).move_to(np.array([x, h / 2, 0])))
        vals.add(T(fmt.format(v), size - 1, TXT).next_to(bars[-1], UP, buff=0.06))
        names.add(T(lab, size, col).move_to(np.array([x, -0.2, 0])))
    return VGroup(axis, bars, vals, names)


def dice_chart(width, height, size=15):
    """Ventricle Dice per metabolite with the pass line: (chart, threshold line, threshold label)."""
    vq = P.ventricle_qc()
    vmax = 0.6
    chart = bar_chart([vq.dice[m] for m in P.METABOLITES], P.METABOLITES, [met_color(m) for m in P.METABOLITES],
                      width, height, vmax, size=size)
    y = P.DICE_GOOD / vmax * height
    line = DashedLine(np.array([-0.05, y, 0]), np.array([width + 0.05, y, 0]), dash_length=0.08, color="#3fb950", stroke_width=2)
    lab = T(f"pass ≥ {P.DICE_GOOD:.2f}", size - 2, "#3fb950").next_to(line, RIGHT, buff=0.08)
    return chart, line, lab


# (ppm, amplitude, linewidth): tNAA 2.01, tCr 3.03 / 3.92, tCho 3.20, Glx 2.35, Ins 3.56
SPECTRUM_PEAKS = [(2.01, 1.0, 0.030), (3.03, 0.58, 0.032), (3.92, 0.30, 0.040), (3.20, 0.50, 0.032),
                  (2.35, 0.17, 0.060), (3.56, 0.24, 0.050)]


def spectrum_panel(center, width=5.4, height=1.9):
    """A spike voxel's spectrum: the fitted baseline (water reference) sags below zero
    under tCr, so the amplitude measured from it overestimates the true peak.

    Returns (static parts, fitted baseline, true-amplitude arrow + label, fitted-amplitude arrow + label)."""
    lo_ppm, hi_ppm = 1.6, 4.2
    x_left = center[0] - width / 2
    y0 = center[1]

    def x_of(ppm):
        return x_left + (hi_ppm - ppm) / (hi_ppm - lo_ppm) * width

    def signal(ppm):
        return sum(a * w ** 2 / ((ppm - p) ** 2 + w ** 2) for p, a, w in SPECTRUM_PEAKS)

    def sag(ppm):
        return -0.34 * np.exp(-((ppm - 3.05) / 0.34) ** 2)

    ppms = np.linspace(hi_ppm, lo_ppm, 520)
    noise = np.random.default_rng(7).normal(0, 0.012, ppms.size)
    data = VMobject().set_points_as_corners([np.array([x_of(p), y0 + (signal(p) + n) * height, 0]) for p, n in zip(ppms, noise)])
    data.set_stroke(TXT, 2.2)
    zero = Line(np.array([x_left, y0, 0]), np.array([x_left + width, y0, 0]), stroke_width=1.5, color=MUTED)
    fitted = DashedVMobject(
        VMobject().set_points_smoothly([np.array([x_of(p), y0 + sag(p) * height, 0]) for p in np.linspace(hi_ppm, lo_ppm, 80)]),
        num_dashes=46,
    ).set_stroke(RED, 2.5)
    tick_y = y0 - 0.62 * height
    ticks = VGroup(*[T(f"{p:.0f}", 13, MUTED).move_to(np.array([x_of(p), tick_y, 0])) for p in (4, 3, 2)])
    ppm_lab = T("ppm", 13, MUTED).move_to(np.array([x_left + width + 0.25, tick_y, 0]))
    peak_labs = VGroup(*[
        T(name, 14, met_color(name)).next_to(np.array([x_of(p), y0 + signal(p) * height, 0]), UP, buff=0.08)
        for name, p in (("tNAA", 2.01), ("tCr", 3.03), ("tCho", 3.20))
    ])
    peak_labs[2].shift(LEFT * 0.2)
    base_labs = VGroup(
        T("true baseline", 13, MUTED).next_to(np.array([x_of(1.72), y0, 0]), DOWN, buff=0.06),
        T("fitted baseline / water reference too low", 13, RED).next_to(np.array([x_of(3.05), y0 + sag(3.05) * height, 0]), DOWN, buff=0.08),
    )
    # Both amplitudes are read off at the tCr peak; the arrows stand just right of it.
    top = y0 + signal(3.03) * height
    xa, xb = x_of(3.03) + 0.2, x_of(3.03) + 0.4
    ppm_b = hi_ppm - (xb - x_left) / width * (hi_ppm - lo_ppm)
    guide = DashedLine(np.array([x_of(3.03), top, 0]), np.array([xb + 0.06, top, 0]), dash_length=0.05, stroke_width=1.5, color=MUTED)
    true_arrow = DoubleArrow(np.array([xa, y0, 0]), np.array([xa, top, 0]), buff=0, stroke_width=2.5, color=WHITE, tip_length=0.12)
    fit_arrow = DoubleArrow(np.array([xb, y0 + sag(ppm_b) * height, 0]), np.array([xb, top, 0]), buff=0, stroke_width=3,
                            color=RED, tip_length=0.12)
    legend_at = np.array([x_left, y0 + 0.9 * height, 0])
    true_key = VGroup(Line(ORIGIN, UP * 0.22, color=WHITE, stroke_width=2.5), T("true tCr amplitude", 13, WHITE)).arrange(RIGHT, buff=0.1)
    fit_key = VGroup(Line(ORIGIN, UP * 0.22, color=RED, stroke_width=3), T("fitted: overestimated", 13, RED)).arrange(RIGHT, buff=0.1)
    true_key.move_to(legend_at, aligned_edge=LEFT)
    fit_key.next_to(true_key, DOWN, buff=0.08, aligned_edge=LEFT)
    static = VGroup(zero, data, ticks, ppm_lab, peak_labs, base_labs[0])
    return static, VGroup(fitted, base_labs[1]), VGroup(guide, true_arrow, true_key), VGroup(fit_arrow, fit_key)


# --------------------------------------------------------------------------- base scene
class PipelineBase(Scene):
    def setup(self):
        self.bar = None
        self.heading = None
        self.caption_mob = None
        self.keep = {}

    # ---- progress bar ---------------------------------------------------
    @staticmethod
    def build_bar() -> VGroup:
        chips = VGroup()
        for name, _, _ in CHAPTERS:
            box = RoundedRectangle(corner_radius=0.09, width=1.2, height=0.38)
            label = T(name, 15)
            if label.width > 1.08:
                label.scale_to_fit_width(1.08)
            chips.add(VGroup(box, label.move_to(box)))
        return chips.arrange(RIGHT, buff=0.06).to_edge(UP, buff=0.2)

    @staticmethod
    def style_chip(chip, k, state):
        box, label = chip
        color = CHAPTERS[k][1]
        if state == "pending":
            box.set_fill(color, 0).set_stroke(MUTED, 1.2, 0.45)
            label.set_color(MUTED).set_opacity(0.6)
        elif state == "active":
            box.set_fill(color, 1).set_stroke(color, 2, 1)
            label.set_color(BG_COLOR).set_opacity(1)
        else:
            box.set_fill(color, 0.16).set_stroke(color, 1.2, 0.75)
            label.set_color(color).set_opacity(0.95)
        return chip

    @staticmethod
    def states(active):
        return ["done" if k < active else "active" if k == active else "pending" for k in range(len(CHAPTERS))]

    def enter(self, name: str):
        i = CHAPTER_INDEX[name]
        if self.bar is None:
            self.bar = self.build_bar()
            for k, (chip, st) in enumerate(zip(self.bar, self.states(i - 1))):
                self.style_chip(chip, k, st)
            self.add(self.bar)
        anims = []
        for k, (chip, st) in enumerate(zip(self.bar, self.states(i))):
            chip.generate_target()
            self.style_chip(chip.target, k, st)
            anims.append(MoveToTarget(chip))
        _, color, steps = CHAPTERS[i]
        head = VGroup(T(f"{i + 1:02d}", 30, color, weight=BOLD), T(name, 30)).arrange(RIGHT, buff=0.22)
        steps_t = M("  ·  ".join(steps), 15)
        if name in CHAPTER_EXTRA:
            steps_t = VGroup(steps_t, T(CHAPTER_EXTRA[name], 16, color)).arrange(RIGHT, buff=0.3)
        heading = VGroup(head, steps_t).arrange(DOWN, aligned_edge=LEFT, buff=0.1)
        heading.to_corner(UL, buff=0.5).shift(DOWN * 0.55)
        self.play(*anims, FadeIn(heading, shift=RIGHT * 0.2), run_time=0.9)
        self.heading = heading

    def caption(self, text: str, run_time: float = 0.6):
        new = T(text, 21).set_opacity(0.92)
        if new.width > 12.8:
            new.scale_to_fit_width(12.8)
        new.to_edge(DOWN, buff=0.28)
        anims = [FadeIn(new, shift=UP * 0.1)]
        if self.caption_mob is not None:
            anims.append(FadeOut(self.caption_mob))
        self.play(*anims, run_time=run_time)
        self.caption_mob = new

    def exit_chapter(self, keep=()):
        kept = {id(m) for m in keep} | {id(self.bar)}
        out = [m for m in self.mobjects if id(m) not in kept]
        if out:
            self.play(*[FadeOut(m) for m in out], run_time=0.7)
        self.heading = self.caption_mob = None

    def carry(self, key, factory):
        """Object handed over from the previous chapter, or rebuilt when this chapter renders alone."""
        mob = self.keep.pop(key, None)
        if mob is None:
            mob = factory()
            self.add(mob)
        return mob

    def swap(self, old, new, run_time=0.8, **kw):
        """Cross-fade an image into another without the mid-way dip of FadeOut+FadeIn."""
        self.play(FadeIn(new), run_time=run_time, **kw)
        self.remove(old)
        return new

    # ---- shared objects --------------------------------------------------
    @staticmethod
    def t1_head():
        return img(P.to_rgba(P.t1w(), "gray", 0, 1, P.anatomy()[2] > 0), HEAD_H, smooth=True).move_to(LEFT_C)

    @staticmethod
    def t1_brain(center=LEFT_C, height=IMG_H):
        mask = P.anatomy()[3]
        return img(P.to_rgba(P.t1w_brain(), "gray", 0, 1, mask), height, smooth=True).move_to(center)

    @staticmethod
    def feature_matrix():
        feats = P.metabolic_profiles()[0]
        cols = [m * P.N_PERTURBATIONS + k for m in range(len(P.METABOLITES)) for k in range(0, P.N_PERTURBATIONS, 5)]
        shown = feats[:, cols]
        lo, hi = np.percentile(shown, [2, 98])
        fimg = img(P.to_rgba(shown, "viridis", lo, hi), 1.0)
        fimg.stretch_to_fit_width(6.2).stretch_to_fit_height(0.155 * shown.shape[0])
        fimg.move_to(np.array([2.75, -0.55, 0.0]))
        frame = SurroundingRectangle(fimg, buff=0.0, color=MUTED, stroke_width=1.2)
        block_w = fimg.width / len(P.METABOLITES)
        seps = VGroup(*[
            Line(fimg.get_corner(UL) + RIGHT * block_w * k, fimg.get_corner(DL) + RIGHT * block_w * k,
                 stroke_width=2.5, color=BG_COLOR)
            for k in range(1, len(P.METABOLITES))
        ])
        heads = VGroup()
        for k, met in enumerate(P.METABOLITES):
            col = ManimColor.from_rgb(np.array(matplotlib_color(P.METABOLITE_CMAPS[met], 0.7)))
            heads.add(T(met, 17, col).move_to(fimg.get_corner(UL) + RIGHT * block_w * (k + 0.5) + UP * 0.25))
        side = T("parcels", 16, MUTED).rotate(PI / 2).next_to(fimg, LEFT, buff=0.15)
        return Group(fimg, frame, seps, heads, side)


def matplotlib_color(cmap: str, x: float):
    import matplotlib

    return matplotlib.colormaps[cmap](x)[:3]


# --------------------------------------------------------------------------- chapters
class Chapters(PipelineBase):
    # 00 ----------------------------------------------------------------------
    def ch_title(self):
        brain = self.t1_brain(ORIGIN, 6.2).set_opacity(0.16)
        title = Text("MRSIPrep", font=FONT, font_size=110, weight=BOLD).set_color_by_gradient(ANAT, MRSI)
        sub = T("A robust preprocessing pipeline for whole-brain MRSI", 30)
        group = VGroup(title, sub).arrange(DOWN, buff=0.35).move_to(UP * 0.2)
        self.play(FadeIn(brain, scale=1.04), Write(title), run_time=1.8)
        self.play(FadeIn(sub, shift=UP * 0.2), run_time=0.8)
        self.wait(1.6)

        chips, order = {}, VGroup()
        for name in STEP_SEQUENCE:
            color = CHAPTERS[STEP_CHAPTER[name]][1]
            box = RoundedRectangle(corner_radius=0.08, width=2.5, height=0.46)
            box.set_stroke(color, 1.5).set_fill(color, 0.12)
            lab = M(name, 14, TXT)
            if lab.width > 2.32:
                lab.scale_to_fit_width(2.32)
            chips[name] = VGroup(box, lab.move_to(box))
            order.add(chips[name])
        order.arrange_in_grid(rows=4, cols=5, buff=(0.18, 0.24))
        header = M("STEP_SEQUENCE  ·  20 stages run for every (subject, session)", 18)
        VGroup(header, order).arrange(DOWN, buff=0.45).move_to(DOWN * 0.15)

        self.play(FadeOut(group, shift=UP * 0.3), brain.animate.set_opacity(0.07), FadeIn(header), run_time=0.9)
        self.play(LaggedStart(*[FadeIn(c, shift=RIGHT * 0.15) for c in order], lag_ratio=0.07), run_time=2.4)
        self.wait(1.4)

        bar = self.build_bar()
        for k, chip in enumerate(bar):
            self.style_chip(chip, k, "pending")
        moves = [Transform(chips[s], bar[STEP_CHAPTER[s]].copy()) for s in STEP_SEQUENCE]
        self.play(LaggedStart(*moves, lag_ratio=0.035), FadeOut(header), FadeOut(brain), run_time=2.2)
        self.remove(*order)
        self.add(bar)
        self.bar = bar
        self.wait(0.3)

    # 01 ----------------------------------------------------------------------
    def ch_inputs(self):
        self.enter("Inputs")
        t1 = self.t1_head()
        t1_lab = VGroup(T("T1-weighted anatomical", 19), M("anat/sub-01_T1w.nii.gz", 13)).arrange(DOWN, buff=0.07)
        t1_lab.next_to(t1, DOWN, buff=0.12)

        maps = P.raw_mrsi()[0]
        mask = P.mrsi_geometry()[0]
        cards = Group()
        for met in P.METABOLITES:
            d = maps[met]
            m = img(met_rgba(d, met, mask & ~np.isnan(d)), 1.45)
            cards.add(Group(m, T(met, 16).next_to(visible_box(m, mask), DOWN, buff=0.06)))
        cards.arrange(RIGHT, buff=-0.25).move_to(np.array([3.45, 0.55, 0.0]))
        cards_t = T("Quantified metabolite maps  ·  MRSI grid", 19, MRSI).next_to(cards, UP, buff=0.18)

        _, crlb, snr, fwhm, _, _ = P.raw_mrsi()
        q = [
            (crlb[P.REF_MET], "magma", 0, 40, "CRLB (%)"),
            (snr, "viridis", 0, 22, "SNR"),
            (fwhm, "cividis", 0.03, 0.15, "FWHM (ppm)"),
        ]
        qcards = Group()
        for data, cmap, lo, hi, name in q:
            m = img(P.to_rgba(data, cmap, lo, hi, mask), 1.45)
            qcards.add(Group(m, T(name, 15).next_to(visible_box(m, mask), DOWN, buff=0.06)))
        card = RoundedRectangle(corner_radius=0.08, width=1.0, height=1.15).set_stroke(MUTED, 1.2).set_fill(PANEL, 1)
        keys = M("TR\nTE\nB0\nflip", 13, TXT).move_to(card)
        qcards.add(Group(VGroup(card, keys), T("mrsinmrs.json", 15).next_to(card, DOWN, buff=0.07)))
        qcards.arrange(RIGHT, buff=0.02).move_to(np.array([3.45, -1.65, 0.0]))
        q_t = T("Fit-quality maps  ·  acquisition metadata", 19, MRSI).next_to(qcards, UP, buff=0.18)

        self.caption("Inputs: already-quantified metabolite maps, their fit-quality maps and a T1-weighted image.")
        self.play(FadeIn(t1, shift=RIGHT * 0.3), FadeIn(t1_lab), run_time=1.0)
        self.play(FadeIn(cards_t), LaggedStart(*[FadeIn(c, shift=DOWN * 0.2) for c in cards], lag_ratio=0.15), run_time=1.6)
        self.play(FadeIn(q_t), LaggedStart(*[FadeIn(c, shift=DOWN * 0.2) for c in qcards], lag_ratio=0.15), run_time=1.4)
        everything = Group(t1, t1_lab, cards, cards_t, qcards, q_t)
        boundary = DashedVMobject(
            SurroundingRectangle(everything, buff=0.16, corner_radius=0.15, color=NEUTRAL, stroke_width=1.6), num_dashes=90
        )
        b_lab = M(" input boundary ", 14, NEUTRAL).set_z_index(2)
        b_bg = BackgroundRectangle(b_lab, color=BG_COLOR, fill_opacity=1, buff=0.04)
        b_tag = VGroup(b_bg, b_lab).move_to(boundary.get_top() + RIGHT * 4.6)
        self.play(Create(boundary), FadeIn(b_tag), run_time=1.4)
        self.caption("No spectral fitting or reconstruction: MRSIPrep starts where quantification ends.")
        self.wait(2.2)
        self.exit_chapter(keep=[t1])
        self.keep["t1"] = t1

    # 02 ----------------------------------------------------------------------
    def ch_tissue(self):
        self.enter("Tissue")
        t1 = self.carry("t1", self.t1_head)
        pial = polar_curve(t1.get_center(), t1.height / 2, P.subject_brain_radius, ANAT, 3)
        brain = self.t1_brain(height=HEAD_H)
        tag = T("anatprep", 18, ANAT).next_to(t1, UP, buff=0.12)

        self.caption("anatprep: bias-field (INU) correction and skull-stripping of the T1w.")
        self.play(Create(pial), FadeIn(tag), run_time=1.3)
        self.play(FadeIn(brain), FadeOut(t1), run_time=1.0)
        self.play(FadeOut(pial), run_time=0.5)

        probs = P.tissue_probmaps()
        tiles, parts = Group(), []
        for key, col in (("GM", GM_C), ("WM", WM_C), ("CSF", CSF_C)):
            m = img(prob_rgba(probs[key], col), 2.6, smooth=True)
            tiles.add(Group(m, T(key, 19, col).next_to(visible_box(m, probs[key] > 0.02), DOWN, buff=0.1)))
        tiles.arrange(RIGHT, buff=-0.3).move_to(np.array([3.35, -0.3, 0.0]))
        tiles_t = T("tissue_seg  ·  SynthSeg probability maps", 18, ANAT).next_to(tiles, UP, buff=0.25)

        labels = P.anatomy()[2]
        onehot = {"GM": np.isin(labels, (P.GM, P.DGM)), "WM": labels == P.WM, "CSF": (labels == P.CSF) & P.anatomy()[3]}
        for key, col in (("GM", GM_C), ("WM", WM_C), ("CSF", CSF_C)):
            gain = 0.35 if key == "WM" else 0.6
            parts.append(img(prob_rgba(onehot[key].astype(float), col, gain), HEAD_H, smooth=True).move_to(brain))

        self.caption("tissue_seg: SynthSeg estimates grey-matter, white-matter and CSF probability maps.")
        self.play(FadeIn(tiles_t), LaggedStart(*[TransformFromCopy(brain, t[0]) for t in tiles], lag_ratio=0.25), run_time=2.0)
        self.play(LaggedStart(*[FadeIn(t[1]) for t in tiles], lag_ratio=0.2), run_time=0.6)
        self.wait(0.6)
        self.play(LaggedStart(*[TransformFromCopy(t[0], p) for t, p in zip(tiles, parts)], lag_ratio=0.2), run_time=1.8)
        self.caption("The tissue maps later drive partial-volume correction and GM-weighted parcel averages.")
        self.wait(2.0)
        self.exit_chapter()

    # 03 ----------------------------------------------------------------------
    def ch_spike(self):
        self.enter("Spike filter")
        sf = P.spike_filter(P.REF_MET)
        mask = P.mrsi_geometry()[0]
        met = P.REF_MET
        raw = img(met_rgba(sf.raw, met, mask & ~sf.holes), IMG_H).move_to(LEFT_C)
        repaired = img(met_rgba(sf.repaired, met, mask & ~sf.holes), IMG_H).move_to(LEFT_C)
        inpainted = img(met_rgba(sf.inpainted, met, mask), IMG_H).move_to(LEFT_C)
        smoothed = img(met_rgba(sf.smoothed, met, mask), IMG_H).move_to(LEFT_C)
        lab = T(f"{met}  ·  raw", 19).next_to(visible_box(raw, mask), DOWN, buff=0.18)
        lab2 = T(f"{met}  ·  spike-filtered", 19, MRSI).move_to(lab)

        vs = raw.height / P.M
        spike_sq = VGroup(*[Circle(radius=vs * 1.3).set_stroke(CYAN, 4.5).move_to(vox_pos(raw, i, j)) for i, j in np.argwhere(sf.spikes)])
        hole_sq = VGroup(*[
            DashedVMobject(Circle(radius=vs * 1.3), num_dashes=10).set_stroke(WHITE, 4).move_to(vox_pos(raw, i, j))
            for i, j in np.argwhere(sf.holes)
        ])
        spike_sq.set_z_index(2)
        hole_sq.set_z_index(2)

        vals_raw = sf.raw[mask & ~sf.holes]
        vals_rep = sf.repaired[mask & ~sf.holes]
        edges = np.linspace(0, vals_raw.max() * 1.02, 34)
        spike_bins = np.zeros(len(edges) - 1, bool)
        spike_bins[np.clip(np.digitize(sf.raw[sf.spikes], edges) - 1, 0, len(spike_bins) - 1)] = True
        ref_max = max(np.histogram(vals_raw, edges)[0].max(), np.histogram(vals_rep, edges)[0].max())
        hw, hh = 5.6, 1.7
        h_before = histogram(vals_raw, edges, hw, hh, ref_max, highlight=spike_bins)
        h_after = histogram(vals_rep, edges, hw, hh, ref_max)
        axis = Line(ORIGIN, RIGHT * hw, stroke_width=1.5, color=MUTED)
        thr_x = (sf.raw[sf.spikes].min() / edges[-1]) * hw - 0.08
        thr = DashedLine(np.array([thr_x, 0, 0]), np.array([thr_x, hh * 0.9, 0]), color=CYAN, stroke_width=2)
        thr_lab = T("spikes", 15, CYAN).next_to(thr, UP, buff=0.06)
        legend = VGroup(
            VGroup(Circle(radius=0.09).set_stroke(CYAN, 3), T("spike", 15, MUTED)).arrange(RIGHT, buff=0.1),
            VGroup(DashedVMobject(Circle(radius=0.09), num_dashes=6).set_stroke(WHITE, 2.5), T("missing fit", 15, MUTED)).arrange(RIGHT, buff=0.1),
        ).arrange(RIGHT, buff=0.35)
        offset = np.array([3.5, 0.3, 0.0]) - axis.get_center()
        for mob in (h_before, h_after, axis, thr, thr_lab):
            mob.shift(offset)
        hist = VGroup(h_before, axis, thr, thr_lab)
        ax_lab = T("voxel value", 14, MUTED).next_to(axis, DOWN, buff=0.08)
        legend.next_to(lab, DOWN, buff=0.12)
        h_title = T("tCr histogram  (√count)", 16, MUTED).next_to(hist, UP, buff=0.12).align_to(axis, LEFT)

        steps = VGroup(
            T("1   local-median spike repair", 19),
            T("2   biharmonic in-painting of missing voxels", 19),
            T("3   smoothing inside the brain mask", 19),
        ).arrange(DOWN, aligned_edge=LEFT, buff=0.2).move_to(np.array([3.5, -1.75, 0.0]))
        steps.set_opacity(0.35)

        def activate(k):
            anims = [steps[k].animate.set_opacity(1).set_color(MRSI)]
            if k:
                anims.append(steps[k - 1].animate.set_opacity(0.6).set_color(TXT))
            return anims

        self.caption("Fit failures leave spikes (outliers) and missing voxels in the metabolite maps.")
        self.play(FadeIn(raw), FadeIn(lab), run_time=0.9)
        self.play(LaggedStart(*[Create(s) for s in spike_sq], lag_ratio=0.15),
                  LaggedStart(*[Create(s) for s in hole_sq], lag_ratio=0.15), FadeIn(legend), run_time=1.4)

        # Why a voxel spikes: under the peak, the fitted baseline (or the water reference
        # used for scaling) sits too low, so the peak amplitude comes out too large.
        static, fitted, true_amp, fit_amp = spectrum_panel(np.array([3.6, 0.15, 0.0]))
        s_title = T("one spike voxel: its spectrum", 15, CYAN).next_to(static, UP, buff=0.22).align_to(static, LEFT)
        link = DashedLine(spike_sq[0].get_right(), static.get_left() + UP * 0.35, dash_length=0.08, color=CYAN, stroke_width=2)
        self.caption("Its fitted baseline or water reference sits too low, so the tCr peak amplitude is overestimated.")
        self.play(Create(link), FadeIn(s_title), FadeIn(static), run_time=1.2)
        self.play(FadeIn(true_amp), run_time=0.7)
        self.play(Create(fitted[0]), FadeIn(fitted[1]), run_time=1.1)
        self.play(FadeIn(fit_amp, shift=UP * 0.05), run_time=0.8)
        self.wait(1.8)
        self.play(FadeOut(VGroup(link, s_title, static, fitted, true_amp, fit_amp)), run_time=0.6)

        self.caption("Spike values sit in the far tail of the map's histogram.")
        self.play(FadeIn(h_before), Create(axis), FadeIn(ax_lab), FadeIn(h_title), Create(thr), FadeIn(thr_lab), run_time=1.0)
        self.play(FadeIn(steps), run_time=0.6)

        self.caption("spike_filter: spikes are replaced from their neighbourhood, gaps are in-painted, then smoothed.")
        self.play(*activate(0), run_time=0.5)
        self.play(FadeIn(repaired), Transform(h_before, h_after), FadeOut(spike_sq), FadeOut(thr), FadeOut(thr_lab), run_time=1.2)
        self.remove(raw)
        self.wait(0.4)
        self.play(*activate(1), run_time=0.5)
        self.play(FadeIn(inpainted), FadeOut(hole_sq), run_time=1.1)
        self.remove(repaired)
        self.wait(0.4)
        self.play(*activate(2), run_time=0.5)
        self.play(FadeIn(smoothed), Transform(lab, lab2), run_time=1.1)
        self.remove(inpainted)
        self.wait(1.6)
        self.exit_chapter()

    # 04 ----------------------------------------------------------------------
    def ch_t1corr(self):
        self.enter("T1 correction")
        met = P.REF_MET
        mask = P.mrsi_geometry()[0]
        eq = MathTex(
            r"k_m=\frac{S_0}{S}=\frac{1-\cos\alpha\;e^{-TR/T_{1,m}}}{\sin\alpha\,\left(1-e^{-TR/T_{1,m}}\right)}",
            font_size=40, color=TXT,
        ).move_to(np.array([-3.35, 0.85, 0.0]))
        eq_lab = T("spoiled steady state: fraction of the fully relaxed signal that is measured", 15, MUTED)
        eq_lab.next_to(eq, DOWN, buff=0.18)

        def card(title, body):
            txt = M(body, 14, TXT)
            box = RoundedRectangle(corner_radius=0.1, width=txt.width + 0.5, height=txt.height + 0.4)
            box.set_fill(PANEL, 1).set_stroke(MUTED, 1.2)
            head = M(title, 13, NEUTRAL).next_to(box, UP, buff=0.07).align_to(box, LEFT)
            return VGroup(box, txt.move_to(box), head)

        acq = card("mrsinmrs.json", f"TR    {P.ACQ_TR_S:.2f} s\nflip  {P.ACQ_FLIP_DEG:.0f}°\nB0    {P.ACQ_B0_T:.0f} T")
        lit = card(f"t1_literature.json  ·  {P.ACQ_B0_T:.0f} T",
                   "\n".join(f"{m:<5} T1 = {P.T1_LITERATURE_S[m]:.2f} s" for m in P.METABOLITES))
        cards = VGroup(acq, lit).arrange(RIGHT, buff=0.45, aligned_edge=UP).move_to(np.array([-3.35, -1.6, 0.0]))

        factors = [P.t1_correction(m)[0] for m in P.METABOLITES]
        cw, ch, vmax = 4.4, 2.5, 3.2
        chart = bar_chart(factors, P.METABOLITES, [met_color(m) for m in P.METABOLITES], cw, ch, vmax)
        one = DashedLine(np.array([-0.05, ch / vmax, 0]), np.array([cw + 0.05, ch / vmax, 0]), dash_length=0.08,
                         color=MUTED, stroke_width=2)
        one_lab = T("k = 1: no saturation", 13, MUTED).next_to(one, LEFT, buff=0.12)
        VGroup(chart, one, one_lab).shift(np.array([1.6, -1.95, 0.0]))
        c_title = VGroup(MathTex(r"k_m", font_size=30, color=MRSI), T("per metabolite  ·  --t1-correction literature", 16, MRSI))
        c_title.arrange(RIGHT, buff=0.15).next_to(chart, UP, buff=0.55).match_x(chart[0])

        self.caption("t1_saturation_correction (optional): at short TR spins never fully relax, so every map reads low.")
        self.play(Write(eq), run_time=1.5)
        self.play(FadeIn(eq_lab), LaggedStart(*[FadeIn(c, shift=UP * 0.15) for c in cards], lag_ratio=0.3), run_time=1.2)
        self.caption("literature: one factor per metabolite, from TR and flip angle and a curated literature T1.")
        self.play(Create(chart[0]), FadeIn(chart[3]), FadeIn(c_title), Create(one), FadeIn(one_lab), run_time=0.9)
        self.play(LaggedStart(*[GrowFromEdge(b, DOWN) for b in chart[1]], lag_ratio=0.15), run_time=1.3)
        self.play(FadeIn(chart[2]), run_time=0.5)
        self.wait(1.6)

        # voxelwise mode: a measured flip-angle map replaces the nominal flip angle
        self.play(FadeOut(VGroup(cards, chart, one, one_lab, c_title, eq_lab)),
                  eq.animate.scale(0.72).move_to(np.array([1.1, 1.45, 0.0])), run_time=0.9)
        h, y = 3.3, -0.55
        flip = P.b1_flip_map()
        k_map, after_d = P.t1_correction(met, "voxelwise")
        before_d = P.spike_filter(met).smoothed
        k_med = float(np.median(k_map[mask]))
        lo, hi = P.met_range(met)
        b1 = img(P.to_rgba(flip, "cividis", flip[mask].min(), flip[mask].max(), mask), h).move_to(np.array([-4.65, y, 0.0]))
        km = img(P.to_rgba(k_map, "cool", k_map[mask].min(), k_map[mask].max(), mask), h).move_to(np.array([-0.45, y, 0.0]))
        before = img(met_rgba(before_d, met, mask), h).move_to(np.array([3.85, y, 0.0]))
        after = img(met_rgba(after_d, met, mask, vrange=(lo * k_med, hi * k_med)), h).move_to(before)
        boxes = [visible_box(m, mask) for m in (b1, km, before)]
        l_b1 = VGroup(T("measured flip angle  α(v)", 17), M("desc-b1map", 13)).arrange(DOWN, buff=0.06)
        l_km = VGroup(MathTex(r"k_{\mathrm{tCr}}(v)", font_size=30, color=TXT),
                      T(f"{k_map[mask].min():.1f} – {k_map[mask].max():.1f}", 14, MUTED)).arrange(DOWN, buff=0.06)
        l_bf = T(f"{met}  ·  before", 17)
        l_af = VGroup(T(f"{met}  ·  T1-corrected", 17, MRSI), T(f"shown at ×{k_med:.2f}", 14, MUTED)).arrange(DOWN, buff=0.06)
        for lab, box in zip((l_b1, l_km, l_bf, l_af), boxes + boxes[2:]):
            lab.next_to(box, DOWN, buff=0.15)
        ar1 = Arrow(boxes[0].get_right(), boxes[1].get_left(), buff=0.12, color=MRSI, stroke_width=4)
        ar2 = Arrow(boxes[1].get_right(), boxes[2].get_left(), buff=0.12, color=MRSI, stroke_width=4)
        a1 = MathTex(r"TR,\ T_{1,\mathrm{tCr}}", font_size=26, color=TXT).next_to(ar1, UP, buff=0.08)
        a2 = MathTex(r"\times\,S(v)", font_size=28, color=TXT).next_to(ar2, UP, buff=0.08)

        self.caption("voxelwise: a measured B1+ flip-angle map replaces the nominal flip angle, voxel by voxel.")
        self.play(FadeIn(b1), FadeIn(l_b1), run_time=0.9)
        self.play(GrowArrow(ar1), FadeIn(a1), TransformFromCopy(b1, km), run_time=1.3)
        self.play(FadeIn(l_km), FadeIn(before), FadeIn(l_bf), run_time=0.8)
        self.play(GrowArrow(ar2), FadeIn(a2), run_time=0.6)
        self.play(FadeIn(after), FadeTransform(l_bf, l_af), run_time=1.2)
        self.remove(before)
        self.caption("Where the flip angle falls short the factor is larger. Off by default; reported in its own tab when used.")
        self.wait(2.2)
        self.exit_chapter()

    # 05 ----------------------------------------------------------------------
    def ch_quality(self):
        self.enter("Quality")
        met = P.REF_MET
        mask = P.mrsi_geometry()[0]
        _, crlb, snr, fwhm, _, _ = P.raw_mrsi()
        fails = P.quality_masks()
        h = 2.8
        spec = [
            (crlb[met], "magma", 0, 40, r"\mathrm{CRLB}\le 20\,\%"),
            (snr, "viridis", 0, 22, r"\mathrm{SNR}\ge 4"),
            (fwhm, "cividis", 0.03, 0.15, r"\mathrm{FWHM}\le 0.1\ \mathrm{ppm}"),
        ]
        qs, overlays = Group(), []
        for data, cmap, lo, hi, tex in spec:
            m = img(P.to_rgba(data, cmap, lo, hi, mask), h)
            qs.add(Group(m, MathTex(tex, font_size=30, color=TXT).next_to(visible_box(m, mask), DOWN, buff=0.2)))
        qs.arrange(RIGHT, buff=-0.5).move_to(np.array([-2.9, -0.2, 0.0]))
        for q, fail in zip(qs, fails[:3]):
            overlays.append(img(P.solid_rgba(fail, rgb(RED), 0.95), h).move_to(q[0]))

        target = img(met_rgba(P.spike_filter(met).smoothed, met, mask), 3.9).move_to(np.array([4.55, -0.2, 0.0]))
        any_fail = fails[0] | fails[1] | fails[2]
        union = img(P.solid_rgba(any_fail, rgb(RED), 0.95), 3.9).move_to(target)
        keep = fails[3]
        masked = img(met_rgba(P.preproc_maps()[met], met, keep), 3.9).move_to(target)
        t_lab = T(f"{met}  ·  spike-filtered", 18).next_to(visible_box(target, mask), DOWN, buff=0.2)
        t_lab2 = T(f"{met}  ·  QC mask  ({keep.sum()} / {mask.sum()} voxels kept)", 18, MRSI).move_to(t_lab)

        self.caption("mrsi_quality: per-voxel thresholds on the fit-quality maps (1H defaults shown).")
        self.play(LaggedStart(*[FadeIn(q, shift=UP * 0.15) for q in qs], lag_ratio=0.2), run_time=1.4)
        self.play(LaggedStart(*[FadeIn(o) for o in overlays], lag_ratio=0.35), run_time=1.6)
        self.play(FadeIn(target), FadeIn(t_lab), run_time=0.7)
        copies = [o.copy() for o in overlays]
        self.play(*[Transform(c, union.copy()) for c in copies], run_time=1.4)
        self.caption("Voxels failing any threshold leave the QC mask before anything is resampled or averaged.")
        self.play(FadeIn(masked), *[FadeOut(c) for c in copies], Transform(t_lab, t_lab2), run_time=1.2)
        self.remove(target)
        self.wait(1.8)
        out = [m for m in self.mobjects if m not in (self.bar, self.heading, self.caption_mob)]
        self.play(*[FadeOut(m) for m in out], run_time=0.7)

        # ventricle QC: are the lateral ventricles dark where the subject's anatomy puts them?
        vq = P.ventricle_qc()
        raw = P.raw_mrsi()[0]
        centre = LEFT_C + RIGHT * 0.4

        def vmap(m):
            return img(met_rgba(raw[m], m, mask & ~np.isnan(raw[m])), IMG_H).move_to(centre)

        def found(m):
            return img(P.solid_rgba(vq.detected[m], rgb(CYAN), 0.85), IMG_H).move_to(centre).set_z_index(1)

        def vlab(m):
            return T(f"{m}  ·  raw map", 18).next_to(visible_box(base, mask), DOWN, buff=0.18)

        base = vmap(met)
        lab = vlab(met)
        search = mask_outline(base, vq.search, NEUTRAL, 2.0, dashed=True).set_z_index(2)
        ref = mask_outline(base, vq.reference, WHITE, 3.5).set_z_index(3)
        det = found(met)
        key = VGroup(
            VGroup(DashedVMobject(Square(0.22), num_dashes=8).set_stroke(NEUTRAL, 2), T("search: atlas prior, dilated", 15, MUTED)),
            VGroup(Square(0.22, stroke_width=0).set_fill(CYAN, 0.85), T("darker than its surroundings", 15, MUTED)),
            VGroup(Square(0.22).set_stroke(WHITE, 3), T("SynthSeg ventricles in MRSI space", 15, MUTED)),
        )
        for k in key:
            k.arrange(RIGHT, buff=0.15)
        key.arrange(DOWN, aligned_edge=LEFT, buff=0.16).move_to(np.array([3.6, 1.0, 0.0]))

        cw, chh = 4.2, 2.0
        chart, thr, thr_lab = dice_chart(cw, chh)
        VGroup(chart, thr, thr_lab).shift(np.array([1.35, -2.25, 0.0]))
        c_title = T("Dice  (detected, SynthSeg ventricles)", 16, MRSI).next_to(chart, UP, buff=0.4).align_to(chart[0], LEFT)
        verdict = T(f"median Dice {vq.median_dice:.2f}  ·  pass", 17, "#3fb950").next_to(chart, DOWN, buff=0.15).match_x(chart[0])
        order = [P.METABOLITES.index(met)] + [k for k, m in enumerate(P.METABOLITES) if m != met]

        self.caption("Ventricle QC: CSF holds no metabolites, so the lateral ventricles should be dark in every map.")
        self.play(FadeIn(base), FadeIn(lab), run_time=0.8)
        self.play(Create(search), FadeIn(key[0]), run_time=1.1)
        self.caption("Dark voxels are looked for around a ventricle atlas prior placed directly in the MRSI grid.")
        self.play(FadeIn(det), FadeIn(key[1]), run_time=1.0)
        self.caption("They are scored by Dice overlap with the subject's own SynthSeg ventricles.")
        self.play(Create(ref), FadeIn(key[2]), run_time=1.1)
        self.play(Create(chart[0]), FadeIn(chart[3]), FadeIn(c_title), run_time=0.7)
        k0 = order[0]
        self.play(GrowFromEdge(chart[1][k0], DOWN), FadeIn(chart[2][k0]), run_time=0.7)
        self.caption("Every metabolite is scored; a median Dice of 0.15 or more passes (MRSI QC tab of the report).")
        for k in order[1:]:
            m = P.METABOLITES[k]
            new_base, new_det, new_lab = vmap(m), found(m), vlab(m)
            self.play(FadeIn(new_base), FadeIn(new_det), FadeOut(det), FadeTransform(lab, new_lab),
                      GrowFromEdge(chart[1][k], DOWN), FadeIn(chart[2][k]), run_time=0.75)
            self.remove(base)
            base, det, lab = new_base, new_det, new_lab
        self.play(Create(thr), FadeIn(thr_lab), FadeIn(verdict), run_time=0.8)
        self.wait(2.2)
        self.exit_chapter()

    # 06 ----------------------------------------------------------------------
    def ch_registration(self):
        self.enter("Registration")
        met = P.REF_MET
        mask = P.mrsi_geometry()[0]
        t1b = self.t1_brain()
        label_y = 1.78
        lab_fixed = T("T1w  (fixed)", 18, ANAT).move_to(np.array([LEFT_C[0], label_y, 0]))
        ref = img(met_rgba(P.spike_filter(met).smoothed, met, mask, alpha=0.5), IMG_H)
        ref.rotate(13 * DEGREES).scale(1.07).move_to(LEFT_C + np.array([0.95, 0.3, 0.0]))
        lab_moving = T("MRSI reference  (moving)", 18, MRSI).move_to(np.array([0.2, 1.2, 0.0]))

        self.caption(f"mrsi_reference: the --ref-met map ({met}) is the moving image; registration aligns it to the T1w.")
        self.play(FadeIn(t1b), FadeIn(lab_fixed), run_time=0.8)
        self.play(FadeIn(ref), FadeIn(lab_moving), run_time=0.8)
        self.play(ref.animate.rotate(-13 * DEGREES).scale(1 / 1.07).move_to(LEFT_C), FadeOut(lab_moving), run_time=2.4)
        check = polar_curve(t1b.get_center(), IMG_H / 2, P.subject_brain_radius, WHITE, 2)
        lab_aligned = T("←  MRSI", 18, MRSI).next_to(lab_fixed, RIGHT, buff=0.25)
        self.play(Create(check), FadeIn(lab_aligned), run_time=1.0)
        self.play(FadeOut(check), run_time=0.4)

        # T1w -> MNI (nonlinear)
        subj = self.t1_brain(RIGHT_C).set_opacity(0.9)
        warped_t1, inside = P.warp_to_template(P.t1w_brain())
        warped = img(P.to_rgba(warped_t1, "gray", 0, 1, inside), IMG_H, smooth=True).move_to(RIGHT_C)
        side = IMG_H * 0.86
        lines = VGroup()
        for t in np.linspace(-0.5, 0.5, 15):
            lines.add(Line(RIGHT_C + np.array([-side / 2, t * side, 0]), RIGHT_C + np.array([side / 2, t * side, 0])).insert_n_curves(48))
            lines.add(Line(RIGHT_C + np.array([t * side, -side / 2, 0]), RIGHT_C + np.array([t * side, side / 2, 0])).insert_n_curves(48))
        lines.set_stroke(ANAT, 1.1, 0.55)
        outline = polar_curve(RIGHT_C, IMG_H / 2, P.subject_brain_radius, ANAT, 3)
        template = DashedVMobject(polar_curve(RIGHT_C, IMG_H / 2, P.template_brain_radius, WHITE, 2.2), num_dashes=70)
        lines.set_z_index(2)
        outline.set_z_index(3)
        template.set_z_index(3)
        lab_mni = T("T1w → MNI152NLin2009cAsym  ·  SyN", 18, ANAT).move_to(np.array([RIGHT_C[0], label_y, 0]))

        self.caption("The T1w is normalised to MNI152NLin2009cAsym with a nonlinear (SyN) warp.")
        self.play(FadeIn(subj), FadeIn(lab_mni), Create(lines), run_time=1.3)
        self.play(Create(outline), Create(template), run_time=1.2)
        self.play(ApplyPointwiseFunction(make_warp(RIGHT_C, IMG_H / 2), VGroup(lines, outline)), FadeIn(warped), run_time=3.0)
        self.remove(subj)
        self.play(FadeOut(outline), template.animate.set_stroke(opacity=0.5), run_time=0.6)

        # resampling into T1w and MNI space
        up = P.upsample_smooth(P.spike_filter(met).smoothed)
        brainmask = P.anatomy()[3]
        lo, hi = P.met_range(met)
        t1_space = img(P.to_rgba(up, P.METABOLITE_CMAPS[met], lo, hi, brainmask, 0.7), IMG_H, smooth=True).move_to(LEFT_C)
        up_w, inside_w = P.warp_to_template(np.where(brainmask, up, 0))
        mni_space = img(P.to_rgba(up_w, P.METABOLITE_CMAPS[met], lo, hi, inside_w, 0.7), IMG_H, smooth=True).move_to(RIGHT_C)
        eq = MathTex(r"T_{\mathrm{MRSI}\to\mathrm{MNI}} = T_{\mathrm{T1w}\to\mathrm{MNI}}\circ T_{\mathrm{MRSI}\to\mathrm{T1w}}",
                     font_size=34, color=TXT).move_to(np.array([0, -2.78, 0]))
        self.caption("resampling: transforms are composed, so each map is interpolated once into T1w and MNI space.")
        self.play(Write(eq), run_time=1.3)
        self.play(FadeIn(t1_space), FadeOut(ref), FadeIn(mni_space), FadeOut(lines), run_time=1.4)
        self.caption("leakage_qc: signal falling outside the brain after resampling is measured and reported.")
        self.wait(2.2)
        self.exit_chapter()

    # 07 ----------------------------------------------------------------------
    def ch_pvc(self):
        self.enter("PVC")
        met = P.REF_MET
        probs = P.tissue_probmaps()
        fr = P.mrsi_geometry()[1]
        mask = P.mrsi_geometry()[0]
        hi_tiles, lo_tiles, labels = Group(), Group(), VGroup()
        for key, col in (("GM", GM_C), ("WM", WM_C), ("CSF", CSF_C)):
            hi_tiles.add(img(prob_rgba(probs[key], col), 1.95, smooth=True))
            lo = np.where(mask | (fr[key] > 0.05), fr[key], 0)
            lo_tiles.add(img(upsample_nearest(prob_rgba(lo, col)), 1.95))
            labels.add(MathTex(rf"f_{{\mathrm{{{key}}}}}", font_size=32, color=col))
        hi_tiles.arrange(RIGHT, buff=-0.25).move_to(np.array([-3.85, 0.7, 0.0]))
        for lo_t, hi_t, lab in zip(lo_tiles, hi_tiles, labels):
            lo_t.move_to(hi_t)
            lab.next_to(visible_box(hi_t, BRAIN_MASK), DOWN, buff=0.12)
        tiles_t = M("tissue_probmaps  →  MRSI grid", 15, MRSI).next_to(hi_tiles, UP, buff=0.15)

        eq = MathTex(r"S_{\mathrm{obs}}(v)=\Big(\mathrm{PSF}\ast\sum_{t}f_t\,S_t\Big)(v)", font_size=36, color=TXT)
        eq.move_to(np.array([-3.85, -1.45, 0.0]))
        eq_lab = T("PETPVC  ·  region-based voxel-wise (RBV)", 17, MUTED).next_to(eq, DOWN, buff=0.18)

        before_d, after_d = P.preproc_maps()[met], P.pvc_maps()[met]
        lo_v = P.met_range(met)[0]
        hi_v = np.percentile(after_d[after_d > 0], 99.5)
        before = img(met_rgba(before_d, met, before_d > 0, vrange=(lo_v, hi_v)), 3.6).move_to(np.array([1.3, -0.3, 0.0]))
        after = img(met_rgba(after_d, met, after_d > 0, vrange=(lo_v, hi_v)), 3.6).move_to(np.array([5.3, -0.3, 0.0]))
        b_box, a_box = visible_box(before, mask), visible_box(after, mask)
        b_lab = T("before", 18).next_to(b_box, DOWN, buff=0.15)
        a_lab = T("after PVC", 18, MRSI).next_to(a_box, DOWN, buff=0.15)
        arrow = Arrow(b_box.get_right(), a_box.get_left(), buff=0.15, color=MRSI, stroke_width=5)
        ring_b = Circle(radius=0.42, color=CSF_C, stroke_width=2.5).move_to(norm_pos(before, 0.0, 0.12))
        ring_a = ring_b.copy().move_to(norm_pos(after, 0.0, 0.12))

        self.caption("tissue_probmaps: GM / WM / CSF fractions are computed on the MRSI grid.")
        self.play(FadeIn(tiles_t), LaggedStart(*[FadeIn(t) for t in hi_tiles], lag_ratio=0.2), FadeIn(labels), run_time=1.3)
        self.wait(0.4)
        self.play(*[FadeIn(lo) for lo in lo_tiles], run_time=1.0)
        self.remove(*hi_tiles)
        self.caption("pvc: PETPVC (RBV) uses the fractions to undo CSF dilution and point-spread blurring.")
        self.play(Write(eq), FadeIn(eq_lab), run_time=1.4)
        self.play(FadeIn(before), FadeIn(b_lab), run_time=0.8)
        self.play(GrowArrow(arrow), run_time=0.6)
        self.play(FadeIn(after, shift=RIGHT * 0.2), FadeIn(a_lab), run_time=1.0)
        self.play(Create(ring_b), Create(ring_a), run_time=0.8)
        self.caption("Voxels diluted by CSF (around the ventricles and sulci) recover their tissue signal.")
        self.wait(2.2)
        self.exit_chapter()

    # 08 ----------------------------------------------------------------------
    def ch_parcellation(self):
        self.enter("Parcellation")
        parc, names, colors = P.parcellation()
        t1b = self.t1_brain()
        over_hr = img(P.label_rgba(parc, colors, 0.9), IMG_H).move_to(LEFT_C)
        lab_l = T("SynthSeg / Chimera atlas  ·  T1w", 18, ANAT).next_to(visible_box(t1b, BRAIN_MASK), UP, buff=0.2)

        met = P.REF_MET
        pvc = P.pvc_maps()[met]
        base = img(P.to_rgba(pvc, "gray", *np.percentile(pvc[pvc > 0], [2, 99.5]), pvc > 0), IMG_H).move_to(RIGHT_C)
        over_lr = img(upsample_nearest(P.label_rgba(P.mrsi_parcellation(), colors, 0.8)), IMG_H).move_to(RIGHT_C)
        lab_r = T("atlas on the MRSI grid", 18, MRSI).next_to(visible_box(base, MRSI_MASK), UP, buff=0.2).match_y(lab_l)
        arrow = Arrow(visible_box(t1b, BRAIN_MASK).get_right(), visible_box(base, MRSI_MASK).get_left(), buff=0.2, color=TXT, stroke_width=4)
        a_lab = MathTex(r"T^{-1}_{\mathrm{MRSI}\to\mathrm{T1w}}", font_size=32, color=TXT).next_to(arrow, UP, buff=0.1)
        a_lab2 = T("nearest neighbour", 14, MUTED).next_to(arrow, DOWN, buff=0.1)

        self.caption("A SynthSeg (or Chimera) parcellation divides the anatomy into regions.")
        self.play(FadeIn(t1b), FadeIn(lab_l), run_time=0.8)
        self.play(FadeIn(over_hr), run_time=1.4)
        self.caption("mrsi_parcellation: the atlas is carried onto the MRSI grid with the inverse transform.")
        self.play(GrowArrow(arrow), FadeIn(a_lab), FadeIn(a_lab2), FadeIn(base), FadeIn(lab_r), run_time=1.2)
        self.play(TransformFromCopy(over_hr, over_lr), run_time=1.8)
        self.caption("anat_parcellation_qc: parcels with too little MRSI coverage are flagged in the report.")
        self.wait(2.2)
        self.exit_chapter()

    # 09 ----------------------------------------------------------------------
    def ch_profiles(self):
        self.enter("Profiles")
        met = P.REF_MET
        pvc = P.pvc_maps()[met]
        keep = pvc > 0
        lo, hi = np.percentile(pvc[keep], [2, 99.5])
        centre = np.array([-4.5, 0.3, 0.0])
        base = img(met_rgba(pvc, met, keep, vrange=(lo, hi)), 3.5).move_to(centre)
        counter = T("k = 1 / 50", 18, MRSI).next_to(visible_box(base, MRSI_MASK), UP, buff=0.12)
        eq_p = MathTex(r"\tilde S^{(k)}_{v,m}\sim\mathcal{N}\!\left(S_{v,m},\ (2\,\mathrm{CRLB}_{v,m}\,S_{v,m})^2\right)",
                       font_size=25, color=TXT)
        eq_z = MathTex(r"z^{(k)}_{v,m}=\frac{\tilde S^{(k)}_{v,m}-\mu^{(k)}_m}{\sigma^{(k)}_m}", font_size=26, color=TXT)
        VGroup(eq_p, eq_z).arrange(DOWN, buff=0.25).next_to(visible_box(base, MRSI_MASK), DOWN, buff=0.3)

        # one voxel, every metabolite: each draw comes from a Gaussian whose width is the fit's CRLB
        vi, vj = P.sampling_voxel()
        marker = Square(base.height / P.M * 1.5).set_stroke(WHITE, 3).move_to(vox_pos(base, vi, vj)).set_z_index(3)
        v_lab = MathTex("v", font_size=30, color=WHITE).next_to(marker, LEFT, buff=0.06).set_z_index(3)
        S = np.array([P.pvc_maps()[m][vi, vj] for m in P.METABOLITES])
        crlb = np.array([P.raw_mrsi()[1][m][vi, vj] for m in P.METABOLITES])
        sig = P.SIGMA_SCALE * crlb / 100
        rel = P.metabolic_profiles()[2] / S[:, None] - 1          # (n_met, K) relative deviation of each draw
        x0, pw, ph, xr, top, step = -0.45, 5.0, 0.62, 0.65, 1.05, 0.82
        sx, xc = pw / (2 * xr), x0 + pw / 2

        def gauss(x, s):  # equal areas: the narrowest distribution is the tallest
            return ph * sig.min() / s * np.exp(-0.5 * (x / s) ** 2)

        panels, ticks, dots = VGroup(), [], []
        for m, name in enumerate(P.METABOLITES):
            yb, col = top - m * step, met_color(name)
            pts = [np.array([xc + x * sx, yb + gauss(x, sig[m]), 0]) for x in np.linspace(-xr, xr, 161)]
            area = Polygon(np.array([x0, yb, 0]), *pts, np.array([x0 + pw, yb, 0]), stroke_width=0).set_fill(col, 0.22)
            curve = VMobject().set_points_smoothly(pts).set_stroke(col, 2.5)
            axis = Line(np.array([x0, yb, 0]), np.array([x0 + pw, yb, 0]), stroke_width=1.2, color=MUTED)
            mean = DashedLine(np.array([xc, yb, 0]), np.array([xc, yb + gauss(0, sig[m]), 0]), dash_length=0.05,
                              color=TXT, stroke_width=1.5)
            lab = T(name, 16, col).next_to(np.array([x0, yb + 0.12, 0]), LEFT, buff=0.15)
            cr = T(f"CRLB {crlb[m]:.1f} %", 14, MUTED).next_to(np.array([x0 + pw, yb + 0.12, 0]), RIGHT, buff=0.15)
            panels.add(VGroup(area, curve, axis, mean, lab, cr))
            ticks.append([Line(np.array([xc + r * sx, yb, 0]), np.array([xc + r * sx, yb + 0.13, 0]), stroke_width=2, color=col)
                          for r in rel[m]])
            dots.append([Dot(np.array([xc + r * sx, yb + gauss(r, sig[m]), 0]), radius=0.06, color=col).set_stroke(WHITE, 1.5)
                         for r in rel[m]])
        y_ax = top - (len(P.METABOLITES) - 1) * step - 0.24
        x_ticks = VGroup(*[T(t, 13, MUTED).move_to(np.array([xc + v * sx, y_ax, 0])) for t, v in (("−50 %", -0.5), ("0", 0), ("+50 %", 0.5))])
        x_lab = MathTex(r"(\tilde S-S)/S", font_size=24, color=MUTED).move_to(np.array([x0 + pw + 0.75, y_ax, 0]))
        u_title = T("Uncertainty Propagation", 24, OUTC, weight=BOLD).move_to(np.array([xc, top + ph + 0.42, 0]))

        self.caption("metprofiles: every map is redrawn 50 times from a Gaussian set by its fit uncertainty, and every draw is kept.")
        self.play(FadeIn(base), run_time=0.7)
        self.play(Create(marker), FadeIn(v_lab), Write(eq_p), run_time=1.3)
        self.play(FadeIn(u_title, shift=DOWN * 0.15), LaggedStart(*[FadeIn(p, shift=RIGHT * 0.15) for p in panels], lag_ratio=0.12),
                  FadeIn(x_ticks), FadeIn(x_lab), run_time=1.5)
        # Every draw is kept: each new map lands in front and the earlier ones slide back
        # into a stack behind it.
        examples = P.metabolic_profiles()[1]
        vb = visible_box(base, MRSI_MASK)
        card_size = (vb.width + 0.2, vb.height + 0.2)
        deck_step, ghost_step = np.array([0.12, 0.02, 0.0]), np.array([0.05, 0.01, 0.0])

        def card(k):
            frame = Rectangle(width=card_size[0], height=card_size[1], stroke_width=1.2, stroke_color=MUTED)
            frame.set_fill(PANEL, 1).move_to(vb.get_center())
            return Group(frame, img(met_rgba(examples[k], met, keep, vrange=(lo, hi)), 3.5).move_to(centre))

        counter.scale(16 / 18)
        counter.move_to(vb.get_corner(UL) + np.array([0.12 + counter.width / 2, -0.06, 0])).set_z_index(3)
        deck, cur_dots = [], None
        for k in range(5):
            front = card(k)
            new_dots = VGroup(*[dots[m][k] for m in range(len(P.METABOLITES))]).set_z_index(2)
            anims = [FadeIn(front), FadeIn(VGroup(*[ticks[m][k] for m in range(len(P.METABOLITES))]))]
            anims += [c.animate.shift(deck_step) for c in deck] if deck else [FadeOut(base)]
            if cur_dots is None:
                anims += [FadeIn(counter), FadeIn(new_dots, scale=0.5)]
                cur_dots = new_dots
            else:
                anims += [Transform(counter, T(f"k = {k + 1} / 50", 16, MRSI).move_to(counter)), Transform(cur_dots, new_dots)]
            self.play(*anims, run_time=0.7 if k else 0.9)
            deck.append(front)
        ghosts = Group(*[
            Rectangle(width=card_size[0], height=card_size[1], stroke_width=1.0, stroke_color=MUTED).set_fill(PANEL, 1)
            .move_to(vb.get_center() + deck_step * 4 + ghost_step * (g + 1)).set_z_index(-1)
            for g in range(8)
        ])
        rest = [ticks[m][k] for k in range(5, P.N_PERTURBATIONS) for m in range(len(P.METABOLITES))]
        self.play(LaggedStart(*[FadeIn(t) for t in rest], lag_ratio=0.004), FadeOut(cur_dots),
                  LaggedStart(*[FadeIn(g, shift=RIGHT * 0.05) for g in ghosts], lag_ratio=0.15),
                  Transform(counter, T("k = 50 / 50", 16, MRSI).move_to(counter)), run_time=1.6)
        self.caption("Precise fits (small CRLB) barely move between draws; uncertain ones spread widely.")
        self.wait(1.8)
        self.play(FadeOut(VGroup(u_title, panels, x_ticks, x_lab, *[t for row in ticks for t in row])), FadeOut(marker), FadeOut(v_lab),
                  run_time=0.7)
        self.play(Write(eq_z), run_time=1.0)

        # The parcellation samples the same region in every stored draw; each draw adds a
        # column to that parcel's row of the profile matrix.
        atlas = P.mrsi_parcellation() * keep
        sel = atlas == HIGHLIGHT_PARCEL
        hl = img(P.solid_rgba(sel, (1, 1, 1), 0.85), 3.5).move_to(centre)
        fgroup = self.feature_matrix()
        fimg = fgroup[0]
        n_rows = P.metabolic_profiles()[0].shape[0]
        row_h = fimg.height / n_rows
        r0 = HIGHLIGHT_PARCEL - 1
        per_met = len(range(0, P.N_PERTURBATIONS, 5))  # draws shown per metabolite block (see feature_matrix)
        col_w = fimg.width / (per_met * len(P.METABOLITES))
        others = VGroup(*[
            Rectangle(width=fimg.width + 0.02, height=row_h + 0.004, stroke_width=0).set_fill(BG_COLOR, 1)
            .move_to(fimg.get_top() + DOWN * row_h * (r + 0.5))
            for r in range(n_rows) if r != r0
        ])
        row_cells = [
            Rectangle(width=col_w + 0.006, height=row_h + 0.004, stroke_width=0).set_fill(BG_COLOR, 1)
            .move_to(fimg.get_corner(UL) + RIGHT * col_w * (q + 0.5) + DOWN * row_h * (r0 + 0.5))
            for q in range(per_met * len(P.METABOLITES))
        ]
        src = np.mean([vox_pos(base, i, j) for i, j in np.argwhere(sel)], axis=0) + RIGHT * 0.15
        target = fimg.get_corner(UL) + DOWN * row_h * (r0 + 0.5) + LEFT * 0.08
        arrow = CurvedArrow(src, target, angle=-0.6, color=WHITE, stroke_width=3)
        path = ArcBetweenPoints(src, target, angle=-0.6)
        name = T(P.parcellation()[1][r0], 15, WHITE).next_to(path.point_from_proportion(0.62), UP, buff=0.12)

        self.caption("Each stored draw is z-scored per metabolite and averaged within every parcel.")
        self.play(FadeIn(hl), run_time=0.6)
        self.play(FadeIn(fgroup), FadeIn(others), FadeIn(VGroup(*row_cells)), run_time=0.8)
        self.play(Create(arrow), FadeIn(name), run_time=0.9)
        self.caption("Every draw in the stack adds one column to the parcel's metabolic profile.")
        for c in range(per_met):
            pulse = Dot(src, radius=0.07, color=MRSI).set_z_index(5)
            self.play(Indicate(deck[-1 - c % len(deck)][0], color=MRSI, scale_factor=1.0), MoveAlongPath(pulse, path),
                      *[FadeOut(row_cells[m * per_met + c]) for m in range(len(P.METABOLITES))], run_time=0.36)
            self.remove(pulse)
        self.wait(0.4)
        self.play(LaggedStart(*[FadeOut(c) for c in others], lag_ratio=0.08), FadeOut(arrow), FadeOut(hl), FadeOut(name), run_time=2.2)
        brace = Brace(fimg, DOWN, color=MUTED)
        b_lab = MathTex(r"F\in\mathbb{R}^{22\times(5\cdot 50)}", font_size=30, color=TXT).next_to(brace, DOWN, buff=0.1)
        self.caption("Stacking every parcel's profile gives the metabolic-profile matrix F.")
        self.play(GrowFromCenter(brace), FadeIn(b_lab), run_time=0.9)
        self.wait(2.0)
        self.exit_chapter(keep=[fgroup])
        self.keep["F"] = fgroup

    # 10 ----------------------------------------------------------------------
    def ch_connectivity(self):
        self.enter("Connectivity")
        fgroup = self.carry("F", self.feature_matrix)
        S = P.similarity()
        n = S.shape[0]
        i, j = HIGHLIGHT_PARCEL - 1, PARTNER_PARCEL - 1

        # connectivity matrix (centre) ...
        cell = 0.13
        mcenter = np.array([-0.45, -0.3, 0.0])
        cells = VGroup()
        for a in range(n):
            for b in range(n):
                sq = Square(cell, stroke_width=0).set_fill(WHITE, 0.05)
                sq.move_to(mcenter + np.array([(b - (n - 1) / 2) * cell, ((n - 1) / 2 - a) * cell, 0]))
                cells.add(sq)
        frame = SurroundingRectangle(cells, buff=0.02, color=MUTED, stroke_width=1.2)
        cmap = __import__("matplotlib").colormaps["RdBu_r"]

        def col(v):
            return ManimColor.from_rgb(np.array(cmap((v + 1) / 2)[:3]))

        half = n // 2
        hemis = VGroup(
            T("L", 14, MUTED).next_to(VGroup(*cells[:half]), UP, buff=0.07),
            T("R", 14, MUTED).next_to(VGroup(*cells[half:n]), UP, buff=0.07),
            T("L", 14, MUTED).next_to(VGroup(*[cells[a * n] for a in range(half)]), LEFT, buff=0.07),
            T("R", 14, MUTED).next_to(VGroup(*[cells[a * n] for a in range(half, n)]), LEFT, buff=0.07),
        )
        grad = np.linspace(1, -1, 128)[:, None]
        cbar = img(P.to_rgba(grad, "RdBu_r", -1, 1), 1.0, smooth=True)
        cbar.stretch_to_fit_height(frame.height).stretch_to_fit_width(0.13).next_to(frame, RIGHT, buff=0.14)
        cbar_l = VGroup(
            T("+1", 13, MUTED).next_to(cbar, RIGHT, buff=0.06).align_to(cbar, UP),
            T("0", 13, MUTED).next_to(cbar, RIGHT, buff=0.06),
            T("−1", 13, MUTED).next_to(cbar, RIGHT, buff=0.06).align_to(cbar, DOWN),
        )
        m_title = T("metabolic connectivity", 17, OUTC).next_to(frame, UP, buff=0.32)

        # ... and the brain network it describes (right): one edge per matrix entry
        gcenter, gh = np.array([4.4, -0.35, 0.0]), 4.1
        ghost = self.t1_brain(gcenter, gh).set_opacity(0.22)
        outline = polar_curve(gcenter, gh / 2, P.subject_brain_radius, MUTED, 1.5)
        _, _, colors = P.parcellation()
        pts = [gcenter + np.array([x * gh / 2, y * gh / 2, 0.0]) for x, y in P.parcel_centroids_hr()]
        nodes = VGroup(*[
            Dot(p, radius=0.09, color=ManimColor.from_rgb(colors[k])).set_stroke(BG_COLOR, 2).set_z_index(3)
            for k, p in enumerate(pts)
        ])
        n_title = T("metabolic connectome", 17, OUTC).move_to(np.array([gcenter[0], m_title.get_y(), 0.0]))
        iu = np.triu_indices(n, 1)
        vmax = np.abs(S[iu]).max()

        def edge(a, b):
            v = S[a, b]
            strength = abs(v) / vmax
            w = np.clip((strength - 0.35) / 0.65, 0, 1)   # weak entries stay faint, strong ones dominate
            width, opacity = 0.6 + 4.2 * w ** 2, 0.05 + 0.9 * w ** 1.5
            if v < 0:
                width, opacity = 0.7 * width, 0.6 * opacity
            return (ArcBetweenPoints(pts[a], pts[b], angle=0.35)
                    .set_stroke(POS_C if v > 0 else NEG_C, width, opacity).set_z_index(1 + strength))

        edges = {(a, b): edge(a, b) for a in range(n) for b in range(a + 1, n)}
        legend = VGroup(
            VGroup(Line(ORIGIN, RIGHT * 0.4, color=POS_C, stroke_width=4), T("positive", 15, MUTED)).arrange(RIGHT, buff=0.12),
            VGroup(Line(ORIGIN, RIGHT * 0.4, color=NEG_C, stroke_width=4), T("negative", 15, MUTED)).arrange(RIGHT, buff=0.12),
        ).arrange(RIGHT, buff=0.45).move_to(np.array([gcenter[0], -2.5, 0.0]))

        self.caption("connectivity: every pair of parcel profiles is combined into one connectivity value.")
        self.play(fgroup.animate.scale(0.5).move_to(np.array([-5.2, -0.1, 0.0])),
                  FadeIn(cells), Create(frame), FadeIn(hemis), FadeIn(m_title), run_time=1.2)
        self.play(FadeIn(ghost), Create(outline), FadeIn(n_title),
                  LaggedStart(*[GrowFromCenter(d) for d in nodes], lag_ratio=0.04), run_time=1.3)

        # one pair, in full: two rows of F -> one matrix entry -> one edge
        fimg = fgroup[0]
        row_h = fimg.height / n
        row_box = lambda r, c: Rectangle(width=fimg.width + 0.06, height=row_h + 0.04, color=c, stroke_width=2.5).move_to(
            fimg.get_top() + DOWN * row_h * (r + 0.5))
        box_i, box_j = row_box(i, MRSI), row_box(j, OUTC)
        ring_i = Circle(radius=0.17).set_stroke(MRSI, 3).move_to(pts[i]).set_z_index(4)
        ring_j = Circle(radius=0.17).set_stroke(OUTC, 3).move_to(pts[j]).set_z_index(4)
        # The pairing metric is configurable, so it is drawn as a generic pairwise product.
        eq = MathTex(r"C_{ij}=F_i\otimes F_j", font_size=32, color=TXT).next_to(fgroup, DOWN, buff=0.45)
        c_ij, c_ji = cells[i * n + j], cells[j * n + i]
        # Level with row i, so the arrow on to the matrix passes above its "L" label.
        pair = MathTex(r"\otimes", font_size=52, color=TXT).move_to(np.array([
            (fimg.get_right()[0] + hemis[2].get_left()[0]) / 2, box_i.get_y(), 0.0]))
        ar_i = Arrow(box_i.get_right(), pair.get_left(), buff=0.06, color=MRSI, stroke_width=3, max_tip_length_to_length_ratio=0.15)
        ar_j = Arrow(box_j.get_right(), pair.get_left(), buff=0.06, color=OUTC, stroke_width=3, max_tip_length_to_length_ratio=0.15)
        ar_c = Arrow(pair.get_right(), c_ij.get_center(), buff=0.04, color=TXT, stroke_width=3, max_tip_length_to_length_ratio=0.06)
        val = T(f"C = {S[i, j]:.2f}", 15, TXT).next_to(frame, DOWN, buff=0.12)
        e_ij = edges[(min(i, j), max(i, j))]
        e_demo = e_ij.copy().set_stroke(POS_C if S[i, j] > 0 else NEG_C, 4.5, 1).set_z_index(2.5)

        self.play(Create(box_i), Create(box_j), Create(ring_i), Create(ring_j), Write(eq), run_time=1.2)
        self.play(GrowArrow(ar_i), GrowArrow(ar_j), FadeIn(pair, scale=0.6), run_time=1.0)
        self.play(GrowArrow(ar_c), run_time=0.6)
        self.caption("Each entry belongs to one pair of parcels: it is one edge of the brain network.")
        self.play(c_ij.animate.set_fill(col(S[i, j]), 1), c_ji.animate.set_fill(col(S[j, i]), 1), FadeIn(val),
                  Create(e_demo), run_time=1.0)
        self.wait(0.8)
        self.play(*[FadeOut(m) for m in (ar_i, ar_j, ar_c, pair, val, box_i, box_j, ring_i, ring_j)],
                  ReplacementTransform(e_demo, e_ij), run_time=0.6)

        # every other entry, row by row, each adding its edge
        steps = []
        for a in range(n):
            for b in range(a, n):
                if a == b:
                    steps.append(cells[a * n + a].animate.set_fill(col(S[a, a]), 1))
                elif edges[(a, b)] is not e_ij:
                    steps.append(AnimationGroup(cells[a * n + b].animate.set_fill(col(S[a, b]), 1),
                                                cells[b * n + a].animate.set_fill(col(S[b, a]), 1),
                                                Create(edges[(a, b)])))
        self.caption("Each computed entry adds its edge, red for positive and blue for negative, weighted by strength.")
        self.play(LaggedStart(*steps, lag_ratio=0.02), FadeIn(cbar), FadeIn(cbar_l), FadeIn(legend), run_time=6.0)
        self.caption("Homologous left/right regions and neighbouring parcels show strong metabolic connectivity.")
        self.wait(1.4)

        # the finished matrix next to the finished network
        mparts = (cells, frame, hemis, cbar, cbar_l, m_title)
        nparts = (ghost, outline, *edges.values(), nodes, n_title, legend)
        self.remove(*mparts, *nparts)
        matrix, network = Group(*mparts), Group(*nparts)
        self.add(matrix, network)
        self.play(FadeOut(fgroup), FadeOut(eq),
                  matrix.animate.scale(1.25).move_to(np.array([-3.3, -0.3, 0.0])),
                  network.animate.scale(1.15).move_to(np.array([3.0, -0.45, 0.0])), run_time=1.3)
        self.caption("Parcels are the nodes and every connectivity value a weighted edge: the metabolic connectome.")
        self.wait(2.6)
        self.exit_chapter()

    # 11 ----------------------------------------------------------------------
    def ch_reports(self):
        self.enter("Reports")
        rows = [
            ("derivatives/mrsiprep/sub-01/ses-01/", ""),
            ("├── anat/", "T1w · tissue · parcellation · transforms"),
            ("├── confounds/", "tissue fractions · QC masks"),
            ("├── mrsi/", "filtered and PVC maps · MRSI, T1w, MNI"),
            ("│   └── parcel/", "regional tables"),
            ("├── connectivity/", "profiles · connectivity · nodes / edges"),
            ("└── reports/", "HTML QC report · provenance"),
        ]
        paths = VGroup(*[M(path, 16, TXT) for path, _ in rows]).arrange(DOWN, aligned_edge=LEFT, buff=0.24)
        col_x = max(pth.get_right()[0] for pth in paths[1:]) + 0.3
        tree = VGroup()
        for pth, (_, desc) in zip(paths, rows):
            line = VGroup(pth)
            if desc:
                line.add(T(desc, 15, MUTED).move_to(np.array([col_x, pth.get_center()[1], 0]), aligned_edge=LEFT))
            tree.add(line)
        tree.move_to(np.array([-3.4, 0.3, 0.0]))

        win = RoundedRectangle(corner_radius=0.12, width=5.7, height=3.9).set_fill(PANEL, 1).set_stroke(MUTED, 1.2)
        win.move_to(np.array([3.75, -0.25, 0.0]))
        dots = VGroup(*[Dot(radius=0.05, color=c) for c in (RED, MRSI, "#3fb950")]).arrange(RIGHT, buff=0.08)
        dots.move_to(win.get_corner(UL) + np.array([0.3, -0.2, 0]))
        fname = M("sub-01_ses-01_desc-report.html", 12, MUTED).next_to(dots, RIGHT, buff=0.2)
        tabs = VGroup()
        for name in ("MRSI QC", "MRSI Raw", "Spike Filter", "T1-space alignment", "Coverage", "Parcellation"):
            lab = T(name, 10, TXT)
            box = RoundedRectangle(corner_radius=0.05, width=lab.width + 0.2, height=0.26).set_fill(BG_COLOR, 1).set_stroke(MUTED, 0.8)
            tabs.add(VGroup(box, lab.move_to(box)))
        tabs.arrange(RIGHT, buff=0.05)
        if tabs.width > win.width - 0.4:
            tabs.scale_to_fit_width(win.width - 0.4)
        tabs.next_to(dots, DOWN, buff=0.2).align_to(dots, LEFT)
        tab_qc, tab_align = tabs[0][0], tabs[3][0]
        tab_align.set_fill(ANAT, 0.35)

        # T1-space alignment tab: the MRSI map over the T1w, flickering as in the report
        met = P.REF_MET
        cc, th = np.array([2.55, -0.6, 0.0]), 2.9
        t1b = self.t1_brain(cc, th)
        lo, hi = P.met_range(met)
        up = P.upsample_smooth(P.spike_filter(met).smoothed)
        over = img(P.to_rgba(up, P.METABOLITE_CMAPS[met], lo, hi, BRAIN_MASK, 0.75), th, smooth=True).move_to(cc)
        edge = polar_curve(cc, th / 2, P.subject_brain_radius, ANAT, 2).set_z_index(2)
        leg = VGroup(T("T1w  (edges)", 14, ANAT), T(f"{met}  in T1w space", 14, MRSI), T("toggles over the T1w", 12, MUTED))
        leg.arrange(DOWN, aligned_edge=LEFT, buff=0.14).move_to(np.array([5.25, -0.45, 0.0]))

        # MRSI QC tab: ventricle detection and its Dice score
        vq = P.ventricle_qc()
        raw = P.raw_mrsi()[0][met]
        qh = 2.7
        qmap = img(met_rgba(raw, met, MRSI_MASK & ~np.isnan(raw)), qh).move_to(cc)
        qdet = img(P.solid_rgba(vq.detected[met], rgb(CYAN), 0.85), qh).move_to(cc).set_z_index(1)
        qref = mask_outline(qmap, vq.reference, WHITE, 2.5).set_z_index(2)
        chart, thr, _ = dice_chart(2.3, 1.3, size=12)
        VGroup(chart, thr).shift(np.array([4.05, -1.6, 0.0]))
        q_title = T(f"ventricle Dice  ·  pass ≥ {P.DICE_GOOD:.2f}", 12, MUTED).next_to(chart, UP, buff=0.3).align_to(chart[0], LEFT)
        verdict = T(f"median {vq.median_dice:.2f}  ·  pass", 14, "#3fb950").next_to(q_title, UP, buff=0.12).align_to(q_title, LEFT)

        prov = RoundedRectangle(corner_radius=0.1, width=3.7, height=1.45).set_fill(BG_COLOR, 1).set_stroke(OUTC, 1.4)
        prov_txt = M('{ "mrsiprep": "2.2.20",\n  "spike_filter": "RAN",\n  "t1_saturation_correction":\n      "SKIPPED", … }', 12, TXT)
        prov_txt.move_to(prov)
        prov_t = M("desc-provenance.json", 13, OUTC).next_to(prov, UP, buff=0.06).align_to(prov, LEFT)
        provenance = VGroup(prov, prov_txt, prov_t).move_to(np.array([-3.55, -2.3, 0.0]))

        self.caption("reports: BIDS-style derivatives for every recording ...")
        self.play(LaggedStart(*[FadeIn(r, shift=RIGHT * 0.2) for r in tree], lag_ratio=0.12), run_time=1.8)
        self.caption("... a self-contained HTML QC report: the T1w alignment ...")
        self.play(FadeIn(win), FadeIn(dots), FadeIn(fname), LaggedStart(*[FadeIn(t) for t in tabs], lag_ratio=0.1), run_time=1.1)
        self.play(FadeIn(t1b), FadeIn(over), Create(edge), FadeIn(leg), run_time=1.1)
        for _ in range(2):
            self.play(FadeOut(over), run_time=0.45)
            self.wait(0.25)
            self.play(FadeIn(over), run_time=0.45)
            self.wait(0.25)
        self.caption("... the ventricle Dice score of every metabolite map ...")
        self.play(tab_align.animate.set_fill(BG_COLOR, 1), tab_qc.animate.set_fill(MRSI, 0.35),
                  FadeOut(Group(t1b, over, edge, leg)), run_time=0.6)
        self.play(FadeIn(qmap), FadeIn(qdet), Create(qref), Create(chart[0]), FadeIn(chart[3]), FadeIn(q_title), run_time=0.9)
        self.play(LaggedStart(*[GrowFromEdge(b, DOWN) for b in chart[1]], lag_ratio=0.12), FadeIn(chart[2]), run_time=1.0)
        self.play(Create(thr), FadeIn(verdict), run_time=0.6)
        self.caption("... and a provenance record of every stage and binary.")
        self.play(FadeIn(provenance, shift=UP * 0.2), run_time=0.8)
        self.wait(2.4)

        # outro
        self.play(*[FadeOut(m) for m in self.mobjects], run_time=0.9)
        self.bar = None
        title = Text("MRSIPrep", font=FONT, font_size=96, weight=BOLD).set_color_by_gradient(ANAT, MRSI)
        url = M("mrsiprep.readthedocs.io", 24, TXT)
        install = M("pip install mrsiprep-docker", 18, MUTED)
        note = T("All images in this video are a synthetic phantom computed with the steps shown.", 15, MUTED)
        VGroup(title, url, install).arrange(DOWN, buff=0.35).move_to(UP * 0.3)
        note.to_edge(DOWN, buff=0.35)
        self.play(Write(title), run_time=1.4)
        self.play(FadeIn(url, shift=UP * 0.15), FadeIn(install, shift=UP * 0.15), FadeIn(note), run_time=0.9)
        self.wait(3.0)


# --------------------------------------------------------------------------- scenes
CHAPTER_METHODS = [
    "ch_title", "ch_inputs", "ch_tissue", "ch_spike", "ch_t1corr", "ch_quality", "ch_registration",
    "ch_pvc", "ch_parcellation", "ch_profiles", "ch_connectivity", "ch_reports",
]


class MRSIPrepPipeline(Chapters):
    def construct(self):
        for name in CHAPTER_METHODS:
            getattr(self, name)()


class Ch00Title(Chapters):
    def construct(self):
        self.ch_title()


class Ch01Inputs(Chapters):
    def construct(self):
        self.ch_inputs()


class Ch02Tissue(Chapters):
    def construct(self):
        self.ch_tissue()


class Ch03SpikeFilter(Chapters):
    def construct(self):
        self.ch_spike()


class Ch04T1Correction(Chapters):
    def construct(self):
        self.ch_t1corr()


class Ch05Quality(Chapters):
    def construct(self):
        self.ch_quality()


class Ch06Registration(Chapters):
    def construct(self):
        self.ch_registration()


class Ch07PVC(Chapters):
    def construct(self):
        self.ch_pvc()


class Ch08Parcellation(Chapters):
    def construct(self):
        self.ch_parcellation()


class Ch09Profiles(Chapters):
    def construct(self):
        self.ch_profiles()


class Ch10Connectivity(Chapters):
    def construct(self):
        self.ch_connectivity()


class Ch11Reports(Chapters):
    def construct(self):
        self.ch_reports()
