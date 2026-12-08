"""Streamlit form that assembles a runnable `mrsiprep-docker` command.

Auto-derived from the real CLI parser (mrsiprep.cli.parser.build_parser), so
the form's fields, choices, and defaults stay in sync with the actual CLI --
no second, hand-maintained copy of the 80+ flags to drift out of date. The
generated command uses the `mrsiprep-docker` host-side wrapper (see
docs/usage_basic.md), not `mrsiprep` directly -- mrsiprep itself only runs
inside the Docker image, not on the host.

This tool builds and displays the command string; it never shells out to
`docker run` (out of scope for a lightweight command-builder). It does,
however, offer a "Run preflight check" button that validates the current
form's inputs (file presence/validity for T1w, raw MRSI maps, mrsinmrs.json)
directly in-process -- the same read-only checks as `--validate-only`,
needing only mrsiprep's own pip dependencies (no Docker, no nipype/ANTs/
FreeSurfer, nothing written to disk).

Run with:
    streamlit run mrsiprep/interfaces/command_builder_app.py
"""

from __future__ import annotations

import argparse
import base64
import csv
import html
import json
import mimetypes
import re
import shlex
import sys
from pathlib import Path

import pandas as pd
import streamlit as st

from mrsiprep.cli.parser import (
    SUPPORTED_CRLB_UNITS,
    SUPPORTED_LINEWIDTH_UNITS,
    SUPPORTED_QUANTIFICATION_TOOLS,
    build_parser,
)
from mrsiprep.interfaces.bids_import import (
    classify_mrsi_filename,
    detect_sub_ses_from_marker,
    find_t1w_candidates,
    infer_anat_acq,
    migrate_batch,
    parse_subject_session_folder,
    scan_mrsi_subfolders,
)
from mrsiprep.io.mrsinmrs import load_mrsinmrs
from mrsiprep.utils.misc import read_participant_pairs
from mrsiprep.utils.version import mrsiprep_version
from mrsiprep.config.chimera_schemes import (
    SUPRA_REGION_LABELS,
    SUPRA_REGIONS,
    build_scheme_code,
    parse_scheme_code,
    valid_letters,
)
from mrsiprep.config.nuclei import DEFAULT_NUCLEUS, NucleusError, available_nuclei, metabolite_aliases
from mrsiprep.config.metabolite_scan_presets import available_preset_nuclei, scan_candidates
from mrsiprep.workflows.nipype_engine.steps_registry import STEP_DEPENDENCIES, validate_step_order

# Debug/internal flags not useful in a user-facing form.
EXCLUDED_FLAGS = {"--hello-world", "--help", "-h"}

# Analysis-step outcome-card thumbnails (see _render_wizard_analysis_step).
WIZARD_ASSETS_DIR = Path(__file__).parent / "assets"
WIZARD_NORMALIZE_THUMBNAIL = WIZARD_ASSETS_DIR / "wizard_normalize_thumbnail.svg"
WIZARD_CREATE_INPUTS_THUMBNAIL = WIZARD_ASSETS_DIR / "wizard_create_inputs_thumbnail.png"
WIZARD_THUMBNAIL_HEIGHT_PX = 220


def _render_wizard_thumbnail(path: Path, height_px: int = WIZARD_THUMBNAIL_HEIGHT_PX) -> None:
    """Render `path` into a fixed-height, full-width box, cropping (not
    stretching) to fill it -- st.image alone has no crop mode, and the two
    outcome-card source images have very different native aspect ratios
    (a wide/short metabolite-map montage vs. a near-square brain render),
    so stretching each to the column width independently made them look
    wildly disproportionate next to each other."""
    mime = mimetypes.guess_type(path.name)[0] or "image/png"
    encoded = base64.b64encode(path.read_bytes()).decode("ascii")
    st.markdown(
        f"<div style='width:100%;height:{height_px}px;border-radius:0.5rem;overflow:hidden;'>"
        f"<img src='data:{mime};base64,{encoded}' "
        f"style='width:100%;height:100%;object-fit:cover;display:block;'></div>",
        unsafe_allow_html=True,
    )

# store_true/store_false flag pairs sharing one dest (e.g. --fsl-deformable /
# --no-fsl-deformable): only the positive flag gets a widget; the negative
# flag is inferred by omission, matching how the two actually interact.
NEGATIVE_FLAG_PAIRS = {"--no-fsl-deformable"}

POSITIONAL_HELP = {
    "bids_dir": "Path to the BIDS dataset root.",
    "output_dir": "Path to write derivatives to.",
}

# Which CLI flags are relevant to each pipeline step, for the Custom
# Pipeline tab's and the guided wizard's Processing step's per-step
# expanders. Hand-maintained against the real per-step `config.*` reads
# traced in mrsiprep/workflows/steps.py (and its callees). parser.py's own
# argparse groups now mirror this same per-step structure (one group per
# STEP_SEQUENCE step), but this dict is kept independently hand-maintained
# rather than derived from it, since a handful of flags are read by more
# than one step and an argparse group can only pick one primary home for
# each. In particular:
# --regional-summary affects metprofiles, not regional; the quality-
# threshold flags (--snr-min/--linewidth-max/--crlb-max/--quantification-tool/
# --linewidth-unit/--nucleus/--quality-metrics) belong to mrsi_quality (where
# make_quality_masks runs), not mrsi_load; --metabolites belongs to prepare
# (it gates which metabolite maps load_mrsi_inputs loads at all, inside
# validate_recording -- see mrsiprep/io/validators.py), not mrsi_quality or
# mrsi_load, neither of which reads config.metabolites directly; --ref-met
# belongs to mrsi_reference (where generate_reference runs) as well as
# mrsi_load, where it also seeds orientation correction; --crlb-unit/
# --connectivity-space are validation-only/legacy no-ops never read by any
# step's own logic, so neither gets a widget here.
#
# Order within each step's list matters where one flag's visibility depends
# on another's value (e.g. "mrsi_parcellation"'s --parcellation-mode must
# render before --chimera-scheme/--atlas/etc.).
#
# Steps with an empty list have no step-specific flags of their own -- the
# Custom tab still lists them (for ordering/validation) but renders only a
# "No step-specific options" caption.
CUSTOM_STEP_FLAGS: dict[str, list[str]] = {
    "prepare": ["--metabolites"],
    "tissue_seg": ["--tissue-backend", "--overwrite-seg"],
    "anatprep": ["--registration-t1-target", "--csf-pv-threshold", "--overwrite-t1-reg"],
    "mrsi_load": ["--mrsinmrs-file", "--correct-mrsi-orientation", "--registration-backend", "--fsl-cost", "--ref-met"],
    "spike_filter": [
        "--no-filter", "--filter-fwhm-mm", "--spikepc", "--spike-max-cluster-voxels",
        "--spike-extreme-zscore", "--overwrite-filt",
    ],
    "t1_saturation_correction": ["--t1-correction", "--t1-correction-water-status", "--overwrite-t1corr"],
    "mrsi_reference": ["--ref-met"],
    "mrsi_quality": [
        "--quantification-tool", "--linewidth-unit", "--nucleus",
        "--quality-metrics", "--snr-min", "--linewidth-max", "--crlb-max",
    ],
    "registration": [
        "--registration-backend", "--ants-mrsi-to-t1-transform", "--ants-t1-to-template-transform",
        "--fsl-mrsi-to-t1-dof", "--fsl-mrsi-to-t1-init", "--fsl-t1-to-template-dof", "--fsl-cost",
        "--fsl-deformable", "--fsl-fnirt-warpres", "--fsl-fnirt-lambda", "--normalization",
        "--output-spaces", "--registration-t1-target", "--longitudinal",
        "--overwrite-t1-reg", "--overwrite-template-reg",
    ],
    "tissue_probmaps": ["--tissue-backend"],
    "tissue_qc": [],
    "pvc": ["--no-pvc", "--overwrite-pve"],
    "resampling": ["--output-spaces", "--output-mrsi-t1w", "--transform-spikemask", "--overwrite-transform"],
    "leakage_qc": [],
    "anat_parcellation_qc": [],
    "mrsi_parcellation": [
        "--parcellation-mode", "--chimera-scheme", "--chimera-scale", "--chimera-grow",
        "--fs-license", "--fs-subjects-dir", "--overwrite-chimera",
        "--atlas", "--custom-atlas", "--custom-atlas-lut",
    ],
    "regional": [],
    "connectivity": [
        "--write-connectivity", "--connectivity-method", "--connectivity-n-perturbations",
        "--connectivity-sigma-scale", "--connectivity-exclude-parcels", "--connectivity-max-parcel-id",
    ],
    "metprofiles": ["--regional-summary"],
    "reports": [],
}

assert set(CUSTOM_STEP_FLAGS) == set(STEP_DEPENDENCIES), (
    f"CUSTOM_STEP_FLAGS (command_builder_app.py) is out of sync with STEP_DEPENDENCIES "
    f"(steps_registry.py): {set(CUSTOM_STEP_FLAGS) ^ set(STEP_DEPENDENCIES)}"
)

# The two branches that converge at "registration", for the Custom Pipeline
# tab's two-column add-step UI: prepare/tissue_seg/anatprep (anatomical prep)
# runs independently of mrsi_load/spike_filter/t1_saturation_correction/
# mrsi_reference/mrsi_quality (MRSI loading/correction) -- neither needs the
# other to finish first, so they're offered as two parallel columns rather
# than one flat ordered list. Every other step runs after both converge,
# offered via a single selectbox below.
ANAT_BRANCH_STEPS = ["prepare", "tissue_seg", "anatprep"]
MRSI_BRANCH_STEPS = ["mrsi_load", "spike_filter", "t1_saturation_correction", "mrsi_reference", "mrsi_quality"]
DOWNSTREAM_STEPS = [
    name for name in CUSTOM_STEP_FLAGS if name not in ANAT_BRANCH_STEPS and name not in MRSI_BRANCH_STEPS
]

# Human-readable (label, help) overrides for the guided wizard, keyed by
# `action.dest` (not the raw "--flag" spelling, since that's what every
# argparse.Action already carries as its own stable identity regardless of
# option-string spelling). Consulted by _widget_for's label_override/
# help_override kwargs -- the raw CLI flag name is always appended as
# secondary text by the wizard's own rendering (see _render_wizard_data_step/
# _render_wizard_processing_step), never hidden, satisfying "CLI names
# secondary, not removed." A dest not listed here just falls back to
# _widget_for's own defaults (today's _dest_label(action)/action.help).
WIZARD_FIELD_LABELS: dict[str, tuple[str, str]] = {
    "bids_dir": ("Dataset folder", "Paste the path to your BIDS dataset root."),
    "output_dir": ("Output folder", "Where MRSIPrep derivatives and reports will be written."),
    "t1_pattern": (
        "T1w image pattern",
        "Filename pattern used to pick the T1w image for each recording. Give several patterns separated "
        "by commas to try them in order, or the path to a TSV/CSV table (subject, optional session, t1) "
        "that names a T1w file or pattern per recording.",
    ),
    "mrsinmrs_file": ("Acquisition metadata file", "The mrsinmrs.json file describing your MRSI acquisition."),
    "mrsi_input_dir": ("Raw MRSI data folder", "Root folder containing the raw MRSI derivatives."),
    "participant_label": (
        "Subjects",
        "Subject labels to process, without the 'sub-' prefix. To pin a specific session per subject, "
        "name it directly, e.g. '5301_ses-V6, 5323_ses-V4' -- no need to fill in Sessions for those.",
    ),
    "session_label": (
        "Sessions",
        "Session labels to process, without the 'ses-' prefix. Only applies to Subjects entries that "
        "don't already name their own session (e.g. plain '5301', not '5301_ses-V6').",
    ),
    "participants": ("Participant list file", "A TSV/CSV file listing which subject/session pairs to process."),
    "metabolites": ("Metabolites", "Which metabolite maps to process."),
    "ref_met": ("Reference metabolite", "The metabolite map used to register MRSI to the T1w anatomical."),
    "parcellation_mode": (
        "Parcellation method",
        "How brain regions are labeled for per-region metabolite and connectivity output.",
    ),
    "write_connectivity": (
        "Compute connectivity matrix",
        "Build a regional metabolic connectivity (similarity) matrix on top of the regional profiles.",
    ),
    "fs_license": ("FreeSurfer license file", "Required only when the parcellation method is 'chimera'."),
    "atlas": ("Atlas", "Which standardized atlas to warp into subject space."),
    "nthreads": ("Threads per recording", "ANTs/ITK thread count per subject/session process."),
    "nproc": ("Parallel recordings", "Number of subject/session recordings to process in parallel."),
    "work_dir": ("Work folder", "Scratch/intermediate files folder; safe to delete between runs."),
    "reports_only": (
        "Only regenerate reports",
        "Reuse every already-computed derivative as-is (tissue segmentation, registration, parcellation, "
        "etc. are never recomputed) and just rewrite QC tables, figures, and the HTML report. Use this "
        "after a run already completed, e.g. to pick up a report-template change, without reprocessing. "
        "Fails a recording with a clear error if a required upstream derivative is missing, rather than "
        "silently recomputing it.",
    ),
}

# Per-step flag groups shown as the Processing step's four expanders (plan
# §3, Step 3). Each entry's flags are looked up from CUSTOM_STEP_FLAGS
# (the per-step, hand-maintained flag-ownership dict above) -- unioned across
# every step name listed, in CUSTOM_STEP_FLAGS iteration order, with
# duplicates (a flag legitimately owned by more than one step, e.g.
# --ref-met) collapsed to their first occurrence. "Runtime and existing
# outputs" has no step of its own in CUSTOM_STEP_FLAGS (nthreads/nproc/
# work-dir/overwrite* have no per-step home -- see steps_registry.py's own
# notes) so it's listed as a fixed flag list instead of step names.
PROCESSING_EXPANDER_STEP_GROUPS: dict[str, list[str]] = {
    "Registration": ["registration", "anatprep"],
    "Tissue and relaxation corrections": [
        "tissue_seg", "spike_filter", "t1_saturation_correction", "pvc", "tissue_probmaps",
    ],
    "Parcellation and connectivity": ["mrsi_parcellation", "regional", "connectivity", "metprofiles"],
}

RUNTIME_EXPANDER_FLAGS: list[str] = [
    "--reports-only",
    "--nthreads", "--nproc", "--work-dir", "--overwrite",
    "--overwrite-seg", "--overwrite-t1-reg", "--overwrite-template-reg", "--overwrite-filt",
    "--overwrite-t1corr", "--overwrite-pve", "--overwrite-transform", "--overwrite-chimera",
]

# Branch colors for the flowchart (see _render_step_flowchart) -- matches
# the Custom Pipeline tab's own branch badges (_branch_badge), plus one more
# for the display-only pseudo-nodes (anat_load/load_template).
_FLOWCHART_BRANCH_COLOR = {"anat": "#79a269", "mrsi": "#2c96ab", "down": "#9376c5", "pseudo": "#ce9752"}

# Fixed, display-only pseudo-nodes -- never real --steps values (none is in
# CUSTOM_STEP_FLAGS, addable/removable in the Custom Pipeline tab, or passed
# to validate_step_order), drawn purely so the diagram reads clearly:
#
# - ANAT_LOAD_NODE: the anat branch's own loading stage, mirroring mrsi_load
#   starting the mrsi branch -- real code has no separate "load" step before
#   tissue_seg, prepare's own T1w/BIDS lookup covers it, but drawing the two
#   branches with visually matching starting points is clearer than leaving
#   the anat branch looking like it starts mid-stream.
# - TEMPLATE_NODE: T1w-to-MNI ("anat-template") registration is a real
#   second stage inside the single real "registration" step itself
#   (run_registration_workflow runs it conditionally, only when MNI output/
#   parcellation is requested -- see mrsiprep/workflows/registration.py),
#   not a separate STEP_SEQUENCE entry -- drawn feeding a second, separately
#   labeled box for that same "registration" step (see
#   REGISTRATION_MRSI_T1_NODE/REGISTRATION_TEMPLATE_NODE below).
ANAT_LOAD_NODE = "anat_load"
TEMPLATE_NODE = "load_template"

# "registration" is drawn as two boxes (same single real step, two labeled
# faces) since it does two independent things: MRSI<->T1w (always) and
# T1w<->MNI template (conditionally) -- see TEMPLATE_NODE's note above.
REGISTRATION_MRSI_T1_NODE = "registration_mrsi_t1"
REGISTRATION_TEMPLATE_NODE = "registration_t1_template"

_PSEUDO_NODES = {ANAT_LOAD_NODE, TEMPLATE_NODE, REGISTRATION_MRSI_T1_NODE, REGISTRATION_TEMPLATE_NODE}

_NODE_LABELS = {
    ANAT_LOAD_NODE: "anat_load",
    TEMPLATE_NODE: "load_template",
    REGISTRATION_MRSI_T1_NODE: "registration (MRSI↔T1w)",
    REGISTRATION_TEMPLATE_NODE: "registration (T1w↔MNI)",
    # transform_mrsi_maps resamples into whichever of T1w/MNI space(s)
    # --output-spaces actually requests, same dual nature as registration,
    # but it's one real function call (not two stages), so it stays one box
    # -- just a label clarifying what it resamples into.
    "resampling": "resampling (T1w + MNI)",
}


# Which real step's CUSTOM_STEP_FLAGS entry a display node's hover tooltip
# should pull its argument list from. Display nodes not listed here either
# are a real step already (so CUSTOM_STEP_FLAGS[step_name] applies directly)
# or have no args of their own (ANAT_LOAD_NODE/TEMPLATE_NODE -- purely
# cosmetic placeholders, see their own docstring notes above).
_NODE_FLAG_SOURCE = {
    REGISTRATION_MRSI_T1_NODE: "registration",
    REGISTRATION_TEMPLATE_NODE: "registration",
}


def _node_tooltip(step: str, values: dict) -> str:
    """Hover text for one flowchart node: its current argument values, one
    per line. Rebuilt fresh on every render (same `values` dict the rest of
    the form already uses), so it reflects whatever the user has typed in
    so far -- no JS needed, since Streamlit reruns and redraws this whole
    SVG on every widget change already."""
    flags = CUSTOM_STEP_FLAGS.get(_NODE_FLAG_SOURCE.get(step, step), [])
    if not flags:
        return _NODE_LABELS.get(step, step)
    lines = [_NODE_LABELS.get(step, step)]
    for flag in flags:
        value = values.get(flag)
        if value in (None, "", False, []):
            continue
        lines.append(f"{flag} = {value}")
    if len(lines) == 1:
        lines.append("(all defaults)")
    return "\n".join(lines)


def _flowchart_branch(step_name: str) -> str:
    if step_name in _PSEUDO_NODES:
        return "pseudo"
    if step_name in ANAT_BRANCH_STEPS:
        return "anat"
    if step_name in MRSI_BRANCH_STEPS:
        return "mrsi"
    return "down"


def _is_qc_only_step(step_name: str) -> bool:
    """True when `step_name`'s outputs are never required/optional by any
    step except "reports" -- derived straight from STEP_DEPENDENCIES rather
    than a hardcoded name list, so any *future* step shaped the same way
    (a QC/report-building side-effect nothing downstream consumes) diverges
    in the flowchart automatically, regardless of which module its code
    ends up living in. A step with no real downstream consumer at all
    (empty `consumers`) also counts, matching "reports" itself (which is
    excluded separately, it's the merge point, not a QC leaf)."""
    if step_name not in STEP_DEPENDENCIES or step_name == "reports":
        return False
    produced = STEP_DEPENDENCIES[step_name].produces
    consumers = {
        other for other, deps in STEP_DEPENDENCIES.items()
        if other != step_name and (produced & deps.requires or produced & deps.optional)
    }
    return consumers <= {"reports"}


