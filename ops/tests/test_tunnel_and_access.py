"""The web address (step 2): the Cloudflare package, the tunnel token and service, and the Access settings.

What needs the real container (apt, systemd, cloudflared itself, Cloudflare) can only run on the NAS and is
listed in ops/README.md. What can run here is: the pure helpers, the scripts end to end with the secrets in
a temporary folder, and the bootstrap steps with stand-ins for systemctl, curl, apt-get, getent, groupadd,
useradd and chown on the path. The tests never run as root: the real useradd, groupadd and chown are never
run, and the stand-in for chown only records what it was asked. Nothing here runs, installs or fakes
cloudflared, and nothing contacts Cloudflare.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import random
import re
import shutil
import stat
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from django.core.exceptions import ImproperlyConfigured

from trailden_web import envconf

OPS = Path(__file__).resolve().parents[1]
ROOT = OPS.parent
KEY = OPS / "keys" / "cloudflare-main.gpg"
UNIT = OPS / "systemd" / "trailden-tunnel.service"

# The key of https://pkg.cloudflare.com/cloudflared as downloaded on 4 December 2026. Cloudflare publishes no
# fingerprint, so these two values were taken from the file itself and are pinned in two places on purpose
# (here and in lib.sh): a change to the key has to be made twice, with intent.
KEY_SHA256 = "1bd95f4082b320d541bee351560fc2765aa9f9cd8efa4c9e32135e63f252721d"
KEY_FINGERPRINT = "CC94B39C77AE7342A68B89628A682D308D4E5E73"

LC_UTF8 = {"LC_ALL": "C.UTF-8"}  # so the scripts' own switch to the C locale is really exercised


def run_bash(snippet: str, conf: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-c", snippet, "_", *args], cwd=ROOT, capture_output=True,  # noqa: S603, S607
                          text=True, check=False,
                          env={**os.environ, "TRAINING_CONF_DIR": str(conf), **env})


def lib(snippet: str, conf: Path, *args: str, **env: str) -> subprocess.CompletedProcess[str]:
    return run_bash(f"source {OPS / 'lib.sh'}; {snippet}", conf, *args, **env)


# --- the signing key ---------------------------------------------------------------------------------------

def test_the_signing_key_is_the_pinned_one() -> None:
    assert hashlib.sha256(KEY.read_bytes()).hexdigest() == KEY_SHA256
    assert KEY.stat().st_size == 2279


def test_lib_pins_the_same_checksum(tmp_path: Path) -> None:
    assert lib('echo "$CLOUDFLARE_KEY_SHA256"', tmp_path).stdout == KEY_SHA256 + "\n"
    assert lib(f"key_matches_pin '{KEY}'", tmp_path).returncode == 0


@pytest.mark.skipif(shutil.which("gpg") is None, reason="gpg is not installed")
def test_the_signing_key_is_the_cloudflare_packaging_key(tmp_path: Path) -> None:
    home = tmp_path / "gnupg"
    home.mkdir(mode=0o700)  # a throwaway home: nothing touches the real keyring
    command = ["gpg", "--batch", "--show-keys", "--with-colons", "--with-fingerprint", str(KEY)]
    result = subprocess.run(command, env={**os.environ, "GNUPGHOME": str(home)},  # noqa: S603
                            capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stderr
    fingerprints = [line.split(":")[9] for line in result.stdout.splitlines() if line.startswith("fpr:")]
    assert fingerprints[0] == KEY_FINGERPRINT  # the first one is the primary key
    public = next(line for line in result.stdout.splitlines() if line.startswith("pub:"))
    assert public.split(":")[2] == "4096"
    assert "CloudFlare Software Packaging" in result.stdout


def test_a_key_that_is_not_the_pinned_one_is_never_installed(tmp_path: Path) -> None:
    other = tmp_path / "other.gpg"
    other.write_bytes(KEY.read_bytes() + b"\0")
    target = tmp_path / "keyring.gpg"
    result = lib(f"install_signing_key '{other}' '{target}'; echo $?", tmp_path)
    assert result.stdout == "2\n"
    assert not target.exists()
    assert lib(f"install_signing_key '{tmp_path / 'missing'}' '{target}'; echo $?", tmp_path).stdout == "2\n"


def test_the_pinned_key_is_installed_once(tmp_path: Path) -> None:
    target = tmp_path / "keyring.gpg"
    snippet = f"install_signing_key '{KEY}' '{target}'; echo \"$? $CHANGED\""
    assert lib(snippet, tmp_path).stdout == "0 1\n"
    assert target.read_bytes() == KEY.read_bytes()
    assert stat.S_IMODE(target.stat().st_mode) == 0o644
    first = target.stat().st_mtime_ns
    assert lib(snippet, tmp_path).stdout == "0 0\n"
    assert target.stat().st_mtime_ns == first
    target.write_bytes(b"changed on the NAS")  # a changed target is put right
    assert lib(snippet, tmp_path).stdout == "0 1\n"
    assert target.read_bytes() == KEY.read_bytes()


def test_the_package_line_is_cloudflares_for_noble(tmp_path: Path) -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("TRAINING_")}
    script = f"source {OPS / 'lib.sh'}; apt_source_line; echo; echo \"$APT_LIST\"; echo \"$KEYRING\""
    result = subprocess.run(["bash", "-c", script], env={**env, "TRAINING_CONF_DIR": str(tmp_path)},  # noqa: S603, S607
                            capture_output=True, text=True, check=False)
    line = ("deb [signed-by=/usr/share/keyrings/cloudflare-main.gpg] "
            "https://pkg.cloudflare.com/cloudflared noble main")
    assert result.stdout.splitlines() == [
        line,
        "/etc/apt/sources.list.d/cloudflared.list",
        "/usr/share/keyrings/cloudflare-main.gpg",
    ]


def test_os_codename(tmp_path: Path) -> None:
    release = tmp_path / "os-release"
    release.write_text('PRETTY_NAME="Ubuntu 24.04 LTS"\nVERSION_CODENAME=noble\nID=ubuntu\n')
    assert lib(f"os_codename '{release}'", tmp_path).stdout == "noble"
    release.write_text("VERSION_CODENAME=plucky\n")
    assert lib(f"os_codename '{release}'", tmp_path).stdout == "plucky"
    release.write_text("ID=ubuntu\n")
    assert lib(f"os_codename '{release}'", tmp_path).stdout == ""
    assert lib(f"os_codename '{tmp_path / 'nope'}'", tmp_path).stdout == ""


# --- versions ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize(("have", "need", "expected"), [
    ("2025.4.0", "2025.4.0", 0), ("2025.4.1", "2025.4.0", 0), ("2025.10.0", "2025.4.0", 0),
    ("2025.11.1", "2025.4.0", 0), ("2026.1.0", "2025.4.0", 0), ("2025.04.0", "2025.4.0", 0),
    ("2025.4", "2025.4.0", 0), ("2025.4.0.1", "2025.4.0", 0),
    ("2025.3.9", "2025.4.0", 1), ("2025.3.99", "2025.4.0", 1), ("2024.12.2", "2025.4.0", 1),
    ("1.0.0", "2025.4.0", 1), ("2025.4", "2025.4.0.1", 1), ("9.9.9", "10.0.0", 1),
    ("", "2025.4.0", 2), ("x", "2025.4.0", 2), ("2025.4.0-rc1", "2025.4.0", 2), ("2025..4", "2025.4.0", 2),
    ("2025.4.0", "", 2), ("99999999999999999999.0.0", "2025.4.0", 2), ("-1.0.0", "2025.4.0", 2),
])
def test_version_at_least(tmp_path: Path, have: str, need: str, expected: int) -> None:
    assert lib('version_at_least "$1" "$2"', tmp_path, have, need).returncode == expected


@pytest.mark.parametrize(("text", "expected"), [
    ("cloudflared version 2025.11.1 (built 2025-11-07-1234 UTC)", "2025.11.1"),
    ("2025.4.0", "2025.4.0"),
    ("cloudflared 2026.2.0", "2026.2.0"),
    ("version: 2025.4.0\nbuilt with go1.24.2", "2025.4.0"),  # the first one wins
    ("no digits here", None), ("1.2", None), ("", None), ("version 2025.4", None),
])
def test_version_from_text(tmp_path: Path, text: str, expected: str | None) -> None:
    result = lib('version_from_text "$1"', tmp_path, text)
    assert (result.stdout if result.returncode == 0 else None) == expected


# --- the tunnel token --------------------------------------------------------------------------------------

def realistic_token(length: int, seed: int) -> str:
    """Made up, shaped like a tunnel token: base64 of a small JSON object, padded to this length."""
    rng = random.Random(seed)  # noqa: S311 (made-up test data)
    secret = base64.b64encode(bytes(rng.randrange(256) for _ in range(32))).decode()
    body = json.dumps({"a": f"{rng.getrandbits(128):032x}",
                       "t": f"{rng.getrandbits(32):08x}-0000-4000-8000-{rng.getrandbits(48):012x}",
                       "s": secret}, separators=(",", ":"))
    token = base64.b64encode(body.encode()).decode()
    while len(token) < length:  # longer ones: more of the same kind of text
        token += base64.b64encode(rng.randbytes(24)).decode()
    return token[:length]


@pytest.mark.parametrize("length", [150, 168, 200, 260, 300, 400])
def test_realistic_tunnel_tokens_pass_the_secret_check(tmp_path: Path, length: int) -> None:
    token = realistic_token(length, seed=length)
    assert len(token) == length
    assert lib('valid_secret "$1"', tmp_path, token).returncode == 0


@pytest.mark.parametrize("value", [
    "sudo cloudflared service install eyJhIjoiMDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDEifQ==",
    "cloudflared tunnel run --token eyJhIjoiMDEyMzQ1Njc4OTAxMjM0NTY3ODkwMTIzNDU2Nzg5MDEifQ==",
    "eyJhIjoi MDEyMzQ1Njc4OTAx", 'eyJhIjoi"MDEyMzQ1Njc4OTAx', "eyJhIjoi'MDEyMzQ1Njc4OTAx",
    "eyJhIjoi$MDEyMzQ1Njc4OTAx", "eyJhIjoi`MDEyMzQ1Njc4OTAx", "eyJhIjoi\\MDEyMzQ1Njc4OTAx",
])
def test_a_pasted_install_command_or_a_quote_is_refused(tmp_path: Path, value: str) -> None:
    assert lib('valid_secret "$1"', tmp_path, value).returncode == 1


def set_secret(which: str, stdin: str, conf: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run([str(OPS / "set-secret.sh"), which], input=stdin, capture_output=True,  # noqa: S603
                          text=True, check=False, env={**os.environ, "TRAINING_CONF_DIR": str(conf)})


def test_the_tunnel_token_is_saved_in_a_file_of_its_own(tmp_path: Path) -> None:
    token = realistic_token(180, seed=1)
    result = set_secret("tunnel", f"  {token} \n", tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr
    assert token not in result.stdout + result.stderr
    assert re.search(r"^Tunnel token saved \(180 characters\):\s+ok$", result.stdout, re.MULTILINE)
    saved = tmp_path / "tunnel-token"
    assert saved.read_bytes() == token.encode()  # the token alone: no NAME=, no quotes, no line end
    assert stat.S_IMODE(saved.stat().st_mode) == 0o600
    # The web app reads secrets.env: the tunnel token must not be anywhere near it.
    assert not (tmp_path / "secrets.env").exists()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["tunnel-token"]  # no temporary file left
    assert "ops/bootstrap.sh" in result.stdout


def test_the_tunnel_token_does_not_touch_secrets_env(tmp_path: Path) -> None:
    (tmp_path / "secrets.env").write_text("GARMIN_API_KEY='keep-me-0123'\n")
    token = realistic_token(200, seed=2)
    assert set_secret("tunnel", token + "\n", tmp_path).returncode == 0
    assert (tmp_path / "secrets.env").read_text() == "GARMIN_API_KEY='keep-me-0123'\n"
    assert token not in (tmp_path / "secrets.env").read_text()


def test_a_new_tunnel_token_replaces_the_old_one(tmp_path: Path) -> None:
    assert set_secret("tunnel", realistic_token(180, seed=3) + "\n", tmp_path).returncode == 0
    second = realistic_token(190, seed=4)
    assert set_secret("tunnel", second + "\n", tmp_path).returncode == 0
    assert (tmp_path / "tunnel-token").read_bytes() == second.encode()
    assert sorted(path.name for path in tmp_path.iterdir()) == ["tunnel-token"]


def test_a_refused_tunnel_token_is_not_saved_or_shown(tmp_path: Path) -> None:
    command = "sudo cloudflared service install " + realistic_token(180, seed=5)
    result = set_secret("tunnel", command + "\n", tmp_path)
    assert result.returncode == 1
    assert "MARKER" not in result.stdout
    assert command not in result.stdout + result.stderr
    assert realistic_token(180, seed=5) not in result.stdout + result.stderr
    assert "not the install command" in result.stdout  # the hint says what to paste
    assert not (tmp_path / "tunnel-token").exists()
    assert not (tmp_path / "secrets.env").exists()


def test_a_refused_tunnel_token_leaves_the_old_one_alone(tmp_path: Path) -> None:
    assert set_secret("tunnel", realistic_token(180, seed=6) + "\n", tmp_path).returncode == 0
    assert set_secret("tunnel", "two words\n", tmp_path).returncode == 1
    assert (tmp_path / "tunnel-token").read_bytes() == realistic_token(180, seed=6).encode()


def test_the_tunnel_token_can_be_skipped(tmp_path: Path) -> None:
    result = set_secret("tunnel", "\n", tmp_path)
    assert result.returncode == 3
    assert "skipped. Later: ops/set-secret.sh tunnel" in result.stdout
    assert not (tmp_path / "tunnel-token").exists()


def test_an_unknown_secret_name_prints_the_usage(tmp_path: Path) -> None:
    result = set_secret("nope", "", tmp_path)
    assert result.returncode == 2
    assert "garmin|tunnel" in result.stdout


def test_write_token_file_writes_exactly_the_token(tmp_path: Path) -> None:
    target = tmp_path / "conf" / "tunnel-token"
    assert lib('write_token_file "$1" "$2"', tmp_path, str(target), "abc+/=123456").returncode == 0
    assert target.read_bytes() == b"abc+/=123456"
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert stat.S_IMODE(target.parent.stat().st_mode) == 0o700


# --- the unit ----------------------------------------------------------------------------------------------

def parse_unit(path: Path) -> dict[str, dict[str, list[str]]]:
    sections: dict[str, dict[str, list[str]]] = {}
    current: dict[str, list[str]] | None = None
    for raw in path.read_text().splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        assert not line.endswith("\\"), "line continuation"
        if line.startswith("[") and line.endswith("]"):
            current = sections.setdefault(line[1:-1], {})
            continue
        key, separator, value = line.partition("=")
        assert separator, line
        assert current is not None, line
        current.setdefault(key, []).append(value)
    return sections


def unit_code(path: Path) -> str:
    """The unit file without its comments (the comments name what is no longer used, in words)."""
    lines = path.read_text().splitlines()
    return "\n".join(line for line in lines if not line.lstrip().startswith(("#", ";")))


def test_the_tunnel_unit_reads_the_token_copy_as_a_user_of_its_own() -> None:
    unit = parse_unit(UNIT)
    service = unit["Service"]
    # A fixed system user, and the copy of the token that only root and that user can read. systemd's
    # credentials did not reach a service that isn't root in the NAS's Incus container (v0.2.1, with a dynamic
    # and a fixed user alike).
    assert service["User"] == ["trailden-tunnel"]
    assert service["Group"] == ["trailden-tunnel"]
    assert service["ExecStart"] == [
        "/usr/bin/cloudflared --no-autoupdate tunnel run --token-file /etc/trailden-tunnel/token"]
    assert "DynamicUser" not in service
    assert "LoadCredential" not in service
    assert "LoadCredentialEncrypted" not in service
    assert "SetCredential" not in service
    code = unit_code(UNIT)
    assert "CREDENTIALS_DIRECTORY" not in code
    assert "%d" not in code
    assert service["Type"] == ["simple"]
    assert service["Restart"] == ["on-failure"]
    assert unit["Unit"]["After"] == ["network-online.target"]
    assert unit["Unit"]["Wants"] == ["network-online.target"]
    assert unit["Install"]["WantedBy"] == ["multi-user.target"]


def test_the_tunnel_unit_has_no_token_and_no_settings_of_the_app() -> None:
    text = UNIT.read_text()
    service = parse_unit(UNIT)["Service"]
    # No token on a command line or in the environment, ever: only the file form of the option.
    assert not re.search(r"--token(?!-file)", text)
    assert not re.search(r"TUNNEL_TOKEN|service install", text)
    assert "Environment" not in service
    assert "EnvironmentFile" not in service  # not secrets.env, not app.env
    code = "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))
    assert "secrets.env" not in code  # (the comments say so, in words)
    assert "app.env" not in code
    assert not re.search(r"[A-Za-z0-9_+/=-]{40,}", text), "a long random-looking value"
    # Not the token file itself: that stays root's alone. The unit only names the copy.
    assert "/etc/training" not in code
    # A user of its own (not the app's), and nothing to write to.
    assert service["User"] != ["training"]
    assert "SupplementaryGroups" not in service
    assert "ReadWritePaths" not in service


def test_the_tunnel_unit_is_hardened() -> None:
    service = parse_unit(UNIT)["Service"]
    expected = {
        "NoNewPrivileges": "yes", "ProtectSystem": "strict", "ProtectHome": "yes", "PrivateTmp": "yes",
        "PrivateDevices": "yes", "ProtectKernelTunables": "yes", "ProtectKernelModules": "yes",
        "ProtectControlGroups": "yes", "LockPersonality": "yes", "RestrictSUIDSGID": "yes",
        "RestrictRealtime": "yes", "SystemCallArchitectures": "native", "UMask": "0077",
        "CapabilityBoundingSet": "", "MemoryDenyWriteExecute": "yes",
        # Go reads the interface list through a netlink socket.
        "RestrictAddressFamilies": "AF_UNIX AF_INET AF_INET6 AF_NETLINK",
    }
    for key, value in expected.items():
        assert service[key] == [value], key


def test_the_unit_agrees_with_lib_sh() -> None:
    env = {key: value for key, value in os.environ.items() if not key.startswith("TRAINING_")}
    names = ("CLOUDFLARED_BIN", "TUNNEL_UNIT", "TUNNEL_TOKEN_FILE", "SECRETS", "CLOUDFLARED_MIN_VERSION",
             "TUNNEL_USER", "TUNNEL_DIR", "TUNNEL_COPY")
    script = f"source {OPS / 'lib.sh'}; " + "; ".join(f'echo "${name}"' for name in names)
    result = subprocess.run(["bash", "-c", script], env=env,  # noqa: S603, S607
                            capture_output=True, text=True, check=False)
    binary, name, token_file, secrets, minimum, user, folder, copy = result.stdout.splitlines()
    service = parse_unit(UNIT)["Service"]
    assert service["ExecStart"][0].split()[0] == binary == "/usr/bin/cloudflared"
    assert service["ExecStart"][0].endswith(f" --token-file {copy}")
    assert service["User"] == service["Group"] == [user] == ["trailden-tunnel"]
    assert (folder, copy) == ("/etc/trailden-tunnel", "/etc/trailden-tunnel/token")
    assert name == UNIT.name == "trailden-tunnel.service"
    assert token_file == "/etc/training/tunnel-token"  # noqa: S105 (a path, not a secret)
    assert token_file != secrets  # a file of its own
    assert copy != token_file  # the unit reads the copy; the token file stays root's alone
    assert minimum == "2025.4.0"  # --token-file needs this or later (Cloudflare's run-parameters page)


@pytest.mark.parametrize("name", ["trailden-web.service", "trailden-worker.service"])
def test_the_app_units_never_read_the_tunnel_token(name: str) -> None:
    text = (OPS / "systemd" / name).read_text()
    assert "tunnel-token" not in text
    assert "/etc/trailden-tunnel" not in text  # not the copy either
    assert "LoadCredential" not in text
    service = parse_unit(OPS / "systemd" / name)["Service"]
    assert "SupplementaryGroups" not in service  # never in the tunnel's group
    assert service["EnvironmentFile"] == ["/etc/training/secrets.env", "-/etc/training/app.env"]


# --- a stand-in system for the bootstrap steps ---------------------------------------------------------

SYSTEMCTL = r"""#!/bin/bash
# Stand-in for systemctl. Every call is recorded. The files in $FAKE_STATE are the switches:
#   active       the unit runs (restart makes it so)      crash        restart leaves it stopped
#   flap         MainPID is a new number each time asked  start-fails  restart itself fails
echo "$*" >>"$FAKE_STATE/calls"
case "$1" in
    is-active) [[ -e $FAKE_STATE/active ]]; exit $? ;;
    restart | start)
        [[ -e $FAKE_STATE/start-fails ]] && exit 1
        rm -f "$FAKE_STATE/active"
        [[ -e $FAKE_STATE/crash ]] || touch "$FAKE_STATE/active"
        ;;
    show)
        if [[ "$*" == *MainPID* ]]; then
            if [[ -e $FAKE_STATE/flap ]]; then
                n=$(cat "$FAKE_STATE/pid" 2>/dev/null || echo 100)
                echo $((n + 1)) | tee "$FAKE_STATE/pid"
            elif [[ -e $FAKE_STATE/active ]]; then echo 4242
            else echo 0; fi
        else
            printf 'ActiveState=failed\nSubState=failed\nResult=exit-code\nExecMainStatus=1\n'
        fi
        ;;
