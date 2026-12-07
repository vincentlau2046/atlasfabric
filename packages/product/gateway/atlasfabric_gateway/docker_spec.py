"""Shared contract for managed Docker launch specs and pack manifests."""
from __future__ import annotations


def _managed_options(args: list[str]) -> bool:
    # Allow only the options the product uses. Port publishing, networking,
    # labels, mount options and the image boundary belong to the launcher.
    seen = set()
    i = 0
    while i < len(args):
        flag, equals, value = args[i].partition("=")
        if flag in seen:
            return False
        seen.add(flag)
        if flag == "--gpus":
            if not equals:
                i += 1
                value = args[i] if i < len(args) else ""
            if not value.strip() or value.startswith("-"):
                return False
        elif flag != "--rm" or equals:
            return False
        i += 1
    return True


def validate(fields: dict, discriminator: str) -> list[tuple[str, str]]:
    """Return field/reason pairs without echoing potentially sensitive values."""
    issues = []
    allowed = {discriminator, "image", "container_port", "args", "volumes", "env", "docker_args"}
    for key in sorted(fields.keys() - allowed):
        issues.append((key, "unknown Docker field"))
    if fields.get(discriminator) != "docker":
        issues.append((discriminator, "must be 'docker'"))
    image = fields.get("image")
    if (not isinstance(image, str) or not image or image.startswith("-")
            or any(c.isspace() or c == "\x00" for c in image)):
        issues.append(("image", "must be a Docker image reference"))
    port = fields.get("container_port")
    if type(port) is not int or not 1 <= port <= 65535:
        issues.append(("container_port", "must be an integer in [1, 65535]"))
    for key in ("args", "docker_args"):
        args = fields.get(key, [])
        if not isinstance(args, list) or not all(isinstance(a, str) and a and "\x00" not in a for a in args):
            issues.append((key, "must be a list of non-empty strings"))
        elif key == "docker_args" and not _managed_options(args):
            issues.append((key, "only --gpus (with a value) and --rm are supported"))
    volumes = fields.get("volumes", [])
    if not isinstance(volumes, list):
        issues.append(("volumes", "must be a list of mount objects"))
    else:
        for index, vol in enumerate(volumes):
            key = f"volumes[{index}]"
            if not isinstance(vol, dict) or vol.keys() - {"host", "container", "read_only"}:
                issues.append((key, "must be an object with host, container and optional read_only"))
                continue
            for name, prefixes in (("host", ("/", "~/")), ("container", ("/",))):
                path = vol.get(name)
                if not isinstance(path, str) or not path.startswith(prefixes) or ":" in path or "\x00" in path:
                    issues.append((f"{key}.{name}", "must be a mount path without volume options"))
            if "read_only" in vol and not isinstance(vol["read_only"], bool):
                issues.append((f"{key}.read_only", "must be a boolean"))
    env = fields.get("env", {})
    if not isinstance(env, dict) or not all(
            isinstance(k, str) and k and "=" not in k and "\x00" not in k
            and isinstance(v, str) and "\x00" not in v for k, v in env.items()):
        issues.append(("env", "must map environment variable names to strings"))
    return issues