def _display_chains(step_names: list[str], filter_enabled: bool, t1_correction_enabled: bool):
    """Builds the display chains (lists of display node ids, mixing real
    step names with the fixed pseudo-nodes above), applying every
    display-only rule in one place:
    - "prepare" is never drawn (shared prerequisite of both branches, not a
      per-branch stage).
    - The anat branch always starts with the display-only ANAT_LOAD_NODE.
    - "spike_filter" is only drawn when `filter_enabled` (i.e. --no-filter
      is not set) -- otherwise it's a pure no-op pass-through (see
      run_spike_filter_workflow), same convention as t1_saturation_correction
      below.
    - "t1_saturation_correction" is only drawn when `t1_correction_enabled`
      (i.e. --t1-correction is not "none") -- otherwise it's a pure no-op
      pass-through and showing it as a stage implies it does something.
    - "registration", if present, is drawn as REGISTRATION_MRSI_T1_NODE
      (always) immediately followed by REGISTRATION_TEMPLATE_NODE (always,
      fed additionally by TEMPLATE_NODE) in the downstream chain -- both
      represent the single real "registration" step; downstream steps are
      wired from REGISTRATION_TEMPLATE_NODE.
    - Any step for which _is_qc_only_step() is true (today: tissue_qc,
      leakage_qc) is pulled out of the main downstream chain entirely --
      it's a side effect nothing but "reports" ever reads, so the main
      chain shouldn't visually route through it. It's returned separately
      as (step, producer) pairs: `producer` is the nearest earlier step in
      `present_order` that is NOT itself QC-only (so a QC step always
      branches off its real upstream dependency, not another QC step).

    Returns (anat_chain, mrsi_chain, downstream_chain, qc_branches) where
    qc_branches is a list of (qc_step, producer_step) pairs.
    """
    present_order = [s for s in CUSTOM_STEP_FLAGS if s in step_names]

    anat_chain = [ANAT_LOAD_NODE] + [s for s in present_order if s in ANAT_BRANCH_STEPS and s != "prepare"]

    mrsi_chain = []
    for s in present_order:
        if s not in MRSI_BRANCH_STEPS:
            continue
        if s == "spike_filter" and not filter_enabled:
            continue
        if s == "t1_saturation_correction" and not t1_correction_enabled:
            continue
        mrsi_chain.append(s)

    downstream_chain = []
    qc_branches: list[tuple[str, str]] = []
    last_main_step = None
    for s in present_order:
        if s not in DOWNSTREAM_STEPS:
            continue
        if _is_qc_only_step(s):
            if last_main_step is not None:
                qc_branches.append((s, last_main_step))
            continue
        if s == "registration":
            downstream_chain.append(REGISTRATION_MRSI_T1_NODE)
            downstream_chain.append(REGISTRATION_TEMPLATE_NODE)
            last_main_step = REGISTRATION_TEMPLATE_NODE
            continue
        downstream_chain.append(s)
        last_main_step = s

    return anat_chain, mrsi_chain, downstream_chain, qc_branches


def _step_edges(
    step_names: list[str], filter_enabled: bool = True, t1_correction_enabled: bool = False
) -> list[tuple[str, str]]:
    """(from, to) edges among the display chains built by _display_chains:
    one edge per consecutive pair within each of the three main lanes (anat
    branch, mrsi branch, downstream), plus the two branches' own convergence
    edges into the downstream chain's first entry, plus TEMPLATE_NODE's
    fixed edge into REGISTRATION_TEMPLATE_NODE when registration is drawn,
    plus the QC column's own edges: one short producer->qc_step edge per QC
    branch, one edge chaining each QC step down to the next one in the
    column (so the column reads top-to-bottom as its own mini-chain instead
    of each branch independently reaching back across to "reports"), and a
    single final edge from the column's last entry into "reports".
    Deliberately simplified relative to STEP_DEPENDENCIES' full transitive
    accuracy (a step like "reports" legitimately requires most of the
    pipeline's outputs, and drawing all of that produces an unreadable
    tangle) -- full key-level dependencies remain enforced by
    validate_step_order() regardless of what this diagram draws."""
    anat_chain, mrsi_chain, downstream_chain, qc_branches = _display_chains(
        step_names, filter_enabled, t1_correction_enabled
    )

    edges: list[tuple[str, str]] = []
    for chain in (anat_chain, mrsi_chain, downstream_chain):
        for a, b in zip(chain, chain[1:]):
            edges.append((a, b))
    if downstream_chain:
        first_downstream = downstream_chain[0]
        if anat_chain:
            edges.append((anat_chain[-1], first_downstream))
        if mrsi_chain:
            edges.append((mrsi_chain[-1], first_downstream))
        if REGISTRATION_TEMPLATE_NODE in downstream_chain:
            edges.append((TEMPLATE_NODE, REGISTRATION_TEMPLATE_NODE))
    # Only the column's very first entry gets a direct producer->qc_step
    # edge; every later entry is reached purely by the chain below, even
    # when it happens to share the same real producer as an earlier entry
    # (e.g. connectivity and metprofiles both come from "regional") --
    # otherwise that producer would get a second, redundant, crossing edge
    # straight to the later entry too.
    if qc_branches:
        edges.append((qc_branches[0][1], qc_branches[0][0]))
    for (a, _producer_a), (b, _producer_b) in zip(qc_branches, qc_branches[1:]):
        edges.append((a, b))
    if qc_branches and "reports" in downstream_chain:
        edges.append((qc_branches[-1][0], "reports"))
    return edges


def _flowchart_layout(
    step_names: list[str], filter_enabled: bool = True, t1_correction_enabled: bool = False
) -> dict[str, tuple[float, float]]:
    """Node center positions for the display chains built by
    _display_chains: anat-branch chain in a left column, mrsi-branch chain
    in a right column (each its own straight line, independent of the
    other), then the downstream chain centered below in one single straight
    line -- matching _step_edges' lanes exactly, so the drawn lines never
    cross. TEMPLATE_NODE is placed in a fourth, far-right column at
    mrsi_load's own row height (row 0), the same height ANAT_LOAD_NODE/
    mrsi_load themselves sit at, not at the (lower) registration row. All
    QC-only steps (tissue_qc, leakage_qc, connectivity, metprofiles, ...)
    share one single far-right column, stacked top-to-bottom in pipeline
    order -- not one column per producer -- since that reads as the
    column's own short, clean mini-chain (short horizontal leg in from its
    producer, short vertical leg down to the next QC entry) instead of
    several long diagonals each reaching back across to "reports"."""
    card_w, card_h, col_gap, row_gap = 170, 50, 110, 60
    positions: dict[str, tuple[float, float]] = {}

    anat_chain, mrsi_chain, downstream_chain, qc_branches = _display_chains(
        step_names, filter_enabled, t1_correction_enabled
    )
    left_x = card_w / 2 + 10
    right_x = left_x + card_w + col_gap
    for i, step in enumerate(anat_chain):
        positions[step] = (left_x, 10 + card_h / 2 + i * (card_h + row_gap))
    for i, step in enumerate(mrsi_chain):
        positions[step] = (right_x, 10 + card_h / 2 + i * (card_h + row_gap))

    if downstream_chain:
        center_x = (left_x + right_x) / 2 if (anat_chain and mrsi_chain) else (
            left_x if anat_chain else (right_x if mrsi_chain else card_w / 2 + 10)
        )
        base_y = 10 + max(len(anat_chain), len(mrsi_chain), 1) * (card_h + row_gap) + row_gap
        producer_row: dict[str, int] = {}
        for i, step in enumerate(downstream_chain):
            positions[step] = (center_x, base_y + i * (card_h + row_gap))
            producer_row[step] = i

        if REGISTRATION_TEMPLATE_NODE in downstream_chain:
            template_x = right_x + card_w + col_gap
            positions[TEMPLATE_NODE] = (template_x, 10 + card_h / 2)

        # One shared column: stacked in the order _step_edges already chains
        # them in (pipeline order, i.e. qc_branches' own order), starting
        # one row below the main chain's first entry so the column's first
        # box lines up near its own producer rather than the very top.
        qc_x = center_x + card_w + col_gap
        qc_start_row = min((producer_row.get(p, 0) for _q, p in qc_branches), default=0)
        for i, (qc_step, _producer) in enumerate(qc_branches):
            positions[qc_step] = (qc_x, base_y + (qc_start_row + i) * (card_h + row_gap))

    return positions


def _render_step_flowchart(step_names: list[str], values: dict | None = None) -> None:
    """Renders a flowchart of `step_names` as an inline SVG: two parallel
    branch columns (anat, mrsi) converging into one straight downstream
    line (see _step_edges/_flowchart_layout/_display_chains) -- a pure
    read-only diagram, no interactivity, built fresh from the current
    `step_names` every call so the Custom Pipeline tab's graph updates
    automatically on every rerun (i.e. every time a step is added/removed/
    reordered, since Streamlit reruns the whole script on each interaction).

    `values` is the form's current flag values (same dict _build_command
    reads), used only to resolve whether spike filtering/T1 water
    correction are actually enabled for display purposes -- defaults to
    "both as if not yet decided" (filtering on, since that's the CLI
    default; T1 correction off, since that's the CLI default) when no
    `values` is given."""
    if not step_names:
        st.caption("Add a step to see its flowchart.")
        return

    values = values or {}
    filter_enabled = not values.get("--no-filter", False)
    t1_correction_enabled = values.get("--t1-correction", "none") not in (None, "none")

    edges = _step_edges(step_names, filter_enabled, t1_correction_enabled)
    positions = _flowchart_layout(step_names, filter_enabled, t1_correction_enabled)
    card_w, card_h = 170, 50
    xs = [p[0] for p in positions.values()]
    ys = [p[1] for p in positions.values()]
    width = max(xs) + card_w / 2 + 20
    height = max(ys) + card_h / 2 + 20

    # CSS tooltip instead of SVG's native <title> -- <title> carries the
    # browser/OS's own hover delay (commonly ~1s, not controllable from
    # SVG/CSS), which read as sluggish. A plain CSS :hover rule shows its
    # target the instant the pointer enters the node, no delay.
    tooltip_css = (
        "<style>"
        ".fc-node{cursor:default}"
        ".fc-tip{opacity:0;transition:none;pointer-events:none}"
        ".fc-node:hover .fc-tip{opacity:1}"
        ".fc-tip-box{background:#0b0f16;border:1px solid #3a4a63;border-radius:6px;padding:6px 9px;"
        "font:11px/1.45 Arial,sans-serif;color:#e7ecf6;white-space:pre;box-shadow:0 4px 14px rgba(0,0,0,.4)}"
        "</style>"
    )
    parts = [
        tooltip_css,
        f"<svg viewBox='0 0 {width:.0f} {height:.0f}' width='100%' "
        f"style='max-width:{width:.0f}px' xmlns='http://www.w3.org/2000/svg'>",
        "<defs><marker id='fc-arrow' viewBox='0 0 8 8' markerWidth='6.5' markerHeight='6.5' "
        "refX='7' refY='4' orient='auto' markerUnits='userSpaceOnUse'>"
        "<path d='M1 1 L7 4 L1 7 Z' fill='#9aa7bd'/></marker></defs>",
    ]
    for a, b in edges:
        ax, ay = positions[a]
        bx, by = positions[b]
        if a == TEMPLATE_NODE:
            # TEMPLATE_NODE sits far to the right at row 0, while its target
            # (REGISTRATION_TEMPLATE_NODE) is several rows down in the
            # center column -- a top-to-bottom curve would visually cross
            # straight through REGISTRATION_MRSI_T1_NODE's box sitting right
            # above it. Route side-to-side instead: leave from the left
            # edge of the template card, enter the right edge of its
            # target, so the curve passes to the right of every node
            # in between rather than through them.
            x1, y1 = ax - card_w / 2, ay
            x2, y2 = bx + card_w / 2, by
            mid_x = (x1 + x2) / 2
            d = f"M {x1:.1f} {y1:.1f} C {mid_x:.1f} {y1:.1f}, {mid_x:.1f} {y2:.1f}, {x2:.1f} {y2:.1f}"
            parts.append(f"<path d='{d}' stroke='#9aa7bd' stroke-width='1.6' fill='none' marker-end='url(#fc-arrow)'/>")
            continue
        x1, y1 = ax, ay + card_h / 2
        x2, y2 = bx, by - card_h / 2
        mid_y = (y1 + y2) / 2
        if abs(x2 - x1) > 4:
            d = f"M {x1:.1f} {y1:.1f} C {x1:.1f} {mid_y:.1f}, {x2:.1f} {mid_y:.1f}, {x2:.1f} {y2:.1f}"
        else:
            d = f"M {x1:.1f} {y1:.1f} L {x2:.1f} {y2:.1f}"
        parts.append(f"<path d='{d}' stroke='#9aa7bd' stroke-width='1.6' fill='none' marker-end='url(#fc-arrow)'/>")
    tip_w, tip_h = 230, 90
    for step in positions:
        cx, cy = positions[step]
        color = _FLOWCHART_BRANCH_COLOR[_flowchart_branch(step)]
        x, y = cx - card_w / 2, cy - card_h / 2
        label = _NODE_LABELS.get(step, step)
        # CSS-hover tooltip (see tooltip_css above) rather than SVG's native
        # <title>, for instant feedback. Rebuilt fresh from `values` on
        # every Streamlit rerun, so its content is always the form's
        # current state, not stale. Positioned above the card, clamped so
        # it doesn't run off the left/top edge of the canvas.
        tooltip_lines = _node_tooltip(step, values).split("\n")
        tooltip_html = "<br/>".join(html.escape(line) for line in tooltip_lines)
        tip_x = max(4, min(cx - tip_w / 2, width - tip_w - 4))
        tip_y = max(0, y - tip_h - 8)
        parts.append(
            f"<g class='fc-node'>"
            f"<rect x='{x:.1f}' y='{y:.1f}' width='{card_w}' height='{card_h}' rx='8' "
            f"fill='#1d2534' stroke='#303c52' stroke-width='1'/>"
            f"<rect x='{x:.1f}' y='{y + 8:.1f}' width='4' height='{card_h - 16}' rx='2' fill='{color}'/>"
            f"<text x='{x + 12:.1f}' y='{cy + 4:.1f}' font-size='11.5' font-weight='700' "
            f"fill='#e7ecf6' font-family='Arial,sans-serif'>{label}</text>"
            f"<foreignObject class='fc-tip' x='{tip_x:.1f}' y='{tip_y:.1f}' width='{tip_w}' height='{tip_h}'>"
            f"<div xmlns='http://www.w3.org/1999/xhtml' class='fc-tip-box'>{tooltip_html}</div>"
            f"</foreignObject>"
            f"</g>"
        )
    parts.append("</svg>")
    st.markdown(
        f"<div style='border:1px solid #303c52;border-radius:10px;background:#11161f;"
        f"padding:12px;overflow-x:auto'>{''.join(parts)}</div>",
        unsafe_allow_html=True,
    )


def _dest_label(action: argparse.Action) -> str:
    return action.option_strings[0] if action.option_strings else action.dest


def _is_flag(action: argparse.Action) -> bool:
    return action.nargs == 0


def _path_check(path_str: str) -> bool:
    """True when `path_str` is non-empty and exists on disk -- used to show
    an inline green checkmark next to a required-argument path field, purely
    a UI hint (not re-validation; real validation stays in _compute_preflight)."""
    return bool(path_str) and Path(path_str).exists()


def _render_check(ok: bool, missing_hint: str = "") -> None:
    """Small inline status marker rendered right after a required field:
    a green check once it resolves to something real, a muted placeholder
    otherwise so the row doesn't jump around as fields fill in."""
    if ok:
        st.markdown(
            "<div style='padding-top:1.9rem;font-size:1.3rem;color:#1a7f37;text-align:center' title='Looks good'>✔</div>",
            unsafe_allow_html=True,
        )
    else:
        st.markdown(
            f"<div style='padding-top:1.9rem;font-size:1.3rem;color:#c7cdd6;text-align:center' title='{missing_hint}'>·</div>",
            unsafe_allow_html=True,
        )


def _participant_tokens(path_str: str) -> list[str]:
    """The recordings a participants file names, as --participant-label tokens
    ('S001' or 'S001_ses-V1'), read with MRSIPrep's own parser so the choices
    match what a run would process. Empty if the file is missing or unreadable."""
    path = Path(path_str) if path_str else None
    if path is None or not path.is_file():
        return []
    try:
        pairs = read_participant_pairs(path)
    except (OSError, ValueError, UnicodeDecodeError, csv.Error):
        return []
    return [f"{sub}_ses-{ses}" if ses else sub for sub, ses in pairs]


def _render_participants_widget(
    action: argparse.Action, bids_dir: str, key_prefix: str = "field_", label: str | None = None,
    default_selected: list[str] | None = None,
):
    """Text input for --participants plus a "View" button that previews the
    TSV/CSV's first rows, since a bad/mistyped subject-session list here
    silently filters out every subject rather than erroring loudly.

    Below it, a multiselect of the file's recordings lets the user process a
    subset: returns ``(participants_path_or_None, selected_tokens)``, and a
    non-empty selection is emitted as --participant-label instead of
    --participants. `default_selected` re-seeds that selection when the
    widget is rendered again (the wizard's shadow copy).

    Live-autocompletes to <bids_dir>/participants_allsessions.tsv (the file
    BIDSLayout.discover_recordings() itself falls back to) until the
    "Custom path" checkbox is checked, same pattern as mrsi_input_dir and
    --mrsinmrs-file above.

    `key_prefix` isolates this widget's session-state keys from another
    caller rendering the same flag elsewhere (the Custom Pipeline tab uses
    "custom_field_" so its own --participants widget never collides with
    the Standardized tab's). `label` optionally overrides the displayed
    label (defaults to `_dest_label(action)`, preserving every existing
    call site's behavior)."""
    label = label if label is not None else _dest_label(action)
    help_text = (action.help or "").strip()
    key = f"{key_prefix}{action.dest}"
    default_path = f"{bids_dir.rstrip('/')}/participants_allsessions.tsv" if bids_dir else ""
    custom_before = st.session_state.get(f"{key}_custom", False)
    if not custom_before:
        # See mrsi_input_dir/--mrsinmrs-file above: only force-sync the
        # default while disabled, or a `value=` on every rerun would revert
        # whatever the user types once custom mode is on.
        st.session_state[key] = default_path
    # Input, "Custom path" checkbox, "View" button, and a status check share
    # one row instead of stacking across three lines -- the checkbox/button/
    # check only need a narrow column each, so most of the row stays with
    # the text field.
    col_input, col_custom, col_view, col_mark = st.columns([5, 2, 1, 1])
    with col_input:
        path_str = st.text_input(label, help=help_text, key=key, disabled=not custom_before)
    with col_custom:
        st.markdown("<div style='height:1.6rem'></div>", unsafe_allow_html=True)
        custom = st.checkbox(
            "Custom path",
            value=custom_before,
            key=f"{key}_custom",
            help="Off by default, which keeps --participants at "
            "<bids_dir>/participants_allsessions.tsv. Check this only if the subject/session "
            "list lives somewhere else.",
        )
    with col_view:
        st.markdown("<div style='height:1.6rem'></div>", unsafe_allow_html=True)
        view_clicked = st.button("View", key=f"{key}_view", disabled=not path_str)
    with col_mark:
        # Informational only -- --participants has a directory-scan fallback
        # when missing, so it never gates the preflight-ready highlight.
        _render_check(_path_check(path_str), "Optional: falls back to a directory scan if missing")
    if view_clicked:
        path = Path(path_str)
        if not path.exists():
            st.error(f"File not found: {path}")
        else:
            try:
                sep = "\t" if path.suffix.lower() == ".tsv" else None
                preview = pd.read_csv(path, sep=sep, engine="python")
                if len(preview) > 500:
                    st.caption(f"Showing the first 500 of {len(preview)} rows.")
                    preview = preview.head(500)
                st.dataframe(preview)
            except UnicodeDecodeError:
                st.warning(
                    f"{path} is not plain text -- likely encrypted at rest (e.g. GPG) rather than "
                    "corrupt. MRSIPrep falls back to a directory scan to discover recordings when "
                    "this file can't be read, so processing still works; it just can't be "
                    "previewed here."
                )
            except Exception as exc:  # noqa: BLE001 -- best-effort preview, any parse error is shown as-is
                st.error(f"Could not preview {path}: {exc}")

    selected: list[str] = []
    tokens = _participant_tokens(path_str)
    if tokens:
        sel_key = f"{key}_selected"
        if sel_key not in st.session_state:
            st.session_state[sel_key] = [t for t in (default_selected or []) if t in tokens]
        selected = st.multiselect(
            "Process only these recordings",
            tokens,
            key=sel_key,
            placeholder=f"All {len(tokens)} recordings in the file",
            help="Leave empty to process every recording in the file. Picking some passes just those "
            "with --participant-label instead of the whole file.",
        )
    return (path_str if (custom and path_str) else None), list(selected)