esac
exit 0
"""
CURL = """#!/bin/bash
echo "curl $*" >>"$FAKE_STATE/calls"
if [[ -e $FAKE_STATE/healthy ]]; then echo ok; else exit 22; fi
"""
APT_GET = """#!/bin/bash
echo "apt-get $* [DEBIAN_FRONTEND=$DEBIAN_FRONTEND]" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/apt-fails ]] && exit 100
exit 0
"""
# The tunnel's user and group live in two made-up files, $FAKE_STATE/passwd and $FAKE_STATE/group: the
# stand-in for getent answers from them (for that one name; any other name goes to the real getent), and the
# stand-ins for groupadd and useradd add to them. A new group gets the id in $FAKE_STATE/gid, or the test
# user's own group id (then the files a test makes already have "the tunnel's group"). Nothing here touches
# the real user database.
GETENT = r"""#!/bin/bash
if [[ ${2:-} == trailden-tunnel ]]; then
    grep -m1 "^trailden-tunnel:" "$FAKE_STATE/$1" 2>/dev/null || exit 2
    exit 0
fi
exec /usr/bin/getent "$@"
"""
GROUPADD = r"""#!/bin/bash
echo "groupadd $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/groupadd-fails ]] && exit 9
gid=$(cat "$FAKE_STATE/gid" 2>/dev/null || id -g)
echo "${!#}:x:$gid:" >>"$FAKE_STATE/group"
"""
USERADD = r"""#!/bin/bash
echo "useradd $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/useradd-fails ]] && exit 9
echo "${!#}:x:$(id -u):$(id -g)::/nonexistent:/usr/sbin/nologin" >>"$FAKE_STATE/passwd"
"""
# A test never runs as root: this only records what it was asked, and changes nothing.
CHOWN = """#!/bin/bash
echo "chown $*" >>"$FAKE_STATE/calls"
[[ -e $FAKE_STATE/chown-fails ]] && exit 1
exit 0
"""
STAND_INS = (("systemctl", SYSTEMCTL), ("curl", CURL), ("apt-get", APT_GET), ("getent", GETENT),
             ("groupadd", GROUPADD), ("useradd", USERADD), ("chown", CHOWN))


@dataclass
class Box:
    root: Path
    conf: Path
    state: Path
    units: Path
    keyring: Path
    apt_list: Path
    os_release: Path
    log: Path
    tunnel_dir: Path  # stands in for /etc/trailden-tunnel; not made by the fixture

    def env(self, **extra: str) -> dict[str, str]:
        return {**os.environ, "TRAINING_CONF_DIR": str(self.conf), "TRAINING_LOG": str(self.log),
                "TRAINING_RELEASE_FILE": str(self.root / "release"), "TRAINING_UNIT_DIR": str(self.units),
                "TRAINING_KEYRING": str(self.keyring), "TRAINING_APT_LIST": str(self.apt_list),
                "TRAINING_OS_RELEASE": str(self.os_release), "TRAINING_TUNNEL_SETTLE": "0",
                "TRAINING_TUNNEL_DIR": str(self.tunnel_dir),
                "TRAINING_CLOUDFLARED_BIN": str(self.root / "no-cloudflared-here"),
                "TRAINING_HEALTH_WAIT": "1", "FAKE_STATE": str(self.state),
                "PATH": f"{self.root / 'bin'}:{os.environ['PATH']}", **extra}

    def run(self, snippet: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["bash", "-c", snippet], cwd=ROOT, env=self.env(**extra),  # noqa: S603, S607
                              capture_output=True, text=True, check=False)

    def step(self, name: str, **extra: str) -> subprocess.CompletedProcess[str]:
        return self.run(f"source {OPS / 'bootstrap.sh'}; {name}", **extra)

    def script(self, name: str, *args: str, stdin: str = "") -> subprocess.CompletedProcess[str]:
        return subprocess.run([str(OPS / name), *args], input=stdin, env=self.env(),  # noqa: S603
                              capture_output=True, text=True, check=False)

    def switch(self, name: str, on: bool = True) -> None:
        path = self.state / name
        if on:
            path.touch()
        else:
            path.unlink(missing_ok=True)

    def log_text(self) -> str:
        return self.log.read_text() if self.log.exists() else ""

    def calls(self) -> list[str]:
        """Every recorded call; the random part of a temporary file's name reads XXXXXX."""
        path = self.state / "calls"
        lines = path.read_text().splitlines() if path.exists() else []
        return [re.sub(r"/\.token\.[A-Za-z0-9]{6}$", "/.token.XXXXXX", line) for line in lines]

    def systemctl_calls(self) -> list[str]:
        """Only the stand-in for systemctl records a call without its program's name in front."""
        return [call for call in self.calls()
                if call.split()[0] not in ("groupadd", "useradd", "chown", "apt-get", "curl")]

    def has_tunnel_user(self, *, group: bool = True, user: bool = True, gid: int | None = None,
                        home: str = "/nonexistent", shell: str = "/usr/sbin/nologin") -> None:
        """A user and a group made earlier (by hand on the NAS, say)."""
        gid = os.getgid() if gid is None else gid
        if group:
            with (self.state / "group").open("a") as file:
                file.write(f"trailden-tunnel:x:{gid}:\n")
        if user:
            with (self.state / "passwd").open("a") as file:
                file.write(f"trailden-tunnel:x:{os.getuid()}:{gid}::{home}:{shell}\n")

    @property
    def copy(self) -> Path:
        return self.tunnel_dir / "token"

    def clear_calls(self) -> None:
        (self.state / "calls").unlink(missing_ok=True)

    @property
    def token_file(self) -> Path:
        return self.conf / "tunnel-token"

    def write_token(self, token: str) -> None:
        self.conf.mkdir(exist_ok=True)
        self.token_file.write_bytes(token.encode())
        self.token_file.chmod(0o600)


