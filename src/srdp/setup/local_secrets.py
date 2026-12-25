"""Generate the credentials of a local stack, once, so no password lives in a tracked file.

Compose reads them from ``deploy/docker/.env``, and kind from Secrets with the fixed names that an
operator creates on any other cluster. ``deploy/secrets.toml`` is the one list of both. A value that
exists is never replaced, so a redeploy keeps the passwords that the databases already hold.

Run through ``just``: ``docker-secrets``, ``local-secrets`` and ``local-oidc``.
"""

import base64
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import ssl
import string
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.error
import urllib.request
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

_ALNUM = string.ascii_letters + string.digits
SCOPES = frozenset({"", "padc"})
RSA_PAIR = ("rsa-private-der", "rsa-public-der")


def _alnum(length: int) -> str:
    return "".join(secrets.choice(_ALNUM) for _ in range(length))


def _zitadel_password() -> str:
    """Zitadel wants an uppercase letter, a lowercase letter, a digit and a symbol."""
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!%+-_"),
        *(secrets.choice(_ALNUM) for _ in range(20)),
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def _ssh_ed25519() -> str:
    """Return a new OpenSSH ed25519 private key as one base64 line, with no key left on disk."""
    keygen = shutil.which("ssh-keygen")
    if keygen is None:
        msg = "ssh-keygen not found, install the OpenSSH client for the ssh-ed25519 format"
        raise RuntimeError(msg)
    with tempfile.TemporaryDirectory() as tmp:
        key = Path(tmp) / "key"
        subprocess.run([keygen, "-t", "ed25519", "-N", "", "-q", "-C", "", "-f", str(key)], check=True)  # noqa: S603
        return base64.b64encode(key.read_bytes()).decode()


def _fernet_key() -> str:
    """Return a new Fernet key, 32 random bytes in URL-safe base64."""
    return base64.urlsafe_b64encode(secrets.token_bytes(32)).decode()


def _openssl(*args: str, stdin: bytes | None = None) -> bytes:
    """Run one openssl command with data on stdin and stdout only.

    Raises:
        RuntimeError: When openssl is missing or fails. The message holds no input or output.
    """
    openssl = shutil.which("openssl")
    if openssl is None:
        msg = "openssl not found, install OpenSSL for the rsa-private-der and rsa-public-der formats"
        raise RuntimeError(msg)
    result = subprocess.run([openssl, *args], input=stdin, capture_output=True, check=False)  # noqa: S603
    if result.returncode != 0:
        msg = f"openssl {args[0]} failed with exit code {result.returncode}"
        raise RuntimeError(msg)
    return result.stdout


def _rsa_pair() -> tuple[str, str]:
    """Return a new RSA 2048 key as base64 of the PKCS#8 private DER and of the SPKI public DER."""
    pem = _openssl("genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048")
    private = _openssl("pkcs8", "-topk8", "-nocrypt", "-outform", "DER", stdin=pem)
    public = _openssl("pkey", "-inform", "DER", "-pubout", "-outform", "DER", stdin=private)
    return base64.b64encode(private).decode(), base64.b64encode(public).decode()


def _generator(fmt: str, env: str) -> Callable[[], str]:
    """Return the generator for a ``format`` from ``deploy/secrets.toml``."""
    kind, _, size = fmt.partition(":")
    if kind in {"alnum", "hex"} and size.isdigit() and int(size) > 0:
        n = int(size)
        return (lambda: _alnum(n)) if kind == "alnum" else (lambda: secrets.token_hex(n))

    def pair_only() -> str:
        msg = f"Format '{fmt}' of {env} is one half of a key pair, use make_values"
        raise ValueError(msg)

    fixed = {
        **dict.fromkeys(RSA_PAIR, pair_only),
        "fernet-key": _fernet_key,
        "openmetadata-password": _openmetadata_password,
        "garage-key-id": lambda: "GK" + secrets.token_hex(12),
        "zitadel-password": _zitadel_password,
        "placeholder": lambda: f"CHANGE_ME_{env}",
        "ssh-ed25519": _ssh_ed25519,
    }
    if size or kind not in fixed:
        msg = f"Unknown format '{fmt}' for {env}"
        raise ValueError(msg)
    return fixed[kind]


@dataclass(frozen=True)
class LocalSecret:
    """One credential: its Secret and key in kind, its variable in the Compose ``.env``."""

    secret: str
    key: str
    format: str
    scope: str = ""

    @property
    def env(self) -> str:
        """The ``.env`` variable: the Secret without ``srdp-`` plus the key, ``srdp-zitadel/db-password`` is ``ZITADEL_DB_PASSWORD``."""
        return f"{self.secret.removeprefix('srdp-')}_{self.key}".upper().replace("-", "_")

    def make(self) -> str:
        """Generate a new value in this credential's format."""
        return _generator(self.format, self.env)()


def without_scope(specs: tuple[LocalSecret, ...]) -> tuple[LocalSecret, ...]:
    """Drop every credential with a scope, which leaves those of the local stacks."""
    return tuple(s for s in specs if not s.scope)


def make_values(specs: Sequence[LocalSecret]) -> dict[str, str]:
    """Generate the new values of one Secret, with one RSA key pair for both halves.

    Args:
        specs: The credentials of one Secret that need a value.

    Returns:
        The new value per key.

    Raises:
        ValueError: When ``specs`` has only one half of the RSA key pair.
        RuntimeError: When openssl is missing or fails.
    """
    halves = {s.format: s for s in specs if s.format in RSA_PAIR}
    if len(halves) == 1:
        (half,) = halves.values()
        msg = f"Secret {half.secret} has one half of its RSA key pair, so key {half.key} cannot be made alone"
        raise ValueError(msg)
    values = {s.key: s.make() for s in specs if s.format not in RSA_PAIR}
    if halves:
        private, public = _rsa_pair()
        values[halves["rsa-private-der"].key] = private
        values[halves["rsa-public-der"].key] = public
    return values


REPO_ROOT = Path(__file__).resolve().parents[3]
SECRETS_FILE = REPO_ROOT / "deploy" / "secrets.toml"
TRAEFIK_ROUTES = REPO_ROOT / "config" / "traefik" / "dynamic" / "srdp.yml"
TRAEFIK_DYNAMIC_DIR = TRAEFIK_ROUTES.parent


