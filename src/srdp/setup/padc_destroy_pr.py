"""Open the destroy PR of a pad C environment as the GitHub App ``platform-deploy-agent``.

``check <env> <origin_url> <cfg_dir>`` exits 1 when the branch ``padc-destroy-<env>`` exists on origin.
``open <env> <origin_url> <cfg_dir>`` makes that branch, adds the DESTROY marker file and opens the PR.
It prints only the URL of the PR.

The App key and ids come from ``<cfg_dir>``. No token or key goes to argv, stdout, stderr or a log.
Run through ``just padc-down <env>``.
"""

import base64
import json
import logging
import re
import sys
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime
from http import HTTPStatus
from http.client import HTTPResponse
from pathlib import Path
from typing import NamedTuple, TypedDict

import jwt

from srdp.setup.okms_secrets import REQUEST_TIMEOUT_SECONDS

logger = logging.getLogger(__name__)

API_URL = "https://api.github.com"
ENVIRONMENTS = ("dev", "stage", "prod")
APP_NAME = "platform-deploy-agent"
JWT_BACKDATE_SECONDS = 60
JWT_LIFETIME_SECONDS = 540
ENV_DIR = "deploy/opentofu/ovhcloud/lakehouse/envs"
ID_KEY = "GITHUB_APP_ID_PLATFORM_DEPLOY_AGENT"
INSTALLATION_ID_KEY = "GITHUB_APP_INSTALLATION_ID_PLATFORM_DEPLOY_AGENT"
ORIGIN_PATTERN = re.compile(r"^(?:https://github\.com/|git@github\.com:)(?P<repo>[^/]+/[^/]+?)(?:\.git)?/?$")

type Opener = Callable[..., HTTPResponse]


class DestroyInProgressError(RuntimeError):
    """The destroy branch of an environment already exists on origin."""


class AppIds(NamedTuple):
    """The App id and installation id of the GitHub App."""

    app_id: str
    installation_id: str


class _Object(TypedDict):
    sha: str


class _Ref(TypedDict):
    object: _Object


class _Pull(TypedDict):
    html_url: str


class _Content(TypedDict):
    sha: str


class _Token(TypedDict):
    token: str


def _field(data: object, *keys: str) -> object:
    """Return the value at the key path of a parsed response.

    Raises:
        ValueError: A key is missing. The message names it.
    """
    value = data
    for key in keys:
        if not isinstance(value, dict) or key not in value:
            msg = f"GitHub response has no field {'.'.join(keys)!r}"
            raise ValueError(msg)
        value = value[key]
    return value


def _str_field(data: object, *keys: str) -> str:
    value = _field(data, *keys)
    if not isinstance(value, str) or not value:
        msg = f"GitHub response field {'.'.join(keys)!r} is not a non-empty string"
        raise ValueError(msg)
    return value


def parse_ref(data: object) -> _Ref:
    """Parse a git ref response."""
    return _Ref(object=_Object(sha=_str_field(data, "object", "sha")))


def parse_pull(data: object) -> _Pull:
    """Parse a pull request response."""
    return _Pull(html_url=_str_field(data, "html_url"))


def parse_pulls(data: object) -> list[_Pull]:
    """Parse a list of pull requests.

    Raises:
        ValueError: The response is not a list, or an item has no ``html_url``.
    """
    if not isinstance(data, list):
        msg = "GitHub response for the pull list is not a list"
        raise ValueError(msg)  # noqa: TRY004  # a wrong response shape is a bad value
    return [parse_pull(item) for item in data]


def parse_content(data: object) -> _Content:
    """Parse a contents write response."""
    return _Content(sha=_str_field(data, "content", "sha"))


def parse_repo(url: str) -> str:
    """Return ``owner/name`` of a github.com origin URL.

    Raises:
        ValueError: The URL is not a github.com HTTPS or SSH URL.
    """
    match = ORIGIN_PATTERN.match(url)
    if match is None:
        shown = re.sub(r"//[^/@]*@", "//", url)
        msg = f"origin {shown!r} is not a github.com repository"
        raise ValueError(msg)
    return match["repo"]


def read_app_ids(path: Path) -> AppIds:
    """Read the App id and installation id from a ``KEY=value`` file.

    Raises:
        KeyError: A key is missing. The message holds its name.
    """
    values = dict(line.split("=", 1) for line in path.read_text().splitlines() if "=" in line)
    return AppIds(values[ID_KEY].strip(), values[INSTALLATION_ID_KEY].strip())


def app_jwt(app_id: str, private_key: str, now: int) -> str:
    """Sign the JWT that authenticates as the App.

    Args:
        app_id: The App id, used as ``iss``.
        private_key: The PEM private key of the App.
        now: The current time in epoch seconds.

    Returns:
        An RS256 JWT, valid for 540 seconds after ``now``.
    """
    claims = {"iss": app_id, "iat": now - JWT_BACKDATE_SECONDS, "exp": now + JWT_LIFETIME_SECONDS}
    return jwt.encode(claims, private_key, algorithm="RS256")


