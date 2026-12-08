# MRSIPrep

MRSIPrep preprocesses **already-quantified whole-brain MRSI maps**. It runs
as a Docker BIDS App and produces registered metabolite maps, regional
profiles, quality-control reports, and machine-readable provenance for
downstream analyses.

<video id="pipeline-video" controls preload="metadata" width="100%">
  <source src="mrsiprep_pipeline.mp4" type="video/mp4">
  Your browser cannot play this video. <a href="mrsiprep_pipeline.mp4">Download the MRSIPrep pipeline overview (MP4, 26 MB)</a>.
</video>

Documentation for MRSIPrep **{{ release }}**.

[![e2e full pipeline](https://img.shields.io/github/actions/workflow/status/MRSI-Psychosis-UP/MRSIPrep/e2e-full-pipeline.yml?label=e2e%20full%20pipeline&color=success)](https://github.com/MRSI-Psychosis-UP/MRSIPrep/actions/workflows/e2e-full-pipeline.yml)
[![codecov](https://codecov.io/gh/MRSI-Psychosis-UP/MRSIPrep/branch/main/graph/badge.svg)](https://codecov.io/gh/MRSI-Psychosis-UP/MRSIPrep)
[![docs](https://app.readthedocs.org/projects/mrsiprep/badge/?version=stable)](https://mrsiprep.readthedocs.io/en/stable/)
[![Codacy Badge](https://app.codacy.com/project/badge/Grade/55f24973247f41bbb27885f6b6375389)](https://app.codacy.com/gh/MRSI-Psychosis-UP/MRSIPrep/dashboard?utm_source=gh&utm_medium=referral&utm_content=&utm_campaign=Badge_grade)
[![test dataset doi](https://img.shields.io/badge/test%20dataset%20doi-10.5281%2Fzenodo.21477047-blue)](https://doi.org/10.5281/zenodo.21477047)
[![docker](https://img.shields.io/badge/docker-mrsiup%2Fmrsiprep-blue?logo=docker&logoColor=white)](https://hub.docker.com/r/mrsiup/mrsiprep)
[![pypi](https://img.shields.io/pypi/v/mrsiprep?logo=pypi&logoColor=white)](https://pypi.org/project/mrsiprep/)
[![license](https://img.shields.io/badge/license-academic--non--commercial-lightgrey)](https://github.com/MRSI-Psychosis-UP/MRSIPrep/blob/main/LICENSE)

## Start here

1. [Install MRSIPrep and the Command builder](installation.md).
2. [Prepare your inputs](inputs.md), or use the public synthetic dataset.
3. [Run your first subject](usage_basic.md).
4. [Inspect the outputs and QC report](outputs.md) before starting an analysis.

MRSIPrep starts from NIfTI metabolite and quality maps plus a T1w anatomical
image. Spectral reconstruction and quantification happen upstream. Read
[Limitations and scope](limitations.md) to check whether the pipeline fits
your acquisition and scientific question.

## Command builder

Configure your run with the **Command builder**, a local browser form for
selecting inputs, metabolites, and processing settings. It generates a
`mrsiprep-docker` command for you to copy into a terminal and run.

[Install and launch the Command builder](installation.md#option-a-command-builder-recommended)
to get started. Installation also covers using the wrapper directly or
running plain Docker commands.

![MRSIPrep pipeline schematic](figures/pipeline_schematic.png)

## Choose a workflow

All three parcellation modes share preprocessing, registration, regional
extraction, and report generation. Connectivity matrices are an optional
addition with `--write-connectivity`.

| Parcellation | Use | Additional requirements |
|---|---|---|
| `synthseg` (default) | Anatomical labels, regional profiles, and parcelwise QC | No `recon-all` or FreeSurfer licence |
| `atlas` | Bundled or custom MNI-space atlases | Atlas and label table for a custom atlas |
| `chimera` | Multi-atlas cortical/subcortical parcellations | `recon-all` and a FreeSurfer licence |

See [Parcellation, profiles, and connectivity](usage_parcellation.md) for
examples. Tissue processing, output spaces, and experimental corrections
are configured separately.

## Find the right guide

| Task | Read |
|---|---|
| Choose settings or reproduce a published configuration | [Configuration and presets](configuration.md) |
| Understand algorithms and processing assumptions | [Processing methods](methods.md) |
| Assess runtime and validation evidence | [Validation overview](validation.md) |
| Look up a flag or file format | [CLI reference](cli_reference.md) and [Derivative formats](data_reference.md) |
| Diagnose a failed or unexpected run | [Troubleshooting](troubleshooting.md) |
| Extend the pipeline | [Architecture](architecture.md) and [Extending MRSIPrep](extending.md) |

For background, dependencies, and licensing, see [About MRSIPrep](about.md).
For research use, see [How to cite](citing.md).

## Validated acquisitions

MRSIPrep accepts any acquisition delivered as NIfTI metabolite and quality
maps. The table shows where it has been validated, in the MRSIPrep preprint
([Lucchetti et al., 2026](https://doi.org/10.64898/2026.09.11.750896)), and
which acquisitions have not been tested yet. All validated cohorts were
acquired on Siemens scanners and quantified with LCModel.

| Acquisition | Field | Scanner (site) | Cohort (n) | Status | Reference |
|---|---|---|---|---|---|
| 3D Cartesian CS-SENSE ¹H-FID-MRSI | 3 T | Siemens Prisma Fit (Lausanne) | Lausanne3T-FID (12) | Validated | Klauser et al., 2022, *NMR in Biomedicine*, [doi:10.1002/nbm.4615](https://doi.org/10.1002/nbm.4615) |
| 3D Cartesian CS-SENSE ¹H-FID-MRSI | 3 T | Siemens TrioTim (Geneva) | Geneva3T-FID (59) | Validated | Klauser et al., 2022 |
| 3D ECCENTRIC ¹H-FID-MRSI | 3 T | Siemens Prisma Fit (Lausanne) | Lausanne3T-ECCENTRIC (15) | Validated | Klauser et al., 2024, *Imaging Neuroscience*, [doi:10.1162/imag_a_00313](https://doi.org/10.1162/imag_a_00313) |
| 3D ECCENTRIC ¹H-FID-MRSI | 7 T | Siemens Terra.X (Geneva) | Geneva7T-ECCENTRIC (26) | Validated | Klauser et al., 2024 |
| 3D concentric-ring FID-MRSI (CRT-FID-MRSI) | 7 T | Siemens MAGNETOM 7 T (Vienna) | Vienna7T-FID (5, [public data](https://doi.org/10.5281/zenodo.4382176)) | Validated | Hangel et al., 2021, *NMR in Biomedicine*, [doi:10.1002/nbm.4596](https://doi.org/10.1002/nbm.4596) |
| Echo-planar spectroscopic imaging (EPSI), e.g. the MIDAS whole-brain protocol | — | — | — | Not yet validated | Maudsley et al., 2009, *Magn Reson Med*, [doi:10.1002/mrm.21875](https://doi.org/10.1002/mrm.21875); Posse et al., 2013, *J Magn Reson Imaging*, [doi:10.1002/jmri.23945](https://doi.org/10.1002/jmri.23945) |
| SPICE (subspace-based MRSI) | — | — | — | Not yet validated | Lam et al., 2016, *Magn Reson Med*, [doi:10.1002/mrm.26460](https://doi.org/10.1002/mrm.26460); Li et al., 2026, *Nature*, [doi:10.1038/s41586-026-10475-x](https://doi.org/10.1038/s41586-026-10475-x) |
| Spiral MRSI | — | — | — | Not yet validated | Esmaeili et al., 2021, *J Magn Reson Imaging*, [doi:10.1002/jmri.27437](https://doi.org/10.1002/jmri.27437) |
| Any sequence on GE or Philips scanners | — | GE, Philips | — | Not yet validated | — |
| Any sequence quantified with FSL-MRS or Osprey | — | — | — | Not yet validated | — |
| Non-proton nuclei (³¹P, ²H), which ship without curated quality thresholds | — | — | — | Not yet validated | — |

Here, validated means the full pipeline ran and regional profiles
replicated across cohorts ([Cross-site/sequence profiles](cross_sequence_benchmark.md)).
It does not establish agreement of absolute concentrations across scanners.
Acquisition parameters for the validated cohorts are in Supplementary
Table S1 of the preprint.

If you run MRSIPrep on an acquisition that is not yet validated, please
[open an issue](https://github.com/MRSI-Psychosis-UP/MRSIPrep/issues) with
your `mrsinmrs.json` so it can be added here.

```{toctree}
:maxdepth: 1
:caption: Getting started
:hidden:

installation
inputs
usage_basic
outputs
```

```{toctree}
:maxdepth: 1
:caption: User guide
:hidden:

configuration
processing
usage_normalization
usage_parcellation
usage_longitudinal
running
mrsinmrs
other_input_derivatives
future_development
notebooks/README
```

```{toctree}
:maxdepth: 1
:caption: Methods and validation
:hidden:

methods
validation
benchmarks
registration_benchmark
vba_benchmark
cross_sequence_benchmark
```

```{toctree}
:maxdepth: 1
:caption: Reference
:hidden:

cli_reference
data_reference
```

```{toctree}
:maxdepth: 1
:caption: Developers
:hidden:

architecture
contributing
extending
api
```

```{toctree}
:maxdepth: 1
:caption: Project and support
:hidden:

troubleshooting
limitations
citing
about
changelog
```
