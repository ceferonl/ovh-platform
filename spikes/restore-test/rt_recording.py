# SPDX-License-Identifier: MPL-2.0
"""Start the recorder of the recovery test video for one part."""

import logging
from typing import Literal

from rt_cluster import NAMESPACE, Context, StepError, kubectl
from rt_phases import run_recorder
from rt_state import Command, require

logger = logging.getLogger(__name__)

# A run without a video does not need them, so they are not in `rt_phases.PROGRAMS`.
FILM_PROGRAMS = ("ffmpeg", "ffprobe", "git")
FILM_SCRIPT = "spikes/restore-test/rt_film.py"


def film(ctx: Context, part: Literal["before", "after"]) -> None:
    """Film one part of the video. The phase of the run does not change.

    Args:
        ctx: The context.
        part: `before` for the platform before the loss, `after` for the restored platform.

    Raises:
        PhaseError: The part does not fit the current phase.
        ShellError: kubectl or the recorder fails.
        StepError: A program is missing, or the cluster holds no project ID.
    """
    require(Command(f"film-{part}"), ctx.store.load())
    missing = [name for name in FILM_PROGRAMS if ctx.effects.which(name) is None]
    if missing:
        msg = f"programs not found: {', '.join(missing)}"
        raise StepError(msg)
    query = ("get", "configmap", "srdp-oeapi", "-n", NAMESPACE, "-o", "jsonpath={.data.project-id}")
    project_id = kubectl(ctx, *query).strip()
    if not project_id:
        msg = "ConfigMap srdp-oeapi holds no project-id"
        raise StepError(msg)
    run_recorder(ctx, "playwright", "install", "chromium", env={})
    script = str(ctx.repo_root / FILM_SCRIPT)
    stderr = run_recorder(ctx, "python", script, part, env={"RESTORE_TEST_PROJECT_ID": project_id})
    if lines := stderr.strip().splitlines():
        logger.info("%s", lines[-1])