@pytest.fixture
def box(tmp_path: Path) -> Box:
    root = tmp_path
    for folder in ("bin", "state", "units", "conf"):
        (root / folder).mkdir()
    for name, text in STAND_INS:
        script = root / "bin" / name
        script.write_text(text)
        script.chmod(0o755)
    os_release = root / "os-release"
    os_release.write_text('NAME="Ubuntu"\nVERSION_ID="24.04"\nVERSION_CODENAME=noble\nID=ubuntu\n')
    return Box(root=root, conf=root / "conf", state=root / "state", units=root / "units",
               keyring=root / "cloudflare-main.gpg", apt_list=root / "cloudflared.list",
               os_release=os_release, log=root / "log", tunnel_dir=root / "trailden-tunnel")


TOKEN = realistic_token(180, seed=11)


def hash_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# --- bootstrap step: tunnel package (cloudflared itself is never run here) --------------------------------
# The box points the expected path at a file that doesn't exist. The step only runs the program when the one
# on the path IS the expected one, so even on a machine that has cloudflared installed (this one has) the real
# program is never started by a test.

NOT_THERE = r"cloudflared is (nowhere on the path|/\S+), the unit file runs {box}/no-cloudflared-here\n"


def test_the_package_step_refuses_a_system_that_is_not_noble(box: Box) -> None:
    box.os_release.write_text("VERSION_CODENAME=jammy\n")
    result = box.step("step_tunnel_package")
    assert result.returncode == 1
    assert re.match(r"tunnel package:\s+FAILED: this isn't Ubuntu 24\.04 \(noble\)", result.stdout)
    assert not box.keyring.exists()
    assert not box.apt_list.exists()
    assert box.calls() == []  # apt was never asked