# mrsiprep's own recommended --chimera-scheme default: not the same as each
# position's upstream-chimera "default" letter (several positions, e.g.
# Thalamus/Amygdala/Hippocampus/Hypothalamus/Brainstem, use a more specific
# FreeSurfer sub-parcellation instead of upstream's own plain Aseg default).
RECOMMENDED_CHIMERA_CODE = "LFMIHIFIFF"


def _render_chimera_scheme_picker(
    scheme_action: argparse.Action, scale_action: argparse.Action, grow_action: argparse.Action, key_prefix: str = ""
):
    """One dropdown per supra-region (instead of a raw 10-letter code), composing
    --chimera-scheme live; the cortex dropdown's scale/seg choices (e.g. Lausanne's
    1-5 vs. Schaefer's 100-1000) replace --chimera-scale's own generic widget,
    since valid values depend entirely on which cortical atlas is picked.

    `key_prefix` isolates this widget's session-state keys from another
    caller rendering the same picker elsewhere (see _render_participants_widget)."""
    recommended = {region: letter for region, letter in zip(SUPRA_REGIONS, RECOMMENDED_CHIMERA_CODE)}
    by_region: dict[str, str] = {}
    cols = st.columns(5)
    for i, region in enumerate(SUPRA_REGIONS):
        letters = valid_letters(region)
        options = sorted(letters)
        label = SUPRA_REGION_LABELS.get(region, region)
        if len(options) == 1:
            by_region[region] = options[0]
            cols[i % 5].caption(f"**{label}**: {letters[options[0]]['name']} ({options[0]}) (only option)")
            continue
        default_letter = recommended.get(region, options[0])
        fmt = lambda letter, letters=letters, default_letter=default_letter: (
            f"{letters[letter]['name']} ({letter})" + (" (default)" if letter == default_letter else "")
        )
        selected = cols[i % 5].selectbox(
            label, options, index=options.index(default_letter), format_func=fmt, key=f"{key_prefix}chimera_{region}"
        )
        by_region[region] = selected

    code = build_scheme_code(by_region)
    # Several schemes can be built in one run (--chimera-scheme takes a comma list):
    # "Add" collects them; with none added, the scheme composed above is used.
    added_key = f"{key_prefix}chimera_added_schemes"
    added = st.session_state.setdefault(added_key, [])
    col_code, col_add = st.columns([4, 1])
    col_code.code(code, language=None)
    if col_add.button("Add this scheme", key=f"{key_prefix}chimera_add_scheme", disabled=code in added):
        added.append(code)
    if added:
        st.caption("Schemes in the command (each one is built):")
        for scheme in list(added):
            col_s, col_rm = st.columns([4, 1])
            col_s.code(scheme, language=None)
            if col_rm.button("Remove", key=f"{key_prefix}chimera_remove_{scheme}"):
                added.remove(scheme)
                st.rerun()
    else:
        st.caption("Add schemes to build several Chimera parcellations in one run; with none added, the scheme above is used.")
    schemes = list(added) or [code]

    scale_value, grow_value = None, None
    # --chimera-scale only applies to multi-resolution cortices (e.g. Lausanne):
    # offer it for the first selected scheme that has one.
    cortical_letters = [parse_scheme_code(s)["Cortical"] for s in schemes]
    cortical_letter = next((c for c in cortical_letters if valid_letters("Cortical")[c]["scales"]), cortical_letters[0])
    cortical_info = valid_letters("Cortical")[cortical_letter]
    scales = cortical_info["scales"]
    if scales:
        label = f"--chimera-scale ({cortical_info['name']} resolution)"
        default = "3" if "3" in scales else scales[0]
        # Key includes the cortical letter: scale's valid options depend
        # entirely on which cortical atlas is chosen (Lausanne's 1-5 vs.
        # Schaefer's 100-1000, etc), so switching atlas must start this
        # widget fresh rather than try to reconcile old state against a
        # new, unrelated options list.
        scale_value = st.selectbox(
            label, scales, index=scales.index(default) if default in scales else 0,
            key=f"{key_prefix}chimera_scale_adaptive_{cortical_letter}",
        )
    else:
        st.caption(f"{cortical_info['name']} has no --chimera-scale resolution variants; --chimera-scale is ignored for this cortical choice.")

    grow_value = str(st.number_input(
        _dest_label(grow_action),
        value=int(grow_action.default),
        min_value=0,
        help=(grow_action.help or "").strip(),
        key=f"{key_prefix}chimera_grow_adaptive",
    ))

    return ",".join(schemes), scale_value, grow_value


def _render_atlas_widget(
    action: argparse.Action,
    key_prefix: str = "field_",
    label: str | None = None,
    default_override: str | None = None,
):
    """Multiselect of every bundled atlas actually found under mrsiprep/data/atlas/
    (instead of a free-text field defaulting to one hardcoded name), plus the
    parameterized synthetic choices --atlas also accepts (custom/schaefer<N>/
    mist197/cubic<N>mm). Several atlases can be picked (--atlas takes a comma
    list, each resolved independently), and an unlisted name can be typed in.

    `key_prefix` isolates this widget's session-state keys from another
    caller rendering the same flag elsewhere (see _render_participants_widget).
    `label` optionally overrides the displayed label (defaults to
    `_dest_label(action)`, preserving every existing call site's behavior).

    `default_override` (a comma list, e.g. the wizard's shadow copy) seeds the
    selection through `default=` instead of the caller writing to this
    widget's session_state key before calling in -- Streamlit forbids setting
    a widget's session_state key on the same run it's also given a default."""
    from mrsiprep.parcellation.atlas_registry import available_bundled_atlases

    label = label if label is not None else _dest_label(action)
    bundled = available_bundled_atlases()
    synthetic = ["custom", "schaefer100", "schaefer400", "schaefer1000", "mist197", "cubic10mm"]
    options = bundled + synthetic
    default = [a for a in (default_override or "").split(",") if a] or [action.default if action.default in options else options[0]]
    options += [a for a in default if a not in options]
    selected = st.multiselect(
        label, options, default=default, key=f"{key_prefix}{action.dest}", accept_new_options=True,
        help=(action.help or "").strip() + " Pick several to build each parcellation in one run; type a name "
        "(e.g. 'schaefer200', 'cubic15mm') to use one not listed.",
    )
    return ",".join(selected) or None


def _widget_for(
    action: argparse.Action,
    key_prefix: str = "field_",
    label_override: str | None = None,
    help_override: str | None = None,
):
    """`key_prefix` isolates this widget's session-state key from another
    caller rendering the same flag elsewhere -- the Custom Pipeline tab
    passes "custom_field_" so its per-step widgets never collide with the
    Standardized tab's widgets for the same flag.

    `label_override`/`help_override` let a caller (the wizard) substitute a
    human-readable label/help string while keeping every other dispatch rule
    (choices, defaults, widget kind) identical -- both default to today's
    `_dest_label(action)`/`action.help` when omitted, so every pre-existing
    call site (which never passes them) behaves exactly as before.

    When `key_prefix` is the wizard's own WIZARD_KEY_PREFIX, this also
    participates in the shadow-state mechanism (see WIZARD_SHADOW_PREFIX's
    module-level comment): Streamlit deletes a widget-backed session_state
    entry the moment that widget isn't instantiated on a rerun, which would
    otherwise reset every field to its CLI default each time the wizard
    revisits a step after leaving it. Seeding `value=`/`index=`/`default=`
    from the shadow key (falling back to `action.default` only the first
    time a field is ever seen) and writing the widget's result back to the
    shadow key after makes a field's value durable across step changes --
    exactly like a plain (non-widget) session_state entry would be."""
    label = label_override if label_override is not None else _dest_label(action)
    help_text = help_override if help_override is not None else (action.help or "").strip()
    key = f"{key_prefix}{action.dest}"
    is_wizard = key_prefix == WIZARD_KEY_PREFIX
    shadow_default = _wizard_shadow_get(action.dest) if is_wizard else None

    def _finish(result):
        if is_wizard:
            _wizard_shadow_set(action.dest, result)
        return result

    if _is_flag(action):
        value = shadow_default if (is_wizard and shadow_default is not None) else bool(action.default)
        return _finish(st.checkbox(label, value=value, help=help_text, key=key))

    if action.choices:
        choices = list(action.choices)
        flag_name = _dest_label(action)
        if flag_name == "--registration-backend":
            # The parser also accepts 'flirt-fnirt'/'flirt_fnirt'/'flirt/fnirt' as
            # deprecated spellings of 'fsl' (FNIRT is FSL's own deformable stage,
            # not a separate backend) -- the form only ever needs to offer 'fsl'.
            choices = ["ants", "fsl"]
        if flag_name == "--normalization":
            # 'simple' and 'ants-syn' are behaviorally identical (both just
            # recompute using --registration-backend); 'ants-syn' only exists
            # for backward compatibility with older configs -- don't offer it
            # as if it were a meaningfully different third choice.
            choices = ["simple", "existing"]
        if action.nargs in ("+", "*"):
            default = action.default if isinstance(action.default, list) else []
            if is_wizard and shadow_default is not None:
                default = [v for v in shadow_default if v in choices]
            return _finish(st.multiselect(label, choices, default=default, help=help_text, key=key))
        options = ["(unset)"] + choices if not action.required else choices
        default = action.default if action.default in options else options[0]
        if is_wizard and shadow_default in options:
            default = shadow_default
        index = options.index(default)
        selected = st.selectbox(label, options, index=index, help=help_text, key=key)
        return _finish(None if selected == "(unset)" else selected)

    if action.type is int:
        default = action.default if isinstance(action.default, int) else 0
        if is_wizard and isinstance(shadow_default, int):
            default = shadow_default
        return _finish(st.number_input(label, value=default, step=1, help=help_text, key=key, format="%d"))

    if action.type is float:
        default = action.default if isinstance(action.default, float) else 0.0
        if is_wizard and isinstance(shadow_default, (int, float)):
            default = shadow_default
        return _finish(st.number_input(label, value=default, help=help_text, key=key))

    if action.nargs in ("+", "*"):
        if is_wizard and isinstance(shadow_default, list):
            default = ",".join(shadow_default)
        else:
            default = ",".join(action.default) if isinstance(action.default, list) else ""
        raw = st.text_input(label, value=default, help=f"{help_text} (comma-separated)", key=key)
        return _finish([v.strip() for v in raw.split(",") if v.strip()] or None)

    cli_default = "" if action.default in (None, argparse.SUPPRESS) else str(action.default)
    default = shadow_default if (is_wizard and isinstance(shadow_default, str)) else cli_default
    raw = st.text_input(label, value=default, help=help_text, key=key)
    return _finish(raw or None)


# Flags that take a single comma-separated token (type=_parse_comma_list in
# the parser), not argparse nargs="+" -- a space-separated argv list would be
# parsed by argparse as one flag value plus stray positionals. Values for
# these flags are still stored as Python lists in `values` (Review and the
# status checks read them that way), so _build_argv_groups must join them
# with commas into a single token itself, rather than spreading them like
# every other list-valued flag.
COMMA_JOINED_FLAGS = {"--metabolites", "--steps"}


# Registration-backend-specific flags: only shown once a backend is picked,
# and only the flags relevant to that specific backend (keyed by the dest
# this app renders its own --registration-backend selectbox under).
FSL_ONLY_FLAGS = {
    "--fsl-mrsi-to-t1-dof",
    "--fsl-mrsi-to-t1-init",
    "--fsl-t1-to-template-dof",
    "--fsl-cost",
    "--fsl-deformable",
    "--fsl-fnirt-warpres",
    "--fsl-fnirt-lambda",
}
ANTS_ONLY_FLAGS = {
    "--ants-mrsi-to-t1-transform",
    "--ants-t1-to-template-transform",
}
BACKEND_SPECIFIC_FLAGS = FSL_ONLY_FLAGS | ANTS_ONLY_FLAGS


def _build_argv_groups(positional_values: dict, optionals: list[argparse.Action], values: dict) -> list[list[str]]:
    """Raw (unquoted) token groups: one group per positional or per flag (with
    its value(s)). Shared by the displayed `mrsiprep-docker` command and by
    the native argv used to run preflight validation in-process -- the two
    only differ in how the bids_dir/output_dir positionals and executable
    name are filled in, not in which optional flags are present."""
    groups: list[list[str]] = []

    for action in optionals:
        flag = _dest_label(action)
        if flag not in values:
            continue
        value = values[flag]
        if value in (None, "", False, []):
            continue
        if value is True:
            if action.default is True:
                continue
            groups.append([flag])
        elif isinstance(value, list):
            if isinstance(action.default, list) and sorted(value) == sorted(action.default):
                continue
            if flag in COMMA_JOINED_FLAGS:
                groups.append([flag, ",".join(str(v) for v in value)])
            else:
                groups.append([flag, *(str(v) for v in value)])
        else:
            if value == action.default:
                continue
            groups.append([flag, str(value)])

    return groups


def _build_command(positional_values: dict, optionals: list[argparse.Action], values: dict) -> str:
    # mrsiprep itself only runs inside the Docker image -- mrsiprep-docker is
    # the host-side wrapper that builds and runs the equivalent `docker run`
    # for you, and is what every doc example (and pip install mrsiprep-docker)
    # expects the user to actually type.
    #
    # Built as one "group" per line (a flag plus its value(s), or the leading
    # positionals) rather than a flat token list, so the command can be
    # rendered with a trailing `\` per line -- these commands grow long with
    # every optional flag the user sets.
    groups: list[list[str]] = [
        ["mrsiprep-docker"],
        [shlex.quote(str(positional_values.get("bids_dir") or "<bids_dir>"))],
        [shlex.quote(str(positional_values.get("output_dir") or "<output_dir>"))],
        ["participant"],
    ]
    for group in _build_argv_groups(positional_values, optionals, values):
        groups.append([shlex.quote(token) for token in group])

    return " \\\n    ".join(" ".join(group) for group in groups)


def _mrsiprep_docker_version() -> str:
    """The installed `mrsiprep-docker` wrapper's version, or a hint to install
    it -- it's a separate pip package from `mrsiprep` itself (see
    docs/installation.md), so it may be missing even when this app runs."""
    try:
        from mrsiprep_docker import __version__

        return __version__
    except ImportError:
        return "not installed (pip install mrsiprep-docker)"


# Must match mrsiprep_docker.__main__'s own --image default -- this app has
# no way to read that package's argparse defaults directly (it's a separate,
# optional pip package; see _mrsiprep_docker_version's own docstring), so the
# value is duplicated here rather than imported.
DEFAULT_DOCKER_IMAGE = "mrsiup/mrsiprep:cpu"


def _docker_image_version(image: str = DEFAULT_DOCKER_IMAGE) -> str:
    """The installed `mrsiprep` package version *inside* the local Docker
    image `image` -- distinct from this Streamlit app's own `mrsiprep_version()`
    (the pip package driving this page) and from `_mrsiprep_docker_version()`
    (the host-side wrapper script). Runs a short-lived container rather than
    `docker inspect`, since the version isn't exposed as image metadata.
    Returns a short, human-readable status string rather than raising --
    Docker may not be installed/running, or the image may not be pulled yet,
    and this is cosmetic, not fatal to the rest of the page."""
    import subprocess  # nosec B404 -- all calls below use list args with no shell=True

    try:
        # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls,python.exec.rule-subprocess-call-array
        # nosec B603 B607 -- image/command are fixed list elements, never a shell string
        result = subprocess.run(
            ["docker", "run", "--rm", "--entrypoint", "python3", image, "-c",
             "from importlib.metadata import version; print(version('mrsiprep'))"],
            capture_output=True, text=True, timeout=30,
        )
    except FileNotFoundError:
        return "Docker not found"
    except subprocess.TimeoutExpired:
        return "timed out"
    if result.returncode != 0:
        return "not pulled yet"
    return result.stdout.strip() or "unknown"


def _render_version_bar() -> None:
    """The version caption row: this app's own package version, the
    mrsiprep-docker wrapper's version, and the locally pulled Docker image's
    mrsiprep version -- plus an Update button that runs
    `mrsiprep-docker --update` (pulling the latest image) and refreshes the
    displayed image version once the pull finishes."""
    image_version_key = "wizard_docker_image_version"
    update_message_key = "wizard_docker_update_message"
    if image_version_key not in st.session_state:
        st.session_state[image_version_key] = _docker_image_version()

    col_versions, col_button = st.columns([5, 1])
    with col_button:
        if st.button("Update", help="Runs `mrsiprep-docker --update` to pull the latest Docker image."):
            import subprocess  # nosec B404 -- all calls below use list args with no shell=True

            with st.spinner(f"Pulling the latest {DEFAULT_DOCKER_IMAGE}..."):
                try:
                    # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls,python.exec.rule-subprocess-call-array
                    # nosec B603 B607 -- fixed argv, no shell=True
                    result = subprocess.run(
                        ["mrsiprep-docker", "--update"], capture_output=True, text=True, timeout=1800,
                    )
                except FileNotFoundError:
                    st.session_state[update_message_key] = (
                        "error", "mrsiprep-docker: command not found. Install it with `pip install mrsiprep-docker`."
                    )
                except subprocess.TimeoutExpired:
                    st.session_state[update_message_key] = ("error", "mrsiprep-docker --update timed out after 30 minutes.")
                else:
                    if result.returncode == 0:
                        st.session_state[image_version_key] = _docker_image_version()
                        st.session_state[update_message_key] = ("success", "Docker image updated.")
                    else:
                        st.session_state[update_message_key] = (
                            "error", f"mrsiprep-docker --update failed:\n\n{result.stderr or result.stdout}"
                        )
            st.rerun()

    with col_versions:
        st.caption(
            f"Command builder (mrsiprep) version: `{mrsiprep_version()}` &nbsp;|&nbsp; "
            f"mrsiprep-docker wrapper version: `{_mrsiprep_docker_version()}` &nbsp;|&nbsp; "
            f"Docker image (`{DEFAULT_DOCKER_IMAGE}`) version: `{st.session_state[image_version_key]}`",
            unsafe_allow_html=True,
        )

    update_message = st.session_state.pop(update_message_key, None)
    if update_message is not None:
        level, text = update_message
        getattr(st, level)(text)


def _flag_action_lookup(optionals: list[argparse.Action]) -> dict[str, argparse.Action]:
    """One-time `--flag` -> argparse.Action index, built once in main() and
    shared by both tabs so neither re-scans `optionals` repeatedly."""
    return {_dest_label(a): a for a in optionals}


# ---------------------------------------------------------------------------
# Guided wizard: Analysis -> Data -> Processing -> Review
# ---------------------------------------------------------------------------
#
# One shared state prefix for every flag's own widget key, used by every
# wizard step (not per-step prefixes) -- a field's value must survive
# regardless of which step is currently being rendered, since each step
# function is only called on the rerun where it's the active step.
WIZARD_KEY_PREFIX = "wizard_field_"

# IMPORTANT: Streamlit deletes a widget-backed session_state entry from
# st.session_state the moment that widget is no longer instantiated on a
# rerun (confirmed directly against this Streamlit version with a minimal
# repro -- not something any code in this file does). Since each wizard
# step function only calls the widgets for *its own* fields, a value typed
# on Data would otherwise vanish from st.session_state the instant the user
# moves to Processing or Review, exactly the "lost on step change" bug the
# wizard must not have. The fix: every wizard widget's value is mirrored
# into a second, non-widget-backed "shadow" key under this prefix
# immediately after the widget call (_wizard_shadow_set), and every
# consumer that is not the widget's own render call (Review, the sidebar
# summary, _collect_wizard_values, and every widget's own pre-seeding of
# its displayed value) reads the shadow key instead of the live widget key,
# which may not exist on steps where that widget isn't rendered.
WIZARD_SHADOW_PREFIX = "wizard_value_"

WIZARD_STEP_TITLES = ["Analysis", "Data", "Processing", "Review"]


def _wizard_shadow_set(dest: str, value) -> None:
    st.session_state[f"{WIZARD_SHADOW_PREFIX}{dest}"] = value


