# Changelog

## 2.2.25

### Ventricle QC

- The atlas ventricle prior is placed through the run's registrations
  (MNI -> T1w -> MRSI) whenever a T1w-to-template transform exists. The old
  placement matched brain extents from the MRSI header and ignored head tilt,
  so it could land several slices away from the ventricles (e.g. slice 11
  instead of 14), and a clean map then scored a Dice of 0.05.
- The score is now the **excess Dice**: the Dice of the detection with the
  subject's SynthSeg ventricles, minus the Dice of the same map with its voxels
  shuffled. With a registered prior even a structureless map overlaps the
  ventricles, and the shuffled map measures how much.
- The ventricles may move up to 2 slices and 1 voxel in-plane to find the best
  match (the shuffled maps get the same search), so a small residual
  MRSI->T1w misregistration no longer reads as "ventricles not visible". The
  best offset is reported; a consistent 2-slice offset points at the
  registration.
- New pass threshold, 0.075 excess Dice, recalibrated on the 7T motion pilot
  with its current (reoriented) data: still scans 0.092-0.193, moving scans
  -0.027-0.061. The previous 0.15 Dice threshold no longer separated them on
  that data. Without a T1w-to-template registration the prior is placed from
  the header as before, and scores are shown without a verdict.
- The report shows the subject's own ventricles on the montage, picks the
  slice where they are, and plots excess Dice. `desc-ventricleqc.tsv` gains
  `dice_excess`, `dice_shuffled`, `offset_x/y/z` and `placement` columns; the
  overview's ventricle column shows the median excess Dice.

### Inputs

- `--mrsi-input-dir` pointing at a `derivatives/mrsi-<space>` folder (or a
  subject/session folder inside it) now works everywhere. `mrsinmrs.json` is
  looked for next to the maps instead of in
  `.../mrsi-orig/derivatives/mrsi-orig/`, and the command builder checks and
  scans that same folder.
- A project folder whose name starts with `mrsi-` is no longer stripped from
  `--mrsi-input-dir`.

### Docker wrapper (`mrsiprep-docker` 1.3.1)

- `--mrsi-input-dir` was mounted at `/mrsi-input`, which MRSIPrep's path
  handling reduced to `/`, so no MRSI data was found in Docker. The folder is
  now mounted under `/input-mrsi` with its `derivatives/mrsi-<space>` layout
  kept.

### Documentation

- Updated pipeline overview video.

## 2.2.24

### Inputs