def test_the_package_step_installs_the_key_and_the_list_then_asks_apt(box: Box) -> None:
    result = box.step("step_tunnel_package")
    # The stand-in apt installs nothing, so the step stops where the program should be. All before it is real.
    assert result.returncode == 1
    assert re.match(r"tunnel package:\s+FAILED: " + NOT_THERE.format(box=re.escape(str(box.root))),
                    result.stdout), result.stdout
    assert box.keyring.read_bytes() == KEY.read_bytes()
    assert stat.S_IMODE(box.keyring.stat().st_mode) == 0o644
    assert box.apt_list.read_text() == (
        f"deb [signed-by={box.keyring}] https://pkg.cloudflare.com/cloudflared noble main\n")
    update, install = box.calls()
    assert update.startswith("apt-get update -q ")
    assert install == ("apt-get install -y -q --no-install-recommends cloudflared "
                       "[DEBIAN_FRONTEND=noninteractive]")
    assert "apt-get failed" not in result.stdout


def test_a_second_run_of_the_package_step_leaves_the_key_and_the_list_alone(box: Box) -> None:
    first = box.step("step_tunnel_package")
    before = (box.keyring.stat().st_mtime_ns, box.apt_list.stat().st_mtime_ns)
    calls = box.calls()
    assert len(calls) == 2  # the step really got as far as apt, so the files were written by this step
    box.clear_calls()
    second = box.step("step_tunnel_package")
    assert (box.keyring.stat().st_mtime_ns, box.apt_list.stat().st_mtime_ns) == before
    assert box.calls() == calls  # the same two apt calls again: the program is still not there
    assert second.stdout == first.stdout
    assert second.returncode == first.returncode == 1


def test_the_package_step_says_so_when_apt_fails(box: Box) -> None:
    box.switch("apt-fails")
    result = box.step("step_tunnel_package")
    assert result.returncode == 1
    assert re.match(r"tunnel package:\s+FAILED: apt-get failed, see ", result.stdout)


def test_the_package_step_does_not_run_a_program_that_is_not_where_the_unit_expects_it(box: Box) -> None:
    stand_in = "cloudflared_version() { echo VERSION-PROBE-RAN >&2; return 1; }"
    probe = f"source {OPS / 'bootstrap.sh'}; {stand_in}; step_tunnel_package"
    result = box.run(probe)
    assert "VERSION-PROBE-RAN" not in result.stderr
    assert result.returncode == 1


# The three branches of the version check, with a stand-in for the installed program: a script that prints a
# version line and nothing else, at the path the box is told the unit file runs. The real cloudflared is still
# never started, and apt is the recording stand-in.


def install_stand_in(box: Box, version_line: str) -> dict[str, str]:
    program = box.root / "bin" / "cloudflared"
    program.write_text(f"#!/bin/bash\nprintf '%s\\n' '{version_line}'\n")
    program.chmod(0o755)
    return {"TRAINING_CLOUDFLARED_BIN": str(program.resolve())}


def test_an_installed_program_that_is_new_enough_is_left_alone(box: Box) -> None:
    there = install_stand_in(box, "cloudflared version 2026.10.4 (built 2026-10-20-1200 UTC)")
    result = box.step("step_tunnel_package", **there)
    assert result.returncode == 0, result.stdout
    assert re.fullmatch(r"tunnel package \(cloudflared 2026\.10\.4\): +ok\n", result.stdout)
    assert box.calls() == []  # apt was not asked


def test_an_installed_program_that_is_too_old_is_what_apt_is_asked_for(box: Box) -> None:
    there = install_stand_in(box, "cloudflared version 2025.3.1 (built 2025-03-20-1200 UTC)")
    result = box.step("step_tunnel_package", **there)
    update, install = box.calls()
    assert update.startswith("apt-get update -q ")
    assert install.startswith("apt-get install -y -q --no-install-recommends cloudflared ")
    # The stand-in apt installs nothing, so the program is still the old one.
    assert result.returncode == 1
    assert "cloudflared 2025.3.1 is older than 2025.4.0" in result.stdout


def test_an_installed_program_whose_version_cannot_be_read_is_never_upgraded(box: Box) -> None:
    # "apt-get install cloudflared" on a machine that has it upgrades it to the newest. If Cloudflare ever
    # changes what --version prints, every bootstrap, and so every update, would do that.
    there = install_stand_in(box, "cloudflared next (build a1b2c3)")
    result = box.step("step_tunnel_package", **there)
    assert box.calls() == []  # apt was not asked
    assert result.returncode == 0, result.stdout  # and it is not a failed step: the program is there
    [line] = result.stdout.splitlines()
    assert line.startswith("tunnel package (cloudflared is there, and left as it is: no N.N.N in what")
    assert '"cloudflared next (build a1b2c3)"' in line  # the words, to paste
    assert line.endswith(" ok")
    assert "warning: tunnel package: can't find N.N.N" in box.log_text()
    # Run again: the same, still without apt.
    again = box.step("step_tunnel_package", **there)
    assert (again.returncode, again.stdout, box.calls()) == (0, result.stdout, [])


def test_the_words_of_a_version_line_that_cannot_be_read_are_cut_down_before_they_are_printed(
    box: Box,
) -> None:
    there = install_stand_in(box, "cloud\x1b[31mflared `id` $(id) <b>" + "x" * 200)
    result = box.step("step_tunnel_package", **there)
    assert result.returncode == 0
    assert not re.search(r"[^A-Za-z0-9 ._:()+\-\"',/\n]", result.stdout), result.stdout
    assert len(result.stdout) < 300


def test_a_program_that_was_just_installed_and_cannot_be_read_is_not_a_failure_either(box: Box) -> None:
    # The program is missing, so apt is asked; this apt "installs" one whose version line is not understood.
    program = box.root / "bin" / "cloudflared"
    (box.root / "bin" / "apt-get").write_text(
        "#!/bin/bash\n"
        'echo "apt-get $*" >>"$FAKE_STATE/calls"\n'
        f"[[ $1 == install ]] && printf '#!/bin/bash\\necho cloudflared next\\n' >'{program}' "
        f"&& chmod 755 '{program}'\n"
        "exit 0\n"
    )
    result = box.step("step_tunnel_package", TRAINING_CLOUDFLARED_BIN=str(program.resolve()))
    assert [call.split()[1] for call in box.calls()] == ["update", "install"]
    assert result.returncode == 0, result.stdout
    assert "left as it is" in result.stdout


@pytest.mark.skipif(not Path("/usr/local/bin/cloudflared").is_symlink(), reason="no link of that kind here")
def test_a_link_to_the_package_path_counts_as_the_package_path(tmp_path: Path) -> None:
    # This machine has /usr/local/bin/cloudflared -> /usr/bin/cloudflared: found by name, then resolved.
    assert lib("cloudflared_path", tmp_path).stdout == "/usr/bin/cloudflared\n"


def test_the_package_step_checks_the_program_and_its_version_by_name() -> None:
    text = (OPS / "bootstrap.sh").read_text()
    # cloudflared_path: where it is on the path, links followed
    assert "command -v cloudflared" in (OPS / "lib.sh").read_text()
    for part in ('found=$(cloudflared_path)', '[[ $found == "$CLOUDFLARED_BIN" ]]',
                 'version_at_least "$have" "$CLOUDFLARED_MIN_VERSION"', "--no-install-recommends cloudflared",
                 "DEBIAN_FRONTEND=noninteractive", "</dev/null >>\"$LOG\" 2>&1"):
        assert part in text, part
    # The download of the key is not part of setup: the NAS only copies the file from the repo.
    assert "cloudflare-main.gpg" in text
    assert not re.search(r"curl[^\n]*cloudflare-main\.gpg|wget", text)


def test_the_packages_step_keeps_the_key_current_before_apt_reads_the_list(tmp_path: Path) -> None:
    text = (OPS / "bootstrap.sh").read_text()
    start = text.index("step_packages() {")
    body = text[start:text.index("\n}\n", start)]
    assert body.index("install_signing_key") < body.index("{ apt-get update -q")


# --- bootstrap step: tunnel -------------------------------------------------------------------------------