def _wizard_shadow_get(dest: str, default=None):
    return st.session_state.get(f"{WIZARD_SHADOW_PREFIX}{dest}", default)


def _wizard_label_help(dest: str, fallback_label: str, fallback_help: str) -> tuple[str, str]:
    """Looks up a human label/help pair from WIZARD_FIELD_LABELS, falling
    back to the given defaults (normally `_dest_label(action)`/`action.help`)
    when `dest` isn't in that table."""
    if dest in WIZARD_FIELD_LABELS:
        return WIZARD_FIELD_LABELS[dest]
    return fallback_label, fallback_help


def _render_participant_selection(
    participant_label_action: argparse.Action,
    session_label_action: argparse.Action,
    participants_action: argparse.Action,
    bids_dir: str,
) -> None:
    """Explicit 3-way choice replacing the old ambiguous combination of
    --participant-label/--session-label/--participants: "All participants"
    (emits nothing -- the literal collect_recordings() directory-scan
    fallback, mrsiprep/workflows/participant.py's own default path when
    neither --participants nor --participant-label is given), "Select
    participants" (reveals --participant-label/--session-label text inputs),
    or "Use a participant file" (reveals the existing
    _render_participants_widget, relabeled). Writes directly into
    st.session_state under the wizard's own shared key prefix; does not
    return a value -- _collect_wizard_values reads the same keys back out,
    same convention as every other wizard field."""
    mode_key = f"{WIZARD_KEY_PREFIX}participant_mode"
    # participant_mode is read by Review/the sidebar/_collect_wizard_values
    # even on reruns where this radio isn't rendered at all -- shadow it
    # like every other field (see WIZARD_SHADOW_PREFIX's module comment),
    # since a plain `key=` alone would be deleted by Streamlit the instant
    # the user leaves the Data step.
    if mode_key not in st.session_state:
        st.session_state[mode_key] = _wizard_shadow_get("participant_mode", "All participants")
    mode = st.radio(
        "Which participants should be processed?",
        ["All participants", "Select participants", "Use a participant file"],
        key=mode_key,
        help="All participants scans the dataset folder and processes everyone found there. "
        "Select participants lets you type specific subject/session labels -- each one can optionally "
        "name its own session (e.g. '5301_ses-V6') to mix different subject/session pairs in one list. "
        "Use a participant file points at a TSV/CSV listing subject/session pairs.",
    )
    _wizard_shadow_set("participant_mode", mode)
    if mode == "Select participants":
        label, help_text = _wizard_label_help_args("participant_label", participant_label_action)
        _widget_for(
            participant_label_action, key_prefix=WIZARD_KEY_PREFIX,
            label_override=label, help_override=help_text,
        )
        st.caption(
            "Need a different session per subject? Name it right in the entry, e.g. "
            "`5301_ses-V6, 5323_ses-V4` -- then skip Sessions below for those."
        )
        with st.expander("Also apply the same session(s) to any plain subject entries above"):
            label, help_text = _wizard_label_help_args("session_label", session_label_action)
            _widget_for(
                session_label_action, key_prefix=WIZARD_KEY_PREFIX,
                label_override=label, help_override=help_text,
            )
    elif mode == "Use a participant file":
        label, _help = _wizard_label_help("participants", _dest_label(participants_action), "")
        participants_key = f"{WIZARD_KEY_PREFIX}participants"
        if participants_key not in st.session_state:
            shadow_participants = _wizard_shadow_get("participants")
            if shadow_participants:
                st.session_state[f"{participants_key}_custom"] = True
                st.session_state[participants_key] = shadow_participants
        participants_value, selected = _render_participants_widget(
            participants_action, bids_dir, key_prefix=WIZARD_KEY_PREFIX, label=label,
            default_selected=_wizard_shadow_get("participants_selected") or [],
        )
        _wizard_shadow_set("participants", participants_value)
        _wizard_shadow_set("participants_selected", selected)
    else:
        st.caption("Every subject/session found under the dataset folder will be processed.")


def _participants_summary() -> str:
    mode = _wizard_shadow_get("participant_mode") or "All participants"
    n_selected = len(_wizard_shadow_get("participants_selected") or [])
    if mode == "Use a participant file" and n_selected:
        return f"{mode} ({n_selected} recording{'s' if n_selected != 1 else ''} selected)"
    return mode


def _wizard_label_help_args(dest: str, action: argparse.Action) -> tuple[str, str]:
    """Convenience: resolves (label_override, help_override) positional-ish
    values for a `_widget_for(..., label_override=..., help_override=...)`
    call from WIZARD_FIELD_LABELS, falling back to the action's own label/
    help text (never None) so the two kwargs are always real strings."""
    label, help_text = _wizard_label_help(dest, _dest_label(action), (action.help or "").strip())
    return label, help_text


_MET_TOKEN_RE = re.compile(r"_met-([^_.]+)")


def _scan_metabolites_from_filenames(mrsi_input_dir: str | Path) -> list[str]:
    """Scan `<mrsi_input_dir>/derivatives/mrsi-*/**/*.nii*` filenames for
    every `met-<NAME>` BIDS entity (see BIDSLayout._mrsi_filename's own
    "met-{met}" token in mrsiprep/io/bids.py) and return the distinct names
    found, sorted. Used by the "Scan for metabolites" button so a user
    pointed at real data doesn't have to already know which metabolite
    spellings their own files use."""
    root = Path(mrsi_input_dir)
    if not root.is_dir():
        return []
    found: set[str] = set()
    for pattern in ("derivatives/mrsi-*/**/*.nii.gz", "derivatives/mrsi-*/**/*.nii"):
        for path in root.glob(pattern):
            match = _MET_TOKEN_RE.search(path.name)
            if match:
                found.add(match.group(1))
    return sorted(found)


def _render_metabolites_widget(
    metabolites_action: argparse.Action, nucleus: str = DEFAULT_NUCLEUS, mrsi_input_dir: str | None = None
) -> list[str]:
    """Multiselect "chip" widget (Streamlit's native multi-select) populated
    from the real nucleus-aware alias table (mrsiprep.config.nuclei.
    metabolite_aliases), replacing the old bare comma-separated text input.
    Streamlit 1.67's st.multiselect supports `accept_new_options=True`,
    letting the user type a metabolite name not in the curated list (e.g. a
    custom/unlisted metabolite) directly into the same widget -- no separate
    text-input fallback needed.

    `nucleus` selects which curated alias table to offer as options; callers
    pass whatever --nucleus value is currently chosen (falling back to
    DEFAULT_NUCLEUS, "1H", when none is set yet -- matching the CLI's own
    documented fallback order)."""
    try:
        aliases = metabolite_aliases(nucleus)
    except NucleusError:
        aliases = metabolite_aliases(DEFAULT_NUCLEUS)
    options = set(aliases)
    key = f"{WIZARD_KEY_PREFIX}metabolites"
    label, help_text = _wizard_label_help(
        "metabolites", _dest_label(metabolites_action), (metabolites_action.help or "").strip()
    )

    scanned = _wizard_shadow_get("metabolites_scanned", [])
    col_label, col_button = st.columns([3, 1])
    with col_button:
        st.write("")  # vertical-align the button with the label row above.
        if st.button("Scan for metabolites", key="wizard_scan_metabolites", disabled=not mrsi_input_dir):
            found = _scan_metabolites_from_filenames(mrsi_input_dir) if mrsi_input_dir else []
            scanned = found
            _wizard_shadow_set("metabolites_scanned", scanned)
            if found:
                merged = sorted(set(st.session_state.get(key, [])) | set(found))
                st.session_state[key] = merged
                _wizard_shadow_set("metabolites", merged)
                st.toast(f"Found {len(found)} metabolite(s): {', '.join(found)}")
            else:
                st.toast("No met-<name> filenames found under that MRSI input directory.", icon="⚠️")
    options |= set(scanned)
    options = sorted(options)
    # Streamlit deletes this widget's session_state entry once this step
    # stops being rendered (see WIZARD_SHADOW_PREFIX's module comment) --
    # reseed from the shadow copy (which custom entries typed via
    # accept_new_options may not be in `options`, so no further filtering)
    # whenever the live key doesn't exist yet this run, rather than
    # resetting to empty.
    if key not in st.session_state:
        st.session_state[key] = _wizard_shadow_get("metabolites", [])
    with col_label:
        selected = st.multiselect(
            f"{label} (--metabolites)",
            options,
            help=f"{help_text} Type a name and press Enter to add one not in this list, or use "
            "\"Scan for metabolites\" to discover them from the met-<name> BIDS entity in your "
            "raw MRSI filenames.",
            key=key,
            accept_new_options=True,
            placeholder="Choose one or more metabolites...",
        )
    _wizard_shadow_set("metabolites", list(selected))
    return list(selected)


def _render_ref_met_widget(ref_met_action: argparse.Action, metabolites: list[str]) -> str | None:
    """Dropdown for --ref-met populated from exactly the metabolites chosen
    in the Data step, instead of an unpopulated free-text box (today's form
    offers a plain text_input with no hint of which spellings are valid).
    Shows a warning caption instead of an empty dropdown when no metabolites
    have been chosen yet -- there is nothing valid to offer, and a dropdown
    with zero real options would look broken rather than merely premature."""
    label, help_text = _wizard_label_help(
        "ref_met", _dest_label(ref_met_action), (ref_met_action.help or "").strip()
    )
    key = f"{WIZARD_KEY_PREFIX}ref_met"
    if not metabolites:
        st.warning(
            f"Choose at least one metabolite in the Data step before picking a {label.lower()} "
            f"(--ref-met)."
        )
        _wizard_shadow_set("ref_met", None)
        return None
    # Reseed from the shadow copy when this widget's own key was deleted by
    # Streamlit on a rerun that didn't render it (see WIZARD_SHADOW_PREFIX's
    # module comment) -- without this, returning to Processing after
    # visiting another step would silently reset --ref-met to whichever
    # metabolite happens to be first alphabetically.
    if key not in st.session_state:
        shadow_ref_met = _wizard_shadow_get("ref_met")
        if shadow_ref_met in metabolites:
            st.session_state[key] = shadow_ref_met
    current = st.session_state.get(key)
    index = metabolites.index(current) if current in metabolites else 0
    selected = st.selectbox(f"{label} (--ref-met)", metabolites, index=index, help=help_text, key=key)
    _wizard_shadow_set("ref_met", selected)
    return selected


# --- "Standard location / Specify a path" radio, replacing the old "Custom
# path" checkbox for --mrsi-input-dir/--mrsinmrs-file (plan §3, Step 2) ----
#
# Session-state keys used, for a given `field` ("mrsi_input_dir" or
# "mrsinmrs_file"):
#   wizard_field_{field}_mode  -- "Standard location" / "Specify a path"
#   wizard_field_{field}       -- the text_input's own value (only editable
#                                  in "Specify a path" mode; force-synced to
#                                  `default_value` every rerun while in
#                                  "Standard location" mode, same idiom as
#                                  the pre-wizard required-args section).


def _render_path_mode_field(field: str, cli_flag: str, default_value: str, help_text: str) -> tuple[str, bool]:
    """Returns (effective_path, is_custom) -- `is_custom` tells the caller
    whether to actually emit `cli_flag` (the "Standard location" mode emits
    nothing, relying on mrsiprep's own default-path convention, exactly like
    today's unchecked "Custom path" checkbox)."""
    mode_key = f"{WIZARD_KEY_PREFIX}{field}_mode"
    # Both this radio's own key and the text_input's key below are read
    # elsewhere (Review/the sidebar/_collect_wizard_values) on reruns where
    # this function isn't called at all -- Streamlit deletes a widget's
    # session_state entry when its widget isn't instantiated (see
    # WIZARD_SHADOW_PREFIX's module comment), so both are shadow-backed.
    if mode_key not in st.session_state:
        st.session_state[mode_key] = _wizard_shadow_get(f"{field}_mode", "Standard location")
    mode = st.radio(
        f"{cli_flag} location", ["Standard location", "Specify a path"], key=mode_key, horizontal=True,
        help=help_text,
    )
    _wizard_shadow_set(f"{field}_mode", mode)
    is_custom = mode == "Specify a path"
    text_key = f"{WIZARD_KEY_PREFIX}{field}"
    if not is_custom:
        # Disabled (auto-filled) mode: force-sync to the computed default
        # every rerun, mirroring the pre-wizard form's identical mrsi_input_dir/
        # --mrsinmrs-file handling -- once "Specify a path" is
        # chosen, the widget's own session-state takes over and must NOT be
        # overwritten here, or a typed path would be reverted on every rerun.
        st.session_state[text_key] = default_value
    elif text_key not in st.session_state:
        st.session_state[text_key] = _wizard_shadow_get(field, default_value)
    path_value = st.text_input(
        cli_flag, key=text_key, disabled=not is_custom,
        help="Leave on 'Standard location' to use mrsiprep's own default path convention.",
    )
    if is_custom:
        _wizard_shadow_set(field, path_value)
    effective = path_value if (is_custom and path_value) else default_value
    return effective, is_custom


def _compute_field_statuses(values: dict, positional_values: dict) -> dict[str, tuple[str, str]]:
    """Tier 1 validation (plan §4): instant, cheap, recomputed every rerun --
    no file contents are read, only Path.exists()/simple truthiness checks
    (matching what _render_check already did unconditionally, pre-wizard).
    Returns {dest: (level, message)}, level one of "ok"/"warn"/"block".

    Blocking checks (gate the Review step's "Ready to copy" state and the
    per-step Next button): bids_dir/output_dir empty, --metabolites empty,
    --ref-met empty once metabolites is non-empty, chimera mode without
    --fs-license, atlas mode missing --custom-atlas/--custom-atlas-lut.
    Paths missing on this machine only warn: the command is often built on
    one machine and run on another that has the data. A dest with no entry
    at all is implicitly "ok" (nothing to say about it)."""
    statuses: dict[str, tuple[str, str]] = {}

    bids_dir = positional_values.get("bids_dir") or ""
    if not bids_dir:
        statuses["bids_dir"] = ("block", "Required: choose your BIDS dataset folder.")
    elif not Path(bids_dir).exists():
        statuses["bids_dir"] = ("warn", _not_on_this_machine("Dataset folder", bids_dir))
    else:
        statuses["bids_dir"] = ("ok", "Found.")

    output_dir = positional_values.get("output_dir") or ""
    if not output_dir:
        statuses["output_dir"] = ("block", "Required: choose where derivatives should be written.")
    else:
        statuses["output_dir"] = ("ok", f"Will create `{output_dir.rstrip('/')}/mrsiprep`.")

    metabolites = values.get("--metabolites") or []
    if not metabolites:
        statuses["metabolites"] = ("block", "Required: choose at least one metabolite.")
    else:
        statuses["metabolites"] = ("ok", f"{len(metabolites)} metabolite(s) selected.")

    ref_met = values.get("--ref-met")
    if metabolites and not ref_met:
        statuses["ref_met"] = ("block", "Required once metabolites are chosen: pick a reference metabolite.")
    elif ref_met:
        statuses["ref_met"] = ("ok", f"Using {ref_met}.")

    parcellation_mode = values.get("--parcellation-mode")
    if parcellation_mode == "chimera" and not values.get("--fs-license"):
        statuses["fs_license"] = ("block", "Required for the 'chimera' parcellation method: a FreeSurfer license.txt.")
    elif parcellation_mode == "atlas" and "custom" in str(values.get("--atlas") or "").split(",") and (
        not values.get("--custom-atlas") or not values.get("--custom-atlas-lut")
    ):
        statuses["custom_atlas"] = ("block", "Required for a custom atlas: both --custom-atlas and --custom-atlas-lut.")

    mrsinmrs_file = values.get("--mrsinmrs-file")
    if mrsinmrs_file and not Path(mrsinmrs_file).exists():
        statuses["mrsinmrs_file"] = ("warn", _not_on_this_machine("mrsinmrs.json", mrsinmrs_file))

    mrsi_input_dir = values.get("--mrsi-input-dir")
    if mrsi_input_dir and not Path(mrsi_input_dir).exists():
        statuses["mrsi_input_dir"] = ("warn", _not_on_this_machine("Raw MRSI folder", mrsi_input_dir))

    return statuses


def _not_on_this_machine(what: str, path: str) -> str:
    return (
        f"{what} not found on this machine: {path}. That's fine if you'll run the command on the "
        "machine that has the data; the preflight check needs it here."
    )


def _wizard_blocking_messages(statuses: dict[str, tuple[str, str]]) -> list[str]:
    return [message for level, message in statuses.values() if level == "block"]


def _collect_wizard_values(
    optionals: list[argparse.Action], positionals: list[argparse.Action]
) -> tuple[dict, dict]:
    """Reads every wizard field back out of its WIZARD_SHADOW_PREFIX shadow
    copy in st.session_state (written by the four step-render functions
    below and by _widget_for itself -- see WIZARD_SHADOW_PREFIX's module
    comment for why the *shadow* key, not the live widget key, is the only
    one guaranteed to still exist once a step is no longer being rendered)
    into the same `(positional_values, values)` shape _build_command/
    _compute_preflight already expect -- Review uses this instead of
    re-rendering live widgets, per plan §2."""
    bids_dir = _wizard_shadow_get("bids_dir", "") or ""
    output_dir = _wizard_shadow_get("output_dir", "") or ""
    analysis_level_action = next(a for a in positionals if a.dest == "analysis_level")
    assert len(analysis_level_action.choices) == 1, (
        f"analysis_level now has more than one choice ({list(analysis_level_action.choices)}) -- "
        "the wizard's Data step silently assumed exactly one and never rendered a widget for it; "
        "give the user a real choice there instead."
    )
    positional_values = {
        "bids_dir": bids_dir,
        "output_dir": output_dir,
        "analysis_level": analysis_level_action.choices[0],
    }

    values: dict[str, object] = {}

    participant_mode = _wizard_shadow_get("participant_mode")
    if participant_mode == "Select participants":
        participant_label = _wizard_shadow_get("participant_label") or []
        session_label = _wizard_shadow_get("session_label") or []
        if participant_label:
            values["--participant-label"] = participant_label
        if session_label:
            values["--session-label"] = session_label
    elif participant_mode == "Use a participant file":
        selected = _wizard_shadow_get("participants_selected") or []
        participants = _wizard_shadow_get("participants")
        if selected:
            values["--participant-label"] = list(selected)
        elif participants:
            values["--participants"] = participants

    t1_pattern = _wizard_shadow_get("t1_pattern")
    if t1_pattern:
        values["--t1"] = t1_pattern

    mrsi_input_dir_mode = _wizard_shadow_get("mrsi_input_dir_mode")
    if mrsi_input_dir_mode == "Specify a path":
        mrsi_input_dir = _wizard_shadow_get("mrsi_input_dir")
        if mrsi_input_dir:
            values["--mrsi-input-dir"] = mrsi_input_dir

    mrsinmrs_file_mode = _wizard_shadow_get("mrsinmrs_file_mode")
    if mrsinmrs_file_mode == "Specify a path":
        mrsinmrs_file = _wizard_shadow_get("mrsinmrs_file")
        if mrsinmrs_file:
            values["--mrsinmrs-file"] = mrsinmrs_file

    metabolites = _wizard_shadow_get("metabolites") or []
    if metabolites:
        values["--metabolites"] = list(metabolites)

    ref_met = _wizard_shadow_get("ref_met")
    if ref_met:
        values["--ref-met"] = ref_met

    # Every other optional flag: _widget_for mirrors its result into
    # wizard_value_{action.dest} (the shadow key) whenever it's called with
    # key_prefix=WIZARD_KEY_PREFIX, regardless of which step rendered it --
    # a flag not special-cased above (participants/metabolites/ref-met/t1/
    # mrsi-input-dir/mrsinmrs-file, all handled above because they have
    # bespoke wizard widgets rather than a plain _widget_for call) is read
    # back the same generic way here.
    _already_handled = {
        "participant_label", "session_label", "participants", "t1_pattern",
        "mrsi_input_dir", "mrsinmrs_file", "metabolites", "ref_met",
    }
    _unset = object()
    for action in optionals:
        if action.dest in _already_handled:
            continue
        flag = _dest_label(action)
        value = _wizard_shadow_get(action.dest, _unset)
        if value is _unset:
            continue
        if isinstance(value, str):
            value = value or None
        if value is False and action.default is True:
            # False is a meaningful, non-default value for a store_true flag
            # whose default is True (e.g. --fsl-deformable's "on by default"
            # checkbox being unchecked) -- always keep it, even though it
            # would otherwise look like one of the "empty" sentinels below.
            values[flag] = value
            continue
        if value in (None, "", [], False):
            continue
        values[flag] = value

    return positional_values, values


