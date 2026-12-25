"""Film the two Kafka videos in stages: managed Kafka with an upgrade, and Strimzi with two faults.

The recorder only reads. The operator starts every upgrade, fault and probe.
"""

import argparse
import logging
import sys
from collections.abc import Mapping, Sequence
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Protocol

from film import FilmSegment
from install_plan import cut_scene
from kafka_plan import (
    COUNTER_COMMAND,
    FLOW_SCENE,
    MANAGED_HEADING,
    MANAGED_SCENES,
    STRIMZI_HEADING,
    STRIMZI_SCENES,
    Fault,
    Outage,
    broker_table,
    change_event,
    check_counter,
    check_no_loss,
    check_outage,
    check_probe_covers,
    check_ready,
    counter_lines,
    event_command,
    fill_scene,
    managed_closing_page,
    node_ids,
    node_states,
    parse_fault,
    parse_probe,
    pod_states,
    probe_table,
    producer_stop,
    service_version,
    settled_upgrade,
    strimzi_closing_page,
    strimzi_version,
    update_command,
    update_result,
    version_change,
)
from platform_plan import PlatformCheckError, PlatformScene
from pydantic import Field
from recipe_log import RecipeRun, check_fresh, has_result, read_newest_run, read_recipe_run, read_target_run
from record import SystemClock
from record_platform import Stage, browser_context
from recording_plan import RECORDING_LIMIT_SECONDS, title_page
from secret_guard import read_env_file
from stage_recorder import (
    Command,
    PreparedStage,
    StagedVideo,
    StageFilm,
    StageSettings,
    Studio,
    film_page,
    film_terminal,
    open_stage,
    run_command,
    run_stages,
)

from stack import Clock

logger = logging.getLogger(__name__)

APPLY_RECIPE = "kafka-spike-apply"
SETTLE_RECIPE = "kafka-spike-settle"
FAULT_RECIPE = "kafka-profile-spike-fault"
API_RECIPE = "_kafka-spike-api"
COUNTER_RECIPE = "_kafka-spike-probe-seq"
PROJECT_KEY = "TF_VAR_service_name"
KAFKA_ID_KEY = "KAFKA_SPIKE_KAFKA_ID"
LAST_FAULT = "node"
COUNTER_WAIT_SECONDS = 4
OUTAGE_POLL_SECONDS = 1
END_POLL_SECONDS = 5
FAULT_LIMIT_MINUTES = 20
SECONDS_PER_MINUTE = 60
KUBECTL_TIMEOUT = "--request-timeout=10s"
BROKER_SELECTOR = "strimzi.io/cluster=srdp-kafka,strimzi.io/pool-name=brokers"
MANAGED_COMMAND = f'just {API_RECIPE} GET "$KAFKA/node"'
STRIMZI_COMMAND = "kubectl get pods -l strimzi.io/pool-name=brokers"
PROBE_COMMAND = "just kafka-spike-run probe-stop"
MANAGED = {scene.key: scene for scene in MANAGED_SCENES}
STRIMZI = {scene.key: scene for scene in STRIMZI_SCENES}


class KafkaSettings(StageSettings):
    """Settings of both Kafka videos, read from the environment.

    Attributes:
        platform_dir: Folder with the secrets, the logs and the files of the spike recipes.
        kafka_region: Region of the managed Kafka, for the title page.
    """

    platform_dir: Path = Field(default_factory=lambda: Path.home() / ".config/platform")
    kafka_region: str = "RBX"

    @property
    def logs(self) -> Path:
        """Folder with the logs of the spike recipes."""
        return self.platform_dir / "kafka-spike-logs"

    @property
    def profile_dir(self) -> Path:
        """Folder with the kubeconfig and the region of the Strimzi cluster."""
        return self.platform_dir / "kafka-profile-spike"


class WallClock(Clock, Protocol):
    """A clock that also knows the current moment."""

    def now(self) -> datetime:
        """Return the current moment, timezone-aware."""
        ...


def _guest(studio: Studio) -> Stage:
    return open_stage(studio, browser_context(studio.browser))