def test_without_a_token_the_tunnel_step_waits_and_touches_nothing(box: Box) -> None:
    result = box.step("step_tunnel")
    assert result.returncode == 0
    assert result.stdout == "tunnel: waiting for the token (ops/set-secret.sh tunnel)\n"
    assert box.calls() == []  # no systemctl at all, and no user made
    assert list(box.units.iterdir()) == []
    assert not (box.conf / "tunnel-token.sha256").exists()
    assert not box.tunnel_dir.exists()


MAKE_GROUP = "groupadd --system trailden-tunnel"
MAKE_USER = ("useradd --system --gid trailden-tunnel --no-create-home --home-dir /nonexistent "
             "--shell /usr/sbin/nologin trailden-tunnel")
STARTED = [
    "daemon-reload", "enable trailden-tunnel.service", "is-active --quiet trailden-tunnel.service",
    "restart trailden-tunnel.service", "show -p MainPID --value trailden-tunnel.service",
    "show -p MainPID --value trailden-tunnel.service", "is-active --quiet trailden-tunnel.service",
]


def chown_copy(box: Box) -> str:
    """The temporary copy is given the tunnel's group before it is made readable and renamed into place."""
    return f"chown -- root:trailden-tunnel {box.tunnel_dir}/.token.XXXXXX"


def assert_copy_is_right(box: Box, token: bytes) -> None:
    assert box.copy.read_bytes() == token  # exactly the bytes of the token file
    assert not box.copy.is_symlink()
    assert stat.S_IMODE(box.copy.stat().st_mode) == 0o640
    assert box.copy.stat().st_uid == os.getuid()  # root, on the NAS: whoever runs the step
    assert stat.S_IMODE(box.tunnel_dir.stat().st_mode) == 0o750
    assert not box.tunnel_dir.is_symlink()
    assert sorted(path.name for path in box.tunnel_dir.iterdir()) == ["token"]  # no temporary file left


def test_the_tunnel_step_installs_enables_and_starts_it(box: Box) -> None:
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert result.returncode == 0, result.stdout
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", result.stdout), result.stdout
    installed = box.units / "trailden-tunnel.service"
    assert installed.read_bytes() == UNIT.read_bytes()
    assert stat.S_IMODE(installed.stat().st_mode) == 0o644
    # The user, the folder and the copy first, then the unit.
    assert box.calls() == [MAKE_GROUP, MAKE_USER, chown_copy(box), *STARTED]
    assert_copy_is_right(box, TOKEN.encode())
    # The marker is the token file's hash. It is root-only, and nothing prints it or the token.
    marker = box.conf / "tunnel-token.sha256"
    assert marker.read_text() == hash_of(box.token_file) + "\n"
    assert stat.S_IMODE(marker.stat().st_mode) == 0o600
    assert stat.S_IMODE(box.token_file.stat().st_mode) == 0o600  # the token file itself stays root's alone
    everything = result.stdout + result.stderr + box.log_text() + "\n".join(box.calls())
    assert TOKEN not in everything
    assert hash_of(box.token_file) not in everything


def test_a_second_run_changes_nothing(box: Box) -> None:
    box.write_token(TOKEN)
    box.step("step_tunnel")
    box.clear_calls()
    before = (box.copy.stat().st_ino, box.copy.stat().st_mtime_ns)
    result = box.step("step_tunnel")
    assert re.fullmatch(r"tunnel \(running\):\s+ok\n", result.stdout), result.stdout
    # No user made, nothing chowned or rewritten, no restart.
    assert box.calls() == ["enable trailden-tunnel.service", "is-active --quiet trailden-tunnel.service"]
    assert (box.copy.stat().st_ino, box.copy.stat().st_mtime_ns) == before


@pytest.mark.parametrize(("there", "expected"), [
    ({"group": False, "user": False}, [MAKE_GROUP, MAKE_USER]),
    ({"group": True, "user": False}, [MAKE_USER]),  # a run that stopped half-way: the group alone
    ({"group": False, "user": True}, [MAKE_GROUP]),
    ({"group": True, "user": True}, []),
    # Made by hand with a login shell and a home: still fine, just used.
    ({"group": True, "user": True, "home": "/home/trailden-tunnel", "shell": "/bin/bash"}, []),
])
def test_the_tunnels_user_and_group_are_made_only_when_missing(
        box: Box, there: dict[str, Any], expected: list[str]) -> None:
    box.has_tunnel_user(**there)
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert result.returncode == 0, result.stdout
    made = [call for call in box.calls() if call.startswith(("groupadd", "useradd"))]
    assert made == expected


def test_a_user_folder_and_copy_made_by_hand_are_used_as_they_are(box: Box) -> None:
    # What Ákos made on the NAS on 8 December: the user, the folder (root:trailden-tunnel 750) and the copy
    # (root:trailden-tunnel 640). Nothing of it is made again, given another owner or rewritten.
    box.has_tunnel_user()
    box.write_token(TOKEN)
    box.tunnel_dir.mkdir(mode=0o750)
    box.copy.write_bytes(TOKEN.encode())
    box.copy.chmod(0o640)
    before = (box.copy.stat().st_ino, box.copy.stat().st_mtime_ns)
    result = box.step("step_tunnel")
    assert result.returncode == 0, result.stdout
    assert box.calls() == STARTED  # the new unit file is what restarts it here
    assert (box.copy.stat().st_ino, box.copy.stat().st_mtime_ns) == before
    assert_copy_is_right(box, TOKEN.encode())


def test_a_folder_with_another_group_or_mode_is_given_the_tunnels(box: Box) -> None:
    box.has_tunnel_user(gid=4242)  # not the group the test's files have
    box.write_token(TOKEN)
    box.tunnel_dir.mkdir(mode=0o700)
    result = box.step("step_tunnel")
    assert result.returncode == 0, result.stdout
    calls = box.calls()
    folder = f"chown -- root:trailden-tunnel {box.tunnel_dir}"
    assert calls[:2] == [folder, chown_copy(box)]
    assert stat.S_IMODE(box.tunnel_dir.stat().st_mode) == 0o750


def test_a_first_install_on_the_nas_makes_the_group_user_folder_and_copy_in_that_order(box: Box) -> None:
    # As on the NAS: a new group gets an id root's new folder doesn't have, so the folder is given it too.
    (box.state / "gid").write_text("4242\n")
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert result.returncode == 0, result.stdout
    folder = f"chown -- root:trailden-tunnel {box.tunnel_dir}"
    assert box.calls() == [MAKE_GROUP, MAKE_USER, folder, chown_copy(box), *STARTED]
    assert box.copy.read_bytes() == TOKEN.encode()
    assert stat.S_IMODE(box.tunnel_dir.stat().st_mode) == 0o750
    assert stat.S_IMODE(box.copy.stat().st_mode) == 0o640


def test_a_new_token_rewrites_the_copy_and_restarts_the_tunnel(box: Box) -> None:
    box.write_token(TOKEN)
    box.step("step_tunnel")
    box.clear_calls()
    second = realistic_token(190, seed=12)
    box.write_token(second)
    result = box.step("step_tunnel")
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", result.stdout), result.stdout
    assert box.calls()[0] == chown_copy(box)
    assert "restart trailden-tunnel.service" in box.calls()
    assert (box.conf / "tunnel-token.sha256").read_text() == hash_of(box.token_file) + "\n"
    assert_copy_is_right(box, second.encode())
    everything = result.stdout + result.stderr + box.log_text() + "\n".join(box.calls())
    assert second not in everything
    assert TOKEN not in everything


def spoil_copy(box: Box, how: str) -> Path | None:
    elsewhere = box.root / "elsewhere"
    if how == "deleted":
        box.copy.unlink()
    elif how == "changed":
        box.copy.write_bytes(b"something else entirely")
    elif how == "cut short":
        box.copy.write_bytes(TOKEN.encode()[:100])
    elif how == "mode":
        box.copy.chmod(0o644)
    elif how == "link":
        elsewhere.write_text("not the tunnel's\n")
        box.copy.unlink()
        box.copy.symlink_to(elsewhere)
        return elsewhere
    return None


@pytest.mark.parametrize("how", ["deleted", "changed", "cut short", "mode", "link"])
def test_a_copy_that_is_not_right_is_written_again_and_restarts_the_tunnel(box: Box, how: str) -> None:
    # The marker (the token file's hash) has not changed, and the tunnel runs: only the copy says to restart.
    box.write_token(TOKEN)
    box.step("step_tunnel")
    box.clear_calls()
    elsewhere = spoil_copy(box, how)
    result = box.step("step_tunnel")
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", result.stdout), result.stdout
    assert box.calls() == [chown_copy(box), "enable trailden-tunnel.service",
                           "is-active --quiet trailden-tunnel.service", *STARTED[3:]]
    assert_copy_is_right(box, TOKEN.encode())
    if elsewhere is not None:  # the link was replaced, never followed
        assert elsewhere.read_text() == "not the tunnel's\n"
    assert TOKEN not in result.stdout + result.stderr + box.log_text() + "\n".join(box.calls())


FOLDER_REFUSED = (r"tunnel:\s+FAILED: {folder} is a link, isn't a folder, or isn't root's own "
                  r"\(only root may write it\)\. It is left as it is: look at it, then remove it and run "
                  r"ops/bootstrap\.sh again\.\n")


