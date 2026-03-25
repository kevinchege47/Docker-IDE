# 🐳 Docker IDE

A lightweight, browser-based IDE for managing Docker and Docker Compose on a remote server over SSH. No cloud accounts, no agents to install on your server — just a small local backend and a single HTML file.

---

## What it does

| Feature | Details |
|---|---|
| **File explorer** | Browse your remote filesystem, open and edit files directly |
| **Code editor** | Edit Dockerfiles, `docker-compose.yml`, `.env` files with `Ctrl+S` save |
| **Compose — all services** | Up, down, build, build --no-cache, pull, restart, status |
| **Compose — per service** | Target a single service: up, stop, build, no-cache build, restart, logs |
| **Container list** | Live status of all containers with per-row restart / stop / logs buttons |
| **Log viewer** | Tail any container's logs with configurable line count |
| **Resizable panels** | Drag the sidebar, right panel, and output strip to fit your screen |
| **Persistent SSH** | Single connection reused across requests — no reconnect overhead |

---

## Architecture

```
┌─────────────────┐     HTTP      ┌──────────────────┐     SSH      ┌─────────────────┐
│  Browser        │ ───────────▶  │  FastAPI backend  │ ──────────▶ │  Remote server  │
│  index.html     │               │  localhost:8000   │             │  Docker + files │
└─────────────────┘               └──────────────────┘             └─────────────────┘
```

The backend runs **on your local machine** and acts as an SSH bridge. The browser talks to it over `localhost` — nothing is ever exposed to the internet.

---

## Requirements

**Your machine:**
- Python 3.10+ (or Docker if you prefer the containerised setup)
- SSH access to the remote server

**Remote server:**
- Docker and Docker Compose installed
- Your SSH public key in `~/.ssh/authorized_keys` (recommended), or password auth enabled

---

## Quick start

### 1. Clone

```bash
git clone https://github.com/your-username/docker-ide.git
cd docker-ide
```

### 2. Configure

```bash
cp backend/.env.example backend/.env
```

Edit `backend/.env`:

```env
SSH_HOST=your-server-ip
SSH_USER=ubuntu
SSH_PORT=22

# Key-based auth (recommended)
SSH_KEY_PATH=~/.ssh/id_rsa
SSH_KEY_PASSPHRASE=        # only if your key has a passphrase

# Or password auth
# SSH_PASSWORD=your-password
```

### 3. Run the backend

**Option A — plain Python:**
```bash
cd backend
pip install -r requirements.txt
uvicorn main:app --port 8000
```

**Option B — Docker Compose:**
```bash
docker compose up --build
```

### 4. Open the frontend

Open `frontend/index.html` directly in your browser. No web server needed.

---

## Setting up SSH key auth (recommended)

Key auth is faster and more secure than passwords. If you haven't set it up:

```bash
# Generate a key (skip if you already have one)
ssh-keygen -t ed25519 -C "docker-ide"

# Copy it to your server
ssh-copy-id -i ~/.ssh/id_ed25519 ubuntu@your-server-ip

# Test it works
ssh -i ~/.ssh/id_ed25519 ubuntu@your-server-ip echo "connected"

# Set in .env
SSH_KEY_PATH=~/.ssh/id_ed25519
```

---

## Project structure

```
docker-ide/
├── backend/
│   ├── main.py              # FastAPI app — all SSH + Docker logic
│   ├── requirements.txt
│   ├── Dockerfile
│   ├── .env.example         # copy to .env and fill in
│   └── .env                 # your secrets — never commit this
├── frontend/
│   └── index.html           # entire UI — open directly in browser
├── docker-compose.yml       # runs the backend in a container
├── .gitignore
└── README.md
```

---

## API reference

| Method | Endpoint | Description |
|---|---|---|
| `GET` | `/health` | Connection check |
| `GET` | `/files?path=~` | List files and directories at path |
| `GET` | `/file?path=/...` | Read file contents |
| `POST` | `/file` | Write file `{ path, content }` |
| `DELETE` | `/file?path=/...` | Delete file or directory |
| `POST` | `/mkdir?path=/...` | Create directory |
| `POST` | `/docker` | Run any docker command `{ command, cwd }` |
| `GET` | `/containers` | List all containers with status |
| `GET` | `/logs?name=X&lines=150` | Tail container logs |

---

## Security notes

- The backend binds to `localhost:8000` by default — it is not reachable from outside your machine
- **Never commit `backend/.env`** — it contains your server credentials. The `.gitignore` covers this
- The `allow_origins=["*"]` CORS setting is intentional since the frontend is a local file — it never receives requests from other origins in practice
- If you want to run the backend on a shared machine, add HTTP Basic Auth or restrict the bind address

---

## Troubleshooting

**`Authentication failed: transport shut down or saw EOF`**
Your private key isn't in the server's `authorized_keys`. Run `ssh-copy-id` (see setup above) or set `SSH_PASSWORD` instead.

**`Connection refused` on the frontend**
The backend isn't running. Check `uvicorn main:app --port 8000` is up and on port 8000.

**Containers not showing**
Docker may require `sudo` on your server. Add your user to the docker group:
```bash
sudo usermod -aG docker $USER
# then reconnect your SSH session
```

**`base64: command not found` when saving files**
Your server is missing `base64` (rare on minimal Alpine images). Install it:
```bash
# Alpine
apk add coreutils
# Debian/Ubuntu
apt-get install -y coreutils
```

---

## Contributing

PRs welcome. The codebase is intentionally small — `main.py` is under 130 lines and `index.html` is self-contained with no build step.

---

## License

MIT