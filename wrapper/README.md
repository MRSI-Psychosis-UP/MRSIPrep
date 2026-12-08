# The *MRSIPrep* on Docker wrapper

MRSIPrep is distributed as a Docker image; there is no supported host
installation of the pipeline itself. This is a lightweight, dependency-free
Python wrapper that builds and runs
the appropriate `docker run` command using the normal MRSIPrep BIDS App
syntax. Docker must be installed and running (check with `docker info`).

## Install

```bash
pip install mrsiprep-docker
mrsiprep-docker --help
```

`pip` installs the Python wrapper. If the container image is missing,
`--help` offers to download it; accepting runs `docker pull mrsiup/mrsiprep:cpu`.
Processing commands pull a missing image automatically. Docker itself must
already be installed and running.

To download the image directly:

```bash
docker pull mrsiup/mrsiprep:cpu
```

To update an already-installed image to the latest published version:

```bash
mrsiprep-docker --update
```

This is equivalent to `docker pull mrsiup/mrsiprep:cpu` (or whichever
`--image` you pass) and exits immediately afterward -- it never touches
`bids_dir`/`output_dir` and does not process anything.

## Use

```bash
mrsiprep-docker /path/to/bids /path/to/derivatives participant \
  --participant-label S001 --session-label V1 \
  --nthreads 8 \
  --fs-license-file /path/to/freesurfer/license.txt
```

This generates and runs the equivalent of:

```bash
docker run --rm -it -u "$(id -u):$(id -g)" \
  -e TZ="$(cat /etc/timezone)" \
  -v /path/to/freesurfer/license.txt:/opt/freesurfer/license.txt:ro \
  -e FS_LICENSE=/opt/freesurfer/license.txt \
  -v /path/to/bids:/data:ro \
  -v /path/to/derivatives:/out \
  mrsiup/mrsiprep:cpu \
  /data /out participant \
  --participant-label S001 --session-label V1 \
  --nthreads 8
```

All ordinary `mrsiprep` arguments (`--participant-label`,
`--tissue-backend`, `--parcellation-mode`, `--nucleus`, `--nproc`,
`--verbose`, ...) are
passed straight through to the container unchanged. The wrapper only
special-cases the few options that need a bind mount or an environment
variable: `--fs-license-file`, `--fs-subjects-dir`, `--work-dir`,
`--participants`, `--mrsinmrs-file`, `--mrsi-input-dir`, and `--t1` when it
names a file.

`--mrsi-input-dir` accepts a host project root containing
`derivatives/mrsi-<space>/`, the `derivatives` folder, or a
`derivatives/mrsi-<space>` data folder directly. The wrapper preserves that
layout inside the container and mounts only the selected folder read-only.

`--t1` may name a T1w file or a TSV/CSV table of T1w paths/patterns per
subject/session. Give host paths: a file inside `bids_dir` is passed as its
`/data/...` path, any other file is mounted read-only, and a table is copied
with its absolute host paths rewritten the same way (the copy is deleted
when the container exits). Filename patterns pass through unchanged.

Acquisition metadata is required. By default, place `mrsinmrs.json` at
`<bids_dir>/derivatives/mrsi-orig/`. For a custom file, pass
`--mrsinmrs-file /host/path/to/acquisition_metadata.json`; the wrapper
mounts it read-only and forwards its container path. A missing selected
file causes the run to fail with instructions for supplying it.

`-u "$(id -u):$(id -g)"` (the default; override with `-u`/`--user`) plus the
container's own permission-fixing entrypoint means output files are owned by
the invoking user, not root. `-e TZ=...` (skip with `--no-tz`) keeps console
and logbook timestamps in sync with the host clock.

The container's RAM is capped at 75% of host memory by default
(`docker run --memory`), so a run that exhausts memory is killed inside the
container instead of the host killing your desktop applications. Override
with `--memory 32g`, or disable with `--memory none`.

See the main repository's documentation for the full MRSIPrep CLI reference:
https://mrsiprep.readthedocs.io/