def _request(opener: Opener, method: str, path: str, token: str, body: dict[str, str] | None = None) -> bytes:
    request = urllib.request.Request(  # noqa: S310  # fixed https URL
        f"{API_URL}{path}",
        method=method,
        data=json.dumps(body).encode() if body is not None else None,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    with opener(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return response.read()


def installation_token(app_token: str, installation_id: str, urlopen: Opener = urllib.request.urlopen) -> str:
    """Exchange the App JWT for an installation token.

    Raises:
        urllib.error.HTTPError: GitHub refuses the JWT.
    """
    path = f"/app/installations/{installation_id}/access_tokens"
    return _Token(token=_str_field(json.loads(_request(urlopen, "POST", path, app_token)), "token"))["token"]


class GitHub:
    """The GitHub REST calls of one repository with one token."""

    def __init__(self, repo: str, token: str, urlopen: Opener = urllib.request.urlopen) -> None:
        """Store the repository, the token and the opener."""
        self._repo = repo
        self._token = token
        self._urlopen = urlopen

    @property
    def owner(self) -> str:
        """The owner part of the repository."""
        return self._repo.split("/", 1)[0]

    def get(self, path: str) -> object:
        """GET a repository path and return the parsed JSON."""
        return self.send("GET", path, None)

    def exists(self, path: str) -> bool:
        """Return whether a GET of the repository path succeeds.

        Raises:
            urllib.error.HTTPError: The status is an error other than 404.
        """
        try:
            self.get(path)
        except urllib.error.HTTPError as err:
            if err.code == HTTPStatus.NOT_FOUND:
                return False
            raise
        return True

    def send(self, method: str, path: str, body: dict[str, str] | None) -> object:
        """Send a request to a repository path and return the parsed JSON."""
        return json.loads(_request(self._urlopen, method, f"/repos/{self._repo}{path}", self._token, body))


def branch_name(env: str) -> str:
    """Return the destroy branch of an environment."""
    return f"padc-destroy-{env}"


def ensure_no_destroy_branch(github: GitHub, env: str) -> None:
    """Stop when the destroy branch of the environment exists on origin.

    Raises:
        DestroyInProgressError: The branch exists. The message names the open PR, or says to delete the branch.
    """
    branch = branch_name(env)
    if not github.exists(f"/git/ref/heads/{branch}"):
        return
    pulls = parse_pulls(github.get(f"/pulls?head={github.owner}:{branch}&state=open"))
    if pulls:
        msg = f"destroy of {env} is already open: {pulls[0]['html_url']}"
    else:
        msg = f"branch {branch} exists on origin without a PR: delete the branch {branch} on origin and run again"
    raise DestroyInProgressError(msg)


def _pr_body(env: str) -> str:
    agent = "atlantis-prod" if env == "prod" else "atlantis"
    directory = f"{ENV_DIR}/{env}"
    return (
        f"Deze PR voegt alleen het markeerbestand `{directory}/DESTROY` toe.\n\n"
        "Lees eerst het plan van Atlantis. Het plan toont alles wat de destroy verwijdert.\n\n"
        "Na groene checks plaatst de workflow `Atlantis plan` het plan-commentaar. "
        f"Komt er geen plan, vraag het dan aan met `{agent} plan -d {directory}`.\n\n"
        f"Voer de destroy uit met `{agent} apply -d {directory}`.\n\n"
        "Hoort bij #337."
    )


def open_destroy_pr(github: GitHub, env: str, now: datetime) -> str:
    """Make the destroy branch, add the DESTROY marker file and open the PR.

    Args:
        github: The client of the repository.
        env: The environment name.
        now: The time written in the marker file.

    Returns:
        The ``html_url`` of the new PR.
    """
    branch = branch_name(env)
    main = parse_ref(github.get("/git/ref/heads/main"))
    github.send("POST", "/git/refs", {"ref": f"refs/heads/{branch}", "sha": main["object"]["sha"]})
    content = f"Destroy van {env} via Atlantis, geopend door just padc-down {env} op {now:%Y-%m-%dT%H:%MZ} (#337).\n"
    parse_content(
        github.send(
            "PUT",
            f"/contents/{ENV_DIR}/{env}/DESTROY",
            {
                "message": f"Destroy van {env} via Atlantis (#337)",
                "content": base64.b64encode(content.encode()).decode(),
                "branch": branch,
            },
        )
    )
    pull = parse_pull(
        github.send(
            "POST",
            "/pulls",
            {"title": f"Destroy van pad-C-omgeving {env}", "head": branch, "base": "main", "body": _pr_body(env)},
        )
    )
    return pull["html_url"]


def main(argv: list[str]) -> int:
    """Run ``check`` or ``open`` for one environment.

    Returns:
        The exit code: 1 when a destroy is already in progress, otherwise 0.
    """
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    match argv:
        case [("check" | "open") as command, env, origin_url, cfg_dir] if env in ENVIRONMENTS:
            pass
        case _:
            msg = f"usage: padc_destroy_pr check|open {'|'.join(ENVIRONMENTS)} <origin_url> <cfg_dir>"
            raise SystemExit(msg)
    cfg = Path(cfg_dir)
    ids = read_app_ids(cfg / f"github-app-{APP_NAME}.ids")
    private_key = (cfg / f"github-app-{APP_NAME}.pem").read_text()
    now = datetime.now(UTC)
    app_token = app_jwt(ids.app_id, private_key, int(now.timestamp()))
    github = GitHub(parse_repo(origin_url), installation_token(app_token, ids.installation_id))
    try:
        if command == "check":
            ensure_no_destroy_branch(github, env)
        else:
            sys.stdout.write(f"{open_destroy_pr(github, env, now)}\n")
    except DestroyInProgressError as err:
        logger.error("%s", err)  # noqa: TRY400  # the message is the whole diagnosis
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
