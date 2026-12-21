"""Restrict research credentials and workstation auto-start to the local API."""
import logging
import os
import re
import secrets
import stat


def _private_key(path):
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        info = path.lstat()
        if (not stat.S_ISREG(info.st_mode) or info.st_size > 256
                or (os.name != "nt" and (info.st_uid != os.getuid() or info.st_mode & 0o077))):
            raise ValueError("Unsafe key file.")
        key = path.read_text(encoding="ascii").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{32,128}", key):
            raise ValueError("Invalid key file.")
        return key
    with os.fdopen(fd, "w", encoding="ascii") as out:
        key = secrets.token_urlsafe(32)
        out.write(key)
    return key


def child_environment(env, name, root, *, local, crypto):
    clean = {k: v for k, v in env.items() if not k.upper().startswith(("RIE_", "INVEST_RIE_"))}
    if name != "api" or not local or env.get("INVEST_RIE_DISABLED") == "1":
        return clean
    private = {k: v for k, v in env.items() if k.startswith("RIE_BACKEND_") or k in ("RIE_TOKEN", "RIE_CONFIG")}
    # Preserve explicitly configured interactive gateways. Only the workstation file opts in.
    if private.get("RIE_CONFIG"):
        return {**clean, **private}
    config = root / "runtime" / "rie-local.toml"
    try:
        if not crypto or not config.is_file() or config.is_symlink():
            return clean
        if not private.get("RIE_TOKEN"):
            private["RIE_TOKEN"] = _private_key(config.with_name("rie-key.txt"))
    except (ValueError, OSError):
        logging.getLogger(__name__).warning("Private research disabled. Check the workstation key and config.")
        return clean
    return {**clean, **private, "RIE_CONFIG": str(config), "INVEST_RIE_AUTOMATIC": "1"}
