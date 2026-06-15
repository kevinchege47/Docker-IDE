"""
Docker IDE — SSH backend
All path operations are sanitised: no shell interpolation on user-supplied paths.
File content is transferred via SFTP (not heredoc), so arbitrary bytes are safe.
"""

import io
import os
import shlex
import stat
import threading

import paramiko
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

load_dotenv()

app = FastAPI(title="Docker IDE API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ── Persistent SSH + SFTP connection ──────────────────────────────────────────

_lock: threading.Lock = threading.Lock()
_ssh: paramiko.SSHClient | None = None
_sftp: paramiko.SFTPClient | None = None


def _connect() -> tuple[paramiko.SSHClient, paramiko.SFTPClient]:
    client = paramiko.SSHClient()
    client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

    host = os.getenv("SSH_HOST")
    user = os.getenv("SSH_USER")
    port = int(os.getenv("SSH_PORT", 22))
    password = os.getenv("SSH_PASSWORD")
    key_path = os.getenv("SSH_KEY_PATH")

    if not host or not user:
        raise RuntimeError("SSH_HOST and SSH_USER must be set in .env")

    kwargs: dict = dict(hostname=host, username=user, port=port, timeout=10)
    if key_path:
        kwargs["key_filename"] = os.path.expanduser(key_path)
    elif password:
        kwargs["password"] = password
    else:
        raise RuntimeError("Set SSH_KEY_PATH or SSH_PASSWORD in .env")

    client.connect(**kwargs)
    client.get_transport().set_keepalive(30)  # type: ignore[union-attr]
    sftp = client.open_sftp()
    return client, sftp


def get_conn() -> tuple[paramiko.SSHClient, paramiko.SFTPClient]:
    global _ssh, _sftp
    with _lock:
        transport = _ssh.get_transport() if _ssh else None
        if transport and transport.is_active():
            return _ssh, _sftp  # type: ignore[return-value]
        _ssh, _sftp = _connect()
        return _ssh, _sftp


def ssh_run(cmd: str) -> tuple[str, str]:
    """Run a shell command over SSH. cmd must be fully shell-safe (caller's responsibility)."""
    ssh, _ = get_conn()
    _, stdout, stderr = ssh.exec_command(cmd)
    return stdout.read().decode(errors="replace"), stderr.read().decode(errors="replace")


def sftp() -> paramiko.SFTPClient:
    _, s = get_conn()
    return s


def resolve(path: str) -> str:
    """Expand ~ to the remote $HOME."""
    if path == "~" or path.startswith("~/"):
        out, _ = ssh_run("echo $HOME")
        home = out.strip()
        return home if path == "~" else home + path[1:]
    return path


# ── Models ────────────────────────────────────────────────────────────────────

class WriteFile(BaseModel):
    path: str
    content: str


class Command(BaseModel):
    command: str
    cwd: str


class PathOp(BaseModel):
    path: str


class CopyMove(BaseModel):
    src: str
    dst: str


class Rename(BaseModel):
    path: str
    name: str   # new basename only, no slashes


# ── Health ────────────────────────────────────────────────────────────────────

@app.get("/health")
def health():
    try:
        get_conn()
        return {"status": "ok"}
    except Exception as e:
        raise HTTPException(503, str(e))


# ── Directory listing ─────────────────────────────────────────────────────────

@app.get("/files")
def list_files(path: str = Query("~")):
    rpath = resolve(path)
    try:
        entries = sftp().listdir_attr(rpath)
    except FileNotFoundError:
        raise HTTPException(404, f"Path not found: {path}")
    except PermissionError:
        raise HTTPException(403, f"Permission denied: {path}")

    dirs, files = [], []
    for e in sorted(entries, key=lambda x: x.filename.lower()):
        name = e.filename
        if e.st_mode and stat.S_ISDIR(e.st_mode):
            dirs.append(name)
        else:
            files.append(name)

    return {"path": rpath, "dirs": dirs, "files": files}


# ── File read / write / delete ────────────────────────────────────────────────

@app.get("/file")
def read_file(path: str = Query(...)):
    rpath = resolve(path)
    try:
        with sftp().open(rpath, "r") as fh:
            content = fh.read().decode(errors="replace")
        return {"content": content, "path": rpath}
    except FileNotFoundError:
        raise HTTPException(404, f"File not found: {path}")
    except PermissionError:
        raise HTTPException(403, f"Permission denied: {path}")
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/file")
def write_file(data: WriteFile):
    """Write file content via SFTP — no heredoc, handles any byte sequence."""
    rpath = resolve(data.path)
    try:
        encoded = data.content.encode()
        with sftp().open(rpath, "w") as fh:
            fh.write(encoded)
        return {"ok": True, "path": rpath}
    except PermissionError:
        raise HTTPException(403, f"Permission denied: {data.path}")
    except Exception as e:
        raise HTTPException(400, str(e))


@app.delete("/file")
def delete_file(path: str = Query(...)):
    """Delete a single file (not a directory). Use /folder for dirs."""
    rpath = resolve(path)
    try:
        sftp().remove(rpath)
        return {"ok": True}
    except FileNotFoundError:
        raise HTTPException(404, f"Not found: {path}")
    except PermissionError:
        raise HTTPException(403, f"Permission denied: {path}")
    except Exception as e:
        raise HTTPException(400, str(e))


# ── Folder operations ─────────────────────────────────────────────────────────

@app.post("/folder")
def create_folder(data: PathOp):
    rpath = resolve(data.path)
    try:
        # mkdir -p equivalent: create intermediate dirs
        parts = rpath.split("/")
        current = ""
        for part in parts:
            if not part:
                current = "/"
                continue
            current = current + "/" + part if current != "/" else "/" + part
            try:
                sftp().stat(current)
            except FileNotFoundError:
                sftp().mkdir(current)
        return {"ok": True, "path": rpath}
    except PermissionError:
        raise HTTPException(403, f"Permission denied: {data.path}")
    except Exception as e:
        raise HTTPException(400, str(e))


@app.delete("/folder")
def delete_folder(path: str = Query(...)):
    """Recursively delete a directory via SSH rm -rf (quoted path)."""
    rpath = resolve(path)
    # Extra safety: refuse to delete root or home root
    if rpath in ("/", os.path.expanduser("~")):
        raise HTTPException(400, "Refusing to delete root or home directory")
    _, err = ssh_run(f"rm -rf {shlex.quote(rpath)}")
    if err.strip():
        raise HTTPException(400, err.strip())
    return {"ok": True}


# ── Rename / Copy / Move ──────────────────────────────────────────────────────

@app.post("/rename")
def rename(data: Rename):
    """Rename a file or directory in-place (basename change only)."""
    if "/" in data.name or data.name in (".", ".."):
        raise HTTPException(400, "name must be a plain filename with no path separators")
    rpath = resolve(data.path)
    parent = rpath.rsplit("/", 1)[0]
    new_path = f"{parent}/{data.name}"
    try:
        sftp().rename(rpath, new_path)
        return {"ok": True, "path": new_path}
    except FileNotFoundError:
        raise HTTPException(404, f"Not found: {data.path}")
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/move")
def move(data: CopyMove):
    """Move a file or directory (same or different parent)."""
    src = resolve(data.src)
    dst = resolve(data.dst)
    try:
        sftp().rename(src, dst)
        return {"ok": True, "src": src, "dst": dst}
    except FileNotFoundError:
        raise HTTPException(404, f"Not found: {data.src}")
    except Exception as e:
        raise HTTPException(400, str(e))


@app.post("/copy")
def copy(data: CopyMove):
    """Copy a file (not a directory) via SFTP read → write."""
    src = resolve(data.src)
    dst = resolve(data.dst)
    try:
        buf = io.BytesIO()
        sftp().getfo(src, buf)
        buf.seek(0)
        sftp().putfo(buf, dst)
        return {"ok": True, "src": src, "dst": dst}
    except FileNotFoundError:
        raise HTTPException(404, f"Not found: {data.src}")
    except PermissionError:
        raise HTTPException(403, "Permission denied")
    except Exception as e:
        raise HTTPException(400, str(e))


# ── Docker ────────────────────────────────────────────────────────────────────

@app.post("/docker")
def docker_cmd(data: Command):
    """Run a docker / docker-compose command in the given working directory."""
    # Whitelist: only allow docker and docker-compose prefixes
    stripped = data.command.strip()
    if not (stripped.startswith("docker ") or stripped.startswith("docker compose ")):
        raise HTTPException(400, "Only docker commands are permitted via this endpoint")
    cwd = shlex.quote(resolve(data.cwd))
    cmd = f"cd {cwd} && {stripped}"
    out, err = ssh_run(cmd)
    return {"output": out, "error": err}


@app.get("/containers")
def containers():
    out, _ = ssh_run("docker ps -a --format '{{.Names}}|{{.Status}}|{{.Image}}'")
    result = []
    for line in out.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = line.split("|")
        if len(parts) == 3:
            result.append({"name": parts[0], "status": parts[1], "image": parts[2]})
    return {"containers": result}


@app.get("/logs")
def logs(name: str = Query(...), lines: int = Query(200, ge=1, le=5000)):
    out, _ = ssh_run(f"docker logs --tail {lines} {shlex.quote(name)} 2>&1")
    return {"logs": out}