def load_secrets(path: Path = SECRETS_FILE) -> tuple[LocalSecret, ...]:
    """Read the credentials from ``deploy/secrets.toml`` and check every format.

    Args:
        path: The TOML file with a ``[[secret]]`` table per credential.

    Returns:
        The credentials in file order.

    Raises:
        ValueError: If an entry has an unknown format or scope, or two entries share a Secret key or a variable.
    """
    with path.open("rb") as f:
        entries = tomllib.load(f).get("secret", [])
    specs = tuple(LocalSecret(e["secret"], e["key"], e["format"], e.get("scope", "")) for e in entries)
    for spec in specs:
        _generator(spec.format, spec.env)
        if spec.scope not in SCOPES:
            msg = f"Unknown scope '{spec.scope}' for {spec.env}"
            raise ValueError(msg)
    if len({(s.secret, s.key) for s in specs}) != len(specs) or len({s.env for s in specs}) != len(specs):
        msg = f"{path} lists a Secret key or a variable twice"
        raise ValueError(msg)
    return specs


# Helm deletes a Secret that an older chart rendered, unless the live object says to keep it.
_KEEP = {"helm.sh/resource-policy": "keep"}

APPLY_ARGS = ("--server-side", "--field-manager=srdp-local-secrets", "--force-conflicts", "--filename", "-")

_ENV_LINE = re.compile(r"(?P<prefix>\s*(?:export\s+)?)(?P<name>\w+)\s*=(?P<value>.*)")


def fill_env(text: str, specs: tuple[LocalSecret, ...]) -> tuple[str, list[str]]:
    """Fill every empty or missing credential in ``.env`` text, and leave the rest as it is.

    Args:
        text: The current ``.env`` content.
        specs: The credentials from ``deploy/secrets.toml``.

    Returns:
        The new content and the names of the variables that were filled.
    """
    wanted = {s.env: s for s in specs}
    lines = text.splitlines()
    last = _last_env_lines(lines)
    filled: list[str] = []
    for name, spec in wanted.items():
        if name not in last:
            lines.append(f"{name}={spec.make()}")
            filled.append(name)
            continue
        i, match = last[name]
        if not _env_scalar(match["value"]):
            lines[i] = f"{match['prefix']}{name}={spec.make()}"
            filled.append(name)
    return "\n".join(lines) + "\n", filled


def _last_env_lines(lines: list[str]) -> dict[str, tuple[int, re.Match[str]]]:
    """Map each variable to its last line, because Compose uses the last line of a name."""
    last: dict[str, tuple[int, re.Match[str]]] = {}
    for i, line in enumerate(lines):
        if match := _ENV_LINE.match(line):
            last[match["name"]] = (i, match)
    return last


def _env_scalar(raw: str) -> str:
    """Return a ``.env`` value as Compose reads it, without a `` #`` comment and surrounding quotes."""
    value = re.split(r"\s#", raw, maxsplit=1)[0].strip()
    if len(value) > 1 and value[0] in "\"'" and value.endswith(value[0]):
        return value[1:-1]
    return value


def write_env(env_path: Path, example_path: Path, specs: tuple[LocalSecret, ...]) -> None:
    """Create ``env_path`` from the example if it is missing, then fill its empty credentials.

    The file is replaced in one step with mode 0600, so a crash cannot leave half a file.

    Args:
        env_path: The Compose ``.env`` file.
        example_path: ``.env.example``, the template for a new file.
        specs: The credentials from ``deploy/secrets.toml``.
    """
    text = env_path.read_text() if env_path.exists() else example_path.read_text()
    new, filled = fill_env(text, specs)
    if env_path.exists() and not filled:
        env_path.chmod(0o600)
        logger.info("%s already holds every credential.", env_path)
        return
    _replace_env(env_path, new)
    logger.info("Generated %s in %s.", ", ".join(filled), env_path)


def _replace_env(env_path: Path, text: str) -> None:
    """Replace ``env_path`` in one step with mode 0600, so a crash cannot leave half a file."""
    fd, tmp = tempfile.mkstemp(dir=env_path.parent, prefix=".env.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    Path(tmp).chmod(0o600)
    Path(tmp).replace(env_path)


def env_value(text: str, name: str) -> str | None:
    """Return the value of the last ``name`` line in ``.env`` text, as Compose reads it."""
    last = _last_env_lines(text.splitlines()).get(name)
    return _env_scalar(last[1]["value"]) if last else None


def set_env(text: str, values: dict[str, str]) -> str:
    """Set each variable on its last line in ``.env`` text, or add it at the end."""
    lines = text.splitlines()
    last = _last_env_lines(lines)
    for name, value in values.items():
        if name in last:
            i, match = last[name]
            lines[i] = f"{match['prefix']}{name}={value}"
        else:
            lines.append(f"{name}={value}")
    return "\n".join(lines) + "\n"


def _kubectl(*args: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    kubectl = shutil.which("kubectl")
    if kubectl is None:
        msg = "kubectl not found"
        raise RuntimeError(msg)
    return subprocess.run([kubectl, *args], input=stdin, capture_output=True, text=True, check=False)  # noqa: S603


def _read_secret(namespace: str, name: str) -> dict | None:
    result = _kubectl("get", "secret", name, "--namespace", namespace, "--output", "json")
    if result.returncode != 0:
        if "NotFound" in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip())
    return json.loads(result.stdout)


def secret_manifest(name: str, namespace: str, existing: dict | None, updates: dict[str, str]) -> dict | None:
    """Build the Secret to apply, or ``None`` when there is nothing to change.

    Args:
        name: The Secret name.
        namespace: Its namespace.
        existing: The live Secret, or ``None``.
        updates: Values to set, by key. Every other key keeps its value.

    Returns:
        A Secret manifest with the existing data, the updates and the keep annotation.
    """
    data = dict((existing or {}).get("data") or {})
    annotations = (existing or {}).get("metadata", {}).get("annotations") or {}
    if not updates and annotations.get("helm.sh/resource-policy") == "keep":
        return None
    for key, value in updates.items():
        data[key] = base64.b64encode(value.encode()).decode()
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name, "namespace": namespace, "annotations": _KEEP},
        "type": "Opaque",
        "data": data,
    }


def _apply(manifest: dict) -> None:
    # A client-side apply copies the values into the last-applied annotation.
    result = _kubectl("apply", *APPLY_ARGS, stdin=json.dumps(manifest))
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())


def ensure_kind_secrets(namespace: str, specs: tuple[LocalSecret, ...]) -> None:
    """Create every Secret that is missing, and add the keys a Secret lacks.

    Args:
        namespace: The namespace of the release.
        specs: The credentials from ``deploy/secrets.toml``.
    """
    for name in dict.fromkeys(s.secret for s in specs):
        existing = _read_secret(namespace, name)
        have = (existing or {}).get("data") or {}
        missing = {s.key: s.make() for s in specs if s.secret == name and s.key not in have}
        manifest = secret_manifest(name, namespace, existing, missing)
        if manifest is None:
            continue
        _apply(manifest)
        logger.info("Secret %s: generated %s.", name, ", ".join(missing) or "nothing, marked keep")