class Spike:
    """Films what both videos share: the test programs and their counts."""

    def __init__(self, logs: Path, command: Command, clock: Clock) -> None:
        """Store the folder with the logs, the function that runs a program and the clock."""
        self.logs = logs
        self._command = command
        self._clock = clock

    def fresh_run(self, recipe: str, studio: Studio) -> RecipeRun:
        """Read the result of a recipe that started after this recording."""
        run = read_recipe_run(self.logs, recipe)
        check_fresh(recipe, run.started_at, studio.started_at)
        return run

    def flow(self, studio: Studio) -> list[FilmSegment]:
        """Film two values of the counter that a running probe raises."""
        first, first_at = self._counter(), self._clock.monotonic()
        self._clock.sleep(COUNTER_WAIT_SECONDS)
        second, seconds = self._counter(), self._clock.monotonic() - first_at
        check = check_counter(first, second)
        shown = COUNTER_COMMAND, counter_lines(first, second, seconds)
        return film_terminal(_guest(studio), FLOW_SCENE, shown, f"flow: {check}")

    def count(self, stage: Stage, scene: PlatformScene, change: RecipeRun) -> list[FilmSegment]:
        """Film the counts of the probe that ran during a change."""
        probe = read_newest_run(self.logs, "probe-stop")
        running_at = read_target_run(self.logs, "probe-start", probe.run_id).written_at
        check_probe_covers(running_at, producer_stop(probe.log), change)
        result = parse_probe(probe.log)
        check = check_no_loss(result)
        return film_terminal(stage, scene, (PROBE_COMMAND, probe_table(result)), f"{scene.key}: {check}")

    def _counter(self) -> int:
        text = self._command(["just", COUNTER_RECIPE]).strip()
        if not text.isdecimal():
            msg = "the counter of the probe has no value, so run probe-start first"
            raise PlatformCheckError(msg)
        return int(text)


class ManagedFilm:
    """Films each stage of the managed Kafka."""

    def __init__(self, spike: Spike, command: Command, known: Mapping[str, str]) -> None:
        """Store the shared part, the function that runs a program and the values with both IDs."""
        self._spike = spike
        self._command = command
        self._known = known

    def cluster(self, studio: Studio) -> list[FilmSegment]:
        """Film the title page and the three brokers."""
        _version, table = self._brokers()
        stage = _guest(studio)
        return [
            *film_page(stage, MANAGED["title"], title_page(studio.meta, MANAGED_HEADING)),
            *film_terminal(stage, MANAGED["cluster"], (MANAGED_COMMAND, table), "cluster: three brokers are ready"),
        ]

    def change(self, studio: Studio) -> list[FilmSegment]:
        """Film one change in the source and the same change as a message."""
        run = read_newest_run(self._spike.logs, "local")
        check_fresh("kafka-spike-run local", run.started_at, studio.started_at)
        source = update_command(run.run_id), update_result(run.log)
        event = event_command(run.run_id), change_event(run.log, run.run_id)
        stage = _guest(studio)
        return [
            *film_terminal(stage, MANAGED["change_source"], source, "change: the source changed one row"),
            *film_terminal(stage, MANAGED["change_event"], event, "change: the message has the same change"),
        ]

    def upgrade(self, studio: Studio) -> list[FilmSegment]:
        """Film the change of the version, the real length of the upgrade and the brokers after it."""
        run = self._upgrade_run(studio)
        old, new = version_change(run.log)
        version, table = self._brokers()
        if version != new:
            msg = f"the managed Kafka runs version {version}, and the log of the upgrade says {new}"
            raise PlatformCheckError(msg)
        before, after = (fill_scene(MANAGED[key], {"old": old, "new": new}) for key in ("upgrade_old", "upgrade_new"))
        plan = f"just {APPLY_RECIPE} kafka_version={new}", f'version = "{old}" -> "{new}"'
        stage = _guest(studio)
        return [
            *film_terminal(stage, cut_scene(before, run.seconds), plan, f"upgrade: took {run.seconds:.0f} s"),
            *film_terminal(stage, after, (MANAGED_COMMAND, table), f"upgrade: three brokers are ready on {new}"),
        ]

    def count(self, studio: Studio) -> list[FilmSegment]:
        """Film the counts of the probe during the upgrade, and the closing page."""
        run = self._upgrade_run(studio)
        old, new = version_change(run.log)
        stage = _guest(studio)
        return [
            *self._spike.count(stage, MANAGED["count"], run),
            *film_page(stage, MANAGED["closing"], managed_closing_page(old, new)),
        ]

    def _upgrade_run(self, studio: Studio) -> RecipeRun:
        """Return the upgrade from the start of the apply until every broker runs the new version."""
        apply = self._spike.fresh_run(APPLY_RECIPE, studio)
        settle = self._spike.fresh_run(SETTLE_RECIPE, studio)
        return settled_upgrade(apply, settle)

    def _brokers(self) -> tuple[str, str]:
        """Return the version of the service and the table of its brokers, all ready."""
        for key in (PROJECT_KEY, KAFKA_ID_KEY):
            if not self._known.get(key):
                msg = f"{key} is missing, run {APPLY_RECIPE}"
                raise ValueError(msg)
        path = f"/cloud/project/{self._known[PROJECT_KEY]}/database/kafka/{self._known[KAFKA_ID_KEY]}"
        version = service_version(self._get(path))
        nodes = node_ids(self._get(f"{path}/node"))
        states = node_states([self._get(f"{path}/node/{node}") for node in nodes])
        check_ready(states)
        return version, broker_table(states, version)

    def _get(self, path: str) -> str:
        return self._command(["just", API_RECIPE, "GET", path])