def assert_folder_refused(box: Box, result: subprocess.CompletedProcess[str]) -> None:
    assert result.returncode == 1
    expected = FOLDER_REFUSED.format(folder=re.escape(str(box.tunnel_dir)))
    assert re.fullmatch(expected, result.stdout), result.stdout
    assert box.systemctl_calls() == []  # no unit installed, nothing started
    assert not [call for call in box.calls() if call.startswith("chown")]
    assert list(box.units.iterdir()) == []
    assert TOKEN not in result.stdout + result.stderr + box.log_text()


def test_a_link_at_the_tunnel_folder_is_refused_and_never_followed(box: Box) -> None:
    elsewhere = box.root / "elsewhere"
    elsewhere.mkdir(mode=0o750)
    box.tunnel_dir.symlink_to(elsewhere)
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert_folder_refused(box, result)
    assert box.tunnel_dir.is_symlink()
    assert list(elsewhere.iterdir()) == []
    assert stat.S_IMODE(elsewhere.stat().st_mode) == 0o750


def test_a_tunnel_folder_that_others_can_write_is_refused_as_it_is(box: Box) -> None:
    box.tunnel_dir.mkdir()
    box.tunnel_dir.chmod(0o770)
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert_folder_refused(box, result)
    assert stat.S_IMODE(box.tunnel_dir.stat().st_mode) == 0o770  # looked at, never put right
    assert list(box.tunnel_dir.iterdir()) == []


def test_a_tunnel_folder_somebody_else_owns_is_refused(box: Box) -> None:
    box.tunnel_dir.mkdir(mode=0o750)
    # What a folder owned by another user looks like to the check (a real chown needs root).
    (box.root / "bin" / "stat").write_text(
        f"#!/bin/bash\nif [[ \"$*\" == *\"%u %a\"* && \"$*\" == *'{box.tunnel_dir}'* ]]; then "
        "echo '4242 750'; exit 0; fi\nexec /usr/bin/stat \"$@\"\n")
    (box.root / "bin" / "stat").chmod(0o755)
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert_folder_refused(box, result)
    assert list(box.tunnel_dir.iterdir()) == []


def test_a_file_where_the_tunnel_folder_belongs_is_refused(box: Box) -> None:
    box.tunnel_dir.write_text("a file\n")
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert_folder_refused(box, result)
    assert box.tunnel_dir.read_text() == "a file\n"


@pytest.mark.parametrize(("switch", "message"), [
    ("groupadd-fails", "can't make the group trailden-tunnel (groupadd), see "),
    ("useradd-fails", "can't make the user trailden-tunnel (useradd), see "),
])
def test_a_user_that_cannot_be_made_stops_the_step_before_anything_else(
        box: Box, switch: str, message: str) -> None:
    box.switch(switch)
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert re.match(r"tunnel:\s+FAILED: " + re.escape(message), result.stdout), result.stdout
    assert box.systemctl_calls() == []
    assert not box.tunnel_dir.exists()


def test_a_copy_that_cannot_be_given_its_group_is_not_left_behind(box: Box) -> None:
    box.switch("chown-fails")
    box.write_token(TOKEN)
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert re.fullmatch(r"tunnel:\s+FAILED: can't write the token's copy " + re.escape(str(box.copy)) + r"\n",
                        result.stdout), result.stdout
    assert list(box.tunnel_dir.iterdir()) == []  # neither the copy nor the temporary file
    assert box.systemctl_calls() == []
    assert TOKEN not in result.stdout + result.stderr + box.log_text()


def test_a_changed_unit_file_is_installed_and_restarts_the_tunnel(box: Box) -> None:
    box.write_token(TOKEN)
    box.step("step_tunnel")
    box.clear_calls()
    (box.units / "trailden-tunnel.service").write_text("[Service]\nsomething old\n")
    result = box.step("step_tunnel")
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", result.stdout), result.stdout
    assert (box.units / "trailden-tunnel.service").read_bytes() == UNIT.read_bytes()
    assert box.calls()[0] == "daemon-reload"
    assert "restart trailden-tunnel.service" in box.calls()


def test_a_stopped_tunnel_is_started_again(box: Box) -> None:
    box.write_token(TOKEN)
    box.step("step_tunnel")
    box.clear_calls()
    box.switch("active", on=False)
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", box.step("step_tunnel").stdout)
    assert "restart trailden-tunnel.service" in box.calls()


def test_a_tunnel_that_stops_at_once_is_a_failure_and_leaves_no_marker(box: Box) -> None:
    box.write_token(TOKEN)
    box.switch("crash")
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert re.match(r"tunnel:\s+FAILED: doesn't stay up\. Most likely the token is wrong or cut short: "
                    r"run ops/set-secret\.sh tunnel again\. Codes:\n", result.stdout), result.stdout
    assert ("  trailden-tunnel.service: ActiveState=failed SubState=failed Result=exit-code "
            "ExecMainStatus=1") in result.stdout
    assert not (box.conf / "tunnel-token.sha256").exists()  # so the next run tries again
    assert TOKEN not in result.stdout + result.stderr + box.log_text()
    box.switch("crash", on=False)
    box.clear_calls()
    assert re.fullmatch(r"tunnel \(running, started\):\s+ok\n", box.step("step_tunnel").stdout)


def test_a_tunnel_that_keeps_restarting_is_a_failure(box: Box) -> None:
    # "Active" for a moment before every restart, but never the same process twice.
    box.write_token(TOKEN)
    box.switch("flap")
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert "doesn't stay up" in result.stdout
    assert not (box.conf / "tunnel-token.sha256").exists()


def test_a_restart_that_fails_is_reported_with_the_codes(box: Box) -> None:
    box.write_token(TOKEN)
    box.switch("start-fails")
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert re.match(r"tunnel:\s+FAILED: restart failed, see ", result.stdout)
    assert "ExecMainStatus=1" in result.stdout


def test_a_token_file_with_odd_characters_is_refused_without_showing_it(box: Box) -> None:
    box.write_token("cloudflared service install MARKER-" + "A" * 150)
    result = box.step("step_tunnel")
    assert result.returncode == 1
    assert re.match(r"tunnel:\s+FAILED: .*has unexpected characters or length\. "
                    r"Run ops/set-secret\.sh tunnel again", result.stdout)
    assert "MARKER" not in result.stdout + result.stderr + box.log_text()
    assert box.calls() == []
    assert not box.tunnel_dir.exists()  # no copy of a refused token


def test_a_token_file_with_the_wrong_mode_is_put_right(box: Box) -> None:
    box.write_token(TOKEN)
    box.token_file.chmod(0o644)
    assert box.step("step_tunnel").returncode == 0
    assert stat.S_IMODE(box.token_file.stat().st_mode) == 0o600


def test_a_token_file_with_a_line_end_is_accepted(box: Box) -> None:
    # A hand-made file: the check reads it as the shell does. (set-secret.sh never writes the line end.)
    box.write_token(TOKEN + "\n")
    assert box.step("step_tunnel").returncode == 0
    assert_copy_is_right(box, (TOKEN + "\n").encode())  # the copy holds the very same bytes


# --- set-config.sh access -------------------------------------------------------------------------------

TEAM, AUD, EMAIL = "myteam", "0123456789abcdef0123456789abcdef", "Owner@Example.invalid"
SAMPLE_INPUT = f"{TEAM}\n{AUD}\n{EMAIL}\n"
NOTHING_SHOWN = ("myteam", AUD, "owner@example.invalid", "Owner@Example.invalid")


def read_env(path: Path) -> dict[str, str]:
    """app.env as {NAME: value}. Only NAME='value' lines are valid there, and this fails on anything else."""
    values: dict[str, str] = {}
    for line in path.read_text().splitlines():
        match = re.fullmatch(r"([A-Z_]+)='([^']*)'", line)
        assert match, line
        values[match.group(1)] = match.group(2)
    return values


def test_the_access_settings_are_saved_and_never_shown(box: Box) -> None:
    result = box.script("set-config.sh", "access", stdin=SAMPLE_INPUT)
    assert result.returncode == 0, result.stdout + result.stderr
    for value in NOTHING_SHOWN:
        assert value not in result.stdout + result.stderr
    assert re.search(r"^Access settings saved:\s+ok$", result.stdout, re.MULTILINE)
    env = read_env(box.conf / "app.env")
    assert env == {
        "TRAILDEN_ALLOWED_HOSTS": "trailden.wolfsden.zone,127.0.0.1,localhost",  # app.env is made if missing
        "TRAILDEN_ACCESS_TEAM_DOMAIN": "myteam.cloudflareaccess.com",
        "TRAILDEN_ACCESS_AUD": AUD,
        "TRAILDEN_ALLOWED_EMAILS": "owner@example.invalid",
    }
    assert stat.S_IMODE((box.conf / "app.env").stat().st_mode) == 0o600
    assert not [path for path in box.conf.iterdir() if path.name.startswith(".app.env.")]
    assert not (box.conf / "secrets.env").exists()


def test_what_the_script_writes_is_what_the_app_accepts(box: Box) -> None:
    typed = f" MyTeam.CloudflareAccess.com \n {AUD} \n A@B.co , c@d.co,a@b.CO\n"
    box.script("set-config.sh", "access", stdin=typed)
    env = read_env(box.conf / "app.env")
    # The lines that were written, read the way the app reads them.
    assert envconf.parse_team_domain(env["TRAILDEN_ACCESS_TEAM_DOMAIN"]) == "myteam.cloudflareaccess.com"
    assert envconf.parse_audience(env["TRAILDEN_ACCESS_AUD"]) == AUD
    assert envconf.parse_emails(env["TRAILDEN_ALLOWED_EMAILS"]) == ("a@b.co", "c@d.co")
    assert env["TRAILDEN_ALLOWED_EMAILS"] == "a@b.co,c@d.co"


