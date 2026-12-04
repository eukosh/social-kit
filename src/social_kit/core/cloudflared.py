"""Whether `cloudflared`, which carries local files to the platforms through a Quick Tunnel, is installed."""

import re
import shutil
import subprocess
import sys


def version() -> str | None:
    """Its version, "installed" when it won't say, or None when it isn't on PATH."""
    path = shutil.which("cloudflared")
    if not path:
        return None
    try:
        out = subprocess.run([path, "--version"], capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return "installed"
    found = re.search(r"\d+\.\d+\.\d+", out)
    return found[0] if found else "installed"


def install_line() -> str:
    if sys.platform == "darwin":
        return "brew install cloudflared"
    if sys.platform == "win32":
        return "winget install --id Cloudflare.cloudflared"
    return "install the cloudflared package from https://pkg.cloudflare.com (apt or rpm)"
