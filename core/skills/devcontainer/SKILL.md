---
name: devcontainer
description: "Advanced Dev Container configuration and security hardening. Use when setting up development environments, implementing secure sandboxes for coding agents, or neutralizing supply chain attack vectors in devcontainer.json (Tessl security standards)."
---

# Dev Container Hardening (Tessl Standards)

## Core Principles

- **Zero-Trust Sandbox**: Design development environments as isolated sandboxes. Limit access to the host machine and other containers.
- **Drop Capabilities**: Always drop all kernel capabilities (`ALL`) and add only what's necessary (e.g., `SYS_PTRACE`).
- **No Sudo**: Prefer non-privileged users. If `sudo` is required, disable it by default in security-critical paths.
- **Isolation Layers**: Use read-only Docker socket proxies to protect the host Docker daemon.

## Security Configurations

### 1. Hardening `devcontainer.json`

Implement a three-layer defense to limit the blast radius of supply chain attacks.

```json
{
  "name": "Hardened Development Environment",
  "dockerComposeFile": "docker-compose.yml",
  "service": "dev",
  "workspaceFolder": "/app",
  "remoteUser": "developer",
  "runArgs": [
    "--cap-drop=ALL",
    "--security-opt=no-new-privileges",
    "--read-only",
    "--tmpfs=/tmp",
    "--tmpfs=/home/developer/.vscode-server"
  ],
  "containerEnv": {
    "VSCODE_IPC_HOOK_CLI": "" // Neutralize VS Code IPC escape vectors
  },
  "customizations": {
    "vscode": {
      "settings": {
        "remote.SSH.useLocalServer": false,
        "terminal.integrated.inheritEnv": false
      }
    }
  }
}
```

### 2. Neutralizing Attack Vectors

- **Docker Socket**: Use a proxy service instead of mounting `/var/run/docker.sock` directly.
- **IPC Escape**: Nullify `VSCODE_IPC_HOOK_CLI` to prevent scripts from escaping the container using VS Code's internal CLI.
- **Credential Leakage**: Disable VS Code credential helpers to ensure SSH keys and Git configurations are not leaked from the host.

### 3. Professional Workflows

- **Automatic Cleanup**: Automate socket and temporary file cleanup on container exit.
- **Restricted Network**: Use `internal: true` in `docker-compose.yml` for services that don't need internet access.
- **Minimal Tools**: Avoid pre-installing high-risk tools like `curl`, `wget`, or compilers in the final dev runtime if not strictly required.

## Checklist for 2026 Dev Containers

- [ ] **Drop Capabilities**: `--cap-drop=ALL` in `runArgs`.
- [ ] **Non-Privileged User**: Ensure `remoteUser` is NOT root.
- [ ] **No New Privileges**: `--security-opt=no-new-privileges`.
- [ ] **Sandbox Hardening**: Mount host directories as `ro` (read-only) whenever possible.
- [ ] **Secure Extensions**: Vet all pre-installed VS Code extensions for supply chain risks.