def _render_wizard_analysis_step() -> None:
    """Step 1: two outcome cards, replacing the old Standardized/Custom
    top-level tab choice as the first thing a user sees. "normalize" runs the
    full pipeline (no --steps); parcellation method and connectivity are
    chosen in Processing's "Parcellation and connectivity" section, since a
    separate card for them ran the very same pipeline and only confused the
    choice. "create_inputs" is a different kind of tool entirely
    (mrsiprep-import, a separate host-side command with no
    --metabolites/--ref-met/pipeline config at all) and routes to its own
    self-contained mini-flow (_render_wizard_create_inputs_outcome) instead
    of the shared Data/Processing/Review steps."""
    st.header("What would you like to do?")

    outcome_key = "wizard_outcome"
    st.session_state.setdefault(outcome_key, None)

    with st.container(border=True):
        if WIZARD_NORMALIZE_THUMBNAIL.exists():
            _render_wizard_thumbnail(WIZARD_NORMALIZE_THUMBNAIL)
        st.subheader("Normalize metabolite maps")
        st.write(
            "Prepare and coregister metabolite maps into standard space, with the full quality "
            "control report. Choose the parcellation (SynthSeg, atlases or Chimera) and metabolic "
            "connectivity under Processing."
        )
        if st.button("Choose this", key="wizard_outcome_normalize", type=(
            "primary" if st.session_state[outcome_key] == "normalize" else "secondary"
        )):
            st.session_state[outcome_key] = "normalize"
            st.session_state["wizard_step"] = 1
            st.rerun()
    with st.container(border=True):
        if WIZARD_CREATE_INPUTS_THUMBNAIL.exists():
            _render_wizard_thumbnail(WIZARD_CREATE_INPUTS_THUMBNAIL)
        st.subheader("Create MRSIprep inputs")
        st.write("Scan, name, and migrate a batch of raw T1w/MRSI data into the BIDS layout MRSIPrep expects.")
        if st.button("Choose this", key="wizard_outcome_create_inputs", type=(
            "primary" if st.session_state[outcome_key] == "create_inputs" else "secondary"
        )):
            st.session_state[outcome_key] = "create_inputs"
            st.session_state["wizard_step"] = 1
            st.session_state["wizard_import_step"] = 0
            st.rerun()

    if st.session_state[outcome_key]:
        outcome_titles = {
            "normalize": "Normalize metabolite maps",
            "create_inputs": "Create MRSIprep inputs",
        }
        st.success(
            f"Selected: **{outcome_titles[st.session_state[outcome_key]]}**. "
            "Click Next below, or choose another card to switch."
        )

    st.divider()
    st.caption(
        "Already know exactly which steps you want? "
        "Use the checkbox below to build a fully custom pipeline instead of the guided wizard."
    )
    # This checkbox's own widget is only ever rendered here, on the
    # Analysis step -- once checked, _render_wizard_page renders the Custom
    # Pipeline tab instead of any wizard step, so this widget (and
    # therefore its session_state entry, per WIZARD_SHADOW_PREFIX's module
    # comment) stops existing on the very next rerun. "wizard_advanced_steps"
    # itself (read by _render_wizard_page, not this widget's own key) is
    # therefore a plain state flag, never a widget key -- set directly by
    # this checkbox's on_change, not via `key=`.
    advanced_checked = st.checkbox(
        "Build a fully custom pipeline (advanced)",
        value=st.session_state.get("wizard_advanced_steps", False),
        key="wizard_advanced_steps_checkbox",
        help="Switches to the existing Custom Pipeline tool, where you compose your own ordered "
        "subset of pipeline steps directly (backs the --steps flag). This is the only place this "
        "tool ever emits --steps.",
    )
    if advanced_checked != st.session_state.get("wizard_advanced_steps", False):
        # _render_wizard_page's own advanced-mode check runs *before* this
        # checkbox is ever instantiated (reaching this checkbox at all means
        # we're not yet in advanced mode) -- so the new value must be
        # committed and an explicit rerun fired now, or the switch to the
        # Custom Pipeline tab would only take effect on a *second*
        # interaction (the next widget change), one rerun late. Mirrors
        # this file's existing _add_custom_step/_move_custom_step idiom.
        st.session_state["wizard_advanced_steps"] = advanced_checked
        st.rerun()


def _render_wizard_data_step(optionals: list[argparse.Action], positionals: list[argparse.Action]) -> None:
    """Step 2: bids_dir/output_dir/mrsi_input_dir/--t1/--mrsinmrs-file,
    participant selection, --metabolites. Drops analysis_level from being
    rendered at all (its choices is always exactly ["participant"] today --
    _collect_wizard_values's own assertion catches a future CLI change that
    gives it more than one choice). --ref-met and --parcellation-mode live
    in Processing instead (the reference metabolite depends on which
    metabolites are picked here; parcellation mode is a processing
    decision, not a data-selection one)."""
    action_lookup = {_dest_label(a): a for a in optionals}
    bids_dir_help = POSITIONAL_HELP.get("bids_dir", "")
    output_dir_help = POSITIONAL_HELP.get("output_dir", "")
    bids_label, bids_help = _wizard_label_help("bids_dir", "bids_dir", bids_dir_help)
    output_label, output_help = _wizard_label_help("output_dir", "output_dir", output_dir_help)

    # bids_dir/output_dir/t1_pattern are read by Review/the sidebar/
    # _collect_wizard_values on reruns where this step isn't rendered at
    # all -- shadow-seed/sync each one (see WIZARD_SHADOW_PREFIX's module
    # comment), since Streamlit deletes a widget's session_state entry
    # once its widget stops being instantiated.
    bids_dir_key = f"{WIZARD_KEY_PREFIX}bids_dir"
    if bids_dir_key not in st.session_state:
        st.session_state[bids_dir_key] = _wizard_shadow_get("bids_dir", "")
    output_dir_key = f"{WIZARD_KEY_PREFIX}output_dir"
    if output_dir_key not in st.session_state:
        st.session_state[output_dir_key] = _wizard_shadow_get("output_dir", "")

    st.header("Where is your data?")
    col1, col2 = st.columns(2)
    with col1:
        bids_dir = st.text_input(f"{bids_label} (bids_dir)", help=bids_help, key=bids_dir_key)
        _wizard_shadow_set("bids_dir", bids_dir)
        if bids_dir and not Path(bids_dir).exists():
            st.caption(":orange[Not found on this machine.] Fine if the command will run on the machine with the data.")
        elif bids_dir:
            st.caption(":green[Found.]")
    with col2:
        output_dir = st.text_input(f"{output_label} (output_dir)", help=output_help, key=output_dir_key)
        _wizard_shadow_set("output_dir", output_dir)
        if output_dir:
            st.caption(f"Will create `{output_dir.rstrip('/')}/mrsiprep`.")

    t1_action = action_lookup["--t1"]
    t1_label, t1_help = _wizard_label_help("t1_pattern", "--t1", (t1_action.help or "").strip())
    t1_key = f"{WIZARD_KEY_PREFIX}t1_pattern"
    if t1_key not in st.session_state:
        st.session_state[t1_key] = _wizard_shadow_get("t1_pattern", t1_action.default)
    t1_pattern = st.text_input(f"{t1_label} (--t1)", help=t1_help, key=t1_key)
    _wizard_shadow_set("t1_pattern", t1_pattern)

    st.subheader("Raw MRSI data location")
    mrsi_input_label, mrsi_input_help = _wizard_label_help(
        "mrsi_input_dir", "--mrsi-input-dir", (action_lookup["--mrsi-input-dir"].help or "").strip()
    )
    # Standard-location default mirrors MRSIPrepConfig._resolve_paths exactly:
    # bare bids_dir, used verbatim -- never normalized/stripped, so a custom
    # path the user types is never silently altered either (see
    # default_mrsinmrs_file below, which appends to this same value as-is).
    effective_mrsi_input_dir, mrsi_input_custom = _render_path_mode_field(
        "mrsi_input_dir", "--mrsi-input-dir", bids_dir, f"{mrsi_input_label}. {mrsi_input_help}"
    )
    if effective_mrsi_input_dir:
        mrsi_space_dirs = sorted(Path(effective_mrsi_input_dir).joinpath("derivatives").glob("mrsi-*"))
        if mrsi_input_custom:
            st.caption(f"Raw MRSI data read from: `{effective_mrsi_input_dir}` (used exactly as entered).")
        else:
            st.caption(
                f"Raw MRSI data expected under: `{effective_mrsi_input_dir.rstrip('/')}/derivatives/mrsi-<space>/` "
                "(e.g. `derivatives/mrsi-orig/`) -- same root as your BIDS dataset."
            )
        if mrsi_space_dirs:
            st.caption(":green[✓ Found:] " + ", ".join(f"`{p.name}`" for p in mrsi_space_dirs))
        else:
            st.caption(f":orange[No derivatives/mrsi-* folder found on this machine under {effective_mrsi_input_dir}.]")
    default_mrsinmrs_file = (
        f"{effective_mrsi_input_dir.rstrip('/')}/derivatives/mrsi-orig/mrsinmrs.json" if effective_mrsi_input_dir else ""
    )

    mrsinmrs_label, mrsinmrs_help = _wizard_label_help(
        "mrsinmrs_file", "--mrsinmrs-file", (action_lookup["--mrsinmrs-file"].help or "").strip()
    )
    effective_mrsinmrs_file, _mrsinmrs_custom = _render_path_mode_field(
        "mrsinmrs_file", "--mrsinmrs-file", default_mrsinmrs_file, f"{mrsinmrs_label}. {mrsinmrs_help}"
    )
    if effective_mrsinmrs_file:
        st.caption(f"Acquisition metadata: `{effective_mrsinmrs_file}`")
        if Path(effective_mrsinmrs_file).is_file():
            st.caption(":green[✓ Found.]")
        else:
            st.caption(":orange[Not found on this machine.]")

    st.subheader("Which participants?")
    _render_participant_selection(
        action_lookup["--participant-label"], action_lookup["--session-label"],
        action_lookup["--participants"], bids_dir,
    )

    st.subheader("Metabolites")
    nucleus = _wizard_shadow_get("nucleus") or DEFAULT_NUCLEUS
    metabolites = _render_metabolites_widget(
        action_lookup["--metabolites"], nucleus=nucleus, mrsi_input_dir=effective_mrsi_input_dir
    )
    if not metabolites:
        st.warning("Choose at least one metabolite to continue.")


def _render_wizard_flag_group(
    flags: list[str], action_lookup: dict[str, argparse.Action], rendered_flags: set[str]
) -> None:
    """Renders exactly `flags`' widgets under WIZARD_KEY_PREFIX, reusing the
    same per-flag conditional-visibility rules _render_custom_step_widgets
    already applies (backend-specific flags shown only once a backend is
    picked, chimera-scheme-picker-when-chimera, atlas-only-when-atlas-mode)
    -- copied rather than reimplemented, per the plan. `rendered_flags` is
    shared across every call in one Processing-step render (flags owned by
    more than one CUSTOM_STEP_FLAGS step, e.g. --ref-met/--tissue-backend,
    must still get exactly one widget)."""
    backend_choice = None
    for flag in flags:
        if flag in rendered_flags:
            continue
        action = action_lookup.get(flag)
        if action is None:
            continue

        # Re-read on every iteration (rather than once before the loop):
        # when --parcellation-mode is itself one of `flags` (it always is,
        # for the "Parcellation and connectivity" expander, which lists
        # --parcellation-mode first in CUSTOM_STEP_FLAGS["mrsi_parcellation"]),
        # the very first time the user switches it to "chimera"/"atlas" this
        # loop must see the *new* value for the chimera-scheme/atlas flags
        # later in the same pass, not a value captured before that widget
        # ran this call.
        parcellation_mode_value = _wizard_shadow_get("parcellation_mode")

        if flag == "--ref-met":
            # Already rendered once at the top of the Processing step (its
            # own dropdown, populated from Data's chosen metabolites) --
            # never re-rendered generically here.
            rendered_flags.add(flag)
            continue
        if flag == "--registration-backend":
            backend_choice = _widget_for(action, key_prefix=WIZARD_KEY_PREFIX)
            rendered_flags.add(flag)
            continue
        if flag in BACKEND_SPECIFIC_FLAGS:
            continue  # rendered below, once backend_choice is known
        if flag in ("--chimera-scheme", "--chimera-scale", "--chimera-grow"):
            continue  # rendered together below, once --parcellation-mode is known
        if flag == "--fs-subjects-dir" and parcellation_mode_value != "chimera":
            continue
        if flag in ("--atlas", "--custom-atlas", "--custom-atlas-lut") and parcellation_mode_value != "atlas":
            continue
        if flag == "--atlas":
            # _render_atlas_widget doesn't go through _widget_for, so it
            # never shadow-syncs on its own (see WIZARD_SHADOW_PREFIX's
            # module comment) -- do it explicitly here, or --atlas would
            # silently never reach Review/_collect_wizard_values.
            #
            # Seed via default_override (an index=/default seed), never by
            # writing st.session_state[f"{WIZARD_KEY_PREFIX}atlas"] directly:
            # Streamlit forbids setting a widget's session_state key on the
            # same run it's also instantiated with an index= default, and
            # raised exactly that warning here.
            atlas_value = _render_atlas_widget(
                action, key_prefix=WIZARD_KEY_PREFIX, default_override=_wizard_shadow_get("atlas")
            )
            _wizard_shadow_set("atlas", atlas_value)
            rendered_flags.add(flag)
            continue

        _widget_for(action, key_prefix=WIZARD_KEY_PREFIX)
        rendered_flags.add(flag)

    if backend_choice is not None:
        wanted = ANTS_ONLY_FLAGS if backend_choice == "ants" else FSL_ONLY_FLAGS
        for flag in flags:
            if flag in wanted and flag not in rendered_flags:
                st.caption(f"Shown because registration backend is set to {backend_choice}.")
                _widget_for(action_lookup[flag], key_prefix=WIZARD_KEY_PREFIX)
                rendered_flags.add(flag)

    if (
        "--chimera-scheme" in flags
        and _wizard_shadow_get("parcellation_mode") == "chimera"
        and "--chimera-scheme" not in rendered_flags
    ):
        st.caption("Shown because the parcellation method is set to 'chimera'.")
        st.markdown("**Chimera scheme** -- one atlas per supra-region, guided:")
        # _render_chimera_scheme_picker doesn't go through _widget_for
        # either -- shadow-sync its three return values explicitly (see
        # the --atlas handling above and WIZARD_SHADOW_PREFIX's module
        # comment), or they'd silently never reach Review.
        code, scale, grow = _render_chimera_scheme_picker(
            action_lookup["--chimera-scheme"], action_lookup["--chimera-scale"], action_lookup["--chimera-grow"],
            key_prefix=WIZARD_KEY_PREFIX,
        )
        _wizard_shadow_set("chimera_scheme", code)
        _wizard_shadow_set("chimera_scale", scale)
        _wizard_shadow_set("chimera_grow", grow)
        rendered_flags.update({"--chimera-scheme", "--chimera-scale", "--chimera-grow"})


def _render_wizard_processing_step(optionals: list[argparse.Action]) -> None:
    """Step 3: a one-line plain-language summary, --ref-met (populated from
    Data's chosen metabolites), then four collapsed-by-default expanders
    grouping CUSTOM_STEP_FLAGS per plan §3 (parcellation is never hidden:
    it always runs)."""
    action_lookup = {_dest_label(a): a for a in optionals}

    st.header("Processing options")
    st.caption(
        "MRSIPrep always runs the full pipeline: load and quality-mask the MRSI data, correct and "
        "register it to your T1w anatomical and standard space, segment tissue for partial-volume "
        "correction, parcellate the brain into regions, and build the final QC report. The options "
        "below fine-tune how each stage runs; sensible defaults are already filled in."
    )

    metabolites = list(_wizard_shadow_get("metabolites") or [])
    ref_met_action = action_lookup["--ref-met"]
    _render_ref_met_widget(ref_met_action, metabolites)

    rendered_flags: set[str] = {"--metabolites"}

    with st.expander("Registration", expanded=False):
        flags = []
        for step in PROCESSING_EXPANDER_STEP_GROUPS["Registration"]:
            flags.extend(CUSTOM_STEP_FLAGS[step])
        _render_wizard_flag_group(flags, action_lookup, rendered_flags)

    with st.expander("Tissue and relaxation corrections", expanded=False):
        flags = []
        for step in PROCESSING_EXPANDER_STEP_GROUPS["Tissue and relaxation corrections"]:
            flags.extend(CUSTOM_STEP_FLAGS[step])
        _render_wizard_flag_group(flags, action_lookup, rendered_flags)

    with st.expander("Parcellation and connectivity", expanded=False):
        st.caption("Parcellation always runs (lightweight SynthSeg by default); these options are optional.")
        flags = []
        for step in PROCESSING_EXPANDER_STEP_GROUPS["Parcellation and connectivity"]:
            flags.extend(CUSTOM_STEP_FLAGS[step])
        _render_wizard_flag_group(flags, action_lookup, rendered_flags)

    with st.expander("Runtime and existing outputs", expanded=False):
        st.caption(
            "Already ran this recording before? Check **Only regenerate reports** below to skip "
            "straight to rewriting QC tables/figures/HTML from the existing derivatives, instead of "
            "reprocessing from scratch."
        )
        _render_wizard_flag_group(list(RUNTIME_EXPANDER_FLAGS), action_lookup, rendered_flags)


def _render_wizard_review_step(optionals: list[argparse.Action], positionals: list[argparse.Action]) -> None:
    """Step 4: plain-language summary, inline validation split into "Ready
    to copy" vs. "Incomplete configuration" (never both -- the command is
    withheld entirely, not shown with placeholder tokens, when anything
    blocks), the generated command in a copyable st.code block once valid,
    a short "where to run this" note, the existing preflight button/
    _compute_preflight/_render_preflight_result moved here (rendered
    inline, not via st.switch_page), and the existing pipeline flowchart in
    a collapsed-by-default expander."""
    positional_values, values = _collect_wizard_values(optionals, positionals)
    statuses = _compute_field_statuses(values, positional_values)
    blocking = _wizard_blocking_messages(statuses)

    st.header("Review and copy")

    metabolites = values.get("--metabolites") or []
    participant_mode = _participants_summary()
    outcome = st.session_state.get("wizard_outcome")
    outcome_label = {"normalize": "Normalize metabolite maps"}.get(outcome, "(not chosen)")

    st.markdown(
        f"- **Analysis:** {outcome_label}\n"
        f"- **Dataset folder:** `{positional_values.get('bids_dir') or '(not set)'}`\n"
        f"- **Output folder:** `{positional_values.get('output_dir') or '(not set)'}`\n"
        f"- **Participants:** {participant_mode}\n"
        f"- **Metabolites:** {len(metabolites)} selected"
        + (f" ({', '.join(metabolites)})" if metabolites else "")
    )

    if blocking:
        st.error("**Incomplete configuration** -- fix the following before copying a command:")
        for message in blocking:
            st.markdown(f"- {message}")
    else:
        st.success("**Ready to copy.**")
        command = _build_command(positional_values, optionals, values)
        with st.expander("Generated command", expanded=True):
            st.code(command, language="bash")
            st.caption(
                "Run this on the machine with Docker installed and your dataset mounted -- see "
                "`mrsiprep-docker` in docs/usage_basic.md. This tool never executes it for you."
            )

    for dest, (level, message) in statuses.items():
        if level == "warn":
            st.warning(message)

    st.divider()
    st.subheader("Preflight check")
    st.caption(
        "Checks the existence and validity of the input files (T1w, raw MRSI maps, mrsinmrs.json) "
        "for every recording matched above -- no Docker, no processing, nothing written to disk."
    )
    data_here = bool(positional_values.get("bids_dir")) and Path(positional_values["bids_dir"]).exists()
    preflight_ready = not blocking and data_here
    if blocking:
        preflight_help = "Fill in every required field above to enable this."
    elif not data_here:
        preflight_help = "The dataset folder isn't on this machine. Run the command with --validate-only where the data is instead."
    else:
        preflight_help = None
    if st.button(
        "Run preflight check", key="wizard_run_preflight_btn", disabled=not preflight_ready, help=preflight_help,
    ):
        progress_bar = st.progress(0.0, text="Checking inputs...")

        def _update_progress(done, total, recording_id):
            progress_bar.progress(
                done / total if total else 1.0, text=f"Checking inputs... ({done}/{total}) {recording_id}",
            )

        st.session_state["preflight_result"] = _compute_preflight(
            positional_values, optionals, values, progress=_update_progress
        )
        progress_bar.empty()

    if st.session_state.get("preflight_result") is not None:
        _render_preflight_result(st.session_state["preflight_result"])

    with st.expander("Pipeline diagram", expanded=False):
        _render_step_flowchart(list(CUSTOM_STEP_FLAGS), values)