def test_other_lines_in_app_env_are_kept_and_the_old_values_replaced(box: Box) -> None:
    (box.conf / "app.env").write_text(
        "TRAILDEN_ALLOWED_HOSTS='mine.example.com'\nTRAILDEN_ACCESS_AUD='oldoldold1'\n"
        "TRAILDEN_ALLOWED_EMAILS='old@example.invalid'\nTRAILDEN_DB_NAME='training'\n")
    (box.conf / "app.env").chmod(0o644)
    assert box.script("set-config.sh", "access", stdin=SAMPLE_INPUT).returncode == 0
    env = read_env(box.conf / "app.env")
    assert env["TRAILDEN_ALLOWED_HOSTS"] == "mine.example.com"
    assert env["TRAILDEN_DB_NAME"] == "training"
    assert env["TRAILDEN_ACCESS_AUD"] == AUD
    assert env["TRAILDEN_ALLOWED_EMAILS"] == "owner@example.invalid"
    assert len((box.conf / "app.env").read_text().splitlines()) == 5  # each name once
    assert stat.S_IMODE((box.conf / "app.env").stat().st_mode) == 0o600
    # Run again with new values: still each name once.
    assert box.script("set-config.sh", "access", stdin=f"other-team\n{AUD}\nx@y.co\n").returncode == 0
    assert len((box.conf / "app.env").read_text().splitlines()) == 5


@pytest.mark.parametrize("team", [
    "my team", "my.team", "-team", "team-", "my_team", "x" * 64, "https://myteam.cloudflareaccess.com",
    "myteam.cloudflareaccess.com/x", "myteam.cloudflareaccess.com:443", "myteam.example.com",
    "a.b.cloudflareaccess.com", "myteam.cloudflareaccess.com.", "m\u00e9team", "\u212aey", "user@myteam",
])
def test_a_bad_team_name_saves_nothing(box: Box, team: str) -> None:
    result = box.script("set-config.sh", "access", stdin=f"{team}\n{AUD}\n{EMAIL}\n")
    assert result.returncode == 1
    assert re.match(r"Access settings:\s+FAILED: the team name should be just the name", result.stdout)
    assert not (box.conf / "app.env").exists()
    assert team not in result.stdout + result.stderr


@pytest.mark.parametrize("audience", [
    "short", "abcdefg", "x" * 129, "has space1234", "abc'defgh12", 'abc"defgh12', "abc.defgh12",
    "abc/defgh12",
    "\u00e9bcdefgh12", "abcdefgh12;rm", "$(abcdefgh)",
])
def test_a_bad_audience_tag_saves_nothing(box: Box, audience: str) -> None:
    result = box.script("set-config.sh", "access", stdin=f"{TEAM}\n{audience}\n{EMAIL}\n")
    assert result.returncode == 1
    assert re.match(r"Access settings:\s+FAILED: the AUD tag should be", result.stdout)
    assert not (box.conf / "app.env").exists()  # not even the good team name
    assert audience not in result.stdout + result.stderr


@pytest.mark.parametrize("emails", [
    "nope", "a@b", ", ,", "a b@example.invalid", "a@example.invalid;b@example.invalid",
    "a@example.invalid,nope",
    "x" * 250 + "@example.invalid", "'a'@example.invalid", "a@exam_ple.invalid", "a@@example.invalid",
    "\u00e9@example.invalid", "a@\u00e9xample.invalid", "<a@example.invalid>", "Name <a@example.invalid>",
])
def test_a_bad_email_saves_nothing(box: Box, emails: str) -> None:
    result = box.script("set-config.sh", "access", stdin=f"{TEAM}\n{AUD}\n{emails}\n")
    assert result.returncode == 1
    assert re.match(r"Access settings:\s+FAILED: that is not a list of plain email addresses", result.stdout)
    assert not (box.conf / "app.env").exists()
    assert emails not in result.stdout + result.stderr


def test_a_bad_value_leaves_an_existing_app_env_untouched(box: Box) -> None:
    text = "TRAILDEN_ALLOWED_HOSTS='mine.example.com'\nTRAILDEN_ACCESS_AUD='keepkeepkeep'\n"
    (box.conf / "app.env").write_text(text)
    assert box.script("set-config.sh", "access", stdin=f"{TEAM}\n{AUD}\nnope\n").returncode == 1
    assert (box.conf / "app.env").read_text() == text


@pytest.mark.parametrize("stdin", ["\n", f"{TEAM}\n\n", f"{TEAM}\n{AUD}\n\n", "   \n"])
def test_an_empty_answer_skips_and_saves_nothing(box: Box, stdin: str) -> None:
    result = box.script("set-config.sh", "access", stdin=stdin)
    assert result.returncode == 3
    assert "skipped. Later: ops/set-config.sh access" in result.stdout
    assert not (box.conf / "app.env").exists()


def test_set_config_wants_a_known_word(box: Box) -> None:
    for args in ((), ("nope",)):
        result = box.script("set-config.sh", *args)
        assert result.returncode == 2
        assert "Usage: ops/set-config.sh access" in result.stdout


def test_the_web_app_is_restarted_and_asked_if_it_answers(box: Box) -> None:
    box.switch("active")
    box.switch("healthy")
    result = box.script("set-config.sh", "access", stdin=SAMPLE_INPUT)
    assert result.returncode == 0, result.stdout
    assert re.search(r"^web app restarted:\s+ok$", result.stdout, re.MULTILINE)
    calls = box.calls()
    assert calls.index("restart trailden-web.service") < calls.index("curl -fsS --noproxy * -m 3 http://127.0.0.1:8000/healthz")


def test_a_web_app_that_does_not_come_back_is_reported(box: Box) -> None:
    box.switch("active")  # but never healthy
    result = box.script("set-config.sh", "access", stdin=SAMPLE_INPUT)
    assert result.returncode == 1
    assert "Access settings saved" in result.stdout  # the values are in
    assert re.search(r"^web app:\s+FAILED: restarted, but no \"ok\" from 127\.0\.0\.1:8000/healthz "
                     r"in 1 s\. Codes:$", result.stdout, re.MULTILINE)
    assert "trailden-web.service: ActiveState=failed" in result.stdout
    for value in NOTHING_SHOWN:
        assert value not in result.stdout


def test_a_web_app_that_is_not_running_is_not_restarted(box: Box) -> None:
    result = box.script("set-config.sh", "access", stdin=SAMPLE_INPUT)
    assert result.returncode == 0
    assert "isn't running, so nothing was restarted" in result.stdout
    assert not [call for call in box.calls() if call.startswith("restart")]


# --- the same rules as the app (envconf.py), tried with the same samples ------------------------------------

def bash_verdicts(function: str, samples: list[str], conf: Path) -> list[str | None]:
    """What the shell function says about each sample: the value it would store, or None for a refusal."""
    script = (f"source {OPS / 'lib.sh'}; for value in \"$@\"; do "
              f"if out=$({function} \"$value\"); then printf 'OK:%s\\n' \"$out\"; else echo NO; fi; done")
    result = run_bash(script, conf, *samples, **LC_UTF8)
    assert result.returncode == 0, result.stderr
    lines = result.stdout.split("\n")[:-1]
    assert len(lines) == len(samples), result.stdout
    return [None if line == "NO" else line.removeprefix("OK:") for line in lines]


def python_verdict(parse: Callable[[str], object], raw: str) -> str | None:
    """What envconf says: the stored value, or None for a refusal. "Not set" counts as a refusal here."""
    try:
        value = parse(raw)
    except ImproperlyConfigured:
        return None
    if isinstance(value, tuple):
        return ",".join(value) or None
    return value or None  # type: ignore[return-value]