class StrimziFilm:
    """Films each stage of the Kafka with Strimzi."""

    def __init__(self, spike: Spike, command: Command, clock: WallClock, kubeconfig: Path) -> None:
        """Store the shared part, the function that runs a program, the clock and the kubeconfig."""
        self._spike = spike
        self._command = command
        self._clock = clock
        self._kubeconfig = kubeconfig

    def cluster(self, studio: Studio) -> list[FilmSegment]:
        """Film the title page and the three brokers."""
        states = self._brokers()
        check_ready(states)
        table = broker_table(states, self._version())
        stage = _guest(studio)
        return [
            *film_page(stage, STRIMZI["title"], title_page(studio.meta, STRIMZI_HEADING)),
            *film_terminal(stage, STRIMZI["cluster"], (STRIMZI_COMMAND, table), "cluster: three brokers are ready"),
        ]

    def fault(self, kind: str) -> StageFilm:
        """Look for the broker that is not ready, and wait until the fault recipe ends.

        Args:
            kind: `broker` or `node`, the kind of the running fault recipe.

        Returns:
            The function that films the outage and the time until the broker was back.

        Raises:
            PlatformCheckError: The recipe ended before an outage was seen or takes too long, or the outage has
                another cause.
            RecipeRunError: The recipe failed.
        """
        deadline = self._clock.monotonic() + FAULT_LIMIT_MINUTES * SECONDS_PER_MINUTE
        outage = self._outage(deadline)
        logger.info("A broker is not ready. The stage now waits for the end of %s.", FAULT_RECIPE)
        while not has_result(self._spike.logs, FAULT_RECIPE):
            self._check_deadline(deadline)
            self._clock.sleep(END_POLL_SECONDS)
        fault = parse_fault(read_recipe_run(self._spike.logs, FAULT_RECIPE).log, kind)
        check_outage(outage, fault)
        return partial(self._film_fault, kind, fault, broker_table(outage.states, self._version()))

    def count(self, kind: str, studio: Studio) -> list[FilmSegment]:
        """Film the counts of the probe during a fault, and the closing page after the last fault."""
        run = self._spike.fresh_run(FAULT_RECIPE, studio)
        parse_fault(run.log, kind)
        stage = _guest(studio)
        segments = self._spike.count(stage, STRIMZI[f"{kind}_count"], run)
        if kind == LAST_FAULT:
            segments += film_page(stage, STRIMZI["closing"], strimzi_closing_page())
        return segments

    def _film_fault(self, kind: str, fault: Fault, table: str, studio: Studio) -> list[FilmSegment]:
        self._spike.fresh_run(FAULT_RECIPE, studio)
        values = {"broker": fault.broker, "seconds": str(fault.seconds)}
        down, back = (fill_scene(STRIMZI[f"{kind}_{part}"], values) for part in ("down", "back"))
        result = f"just {FAULT_RECIPE} {kind}", f"pod {fault.pod} Ready after {fault.seconds} s"
        stage = _guest(studio)
        return [
            *film_terminal(stage, down, (STRIMZI_COMMAND, table), f"{kind}: broker {fault.broker} was not ready"),
            *film_terminal(stage, back, result, f"{kind}: broker {fault.broker} was back after {fault.seconds} s"),
        ]

    def _outage(self, deadline: float) -> Outage:
        """Poll the brokers until one is not ready, as long as the recipe runs. A call that fails is repeated."""
        failure: RuntimeError | None = None
        while not has_result(self._spike.logs, FAULT_RECIPE):
            self._check_deadline(deadline)
            asked_at = self._clock.now()
            try:
                states = self._brokers()
            except RuntimeError as err:
                failure = err
            else:
                failure = None
                if not all(states.values()):
                    return Outage(states=states, asked_at=asked_at, answered_at=self._clock.now())
            self._clock.sleep(OUTAGE_POLL_SECONDS)
        msg = f"{FAULT_RECIPE} ended before a broker was seen as not ready"
        raise PlatformCheckError(msg) from failure

    def _check_deadline(self, deadline: float) -> None:
        if self._clock.monotonic() >= deadline:
            msg = f"{FAULT_RECIPE} has no end after {FAULT_LIMIT_MINUTES} minutes"
            raise PlatformCheckError(msg)

    def _brokers(self) -> dict[str, bool]:
        return pod_states(self._kubectl("pods", f"--selector={BROKER_SELECTOR}"))

    def _version(self) -> str:
        return strimzi_version(self._kubectl("kafka", "srdp-kafka"))

    def _kubectl(self, *what: str) -> str:
        options = [f"--kubeconfig={self._kubeconfig}", KUBECTL_TIMEOUT, "--namespace=kafka-profile"]
        return self._command(["kubectl", *options, "get", *what, "-o", "json"])