- `--t1` accepts several filename patterns separated by commas, tried in
  order (e.g. `acq-memprage_T1w,acq-mprage_T1w,acq-mp2rage_UNIT1`), or a
  TSV/CSV table that names a T1w file or patterns per subject/session (a
  row without a session covers every session of that subject). Recordings
  that nothing matches fall back to the usual choice. See
  [Choosing the T1w](inputs.md#choosing-the-t1w).
- The raw T1w lookup now follows `--t1` too. It feeds anatomical
  preparation, tissue segmentation, registration and the native Chimera
  parcellation, and used to ignore `--t1`. With several T1w files in
  `anat/`, a recording could mix two of them, e.g. `acq-memprage` in one
  step and the `acq-mprage_T1w` chosen by `--t1` in another. A
  `--bids-filter-file` `t1w` filter still applies.
- A T1w file path given in `--t1` (or in its table) that does not exist now
  stops that recording with an error instead of silently using another T1w.
  A missing or malformed table stops the run at startup.

### Docker wrapper (`mrsiprep-docker` 1.3.0)

- `--t1` given a host file or table works in the container: files inside
  `bids_dir` are passed as `/data/...` paths, other files are mounted
  read-only, and a table is copied with its host paths rewritten.

## 2.2.23

### Anatomical preparation

- Same-grid checks now allow header rounding of up to 5% of a voxel. The
  brain+CSF registration target (used with `--parcellation-mode atlas` or
  `chimera`) rejected a skull-stripped T1w and CSF map whose oblique header
  origin differed from the raw T1w by 0.005 mm, written that way by
  FreeSurfer/FSL; the limit was 0.001 mm. The SynthSeg label and input-map
  checks use the same rule.
- A real grid mismatch now names the file, says what differs and by how many
  mm, and suggests `--t1` or `--overwrite-seg` (tissue maps made from a
  different T1w).

### Logging

- A recording's FAILED line shows the step's actual error instead of Nipype's
  "Exception raised while executing Node ..." header; the full traceback stays
  in the log.

## 2.2.22

### Performance

- `--nthreads` now limits ANTs registration and resampling. The limit was set
  around each ANTs call, but ITK sizes its thread pool on its first use in the
  process (an image read that came before the limit) and ignores later
  changes, so every registration ran on all cores. `ITK_GLOBAL_DEFAULT_NUMBER_OF_THREADS`
  is now set once at start-up with the other thread limits.

### Inputs

- `water` (also `H2O` / `HDO`) no longer needs a CRLB map: it is the reference
  signal and quantification reports no CRLB for it. Validation and the
  preflight CRLB count only consider metabolites that have one, and a missing
  CRLB map now names the metabolite.

### Command Builder GUI

- A participant file's recordings can be picked individually ("Process only
  these recordings"); the picked ones are passed with `--participant-label`
  instead of the whole file.
- Several Chimera schemes can be added to one run (`--chimera-scheme A,B`), and
  several atlases picked in atlas mode (`--atlas a,b`).
- Removed the "Parcellation and connectivity" card from the first page: it ran
  the same pipeline as "Normalize metabolite maps". Parcellation and
  connectivity are chosen under Processing.

## 2.2.21

### Documentation

- Added a 3-minute pipeline overview video, embedded on the documentation
  home page and linked from the README (demo-video badge and a link next to
  the Read the Docs pointer). No code changes.

## 2.2.20

### Quality masking

- Fixed a regression from 2.2.16: the QC step looked for
  `MagneticFieldStrength` only under `CommonMetadata`, but it receives the
  recording's resolved (flattened) metadata, so the field strength was
  always reported missing. Every run with a linewidth map and no explicit
  `--linewidth-max` stopped with "no MagneticFieldStrength is declared",
  including the documented demo. A `MagneticFieldStrength` set for one
  recording under `Recordings` is now honoured as well.

## 2.2.19

### Documentation

- Merged the validated and not-yet-validated acquisitions into one table
  with a Status column, in the README and on the documentation home page.
  No code changes.

## 2.2.18

### Documentation

- Corrected the reference for the 3D Cartesian CS-SENSE ¹H-FID-MRSI sequence
  in the validated-acquisitions table to Klauser et al., 2022, *NMR in
  Biomedicine* (doi:10.1002/nbm.4615), the paper that introduced it.
- Moved the validated-acquisitions section to the end of the documentation
  home page and after "Use Cases" in the README. No code changes.

## 2.2.17

### Documentation

- The README and documentation home page list the acquisitions MRSIPrep has
  been validated on (sequence, field strength, scanner, cohort size and
  sequence reference) and those not yet validated: EPSI, SPICE, spiral MRSI,
  GE and Philips scanners, FSL-MRS and Osprey quantification, and non-proton
  nuclei. No code changes.

## 2.2.16

### Quality masking

- Fixed the linewidth threshold. The 1H default (0.1) is a ppm value but was
  compared against linewidth maps already converted to Hz, so with
  `LinewidthUnit: ppm` every voxel failed the linewidth check. The default is
  now stored as `linewidth_max_ppm` in `nuclei.json` and converted to Hz per
  recording at its `MagneticFieldStrength` (12.8 Hz at 3 T, 29.8 Hz at 7 T).
  An explicit `--linewidth-max` is still in Hz and takes precedence.
- The `nature-comms-2025` and `imaging-neurosci-2026` presets now set
  `linewidth_max_ppm: 0.1`, the criterion those studies used.
- **Check your `LinewidthUnit`.** LCModel reports FWHM in ppm. If you declared
  `"LinewidthUnit": "Hz"` for LCModel output (the command builder's former
  default), linewidth was effectively compared in ppm and nearly every voxel
  will now pass. Change it to `"ppm"`.
- Reports show the linewidth threshold in the unit it was set in.

### Command Builder GUI

- A dataset folder, raw MRSI folder or `mrsinmrs.json` that does not exist on
  the machine running the builder now shows a warning instead of blocking
  Next, so commands can be built for another machine. Only the preflight
  check stays disabled in that case.
- The `mrsinmrs.json` template and the batch-import wizard default
  `LinewidthUnit` to `ppm`, matching the default `lcmodel` tool.

### Demo dataset

- SynthMRSI-Project has a new Zenodo version that runs the documented demo
  as-is: `mrsinmrs.json` is in `derivatives/mrsi-orig/` and declares
  `QuantificationTool`, `LinewidthUnit` and `CRLBUnit`.

## 2.2.15

### Packaging

- The `chimera-MFMIHIFIS_197` and `chimera-SFMIHIFIS_200` atlas volumes and
  the `mrsiprep.qc` and `mrsiprep.workflows.nipype_engine` package
  `__init__.py` files are now tracked in git. Builds from a clean checkout
  previously shipped these atlases without their images.

## 2.2.14

### CLI

- When a `--nproc` worker is killed outright (almost always the OS
  out-of-memory killer), MRSIPrep now exits with a clear error suggesting a
  lower `--nproc` instead of a bare `BrokenProcessPool` traceback.

### Docker wrapper (`mrsiprep-docker` 1.2.0)

- The container's RAM is capped at 75% of host memory by default
  (`docker run --memory`), so a run that exhausts memory is killed inside
  the container instead of the host killing desktop applications. Override
  with `--memory 32g`, or disable with `--memory none`.

### Command Builder GUI

- The participants file preview now shows up to 500 rows (with a caption
  when the file is longer) instead of only the first 20.
- Fixed a Streamlit warning in the wizard's `--atlas` step: the saved atlas
  choice now seeds the dropdown's default instead of writing to the
  widget's session state on the same run.

### Atlases

- Bundled the `gm_mesh_20mm` and `gm_mesh_42mm` grey-matter mesh atlases.

## 2.2.13

### Command Builder GUI

- Batch import's MRSI scan step now asks which nucleus/resonance is being
  imported up front (remembered for the acquisition metadata step later),
  and suggests metabolite names for that nucleus from a new curated
  preset file (`mrsiprep/config/metabolite_scan_presets.json`) instead of
  the pipeline-facing alias table in `nuclei.json`. The acquisition
  metadata step no longer asks for the nucleus a second time -- it shows
  the already-chosen one read-only instead.

### Config

- Added `mrsiprep/config/metabolite_scan_presets.json` (and its loader,
  `mrsiprep/config/metabolite_scan_presets.py`): curated per-nucleus
  metabolite/combined-signal name suggestions for the batch-import
  wizard's MRSI scan step, kept separate from `nuclei.json`'s
  pipeline-facing quality thresholds and map-locating alias table.

### Command Builder GUI

- Removed the explanatory caption above the Analysis step's three outcome
  cards.
- The three outcome cards now stack vertically instead of sitting
  side-by-side in three columns.
- Shortened "Create MRSIprep inputs"'s card description to one line.

## 2.2.11

### Command Builder GUI

- The top step bar (1. Analysis / 2. Data / 3. Processing / 4. Review) and
  its Back/Next footer no longer render on the Analysis step itself --
  choosing one of the three outcome cards already advances past it, and
  "2. Data / 3. Processing / 4. Review" meant nothing before that choice.
  Still renders on Data/Processing/Review as before.
- "Create MRSIprep inputs" now has its own thumbnail image on the
  Analysis step, matching the other two outcome cards.

## 2.2.10

### Command Builder GUI

- Batch import's Project step now takes a BIDS **projects root** (e.g.
  `/media/you/NVME_BIDS_1`) and a separate **project name** (e.g.
  `test-migrate`), joining them into `<root>/<project_name>` as the actual
  BIDS directory used by every later step and by Migrate -- rather than
  treating the typed path itself as the literal BIDS root. The joined
  folder is created automatically (via the existing per-file migration
  helpers' `mkdir(parents=True)`) if it doesn't exist yet.

### Import helpers

- Fixed `classify_mrsi_filename` reporting global, not-per-metabolite
  SNR/linewidth maps (e.g. `SNR.nii.gz`, `Linewidth.nii.gz` -- one
  whole-recording file per sub-ses, with no metabolite name in the
  filename at all) as unmatched regardless of the snr/fwhm pattern given,
  since it required a metabolite-name match before ever checking the
  snr/fwhm patterns. The snr/fwhm patterns are now checked first,
  independently of any metabolite match; a per-metabolite snr/fwhm file
  (e.g. `Cr_snr.nii.gz`) still keeps its matched metabolite.
- Fixed `build_mrsi_destination` still calling `parse_mrsi_filename` for
  such a file, since its guard required both `met_override` and
  `desc_override` truthy to skip parsing, but a global snr/fwhm map
  legitimately has `met_override=None`. Skipping now only requires
  `desc_override`.

## 2.2.9

### Command Builder GUI

- "Create MRSIprep inputs" is now a 7-step **batch** import flow instead of
  a single-pair `mrsiprep-import` command generator: Project (BIDS root,
  new or existing) -> Anatomical scan (pick sequence tokens such as
  mprage/memprage/Bravo/MP2RAGE/UNIT1/pTx/1Tx/sTx, scan a shared T1 root,
  select which files to import) -> Anatomical naming (a sequential pattern
  like `CHUVUP$i`, or detect subject/session from filename markers like
  `T`/`V` for `T105_V1`; per-row acq-/run- editing with duplicate-
  destination detection) -> MRSI scan (metabolite list plus
  signal/crlb/snr/fwhm filename patterns, scanned one level down per
  sub-ses subfolder, with unmatched files listed rather than dropped) ->
  Acquisition metadata (author a new `mrsinmrs.json` interactively --
  quantification tool, linewidth/CRLB units, nucleus, sequence name, TE,
  TR, flip angle, field strength -- or point at an existing one, validated
  through the real loader) -> Matching (pair anatomical rows against MRSI
  subfolders, reordered with up/down buttons) -> Migrate (recap table,
  then a real migration of every matched pair into the BIDS/derivatives
  layout, reusing the per-file migration helpers directly). This is the
  first part of the command builder that writes real files to disk,
  rather than only ever generating a copyable command.

### Import helpers

- Added `find_t1w_candidates`, `detect_sub_ses_from_marker`,
  `classify_mrsi_filename`, `scan_mrsi_subfolders`, and `migrate_batch` to
  `mrsiprep/interfaces/bids_import.py`, backing the batch-import flow
  above. `migrate_session_folder` and the `mrsiprep-import`/
  `mrsiprep-import-gui` CLIs are unchanged.
- Fixed `build_mrsi_destination` calling `parse_mrsi_filename` even when
  both `met_override`/`desc_override` were already supplied, which could
  raise on a filename outside the fixed `ACQ_MAPPING` vocabulary despite
  the caller having already resolved both fields.

## 2.2.8

### Import helpers

- `mrsiprep-import`/`mrsiprep-import-gui` no longer silently overwrite one
  T1w file with another when a source folder has more than one anatomical
  scan. All anatomical files are migrated; when two or more share the same
  inferred acquisition type, each gets a `run-01`, `run-02`, ... suffix
  (assigned in filename-sorted order) instead of colliding on the same
  destination path. A single file of a given acquisition type keeps its
  previous unsuffixed name.
- Anatomical-file detection and acquisition-type inference now also
  recognize `ptx` and a bare `t1`/`t1w` token, in addition to the existing
  `mprage`/`memprage`/`mp2rage`.

## 2.2.7

### Command Builder GUI

- Added a third Analysis card, "Create MRSIprep inputs", alongside the
  two existing processing outcomes. Routes to its own self-contained
  2-step mini-flow (source/destination, then Review) that generates a
  `mrsiprep-import` command instead of a `mrsiprep-docker` one -- a
  separate, lightweight, host-side tool (no Docker) for migrating a raw
  export folder's MRSI/T1w/CAT12 files into the BIDS/derivatives layout
  MRSIPrep expects, whether starting a brand-new project or adding a new
  subject/session to an existing one. Subject/session labels are
  auto-guessed from the source folder's name (editable). Since
  `mrsiprep-import` deliberately does not touch `dataset_description.json`
  or `mrsinmrs.json`, Review also shows copyable starter snippets for
  both (the latter always, the former only when "brand-new project" is
  checked) as a reminder that they still need to exist before any actual
  processing run.

## 2.2.6

### Command Builder GUI

- Removed the generic "Builds a runnable `mrsiprep-docker` command..."
  explanatory caption from the page header.
- Added an "Update" button next to the version caption that runs
  `mrsiprep-docker --update` (pulling the latest Docker image) and, on
  success, refreshes the displayed Docker image version. The version
  caption now also shows the locally pulled Docker image's own `mrsiprep`
  version (queried by briefly running the image), alongside the existing
  command-builder package and `mrsiprep-docker` wrapper versions.

### mrsiprep-docker wrapper (v1.1.0, published to PyPI)

- Added `mrsiprep-docker --update`: pulls the latest `--image` (default
  `mrsiup/mrsiprep:cpu`) from Docker Hub and exits, without needing
  `bids_dir`/`output_dir` or processing anything. Equivalent to
  `docker pull mrsiup/mrsiprep:cpu` run directly, but matches the rest of
  the wrapper's `mrsiprep-docker ...` invocation style and reuses its
  existing Docker-availability checks/error messages.

## 2.2.5

### CLI

- `--participant-label` entries can now name a specific session directly,
  e.g. `--participant-label sub-5301_ses-V6 5323_ses-V4` (the `sub-`
  prefix is optional), to process a different, specific subject/session
  pair per entry in one argument. Previously, pairing specific subjects
  with specific sessions required `--participant-label`/`--session-label`
  to cross-product (every listed subject against every listed session),
  which cannot express "subject A gets session X, subject B gets session
  Y" without over- or under-selecting. A bare entry (no `_ses-...`)
  behaves exactly as before: it cross-products against `--session-label`
  if given, or otherwise resolves to every session that subject actually
  has. `collect_recordings` (`mrsiprep/workflows/participant.py`) is the
  single place this is resolved, so both the CLI and the Command Builder
  GUI pick it up automatically.

### Command Builder GUI

- The Data step's "Select participants" mode now shows one full-width
  Subjects field (which already accepted the combined `sub-XXXX_ses-YYYY`
  form) instead of two equally-weighted Subjects/Sessions boxes side by
  side -- the Sessions field moved into a collapsed, clearly-secondary
  expander, since it only applies to subject entries that don't already
  name their own session.
- Added the missing `--reports-only` toggle ("Only regenerate reports")
  to the Processing step's "Runtime and existing outputs" expander --
  it previously had no widget anywhere in the wizard. Note: `--reports-only`
  itself already skips recomputation for the heavy anatomical steps
  (tissue segmentation, registration, parcellation, PVC all check for an
  existing output first), but the MRSI-processing chain (load, spike
  filter, T1-saturation correction, reference/quality masks) still
  reprocesses the raw MRSI arrays every run, since the QC sections shown
  in the report are built fresh from those in-memory arrays rather than
  cached to disk -- a real recompute-skip for that chain is tracked as a
  separate follow-up, not addressed here.

## 2.2.4

### Command Builder GUI

- The Analysis step's two outcome cards ("Normalize metabolite maps" /
  "Parcellation and connectivity") now show a thumbnail image.
