#!/usr/bin/env python
"""
The *MRSIPrep* on Docker wrapper

A lightweight, dependency-free Python wrapper that builds and runs the
``docker run ...`` command for MRSIPrep. Docker must be installed and running (check with
``docker info``). Native ``mrsiprep`` arguments are passed straight through;
this wrapper only adds a handful of Docker-specific conveniences:

- translates ``bids_dir``/``output_dir``/``--fs-subjects-dir``/``--work-dir``
  into bind mounts,
- mounts ``--fs-license-file`` and sets ``FS_LICENSE``,
- passes the host timezone through (``-e TZ=...``) so container timestamps
  match the host clock,
- makes a ``--t1`` file, or a ``--t1`` table and the host T1w paths it lists,
  visible in the container,
- offers to pull the image if it isn't present locally,
- forwards HOST_UID/HOST_GID so output files land owned by the invoking user
  (see docker/entrypoint.sh in the main repository).
"""

from __future__ import annotations

import argparse
import csv
import os
import shutil
import subprocess  # nosec B404 -- all calls below use list args with no shell=True
import sys
import tempfile
from pathlib import Path

from . import __version__

__bugreports__ = "https://github.com/MRSI-Psychosis-UP/MRSIPrep/issues"

MISSING = """
Image '{}' is missing
Would you like to download? [Y/n] """


DEFAULT_MEMORY_FRACTION = 0.75

T1_TABLE_SUFFIXES = (".tsv", ".csv")


def _container_file(host_file: str, bids_dir: str, command: list[str]) -> str:
    """Where an existing host file is seen in the container: under /data when it is
    inside bids_dir, otherwise through its own read-only mount."""
    host_path = Path(host_file).resolve()
    if bids_dir:
        try:
            return str(Path("/data") / host_path.relative_to(Path(bids_dir).resolve()))
        except ValueError:
            pass
    target = f"/t1w/{sum(':/t1w/' in arg for arg in command)}/{host_path.name}"
    command.extend(["-v", f"{host_path}:{target}:ro"])
    return target


def _container_t1_value(value: str, bids_dir: str, command: list[str], is_file) -> str:
    """Comma-separated --t1 parts with host file paths swapped for container paths."""
    parts = [part.strip() for part in value.split(",")]
    if not any(is_file(part) for part in parts):
        return value
    return ",".join(_container_file(part, bids_dir, command) if is_file(part) else part for part in parts)


def translate_t1_selector(value: str, bids_dir: str, command: list[str]) -> tuple[str, str | None]:
    """--t1 as the container must see it, adding the bind mounts it needs to `command`.

    Patterns pass through. Host T1w paths are mapped under /data or mounted.
    A TSV/CSV table is copied with its absolute host paths translated the same
    way, and the copy is mounted. Returns the new value and a temporary folder
    to delete after the run (None if nothing was written).
    """
    table = Path(value).expanduser()
    if table.suffix.lower() in T1_TABLE_SUFFIXES and table.is_file():
        delimiter = "\t" if table.suffix.lower() == ".tsv" else ","
        with table.open(newline="") as handle:
            rows = list(csv.reader(handle, delimiter=delimiter))
        absolute_file = lambda part: Path(part).is_absolute() and Path(part).is_file()  # noqa: E731
        rows = [[_container_t1_value(cell, bids_dir, command, absolute_file) for cell in row] for row in rows]
        temp_dir = tempfile.mkdtemp(prefix="mrsiprep-t1-")
        copy = Path(temp_dir) / f"t1{table.suffix.lower()}"
        with copy.open("w", newline="") as handle:
            csv.writer(handle, delimiter=delimiter).writerows(rows)
        target = f"/tmp/t1{table.suffix.lower()}"  # nosec B108 -- path inside the container's mount namespace
        command.extend(["-v", f"{copy}:{target}:ro"])
        return target, temp_dir
    return _container_t1_value(value, bids_dir, command, lambda part: Path(part).expanduser().is_file()), None