SUFFIX = ".cloudflareaccess.com"
TEAM_SAMPLES = [
    "myteam" + SUFFIX, "  My-Team.CloudflareAccess.com ", "a" + SUFFIX, "a1" + SUFFIX, "9a" + SUFFIX,
    "MYTEAM.CLOUDFLAREACCESS.COM", "x" * 63 + SUFFIX, "x" * 61 + "-y" + SUFFIX, "\tmyteam" + SUFFIX + "\n",
    "\x1fmyteam" + SUFFIX + "\x1c", "\x0bmyteam" + SUFFIX + "\x0c", "\r\nmyteam" + SUFFIX + "\r\n",
    "x" * 64 + SUFFIX, "-x" + SUFFIX, "x-" + SUFFIX, "my_team" + SUFFIX, "my team" + SUFFIX, "", " ", "\n",
    "\t \t",
    "myteam", "myteam.example.com", "myteam.cloudflareaccess.com.evil.com", "evilcloudflareaccess.com",
    SUFFIX, "myteam.cloudflareaccess.com/x", "myteam.cloudflareaccess.com:443", "user@myteam" + SUFFIX,
    "a.b" + SUFFIX, "myteam.cloudflareaccess.com.", "myteam.cloudflareaccess.com\n.evil.com",
    "my\nteam" + SUFFIX, "https://myteam" + SUFFIX, "myteam.cloudflareaccess.comx",
    # Not ASCII: envconf lower-cases and trims with Unicode rules, so it refuses these outright (a Kelvin
    # sign would become "k"; a no-break space would be trimmed). The shell cannot do either.
    "\u212aey" + SUFFIX, "\u00a0myteam" + SUFFIX, "myteam" + SUFFIX + "\u00a0", "myteam\u00a0" + SUFFIX,
    "\u0130stanbul" + SUFFIX, "\uff4dyteam" + SUFFIX, "m\u00e9team" + SUFFIX, "myteam" + SUFFIX + "\u2003",
    "\u00a0", "\u2003",
]
AUDIENCE_SAMPLES = [
    "abcdefgh", "A1_-b2C3d4", "0123456789abcdef" * 4, "x" * 128, "  abcdefgh12 ", "\tabcdefgh12\n",
    "\x1fabcdefgh12\x1c", "ABCDEFGH", "abcdefg", "x" * 129, "", " ", "abc defgh12", "abcdefgh12\nabcdefgh12",
    "abcdefgh'", 'abcdefgh"', "abcdef.gh12", "abcdef/gh12", "abcdef=gh12", "abc;defgh12", "$(abcdefgh)",
    "\u00e9bcdefgh12", "\u00a0abcdefgh12", "abcdefgh12\u00a0", "abcdefgh12\u2003",
    "\u0661\u0662\u0663abcdefgh",
    "\uff41bcdefgh12", "abcdefg\u212a",
]
EMAIL_SAMPLES = [
    "a@example.invalid", "  A@Example.invalid , b@example.invalid ,, ", "a+b@x.co,A+B@X.CO",
    "a@x.co,b@x.co,a@x.co",
    "a.b_c%d@sub.example.invalid", "a@example.invalid,", ",a@example.invalid", "\ta@example.invalid\n",
    "\x1fa@example.invalid\x1c", "a@-x.invalid", "a@x-.invalid", "A@B.co , c@d.co,a@b.CO",
    "x" * 240 + "@x.co",
    "", " ", ",,", " , ", "nope", "a@b", "a@b.", "a b@example.invalid", "a@example.invalid;b@example.invalid",
    "a@example.invalid,nope", "nope,a@example.invalid", "x" * 250 + "@example.invalid", "'a'@example.invalid",
    "a@exam_ple.invalid", "a@@example.invalid", "<a@example.invalid>", "Name <a@example.invalid>",
    "a@example.invalid\nb@example.invalid", "a\n@example.invalid", "a@example..invalid", ".@x.co", "@x.co",
    "\u212aim@example.invalid", "\u00e9@example.invalid", "a@\u00e9xample.invalid", "a@example.invalid\u00a0",
    "a@example.invalid,\u00a0b@example.invalid", "\u00a0", "a@example.invalid,\u2003b@example.invalid",
]


@pytest.mark.parametrize(("function", "parse", "samples"), [
    ("normalize_team_domain", envconf.parse_team_domain, TEAM_SAMPLES),
    ("normalize_audience", envconf.parse_audience, AUDIENCE_SAMPLES),
    ("normalize_emails", envconf.parse_emails, EMAIL_SAMPLES),
])
def test_the_shell_and_the_app_say_the_same_about_every_sample(
        tmp_path: Path, function: str, parse: Callable[[str], object], samples: list[str]) -> None:
    shell = bash_verdicts(function, samples, tmp_path)
    app = [python_verdict(parse, sample) for sample in samples]
    differing = [(sample, said_shell, said_app)
                 for sample, said_shell, said_app in zip(samples, shell, app, strict=True)
                 if said_shell != said_app]
    assert differing == []  # the same verdict AND the same stored value, for every sample
    # The samples are not all refusals: both verdicts are really in use.
    assert sum(value is not None for value in app) >= 5
    assert sum(value is None for value in app) >= 10


def test_the_shell_never_accepts_what_the_app_would_refuse_to_start_on(tmp_path: Path) -> None:
    """The one direction that matters most, over a lot of generated junk: the script restarts the web app."""
    rng = random.Random(7)  # noqa: S311 (made-up test data)
    alphabet = "ab9-_.@,% +'\"$`\\;:/\t\n\x1f\u00a0\u212a\u00e9AZ"
    samples = ["".join(rng.choice(alphabet) for _ in range(rng.randrange(1, 14))) for _ in range(400)]
    samples += [s + SUFFIX for s in samples[:100]] + [s + "@example.invalid" for s in samples[100:200]]
    for function, parse in (("normalize_team_domain", envconf.parse_team_domain),
                            ("normalize_audience", envconf.parse_audience),
                            ("normalize_emails", envconf.parse_emails)):
        shell = bash_verdicts(function, samples, tmp_path)
        for sample, said in zip(samples, shell, strict=True):
            if said is not None:
                assert python_verdict(parse, sample) == said, (function, sample)


@pytest.mark.parametrize(("typed", "expected"), [
    ("myteam", "myteam.cloudflareaccess.com"), ("  MyTeam  ", "myteam.cloudflareaccess.com"),
    ("my-team-2", "my-team-2.cloudflareaccess.com"),
    ("myteam.cloudflareaccess.com", "myteam.cloudflareaccess.com"),
    ("MyTeam.CloudflareAccess.com", "myteam.cloudflareaccess.com"),
    ("", None), ("my.team", None), ("-x", None), ("x" * 64, None), ("myteam.example.com", None),
    ("my team", None), ("myteam.cloudflareaccess.com.", None),
])
def test_a_team_name_or_a_whole_domain_both_work(tmp_path: Path, typed: str, expected: str | None) -> None:
    assert bash_verdicts("team_domain_from_input", [typed], tmp_path) == [expected]
    if expected is not None:
        assert envconf.parse_team_domain(expected) == expected  # and the app takes what is stored


@pytest.mark.parametrize(("raw", "expected"), [
    ("  x  ", "x"), ("\t\n x \x1f\x1c", "x"), ("x y", "x y"), (" x\ty ", "x\ty"), ("", ""),
    (" \t\n\v\f\r\x1c\x1d\x1e\x1f ", ""),
])
def test_trim_ws_trims_what_python_strip_trims(tmp_path: Path, raw: str, expected: str) -> None:
    assert raw.strip() == expected  # the Python side of the claim
    result = lib('printf "[%s]" "$(trim_ws "$1")"', tmp_path, raw, **LC_UTF8)
    assert result.stdout == f"[{expected}]"


def test_every_ascii_character_is_trimmed_like_python(tmp_path: Path) -> None:
    samples = [f"{chr(code)}x{chr(code)}" for code in range(1, 128)]  # no NUL: a shell can't hold one
    script = 'for value in "$@"; do printf "[%s]\\n" "$(trim_ws "$value")"; done'
    result = lib(script, tmp_path, *samples, **LC_UTF8)
    assert result.returncode == 0, result.stderr
    shell = result.stdout.split("\n")[:-1]
    assert shell == [f"[{sample.strip()}]" for sample in samples]


# --- app.env -----------------------------------------------------------------------------------------------

def test_set_app_env_values_keeps_comments_and_other_lines(tmp_path: Path) -> None:
    (tmp_path / "app.env").write_text(
        "# my notes\nTRAILDEN_ALLOWED_HOSTS='h.example.com'\nTRAILDEN_ACCESS_AUD='old'\n")
    command = 'set_app_env_values "TRAILDEN_ACCESS_AUD=new123456" "TRAILDEN_ALLOWED_EMAILS=a@b.co"; echo $?'
    result = lib(command, tmp_path)
    assert result.stdout == "0\n"
    assert (tmp_path / "app.env").read_text() == (
        "# my notes\nTRAILDEN_ALLOWED_HOSTS='h.example.com'\n"
        "TRAILDEN_ACCESS_AUD='new123456'\nTRAILDEN_ALLOWED_EMAILS='a@b.co'\n")
    assert stat.S_IMODE((tmp_path / "app.env").stat().st_mode) == 0o600


def test_a_name_that_only_starts_like_another_is_not_replaced(tmp_path: Path) -> None:
    (tmp_path / "app.env").write_text("TRAILDEN_ACCESS_AUD_EXTRA='keep'\n")
    assert lib('set_app_env_values "TRAILDEN_ACCESS_AUD=new123456"', tmp_path).returncode == 0
    assert (tmp_path / "app.env").read_text() == (
        "TRAILDEN_ACCESS_AUD_EXTRA='keep'\nTRAILDEN_ACCESS_AUD='new123456'\n")


# --- the docs name what the code does -----------------------------------------------------------------------

def test_the_readme_lists_the_new_scripts_and_files() -> None:
    text = (OPS / "README.md").read_text()
    for part in ("set-secret.sh tunnel", "set-config.sh access", "/etc/training/tunnel-token",
                 "trailden-tunnel.service", "ops/keys/cloudflare-main.gpg", KEY_SHA256, KEY_FINGERPRINT,
                 "## Web address", "7844", "/etc/trailden-tunnel/token", "root:trailden-tunnel",
                 "rm -r /etc/systemd/system/trailden-tunnel.service.d && systemctl daemon-reload"):
        assert part in text, part
    # The credentials way is gone from the README's account of how the token travels.
    travels = text[text.index("## How a secret travels"):text.index("## Downloads during setup")]
    assert "LoadCredential" not in travels
    assert "%d/token" not in travels