- "Raw MRSI data location" (Data step) now shows a caption with the
  actual effective path: `<root>/derivatives/mrsi-<space>/` in Standard
  location mode, or the exact text entered in Specify-a-path mode. Fixed
  a bug where specifying a custom `--mrsi-input-dir` could change the
  suggested `--mrsinmrs-file` default in a confusing way: it previously
  ran the custom path through `_normalize_mrsi_input_dir` (which strips
  trailing `derivatives`/`mrsi-*`/`sub-*`/`ses-*` segments, intended for
  `BIDSLayout`'s own lenient folder lookup) before re-appending
  `derivatives/mrsi-orig/mrsinmrs.json`, so a custom path already
  pointing near or past that convention got silently altered. The
  suggested `--mrsinmrs-file` default is now built by appending
  `derivatives/mrsi-orig/mrsinmrs.json` directly onto the effective
  `--mrsi-input-dir` value, exactly matching
  `MRSIPrepConfig._resolve_paths`'s own real default-resolution rule.
  `--mrsi-input-dir` itself was never affected -- it was always emitted
  to the generated command exactly as typed.
- Both outcome-card thumbnails now render in a fixed-height, cropped box
  (`object-fit: cover`) instead of being stretched to the column width
  independently -- the two source images have very different native
  aspect ratios, which made them look disproportionate side by side.
- The Data step's "Raw MRSI data location" and acquisition-metadata
  fields now show a green checkmark (or a red warning) reflecting
  whether the resolved folder/file actually exists on disk, matching
  the dataset-folder field's existing style.
- Added a "Scan for metabolites" button next to the Metabolites field:
  it scans `<mrsi-input-dir>/derivatives/mrsi-*/**/*.nii*` filenames for
  the `met-<name>` BIDS entity and adds every distinct name found to
  the multiselect's options and current selection, so a user pointed
  at real data doesn't have to already know which metabolite spellings
  their own files use.

### CLI

- `--t1`'s default pattern changed from `desc-brain_T1w` to
  `acq-mprage_T1w` (`MRSIPrepConfig.t1_pattern`'s dataclass default
  changed to match) -- `acq-mprage_T1w` is the more common raw-T1w
  acquisition pattern; `desc-brain_T1w` (a skull-stripped derivative)
  remains available by passing `--t1 desc-brain_T1w` explicitly.

## 2.2.3

### CLI

- Moved `--mrsinmrs-file` from "Prepare: input selection" into "MRSI
  branch: loading": the file describes the raw MRSI acquisition itself,
  so it belongs with `mrsi_load`'s other flags, not the BIDS-selection
  group. The Command Builder GUI's Custom Pipeline tab now exposes it
  under the `mrsi_load` step card as well. No flag was renamed or had
  its default/behavior changed.

### Pipeline

- Per-recording MRSinMRS acquisition-metadata resolution
  (`resolve_mrsinmrs`) now happens inside the `mrsi_load` step and is
  carried on its result (`MRSILoadResult.mrsinmrs_resolved`), instead of
  being read off `config.mrsinmrs` directly by `t1_saturation_correction`
  and `mrsi_quality`. `mrsi_quality` now declares a real dependency on
  `mrsi_load` in the step registry, reflecting that it already needed
  this recording's resolved acquisition metadata (field strength, for
  linewidth-unit conversion). Run-wide, config-time defaults (nucleus,
  quantification tool, unit conventions) are unaffected -- those still
  come from `config.mrsinmrs`'s `CommonMetadata`, resolved once before
  any recording is known. `--mrsinmrs-file`'s whole-batch fail-fast
  validation (`require_mrsinmrs()`) is unchanged: a missing or malformed
  file still aborts before any recording runs.

## 2.2.2

### CLI

- Regrouped `--help`'s argument sections to mirror the pipeline's own
  step/branch structure (`STEP_SEQUENCE`) instead of loose topics: each
  section now corresponds to one pipeline step (e.g. "MRSI branch:
  spike filtering", "MRSI branch: quality masking", "Shared:
  registration"), with genuinely cross-cutting flags (BIDS selection,
  workflow-wide config, cache invalidation, other/runtime) kept as
  their own separate sections. Most notably, the five spike-filter
  flags move out of "Workflow configuration" into their own "MRSI
  branch: spike filtering" section. No flag was renamed, removed, or
  had its behavior changed -- only which `--help` section it's listed
  under. The Command Builder GUI's "Standardized Pipeline" tab mirrors
  the same new sections (see `TAB_GROUPS` in `command_builder_app.py`).
- Fixed the Command Builder GUI's "Custom Pipeline" tab never showing a
  widget for `--quality-metrics` under the `mrsi_quality` step (a
  pre-existing gap, unrelated to the section regrouping above).
- Moved `--metabolites` into the renamed "Prepare: input selection"
  section (previously "Options for filtering BIDS queries"): it is
  read inside `validate_recording` (`prepare`, the very first step) to
  decide which metabolite maps get loaded from the BIDS layout at all,
  not inside `mrsi_quality`/`mrsi_load`, neither of which reads
  `config.metabolites` directly. It had briefly lived under
  "quality thresholds"/"MRSI branch: quality masking" instead.

### Pipeline

- Split the `mrsi_finish` step into `mrsi_reference` (builds the
  reference-metabolite image used for MRSI->T1w registration) and
  `mrsi_quality` (normalizes CRLB/SNR/linewidth units and builds the
  per-voxel quality masks + QC summary). The two did unrelated work
  with almost entirely disjoint downstream consumers -- `mrsi_reference`
  is needed immediately by the next step (`registration`) and five
  others, while `mrsi_quality`'s output is untouched until parcel QC
  and regional extraction much later in the pipeline -- so they are now
  independently cacheable Nipype nodes instead of one bundled result.
  `--steps` users referencing `mrsi_finish` must switch to
  `mrsi_reference,mrsi_quality` (in that order); cached derivatives
  keyed by the old step name are recomputed once under the new names.

### Inputs

- New optional `--mrsi-input-dir` lets the raw MRSI derivatives
  (`derivatives/mrsi-orig/...`, and `mrsinmrs.json` unless
  `--mrsinmrs-file` is also given) be read from a different folder than
  `bids_dir`. Defaults to `bids_dir`, unchanged from before; the T1w
  anatomicals always still come from `bids_dir`. The Command Builder page
  has a matching `mrsi_input_dir` field next to `bids_dir`/`output_dir`,
  blank by default ("same as bids_dir"). With `mrsiprep-docker`, pass a
  host path; the wrapper mounts it read-only.

### Reports

- Moved the per-metabolite montages out of the T1-space and
  Template-space alignment tabs into two new tabs, **MRSI Space-T1** and
  **MRSI Space-Template**, laid out like MRSI Raw and MRSI PVC (one
  equally-spaced axial montage per metabolite). Each sits right after
  its alignment tab, which now shows only the reference metabolite. Like
  MRSI PVC, a tab is left out when that space's maps weren't produced
  (MRSI Space-T1 needs `--output-mrsi-t1w`).

## 2.2.1

### Reports

- New `report_overview.html`, written at the derivatives root
  (`<output_dir>/mrsiprep/report_overview.html`) and rebuilt after every
  recording's own HTML report is generated. Lists every recording the
  project's BIDS directory names, each with a status (processed,
  failed/incomplete, raw MRSI data found but not yet processed, or no
  MRSI data found) and its median ventricle registration Dice score,
  linking through to that recording's own report in a new tab.
- The Command Builder page now shows its own (`mrsiprep`) version and the
  installed `mrsiprep-docker` wrapper's version.

### Fixes

- `BIDSLayout.discover_recordings()` no longer crashes when
  `participants_allsessions.tsv` exists but isn't valid UTF-8 (e.g. kept
  GPG-encrypted at rest); it now falls back to a directory scan instead.

## 2.2.0

### Quality metrics

