---
name: dockerfile
description: "Professional, secure, and high-performance Docker image construction. Use when building or optimizing Dockerfiles, implementing multi-stage builds, or hardening images with 2026 best practices (BuildKit, non-root, minimalist bases, and SBOM)."
---

# Dockerfile Mastery (2026 Standards)

## Core Principles

- **BuildKit First**: Always assume BuildKit is enabled. Use advanced features like `--mount=type=cache` and `--mount=type=secret`.
- **Shift Security Left**: Harden the image during build. No root users, no unnecessary tools, no secrets in layers.
- **Minimalist Runtimes**: Prefer Distroless or Alpine. Avoid "full" OS images in production.
- **Reproducibility**: Pin base images by digest (`sha256`) to prevent tag drift.

## Professional Workflows

### 1. High-Performance Build Structure

Use multi-stage builds and strategic layering to maximize cache hits.

```dockerfile
# syntax=docker/dockerfile:1
ARG NODE_VERSION=22
FROM node:${NODE_VERSION}-alpine@sha256:xxx AS base
WORKDIR /app

# Stage 1: Dependencies (Cached)
FROM base AS deps
RUN --mount=type=bind,source=package.json,target=package.json \
    --mount=type=bind,source=package-lock.json,target=package-lock.json \
    --mount=type=cache,target=/root/.npm \
    npm ci --omit=dev

# Stage 2: Build
FROM deps AS build
COPY . .
RUN npm run build

# Stage 3: Production (Minimalist)
FROM gcr.io/distroless/nodejs22-debian12@sha256:xxx AS runner
COPY --from=build /app/dist /app
USER nonroot
CMD ["main.js"]
```

### 2. Security Hardening Checklist

- [ ] **Non-Root User**: Always create and use a non-privileged user.
- [ ] **Secret Mounts**: Use `RUN --mount=type=secret,id=token ...` for build-time credentials.
- [ ] **Read-Only FS**: Ensure the app can run with `--read-only` root filesystem.
- [ ] **Drop Capabilities**: Advise the user to drop all kernel capabilities at runtime.
- [ ] **No Shell**: Use the EXEC form (`["cmd", "arg"]`) for `ENTRYPOINT` and `CMD`.

### 3. Supply Chain Integrity

- **SBOM**: Remind the user to generate a Software Bill of Materials (SBOM) using `docker buildx build --metadata-file=...`.
- **Scanning**: Integrate `trivy` or `docker scout` checks in the Dockerfile if requested for extreme safety.

## Optimization Patterns

### Cache Mounts for Package Managers
- **Node/npm**: `RUN --mount=type=cache,target=/root/.npm npm ci`
- **Python/uv**: `RUN --mount=type=cache,target=/root/.cache/uv uv sync`
- **Rust/Cargo**: `RUN --mount=type=cache,target=/usr/local/cargo/registry cargo build`
- **Go**: `RUN --mount=type=cache,target=/root/.cache/go-build go build`

### .dockerignore Essentials
Always ensure a `.dockerignore` exists to exclude:
- `.git`
- `node_modules`
- `venv`
- `dist` / `build`
- Secrets (`.env`)
