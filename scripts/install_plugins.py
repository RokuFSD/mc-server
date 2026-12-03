#!/usr/bin/env python3
"""Install the plugin jars in plugins.json after verifying their pinned hashes."""

import hashlib
import json
import os
import re
import tempfile
import urllib.request
from pathlib import Path


BASE = Path("/opt/minecraft/paper")


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "mc-server-bootstrap"})
    return urllib.request.urlopen(request, timeout=120).read()


def install_plugins(base=BASE, download=fetch):
    manifest = json.loads((base / "plugins.json").read_text())
    plugins = manifest.get("plugins") if isinstance(manifest, dict) else None
    if not isinstance(plugins, list):
        raise SystemExit("plugins.json: plugins must be an array")

    plugin_dir = base / "plugins"
    plugin_dir.mkdir(parents=True, exist_ok=True)
    installed = []
    for pin in plugins:
        name = pin.get("name") if isinstance(pin, dict) else None
        url = pin.get("url") if isinstance(pin, dict) else None
        expected = pin.get("sha256") if isinstance(pin, dict) else None
        if (not isinstance(name, str) or not name or Path(name).name != name
                or not isinstance(url, str) or not url.startswith("https://")
                or not url.endswith(".jar") or not isinstance(expected, str)
                or re.fullmatch(r"[0-9a-f]{64}", expected) is None):
            raise SystemExit(f"invalid plugin pin: {pin!r}")

        jar = plugin_dir / f"{name}.jar"
        if jar.is_file() and hashlib.sha256(jar.read_bytes()).hexdigest() == expected:
            continue

        data = download(url)
        digest = hashlib.sha256(data).hexdigest()
        if digest != expected:
            raise SystemExit(f"{name}: sha256 {digest} != pinned {expected}")

        temporary = None
        try:
            with tempfile.NamedTemporaryFile(
                    dir=plugin_dir, prefix=f".{name}.", suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            os.replace(temporary, jar)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        installed.append(f"Installed {name} ({digest})")
    return installed


if __name__ == "__main__":
    for message in install_plugins():
        print(message)
