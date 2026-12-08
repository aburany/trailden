"""The development port in web/README.md is one the development settings trust (review 3, A8 = B4).

The README runs the development server on one port. The origin check (origin.py) refuses every unsafe
request whose ``Origin`` is not in ``CSRF_TRUSTED_ORIGINS``, port included. If the two ever differ, both
update buttons answer 403 on a developer's machine that follows the README.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
README = WEB / "README.md"
SECTION = "## Running it on your own machine"

# Loads the development settings of this checkout (its own web/src first), with no variable but PATH: a
# TRAILDEN_DEV_ORIGINS in the developer's shell must not decide the result.
SHOW = """
import importlib, json, sys
sys.path.insert(0, sys.argv[1])
m = importlib.import_module("trailden_web.settings_dev")
print(json.dumps(m.CSRF_TRUSTED_ORIGINS))
"""

LOCAL = r"(?:127\.0\.0\.1|localhost)"


def dev_section() -> str:
    text = README.read_text(encoding="utf-8")
    start = text.index(SECTION)
    end = text.find("\n## ", start + len(SECTION))
    return text[start:] if end == -1 else text[start:end]


def default_dev_origins() -> list[str]:
    command = [sys.executable, "-I", "-c", SHOW, str(WEB / "src")]
    reply = subprocess.run(command, env={"PATH": os.environ["PATH"]}, capture_output=True, text=True,
                           check=False)
    assert reply.returncode == 0, reply.stderr
    origins = json.loads(reply.stdout)
    assert isinstance(origins, list)
    return [str(origin) for origin in origins]


def test_the_readme_runs_the_development_server_on_one_port() -> None:
    ports = set(re.findall(rf"runserver\s+{LOCAL}:(\d+)", dev_section()))
    assert len(ports) == 1, f"the README's runserver lines name these ports: {sorted(ports)}"


def test_the_readme_port_is_trusted_by_the_development_settings() -> None:
    section = dev_section()
    ports = set(re.findall(rf"runserver\s+{LOCAL}:(\d+)", section))
    assert ports, "no runserver line found in the README's section on running it locally"
    # The port by both names (the SSH tunnel uses localhost), and every local address the section opens.
    wanted = {f"http://{host}:{port}" for port in ports for host in ("127.0.0.1", "localhost")}
    wanted |= set(re.findall(rf"http://{LOCAL}:\d+", section))
    trusted = default_dev_origins()
    missing = sorted(wanted - set(trusted))
    assert not missing, f"the README uses these origins, the development settings don't trust them: {missing}"
