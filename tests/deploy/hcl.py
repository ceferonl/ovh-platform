"""Read facts from OpenTofu HCL text in the deploy tests."""

import re

SENSITIVE_OUTPUT_NAME = re.compile(r"key|secret|kubeconfig|token|password")
OUTPUT_BLOCK = re.compile(r'^output "(\w+)" \{(.*?)^\}', re.DOTALL | re.MULTILINE)
SENSITIVE_TRUE = re.compile(r"^\s*sensitive\s*=\s*true$", re.MULTILINE)


def policy_actions(policy: str) -> set[str]:
    """Return the actions of every statement in an HCL S3 policy."""
    values = re.findall(r'\bAction\s*=\s*(\[[^\]]*\]|"[^"]*")', policy)
    return {action for value in values for action in re.findall(r'"([^"]+)"', value)}


def sensitive_outputs(text: str) -> dict[str, bool]:
    """Map the name of each output block to whether it sets sensitive = true."""
    return {name: bool(SENSITIVE_TRUE.search(body)) for name, body in OUTPUT_BLOCK.findall(text)}