def known_values(settings: KafkaSettings) -> dict[str, str]:
    """Return the values that may not show in the video or the log.

    Args:
        settings: Settings of the video.

    Returns:
        Every value of the secrets file and, until the teardown removes it, of `spike.env`.

    Raises:
        FileNotFoundError: The secrets file is missing.
    """
    spike_env = settings.platform_dir / "kafka-spike/spike.env"
    return {
        **read_env_file(settings.platform_dir / "ovhcloud-kafka-spike.secrets"),
        **(read_env_file(spike_env) if spike_env.is_file() else {}),
    }


def managed_video() -> StagedVideo:
    """Read the settings and describe the video of the managed Kafka.

    Raises:
        ValidationError: A setting has a wrong value.
        FileNotFoundError: The secrets file is missing.
    """
    settings = KafkaSettings()
    known = known_values(settings)
    spike = Spike(settings.logs, run_command, SystemClock())
    film = ManagedFilm(spike, run_command, known)
    return StagedVideo(
        name="video-5-managed-kafka",
        environment=f"OVHcloud, regio {settings.kafka_region}",
        limit_seconds=RECORDING_LIMIT_SECONDS,
        output_root=settings.output_root,
        known=known,
        stages={
            "cluster": film.cluster,
            "change": film.change,
            "flow": spike.flow,
            "upgrade": film.upgrade,
            "count": film.count,
        },
    )


def strimzi_video() -> StagedVideo:
    """Read the settings and describe the video of the Kafka with Strimzi.

    Raises:
        ValidationError: A setting has a wrong value.
        FileNotFoundError: The secrets file is missing.
    """
    settings = KafkaSettings()
    clock = SystemClock()
    spike = Spike(settings.logs, run_command, clock)
    film = StrimziFilm(spike, run_command, clock, settings.profile_dir / "kubeconfig")
    region = settings.profile_dir / "region"
    # The teardown removes the region file, and `finish` still works after it.
    suffix = f", regio {region.read_text(encoding='utf-8').strip()}" if region.is_file() else ""
    return StagedVideo(
        name="video-6-strimzi-uitval",
        environment=f"OVHcloud{suffix}",
        limit_seconds=RECORDING_LIMIT_SECONDS,
        output_root=settings.output_root,
        known=known_values(settings),
        stages={
            "cluster": film.cluster,
            "flow": spike.flow,
            "broker": PreparedStage(partial(film.fault, "broker")),
            "broker_count": partial(film.count, "broker"),
            "node": PreparedStage(partial(film.fault, "node")),
            "node_count": partial(film.count, "node"),
        },
    )


VIDEOS = {"managed": managed_video, "strimzi": strimzi_video}


def main(arguments: Sequence[str]) -> int:
    """Film one stage of a Kafka video, or finish the video.

    Args:
        arguments: `managed` or `strimzi`, and then the arguments of `run_stages`.

    Returns:
        The exit code.

    Raises:
        SystemExit: The arguments are wrong, with exit code 2.
    """
    parser = argparse.ArgumentParser(description="Film one stage of a Kafka video, or finish the video.")
    parser.add_argument("variant", choices=VIDEOS)
    parser.add_argument("rest", nargs=argparse.REMAINDER, help="a stage and optionally `retake`, or `finish`")
    parsed = parser.parse_args(arguments)
    return run_stages(parsed.rest, VIDEOS[parsed.variant])


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