OIDC_PROJECT = "srdp"
OIDC_APP = "oauth2-proxy"
# oauth2-proxy accepts a user's token as a Bearer token (--skip-jwt-bearer-tokens) only when it is a JWT.
OIDC_ACCESS_FORMAT = "OIDC_TOKEN_TYPE_JWT"
# A hash of the stored client on the oauth2-proxy pods, so a new client restarts them.
OIDC_CLIENT_ANNOTATION = "checksum/oidc-client"
ZITADEL_WAIT_SECONDS = 300

ZitadelApi = Callable[[str, str, dict | None], dict]

# The fields that the oidc_config PUT of the management API accepts.
_OIDC_CONFIG_FIELDS = (
    "responseTypes",
    "grantTypes",
    "appType",
    "authMethodType",
    "postLogoutRedirectUris",
    "version",
    "devMode",
    "accessTokenType",
    "accessTokenRoleAssertion",
    "idTokenRoleAssertion",
    "idTokenUserinfoAssertion",
    "clockSkew",
    "additionalOrigins",
    "skipNativeAppSuccessPage",
    "backChannelLogoutUri",
    "loginVersion",
)


def _zitadel_api(auth_url: str, token: str, service: str = "management/v1") -> ZitadelApi:
    """Return a caller for a Zitadel API, the management API by default, that raises on an HTTP error."""

    def call(method: str, path: str, body: dict | None = None) -> dict:
        request = urllib.request.Request(  # noqa: S310  # https URL built from the configured domain
            f"{auth_url}/{service}/{path}",
            method=method,
            data=json.dumps(body or {}).encode() if method != "GET" else None,
            headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310
                return json.load(response)
        except urllib.error.HTTPError as err:
            msg = f"Zitadel {method} {path}: HTTP {err.code} {err.read().decode(errors='replace')}"
            raise RuntimeError(msg) from err

    return call


def zitadel_admin_api(domain: str, token: str) -> ZitadelApi:
    """Return a caller for the Zitadel admin API of ``auth.<domain>``."""
    return _zitadel_api(f"https://auth.{domain}", token, "admin/v1")


def _find_by_name(api: ZitadelApi, path: str, name: str) -> str | None:
    """Return the ID of the first project or app with exactly this name."""
    query = {"queries": [{"nameQuery": {"name": name, "method": "TEXT_QUERY_METHOD_EQUALS"}}]}
    result = api("POST", path, query).get("result") or []
    return result[0]["id"] if result else None


def _ensure_project(api: ZitadelApi, name: str) -> str:
    """Return the ID of the project with this name, created when it is missing."""
    project_id = _find_by_name(api, "projects/_search", name)
    if project_id is None:
        project_id = api("POST", "projects", {"name": name})["id"]
        logger.info("Created Zitadel project %s.", name)
    return project_id


def _ensure_app(api: ZitadelApi, project_id: str) -> tuple[str, str | None]:
    """Return the app ID and, only for a new app, its client secret."""
    app_id = _find_by_name(api, f"projects/{project_id}/apps/_search", OIDC_APP)
    if app_id is not None:
        return app_id, None
    created = api(
        "POST",
        f"projects/{project_id}/apps/oidc",
        {
            "name": OIDC_APP,
            "responseTypes": ["OIDC_RESPONSE_TYPE_CODE"],
            "grantTypes": ["OIDC_GRANT_TYPE_AUTHORIZATION_CODE"],
            "appType": "OIDC_APP_TYPE_WEB",
            "authMethodType": "OIDC_AUTH_METHOD_TYPE_BASIC",
            "accessTokenType": OIDC_ACCESS_FORMAT,
        },
    )
    logger.info("Created Zitadel app %s.", OIDC_APP)
    return created["appId"], created["clientSecret"]


def _sync_app_config(api: ZitadelApi, project_id: str, app_id: str, hosts: list[str]) -> str:
    """Add a callback for every gated host, make the access tokens JWTs, and return the client ID.

    The callbacks the app has stay.
    """
    config = api("GET", f"projects/{project_id}/apps/{app_id}", None)["app"]["oidcConfig"]
    have = set(config.get("redirectUris") or [])
    want = have | {f"https://{host}/oauth2/callback" for host in hosts}
    if want != have or config.get("accessTokenType") != OIDC_ACCESS_FORMAT:
        # The PUT replaces the whole config, so every other setting it accepts goes back unchanged.
        kept = {key: config[key] for key in _OIDC_CONFIG_FIELDS if key in config}
        body = {**kept, "redirectUris": sorted(want), "accessTokenType": OIDC_ACCESS_FORMAT}
        api("PUT", f"projects/{project_id}/apps/{app_id}/oidc_config", body)
        logger.info(
            "Updated the Zitadel app %s, new redirect URIs: %s.", OIDC_APP, ", ".join(sorted(want - have)) or "none"
        )
    return config["clientId"]


def usable_client_id(client_id: str | None, client_secret: str | None) -> str | None:
    """Return the stored client ID when its secret can sign in, or ``None``.

    A missing, empty or ``CHANGE_ME_`` secret cannot, so provisioning then makes a new one.
    """
    if not client_secret or client_secret.startswith("CHANGE_ME_"):
        return None
    return client_id


def provision_oidc(api: ZitadelApi, hosts: list[str], stored_client_id: str | None) -> tuple[str, str] | None:
    """Create or update the oauth2-proxy app in Zitadel.

    Args:
        api: A caller for the Zitadel management API with an admin token.
        hosts: Every hostname behind the login.
        stored_client_id: The client ID that oauth2-proxy has now with a usable secret, if any.

    Returns:
        The client ID and a secret to store, or ``None`` when oauth2-proxy already has this app.
    """
    project_id = _ensure_project(api, OIDC_PROJECT)
    app_id, secret = _ensure_app(api, project_id)
    client_id = _sync_app_config(api, project_id, app_id, hosts)
    if secret is None and client_id == stored_client_id:
        return None
    if secret is None:
        path = f"projects/{project_id}/apps/{app_id}/oidc_config/_generate_client_secret"
        secret = api("POST", path, {})["clientSecret"]
    return client_id, secret


def secret_value(namespace: str, name: str, key: str) -> str | None:
    """Return one decoded value of a Secret, or ``None`` when the Secret or key is missing."""
    existing = _read_secret(namespace, name)
    value = (existing or {}).get("data", {}).get(key)
    return base64.b64decode(value).decode() if value else None


def gated_hosts(namespace: str) -> list[str]:
    """Return the hosts behind the login, without duplicates.

    These are the hosts of ``auth-routes-ingress``, followed by the hosts of every
    Ingress in the namespace with the label ``srdp-oauth2-callback=true``.

    Raises:
        RuntimeError: When a kubectl call fails.
    """
    result = _kubectl("get", "ingress", "auth-routes-ingress", "--namespace", namespace, "--output", "json")
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    hosts = [rule["host"] for rule in json.loads(result.stdout)["spec"]["rules"]]
    labelled = _kubectl(
        "get", "ingress", "--namespace", namespace, "--selector", "srdp-oauth2-callback=true", "--output", "json"
    )
    if labelled.returncode != 0:
        raise RuntimeError(labelled.stderr.strip())
    for item in json.loads(labelled.stdout)["items"]:
        for rule in item["spec"]["rules"]:
            if rule["host"] not in hosts:
                hosts.append(rule["host"])
    return hosts


def _zitadel_ready(auth_url: str) -> bool:
    """Return whether Zitadel answers its health check, which it does only after its setup."""
    try:
        with urllib.request.urlopen(f"{auth_url}/debug/healthz", timeout=10) as response:  # noqa: S310
            return response.status == 200  # noqa: PLR2004
    except ssl.SSLCertVerificationError:
        raise
    except OSError:
        return False


def zitadel_admin(read_token: Callable[[], str | None], missing: str, domain: str) -> ZitadelApi:
    """Return the management API with the admin token, once Zitadel accepts it.

    The token is read again on every try, because Zitadel replaces it when it starts on a new database.
    A TLS error stops at once, because waiting does not fix a missing CA.
    """
    auth_url = f"https://auth.{domain}"
    deadline = time.monotonic() + ZITADEL_WAIT_SECONDS
    while True:
        token = (read_token() or "").strip()
        if token:
            api = _zitadel_api(auth_url, token)
            try:
                api("GET", "orgs/me", None)
            except ssl.SSLCertVerificationError:
                raise
            except (RuntimeError, OSError) as err:
                problem = f"Zitadel did not accept the admin token: {err}"
            else:
                return api
        elif _zitadel_ready(auth_url):
            # Zitadel writes the token during its setup, so a running Zitadel without it never writes it.
            raise RuntimeError(missing)
        else:
            problem = missing
        if time.monotonic() > deadline:
            raise RuntimeError(problem)
        time.sleep(5)


def compose_gated_hosts(routes: str, domain: str) -> list[str]:
    """Return the hosts of the Compose oauth2-proxy router, the hosts behind the login, without Zitadel's."""
    rule = re.search(r"^ {4}oauth2-proxy:\n(?: {6}.*\n)*? {6}rule: (.*)$", routes, re.MULTILINE)
    if rule is None:
        msg = "no oauth2-proxy router rule in the Traefik routes"
        raise RuntimeError(msg)
    hosts = [h.replace('{{ env "SRDP_DOMAIN" }}', domain) for h in re.findall(r"Host\(`([^`]*)`\)", rule[1])]
    return [h for h in hosts if h != f"auth.{domain}"]


def extra_gated_hosts(routes: str, domain: str) -> list[str]:
    """Return the hosts of every router named ``oauth2-proxy-*``, which also need a Zitadel callback."""
    rules = re.finditer(r"^ {4}oauth2-proxy-[\w-]+:\n(?: {6}.*\n)*? {6}rule: (.*)$", routes, re.MULTILINE)
    hosts = [
        h.replace('{{ env "SRDP_DOMAIN" }}', domain)
        for rule in rules
        for h in re.findall(r"Host\(`([^`]*)`\)", rule[1])
    ]
    return [h for h in dict.fromkeys(hosts) if h != f"auth.{domain}"]


def _read_private(path: Path) -> str | None:
    """Return the content of a token file and make it readable only by the user, or ``None`` when it is missing."""
    if not path.exists():
        return None
    path.chmod(0o600)
    return path.read_text()


def _compose_zitadel(env_path: Path, domain: str) -> ZitadelApi:
    """Return the management API of the Compose Zitadel, with the admin token that Zitadel writes on its first start."""
    # Outside the Compose folder, because zitadel-login mounts that folder and file modes do not hold on every Docker host.
    pat = env_path.parent.parent / "zitadel-admin" / "admin.pat"
    missing = f"{pat} not found. Zitadel writes it only on its first start, so start a new stack."
    return zitadel_admin(lambda: _read_private(pat), missing, domain)


def ensure_compose_oidc(env_path: Path, domain: str) -> None:
    """Create or update the oauth2-proxy app and save its client in ``.env``.

    Args:
        env_path: The Compose ``.env`` file. Zitadel writes ``admin.pat`` to ``deploy/zitadel-admin`` next to its folder.
        domain: The base domain from ``srdp.toml``, so Zitadel is ``auth.<domain>``.
    """
    api = _compose_zitadel(env_path, domain)
    text = env_path.read_text()
    hosts = compose_gated_hosts(TRAEFIK_ROUTES.read_text(), domain)
    for route_file in sorted(TRAEFIK_DYNAMIC_DIR.glob("*.yml")):
        if route_file != TRAEFIK_ROUTES:
            hosts += [h for h in extra_gated_hosts(route_file.read_text(), domain) if h not in hosts]
    stored = usable_client_id(env_value(text, "OAUTH2_PROXY_CLIENT_ID"), env_value(text, "OAUTH2_PROXY_CLIENT_SECRET"))
    client = provision_oidc(api, hosts, stored)
    if client is None:
        logger.info("oauth2-proxy already has the Zitadel app.")
        return
    client_id, client_secret = client
    _replace_env(
        env_path, set_env(text, {"OAUTH2_PROXY_CLIENT_ID": client_id, "OAUTH2_PROXY_CLIENT_SECRET": client_secret})
    )
    logger.info("Saved the OIDC client in %s.", env_path)


HR_READER_ROLE = "hr-reader"
# The service accounts of the platform, with the key suffix in the secrets file and whether they get HR_READER_ROLE.
DEMO_ACCOUNTS = (
    ("demo-client", "WITH_ROLE", True),
    ("demo-norole", "NO_ROLE", False),
    ("uc3-camel", "UC3", True),
)
DEMO_ACCOUNTS_FILE = "zitadel-service-accounts.secrets"
KIND_DEMO_ACCOUNTS_FILE = "zitadel-service-accounts-kind.secrets"
OEAPI_CONFIGMAP = "srdp-oeapi"
LOGIN_IDP = "Microsoft"
_EQUALS = "TEXT_QUERY_METHOD_EQUALS"
# The project fields that the project PUT of the management API accepts.
_PROJECT_FIELDS = ("name", "projectRoleCheck", "hasProjectCheck", "privateLabelingSetting")


@dataclass(frozen=True)
class DemoSetup:
    """The outcome of the platform setup in Zitadel.

    Attributes:
        project_id: The ID of the SRDP project, the audience of the access tokens.
        accounts: The text of the secrets file with the client ID and secret of each service account.
    """

    project_id: str
    accounts: str


def _ensure_role_assertion(api: ZitadelApi, project_id: str) -> None:
    """Make Zitadel return the user roles of the project during authentication."""
    project = api("GET", f"projects/{project_id}", None)["project"]
    if not project.get("projectRoleAssertion"):
        kept = {key: project[key] for key in _PROJECT_FIELDS if key in project}
        api("PUT", f"projects/{project_id}", {**kept, "projectRoleAssertion": True})
        logger.info("Zitadel project %s now returns the user roles.", OIDC_PROJECT)


def _ensure_role(api: ZitadelApi, project_id: str) -> None:
    """Add HR_READER_ROLE to the project when it is missing."""
    roles = api("POST", f"projects/{project_id}/roles/_search", {}).get("result") or []
    if HR_READER_ROLE not in {role["key"] for role in roles}:
        api("POST", f"projects/{project_id}/roles", {"roleKey": HR_READER_ROLE, "displayName": HR_READER_ROLE})
        logger.info("Added the role %s to Zitadel project %s.", HR_READER_ROLE, OIDC_PROJECT)


def _ensure_roles_in_token(api: ZitadelApi, project_id: str) -> None:
    """Put the user roles in the access token of the oauth2-proxy app."""
    app_id = _find_by_name(api, f"projects/{project_id}/apps/_search", OIDC_APP)
    if app_id is None:
        msg = f"Zitadel app {OIDC_APP} not found, run the oidc recipe first"
        raise RuntimeError(msg)
    config = api("GET", f"projects/{project_id}/apps/{app_id}", None)["app"]["oidcConfig"]
    if not config.get("accessTokenRoleAssertion"):
        # The PUT replaces the whole config, so every other setting it accepts goes back unchanged.
        kept = {key: config[key] for key in _OIDC_CONFIG_FIELDS if key in config}
        body = {**kept, "redirectUris": config.get("redirectUris") or [], "accessTokenRoleAssertion": True}
        api("PUT", f"projects/{project_id}/apps/{app_id}/oidc_config", body)
        logger.info("Zitadel app %s now puts the user roles in the access token.", OIDC_APP)


def _find_user(api: ZitadelApi, query: dict) -> str | None:
    """Return the ID of the first user that matches one user query, or ``None``."""
    result = api("POST", "users/_search", {"queries": [query]}).get("result") or []
    return result[0]["id"] if result else None


def _ensure_grant(api: ZitadelApi, user_id: str, project_id: str) -> None:
    """Give a user HR_READER_ROLE on the project, in its existing grant when it has one."""
    queries = [{"userIdQuery": {"userId": user_id}}, {"projectIdQuery": {"projectId": project_id}}]
    grants = api("POST", "users/grants/_search", {"queries": queries}).get("result") or []
    if not grants:
        api("POST", f"users/{user_id}/grants", {"projectId": project_id, "roleKeys": [HR_READER_ROLE]})
    elif HR_READER_ROLE not in grants[0].get("roleKeys", []):
        roles = [*grants[0].get("roleKeys", []), HR_READER_ROLE]
        api("PUT", f"users/{user_id}/grants/{grants[0]['id']}", {"roleKeys": roles})
    else:
        return
    logger.info("Gave user %s the role %s.", user_id, HR_READER_ROLE)


def _ensure_account(api: ZitadelApi, name: str, stored_secret: str | None) -> tuple[str, dict | None]:
    """Return the ID of a service account with JWTs, and its new client when it needs a new secret.

    A new account, or one whose secret is not stored, gets a new secret. That invalidates the old one.
    """
    user_id = _find_user(api, {"userNameQuery": {"userName": name, "method": _EQUALS}})
    created = user_id is None
    if user_id is None:
        body = {"userName": name, "name": name, "accessTokenType": "ACCESS_TOKEN_TYPE_JWT"}
        user_id = api("POST", "users/machine", body)["userId"]
        logger.info("Created Zitadel service account %s.", name)
    if not created and stored_secret:
        return user_id, None
    logger.info("Generating a client secret for %s.", name)
    return user_id, api("PUT", f"users/{user_id}/secret", {})


def has_old_prefix(old: str | None, name: str) -> bool:
    """Return whether ``old`` is ``name`` behind a prefix that ends in a hyphen."""
    return old is not None and old.endswith(f"-{name}")


def _remove_account(api: ZitadelApi, name: str) -> None:
    """Delete the user with this user name, when there is one."""
    user_id = _find_user(api, {"userNameQuery": {"userName": name, "method": _EQUALS}})
    if user_id is not None:
        api("DELETE", f"users/{user_id}", None)
        logger.info("Removed Zitadel service account %s.", name)


def provision_demo_accounts(api: ZitadelApi, stored_accounts: str, entra_user: str | None) -> DemoSetup:
    """Set the roles, the service accounts and their grants of the platform in Zitadel.

    Every step changes only what is missing, so a second run writes nothing.
    An account whose stored client ID is its name behind a prefix is deleted after the new account is set.

    Args:
        api: A caller for the Zitadel management API with an admin token.
        stored_accounts: The text of the secrets file of the service accounts, empty when there is none.
        entra_user: The email of the Entra test user, which gets the role once it has signed in, or ``None``.

    Returns:
        The project ID and the new text of the secrets file.

    Raises:
        RuntimeError: When the project or the oauth2-proxy app is missing.
    """
    project_id = _find_by_name(api, "projects/_search", OIDC_PROJECT)
    if project_id is None:
        msg = f"Zitadel project {OIDC_PROJECT} not found, run the oidc recipe first"
        raise RuntimeError(msg)
    _ensure_role_assertion(api, project_id)
    _ensure_role(api, project_id)
    _ensure_roles_in_token(api, project_id)
    accounts = stored_accounts
    for name, suffix, with_role in DEMO_ACCOUNTS:
        stored_id = env_value(stored_accounts, f"CLIENT_ID_{suffix}")
        stored_secret = env_value(stored_accounts, f"CLIENT_SECRET_{suffix}") if stored_id == name else None
        user_id, client = _ensure_account(api, name, stored_secret)
        if client is not None:
            new = {f"CLIENT_ID_{suffix}": client["clientId"], f"CLIENT_SECRET_{suffix}": client["clientSecret"]}
            accounts = set_env(accounts, new)
        if with_role:
            _ensure_grant(api, user_id, project_id)
        if stored_id and has_old_prefix(stored_id, name):
            _remove_account(api, stored_id)
    if entra_user:
        user_id = _find_user(api, {"emailQuery": {"emailAddress": entra_user, "method": _EQUALS}})
        if user_id is None:
            logger.info("%s has not signed in yet. Sign in with Microsoft once and run this again.", entra_user)
        else:
            _ensure_grant(api, user_id, project_id)
    return DemoSetup(project_id=project_id, accounts=accounts)


def ensure_entra_idp(admin: ZitadelApi, entra: str) -> None:
    """Add Entra ID as the IdP ``Microsoft`` of the Zitadel instance and show it on the login screen.

    Automatic creation stays off, so Zitadel asks for the name that Entra does not send.
    An existing IdP keeps its settings.

    Args:
        admin: A caller for the Zitadel admin API with an admin token.
        entra: The text of ``entra.secrets``, with the tenant, the client ID and the client secret.

    Raises:
        RuntimeError: A key is missing or empty. The message names the key and no value.
    """
    keys = ("ENTRA_TENANT_ID", "ENTRA_CLIENT_ID_ZITADEL", "ENTRA_CLIENT_SECRET_ZITADEL")
    values = {key: env_value(entra, key) for key in keys}
    missing = [key for key, value in values.items() if not value]
    if missing:
        msg = f"The Entra settings lack {', '.join(missing)}, so Zitadel gets no Entra IdP."
        raise RuntimeError(msg)
    query = {"queries": [{"idpNameQuery": {"name": LOGIN_IDP, "method": _EQUALS}}]}
    found = admin("POST", "idps/templates/_search", query).get("result") or []
    if found:
        idp_id = found[0]["id"]
    else:
        body = {
            "name": LOGIN_IDP,
            "clientId": values["ENTRA_CLIENT_ID_ZITADEL"],
            "clientSecret": values["ENTRA_CLIENT_SECRET_ZITADEL"],
            "tenant": {"tenantId": values["ENTRA_TENANT_ID"]},
            "emailVerified": True,
            "providerOptions": {
                "isLinkingAllowed": True,
                "isCreationAllowed": True,
                "isAutoCreation": False,
                "isAutoUpdate": False,
            },
        }
        idp_id = admin("POST", "idps/azure", body)["id"]
        logger.info("Added the IdP %s to Zitadel.", LOGIN_IDP)
    shown = admin("POST", "policies/login/idps/_search", {}).get("result") or []
    if idp_id not in {idp["idpId"] for idp in shown}:
        admin("POST", "policies/login/idps", {"idpId": idp_id})
        logger.info("The IdP %s is on the login screen.", LOGIN_IDP)


def _ensure_entra_login(secrets_dir: Path, domain: str, token: str) -> None:
    """Add the Entra IdP from ``entra.secrets`` in the folder, or log that the file is missing."""
    entra = _read_private(secrets_dir / "entra.secrets")
    if entra is None:
        logger.info("No entra.secrets in %s, so Zitadel gets no Entra IdP.", secrets_dir)
        return
    ensure_entra_idp(zitadel_admin_api(domain, token), entra)


def _write_private(path: Path, text: str) -> None:
    """Replace a file in the secrets folder in one step with mode 0600."""
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    with os.fdopen(fd, "w") as f:
        f.write(text)
    Path(tmp).chmod(0o600)
    Path(tmp).replace(path)


_UC3_ENV = {"UC3_CLIENT_ID": "CLIENT_ID_UC3", "UC3_CLIENT_SECRET": "CLIENT_SECRET_UC3"}


def uc3_env(accounts: str) -> dict[str, str]:
    """Return the ``.env`` variables of the UC3 client from the stored service accounts.

    Args:
        accounts: The text of the service accounts file.

    Returns:
        ``UC3_CLIENT_ID`` and ``UC3_CLIENT_SECRET`` with their values.

    Raises:
        RuntimeError: A key of the UC3 account is missing. The message names the key and no value.
    """
    values = {name: env_value(accounts, key) for name, key in _UC3_ENV.items()}
    missing = [_UC3_ENV[name] for name, value in values.items() if not value]
    if missing:
        msg = f"The service accounts lack {', '.join(missing)}, so .env gets no UC3 client."
        raise RuntimeError(msg)
    return {name: value for name, value in values.items() if value}


def ensure_compose_demo_accounts(env_path: Path, domain: str, secrets_dir: Path) -> None:
    """Set the Zitadel settings of the platform and save the project ID and the service accounts.

    Args:
        env_path: The Compose ``.env`` file, which gets ``SRDP_PROJECT_ID``.
        domain: The base domain from ``srdp.toml``, so Zitadel is ``auth.<domain>``.
        secrets_dir: The folder with ``entra.secrets`` and ``entra-user.secrets``, which gets the service accounts.
    """
    pat = env_path.parent.parent / "zitadel-admin" / "admin.pat"
    missing = f"{pat} not found. Zitadel writes it only on its first start, so start a new stack."
    api = zitadel_admin(lambda: _read_private(pat), missing, domain)
    accounts_path = secrets_dir / DEMO_ACCOUNTS_FILE
    stored = _read_private(accounts_path) or ""
    entra_user = env_value(_read_private(secrets_dir / "entra-user.secrets") or "", "ENTRA_USER_HR_DEMO")
    setup = provision_demo_accounts(api, stored, entra_user)
    if setup.accounts != stored:
        _write_private(accounts_path, setup.accounts)
        logger.info("Saved the service accounts in %s.", accounts_path)
    text = env_path.read_text()
    if env_value(text, "SRDP_PROJECT_ID") != setup.project_id:
        _replace_env(env_path, set_env(text, {"SRDP_PROJECT_ID": setup.project_id}))
        logger.info("Saved SRDP_PROJECT_ID in %s.", env_path)
    uc3 = uc3_env(setup.accounts)
    text = env_path.read_text()
    changed = [name for name, value in uc3.items() if env_value(text, name) != value]
    if changed:
        _replace_env(env_path, set_env(text, uc3))
        logger.info("Saved %s in %s.", ", ".join(changed), env_path)
    _ensure_entra_login(secrets_dir, domain, (_read_private(pat) or "").strip())


# The project whose ID is the audience of the tokens for Lakekeeper. It is not the project of the apps,
# so a token that a user gets for an app is no login for Lakekeeper.
LAKEKEEPER_PROJECT = "lakekeeper"
# The service accounts of Lakekeeper, and whether lakekeeper-init needs their user ID to give privileges.
LAKEKEEPER_ACCOUNTS = (("admin", False), ("writer", True), ("reader", True))


def lakekeeper_env(api: ZitadelApi, text: str) -> dict[str, str]:
    """Create what is missing in Zitadel for Lakekeeper, and return the ``.env`` variables that change.

    An account keeps its secret as long as ``.env`` holds it, because a new secret invalidates the old one.

    Args:
        api: A caller for the Zitadel management API with an admin token.
        text: The content of ``.env``.

    Returns:
        The project ID, and per account the client ID, the client secret and the user ID, without unchanged values.
    """
    values = {"LAKEKEEPER_PROJECT_ID": _ensure_project(api, LAKEKEEPER_PROJECT)}
    for account, needs_user_id in LAKEKEEPER_ACCOUNTS:
        name = f"lakekeeper-{account}"
        prefix = f"LAKEKEEPER_{account.upper()}"
        secret = env_value(text, f"{prefix}_CLIENT_SECRET")
        is_stored = usable_client_id(env_value(text, f"{prefix}_CLIENT_ID"), secret) == name
        user_id, client = _ensure_account(api, name, secret if is_stored else None)
        if client is not None:
            values[f"{prefix}_CLIENT_ID"] = client["clientId"]
            values[f"{prefix}_CLIENT_SECRET"] = client["clientSecret"]
        if needs_user_id:
            values[f"{prefix}_USER_ID"] = user_id
    return {name: value for name, value in values.items() if env_value(text, name) != value}


def ensure_compose_lakekeeper(env_path: Path, domain: str) -> None:
    """Create the project and the service accounts of Lakekeeper in Zitadel, and save them in ``.env``.

    Args:
        env_path: The Compose ``.env`` file.
        domain: The base domain from ``srdp.toml``, so Zitadel is ``auth.<domain>``.
    """
    api = _compose_zitadel(env_path, domain)
    text = env_path.read_text()
    changed = lakekeeper_env(api, text)
    if not changed:
        logger.info("%s already holds the accounts of Lakekeeper.", env_path)
        return
    _replace_env(env_path, set_env(text, changed))
    logger.info("Saved %s in %s.", ", ".join(changed), env_path)


OPENMETADATA_SECRETS_FILE = "openmetadata.secrets"
OPENMETADATA_PROFILE = "openmetadata"
OPENMETADATA_ADMIN_EMAIL = "admin@open-metadata.org"
OPENMETADATA_MODES = ("on", "sensor=on", "off")
_OPENMETADATA_SECRETS = ("OPENMETADATA_DB_PASSWORD", "OPENMETADATA_ADMIN_PASSWORD", "OPENMETADATA_FERNET_KEY")
_OPENMETADATA_PASSWORD_LENGTH = 24


def _openmetadata_password() -> str:
    """Return a 24-character password with an uppercase letter, a lowercase letter, a digit and one of ``!@#``."""
    chars = [
        secrets.choice(string.ascii_uppercase),
        secrets.choice(string.ascii_lowercase),
        secrets.choice(string.digits),
        secrets.choice("!@#"),
        *(secrets.choice(_ALNUM) for _ in range(_OPENMETADATA_PASSWORD_LENGTH - 4)),
    ]
    secrets.SystemRandom().shuffle(chars)
    return "".join(chars)


def openmetadata_env(text: str, stored: str, mode: str) -> dict[str, str]:
    """Return the ``.env`` values for an OpenMetadata mode.

    Args:
        text: The content of ``.env``.
        stored: The content of ``openmetadata.secrets``, or an empty string.
        mode: One of ``OPENMETADATA_MODES``.

    Returns:
        The variables to set. A secret comes from ``.env``, then from ``stored``, and otherwise is new.

    Raises:
        ValueError: When ``mode`` is not in ``OPENMETADATA_MODES``.
    """
    if mode not in OPENMETADATA_MODES:
        msg = f"Unknown OpenMetadata mode '{mode}', use one of {', '.join(OPENMETADATA_MODES)}"
        raise ValueError(msg)
    profiles = [p for p in (env_value(text, "COMPOSE_PROFILES") or "").split(",") if p]
    profiles = [p for p in dict.fromkeys(profiles) if p != OPENMETADATA_PROFILE]
    if mode == "off":
        return {"COMPOSE_PROFILES": ",".join(profiles), "OPENMETADATA_ENABLED": "false"}
    generators = {
        "OPENMETADATA_DB_PASSWORD": lambda: _alnum(32),
        "OPENMETADATA_ADMIN_PASSWORD": _openmetadata_password,
        "OPENMETADATA_FERNET_KEY": _fernet_key,
    }
    values = {
        name: env_value(text, name) or env_value(stored, name) or generators[name]() for name in _OPENMETADATA_SECRETS
    }
    enabled = "true" if mode == "sensor=on" else env_value(text, "OPENMETADATA_ENABLED") or "false"
    return {"COMPOSE_PROFILES": ",".join([*profiles, OPENMETADATA_PROFILE]), "OPENMETADATA_ENABLED": enabled, **values}


def ensure_openmetadata_env(env_path: Path, secrets_dir: Path, mode: str) -> None:
    """Set the OpenMetadata profile and sensor in ``.env`` and keep its secrets in ``openmetadata.secrets``.

    Args:
        env_path: The Compose ``.env`` file.
        secrets_dir: The folder for ``openmetadata.secrets``, made with mode 0700 when it is missing.
        mode: One of ``OPENMETADATA_MODES``.
    """
    text = env_path.read_text()
    secrets_path = secrets_dir / OPENMETADATA_SECRETS_FILE
    values = openmetadata_env(text, _read_private(secrets_path) or "", mode)
    if mode != "off":
        secrets_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        lines = {
            "OPENMETADATA_DB_PASSWORD": values["OPENMETADATA_DB_PASSWORD"],
            "OPENMETADATA_ADMIN_EMAIL": OPENMETADATA_ADMIN_EMAIL,
            "OPENMETADATA_ADMIN_PASSWORD": values["OPENMETADATA_ADMIN_PASSWORD"],
            "OPENMETADATA_FERNET_KEY": values["OPENMETADATA_FERNET_KEY"],
        }
        _write_private(secrets_path, "".join(f"{name}={value}\n" for name, value in lines.items()))
        logger.info("Saved %s in %s.", ", ".join(lines), secrets_path)
    _replace_env(env_path, set_env(text, values))
    logger.info("Set %s in %s.", ", ".join(values), env_path)


def ensure_kind_oidc(namespace: str, domain: str, secrets_dir: Path | None = None) -> None:
    """Create or update the oauth2-proxy app, store its client in ``srdp-oauth2-proxy`` and restart oauth2-proxy.

    Args:
        namespace: The namespace of the release.
        domain: The base domain from ``srdp.toml``, so Zitadel is ``auth.<domain>``.
        secrets_dir: The folder with ``entra.secrets`` for the Entra IdP, or None to set no IdP.

    Raises:
        RuntimeError: A Secret is missing, a key in ``entra.secrets`` is missing or a call fails.
    """
    # Check where the client goes first, because a new secret in Zitadel invalidates the old one.
    if _read_secret(namespace, "srdp-oauth2-proxy") is None:
        msg = "Secret srdp-oauth2-proxy not found, run `just local-deploy` first"
        raise RuntimeError(msg)
    api = zitadel_admin(
        lambda: secret_value(namespace, "iam-admin-pat", "pat"),
        "Secret iam-admin-pat not found, is Zitadel deployed?",
        domain,
    )
    client_id = secret_value(namespace, "srdp-oauth2-proxy", "client-id")
    client_secret = secret_value(namespace, "srdp-oauth2-proxy", "client-secret")
    client = provision_oidc(api, gated_hosts(namespace), usable_client_id(client_id, client_secret))
    if client is None and client_id and client_secret:
        logger.info("oauth2-proxy already has the Zitadel app.")
        client = (client_id, client_secret)
    elif client is not None:
        store_oidc_client(namespace, *client)
    if client is not None:
        roll_oauth2_proxy(namespace, *client)
    if secrets_dir is not None:
        token = (secret_value(namespace, "iam-admin-pat", "pat") or "").strip()
        _ensure_entra_login(secrets_dir, domain, token)


def _configmap_value(namespace: str, name: str, key: str) -> str | None:
    """Return one value of a ConfigMap, or ``None`` when the ConfigMap or key is missing."""
    result = _kubectl("get", "configmap", name, "--namespace", namespace, "--output", "json")
    if result.returncode != 0:
        if "NotFound" in result.stderr:
            return None
        raise RuntimeError(result.stderr.strip())
    return (json.loads(result.stdout).get("data") or {}).get(key)


def ensure_demo_project(api: ZitadelApi, namespace: str, accounts_path: Path, entra_user: str | None) -> DemoSetup:
    """Set the Zitadel settings of the platform, save the service accounts and the project ID.

    The project ID goes in ConfigMap ``srdp-oeapi``, without a secret. The API restarts when that ID changes.

    Args:
        api: A caller for the Zitadel management API with an admin token.
        namespace: The namespace of the release.
        accounts_path: The private file for the service accounts, made with its folder when missing.
        entra_user: The email of the Entra test user, which gets hr-reader once it has signed in, or None.

    Returns:
        The project ID and the text of the accounts file.

    Raises:
        RuntimeError: When ``kubectl`` fails to restart the API.
    """
    accounts_path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    stored = _read_private(accounts_path) or ""
    setup = provision_demo_accounts(api, stored, entra_user)
    if setup.accounts != stored:
        _write_private(accounts_path, setup.accounts)
        logger.info("Saved the service accounts in %s.", accounts_path)
    current = _configmap_value(namespace, OEAPI_CONFIGMAP, "project-id")
    if current == setup.project_id:
        return setup
    _apply(
        {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": OEAPI_CONFIGMAP, "namespace": namespace},
            "data": {"project-id": setup.project_id},
        }
    )
    logger.info("Saved the project ID in ConfigMap %s.", OEAPI_CONFIGMAP)
    result = _kubectl("rollout", "restart", "deployment", "api", "--namespace", namespace)
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    logger.info("The API restarts with the new project ID.")
    return setup


def ensure_kind_demo_accounts(namespace: str, domain: str, secrets_dir: Path) -> None:
    """Set the Zitadel settings of the platform in kind, save the service accounts and the project ID.

    Args:
        namespace: The namespace of the release.
        domain: The base domain from ``srdp.toml``, so Zitadel is ``auth.<domain>``.
        secrets_dir: The folder that gets the service accounts of kind, apart from those of Compose.
    """
    api = zitadel_admin(
        lambda: secret_value(namespace, "iam-admin-pat", "pat"),
        "Secret iam-admin-pat not found, is Zitadel deployed?",
        domain,
    )
    ensure_demo_project(api, namespace, secrets_dir / KIND_DEMO_ACCOUNTS_FILE, None)


def store_oidc_client(namespace: str, client_id: str, client_secret: str) -> None:
    """Put the OIDC client into ``srdp-oauth2-proxy``.

    Args:
        namespace: The namespace of the release.
        client_id: The client ID of the Zitadel app.
        client_secret: The client secret of the Zitadel app.
    """
    name = "srdp-oauth2-proxy"
    existing = _read_secret(namespace, name)
    if existing is None:
        msg = f"Secret {name} not found, run `just local-deploy` first"
        raise RuntimeError(msg)
    manifest = secret_manifest(name, namespace, existing, {"client-id": client_id, "client-secret": client_secret})
    if manifest is not None:
        _apply(manifest)
        logger.info("Stored the OIDC client in %s.", name)


def roll_oauth2_proxy(namespace: str, client_id: str, client_secret: str) -> None:
    """Restart oauth2-proxy once for each OIDC client, so a rerun retries a restart that failed.

    The pod template carries a hash of the client. The same hash changes nothing, a new one rolls the pods.

    Args:
        namespace: The namespace of the release.
        client_id: The client ID in ``srdp-oauth2-proxy``.
        client_secret: The client secret in ``srdp-oauth2-proxy``.
    """
    digest = hashlib.sha256(f"{client_id}:{client_secret}".encode()).hexdigest()[:16]
    patch = {"spec": {"template": {"metadata": {"annotations": {OIDC_CLIENT_ANNOTATION: digest}}}}}
    result = _kubectl(
        "patch",
        "deployment",
        "srdp-oauth2-proxy",
        "--namespace",
        namespace,
        "--type",
        "merge",
        "--patch",
        json.dumps(patch),
    )
    if result.returncode != 0:
        raise RuntimeError(result.stderr.strip())
    logger.info("oauth2-proxy runs with the stored OIDC client.")


def main(argv: list[str]) -> None:
    """Run one step for a local stack, as the usage message lists."""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    match argv:
        case ["compose", env_path, example_path]:
            write_env(Path(env_path), Path(example_path), without_scope(load_secrets()))
        case ["kind", namespace]:
            ensure_kind_secrets(namespace, without_scope(load_secrets()))
        case ["oidc-compose", env_path, domain]:
            ensure_compose_oidc(Path(env_path), domain)
        case ["oidc-kind", namespace, domain]:
            ensure_kind_oidc(namespace, domain)
        case ["oidc-kind", namespace, domain, secrets_dir]:
            ensure_kind_oidc(namespace, domain, Path(secrets_dir).expanduser())
        case ["lakekeeper-compose", env_path, domain]:
            ensure_compose_lakekeeper(Path(env_path), domain)
        case ["demo-accounts-compose", env_path, domain, secrets_dir]:
            ensure_compose_demo_accounts(Path(env_path), domain, Path(secrets_dir).expanduser())
        case ["demo-accounts-kind", namespace, domain, secrets_dir]:
            ensure_kind_demo_accounts(namespace, domain, Path(secrets_dir).expanduser())
        case ["openmetadata-env", env_path, secrets_dir, mode]:
            ensure_openmetadata_env(Path(env_path), Path(secrets_dir).expanduser(), mode)
        case _:
            sys.exit(
                "usage: local_secrets.py compose <env> <example> | kind <namespace>"
                " | oidc-compose <env> <domain> | oidc-kind <namespace> <domain> [<secrets-dir>]"
                " | lakekeeper-compose <env> <domain>"
                " | demo-accounts-compose <env> <domain> <secrets-dir> | demo-accounts-kind <namespace> <domain> <secrets-dir>"
                " | openmetadata-env <env> <secrets-dir> <mode>"
            )


if __name__ == "__main__":
    main(sys.argv[1:])
