# SPDX-License-Identifier: MPL-2.0
"""OpenLakeForge spike (#602): measure the memory of a dbt build and of Trino in the kind cluster.

``sample`` follows the cgroups of the pods of one run, every second. ``summarize`` turns the samples into one file per
measurement. ``table`` prints the measurements and names every engine that needs a repeat.
"""

import argparse
import json
import logging
import os
import subprocess
import sys
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TypedDict

logger = logging.getLogger("measure")

MIB = 1024 * 1024
CGROUPS = "/sys/fs/cgroup/kubelet.slice/kubelet-kubepods.slice"
# The highest build time of an engine may be this many times the lowest.
MAX_SPREAD = 1.25
POD_POLL_SECONDS = 0.5
SAMPLE_COLUMNS = 5
# Arguments: the cgroup root and the uid of a pod. Prints epoch, memory.peak, memory.current, anon and inactive_file
# until the pod is gone or the input closes. `read` returns more than 128 after a second without input.
# Exit 1 when there is no cgroup, or when the samples stop while the pod still has one.
NODE_SAMPLER = r"""
root=$1 uid=${2//-/_}
for _ in {1..60}; do
	group=$(find "$root" -maxdepth 2 -type d -name "*pod$uid.slice")
	[ -z "$group" ] || break
	sleep 0.5
done
if [ -z "$group" ]; then
	echo "no cgroup of pod $2" >&2
	exit 1
fi
while read -r peak <"$group/memory.peak" && read -r current <"$group/memory.current" &&
	stat=$(awk '$1 == "anon" { a = $2 } $1 == "inactive_file" { i = $2 } END { print a "\t" i }' "$group/memory.stat"); do
	printf '%s\t%s\t%s\t%s\n' "$EPOCHSECONDS" "$peak" "$current" "$stat"
	read -r -t 1 _
	[ "$?" -gt 128 ] || exit 0
done 2>/dev/null
sleep 1
if [ -d "$group" ]; then
	echo "cannot read $group, but the pod is still there" >&2
	exit 1
fi
"""


class MeasureError(RuntimeError):
    """The cluster or the samples do not give a measurement."""


@dataclass(frozen=True)
class Measurement:
    """One build. The peak counts page cache, anon does not. Trino is measured only when it does the work."""

    engine: str
    run: int
    dbt_peak_mib: int
    dbt_anon_mib: int
    trino_peak_mib: int | None
    build_seconds: float
    load_before: float
    load_after: float


@dataclass(frozen=True)
class RunFacts:
    """What the caller knows about a run: the time of the dbt step, of the whole run, and the load of the host."""

    engine: str
    run: int
    run_id: str
    build_seconds: float
    run_seconds: float
    load_before: float
    load_after: float


@dataclass(frozen=True)
class Peaks:
    """The highest values of one pod. The working set is the memory in use without inactive page cache."""

    peak_mib: int
    anon_mib: int
    working_set_mib: int


@dataclass(frozen=True)
class Pod:
    """A pod and the node, which is a container of the host, that runs it."""

    uid: str
    node: str


class PodMetadata(TypedDict, total=False):
    """The part of the metadata that the selection needs."""

    uid: str
    deletionTimestamp: str


class PodSpec(TypedDict, total=False):
    """The part of the specification that the selection needs."""

    nodeName: str


class PodJson(TypedDict):
    """A pod as kubectl prints it."""

    metadata: PodMetadata
    spec: PodSpec


def is_reliable(m: Measurement, cpus: int) -> bool:
    """Return whether the host had a free CPU before and after the build."""
    return m.load_before < cpus and m.load_after < cpus


def needs_repeat(ms: Sequence[Measurement]) -> bool:
    """Return whether the build times of one engine lie too far apart."""
    seconds = [m.build_seconds for m in ms]
    return max(seconds) > MAX_SPREAD * min(seconds)


def _decimal(value: float) -> str:
    """Return the value with one decimal and the comma of the note."""
    return f"{value:.1f}".replace(".", ",")