MRSINMRS_EXAMPLE_JSON = """{
  "CommonMetadata": {
    "QuantificationTool": "lcmodel",
    "LinewidthUnit": "ppm",
    "CRLBUnit": "percent",
    "Nucleus": "1H",
    "SequenceName": "YOUR_SEQUENCE_NAME",
    "RepetitionTime": 0.457,
    "EchoTime": 0.03,
    "FlipAngle": 45,
    "MagneticFieldStrength": 3
  },
  "Recordings": []
}"""

DATASET_DESCRIPTION_EXAMPLE_JSON = """{
  "Name": "YOUR_DATASET_NAME",
  "BIDSVersion": "1.10.0",
  "DatasetType": "raw"
}"""


T1W_SEQUENCE_TOKENS = [
    "mprage", "memprage", "MPRAGE", "Bravo", "MP2RAGE", "UNIT1", "pTx", "t1w",
    "MP2RAGE_pTx", "1Tx", "sTx",
]

BATCH_IMPORT_STEP_TITLES = [
    "Project",
    "Anatomical scan",
    "Anatomical naming",
    "MRSI scan",
    "Acquisition metadata",
    "Matching",
    "Migrate",
]

BATCH_IMPORT_DEFAULTS: dict = {
    "bids_root": "", "project_name": "", "bids_dir": "",
    "t1_root": "", "t1_tokens": list(T1W_SEQUENCE_TOKENS), "t1_scan_results": [],
    "naming_mode": "sequential", "naming_pattern": "", "naming_start": 1,
    "detect_sub_marker": "", "detect_ses_marker": "",
    "anat_rows": [],
    "mrsi_root": "", "mrsi_metabolites": [],
    "mrsi_signal_pattern": "", "mrsi_crlb_pattern": "crlb", "mrsi_snr_pattern": "snr", "mrsi_fwhm_pattern": "fwhm",
    "mrsi_subfolders": [],
    "mrsinmrs_mode": "create", "mrsinmrs_existing_path": "",
    "mrsinmrs_quantification_tool": SUPPORTED_QUANTIFICATION_TOOLS[0] if SUPPORTED_QUANTIFICATION_TOOLS else "",
    # Matches the default tool (lcmodel), which reports FWHM in ppm.
    "mrsinmrs_linewidth_unit": "ppm",
    "mrsinmrs_crlb_unit": SUPPORTED_CRLB_UNITS[0] if SUPPORTED_CRLB_UNITS else "",
    "mrsinmrs_nucleus": DEFAULT_NUCLEUS, "mrsinmrs_sequence_name": "",
    "mrsinmrs_te": None, "mrsinmrs_tr": None, "mrsinmrs_flip_angle": None, "mrsinmrs_field_strength": None,
    "mrsinmrs_write_path": None,
    "match_order": [],
    "migrate_summary": None,
}


def _batch_import_state() -> dict:
    st.session_state.setdefault("wizard_batch_import", dict(BATCH_IMPORT_DEFAULTS))
    state = st.session_state["wizard_batch_import"]
    for key, default in BATCH_IMPORT_DEFAULTS.items():
        state.setdefault(key, default)
    return state


def _render_wizard_create_inputs_outcome() -> None:
    """The "Create MRSIprep inputs" outcome's own self-contained 7-step
    batch-import flow, routed to by _render_wizard_page's early-return
    branch. This is the one part of the whole app that writes real files
    to disk (mrsinmrs.json in step 4, the migrated BIDS tree in step 6) --
    everywhere else only ever generates a copyable command.

    State lives in one dict, st.session_state["wizard_batch_import"]
    (BATCH_IMPORT_DEFAULTS), written to directly by each step on every
    render -- not via widget `value=` -- so it survives navigating between
    steps despite Streamlit deleting a widget-backed session_state entry
    the instant that widget isn't rendered on a rerun (see
    WIZARD_SHADOW_PREFIX's module comment); this mirrors the simpler
    "write the whole dict back every render" idiom this file's old 2-step
    create-inputs mini-flow already used (now superseded) rather than the
    main wizard's own per-field shadow-state mechanism, since this flow's
    data is row-structured (lists of dicts), not flat scalar fields.

    Reuses mrsiprep.interfaces.bids_import's existing per-file helpers
    (find_t1w_candidates, infer_anat_acq, detect_sub_ses_from_marker,
    scan_mrsi_subfolders, migrate_batch) -- migrate_session_folder itself
    (the single-shared-folder, single-sub-ses CLI/mrsiprep-import-gui path)
    is untouched."""
    step_key = "wizard_import_step"
    st.session_state.setdefault(step_key, 0)
    state = _batch_import_state()
    step = st.session_state[step_key]

    st.header("Create MRSIprep inputs")
    st.caption(
        "Scan raw T1w/MRSI export folders, choose BIDS-compliant naming, author the acquisition "
        "metadata file, match the two sides, and migrate everything into the BIDS/derivatives "
        "layout MRSIPrep expects -- for a whole batch of subjects/sessions at once."
    )
    st.caption(f"Step {step + 1} of {len(BATCH_IMPORT_STEP_TITLES)}: **{BATCH_IMPORT_STEP_TITLES[step]}**")

    steps = [
        _render_batch_import_project_step,
        _render_batch_import_anat_scan_step,
        _render_batch_import_anat_naming_step,
        _render_batch_import_mrsi_scan_step,
        _render_batch_import_mrsinmrs_step,
        _render_batch_import_matching_step,
        _render_batch_import_migrate_step,
    ]
    steps[step](state)


def _render_batch_import_nav(step_key: str, step: int, last_step: int, blocking: list[str]) -> None:
    """Back/Next row shared by every batch-import step except the last
    (Migrate renders its own terminal actions instead of a Next button)."""
    st.divider()
    col_back, col_spacer, col_next = st.columns([1, 3, 1])
    with col_back:
        if step > 0 and st.button("Back", key=f"wizard_batch_back_{step}"):
            st.session_state[step_key] = step - 1
            st.rerun()
    if step < last_step:
        with col_next:
            if st.button("Next", key=f"wizard_batch_next_{step}", disabled=bool(blocking), type="primary"):
                st.session_state[step_key] = step + 1
                st.rerun()
    if blocking:
        st.caption(f":red[Still need: {', '.join(blocking)}.]")


def _render_batch_import_project_step(state: dict) -> None:
    st.subheader("1. Project")
    bids_root_key = "wizard_batch_bids_root"
    st.session_state.setdefault(bids_root_key, state.get("bids_root", ""))
    bids_root = st.text_input(
        "BIDS projects root",
        key=bids_root_key,
        help="The folder that holds your BIDS projects, e.g. /media/you/NVME_BIDS_1 -- "
        "the project itself is created as a subfolder of this path.",
    )
    state["bids_root"] = bids_root

    project_name_key = "wizard_batch_project_name"
    st.session_state.setdefault(project_name_key, state.get("project_name", ""))
    project_name = st.text_input(
        "Project name",
        key=project_name_key,
        help="Subfolder created under the projects root above, e.g. test-migrate -- "
        "reuse an existing project's name to migrate into it instead.",
    )
    state["project_name"] = project_name

    bids_dir = str(Path(bids_root) / project_name) if bids_root and project_name else ""
    state["bids_dir"] = bids_dir

    has_dataset_description = bool(bids_dir) and (Path(bids_dir) / "dataset_description.json").is_file()
    if bids_dir and has_dataset_description:
        st.success(f"Reusing existing project at `{bids_dir}` -- `dataset_description.json` already found.")
    elif bids_dir:
        if Path(bids_dir).is_dir():
            st.info(f"Existing folder `{bids_dir}` found, but no `dataset_description.json` yet.")
        else:
            st.info(f"`{bids_dir}` doesn't exist yet -- created automatically on Migrate.")
        st.caption("This step never writes `dataset_description.json` -- create it yourself, e.g.:")
        snippet = DATASET_DESCRIPTION_EXAMPLE_JSON.replace("YOUR_DATASET_NAME", project_name or "YOUR_DATASET_NAME")
        st.code(snippet, language="json")

    blocking = []
    if not bids_root:
        blocking.append("a BIDS projects root")
    if not project_name:
        blocking.append("a project name")
    _render_batch_import_nav(step_key="wizard_import_step", step=0, last_step=6, blocking=blocking)


def _render_batch_import_anat_scan_step(state: dict) -> None:
    st.subheader("2. Anatomical scan")
    t1_root_key = "wizard_batch_t1_root"
    st.session_state.setdefault(t1_root_key, state.get("t1_root", ""))
    t1_root = st.text_input(
        "T1 root folder",
        key=t1_root_key,
        help="The folder containing every subject's raw T1w files (may be nested in subfolders of "
        "any depth, with inconsistent names).",
    )
    state["t1_root"] = t1_root
    _render_check(_path_check(t1_root), "T1 root folder not found yet")

    tokens_key = "wizard_batch_t1_tokens"
    st.session_state.setdefault(tokens_key, state.get("t1_tokens", list(T1W_SEQUENCE_TOKENS)))
    custom_tokens_key = "wizard_batch_t1_custom_tokens"
    st.session_state.setdefault(custom_tokens_key, [])
    options = sorted(set(T1W_SEQUENCE_TOKENS) | set(st.session_state[custom_tokens_key]))
    tokens = st.multiselect(
        "Sequence tokens to look for (filename must contain at least one)",
        options,
        key=tokens_key,
        help="Known T1w sequence-name tokens. All are selected by default; narrow this down, or add "
        "a custom token below, if your export uses a different spelling.",
    )
    col_custom, col_add = st.columns([3, 1])
    with col_custom:
        custom_token = st.text_input("Add a custom token", key="wizard_batch_t1_custom_token_input")
    with col_add:
        st.write("")
        if st.button("Add", key="wizard_batch_t1_add_custom_token") and custom_token:
            if custom_token not in st.session_state[custom_tokens_key]:
                st.session_state[custom_tokens_key].append(custom_token)
            if custom_token not in st.session_state[tokens_key]:
                st.session_state[tokens_key].append(custom_token)
            st.rerun()
    state["t1_tokens"] = tokens

    results_key = "wizard_batch_t1_scan_results"
    if st.button("Scan", key="wizard_batch_t1_scan_btn", disabled=not Path(t1_root).is_dir() if t1_root else True):
        found = find_t1w_candidates(t1_root, tokens)
        st.session_state[results_key] = [{"path": str(p), "selected": True} for p in found]
        state["t1_scan_results"] = st.session_state[results_key]

    results = st.session_state.get(results_key, state.get("t1_scan_results", []))
    if results:
        col_all, col_none = st.columns(2)
        with col_all:
            if st.button("Select all", key="wizard_batch_t1_select_all"):
                for i, row in enumerate(results):
                    row["selected"] = True
                    st.session_state[f"wizard_batch_t1_row_{i}"] = True
                st.rerun()
        with col_none:
            if st.button("Clear all", key="wizard_batch_t1_clear_all"):
                for i, row in enumerate(results):
                    row["selected"] = False
                    st.session_state[f"wizard_batch_t1_row_{i}"] = False
                st.rerun()
        st.write(f"Found {len(results)} file(s):")
        for i, row in enumerate(results):
            checkbox_key = f"wizard_batch_t1_row_{i}"
            st.session_state.setdefault(checkbox_key, row["selected"])
            row["selected"] = st.checkbox(
                Path(row["path"]).relative_to(t1_root) if t1_root else row["path"],
                key=checkbox_key,
            )
    else:
        st.caption("No scan results yet -- enter a T1 root folder and click Scan.")
    state["t1_scan_results"] = results

    mrsinmrs_default_path = Path(state["bids_dir"]) / "derivatives" / "mrsi-orig" / "mrsinmrs.json" if state.get("bids_dir") else None
    if mrsinmrs_default_path is not None and not mrsinmrs_default_path.is_file():
        st.warning(
            f"No `mrsinmrs.json` found yet at `{mrsinmrs_default_path}` -- required before processing "
            "(BIDS standard acquisition metadata). Step 5 of this flow (Acquisition metadata) can "
            "create it for you."
        )

    selected_count = sum(1 for row in results if row.get("selected"))
    blocking = [] if selected_count else ["at least one selected T1 file"]
    _render_batch_import_nav(step_key="wizard_import_step", step=1, last_step=6, blocking=blocking)


def _render_batch_import_anat_naming_step(state: dict) -> None:
    st.subheader("3. Anatomical naming")
    selected_paths = [row["path"] for row in state.get("t1_scan_results", []) if row.get("selected")]
    if not selected_paths:
        st.warning("No T1 files were selected in the previous step. Go back and select at least one.")
        _render_batch_import_nav(step_key="wizard_import_step", step=2, last_step=6, blocking=["selected T1 files"])
        return

    rows_key = "wizard_batch_anat_rows"
    existing_by_path = {row["t1_path"]: row for row in state.get("anat_rows", [])}
    rows = [
        existing_by_path.get(
            path,
            {
                "t1_path": path, "subject": "", "session": "", "acq": infer_anat_acq(Path(path).name), "run": None,
                "subject_touched": False, "session_touched": False, "subject_auto": "", "session_auto": "",
            },
        )
        for path in selected_paths
    ]

    mode_key = "wizard_batch_naming_mode"
    st.session_state.setdefault(mode_key, state.get("naming_mode", "sequential"))
    mode = st.radio(
        "Naming mode",
        ["sequential", "detect"],
        format_func=lambda m: "Sequential pattern (e.g. CHUVUP$i)" if m == "sequential" else "Detect from filename (e.g. T105_V1)",
        key=mode_key,
    )
    state["naming_mode"] = mode

    # Auto-fill writes straight into each text_input's own session_state
    # key (below) rather than via `value=` -- `value=` only seeds a `key`'d
    # widget's first-ever render; every later rerun is governed entirely by
    # session_state[key] (see the module's WIZARD_SHADOW_PREFIX comment and
    # the create-inputs flow's own `last_source_key` guard for the same
    # gotcha elsewhere in this file). A row is "touched" the moment the
    # live widget value diverges from the last value *this function itself
    # wrote* there -- tracked per row via "subject_auto"/"session_auto" --
    # so a real user edit permanently stops future auto-fill for that row,
    # while an auto-fill-caused change never looks like a user edit.
    if mode == "sequential":
        col_pattern, col_start = st.columns([3, 1])
        with col_pattern:
            pattern_key = "wizard_batch_naming_pattern"
            st.session_state.setdefault(pattern_key, state.get("naming_pattern", ""))
            pattern = st.text_input(
                "Subject pattern (use $i as the counter placeholder)",
                key=pattern_key,
                help="e.g. 'CHUVUP$i' with a starting number of 1 produces CHUVUP0001, CHUVUP0002, ...",
            )
        with col_start:
            start_key = "wizard_batch_naming_start"
            st.session_state.setdefault(start_key, state.get("naming_start", 1))
            start = st.number_input("Starting number", min_value=0, step=1, key=start_key)
        state["naming_pattern"] = pattern
        state["naming_start"] = start
        width = max(len(str(start)), 4)
        for i, row in enumerate(rows):
            if pattern:
                row["subject"] = pattern.replace("$i", str(int(start) + i).zfill(width))
            row["session"] = row.get("session") or "V1"
    else:
        col_sub_marker, col_ses_marker = st.columns(2)
        with col_sub_marker:
            sub_marker_key = "wizard_batch_detect_sub_marker"
            st.session_state.setdefault(sub_marker_key, state.get("detect_sub_marker", ""))
            sub_marker = st.text_input("Subject marker", key=sub_marker_key, help="e.g. 'T' for a filename like T105_V1")
        with col_ses_marker:
            ses_marker_key = "wizard_batch_detect_ses_marker"
            st.session_state.setdefault(ses_marker_key, state.get("detect_ses_marker", ""))
            ses_marker = st.text_input("Session marker", key=ses_marker_key, help="e.g. 'V' for a filename like T105_V1")
        state["detect_sub_marker"] = sub_marker
        state["detect_ses_marker"] = ses_marker
        for row in rows:
            if sub_marker and ses_marker:
                detected = detect_sub_ses_from_marker(Path(row["t1_path"]).name, sub_marker, ses_marker)
                if detected:
                    row["subject"] = detected["sub"]
                    row["session"] = detected["ses"]

    st.caption("Known acquisition tokens: " + ", ".join(sorted(set(T1W_SEQUENCE_TOKENS))))
    seen_destinations: dict[tuple, int] = {}
    row_errors: list[str] = []
    for i, row in enumerate(rows):
        with st.container(border=True):
            st.caption(Path(row["t1_path"]).name)
            col_sub, col_ses, col_acq, col_run = st.columns(4)
            sub_key, ses_key = f"wizard_batch_anat_sub_{i}", f"wizard_batch_anat_ses_{i}"
            # "touched" means the live widget value differs from the value
            # *this function itself last auto-wrote* there (row["subject_auto"]),
            # not from the freshly recomputed target -- comparing against the
            # fresh target would always look "touched" the instant the target
            # itself changes (e.g. the counter pattern was just typed),
            # since the widget's on-disk value hasn't caught up yet this
            # same render (see the module's WIZARD_SHADOW_PREFIX comment on
            # why `value=` can't be used for this either).
            if not row.get("subject_touched") and sub_key in st.session_state and st.session_state[sub_key] != row.get("subject_auto", ""):
                row["subject_touched"] = True
            if not row.get("subject_touched"):
                st.session_state[sub_key] = row["subject"]
                row["subject_auto"] = row["subject"]
            if not row.get("session_touched") and ses_key in st.session_state and st.session_state[ses_key] != row.get("session_auto", ""):
                row["session_touched"] = True
            if not row.get("session_touched"):
                st.session_state[ses_key] = row["session"]
                row["session_auto"] = row["session"]
            with col_sub:
                sub_val = st.text_input("Subject", key=sub_key)
                if row.get("subject_touched") or sub_val != row.get("subject_auto", ""):
                    row["subject_touched"] = True
                row["subject"] = sub_val
            with col_ses:
                ses_val = st.text_input("Session", key=ses_key)
                if row.get("session_touched") or ses_val != row.get("session_auto", ""):
                    row["session_touched"] = True
                row["session"] = ses_val
            with col_acq:
                acq_key = f"wizard_batch_anat_acq_{i}"
                st.session_state.setdefault(acq_key, row.get("acq", ""))
                row["acq"] = st.text_input("Acquisition (acq-)", key=acq_key)
            with col_run:
                run_key = f"wizard_batch_anat_run_{i}"
                st.session_state.setdefault(run_key, row.get("run") or "")
                row["run"] = st.text_input("Run (run-), optional", key=run_key) or None

            if not row["subject"] or not row["session"]:
                row_errors.append(f"Row {i + 1}: subject and session are both required.")
            else:
                dest_key = (row["subject"], row["session"], row["acq"], row["run"])
                if dest_key in seen_destinations:
                    row_errors.append(f"Row {i + 1} collides with row {seen_destinations[dest_key] + 1} (same subject/session/acq/run).")
                else:
                    seen_destinations[dest_key] = i

    state["anat_rows"] = rows
    for error in row_errors:
        st.caption(f":red[{error}]")

    _render_batch_import_nav(step_key="wizard_import_step", step=2, last_step=6, blocking=row_errors)