- Require the upstream quantification tool to be declared, via
  `--quantification-tool` or `CommonMetadata.QuantificationTool` in
  `mrsinmrs.json`. `lcmodel`, `fsl-mrs`, and `osprey` (LCModel-wrapper mode)
  are verified to already match MRSIPrep's CRLB/SNR/linewidth convention;
  `custom` performs no rescaling and leaves the user solely responsible.
  See [Quantification tool conventions](mrsinmrs.md#quantification-tool-conventions).

### Chimera parcellation

- `--parcellation-mode chimera` now checks for a FreeSurfer license
  immediately at startup instead of mid-run, after a subject's
  preprocessing has already completed. Adds a native `--fs-license` flag
  alongside the existing `FS_LICENSE`/`--fs-license-file` discovery.
- Clarified that tissue segmentation (always SynthSeg) is independent of
  `--parcellation-mode` and never needs a license, and that
  `--registration-backend` really only has two backends
  (`flirt-fnirt`/`flirt_fnirt`/`flirt/fnirt` are kept as deprecated
  spellings of `fsl`, not separate choices) -- `--normalization`'s
  `ants-syn` is similarly just a legacy alias of `simple`.
- The command-builder GUI now guides `--chimera-scheme` selection with one
  dropdown per supra-region (real atlas names, e.g. "Lausanne (L)
  (default)", and a cortex-dependent `--chimera-scale`/seg range), shows a
  real `--atlas` dropdown of every bundled atlas found under
  `mrsiprep/data/atlas/`, and hides each parcellation mode's irrelevant
  options.
- The HTML report cites Chimera itself plus the full published reference
  (not just "Author et al, Year") for every atlas a run's
  `--chimera-scheme` actually combined.

### Report

- The "PrepParams" tab is renamed "Provenance" and now also holds all
  citations (MRSIPrep, MRSinMRS, Chimera parcellation, then any
  config-preset citation) as its own subsections, replacing the old
  standalone Citations block at the page bottom, plus a download button
  for the run's provenance JSON.

### Documentation

- Split acquisition-metadata and other-input-derivatives content out of
  [Preparing inputs](inputs.md), [Tissue processing](processing.md), and
  [Experimental features](future_development.md) into two new User guide
  pages, [MRSinMRS](mrsinmrs.md) and
  [Other input derivatives](other_input_derivatives.md) -- the latter also
  newly documents `mrsiprep-import`/`mrsiprep-import-gui`.

## 2.1.0

### Acquisition metadata

- Require a valid, nonempty MRSinMRS specification before processing,
  input validation, or report regeneration. The default location is
  `derivatives/mrsi-orig/mrsinmrs.json`.
- Add `--mrsinmrs-file` for a custom metadata path. The Docker wrapper
  mounts the host file read-only, and the Command builder exposes the option.
- Remove automatic BIDS-root metadata discovery. Move older files into
  `mrsi-orig` or supply their path explicitly.

## 2.0.6

### CLI

- **Added `mrsiprep-build-command`**, a local browser-based form (built
  with Streamlit, installed via `pip install mrsiprep[command-builder]`)
  that assembles a runnable `mrsiprep-docker` command from a point-and-click
  interface. It is generated directly from the CLI's own argument parser,
  so its fields and defaults never drift out of sync with the real flag
  set. Options are grouped the same way as the CLI reference docs, the
  generated command updates live at the top of the page, and selecting a
  `--registration-backend` only shows the ANTs- or FSL-specific options
  relevant to that backend. It only builds and displays the command; it
  never executes mrsiprep itself.
- Fixed the command builder generating a bare `mrsiprep` command, which
  cannot run outside the container; it now generates `mrsiprep-docker`.

### Misc

- `mrsiprep-docker` now prints the installed mrsiprep version just below
  the startup banner.
- Docs: merged the standalone T1 saturation correction page into Future
  Development, replaced remaining `docker run` examples with
  `mrsiprep-docker` across the usage pages, reordered Installation to lead
  with the `mrsiprep-docker` wrapper, and linked the Chimera parcellation
  docs to its GitHub repository.

## 2.0.5

### Reports

- **Split the "MRSI Raw QC" tab into two tabs.** "MRSI Raw" now holds only
  the per-metabolite raw slice montages, a quick-look image gallery with no
  other info; a new "MRSI Raw QC" tab carries everything measured from the
  raw maps instead (the QC summary table and the ventricle-visibility/Dice
  section), both previously crammed into one combined tab.
- **Spike Filter tab now uses a hover-to-flicker montage**, replacing the
  static before/after triplanar image pairs: a single SVG per metabolite,
  at the same axial, center-weighted slices as the MRSI Raw tab (biased
  toward the slices with the most spike voxels so repaired voxels are
  actually visible), matching the hover pattern already used by the
  T1w-space and Template-space alignment tabs. Each state carries an
  explicit "Raw (unfiltered)"/"Spike-filtered" title and a single shared
  colorbar labeled as covering both states.

## 2.0.4

### Reports

- **Added hover-to-flicker alignment reportlets**, matching fMRIPrep's own
  coregistration panels: the T1w-space and Template-space (MNI) alignment
  tabs now show a multi-slice (coronal/axial/sagittal) montage with mm
  coordinate titles, L/R markers, and a white-matter contour, composited as
  two SVG layers that fade between anatomy and the metabolite overlay on
  hover instead of one flat, permanently alpha-blended slice.
- Fixed the Template-space alignment figure's colorbar, which could overlap
  a slice panel or silently lose its tick labels/axis label depending on
  layout details; it now sits in its own dedicated column with
  `"<ref-met> [IU]"` units always shown.

### CLI

- Fixed `--reports-only` always running recordings sequentially regardless
  of `--nproc`: it bypasses the Nipype engine (where cross-recording
  parallelism normally comes from), so it needed its own
  `ProcessPoolExecutor` dispatch, now added to match the full-pipeline path.

## 2.0.3

### Documentation

- **Added a "How to Cite" section** to the README, a matching Read the Docs
  page (`docs/citing.md`), and an up-to-date `CITATION.cff`, all pointing to
  the MRSIPrep bioRxiv preprint (doi:10.64898/2026.09.11.750896). The QC
  report's Citations section now includes this reference directly (with
  DOI link) instead of only pointing readers to `CITATION.cff`.

### Parcellation

- Fixed `--atlas gm_mesh_12mm`: its bundled NIfTI file was named
  `gm_mesh_12mm.gz` instead of `gm_mesh_12mm.nii.gz`, so the bundled-atlas
  discovery glob silently failed to find it and every subject's
  Parcellation step raised, despite the atlas data itself being valid.

### Preflight

- Fixed the preflight table's registration-transform status check: it
  looked for transforms under `<bids_dir>/derivatives/mrsiprep` instead of
  the configured `--output-dir`, so it could report "present" for stale or
  unrelated transforms while the run itself looked elsewhere and found
  nothing (e.g. with the `mrsiprep-docker` wrapper's fixed `/out` mount
  point). Now uses the same path-resolution logic as the registration
  steps themselves.

## 2.0.2

### CLI

- **Added `--hello-world`**, a zero-argument smoke test that prints the
  MRSIPrep banner and a confirmation message, then exits with status 0.
  Verifies a `docker pull`/image works without mounting a BIDS dataset or
  FreeSurfer license.

### QC report

- Fixed a `UserWarning: Casting data from int16 to float32` that fired on
  every report build with a non-native MNI resolution (e.g. `res-5`): the
  full-head MNI template used as the Template-space alignment tab's
  background is fetched as `int16` and was resampled without first
  casting to `float32`, so nilearn warned about its own implicit cast on
  every call.

## 2.0.1

### Parcellation

- **Added a cubic (grid) parcellation**, selected via `--parcellation-mode
  atlas --atlas cubic<N>mm` (e.g. `cubic10mm`, `cubic12mm`): tiles the
  bundled MNI-space gray-matter mask into a regular grid of `N`-millimeter
  cubes instead of anatomical regions, useful for analyses that want
  spatially uniform sampling rather than atlas-defined boundaries. Any
  integer `N` is accepted -- the grid is generated (and cached per size)
  the first time it's requested, the same way `schaefer<N>`/`mist197`
  already are, rather than shipping one bundled file per size.

## 2.0.0

The version described by the MRSIPrep bioRxiv preprint.

### CI

- **Replaced the two parcellation-mode-specific e2e workflows** (`e2e-mni-norm`,
  `e2e-parc-con` -- named after `--mode` values removed back in 1.11.0/1.10.0,
  which made the badges misleading) **with one `e2e-full-pipeline` workflow**:
  two subjects run in parallel (`--nproc 2 --nthreads 12`) through the full
  pipeline -- Chimera parcellation plus `--write-connectivity` -- instead of
  two separate partial runs.

### MRSI preprocessing

- **Added `--correct-mrsi-orientation`** (off by default). Post-quantification
  MRSI maps occasionally come out of the vendor/quantification pipeline with
  a wrong sform/qform -- close enough to plausible that spike filtering, PVC,
  and even MRSI-to-T1w registration all "succeed" on a misaligned recording.
  When set, a quick rigid-only registration of the reference metabolite map
  to the T1w anatomical runs first, before any MRSI preprocessing, and that
  same rigid correction is applied to every other metabolite/CRLB/SNR/FWHM
  map, in place, at native MRSI resolution. Uses `--registration-backend`
  (ANTs `Rigid`, or FLIRT `dof=6` for `fsl`).

## 1.15.3

### QC report

- **Parcelwise CRLB figure now shows the voxelwise CRLB map**, not a
  per-parcel pass/fail summary. Averaging into one number per parcel is
  exactly what the (unchanged) Coverage-tab table is for; folding that
  back into a two-colour image on top of it hid the within-parcel spread
  a continuous map shows for free. The colour scale is fixed to the
  run's own `--crlb-max`, and the parcel atlas is still used to pick
  matching slice indices and an anatomical underlay.
- **Template-space alignment now shows multiple slices per plane**
  (coronal/axial/sagittal), not a single center slice, which could land
  on an unremarkable part of the registration and miss a real
  misalignment a few slices away. Slice selection is driven by the
  overlaid signal itself, not the full-head template background, so the
  montage doesn't spend most of its panels on scalp/neck the signal
  never reaches.
- **`reports/` no longer has a `coverage/` intermediary.** The report
  HTML, its `figures/`, and `provenance.json` now all live directly
  under `reports/`, so opening that folder immediately shows the report
  to open instead of requiring a step into a subfolder first.

## 1.15.2

### Fixed

- **A recording could hang indefinitely under `--nproc > 1`.** The
  worker pool forked (Linux's default), which could copy a parent
  process's OpenMP/OpenBLAS thread-pool locks into a child in a state
  no thread in that child could ever release, deadlocking the first
  parallel region it entered (observed during the resampling step's QC
  figure rendering). The pool now uses a `spawn` context instead.
- Native thread pools (`OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`, and
  related) are now capped to `--nthreads`, rather than defaulting to
  the full host core count inside every worker.

## 1.15.1

### Runtime tab

- **Each step now reports an outcome beside its duration**, which a
  duration alone could not convey:
  - `PROC` -- computed during this run.
  - `REUSED` -- every output already existed and was reused because
    `--overwrite` was not passed. The step ran but did no work.
  - `N/A` -- the configuration never requested this step
    (`--no-pvc`, `--t1-correction none`, `--write-connectivity` unset),
    shown with the reason.
  - `FAILED` -- the step raised.

  "Skipped" previously conflated the middle two, which answer different
  questions: one is "why was this run fast", the other "why is this
  output missing".
- **MRSI-to-T1w and T1w-to-template registration are reported
  separately**, in the console step list and in the Runtime tab. They are
  independent registrations with different failure modes and very
  different costs, and one combined line hid which of the two a slow run
  was spending its time in.

## 1.15.0

### QC report

- **Tabs reordered and renamed** to follow the pipeline: MRSI Raw QC,
  MRSI PVC, Spike Filter, Anatomical, T1-space alignment, Template-space
  alignment, Coverage, Parcellation, Connectivity, MRSinMRS, PrepParams,
  Runtime, Outputs. `Preproc` is now **PrepParams**,
  `Coverage & Alignment` is **Coverage**, and `MNI-space alignment` is
  **Template-space alignment** (which now names the exact template and its
  resolution in mm).
- **New MRSI PVC tab**, when partial-volume correction ran: one
  10-slice axial montage per metabolite, at the same slices as MRSI Raw
  QC so the two can be compared by flipping between them. Omitted under
  `--no-pvc`, where the maps are identical to the uncorrected ones.
- **Coverage tab** is ranked by `qc_valid_fraction` (worst first) instead
  of `anatomical_coverage_percent`, and states the per-voxel thresholds
  actually in force for the run rather than a summary sentence.
- **Anatomical coverage** is shown as 10 equally-spaced axial slices
  instead of a triplanar view.
- **Parcelwise CRLB quality** is one metabolite x slice grid over the
  normalization template, semi-transparent so anatomy reads through. This
  replaces the glass-brain projection, which collapsed the volume onto
  three planes and so could not distinguish a deep unreliable parcel from
  a superficial one.
- **Outputs** is a `tree`-style listing of the recording's own derivative
  directory, excluding `reports/`.
- Tables sort on header click; the report title carries the BIDS dataset
  name.

### Fixes

- **Finished recordings now display DONE rather than RUNNING** in the
  parallel status table. The listener discarded messages still queued at
  shutdown, and the worker's completion message could be lost in transit
  entirely; the parent now asserts each outcome from its own future.
- **`--overwrite` now forces MRSI resampling to recompute.** Every other
  cached step (tissue segmentation, filtering, PVC, registration,
  subject templates) already treated `--overwrite` as "recompute
  everything" alongside its own specific flag; `mrsi/resampling.py` was
  the sole exception, honouring only `--overwrite-transform`. A run with
  `--overwrite` therefore kept stale resampled maps.

## 1.14.0

- **Breaking: `--mni-resolution` is removed; resolution is now a modifier
  on `--output-spaces`.** Following fMRIPrep's convention, each requested
  space may be qualified individually:

  ```bash
  --output-spaces MNI152NLin2009cAsym:res-2 T1w
  ```

  `res-` accepts an integer millimetre value, `res-origres` (MRSI native,
  the default) or `res-t1wres`. A single global flag could not express
  different resolutions for different spaces, which became a real
  limitation now that the template is no longer hard-wired to MNI.

  Migration: `--mni-resolution 2mm` becomes
  `--output-spaces MNI152NLin2009cAsym:res-2`; `--mni-resolution origres`
  is the default and can simply be dropped.

- **Breaking: three flags renamed** from MNI-specific to template-generic,
  since the target space is no longer necessarily MNI:

  | old | new |
  | --- | --- |
  | `--ants-t1-to-mni-transform` | `--ants-t1-to-template-transform` |
  | `--fsl-t1-to-mni-dof` | `--fsl-t1-to-template-dof` |
  | `--overwrite-mni-reg` | `--overwrite-template-reg` |

  No aliases are kept, matching how `--mode` and `--parcellation-mode mni`
  were handled. The built-in `imaging-neurosci-2026` preset is updated;
  custom preset JSON files using the old keys will need the same edit.

## 1.13.0

- **MNI outputs are now genuinely in the space their filenames claim.**
  MRSIPrep resampled into `nilearn.datasets.load_mni152_template()` --
  ICBM152 2009 release *a*, per nilearn's own documentation -- while
  labelling every output `space-MNI152NLin2009cAsym`, i.e. release *c*.
  The reference template now comes from TemplateFlow, so the label is
  correct and derivatives genuinely share a space with fMRIPrep outputs
  and TemplateFlow atlases.

  **This changes MNI-space output grids** (origin moves from
  `(-98,-134,-72)` to `(-96,-132,-78)`, matching the 2009cAsym
  reference). Regional values shift too, but by *less than the
  pipeline's own run-to-run variation*: median 1.5% vs a 2.2% noise
  floor measured by re-running the same image twice. Existing analyses
  do not need re-running on account of this.

  Also brought into line: the signal-leakage and ventricle QC masks,
  which came from FSL's `$FSLDIR` standard directory -- the
  MNI152NLin6Asym lineage, a different space again from the data being
  checked. They now use the same template the run normalizes into, with
  the FSL copy kept only as a fallback.

- **A single template provider** (`mrsiprep/config/templates.py`)
  replaces six scattered `load_mni152_template()` calls, so the target
  space is decided in one place -- the hook a non-MNI template would
  need. Templates are pre-fetched at image build time with
  `TEMPLATEFLOW_HOME` pinned, so runs remain fully offline (verified
  with `docker run --network none`).

- **Removed the dead `Registration` facade** from
  `interfaces/ants.py`. Nothing instantiated it, and it behaved
  differently from the live module-level functions (always wrapping
  `type_of_transform` in `antsRegistrationSyN[...]`, no CLI fallback).

## 1.12.0

- **Nucleus is now explicit, and non-proton MRSI is a first-class case.**
  New `--nucleus` (or a `Nucleus` field in `mrsinmrs.json`'s
  `CommonMetadata`) declares which nucleus a dataset was acquired with;
  it is recorded in the QC report and `provenance.json`. Nucleus
  definitions live in the new data-only `mrsiprep/config/nuclei.json`
  (¹H, ³¹P, ²H ship), so supporting another nucleus is a JSON edit rather
  than a code change -- see the new `docs/extending.md`.

  Voxel-quality thresholds and metabolite alias spellings are now
  per-nucleus rather than global. **Proton behaviour is unchanged**: ¹H
  keeps exactly the previous `snr_min=4.0 / linewidth_max=0.1 /
  crlb_max=20.0` and the same alias table, now sourced from the JSON.

  ³¹P and ²H ship *no* curated thresholds on purpose: their SNR regimes
  differ substantially from proton, so MRSIPrep refuses to run without
  explicit `--snr-min/--linewidth-max/--crlb-max` rather than silently
  applying proton values. Contributing citation-backed defaults is
  welcome.

  Precedence for the thresholds is: explicit CLI flag > `--config-preset`
  > nucleus defaults. `config/defaults.py`'s `QUALITY_DEFAULTS` and
  `METABOLITE_ALIASES` remain importable as the proton values.

- **Contributor documentation.** New `CONTRIBUTING.md` (container-based
  dev/test loop, the gitignored-`tests/` gotcha, CI expectations), plus
  `docs/architecture.md` (package responsibilities, config resolution
  order, the output-naming contract) and `docs/extending.md` (worked
  recipes for adding a nucleus, a tissue backend, or a parcellation
  backend).

- **Backend selection is now a registry rather than an if/elif chain.**
  `TISSUE_BACKENDS` (`workflows/tissue.py`) and `PARCELLATION_BACKENDS`
  (`workflows/parcellation.py`) map a name to a callable; adding a
  backend means adding an entry, and an unknown name errors listing what
  is registered.

- **`workflows/participant.py` split** (863 lines) into `preflight.py`
  (pre-run inventory and startup table), `steps.py` (the `_step_*`
  stages), and `participant.py` (orchestration). Pure code movement --
  `participant.py` re-exports the moved names, so existing imports keep
  working. `BIDSLayout.from_config()` replaces nine identical
  construction sites and carries the run's nucleus aliases.

- **Several parcellations in one run.** `--chimera-scheme`,
  `--chimera-scale`, `--chimera-grow`, and `--atlas` now each accept a
  comma-separated list, the same syntax Chimera's own
  `--parcodes`/`--scale`/`--growwm` use. The lists combine as a cross
  product, so `--chimera-scheme A,B --chimera-scale 1,3` builds four
  parcellations off a **single** preprocessing pass -- `recon-all` and
  Chimera each run once for the whole set, with registration, PVC, and
  resampling shared.

  Every parcellation gets its own regional table, metabolite-profile NPZ,
  profile estimation, and connectivity matrix, each keyed by atlas and
  scale so they never collide. The QC report stays one file per
  recording, gaining one Parcellation section per parcellation.

  Notes:
  - The cross product is a *request*, not a guarantee: `--chimera-scale`
    only applies to multi-resolution (Lausanne `L` cortex) schemes, so a
    non-multi-resolution scheme yields one parcellation however many
    scales are listed. Combinations Chimera doesn't produce are logged
    and skipped rather than failing the run.
  - When several `--chimera-grow` values are requested, the growth
    distance is added to the output names to keep the variants apart.
    Single-value runs are unaffected and keep byte-identical paths.
  - `provenance.json`'s `outputs` gains a `parcellations` list carrying
    every parcellation's derivatives. The existing singular keys
    (`regional_table`, `metprofiles`, `connectivity`, `atlas_mrsi`) still
    point at the first parcellation, so existing consumers keep working.
  - `--chimera-scale`/`--chimera-grow` are stored as given rather than
    coerced to `int`, so configs and presets round-trip unchanged; both
    bare integers (as in the shipped presets) and `scaleN` are accepted.

## 1.11.0

- **Removed `--mode`/`--processing-mode`.** `parc-con` was never a
  fundamentally different pipeline from `mni-norm` -- it ran everything
  `mni-norm` ran, plus a few optional extras. `--parcellation-mode`
  (`synthseg`/`chimera`/`atlas`) is now the sole switch for how much of
  the pipeline runs: `synthseg` (the new default) is the lighter-weight
  path; `chimera`/`atlas` additionally run full parcellation. Every other
  behavior (tissue backend, PVC, connectivity matrix, metabolite
  profiles) is controlled independently by its own already-existing
  flag, as it always should have been. `--mode`/`--processing-mode` is
  now a hard, unrecognized-argument error.

  Bundled with this, three real behavior changes (not just renames):
  - Regional metabolic profile estimation and the per-parcel metabolite
    NPZ export now run unconditionally for every recording, regardless
    of `--parcellation-mode` (previously `mni-norm`-equivalent runs
    skipped both entirely). Only the connectivity *matrix* itself stays
    behind `--write-connectivity`.
  - The preflight "Tissue" warning for `--tissue-backend existing` with
    an incomplete CAT12 map now applies regardless of
    `--parcellation-mode` (previously only checked under what used to
    be `parc-con` mode).
  - `--tissue-backend synthseg-fast`'s SynthSeg-brain path/mask
    override is now unconditional, regardless of
    `--registration-t1-target` (previously only applied when the
    target was `brain`, unless what used to be `parc-con` mode was
    also set) -- this also fixes a pre-existing gap where a
    `mni-norm`-equivalent run silently ignored `--tissue-backend`
    entirely and always forced `synthseg-fast`.
  - `--check-external-libs`'s required-tool list is corrected to key
    `fast`/`petpvc` off `--tissue-backend`/`--no-pvc` directly rather
    than off the old mode bundle, so a `synthseg`-parcellation run now
    correctly lists them as required.

## 1.10.1

- **Fixed the SynthMRSI-Project quickstart's `unzip` instructions**
  (`usage_basic.md`, `PUBLIC_DATASET.md`). The published zip has no
  top-level wrapper folder -- its contents sit flat at the archive root
  -- so the previously documented plain `unzip SynthMRSI-Project.zip`
  scattered files into the current directory instead of a
  `SynthMRSI-Project/` directory, breaking the demo's `docker run`
  mounts. Now uses `unzip SynthMRSI-Project.zip -d SynthMRSI-Project`.

## 1.10.0

- **Removed `--mode midas`.** The MIDAS-faithful pipeline (fuzzy c-means
  tissue segmentation, PSF-convolved tissue fractions, rigid MRSI→T1
  registration, and per-parcel Eq. 4 pure-GM/pure-WM regression) is no
  longer available; only `mni-norm` and `parc-con` remain. Removed
  `mrsiprep.tissue.fuzzy_cmeans`, `mrsiprep.tissue.psf`, and
  `mrsiprep.parcellation.tissue_regression` along with their call sites.

- **Added `--reports-only`,** which reuses every already-completed step's
  output derivatives as-is (tissue segmentation, registration,
  parcellation, PVC, etc.) and only regenerates QC tables, figures, and
  `desc-report.html`. Fails a recording with a clear error, rather than
  silently recomputing, if a required upstream derivative is missing. Runs
  the same per-recording step sequence directly, bypassing the Nipype
  node cache entirely, so it isn't affected by cache staleness/hashing and
  always produces a genuinely fresh report.

- **Added a Runtime tab to the per-recording HTML report,** with real
  per-step wall-clock timing (tissue segmentation, registration, PVC,
  parcellation, connectivity, etc.) and the `nproc`/`nthreads` context for
  the run. New output: `reports/coverage/*_desc-runtimeqc.json`
  (`mrsiprep.io.naming.runtime_metrics_derivative`).

- **Tightened spike-filter repair.** `get_spike_mask()` now restricts its
  percentile threshold and resulting spike mask to brain-mask voxels only
  (`--spike-mask`-equivalent behavior, matching the original
  mrsitoolbox's `bnd_np` parameter, which this port had never exposed),
  and gained a z-score safety net (`--spike-extreme-zscore`, default
  `4.0`): a repaired cluster larger than `--spike-max-cluster-voxels` is
  still repaired, rather than exempted as real focal signal, if its mean
  intensity is an implausible outlier against the map's own inside-brain
  mean/std. Large spike clusters are just as likely as small ones to be
  extreme-intensity acquisition artifacts, so cluster size alone was
  letting some genuinely broken clusters through unrepaired.

- **Renamed report tabs**: "MRSI QC" is now "MRSI Raw QC" (raw
  pre-pipeline metabolite maps and their QC, now including the ventricle
  visibility panel below); "Acquisition" is now "MRSinMRS", its table
  gained a Unit column, and the broken sequence-citation hyperlink was
  removed.

- **Fixed connectivity matrix export** to also write a labeled
  `*_desc-connectivity_matrix.tsv` (parcel-name row/column headers)
  alongside the existing `.npz`, which was previously the only matrix
  output.

- **Clarified T1w-space signal leakage reporting**: the T1w-space
  alignment tab now explains explicitly when leakage wasn't computed
  (T1w-space leakage requires `--output-mrsi-t1w`) instead of silently
  omitting the section, so its absence isn't mistaken for a bug.

- **Added a native-space ventricle visibility check to the MRSI Raw QC
  tab,** run before any T1w coregistration touches the data. A cheap,
  prior-only placement (translation + per-axis scale from brainmask
  centroid/extent, no iterative registration) warps FSL's Harvard-Oxford
  lateral-ventricle prior into each recording's own native MRSI grid;
  a local darker-than-surroundings threshold then detects whatever
  actually looks like ventricle in each metabolite's own raw signal, and
  the slice with the most detected voxels is rendered with the outline
  for visual inspection. Deliberately not reduced to a single pass/fail
  metric -- a naive summary ratio was tried and found to invert
  direction on real data, so the outline itself is the QC signal, not a
  derived score. All metabolites are laid out in a single combined
  montage, at most 5 per row (e.g. 9 metabolites -> 5 columns x 2 rows),
  rather than one image per metabolite. Requires `FSLDIR` and the
  Harvard-Oxford atlas data (bundled in the standard image); skipped
  gracefully, with no new section, when unavailable. New output:
  `reports/coverage/figures/*_ventricle-qc.png`.

- **Added a per-metabolite signal leakage metric to the standard
  coverage report.** Reuses the signal-weighted leakage metric from the
  [Registration Frameworks](registration_benchmark.md) benchmark (fraction of
  CRLB-passing signal mass falling outside the reference brain mask) and
  now computes it automatically for every recording, not just that
  benchmark: against the MNI152 standard brain mask for the default
  MNI-space output, and against the T1w reference brain mask when
  T1w-space output is also requested (`--output-mrsi-t1w`). New outputs:
  `confounds/*_desc-leakageqc.tsv` and a "Signal Leakage" table in
  `reports/coverage/*_desc-report.html`. Skipped (no new files) when
  neither space is available, e.g. `--registration-t1-target raw` with
  no MNI output.

## 1.9.1

- Trimmed the [Registration Frameworks](registration_benchmark.md) benchmark's
  interpretation into a concise Conclusions section.

## 1.9.0

- **Added optional protocol-level T1 saturation correction
  (`--t1-correction {none, literature}`, default `none`).** Corrects
  metabolite maps for incomplete T1 relaxation recovery using the
  steady-state spoiled-gradient-echo signal equation, TR/flip angle read
  from a dataset-level `mrsinmrs.json`, and a curated literature T1 value
  per metabolite per field strength (`mrsiprep/config/t1_literature.json`;
  editable data-only configuration; entries marked `todo` raise an explicit
  error if requested). Purely additive/opt-in: the
  default `none` produces byte-identical output to before this change. New
  outputs when enabled: `mrsi/orig-t1corr/*_desc-signalt1corr_mrsi.nii.gz`,
  `confounds/*_desc-t1corr.tsv`, a new QC report, and a `t1_correction`
  provenance block. See `--t1-correction-water-status` for handling
  already water-referenced inputs, and
  [T1 Saturation Correction](future_development.md#t1-saturation-correction).

- Anonymized the [Cross-Site/Cross-Sequence Regional Profile
  Reproducibility](cross_sequence_benchmark.md) page: the two compared
  datasets are now referred to as `Lausanne3T-FID`/`Lausanne3T-ECCENTRIC`
  rather than by project name, with participant-ID-prefix and
  clinical-group details removed.

## 1.8.0

- **Breaking: consolidated per-voxel confound outputs into a single
  `confounds/` folder.** CRLB, SNR, FWHM/linewidth, spike masks, QC masks,
  the brain mask, and GM/WM/CSF tissue-fraction probsegs previously landed
  in `qmasks/`, `anat/tissue/`, or scattered alongside the actual signal
  maps in `mrsi/orig|t1w|mni/` depending on which quantity and space; all
  now live under `<out>/mrsiprep/sub-*/ses-*/confounds/`, one flat folder,
  distinguished by the existing `space-*`/`met-*`/`desc-*` filename
  entities (unchanged) rather than by folder. `mrsi/orig|t1w|mni/` now
  contain signal maps only. Existing derivative trees from prior runs are
  not migrated automatically; rerun with `--overwrite` (or the relevant
  step-specific `--overwrite-*` flag) to regenerate under the new layout.

- **Breaking: `--mni-resolution` now defaults to `origres` (MRSI native
  resolution) instead of `t1wres`.** Resampling MRSI signal onto a template
  grid finer than its own native acquisition resolution doesn't add real
  spatial information and implies a spatial precision the data never had;
  `origres` also matches the resolution mrsiprep's own spatial-smoothness
  benchmark evaluates registration/resampling at. Threaded the MRSI
  reference through the parcelwise QC-figure atlas resampling and the
  longitudinal per-session T1w-to-MNI composition so both resolve `origres`
  correctly instead of raising; the shared subject-template-to-MNI stage in
  `--longitudinal` mode (which spans multiple sessions and has no single
  well-defined native resolution) continues to use `t1wres` regardless of
  this default. Existing scripts/pipelines that rely on the previous
  T1w-resolution default should pass `--mni-resolution t1wres` explicitly.

- **Breaking: renamed two native-space MRSI signal derivatives so their
  filename always starts with `signal`, distinguishing the actual
  metabolite data from confound maps at a glance.** `mrsi/orig/`'s
  spike-filtered map is now `desc-signalspikefilt` (was `desc-preproc`);
  `mrsi/orig-pvc/`'s final PVC-corrected map is now `desc-signalpvc` (was
  `desc-pvc`) so it's unambiguous that the file is metabolite signal, not
  a CRLB/SNR/FWHM confound, and that it specifically underwent PVC.
  PETPVC's own raw RBV output -- previously kept as a permanent
  `desc-petpvcraw` derivative alongside `desc-pvc` in `mrsi/orig-pvc/` --
  is now a `--work-dir` scratch file instead, since nothing reads it back
  and it exists only so mrsiprep's own overshoot/negative-value clipping
  (applied on top of PETPVC's output to produce the final `desc-signalpvc`
  map) can be inspected by diffing against it when `--work-dir` is kept.


- Relabeled `docs/vba_benchmark.md`'s two ANTs configurations from
  "ANTs (SyN)" / "ANTs (no SyN)" to **ANTs (R+SyN)** / **ANTs (R+Aff)**
  throughout the page's prose, tables, and figures, for clarity and to
  avoid confusion with the differently-scoped genuine Rigid+Affine
  configuration on the Registration Frameworks benchmark page. Re-ran
  the CrPCr detection figures (`vba_detection_crpcr_4backend.png`,
  `vba_detection_crpcr_gm.png`) and the CrPCr/GluGln ROC/PR comparison
  (`vba_roc_pr_comparison.png`) from source, since matplotlib bakes
  labels into the rendered PNGs: a markdown-only text fix does not
  update already-generated figures. Two of the six affected figures'
  underlying `randomise` CrPCr results had been deleted by an earlier
  cleanup pass in this same benchmark's development; re-derived both
  (re-exported the CrPCr injection, re-filtered, re-resampled through
  all four backends' already-computed registration transforms, and
  re-ran `randomise`) rather than leaving them stale. Updated the
  CrPCr/GluGln ROC-AUC/PR-AUC table with the freshly re-derived numbers
  (small changes from permutation-test noise); the GM-precise
  Dice/ROC-AUC/boundary-distance table's re-derived numbers matched the
  previous release's exactly, so that table is unchanged. Also
  corrected a stale prose claim that FSL FLIRT+FNIRT's detected CrPCr
  cluster was merely "visibly smaller" than the other three backends:
  the re-rendered figure shows it detects zero significant voxels at
  that slice.

## 1.7.6

- Corrected the Registration Frameworks benchmark's fourth registration
  configuration (`docs/benchmarks.md`): the previous release's "ANTs (no
  SyN)" reused mrsiprep's default MRSI→T1w transform with SyN dropped,
  which is **Rigid-only** at that stage (mrsiprep's default
  `antsRegistrationSyN[sr]` never computes a separate Affine stage there
  to fall back to), not a genuine Rigid+Affine configuration. This
  release replaces it with **ANTs (Rigid+Affine)**: a real second
  `antsRegistration transform="a"` run at the MRSI→T1w stage (new
  registration compute, 2 subjects × 2 targets), composed with the
  already-correct Rigid+Affine T1w→MNI transform (reused, no recompute
  needed there). Finding, now based on a genuine Rigid+Affine
  configuration: ANTs (Rigid+Affine) is the **second-leakiest** of all
  four configurations: 4.30% signal mass leakage at 3T and 4.73% at 7T,
  roughly 11-12× worse than the default ANTs (Rigid+SyN) pipeline, worse
  than FSL FLIRT-only at both field strengths, and at 7T even worse than
  FSL FLIRT+FNIRT. Adding a real affine correction at this stage
  increased leakage relative to rigid-only, a genuinely unexpected
  result flagged explicitly as untested territory for mrsiprep's own
  default configuration (which never uses affine at this stage without
  immediately following it with SyN), not a recommendation for using it.
  `docs/vba_benchmark.md`'s own, differently-scoped "ANTs (no SyN)"
  comparison (Rigid-only at MRSI→T1w, reusing existing transforms, no
  new registration compute) is unaffected by this change and now
  cross-references this page to avoid the two configurations being
  conflated.
- Added **ANTs (no SyN)** as a fourth registration configuration to the
  Registration Frameworks benchmark (`docs/benchmarks.md`), reusing the
  already-computed ANTs (SyN) run's linear-stage transforms with the
  deformable warp dropped, no registration recompute. Also corrected a
  pre-existing error in that page's transform-stage table and prose:
  mrsiprep's default MRSI→T1w ANTs transform (`antsRegistrationSyN[sr]`)
  is **Rigid + SyN with no separate Affine stage**, not "rigid+affine+SyN"
  as previously described; the T1w→MNI stage (`[s]`) is the one that
  genuinely runs the full Rigid+Affine+SyN pipeline. The same correction
  was applied to `docs/vba_benchmark.md`, where the fourth backend added
  in an earlier release was likewise mislabeled "ANTs (rigid+affine
  only)", both pages now consistently use **ANTs (SyN)** / **ANTs (no
  SyN)**, with an explicit note on what "no SyN" means at each stage.
  Finding: unlike the VBA benchmark (where dropping SyN never clearly
  hurt, and sometimes helped, focal-signal detection), **the deformable
  SyN stage does real, measurable work for MNI-space leakage**: ANTs (no
  SyN) leaks roughly 10× more signal mass than full ANTs (SyN) at 3T
  (3.3% vs. 0.34%) and roughly 5× more at 7T (2.2% vs. 0.44%), even
  falling behind FSL FLIRT-only at 3T. ANTs (no SyN)'s registration-only
  runtime (not a full `mni-norm` run) is well under a minute at either
  field strength, reported with an explicit caveat that it isn't a
  like-for-like comparison to the other backends' full-pipeline
  runtimes.
