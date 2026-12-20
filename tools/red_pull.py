"""Pull the clips off a RED camera over its FTPS server.

On the camera: Menu > Communication > FTPS shows the user name and password,
and Media Access must be on. The laptop must be on the same network.

usage: python3 tools/red_pull.py CAMERA_ADDRESS [destination folder] [--open]

The login comes from RED_FTP_USER and RED_FTP_PASSWORD, or you are asked for it.
Files already pulled with the right size are skipped, so it is safe to run again.
"""
import ftplib
import getpass
import os
import ssl
import subprocess
import sys

args = [a for a in sys.argv[1:] if not a.startswith("--")]
if not args:
    sys.exit(__doc__)
host = args[0]
dest = os.path.expanduser(args[1] if len(args) > 1 else "./red-clips")
user = os.environ.get("RED_FTP_USER") or input("FTPS user name: ")
password = os.environ.get("RED_FTP_PASSWORD") or getpass.getpass("FTPS password: ")


class ReusedTLS(ftplib.FTP_TLS):
    """vsftpd wants the data connection to reuse the control connection's TLS session."""

    def ntransfercmd(self, cmd, rest=None):
        conn, size = ftplib.FTP.ntransfercmd(self, cmd, rest)
        if self._prot_p:
            conn = self.context.wrap_socket(conn, server_hostname=self.host, session=self.sock.session)
        return conn, size


def connect():
    try:
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE          # the camera signs its own certificate
        ftp = ReusedTLS(context=ctx, timeout=30)
        ftp.connect(host, 21)
        ftp.login(user, password)
        ftp.prot_p()
        print("connected (encrypted)")
        return ftp
    except ftplib.error_perm:
        raise
    except Exception as err:
        print(f"encrypted login did not work ({err}); trying plain FTP")
        ftp = ftplib.FTP(timeout=30)
        ftp.connect(host, 21)
        ftp.login(user, password)
        return ftp


def listing(ftp, path):
    lines = []
    ftp.dir(path, lines.append)
    out = []
    for line in lines:
        parts = line.split(None, 8)
        if len(parts) < 9 or parts[8] in (".", ".."):
            continue
        out.append((parts[8], line.startswith("d"), int(parts[4]) if parts[4].isdigit() else 0))
    return out


def walk(ftp, path, depth=0):
    for name, is_dir, size in listing(ftp, path):
        full = f"{path.rstrip('/')}/{name}"
        if is_dir:
            if depth < 6:
                yield from walk(ftp, full, depth + 1)
        else:
            yield full, size


ftp = connect()
files = [(p, s) for p, s in walk(ftp, "/") if ".RDC/" in p or p.lower().endswith((".mov", ".r3d"))]
if not files:
    print("no clips found. Is Media Access on in Menu > Communication > FTPS?")
    print("top level:", [n for n, _, _ in listing(ftp, "/")])
    sys.exit(1)

total = sum(s for _, s in files)
print(f"{len(files)} files, {total / 1e6:.0f} MB -> {dest}")
movies = []
for path, size in files:
    local = os.path.join(dest, path.lstrip("/"))
    os.makedirs(os.path.dirname(local), exist_ok=True)
    if os.path.exists(local) and os.path.getsize(local) == size:
        print("have", path)
    else:
        print("pulling", path, f"({size / 1e6:.0f} MB)")
        with open(local, "wb") as fh:
            ftp.retrbinary(f"RETR {path}", fh.write, blocksize=1 << 20)
        if os.path.getsize(local) != size:
            print("  SIZE MISMATCH, pull again")
            continue
    if local.lower().endswith(".mov"):
        movies.append(local)
ftp.quit()
if movies and "--open" in sys.argv and sys.platform == "darwin":
    subprocess.run(["open", movies[0]])
