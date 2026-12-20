"""The encrypted login Sony cameras ask for by default (Access Authen. on).

With it on, the camera's control port is closed to the network. The only way in
is an SSH login with the user name and password shown on the camera, forwarding
a local port to the camera's own port 15740. The camera also shows the
fingerprint of its key, and this module checks that fingerprint before the
password is sent anywhere.

The system `ssh` does the work. The password reaches it through a helper it
calls, from an environment variable of that one child process: it is never on
a command line and never written to disk.
"""

from __future__ import annotations

import base64
import hashlib
import os
import shutil
import socket
import stat
import subprocess
import tempfile
import time

from ..base import DeviceError

_ASKPASS = '#!/bin/sh\nprintf \'%s\\n\' "$FILM_SET_SSH_PASSWORD"\n'


class TunnelError(DeviceError):
    """The encrypted login to the camera did not come up."""


def normalize_fingerprint(text: str) -> str:
    """The fingerprint as the camera shows it, without prefix, padding or line breaks."""
    t = "".join(str(text).split())
    if t.upper().startswith("SHA256:"):
        t = t[7:]
    return t.rstrip("=")


def key_fingerprint(key_base64: str) -> str:
    """SHA256 fingerprint of a public key, in the unpadded base64 form cameras and ssh display."""
    return base64.b64encode(hashlib.sha256(base64.b64decode(key_base64)).digest()).decode().rstrip("=")


def scan_host_keys(host: str, port: int = 22, timeout: float = 6.0) -> list[tuple[str, str]]:
    """(key type, base64 key) for every key the host offers. No login is attempted."""
    if not shutil.which("ssh-keyscan"):
        raise TunnelError("ssh-keyscan is not installed, so the camera's key cannot be checked")
    out = subprocess.run(["ssh-keyscan", "-T", str(int(timeout)), "-p", str(port), host],
                         capture_output=True, text=True, timeout=timeout * 4 + 5).stdout
    keys = []
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 3 and not line.startswith("#"):
            keys.append((parts[1], parts[2]))
    return keys


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class SshTunnel:
    """A local port that leads to the camera's control port, through its encrypted login."""

    def __init__(self, host: str, user: str, password: str, fingerprint: str, remote_port: int = 15740,
                 ssh_port: int = 22, timeout: float = 25.0):
        if os.name == "nt" or not shutil.which("ssh"):
            raise TunnelError("the encrypted camera login needs the ssh command (macOS or Linux)")
        if not (user and password and fingerprint):
            raise TunnelError("this camera needs its user name, password and fingerprint "
                              "(camera menu: Network > Network Option > Access Authen. Info)")
        want = normalize_fingerprint(fingerprint)
        keys = scan_host_keys(host, ssh_port)
        if not keys:
            raise TunnelError(f"{host} did not offer a key on port {ssh_port}. Is Remote Shooting on?")
        match = [(kind, key) for kind, key in keys if key_fingerprint(key) == want]
        if not match:
            raise TunnelError(f"the key {host} presents does not match the fingerprint in the config. "
                              "Nothing was sent. Check the fingerprint on the camera's Access Authen. Info screen.")
        self.dir = tempfile.mkdtemp(prefix="film-set-ssh-")
        os.chmod(self.dir, stat.S_IRWXU)
        known = os.path.join(self.dir, "known_hosts")
        target = host if ssh_port == 22 else f"[{host}]:{ssh_port}"
        with open(known, "w") as fh:
            for kind, key in match:
                fh.write(f"{target} {kind} {key}\n")
        askpass = os.path.join(self.dir, "askpass")
        with open(askpass, "w") as fh:
            fh.write(_ASKPASS)
        os.chmod(askpass, stat.S_IRWXU)
        self.port = _free_port()
        env = {**os.environ, "FILM_SET_SSH_PASSWORD": password, "SSH_ASKPASS": askpass,
               "SSH_ASKPASS_REQUIRE": "force", "DISPLAY": os.environ.get("DISPLAY", "none")}
        self.proc = subprocess.Popen(
            ["ssh", "-N", "-F", "/dev/null", "-p", str(ssh_port),
             "-L", f"127.0.0.1:{self.port}:localhost:{remote_port}",
             "-o", f"UserKnownHostsFile={known}", "-o", "StrictHostKeyChecking=yes",
             "-o", "PubkeyAuthentication=no", "-o", "PreferredAuthentications=password,keyboard-interactive",
             "-o", "NumberOfPasswordPrompts=1", "-o", "ExitOnForwardFailure=yes",
             "-o", "ServerAliveInterval=15", "-o", "ConnectTimeout=10",
             f"{user}@{host}"],
            env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
            start_new_session=True)
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.proc.poll() is not None:
                err = (self.proc.stderr.read() or b"").decode(errors="replace").strip().splitlines()
                self.close()
                reason = err[-1] if err else "ssh exited"
                if "denied" in reason.lower():
                    reason = "the camera rejected the user name or password"
                raise TunnelError(f"login to {host} failed: {reason}")
            with socket.socket() as s:
                s.settimeout(0.3)
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return
            time.sleep(0.2)
        self.close()
        raise TunnelError(f"login to {host} did not come up in {int(timeout)} s")

    def alive(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def close(self) -> None:
        proc, self.proc = getattr(self, "proc", None), None
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        d, self.dir = getattr(self, "dir", None), None
        if d:
            shutil.rmtree(d, ignore_errors=True)