def markdown_table(ms: Sequence[Measurement], cpus: int | None = None) -> str:
    """Return a table with a line per measurement. Without `cpus` the CPUs of this host decide what is reliable."""
    limit = cpus or os.cpu_count() or 1
    spread = {m.engine for m in ms if needs_repeat([other for other in ms if other.engine == m.engine])}
    lines = [
        (
            "| Engine | Run | dbt-pod piek (MiB) | dbt-pod anon (MiB) | Trino-pod piek (MiB) | Bouwtijd (s) "
            "| Belasting voor / na | Oordeel |"
        ),
        "|---|---|---|---|---|---|---|---|",
    ]
    for m in ms:
        trino = "geen" if m.trino_peak_mib is None else str(m.trino_peak_mib)
        verdict = "tijd onbetrouwbaar" if m.engine in spread else "betrouwbaar"
        if not is_reliable(m, limit):
            verdict = "onbetrouwbaar"
        lines.append(
            f"| `{m.engine}` | {m.run} | {m.dbt_peak_mib} | {m.dbt_anon_mib} | {trino} | {_decimal(m.build_seconds)} "
            f"| {_decimal(m.load_before)} / {_decimal(m.load_after)} | {verdict} |"
        )
    return "\n".join(lines)


def read_peaks(samples: Path) -> Peaks:
    """Return the peaks of one pod.

    Raises:
        MeasureError: The file has no complete sample.
    """
    rows = [[int(value) for value in line.split()] for line in samples.read_text().splitlines()]
    rows = [row for row in rows if len(row) == SAMPLE_COLUMNS]
    if not rows:
        message = f"no samples in {samples}"
        raise MeasureError(message)
    return Peaks(
        peak_mib=round(rows[-1][1] / MIB),
        anon_mib=round(max(row[3] for row in rows) / MIB),
        working_set_mib=round(max(row[2] - row[4] for row in rows) / MIB),
    )


def pick_pod(pods: Sequence[PodJson]) -> Pod | None:
    """Return the pod that has a node and is not being deleted, or None when there is none yet.

    Raises:
        MeasureError: Several pods fit.
    """
    found = [
        Pod(pod["metadata"]["uid"], pod["spec"]["nodeName"])
        for pod in pods
        if "nodeName" in pod["spec"] and "deletionTimestamp" not in pod["metadata"]
    ]
    if len(found) > 1:
        message = f"{len(found)} pods fit the selector"
        raise MeasureError(message)
    return found[0] if found else None


def wait_for_pod(kubectl: Sequence[str], selector: str) -> Pod:
    """Wait until the pod of the selector has a node. The caller sets the time limit."""
    while True:
        command = [*kubectl, "get", "pods", "-l", selector, "-o", "json"]
        done = subprocess.run(command, capture_output=True, text=True, check=True)  # noqa: S603 - fixed command
        pod = pick_pod(json.loads(done.stdout)["items"])
        if pod:
            return pod
        time.sleep(POD_POLL_SECONDS)


def samples_file(output: Path, part: str) -> Path:
    """Return the file with the raw samples of one part of a measurement."""
    return output.with_suffix(f".{part}.tsv")


def start_sampler(pod: Pod, samples: Path) -> subprocess.Popen[bytes]:
    """Sample the pod into the file until it is gone or the input of the process closes."""
    command = ["docker", "exec", "-i", pod.node, "bash", "-c", NODE_SAMPLER, "sampler", CGROUPS, pod.uid]
    with samples.open("wb") as target:
        return subprocess.Popen(command, stdin=subprocess.PIPE, stdout=target)  # noqa: S603 - fixed command


def require_complete(part: str, returncode: int) -> None:
    """Refuse the samples of a sampler that failed, because their peak can be too low."""
    if returncode != 0:
        message = f"the sampler of the {part} pod stopped with exit {returncode}"
        raise MeasureError(message)