- Extended the medial-vs-peripheral cortex follow-up
  (`docs/vba_benchmark.md`) with a third, independent CrPCr injection
  site: a bilateral deep white-matter sphere pair (~13mm radius,
  centrum semiovale, intersected with SynthSeg's own WM label so the
  injection never spills into gray matter or CSF; no finer WM
  sub-parcellation is available from this pipeline, so a size-matched
  sphere is the closest fair-volume analogue to the two cortical
  targets). All three regions (medial GM, peripheral GM, deep WM) are
  injected simultaneously in the same CrPCr channel and reported per
  region. Finding: **deep WM has the highest ROC-AUC of all three
  regions for every backend** (0.84-0.97, vs. Precuneus's 0.77-0.86 and
  Postcentral's 0.52-0.60), but its Dice (0.05-0.06) is far below
  Precuneus's (0.32-0.42): strong group-level statistical separation
  without tight spatial precision, a materially different failure mode
  than Postcentral's near-total absence of signal. Also documents a
  pre-existing, unrelated ~700-voxel false-positive cluster (present
  before this follow-up existed, near posterior cingulate/periventricular
  CSF) that was inflating Hausdorff distance for every region; boundary
  distances are now restricted to detected voxels within 20mm of each
  region's own ground truth to avoid a single distant unrelated cluster
  dominating the metric (Dice/ROC-AUC/PR-AUC are unaffected and remain
  unrestricted).
- Added a **medial vs. peripheral cortex** follow-up to the Voxel-Based
  Detection Benchmark (`docs/vba_benchmark.md`), for CrPCr only. Injects
  a second, independent GM-only cluster, bilateral **postcentral gyrus**
  (primary somatosensory cortex, lateral convexity), alongside the
  existing medial Precuneus injection, in the same CrPCr channel, using
  the same per-subject bump amplitude. Reports Dice/ROC-AUC/PR-AUC/
  boundary-distance separately per region across all four registration
  configurations. Finding: **no backend detects the peripheral cluster
  at `alpha=0.05`** (Dice 0.000 everywhere, ROC-AUC 0.52-0.60, barely
  above chance), while the medial Precuneus injection is detected
  normally by every backend (Dice 0.32-0.43). Group-level statistics on
  the merged signal show a comparable mean group difference at both
  sites, but more than 2x higher inter-subject variability at the
  peripheral site (SD 138.3 vs. 62.5): the direct, measurable signature
  of registration/inter-subject-alignment accuracy being worse for a
  superficial gyrus than a deeper medial structure, independent of which
  of the four registration configurations is used.
- Added a fourth registration configuration, **ANTs (rigid+affine
  only)**, throughout the Voxel-Based Detection Benchmark
  (`docs/vba_benchmark.md`): both the original AAL-parcel comparison
  (CrPCr/Precuneus, GluGln/Thalamus) and the GM-precise boundary-tracking
  follow-up. It reuses the same MRSI→T1w/T1w→MNI registrations already
  computed for the full ANTs (rigid+affine+SyN) run: `antsRegistration`
  always writes the affine stage to its own independent transform file
  regardless of a later SyN stage, so the deformable warp can simply be
  dropped from the resampling chain with no registration recompute.
  Consistent finding across both metabolites and both ground-truth
  granularities: **ANTs affine-only matches or exceeds full ANTs SyN on
  every metric** (ROC-AUC, PR-AUC, Dice, boundary distance): the
  deformable stage does not clearly improve focal, planted-signal VBA
  detection, and on the GM-precise Precuneus target affine-only is the
  best-performing backend overall (Dice 0.432 vs. SyN's 0.341, mean
  boundary distance 4.32mm vs. 5.47mm). Also fixes an unanchored-curve
  gap in the ROC/PR comparison figure (the plotted curves now reach the
  same endpoint anchors already used internally by the AUC calculation).
- Added a **GM-precise boundary-tracking follow-up** to the Voxel-Based
  Detection Benchmark (`docs/vba_benchmark.md`), for CrPCr/Precuneus
  only. The original CrPCr injection used the raw AAL Precuneus parcel,
  which is only ~62% gray matter in native T1w space and sweeps into
  adjacent white matter; this follow-up switches the injection's region
  *source* to `mri_synthseg --parc`'s own DKT cortical labels
  (`ctx-lh-precuneus`/`ctx-rh-precuneus`), which are inherently
  gray-matter-only and convoluted, giving a harder, more anatomically
  realistic detection target. Ground truth for the comparison is a
  SynthSeg segmentation of the MNI152 template itself (not a
  population union across subjects, which was found to smooth back out
  into an AAL-like blob under inter-subject registration variance).
  Adds a new boundary-distance metric (mean surface distance +
  Hausdorff distance, `experiments/compare_ground_truth_boundary.py`)
  alongside the existing Dice/ROC-AUC/PR-AUC, to directly measure
  boundary-tracking accuracy rather than just bulk overlap. ANTs tracks
  the true GM boundary most closely (5.47mm mean surface distance),
  FSL FLIRT-only close behind (6.46mm); FSL FLIRT+FNIRT's Dice
  collapses (0.017) despite having the highest ROC-AUC of the three,
  with boundary distance roughly 3x worse (17.94mm), indicating its
  warp retains discriminative signal but doesn't spatially anchor it to
  the correct convoluted cortical shape.
- Added **cluster-size-aware spike filtering**: `get_spike_mask()` now
  only median-repairs/biharmonic-inpaints a connected cluster of
  spike-thresholded voxels when its size is at or below
  `--spike-max-cluster-voxels` (new flag; default auto-derived from the
  MRSI acquisition's native voxel size: 6 voxels at ~5.0mm/3T-like
  resolution, 9 voxels at ~3.4mm/7T-like resolution). Previously every
  voxel above the `--spikepc` percentile threshold was filtered
  regardless of how large or spatially coherent its cluster was, which
  could remove genuine focal signal (a real, spatially uniform metabolic
  abnormality reads identically to a spike artifact under a flat
  per-voxel threshold). The default cutoffs were derived from a real
  spike-cluster-size survey: the 90th-percentile connected-cluster size
  across 1075 3T metabolite maps (BioPsych-Project + Mindfulness-Project)
  and 445 7T metabolite maps (22q11-Project).
- Added a new **Voxel-Based Detection Benchmark** page
  (`docs/vba_benchmark.md`), validating whether MRSIPrep's three
  registration backends (ANTs, FSL FLIRT-only, FSL FLIRT+FNIRT) can
  recover a known, deliberately-injected metabolic abnormality via
  `randomise` VBA, using the cluster-size-aware spike filter above. ANTs
  has the best detection power on both tested metabolites (CrPCr/
  Precuneus, GluGln/Thalamus); FSL FLIRT+FNIRT is competitive with ANTs
  on CrPCr but collapses to near-chance on GluGln/Thalamus, consistent
  with FNIRT's nonlinear warp mattering most for small deep structures.
- Expanded the `mrsiprep.workflows.*` entry-point docstrings (all
  `run_*_workflow` functions, `prepare_anatomical`,
  `segment_t1_fuzzy_cmeans`, `create_brain_csf_t1`,
  `collect_recordings`, and their `*Result` dataclasses) from one-line
  summaries to full parameter/return/raises documentation, so the API
  Reference page (below) matches fMRIPrep's depth instead of showing
  mostly bare signatures.
- Added an fMRIPrep-style **API Reference** page (`docs/api.md`), built
  with Sphinx `autodoc`/`autosummary` over `mrsiprep.workflows.*`,
  `mrsiprep.registration.*`, `mrsiprep.interfaces.*`, `mrsiprep.mrsi.*`,
  `mrsiprep.tissue.*`, `mrsiprep.parcellation.*`/`mrsiprep.connectivity.*`,
  and `mrsiprep.io.*`: for anyone calling mrsiprep's pipeline stages
  directly from Python (`import mrsiprep`) rather than through the CLI.
  Added short docstrings to previously-undocumented top-level entry
  points (`run_participant_workflow`, `run_mrsi_workflow`,
  `run_tissue_workflow`, `run_parcellation_workflow`,
  `run_connectivity_workflow`, `prepare_anatomical`, and their
  `*Result` dataclasses) so the generated pages are useful rather than
  bare signatures. The docs build now installs the full scientific stack
  (numpy/scipy/nibabel/nilearn/nipype/etc., no `antspyx`, which mrsiprep
  never imports at module level) via `docs/requirements.txt`, on top of
  the existing dependency-light CLI-reference build.
- Reran the `--nthreads` scaling runtime benchmark (3T/7T, 8/12/16/32
  threads) with all 8 runs executed strictly sequentially and in
  isolation, to rule out cross-run resource contention affecting the
  timings (a prior run showed slightly more thread-count variation, run
  under less controlled conditions). Under isolation, runtime is
  essentially flat across the whole thread range at both field strengths
  (3T: 300-318s, ~6% spread; 7T: 1227-1235s, under 1% spread), confirming
  more than ~8 threads per subject gives negligible benefit. See
  `docs/benchmarks.md`.
- Added a transform-type table to the Registration Frameworks benchmark,
  documenting exactly what runs at the MRSI→T1w and T1w→MNI stages for
  each of the three compared configurations (ANTs rigid+affine+SyN vs.
  affine+SyN; FSL FLIRT-only affine; FSL FLIRT+FNIRT affine+deformable
  for MRSI→T1w only, since `--fsl-deformable` does not affect the
  T1w→MNI stage, which stays FLIRT affine-only for both FSL variants).
  See `docs/benchmarks.md`.
- Replaced the Registration Frameworks benchmark's mask-based "outside
  brain" voxel-count metric with a **signal-weighted leakage** metric
  (fraction of resampled CrPCr signal *mass*, not raw voxel count, falling
  outside the reference brain mask). The mask-based metric, while an
  improvement over its own predecessor, over-penalized FSL FLIRT+FNIRT
  specifically: nearest-neighbor-resampling a binary coverage mask
  through FNIRT's nonlinear warp locally dilates the mask's footprint
  independent of true registration accuracy. Weighting by actual signal
  magnitude removes this artifact; under the corrected metric, ANTs has
  the least leakage at both field strengths, followed by FSL FLIRT-only,
  with FSL FLIRT+FNIRT leaking the most signal mass of the three, the
  opposite ranking of FNIRT vs. FLIRT-only that the mask-based metric had
  shown at 7T. See `docs/benchmarks.md`.
- Corrected the Registration Frameworks benchmark's "outside brain mask"
  metric: it now resamples the native-resolution MRSI acquisition
  brainmask with nearest-neighbor interpolation and requires CRLB ≤ 20
  (mrsiprep's own `--crlb-max` default) rather than treating any nonzero
  resampled signal as "covered": the previous signal-based metric
  overstated leakage by counting linear/spline interpolation smear at the
  brain boundary as real coverage. Also added a wall-clock runtime
  comparison (ANTs vs. FSL FLIRT vs. FSL FLIRT+FNIRT, 3T vs. 7T) to the
  same benchmark section, showing FNIRT's substantial extra cost
  (especially at 7T: ~53 min vs. ~27 min for ANTs vs. ~11 min for
  FLIRT-only). See `docs/benchmarks.md`.
- Added an FNIRT deformable stage to the FSL registration backend for
  MRSI→T1w (`--fsl-deformable`, **on by default** when
  `--registration-backend fsl` is selected; `--no-fsl-deformable` reverts
  to FLIRT-only), plus `--fsl-fnirt-warpres` (auto-computed from the MRSI
  reference's own native voxel size when unset) and `--fsl-fnirt-lambda`.
  Also fixed FLIRT's own defaults for this pipeline
  (`--fsl-cost` now `corratio`, seeded from the image's qform/sform frame
  with `-nosearch`): FLIRT's previous defaults (`mutualinfo`, unrestricted
  search) were found to reliably diverge on the small, low-contrast MRSI
  reference maps used here. `registration_t1_target=brain-csf` is now
  accepted under `--mode mni-norm` too (previously restricted to `brain`/
  `raw` with no technical justification: SynthSeg parcellation always
  parcellates the raw T1w directly, independent of the registration
  target). See `experiments/registration_backend_benchmark.py` for the
  validation comparing backends and targets on real 3T/7T subjects.
- Split `--longitudinal` subject-template normalization out of "MNI
  Normalization Usage" into its own
  [Longitudinal (Subject-Template) Normalization](usage_longitudinal.md)
  page, alongside `mni-norm`/`parc-con`, with the full algorithm (subject
  template construction, template→MNI registration, per-session transform
  composition), execution order/caching behavior, and derivative layout.
- Added `--mode midas`: a MIDAS-faithful processing pipeline (Maudsley et al.
  2006) using fuzzy c-means tissue segmentation, PSF-convolved tissue
  fractions, rigid MRSI→T1 registration, and per-parcel Eq. 4 pure-GM/pure-WM
  regression in place of PETPVC voxelwise partial-volume correction. Always
  uses SynthSeg parcellation and its own fuzzy c-means segmentation
  (`--tissue-backend` is ignored in this mode).
- Added an FSL registration backend (`--registration-backend fsl` /
  `flirt-fnirt`) as an alternative to the default ANTs backend: FLIRT affine
  registration for both MRSI→T1w and T1w→MNI (no deformable/FNIRT stage).
  New flags `--fsl-mrsi-to-t1-dof`, `--fsl-mrsi-to-t1-init`,
  `--fsl-t1-to-mni-dof`, `--fsl-cost` configure it; `--ants-mrsi-to-t1-transform`
  and `--ants-t1-to-mni-transform` expose the equivalent ANTs transform
  presets (unchanged defaults). `--longitudinal` currently requires the ANTs
  backend. Docker CPU image now keeps the full FSL tree (FLIRT/FNIRT need
  their schedule/configuration data, not just FAST's binary).
- Failed-recording console output no longer dumps the full exception text
  and traceback at `--verbose 2` (some failures, e.g. a `recon-all`/Chimera
  subprocess error, embed hundreds of lines of captured subprocess stdout in
  their exception message). Console now shows a one-line summary at every
  verbosity level and the full traceback only at `--verbose 3`; the
  per-recording logbook (`sub-*/ses-*/logs/*_desc-mrsiprep_log.txt`) always
  gets the full exception text and traceback regardless of `--verbose`, so
  nothing is lost. Added `Debug.exception()` for this.
- **Breaking:** `--metabolites` and `--ref-met` are now required, with no
  defaults. `--b0` (and the field-strength-dependent default metabolite
  lists it selected between) has been removed entirely: there is no
  implicit metabolite list; always pass `--metabolites` explicitly as a
  comma-separated string, e.g. `--metabolites CrPCr,GluGln,GPCPCh,NAANAAG,Ins`
  (previously space-separated). `--ref-met` (e.g. `CrPCr`) must likewise
  always be specified; it no longer defaults to `CrPCr`.
- Aligned the CLI more closely with fMRIPrep's conventions: added
  `--bids-filter-file` (JSON entity filters to force a specific T1w
  acquisition/run when a session has more than one candidate; only the
  `"t1w"` key is currently supported), a `-w` short alias for `--work-dir`,
  and `--stop-on-first-crash` (abort the whole run on the first recording
  failure instead of logging it and continuing). Renamed several `--help`
  argument-group titles to match fMRIPrep's section names where a reasonable
  analogue exists (e.g. "subject/session selection" →
  "Options for filtering BIDS queries"); groups with no fMRIPrep equivalent
  (quality thresholds, parcellation, connectivity, overwrite/recompute) keep
  their existing names. Cosmetic/additive only. No existing flag was
  renamed or removed.
- Added `--longitudinal` subject-template normalization: for multi-session
  subjects, builds one unbiased ANTs template across sessions
  (`antsMultivariateTemplateConstruction2.sh`) and registers it to MNI once
  (`antsRegistrationSyN.sh -t s`), composing (session→template)+
  (template→MNI) for each session's final MNI-space maps instead of
  registering every session directly. This completes the previously dead
  `t1-template`/`template-mni` (`ses-all`) naming convention and preflight
  columns that had been stubbed but unimplemented, replacing the dead
  `--proc-mnilong` flag. No-op for single-session subjects. Requires
  `antsMultivariateTemplateConstruction2.sh`, `antsAI`,
  `AverageAffineTransform`, `AverageAffineTransformNoRigid`, `AverageImages`,
  `ImageMath`, `MultiplyImages`, `ImageSetStatistics`, and `MeasureMinMaxMean`
  on `$PATH`; added to the Docker CPU image's ANTs prune allowlist (the last
  two were only caught by a full real end-to-end `--longitudinal` run, which
  ran template construction to completion across all 4 iterations before
  failing at the final "MeasureMinMaxMean: command not found").
- Fixed broken ANTs CLI fallback: `antsRegistrationSyN.sh` calls `PrintHeader`
  internally for image header inspection, but the previous Docker pruning pass
  only kept the four binaries mrsiprep directly invokes and missed it,
  causing `PrintHeader: command not found` and registration failures during
  Chimera parcellation (confirmed by exhaustive grepping of all ANTs binary
  names against the script). Added `PrintHeader` to the kept set and updated
  the prune script with a comment documenting the complete verified dependency
  list.

## Unreleased (previous)

- Fixed Chimera parcellation: corrected the FreeSurfer subject-ID/output-path
  conventions, pinned `clabtoolkit==0.4.2` for compatibility with
  `chimera-brainparcellation>=0.3.1`, forced Chimera to run single-threaded
  (its own `--nthreads>1` path silently drops errors and unfinished work),
  and worked around Chimera's `--force` flag being a silent no-op upstream
  by deleting stale output ourselves when `--overwrite` is set.
- Added live progress milestones for Chimera's otherwise-silent 10-20+
  minute single-threaded run, shown at `--verbose 2` and above.
- Fixed `--overwrite` not being honored before reusing cached Chimera
  parcellation output.
- Added `--connectivity-exclude-parcels` and `--connectivity-max-parcel-id`
  to filter parcels out of the connectivity matrix by name substring or
  label ID.
- Widened and extended the `--validate-only` preflight table with CRLB/SNR/
  FWHM quality-map columns and a FreeSurfer reuse-status column; removed
  the unimplemented longitudinal-template columns.
- Refactored the participant workflow's per-subject orchestration into
  named step functions, consolidated subprocess-handling across ANTs/
  FreeSurfer/FSL/Chimera interfaces into a shared helper, and grouped the
  CLI's ~50 arguments into semantic `--help` sections (no behavior change).
- Trimmed the Docker image: pruned `/opt/ants` to only the binaries
  MRSIPrep actually calls (~2.6GB → ~100MB).
- Migrated documentation to Sphinx + Read the Docs theme with a
  Home/Installation/Usage split, and added a Publications section.

## 0.1.0

- Initial MRSIPrep package scaffold.
- Ported preprocessing, BIDS import, registration, tissue, parcellation, and connectivity foundations from MRSI-Metabolic-Connectome.