def _render_batch_import_mrsi_scan_step(state: dict) -> None:
    st.subheader("4. MRSI scan")
    mrsi_root_key = "wizard_batch_mrsi_root"
    st.session_state.setdefault(mrsi_root_key, state.get("mrsi_root", ""))
    mrsi_root = st.text_input(
        "MRSI root folder",
        key=mrsi_root_key,
        help="Each sub-ses pair's MRSI files are expected in their own, differently-named "
        "subfolder one level down from this root.",
    )
    state["mrsi_root"] = mrsi_root
    _render_check(_path_check(mrsi_root), "MRSI root folder not found yet")

    nucleus_key = "wizard_batch_mrsinmrs_nucleus"
    st.session_state.setdefault(nucleus_key, state.get("mrsinmrs_nucleus", DEFAULT_NUCLEUS))
    nucleus = st.selectbox(
        "Which nucleus/resonance are you importing?",
        available_nuclei(),
        key=nucleus_key,
        help="Remembered for the acquisition metadata (mrsinmrs.json) step, and used below to "
        "suggest metabolite names for this nucleus.",
    )
    state["mrsinmrs_nucleus"] = nucleus

    met_key = "wizard_batch_mrsi_metabolites"
    met_options = scan_candidates(nucleus)
    if not met_options:
        st.caption(f"No curated metabolite suggestions for {nucleus} yet -- type names directly below.")
    st.session_state.setdefault(met_key, state.get("mrsi_metabolites", []))
    metabolites = st.multiselect(
        "Metabolites to scan for",
        sorted(set(met_options) | set(st.session_state[met_key])),
        key=met_key,
        accept_new_options=True,
        help="Type a name and press Enter to add one not in this list.",
    )
    state["mrsi_metabolites"] = metabolites

    col_signal, col_crlb, col_snr, col_fwhm = st.columns(4)
    with col_signal:
        signal_key = "wizard_batch_mrsi_signal_pattern"
        st.session_state.setdefault(signal_key, state.get("mrsi_signal_pattern", ""))
        signal_pattern = st.text_input("Signal pattern (blank = default)", key=signal_key)
    with col_crlb:
        crlb_key = "wizard_batch_mrsi_crlb_pattern"
        st.session_state.setdefault(crlb_key, state.get("mrsi_crlb_pattern", "crlb"))
        crlb_pattern = st.text_input("CRLB pattern", key=crlb_key)
    with col_snr:
        snr_key = "wizard_batch_mrsi_snr_pattern"
        st.session_state.setdefault(snr_key, state.get("mrsi_snr_pattern", "snr"))
        snr_pattern = st.text_input("SNR pattern", key=snr_key)
    with col_fwhm:
        fwhm_key = "wizard_batch_mrsi_fwhm_pattern"
        st.session_state.setdefault(fwhm_key, state.get("mrsi_fwhm_pattern", "fwhm"))
        fwhm_pattern = st.text_input("FWHM pattern", key=fwhm_key)
    state.update(
        mrsi_signal_pattern=signal_pattern, mrsi_crlb_pattern=crlb_pattern,
        mrsi_snr_pattern=snr_pattern, mrsi_fwhm_pattern=fwhm_pattern,
    )

    if st.button("Scan", key="wizard_batch_mrsi_scan_btn", disabled=not Path(mrsi_root).is_dir() if mrsi_root else True):
        state["mrsi_subfolders"] = scan_mrsi_subfolders(
            mrsi_root, metabolites, signal_pattern, crlb_pattern, snr_pattern, fwhm_pattern
        )

    subfolders = state.get("mrsi_subfolders", [])
    if subfolders:
        st.write(f"Found {len(subfolders)} subfolder(s):")
        for sf in subfolders:
            with st.container(border=True):
                st.write(f"**{sf['folder_name']}**")
                counts = sf["counts"]
                st.caption(f"signal: {counts['signal']} | crlb: {counts['crlb']} | snr: {counts['snr']} | fwhm: {counts['fwhm']}")
                if sf["unmatched"]:
                    with st.expander(f"{len(sf['unmatched'])} unmatched file(s)"):
                        for name in sf["unmatched"]:
                            st.caption(name)
    else:
        st.caption("No scan results yet -- enter an MRSI root folder and click Scan.")

    has_any_match = any(sf["files"] for sf in subfolders)
    blocking = [] if has_any_match else ["at least one subfolder with a matched MRSI file"]
    _render_batch_import_nav(step_key="wizard_import_step", step=3, last_step=6, blocking=blocking)


def _render_batch_import_mrsinmrs_step(state: dict) -> None:
    st.subheader("5. Acquisition metadata (mrsinmrs.json)")
    mode_key = "wizard_batch_mrsinmrs_mode"
    st.session_state.setdefault(mode_key, state.get("mrsinmrs_mode", "create"))
    mode = st.radio(
        "mrsinmrs.json",
        ["create", "existing"],
        format_func=lambda m: "Create a new mrsinmrs.json" if m == "create" else "Use an existing file",
        key=mode_key,
    )
    state["mrsinmrs_mode"] = mode

    blocking: list[str] = []
    if mode == "existing":
        path_key = "wizard_batch_mrsinmrs_existing_path"
        st.session_state.setdefault(path_key, state.get("mrsinmrs_existing_path", ""))
        existing_path = st.text_input("Path to existing mrsinmrs.json", key=path_key)
        state["mrsinmrs_existing_path"] = existing_path
        if existing_path:
            try:
                load_mrsinmrs(bids_dir=state.get("bids_dir", ""), metadata_file=existing_path, required=False)
                st.success("File parses cleanly.")
            except (ValueError, FileNotFoundError) as exc:
                st.error(str(exc))
                blocking.append("a valid existing mrsinmrs.json")
        else:
            blocking.append("a path to an existing mrsinmrs.json")
    else:
        col_tool, col_lw, col_crlb = st.columns(3)
        with col_tool:
            tool_key = "wizard_batch_mrsinmrs_tool"
            st.session_state.setdefault(tool_key, state.get("mrsinmrs_quantification_tool", ""))
            tool = st.selectbox("Quantification tool", list(SUPPORTED_QUANTIFICATION_TOOLS), key=tool_key)
        with col_lw:
            lw_key = "wizard_batch_mrsinmrs_linewidth_unit"
            st.session_state.setdefault(lw_key, state.get("mrsinmrs_linewidth_unit", ""))
            linewidth_unit = st.selectbox("Linewidth unit", list(SUPPORTED_LINEWIDTH_UNITS), key=lw_key)
        with col_crlb:
            crlb_unit_key = "wizard_batch_mrsinmrs_crlb_unit"
            st.session_state.setdefault(crlb_unit_key, state.get("mrsinmrs_crlb_unit", ""))
            crlb_unit = st.selectbox("CRLB unit", list(SUPPORTED_CRLB_UNITS), key=crlb_unit_key)

        st.caption("LCModel reports FWHM in ppm; FSL-MRS reports it in Hz.")

        nucleus = state.get("mrsinmrs_nucleus", DEFAULT_NUCLEUS)
        st.caption(f"Nucleus: **{nucleus}** (chosen in the MRSI scan step).")

        col_seq, _col_spacer = st.columns(2)
        with col_seq:
            seq_key = "wizard_batch_mrsinmrs_sequence_name"
            st.session_state.setdefault(seq_key, state.get("mrsinmrs_sequence_name", ""))
            sequence_name = st.text_input("Sequence name (optional)", key=seq_key)

        col_te, col_tr, col_flip, col_field = st.columns(4)
        with col_te:
            te_key = "wizard_batch_mrsinmrs_te"
            st.session_state.setdefault(te_key, state.get("mrsinmrs_te") or 0.0)
            te = st.number_input("TE (s)", min_value=0.0, step=0.001, format="%.3f", key=te_key)
        with col_tr:
            tr_key = "wizard_batch_mrsinmrs_tr"
            st.session_state.setdefault(tr_key, state.get("mrsinmrs_tr") or 0.0)
            tr = st.number_input("TR (s)", min_value=0.0, step=0.001, format="%.3f", key=tr_key)
        with col_flip:
            flip_key = "wizard_batch_mrsinmrs_flip_angle"
            st.session_state.setdefault(flip_key, state.get("mrsinmrs_flip_angle") or 0.0)
            flip_angle = st.number_input("Flip angle (deg)", min_value=0.0, step=1.0, key=flip_key)
        with col_field:
            field_key = "wizard_batch_mrsinmrs_field_strength"
            st.session_state.setdefault(field_key, state.get("mrsinmrs_field_strength") or 0.0)
            field_strength = st.number_input("Field strength (T)", min_value=0.0, step=0.5, key=field_key)

        met_key = "wizard_batch_mrsinmrs_metabolites"
        shared_metabolites = state.get("mrsi_metabolites", [])
        st.session_state.setdefault(met_key, shared_metabolites)
        met_options = scan_candidates(nucleus)
        metabolites = st.multiselect(
            "Metabolites scanned (convenience only -- not written to mrsinmrs.json)",
            sorted(set(met_options) | set(st.session_state[met_key])),
            key=met_key,
            accept_new_options=True,
        )
        state["mrsi_metabolites"] = metabolites

        state.update(
            mrsinmrs_quantification_tool=tool, mrsinmrs_linewidth_unit=linewidth_unit, mrsinmrs_crlb_unit=crlb_unit,
            mrsinmrs_nucleus=nucleus, mrsinmrs_sequence_name=sequence_name,
            mrsinmrs_te=te or None, mrsinmrs_tr=tr or None, mrsinmrs_flip_angle=flip_angle or None,
            mrsinmrs_field_strength=field_strength or None,
        )

        if linewidth_unit == "ppm" and not field_strength:
            blocking.append("field strength (required when linewidth unit is ppm)")

        common_metadata = {"QuantificationTool": tool, "LinewidthUnit": linewidth_unit, "CRLBUnit": crlb_unit, "Nucleus": nucleus}
        if sequence_name:
            common_metadata["SequenceName"] = sequence_name
        if te:
            common_metadata["EchoTime"] = te
        if tr:
            common_metadata["RepetitionTime"] = tr
        if flip_angle:
            common_metadata["FlipAngle"] = flip_angle
        if field_strength:
            common_metadata["MagneticFieldStrength"] = field_strength
        document = {"CommonMetadata": common_metadata, "Recordings": []}
        st.code(json.dumps(document, indent=2), language="json")

        write_path = Path(state.get("bids_dir", "")) / "derivatives" / "mrsi-orig" / "mrsinmrs.json" if state.get("bids_dir") else None
        already_exists = write_path is not None and write_path.is_file()
        overwrite_confirmed = True
        if already_exists:
            st.warning(f"`{write_path}` already exists.")
            overwrite_confirmed = st.checkbox("Overwrite the existing file", key="wizard_batch_mrsinmrs_overwrite_confirm")
        if st.button("Save mrsinmrs.json", key="wizard_batch_mrsinmrs_save_btn", disabled=write_path is None or (already_exists and not overwrite_confirmed)):
            write_path.parent.mkdir(parents=True, exist_ok=True)
            write_path.write_text(json.dumps(document, indent=2))
            state["mrsinmrs_write_path"] = str(write_path)
            st.success(f"Wrote `{write_path}`.")
        if not state.get("mrsinmrs_write_path") and not already_exists:
            blocking.append("a saved mrsinmrs.json")
        elif already_exists and not state.get("mrsinmrs_write_path"):
            state["mrsinmrs_write_path"] = str(write_path)

    _render_batch_import_nav(step_key="wizard_import_step", step=4, last_step=6, blocking=blocking)


def _render_batch_import_matching_step(state: dict) -> None:
    st.subheader("6. Matching")
    anat_rows = state.get("anat_rows", [])
    subfolders = state.get("mrsi_subfolders", [])
    if len(anat_rows) != len(subfolders):
        st.error(
            f"Anatomical rows ({len(anat_rows)}) and MRSI subfolders ({len(subfolders)}) must have "
            "the same count before matching. Go back and adjust your scan/selection."
        )
        _render_batch_import_nav(step_key="wizard_import_step", step=5, last_step=6, blocking=["matching row counts"])
        return

    order_key = "wizard_batch_match_order"
    if order_key not in st.session_state or len(st.session_state[order_key]) != len(subfolders):
        st.session_state[order_key] = state.get("match_order") or list(range(len(subfolders)))
    order = st.session_state[order_key]

    for position, idx in enumerate(order):
        anat_row = anat_rows[position]
        mrsi_folder = subfolders[idx]
        with st.container(border=True):
            col_anat, col_arrows, col_mrsi = st.columns([3, 1, 3])
            with col_anat:
                st.write(f"`sub-{anat_row['subject']}_ses-{anat_row['session']}`")
            with col_arrows:
                sub_up, sub_down = st.columns(2)
                with sub_up:
                    if st.button("▲", key=f"wizard_batch_match_up_{position}", disabled=position == 0):
                        order[position - 1], order[position] = order[position], order[position - 1]
                        st.session_state[order_key] = order
                        st.rerun()
                with sub_down:
                    if st.button("▼", key=f"wizard_batch_match_down_{position}", disabled=position == len(order) - 1):
                        order[position + 1], order[position] = order[position], order[position + 1]
                        st.session_state[order_key] = order
                        st.rerun()
            with col_mrsi:
                st.write(f"`{mrsi_folder['folder_name']}`")

    state["match_order"] = order
    if st.button("Confirm", key="wizard_batch_match_confirm_btn", type="primary"):
        st.session_state["wizard_import_step"] = 6
        st.rerun()
    _render_batch_import_nav(step_key="wizard_import_step", step=5, last_step=6, blocking=[])


def _render_batch_import_migrate_step(state: dict) -> None:
    st.subheader("7. Migrate")
    anat_rows = state.get("anat_rows", [])
    subfolders_all = state.get("mrsi_subfolders", [])
    order = state.get("match_order") or list(range(len(subfolders_all)))
    ordered_subfolders = [subfolders_all[idx] for idx in order]

    rows = []
    for anat_row, mrsi_folder in zip(anat_rows, ordered_subfolders):
        rows.append(
            {
                "Subject": anat_row["subject"],
                "Session": anat_row["session"],
                "T1 source": Path(anat_row["t1_path"]).name,
                "Acq/Run": f"{anat_row.get('acq', '')}" + (f" / run-{anat_row['run']}" if anat_row.get("run") else ""),
                "MRSI folder": mrsi_folder["folder_name"],
                "signal": mrsi_folder["counts"]["signal"], "crlb": mrsi_folder["counts"]["crlb"],
                "snr": mrsi_folder["counts"]["snr"], "fwhm": mrsi_folder["counts"]["fwhm"],
            }
        )
    st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)

    mrsinmrs_status = state.get("mrsinmrs_write_path") or state.get("mrsinmrs_existing_path")
    if mrsinmrs_status:
        st.caption(f"mrsinmrs.json: `{mrsinmrs_status}`")
    else:
        st.caption(":orange[mrsinmrs.json not yet in place -- required before processing, but Migrate does not block on it.]")

    overwrite_key = "wizard_batch_migrate_overwrite"
    st.session_state.setdefault(overwrite_key, False)
    overwrite = st.checkbox("Overwrite existing destination files", key=overwrite_key)

    if st.button("Migrate", key="wizard_batch_migrate_btn", type="primary"):
        summary = migrate_batch(state["bids_dir"], anat_rows, ordered_subfolders, overwrite=overwrite)
        state["migrate_summary"] = summary

    summary = state.get("migrate_summary")
    if summary is not None:
        if summary["errors"]:
            st.error(f"Migrated with {len(summary['errors'])} error(s). T1: {len(summary['t1'])}, MRSI: {len(summary['mrsi'])}, skipped: {len(summary['skipped'])}.")
            with st.expander("Errors"):
                for err in summary["errors"]:
                    st.code(err)
        else:
            st.success(f"Migrated successfully. T1: {len(summary['t1'])}, MRSI: {len(summary['mrsi'])}, skipped: {len(summary['skipped'])}.")

    st.divider()
    col_back, col_restart = st.columns(2)
    with col_back:
        if st.button("Back", key="wizard_batch_migrate_back_btn"):
            st.session_state["wizard_import_step"] = 5
            st.rerun()
    with col_restart:
        if st.button("Start another batch", key="wizard_batch_restart_btn"):
            st.session_state["wizard_batch_import"] = dict(BATCH_IMPORT_DEFAULTS)
            st.session_state["wizard_import_step"] = 0
            st.rerun()


def _render_step_nav(num_steps: int, statuses: dict[str, tuple[str, str]]) -> None:
    """Manual button row (st.columns), not st.tabs/st.radio -- neither
    supports programmatic "jump to step N" / "Next disabled until valid"
    cleanly (plan §5.1). Each step also gets its own Back/Next pair; Next is
    disabled while the *current* step has a blocking (tier 1) issue. Moving
    wizard_step is a direct session_state assignment + st.rerun(), mirroring
    this file's existing _move_custom_step idiom."""
    step = st.session_state["wizard_step"]
    # Each step only gates Next on the blocking checks that are actually
    # *its own* fields -- Data's Next must not stay disabled over a
    # Processing-only issue (e.g. --ref-met/--fs-license, neither of which
    # Data even renders), or the user could never leave Data until they'd
    # also finished Processing, defeating the step-by-step design.
    _DATA_STEP_STATUS_DESTS = {"bids_dir", "output_dir", "metabolites"}
    data_blocking = [
        message for dest, (level, message) in statuses.items()
        if level == "block" and dest in _DATA_STEP_STATUS_DESTS
    ]

    cols = st.columns(num_steps)
    for i, title in enumerate(WIZARD_STEP_TITLES):
        with cols[i]:
            marker = "●" if i == step else ("✔" if i < step else "○")
            if st.button(f"{marker} {i + 1}. {title}", key=f"wizard_nav_{i}", disabled=(i == step)):
                st.session_state["wizard_step"] = i
                st.rerun()

    st.markdown("---")
    col_back, col_spacer, col_next = st.columns([1, 4, 1])
    with col_back:
        if st.button("Back", key="wizard_back_btn", disabled=(step == 0)):
            st.session_state["wizard_step"] = step - 1
            st.rerun()
    with col_next:
        # Review (the last step) has no Next -- "Run preflight check" and
        # the copyable command are its own terminal actions.
        if step < num_steps - 1:
            next_disabled = step == 1 and bool(data_blocking)  # Data step: gate on bids_dir/output_dir/metabolites
            if st.button("Next", key="wizard_next_btn", disabled=next_disabled, type="primary"):
                st.session_state["wizard_step"] = step + 1
                st.rerun()
            if next_disabled:
                st.caption(":red[Finish the required fields above to continue.]")


def _render_wizard_sidebar_summary(statuses: dict[str, tuple[str, str]]) -> None:
    """Persistent summary in st.sidebar (this file used no sidebar before),
    populated every rerun: outcome chosen, participant mode, metabolite
    count, output folder status, and one "Next: <thing>" nudge computed
    from the same blocking-check dict, in a fixed priority order (plan
    §5.2)."""
    with st.sidebar:
        st.subheader("MRSIPrep Command Builder")
        outcome = st.session_state.get("wizard_outcome")
        outcome_label = {"normalize": "Normalize metabolite maps"}.get(outcome, "Not chosen yet")
        st.caption(f"**Analysis:** {outcome_label}")

        st.caption(f"**Participants:** {_participants_summary()}")

        metabolites = _wizard_shadow_get("metabolites") or []
        st.caption(f"**Metabolites:** {len(metabolites)} selected")

        output_dir = _wizard_shadow_get("output_dir") or ""
        output_status = "not set" if not output_dir else ("found" if Path(output_dir).exists() else "will be created")
        st.caption(f"**Output folder:** {output_status}")

        priority = ["bids_dir", "output_dir", "metabolites", "ref_met", "fs_license"]
        next_thing = None
        for dest in priority:
            level_message = statuses.get(dest)
            if level_message and level_message[0] == "block":
                next_thing = level_message[1]
                break
        if next_thing:
            st.info(f"**Next:** {next_thing}")
        else:
            st.success("Ready for Review.")