def sample_dbt(output: Path, dbt: str, kubectl: Sequence[str]) -> None:
    """Sample the pod with dbt until it is gone."""
    with start_sampler(wait_for_pod(kubectl, dbt), samples_file(output, "dbt")) as process:
        process.wait()
    require_complete("dbt", process.returncode)


def sample(output: Path, dbt: str, trino: str | None, kubectl: Sequence[str]) -> None:
    """Sample the pod with dbt until it is gone, and the pod of Trino over the same time.

    Raises:
        MeasureError: A sampler failed, or the one of Trino stopped before the one of dbt.
    """
    if trino is None:
        sample_dbt(output, dbt, kubectl)
        return
    with start_sampler(wait_for_pod(kubectl, trino), samples_file(output, "trino")) as process:
        sample_dbt(output, dbt, kubectl)
        if process.poll() == 0:
            message = "the sampler of the trino pod stopped too early"
            raise MeasureError(message)
        process.communicate()
    require_complete("trino", process.returncode)


def summarize(output: Path, facts: RunFacts) -> None:
    """Write the measurement of a run, with the figures that the table does not show."""
    dbt = read_peaks(samples_file(output, "dbt"))
    trino_samples = samples_file(output, "trino")
    trino = read_peaks(trino_samples) if trino_samples.exists() else None
    measurement = Measurement(
        engine=facts.engine,
        run=facts.run,
        dbt_peak_mib=dbt.peak_mib,
        dbt_anon_mib=dbt.anon_mib,
        trino_peak_mib=trino.peak_mib if trino else None,
        build_seconds=facts.build_seconds,
        load_before=facts.load_before,
        load_after=facts.load_after,
    )
    saved = {
        "run_id": facts.run_id,
        "run_seconds": facts.run_seconds,
        "working_set_mib": dbt.working_set_mib,
        "trino_working_set_mib": trino.working_set_mib if trino else None,
        "measurement": asdict(measurement),
    }
    output.write_text(json.dumps(saved, indent=1) + "\n")
    logger.info("RESULT measurement %s %s", output.stem, json.dumps(saved))


def load(path: Path) -> Measurement:
    """Read the measurement from a file of ``summarize``."""
    return Measurement(**json.loads(path.read_text())["measurement"])


def print_table(paths: Sequence[Path]) -> None:
    """Print the measurements and per engine whether the build times need a repeat."""
    measurements = sorted((load(path) for path in paths), key=lambda m: (m.engine, m.run))
    logger.info("%s", markdown_table(measurements))
    for engine in sorted({m.engine for m in measurements}):
        repeat = needs_repeat([m for m in measurements if m.engine == engine])
        logger.info("RESULT spread %s needs_repeat=%s", engine, repeat)


def main() -> int:
    """Sample a run, write its measurement or print the table."""
    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="mode", required=True)
    sampled = modes.add_parser("sample", help="follow the pods of one run")
    sampled.add_argument("output", type=Path)
    sampled.add_argument("--dbt", required=True, help="label selector of the pod with dbt")
    sampled.add_argument("--trino", help="label selector of the pod of Trino")
    sampled.add_argument("kubectl", nargs="+", help="the kubectl command, after --")
    summarized = modes.add_parser("summarize", help="write the measurement of one run")
    summarized.add_argument("output", type=Path)
    for name in ("engine", "run-id"):
        summarized.add_argument(f"--{name}", required=True)
    summarized.add_argument("--run", type=int, required=True)
    for name in ("build-seconds", "run-seconds", "load-before", "load-after"):
        summarized.add_argument(f"--{name}", type=float, required=True)
    printed = modes.add_parser("table", help="print the measurements")
    printed.add_argument("files", type=Path, nargs="+")
    args = parser.parse_args()
    if args.mode == "sample":
        sample(args.output, args.dbt, args.trino, args.kubectl)
    elif args.mode == "summarize":
        facts = {key: value for key, value in vars(args).items() if key not in ("mode", "output")}
        summarize(args.output, RunFacts(**facts))
    else:
        print_table(args.files)
    return 0


if __name__ == "__main__":
    sys.exit(main())