def _t1_arg_index(args: list[str]) -> int | None:
    """Index of the --t1 value in the pass-through arguments."""
    for index, arg in enumerate(args):
        if arg == "--t1" and index + 1 < len(args):
            return index + 1
        if arg.startswith("--t1="):
            return index
    return None


def default_memory_limit() -> str | None:
    """75% of host RAM as a docker --memory value, or None if it can't be read."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                total_kib = int(line.split()[1])
                return f"{int(total_kib * DEFAULT_MEMORY_FRACTION) // 1024}m"
    except (OSError, ValueError, IndexError):
        pass
    return None


def check_docker() -> int:
    """-1 docker not found, 0 found but daemon unreachable, 1 OK."""
    try:
        # nosec B607 -- "docker" resolved via PATH by design, so the wrapper works
        # regardless of install method (apt, snap, Docker Desktop, etc.)
        ret = subprocess.run(["docker", "version"], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except OSError as exc:
        from errno import ENOENT

        if exc.errno == ENOENT:
            return -1
        raise
    if ret.stderr.startswith(b"Cannot connect to the Docker daemon."):
        return 0
    return 1


def check_image(image: str) -> bool:
    # nosec B607 -- "docker" resolved via PATH by design; image is a list element, no shell
    ret = subprocess.run(["docker", "images", "-q", image], stdout=subprocess.PIPE)
    return bool(ret.stdout)


def get_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="MRSIPrep Docker wrapper: runs mrsiprep:cpu with the usual BIDS App syntax.",
        formatter_class=argparse.RawTextHelpFormatter,
        add_help=False,
    )
    parser.add_argument("-h", "--help", action="store_true", help="show this help message")
    parser.add_argument("--version", action="store_true", help="show wrapper and image version")
    parser.add_argument("bids_dir", nargs="?", default="", help="the root folder of a BIDS dataset")
    parser.add_argument("output_dir", nargs="?", default="", help="the output derivatives directory")
    parser.add_argument("analysis_level", nargs="?", default="participant", choices=["participant"])

    g_wrap = parser.add_argument_group("Wrapper (Docker-only) options")
    g_wrap.add_argument("--image", default="mrsiup/mrsiprep:cpu", help="Docker image to use")
    g_wrap.add_argument("--update", action="store_true", help="pull the latest --image from Docker Hub, then exit (no bids_dir/output_dir needed)")
    g_wrap.add_argument("--fs-license-file", metavar="PATH", type=os.path.abspath, help="path to a FreeSurfer license.txt, mounted and exported as FS_LICENSE")
    g_wrap.add_argument("--fs-subjects-dir", metavar="PATH", type=os.path.abspath, help="existing FreeSurfer SUBJECTS_DIR to mount and reuse")
    g_wrap.add_argument("--work-dir", metavar="PATH", type=os.path.abspath, help="scratch directory, mounted at /scratch")
    g_wrap.add_argument("--participants", metavar="PATH", type=os.path.abspath, help="participants TSV/CSV, mounted read-only")
    g_wrap.add_argument("--mrsinmrs-file", metavar="PATH", type=os.path.abspath, help="custom acquisition metadata JSON on the host, mounted read-only")
    g_wrap.add_argument("--mrsi-input-dir", metavar="PATH", type=os.path.abspath, help="host project root or derivatives/mrsi-<space> folder with raw MRSI data, mounted read-only")
    g_wrap.add_argument("-u", "--user", help="run container as USER[:GROUP] instead of root (default: root, which self-chowns outputs to your user afterward)")
    g_wrap.add_argument("--no-tz", action="store_true", help="do not forward the host timezone to the container")
    g_wrap.add_argument(
        "--memory",
        metavar="LIMIT",
        default=None,
        help=(
            "container RAM limit passed to `docker run --memory` (e.g. 32g); 'none' disables it.\n"
            f"Default: {int(DEFAULT_MEMORY_FRACTION * 100)}%% of host RAM, so a runaway run is OOM-killed\n"
            "inside the container instead of taking down the desktop session."
        ),
    )
    g_wrap.add_argument("--shell", action="store_true", help="open a shell in the image instead of running mrsiprep")

    return parser


def main() -> int:
    parser = get_parser()
    opts, unknown_args = parser.parse_known_args()

    if (opts.bids_dir, opts.output_dir, opts.version, opts.help, opts.update) == ("", "", False, False, False):
        opts.help = True

    # mrsiprep's own CLI has no --version flag to query inside the container,
    # so this only ever reports the wrapper's own version and configured
    # image -- no need to touch Docker at all.
    if opts.version:
        print(f"mrsiprep-docker wrapper {__version__}")
        print(f"image: {opts.image}")
        return 0

    if opts.update:
        check = check_docker()
        if check < 1:
            if check == -1:
                print("mrsiprep-docker: could not find the docker command. Is Docker installed?")
            else:
                print("mrsiprep-docker: make sure you have permission to run 'docker' (is the daemon running?)")
            return 1
        print(f"Pulling the latest '{opts.image}'...")
        # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls,python.exec.rule-subprocess-call-array
        # nosec B603 B607 -- opts.image is a CLI argument passed as a discrete list element, never
        # through a shell; "docker" is resolved via PATH by design.
        pull = subprocess.run(["docker", "pull", opts.image])
        if pull.returncode:
            return pull.returncode
        print(f"mrsiprep-docker: '{opts.image}' is up to date.")
        return 0

    if opts.mrsinmrs_file and not opts.help and not Path(opts.mrsinmrs_file).is_file():
        print(f"mrsiprep-docker: --mrsinmrs-file does not name a readable file: {opts.mrsinmrs_file}", file=sys.stderr)
        return 2

    if opts.mrsi_input_dir and not opts.help and not Path(opts.mrsi_input_dir).is_dir():
        print(f"mrsiprep-docker: --mrsi-input-dir does not name a readable directory: {opts.mrsi_input_dir}", file=sys.stderr)
        return 2

    check = check_docker()
    if check < 1:
        if opts.help:
            parser.print_help()
        if check == -1:
            print("mrsiprep-docker: could not find the docker command. Is Docker installed?")
        else:
            print("mrsiprep-docker: make sure you have permission to run 'docker' (is the daemon running?)")
        return 1

    if not check_image(opts.image):
        resp = "Y"
        if opts.help:
            parser.print_help()
        if opts.help:
            try:
                resp = input(MISSING.format(opts.image))
            except KeyboardInterrupt:
                print()
                return 1
        if resp not in ("y", "Y", ""):
            return 0
        print("Downloading. This may take a while...")
        # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls,python.exec.rule-subprocess-call-array
        # nosec B603 B607 -- opts.image is a CLI argument passed as a discrete list element, never
        # through a shell; "docker" is resolved via PATH by design. A malicious value here can only
        # affect the invoking user's own docker pull, not escape it.
        pull = subprocess.run(["docker", "pull", opts.image])
        if pull.returncode:
            return pull.returncode

    command = ["docker", "run", "--rm"]
    if sys.stdin.isatty() and sys.stdout.isatty():
        command.append("-it")

    # The container runs as root by default and chowns the output directory
    # back to its owner afterward (see docker/entrypoint.sh); pass -u only if
    # the caller explicitly asks, matching plain `docker run` behavior.
    if opts.user:
        command.extend(["-u", opts.user])
    else:
        command.extend(["-e", f"HOST_UID={os.getuid()}", "-e", f"HOST_GID={os.getgid()}"])

    # Cap container RAM so an out-of-memory event kills MRSIPrep's own workers
    # rather than letting the host OOM killer pick desktop apps.
    memory = opts.memory if opts.memory is not None else default_memory_limit()
    if memory and memory.lower() != "none":
        command.append(f"--memory={memory}")

    if not opts.no_tz:
        tz_file = Path("/etc/timezone")
        if tz_file.exists():
            command.extend(["-e", f"TZ={tz_file.read_text().strip()}"])

    if opts.fs_license_file:
        command.extend(["-v", f"{opts.fs_license_file}:/opt/freesurfer/license.txt:ro", "-e", "FS_LICENSE=/opt/freesurfer/license.txt"])

    main_args: list[str] = []
    if opts.bids_dir:
        command.extend(["-v", f"{os.path.abspath(opts.bids_dir)}:/data:ro"])
        main_args.append("/data")
    if opts.output_dir:
        os.makedirs(opts.output_dir, exist_ok=True)
        command.extend(["-v", f"{os.path.abspath(opts.output_dir)}:/out"])
        main_args.append("/out")
    main_args.append(opts.analysis_level)

    if opts.fs_subjects_dir:
        command.extend(["-v", f"{opts.fs_subjects_dir}:/opt/subjects"])
        unknown_args.extend(["--fs-subjects-dir", "/opt/subjects"])

    if opts.work_dir:
        os.makedirs(opts.work_dir, exist_ok=True)
        command.extend(["-v", f"{opts.work_dir}:/scratch"])
        unknown_args.extend(["--work-dir", "/scratch"])

    if opts.participants:
        # nosec B108 -- /tmp/participants... is a path inside the container's mount
        # namespace (the bind-mount target), not a host-visible predictable temp file
        command.extend(["-v", f"{opts.participants}:/tmp/participants{Path(opts.participants).suffix}:ro"])
        unknown_args.extend(["--participants", f"/tmp/participants{Path(opts.participants).suffix}"])

    if opts.mrsinmrs_file:
        command.extend(["-v", f"{opts.mrsinmrs_file}:/tmp/mrsinmrs.json:ro"])
        unknown_args.extend(["--mrsinmrs-file", "/tmp/mrsinmrs.json"])

    if opts.mrsi_input_dir:
        host_dir = Path(opts.mrsi_input_dir)
        target = Path("/input-mrsi")
        # Preserve the layout when only a derivatives data folder is mounted.
        # The neutral root name also works with images whose path normalizer
        # mistakenly strips a mount named /mrsi-input down to /.
        candidate = host_dir
        while candidate.name.startswith(("sub-", "ses-")):
            candidate = candidate.parent
        if candidate.name.startswith("mrsi-") and candidate.parent.name == "derivatives":
            target /= host_dir.relative_to(candidate.parent.parent)
        elif host_dir.name == "derivatives":
            target /= "derivatives"
        command.extend(["-v", f"{host_dir}:{target}:ro"])
        unknown_args.extend(["--mrsi-input-dir", "/input-mrsi"])

    t1_temp_dir = None
    t1_index = None if opts.help else _t1_arg_index(unknown_args)
    if t1_index is not None:
        arg = unknown_args[t1_index]
        prefix = "--t1=" if arg.startswith("--t1=") else ""
        value, t1_temp_dir = translate_t1_selector(arg[len(prefix):], opts.bids_dir, command)
        unknown_args[t1_index] = prefix + value

    if opts.shell:
        command.append("--entrypoint=bash")

    command.append(opts.image)

    if opts.help:
        command.append("-h")
        # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls
        # nosec B603 -- command is a list[str] built from argparse opts, no shell=True
        target_help = subprocess.check_output(command).decode()
        print(parser.format_help())
        print("\n--- mrsiprep (inside the container) ---\n")
        print(target_help)
        return 0

    if not opts.shell:
        command.extend(main_args)
        command.extend(unknown_args)

    print("RUNNING: " + " ".join(command))
    try:
        # nosemgrep: dangerous-subprocess-use-audit,avoid-execution-of-untrusted-input-in-subprocess-calls,python.exec.rule-subprocess-call-array
        # nosec B603 -- command is a list[str] built from argparse opts, no shell=True
        ret = subprocess.run(command)
    finally:
        if t1_temp_dir:
            shutil.rmtree(t1_temp_dir, ignore_errors=True)
    if ret.returncode:
        print(f"MRSIPrep: please report errors to {__bugreports__}")
    return ret.returncode


if __name__ == "__main__":
    if "__main__.py" in sys.argv[0]:
        from . import __name__ as module

        sys.argv[0] = f"{sys.executable} -m {module}"
    sys.exit(main())