def _render_wizard_page() -> None:
    st.title("MRSIPrep Command Builder")
    _render_version_bar()

    parser = build_parser()
    positionals = [a for a in parser._actions if not a.option_strings and a.dest != "help"]
    optionals = [
        a for a in parser._actions
        if a.option_strings
        and _dest_label(a) not in EXCLUDED_FLAGS
        and _dest_label(a) not in NEGATIVE_FLAG_PAIRS
    ]
    action_lookup = _flag_action_lookup(optionals)

    st.session_state.setdefault("wizard_step", 0)
    st.session_state.setdefault("wizard_outcome", None)
    st.session_state.setdefault("wizard_advanced_steps", False)
    st.session_state.setdefault("wizard_import_step", 0)

    if st.session_state["wizard_advanced_steps"]:
        st.info(
            "Advanced mode: composing a custom --steps subset directly. Uncheck the box in Analysis "
            "to return to the guided wizard."
        )
        if st.button("← Back to guided wizard"):
            st.session_state["wizard_advanced_steps"] = False
            st.rerun()
        positional_values, values = _collect_wizard_values(optionals, positionals)
        command = _render_custom_pipeline_tab(optionals, action_lookup, positional_values, values)
        st.header("Generated command")
        st.code(command, language="bash")
        return

    # "Create MRSIprep inputs" is a different kind of tool entirely (see
    # _render_wizard_analysis_step's docstring) -- it never touches the
    # shared Data/Processing/Review steps, --metabolites/--ref-met/etc., or
    # the main pipeline's sidebar summary, so it gets its own early-return
    # branch here, same pattern as wizard_advanced_steps above.
    if st.session_state["wizard_outcome"] == "create_inputs" and st.session_state["wizard_step"] > 0:
        if st.button("← Back to Analysis"):
            st.session_state["wizard_outcome"] = None
            st.session_state["wizard_step"] = 0
            st.rerun()
        _render_wizard_create_inputs_outcome()
        return

    # The nav row's Next-button gate and the sidebar summary both need this
    # run's freshest statuses -- but those depend on shadow state that the
    # step body below is what actually updates (e.g. the very first rerun
    # where Data's three fields all become valid: _collect_wizard_values
    # called here, before _render_wizard_data_step runs, would still see
    # last run's stale values, leaving Next looking disabled one extra
    # interaction longer than necessary). Reserve the nav's slot with
    # st.empty() now (so it still renders at the top, above the step body,
    # matching the plan's layout) but fill it only after the step body has
    # run and updated this run's shadow state.
    nav_slot = st.empty()

    step = st.session_state["wizard_step"]
    try:
        if step == 0:
            _render_wizard_analysis_step()
        elif step == 1:
            _render_wizard_data_step(optionals, positionals)
        elif step == 2:
            _render_wizard_processing_step(optionals)
        elif step == 3:
            _render_wizard_review_step(optionals, positionals)
    except Exception:
        # A step body can raise (e.g. the Review step's preflight button
        # calling into the real pipeline code) -- without this, Streamlit
        # aborts the script right there and the nav row below never
        # renders, stranding the user on a bare error page with no way to
        # navigate back short of restarting the app.
        st.exception(sys.exc_info()[1])

    positional_values, values = _collect_wizard_values(optionals, positionals)
    statuses = _compute_field_statuses(values, positional_values)
    _render_wizard_sidebar_summary(statuses)
    # Analysis (step 0) has no nav/Back-Next footer: choosing a card already
    # advances wizard_step on its own, and "2. Data / 3. Processing /
    # 4. Review" mean nothing before that choice is made.
    if step > 0:
        with nav_slot.container():
            _render_step_nav(len(WIZARD_STEP_TITLES), statuses)


def _branch_badge(step_name: str) -> str:
    if step_name in ANAT_BRANCH_STEPS:
        return "Anat branch"
    if step_name in MRSI_BRANCH_STEPS:
        return "MRSI branch"
    return "Downstream"


def _add_custom_step(step_name: str) -> None:
    """Appends `step_name` to the composed sequence. "prepare" produces the
    validated BIDS inputs (`ctx["inputs"]`/`t1_path`/`raw_t1`) every other
    step -- in either branch -- ultimately depends on, directly or
    transitively, and it is the only step with no dependencies of its own
    (see STEP_DEPENDENCIES in steps_registry.py): it must always come first.
    Rather than let a user add e.g. "mrsi_load" to an empty sequence and
    then be confused by a validation error naming a step they never clicked,
    "prepare" is auto-prepended the first time anything is added."""
    steps = st.session_state["custom_steps"]
    if not steps and step_name != "prepare":
        steps.append("prepare")
    if step_name not in steps:
        steps.append(step_name)
        st.rerun()


def _remove_custom_step(index: int) -> None:
    st.session_state["custom_steps"].pop(index)
    st.rerun()


def _move_custom_step(index: int, delta: int) -> None:
    steps = st.session_state["custom_steps"]
    new_index = index + delta
    if 0 <= new_index < len(steps):
        steps[index], steps[new_index] = steps[new_index], steps[index]
        st.rerun()


def _render_add_step_controls() -> None:
    """Two side-by-side branch columns (anat/MRSI, each a fixed 3-button list
    in branch order) plus a single selectbox+Add row for every step from
    `registration` onward -- see the plan's rationale: the two branches run
    independently of each other (neither needs the other to finish first),
    while the downstream steps are a flat linear tail with no branching to
    visualize, so a selectbox fits better there than 12 buttons."""
    st.subheader("Add a step")
    custom_steps = st.session_state["custom_steps"]

    anat_col, mrsi_col = st.columns(2)
    with anat_col:
        st.markdown("**Anat branch**")
        st.caption(" -> ".join(ANAT_BRANCH_STEPS))
        for step in ANAT_BRANCH_STEPS:
            already_added = step in custom_steps
            if st.button(
                f"+ {step}", key=f"add_btn_{step}", disabled=already_added,
                help="Already added." if already_added else f"Add '{step}' to the end of your custom sequence.",
            ):
                _add_custom_step(step)

    with mrsi_col:
        st.markdown("**MRSI branch**")
        st.caption(" -> ".join(MRSI_BRANCH_STEPS))
        for step in MRSI_BRANCH_STEPS:
            already_added = step in custom_steps
            if st.button(
                f"+ {step}", key=f"add_btn_{step}", disabled=already_added,
                help="Already added." if already_added else f"Add '{step}' to the end of your custom sequence.",
            ):
                _add_custom_step(step)

    st.markdown("**Shared / downstream steps** (after both branches converge at `registration`)")
    downstream_available = [s for s in DOWNSTREAM_STEPS if s not in custom_steps]
    col_select, col_add = st.columns([4, 1])
    with col_select:
        downstream_choice = st.selectbox(
            "Step to add", downstream_available or ["(all added)"],
            key="custom_downstream_choice", label_visibility="collapsed",
        )
    with col_add:
        if st.button("Add", key="add_downstream_btn", disabled=not downstream_available):
            _add_custom_step(downstream_choice)


def _render_custom_step_widgets(
    step_name: str,
    action_lookup: dict[str, argparse.Action],
    parcellation_mode_value,
    values: dict,
    rendered_flags: set[str],
) -> None:
    """Renders exactly `CUSTOM_STEP_FLAGS[step_name]`'s widgets, reusing the
    same per-flag dispatch/conditional-visibility rules the Standardized
    tab's topic-tab loop already uses (_render_standardized_pipeline_tab),
    just scoped to one step's flag list instead of one argparse group's.

    A handful of flags (e.g. --ref-met, --tissue-backend, --fsl-cost) are
    legitimately read by more than one step and so appear in more than one
    step's CUSTOM_STEP_FLAGS entry -- `rendered_flags` is shared across every
    step in the composed sequence (not just this call) so such a flag gets
    exactly one widget, the first time it's encountered, instead of crashing
    on a duplicate Streamlit `key=` when a later step also lists it."""
    flags = [f for f in CUSTOM_STEP_FLAGS[step_name] if f not in rendered_flags]
    if not flags:
        st.caption("No step-specific options for this step (already configured by an earlier step in your sequence).")
        return

    backend_choice = None
    for flag in flags:
        action = action_lookup.get(flag)
        if action is None:
            continue  # defensive: flag renamed/removed upstream, skip rather than KeyError

        if flag == "--registration-backend":
            backend_choice = _widget_for(action, key_prefix="custom_field_")
            values[flag] = backend_choice
            rendered_flags.add(flag)
            continue
        if flag in BACKEND_SPECIFIC_FLAGS:
            continue  # rendered below, once backend_choice is known
        if flag in ("--chimera-scheme", "--chimera-scale", "--chimera-grow"):
            continue  # rendered together below, once --parcellation-mode is known
        if flag == "--fs-subjects-dir" and parcellation_mode_value != "chimera":
            continue
        if flag in ("--atlas", "--custom-atlas", "--custom-atlas-lut") and parcellation_mode_value != "atlas":
            continue
        if flag == "--atlas":
            values[flag] = _render_atlas_widget(action, key_prefix="custom_field_")
            rendered_flags.add(flag)
            continue

        values[flag] = _widget_for(action, key_prefix="custom_field_")
        rendered_flags.add(flag)
        if flag == "--parcellation-mode":
            parcellation_mode_value = values[flag]

    if backend_choice is not None:
        wanted = ANTS_ONLY_FLAGS if backend_choice == "ants" else FSL_ONLY_FLAGS
        for flag in flags:
            if flag in wanted and flag not in rendered_flags:
                values[flag] = _widget_for(action_lookup[flag], key_prefix="custom_field_")
                rendered_flags.add(flag)

    if (
        step_name == "mrsi_parcellation"
        and parcellation_mode_value == "chimera"
        and "--chimera-scheme" not in rendered_flags
    ):
        scheme_action = action_lookup["--chimera-scheme"]
        scale_action = action_lookup["--chimera-scale"]
        grow_action = action_lookup["--chimera-grow"]
        st.markdown("**Chimera scheme** -- one atlas per supra-region, guided:")
        code, scale, grow = _render_chimera_scheme_picker(
            scheme_action, scale_action, grow_action, key_prefix="custom_field_"
        )
        values["--chimera-scheme"] = code
        values["--chimera-scale"] = scale
        values["--chimera-grow"] = grow
        rendered_flags.update({"--chimera-scheme", "--chimera-scale", "--chimera-grow"})


def _build_custom_command(
    positional_values: dict, optionals: list[argparse.Action], values: dict, custom_steps: list[str]
) -> str:
    """Same as _build_command, plus an explicit --steps flag listing the
    user's composed sequence. --steps takes a single comma-separated token
    (type=_parse_comma_list, nargs=None -- like --metabolites, not a
    nargs="+" flag), so the value must be one joined string, not a Python
    list: _build_argv_groups would otherwise emit each step as its own
    space-separated argv token, which _parse_comma_list can't parse back
    into a list on the receiving end."""
    values_with_steps = dict(values)
    if custom_steps:
        values_with_steps["--steps"] = ",".join(custom_steps)
    return _build_command(positional_values, optionals, values_with_steps)


def _render_custom_pipeline_tab(
    optionals: list[argparse.Action],
    action_lookup: dict[str, argparse.Action],
    positional_values: dict,
    values: dict,
) -> str:
    """Compose a custom subset/order of the 18 pipeline steps, one Add at a
    time, configuring only each added step's own relevant flags -- backed by
    the real STEP_DEPENDENCIES registry for live validation, instead of the
    Standardized tab's flat topic-based tabs covering the full pipeline.
    Required arguments (`positional_values`/`values`, including
    --participants) are rendered once in main() and shared with the
    Standardized tab, not re-rendered here -- so filling them out on either
    tab carries over. Returns the generated command string (the caller owns
    the shared "Generated command" box above the mode tabs and writes it
    there) rather than rendering its own copy."""
    st.caption(
        "Compose a custom subset/order of pipeline steps (backs the `--steps` CLI flag). Only "
        "step-specific options are configured per added step; required arguments above are shared "
        "with the Standardized Pipeline tab."
    )
    st.session_state.setdefault("custom_steps", [])

    st.header("Compose your step sequence")
    _render_add_step_controls()

    custom_steps: list[str] = st.session_state["custom_steps"]
    if not custom_steps:
        st.info("No steps added yet. Use the controls above to build your sequence.")
    # Seed with every flag the required-args section above already rendered
    # (e.g. --ref-met is globally required, so it's rendered there once;
    # without this seed, mrsi_load/mrsi_reference -- which also list --ref-met
    # -- would try to render it a second time under the same widget key).
    rendered_flags: set[str] = set(values)
    for i, step_name in enumerate(custom_steps):
        row = st.columns([6, 1, 1, 1])
        row[0].markdown(f"**{i + 1}. {step_name}**  `{_branch_badge(step_name)}`")
        if row[1].button("↑", key=f"up_{i}_{step_name}", disabled=(i == 0)):
            _move_custom_step(i, -1)
        if row[2].button("↓", key=f"down_{i}_{step_name}", disabled=(i == len(custom_steps) - 1)):
            _move_custom_step(i, 1)
        if row[3].button("✕", key=f"remove_{i}_{step_name}"):
            _remove_custom_step(i)
        with st.expander(f"{step_name} options", expanded=False):
            _render_custom_step_widgets(
                step_name, action_lookup, values.get("--parcellation-mode"), values, rendered_flags
            )

    st.subheader("Step-order validation")
    if custom_steps:
        try:
            validate_step_order(custom_steps)
        except ValueError as exc:
            st.error(str(exc))
        else:
            st.success("This step order is valid -- every step's required inputs are produced by an earlier step.")
    else:
        st.caption("Add at least one step above to see validation feedback.")

    # Rebuilt from st.session_state["custom_steps"] on every call, so it's
    # always in sync with the list above -- Streamlit reruns this whole
    # function on every add/remove/reorder click (see _add_custom_step/
    # _remove_custom_step/_move_custom_step, each ending in st.rerun()).
    st.subheader("Pipeline flowchart")
    _render_step_flowchart(custom_steps, values)

    return _build_custom_command(positional_values, optionals, values, custom_steps)


def _build_native_argv(positional_values: dict, optionals: list[argparse.Action], values: dict) -> list[str]:
    """Same flags as the displayed `mrsiprep-docker` command, but as a plain
    argv for mrsiprep's own parser (bids_dir/output_dir unwrapped from the
    /data,/out container paths) -- used to run preflight validation
    in-process, never to invoke Docker."""
    argv = [
        str(positional_values.get("bids_dir") or ""),
        str(positional_values.get("output_dir") or ""),
        "participant",
    ]
    for group in _build_argv_groups(positional_values, optionals, values):
        argv.extend(group)
    return argv


def _compute_preflight(positional_values: dict, optionals: list[argparse.Action], values: dict, progress=None) -> dict:
    """Runs real input validation (no processing, no Docker) against the
    form's current bids_dir/mrsi_input_dir/participant selection. Pure
    file-existence/NIfTI-validity checks -- the same ones `--validate-only`
    runs -- so this is safe to run directly on the host. Returns a plain
    dict for `_render_preflight_result` to display; never calls into
    Streamlit itself (besides the optional `progress` callback) so it can
    run inside `st.spinner(...)` cleanly.

    Reimplements `validate_participant_inputs`'s own per-recording loop
    (rather than calling it directly) so `progress(done, total, recording_id)`
    can be invoked after each recording -- a dataset's participant list can
    be large enough that a single opaque spinner isn't informative."""
    from mrsiprep.cli.parser import parse_args
    from mrsiprep.io.validators import validate_recording
    from mrsiprep.workflows.participant import _validate_backend_inputs, collect_recordings
    from mrsiprep.workflows.preflight import RecordingStatus, _gather_input_availability
    from mrsiprep.utils.misc import normalize_session, normalize_subject

    if not positional_values.get("bids_dir") or not positional_values.get("output_dir"):
        return {"error": "Fill in bids_dir and output_dir before running preflight."}

    argv = _build_native_argv(positional_values, optionals, values)
    try:
        config = parse_args(argv)
    except SystemExit:
        return {"error": "Could not parse the current form into a valid command -- check the required fields above."}
    except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not a crash
        return {"error": f"Configuration error: {exc}"}

    try:
        config.require_mrsinmrs()
        recordings = collect_recordings(config)
    except Exception as exc:  # noqa: BLE001 -- surfaced to the user, not a crash
        return {"error": f"Preflight failed to run: {exc}"}

    statuses: list[RecordingStatus] = []
    availability: list[dict] = []
    total = len(recordings)
    for done, recording in enumerate(recordings, start=1):
        subject = normalize_subject(recording.subject)
        session = normalize_session(recording.session)
        recording_id = f"sub-{subject}" + (f"_ses-{session}" if session else "")
        try:
            summary = _gather_input_availability(config, subject, session)
            availability.append(summary)
            t1_path, inputs = validate_recording(config, subject, session)
            _validate_backend_inputs(config, subject, session)
            outputs = {
                "t1w": t1_path,
                "metabolites": sorted(inputs.metabolite_maps),
                "snr": inputs.snr_map,
                "linewidth": inputs.linewidth_map,
                "brainmask": inputs.brainmask,
            }
            statuses.append(RecordingStatus(subject, session, "success", outputs=outputs))
        except Exception as exc:  # noqa: BLE001 -- surfaced per-recording, not a crash
            statuses.append(RecordingStatus(subject, session, "failed", error=str(exc)))
        if progress is not None:
            progress(done, total, recording_id)

    return {"statuses": statuses, "availability": availability}


def _render_preflight_result(result: dict) -> None:
    if result.get("error"):
        st.error(result["error"])
        return

    statuses = result["statuses"]
    availability = result["availability"]
    if not statuses:
        st.warning("No recordings matched bids_dir / --participant-label / --session-label.")
        return

    n_ok = sum(1 for s in statuses if s.status == "success")
    n_bad = len(statuses) - n_ok
    (st.success if n_bad == 0 else st.warning)(
        f"{n_ok}/{len(statuses)} recording(s) ready to process" + (f", {n_bad} failed" if n_bad else ".")
    )

    _OK_MARK = "✔ present"
    _MISSING_MARK = "✖ missing"

    rows = []
    for status, summary in zip(statuses, availability):
        rows.append({
            "Recording": summary["recording_id"],
            "Status": "OK" if status.status == "success" else "FAILED",
            "T1w": _OK_MARK if summary["t1"] else _MISSING_MARK,
            "MRSI maps": f"{summary['mrsi_found']}/{summary['mrsi_expected']}",
            "CRLB": f"{summary['crlb_found']}/{summary['crlb_expected']}",
            "SNR": _OK_MARK if summary["snr"] else _MISSING_MARK,
            "Linewidth": _OK_MARK if summary["fwhm"] else _MISSING_MARK,
            "Brain mask": _OK_MARK if summary["brainmask"] else _MISSING_MARK,
            "Corrupt files": ", ".join(summary["corrupt_items"]) or "-",
        })

    def _style_row(row: pd.Series) -> list[str]:
        styles = [""] * len(row)
        status_idx = row.index.get_loc("Status")
        styles[status_idx] = (
            "color: #1a7f37; font-weight: 600" if row["Status"] == "OK"
            else "color: #d1242f; font-weight: 600"
        )
        for col in ("T1w", "SNR", "Linewidth", "Brain mask"):
            idx = row.index.get_loc(col)
            styles[idx] = "color: #1a7f37" if str(row[col]).startswith("✔") else "color: #d1242f"
        return styles

    table = pd.DataFrame(rows)
    st.dataframe(table.style.apply(_style_row, axis=1), use_container_width=True, hide_index=True)


def launch() -> None:
    """Entry point for `mrsiprep-build-command` (see pyproject.toml): launches
    this script under `streamlit run` rather than calling main() directly,
    since Streamlit apps require its script-running machinery. Any extra
    arguments (e.g. --server.port 9000) are forwarded to `streamlit run`."""
    import sys

    from streamlit.web import cli as stcli

    sys.argv = ["streamlit", "run", __file__, *sys.argv[1:]]
    sys.exit(stcli.main())


def main() -> None:
    st.set_page_config(page_title="MRSIPrep Command Builder", layout="wide")
    _render_wizard_page()


if __name__ == "__main__":
    main()
