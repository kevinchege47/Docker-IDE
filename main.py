import threading

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import paramiko
import os
import shlex
from dotenv import load_dotenv

load_dotenv()

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# ---------- Persistent SSH connection ----------
_ssh_lock   = threading.Lock()
_ssh_client: paramiko.SSHClient | None = None

def get_ssh() -> paramiko.SSHClient:
    global _ssh_client
    with _ssh_lock:
        transport = _ssh_client.get_transport() if _ssh_client else None
        if transport and transport.is_active():
            return _ssh_client

        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        host     = os.getenv("SSH_HOST")
        user     = os.getenv("SSH_USER")
        port     = int(os.getenv("SSH_PORT", 22))
        password = os.getenv("SSH_PASSWORD")
        key_path = os.getenv("SSH_KEY_PATH")

        connect_kwargs = dict(hostname=host, username=user, port=port)

        if key_path:
            # Key-based auth
            connect_kwargs["key_filename"] = os.path.expanduser(key_path)
        elif password:
            # Password auth fallback
            connect_kwargs["password"] = password
        else:
            raise RuntimeError("Set SSH_KEY_PATH or SSH_PASSWORD in your .env")

        client.connect(**connect_kwargs)
        client.get_transport().set_keepalive(30)

        _ssh_client = client
        return _ssh_client


def run(cmd: str) -> tuple[str, str]:
    ssh = get_ssh()
    _, stdout, stderr = ssh.exec_command(cmd)
    return stdout.read().decode(), stderr.read().decode()


# ---------- Models ----------
class WriteFile(BaseModel):
    path: str
    content: str

class Command(BaseModel):
    command: str
    cwd: str


# ---------- Health ----------
@app.get("/health")
def health():
    return {"status": "ok"}


# ---------- Files ----------
@app.get("/files")
def list_files(path: str = "~"):
    path = resolve_path(path)
    path = shlex.quote(path)
    out, err = run(f"ls -1p {path}")
    if err:
        raise HTTPException(400, err)

    dirs = []
    files = []

    for line in out.splitlines():
        if line.endswith("/"):
            dirs.append(line[:-1])
        else:
            files.append(line)

    return {"dirs": dirs, "files": files}

def resolve_path(path: str) -> str:
    if path == "~":
        out, _ = run("echo $HOME")
        return out.strip()
    return path

@app.get("/file")
def read_file(path: str):
    path = shlex.quote(path)
    out, err = run(f"cat {path}")
    if err:
        raise HTTPException(400, err)
    return {"content": out}


@app.post("/file")
def write_file(data: WriteFile):
    cmd = f"cat > {shlex.quote(data.path)} << 'EOF'\n{data.content}\nEOF"
    out, err = run(cmd)
    if err:
        print(err)
        raise HTTPException(400, err)
    return {"ok": True}


@app.delete("/file")
def delete_file(path: str):
    out, err = run(f"rm -rf {shlex.quote(path)}")
    if err:
        raise HTTPException(400, err)
    return {"ok": True}


@app.post("/mkdir")
def mkdir(path: str):
    out, err = run(f"mkdir -p {shlex.quote(path)}")
    if err:
        raise HTTPException(400, err)
    return {"ok": True}


# ---------- Docker ----------
@app.post("/docker")
def docker(data: Command):
    cmd = f"cd {shlex.quote(data.cwd)} && {data.command}"
    out, err = run(cmd)
    return {"output": out, "error": err}


@app.get("/containers")
def containers():
    out, err = run("docker ps -a --format '{{.Names}}|{{.Status}}|{{.Image}}'")
    res = []
    for line in out.splitlines():
        if line:
            name, status, image = line.split("|")
            res.append({
                "name": name,
                "status": status,
                "image": image
            })
    return {"containers": res}


@app.get("/logs")
def logs(name: str, lines: int = 200):
    out, err = run(f"docker logs --tail {lines} {shlex.quote(name)} 2>&1")
    return {"logs": out}