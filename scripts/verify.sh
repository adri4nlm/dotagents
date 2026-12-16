#!/usr/bin/env bash
set -euo pipefail

DOTAGENTS_DIR="$(cd "$(dirname "$0")/.." && pwd)"

echo "==> 1. Validating JSON and TOML configs"
jq empty \
    "$DOTAGENTS_DIR/profiles.json" \
    "$DOTAGENTS_DIR/adapters/antigravity/config.base.json" \
    "$DOTAGENTS_DIR/adapters/antigravity/hooks.fragment.json" \
    "$DOTAGENTS_DIR/adapters/antigravity/keybindings.json" \
    "$DOTAGENTS_DIR/adapters/claude/hooks.fragment.json" \
    "$DOTAGENTS_DIR/adapters/claude/settings.base.json" \
    "$DOTAGENTS_DIR/core/skills/frontend-ux-audit/references/verdict-schema.json" \
    "$HOME/.gemini/config/config.json" \
    "$HOME/.gemini/config/hooks.json" \
    "$HOME/.gemini/config/skills.json" \
    "$HOME/.claude/settings.json"
python3 -c 'import pathlib, sys, tomllib; tomllib.loads(pathlib.Path(sys.argv[1]).read_text(encoding="utf-8"))' \
    "$DOTAGENTS_DIR/adapters/codex/config.base.toml"

echo "==> 2. Validating shell scripts, Python tools & Markdown"
bash -n "$DOTAGENTS_DIR/install.sh" "$DOTAGENTS_DIR/scripts/verify.sh" "$DOTAGENTS_DIR/hooks/quality-gate/build.sh"
python3 -m py_compile "$DOTAGENTS_DIR/scripts/ci-watch" "$DOTAGENTS_DIR/scripts/report-friction" "$DOTAGENTS_DIR/scripts/audit-skills.py" "$DOTAGENTS_DIR/scripts/dotagents-profile" "$DOTAGENTS_DIR/core/skills/deep-code-audit/scripts/validate-audit.py" "$DOTAGENTS_DIR/core/skills/deep-code-audit/scripts/test_validate_audit.py" "$DOTAGENTS_DIR/core/skills/frontend-ux-audit/scripts/validate-ux-audit.py" "$DOTAGENTS_DIR/core/skills/frontend-ux-audit/scripts/test_validate_ux_audit.py"
python3 -m unittest discover -s "$DOTAGENTS_DIR/scripts" -p 'test_*.py' -v
python3 "$DOTAGENTS_DIR/core/skills/deep-code-audit/scripts/test_validate_audit.py" -v
python3 "$DOTAGENTS_DIR/core/skills/frontend-ux-audit/scripts/test_validate_ux_audit.py" -v
python3 "$DOTAGENTS_DIR/scripts/audit-skills.py"
rumdl fmt --check --no-cache --disable MD013 \
    "$DOTAGENTS_DIR/README.md" \
    "$DOTAGENTS_DIR/core/AGENTS.md" \
    "$DOTAGENTS_DIR/core/rules/SOUL.md" \
    "$DOTAGENTS_DIR/core/rules/simplified_technical_english.md" \
    "$DOTAGENTS_DIR/core/rules/rtk.md" \
    "$DOTAGENTS_DIR/adapters/antigravity/GEMINI.md" \
    "$DOTAGENTS_DIR/adapters/claude/CLAUDE.md" \
    "$DOTAGENTS_DIR/adapters/codex/AGENTS.md" \
    "$DOTAGENTS_DIR"/core/agents/*.md

echo "==> 3. Running Rust unit tests & clippy"
cargo test --manifest-path "$DOTAGENTS_DIR/hooks/quality-gate/Cargo.toml"
cargo clippy --manifest-path "$DOTAGENTS_DIR/hooks/quality-gate/Cargo.toml" -- -D warnings

echo "==> 4. Checking zero broken symlinks across ~/.agents, ~/.claude, ~/.gemini, ~/.codex"
python3 - <<'PY'
import os
from pathlib import Path

broken = []
bases = [
    Path.home() / ".agents/agents",
    Path.home() / ".agents/skills",
    Path.home() / ".claude/agents",
    Path.home() / ".claude/skills",
    Path.home() / ".gemini/skills",
    Path.home() / ".gemini/config/rules",
]
codex_home = Path(os.environ.get("CODEX_HOME") or (Path.home() / ".codex"))
if (codex_home / ".dotagents-managed-skills.json").is_file():
    bases.append(codex_home / "skills")
for base in bases:
    if not base.exists():
        continue
    for p in base.iterdir():
        if p.name.startswith("."):
            continue
        if p.is_symlink() and not p.exists():
            broken.append(f"{p} -> {os.readlink(p)}")
assert not broken, f"Broken symlinks found: {broken}"
print("Zero broken symlinks.")
PY

echo "==> 5. Running cross-CLI E2E tests against ~/.agents/bin/quality-gate"
python3 - <<'PY'
import json
import subprocess
import tempfile
from pathlib import Path

BIN = str(Path.home() / ".agents/bin/quality-gate")


def run_gate(payload: dict, post: bool = False) -> str:
    cmd = [BIN, "--post"] if post else [BIN]
    proc = subprocess.run(
        cmd,
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=True,
    )
    return proc.stdout


with tempfile.TemporaryDirectory() as tmp:
    t = Path(tmp)

    # --- PreToolUse (default): hard syntax boundary only ---
    # Antigravity syntax denies
    for name, content in [
        ("bad.json", '{"a": '),
        ("bad.jsonl", '{"a": 1}\n{"b": \n'),
        ("bad.yaml", "a: [\n"),
        ("bad.toml", "k = \n"),
        ("bad.sh", "if [ true; then\n"),
    ]:
        res = json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / name), "Content": content}}}))
        assert res["decision"] == "deny" and "SYNTAX ERROR" in res["reason"], (name, res)

    # Antigravity allows unformatted JSON, unformatted Markdown, and valid files
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "x.txt"), "Content": "hi"}}})) == {"decision": "allow"}
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "unfmt.json"), "Content": '{"a":1,"b":2}'}}})) == {"decision": "allow"}
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "unfmt.md"), "Content": "#NoSpace\n"}}})) == {"decision": "allow"}
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "ok.yaml"), "Content": "---\na: 1\n---\nb: 2\n"}}})) == {"decision": "allow"}
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "ok.toml"), "Content": 'k = "v"\n'}}})) == {"decision": "allow"}
    assert json.loads(run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(t / "ok.sh"), "Content": "#!/usr/bin/env bash\necho ok\n"}}})) == {"decision": "allow"}

    # Claude Code syntax denies (Python & Go)
    res_cc_bad_py = json.loads(run_gate({
        "tool_name": "Write",
        "tool_input": {"file_path": str(t / "bad_syntax.py"), "content": "def f(:\n    pass\n"},
    }))
    assert res_cc_bad_py["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "SYNTAX ERROR" in res_cc_bad_py["hookSpecificOutput"]["permissionDecisionReason"], res_cc_bad_py

    res_cc_bad_go = json.loads(run_gate({
        "tool_name": "Write",
        "tool_input": {"file_path": str(t / "bad_syntax.go"), "content": "package main\nfunc main( {\n}\n"},
    }))
    assert res_cc_bad_go["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "SYNTAX ERROR" in res_cc_bad_go["hookSpecificOutput"]["permissionDecisionReason"], res_cc_bad_go

    # Claude Code allows valid syntax & mid-refactor Python/Go lint/type issues
    assert run_gate({"tool_name": "Write", "tool_input": {"file_path": str(t / "x.txt"), "content": "hi"}}) == ""
    assert run_gate({"tool_name": "Write", "tool_input": {"file_path": str(t / "ok.py"), "content": "def f(x: int) -> int:\n    return x\n"}}) == ""

    py_file = t / "edit_test.py"
    py_file.write_text("def f(x: int) -> int:\n    return x\n", encoding="utf-8")
    assert run_gate({
        "tool_name": "Edit",
        "tool_input": {"file_path": str(py_file), "old_string": "return x", "new_string": 'return "wrong"'},
    }) == ""
    assert run_gate({
        "tool_name": "MultiEdit",
        "tool_input": {
            "file_path": str(py_file),
            "edits": [{"old_string": "return x", "new_string": "import os\n    return x"}],
        },
    }) == ""
    res_cc_edit_syntax = json.loads(run_gate({
        "tool_name": "Edit",
        "tool_input": {"file_path": str(py_file), "old_string": "return x", "new_string": "return ("},
    }))
    assert res_cc_edit_syntax["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert "SYNTAX ERROR" in res_cc_edit_syntax["hookSpecificOutput"]["permissionDecisionReason"], res_cc_edit_syntax

    assert run_gate({
        "tool_name": "Write",
        "tool_input": {"file_path": str(t / "mid_refactor.go"), "content": 'package main\nimport "fmt"\nfunc main() {\n\tfmt.Printf("%d", "s")\n}\n'},
    }) == ""

    # --- PostToolUse (--post): silent auto-formatter ---
    fmt_md = t / "fmt.md"
    fmt_md.write_text("#NoSpace\n", encoding="utf-8")
    out_md = run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(fmt_md)}}}, post=True)
    assert out_md.strip() == "{}", repr(out_md)
    assert fmt_md.read_text(encoding="utf-8") == "# NoSpace\n", repr(fmt_md.read_text())

    fmt_py = t / "fmt.py"
    fmt_py.write_text("def f( x ):return x\n", encoding="utf-8")
    out_py = run_gate({"tool_name": "Write", "tool_input": {"file_path": str(fmt_py)}}, post=True)
    assert out_py == "", repr(out_py)
    assert fmt_py.read_text(encoding="utf-8") == "def f(x):\n    return x\n", repr(fmt_py.read_text())

    fmt_go = t / "fmt.go"
    fmt_go.write_text("package main\nfunc   main( ) {\nprintln(1)\n}\n", encoding="utf-8")
    out_go = run_gate({"tool_name": "Write", "tool_input": {"file_path": str(fmt_go)}}, post=True)
    assert out_go == "", repr(out_go)
    assert fmt_go.read_text(encoding="utf-8") == "package main\n\nfunc main() {\n\tprintln(1)\n}\n", repr(fmt_go.read_text())

    fmt_json = t / "fmt.json"
    fmt_json.write_text('{"b":2,"a":1}', encoding="utf-8")
    out_json = run_gate({"toolCall": {"name": "write_file", "args": {"TargetFile": str(fmt_json)}}}, post=True)
    assert out_json.strip() == "{}", repr(out_json)
    formatted_json = fmt_json.read_text(encoding="utf-8")
    assert "\n" in formatted_json.strip() and json.loads(formatted_json) == {"b": 2, "a": 1}, repr(formatted_json)

    fmt_jsonl = t / "fmt.jsonl"
    fmt_jsonl.write_text('{"a":  1 }\n{"b":  2}\n', encoding="utf-8")
    out_jsonl = run_gate({"tool_name": "Write", "tool_input": {"file_path": str(fmt_jsonl)}}, post=True)
    assert out_jsonl == "", repr(out_jsonl)
    jsonl_lines = fmt_jsonl.read_text(encoding="utf-8").splitlines()
    assert len(jsonl_lines) == 2 and all(": " not in line for line in jsonl_lines), repr(jsonl_lines)
    assert [json.loads(line) for line in jsonl_lines] == [{"a": 1}, {"b": 2}]

    # Skip formatting when Antigravity payload includes non-empty "error"
    err_md = t / "err.md"
    err_md.write_text("#NoSpace\n", encoding="utf-8")
    out_err = run_gate({"toolCall": {"name": "write_file", "args": {"Path": str(err_md)}}, "error": "tool failed"}, post=True)
    assert out_err.strip() == "{}", repr(out_err)
    assert err_md.read_text(encoding="utf-8") == "#NoSpace\n", repr(err_md.read_text())

    # Skip expanding minified single-line JSON on Edit / edit_file
    min_cc = t / "min_cc.json"
    min_cc.write_text('{"a":1,"b":2}\n', encoding="utf-8")
    out_min_cc = run_gate({"tool_name": "Edit", "tool_input": {"file_path": str(min_cc)}}, post=True)
    assert out_min_cc == "", repr(out_min_cc)
    assert min_cc.read_text(encoding="utf-8") == '{"a":1,"b":2}\n', repr(min_cc.read_text())

    min_agy = t / "min_agy.json"
    min_agy.write_text('{"a":1,"b":2}\n', encoding="utf-8")
    out_min_agy = run_gate({"toolCall": {"name": "edit_file", "args": {"Path": str(min_agy)}}}, post=True)
    assert out_min_agy.strip() == "{}", repr(out_min_agy)
    assert min_agy.read_text(encoding="utf-8") == '{"a":1,"b":2}\n', repr(min_agy.read_text())

print("ALL CROSS-CLI E2E TESTS PASSED!")
PY
rm -f "$HOME/.agents/logs/quality-gate.log"

echo "==> 6. Testing container-mode install in isolated temp HOME"
TMP_HOME="$(mktemp -d)"
TMP_SANDBOX="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX"' EXIT
mkdir -p "$TMP_SANDBOX/skills/my-sandbox-skill" "$TMP_SANDBOX/.agents/bin"
cp "$HOME/.agents/bin/quality-gate" "$TMP_SANDBOX/.agents/bin/quality-gate"
printf -- "---\nname: my-sandbox-skill\ndescription: test\n---\n" > "$TMP_SANDBOX/skills/my-sandbox-skill/SKILL.md"

HOME="$TMP_HOME" CODEX_HOME="$TMP_HOME/.codex" DOTAGENTS_AGENT_HOME="$TMP_SANDBOX" "$DOTAGENTS_DIR/install.sh" --container --no-build --quiet

jq empty "$TMP_HOME/.gemini/config/config.json" "$TMP_HOME/.gemini/config/hooks.json" "$TMP_HOME/.gemini/config/skills.json" "$TMP_HOME/.claude/settings.json"
[ -L "$TMP_HOME/.gemini/GEMINI.md" ] && [ -e "$TMP_HOME/.gemini/GEMINI.md" ]
[ -L "$TMP_HOME/.gemini/config/rules/SOUL.md" ] && [ -e "$TMP_HOME/.gemini/config/rules/SOUL.md" ]
[ -L "$TMP_HOME/.agents/agents" ] && [ -d "$TMP_HOME/.agents/agents" ]
[ -L "$TMP_HOME/.claude/CLAUDE.md" ] && [ -e "$TMP_HOME/.claude/CLAUDE.md" ]
for agent_file in reviewer.md verifier.md; do
    [ -L "$TMP_HOME/.claude/agents/$agent_file" ] && [ -e "$TMP_HOME/.claude/agents/$agent_file" ]
done
for removed_agent in architect.md implementer.md planner.md; do
    [ ! -e "$TMP_HOME/.claude/agents/$removed_agent" ] && [ ! -L "$TMP_HOME/.claude/agents/$removed_agent" ]
done
[ -L "$TMP_HOME/.claude/skills/my-sandbox-skill" ] && [ -e "$TMP_HOME/.claude/skills/my-sandbox-skill" ]
[ -f "$TMP_HOME/.codex/AGENTS.md" ] && [ -s "$TMP_HOME/.codex/AGENTS.md" ]
[ -f "$TMP_HOME/.codex/config.toml" ]
[ -f "$TMP_HOME/.codex/agents/reviewer.toml" ] && [ -f "$TMP_HOME/.codex/agents/verifier.toml" ]
[ -L "$TMP_HOME/.codex/skills/my-sandbox-skill" ] && [ -e "$TMP_HOME/.codex/skills/my-sandbox-skill" ]
[ -L "$TMP_HOME/.agents/dotagents" ] && [ -d "$TMP_HOME/.agents/dotagents" ]
[ -x "$TMP_HOME/.agents/bin/dotagents-profile" ]
[ -x "$TMP_HOME/.local/bin/dotagents-profile" ]
"$TMP_HOME/.local/bin/dotagents-profile" list >/dev/null
[ -x "$TMP_HOME/.agents/bin/quality-gate" ]
[ -x "$TMP_HOME/.agents/bin/ci-watch" ]
[ -x "$TMP_HOME/.local/bin/ci-watch" ]
"$TMP_HOME/.local/bin/ci-watch" --help >/dev/null
[ -x "$TMP_HOME/.agents/bin/report-friction" ]
[ -x "$TMP_HOME/.local/bin/report-friction" ]
"$TMP_HOME/.local/bin/report-friction" --help >/dev/null
"$TMP_HOME/.local/bin/report-friction" \
    --category tool \
    --summary "verify.sh container smoke test" \
    --log-file "$TMP_HOME/friction.jsonl" \
    --json | jq -e '.category == "tool" and .summary == "verify.sh container smoke test"' >/dev/null
[ -s "$TMP_HOME/friction.jsonl" ]

TMP_HOME="$TMP_HOME" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path(os.environ["TMP_HOME"])

agy_hooks = json.loads((home / ".gemini/config/hooks.json").read_text(encoding="utf-8"))
qg = agy_hooks["code-quality-gate"]
assert any(
    "quality-gate" in h.get("command", "") and "--post" not in h.get("command", "")
    for group in qg.get("PreToolUse", [])
    for h in group.get("hooks", [])
), qg
assert any(
    "quality-gate" in h.get("command", "") and "--post" in h.get("command", "")
    for group in qg.get("PostToolUse", [])
    for h in group.get("hooks", [])
), qg

cc_settings = json.loads((home / ".claude/settings.json").read_text(encoding="utf-8"))
assert cc_settings.get("attribution") == {"commit": "", "pr": ""}, cc_settings
cc_hooks = cc_settings["hooks"]
assert any(
    "quality-gate" in h.get("command", "") and "--post" not in h.get("command", "")
    for group in cc_hooks.get("PreToolUse", [])
    for h in group.get("hooks", [])
), cc_hooks
assert any(
    "quality-gate" in h.get("command", "") and "--post" in h.get("command", "")
    for group in cc_hooks.get("PostToolUse", [])
    for h in group.get("hooks", [])
), cc_hooks

import tomllib

codex_agents_md = (home / ".codex/AGENTS.md").read_text(encoding="utf-8")
assert "No AI Attribution (Default)" in codex_agents_md
assert "Codex CLI Operational Rules" in codex_agents_md
assert "SOUL.md" in codex_agents_md
assert "ASD-STE100" in codex_agents_md

codex_cfg = tomllib.loads((home / ".codex/config.toml").read_text(encoding="utf-8"))
assert codex_cfg["project_doc_fallback_filenames"] == ["CLAUDE.md", "GEMINI.md"], codex_cfg
assert codex_cfg["project_doc_max_bytes"] == 65536, codex_cfg
assert codex_cfg["personality"] == "pragmatic", codex_cfg
assert codex_cfg["web_search"] == "live", codex_cfg

rev_toml = tomllib.loads((home / ".codex/agents/reviewer.toml").read_text(encoding="utf-8"))
assert rev_toml["name"] == "reviewer" and rev_toml.get("sandbox_mode") == "read-only", rev_toml
assert "Read-Only" in rev_toml["developer_instructions"], rev_toml
ver_toml = tomllib.loads((home / ".codex/agents/verifier.toml").read_text(encoding="utf-8"))
assert ver_toml["name"] == "verifier" and "sandbox_mode" not in ver_toml, ver_toml
assert "Evidence-Based Verification" in ver_toml["developer_instructions"], ver_toml

skills_cfg = json.loads((home / ".gemini/config/skills.json").read_text(encoding="utf-8"))
skill_paths = [e.get("path", "") for e in skills_cfg.get("entries", [])]
assert any(p.endswith("/core/skills") for p in skill_paths), skill_paths
assert not any("external/cc-skills-golang" in p for p in skill_paths), skill_paths
assert not any("/profiles/" in p for p in skill_paths), skill_paths
assert not (home / ".claude/skills/golang-how-to").exists()
assert not (home / ".claude/skills/ruff").exists()
assert not (home / ".claude/skills/rust-best-practices").exists()
assert not (home / ".claude/skills/impeccable").exists()
assert (home / ".claude/skills/gh-cli").is_symlink()
assert (home / ".claude/skills/deep-code-audit").is_symlink()
assert (home / ".claude/skills/frontend-ux-audit").is_symlink()
assert not (home / ".codex/skills/golang-how-to").exists()
assert not (home / ".codex/skills/ruff").exists()
assert not (home / ".codex/skills/rust-best-practices").exists()
assert not (home / ".codex/skills/impeccable").exists()
assert (home / ".codex/skills/gh-cli").is_symlink()
assert (home / ".codex/skills/deep-code-audit").is_symlink()
assert (home / ".codex/skills/frontend-ux-audit").is_symlink()
PY

echo "==> 6b. Testing non-destructive Codex preservation (auth.json, existing config.toml, .system, local skills)"
TMP_CODEX_PRESERVE="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE"' EXIT
mkdir -p "$TMP_CODEX_PRESERVE/.codex/skills/.system/builtin" \
         "$TMP_CODEX_PRESERVE/.codex/skills/my-local-skill" \
         "$TMP_CODEX_PRESERVE/.agents/skills/my-external-skill"
printf '{"token":"sentinel-do-not-touch"}\n' > "$TMP_CODEX_PRESERVE/.codex/auth.json"
chmod 600 "$TMP_CODEX_PRESERVE/.codex/auth.json"
printf '# My pre-existing Codex instructions\n' > "$TMP_CODEX_PRESERVE/.codex/AGENTS.md"
printf -- '---\nname: builtin\ndescription: sys\n---\n' > "$TMP_CODEX_PRESERVE/.codex/skills/.system/builtin/SKILL.md"
printf -- '---\nname: my-local-skill\ndescription: local\n---\n' > "$TMP_CODEX_PRESERVE/.codex/skills/my-local-skill/SKILL.md"
printf -- '---\nname: my-external-skill\ndescription: custom\n---\n' > "$TMP_CODEX_PRESERVE/.agents/skills/my-external-skill/SKILL.md"
ln -s "$TMP_CODEX_PRESERVE/.agents/skills/my-external-skill" "$TMP_CODEX_PRESERVE/.codex/skills/my-external-skill"
cat > "$TMP_CODEX_PRESERVE/.codex/config.toml" <<'TOML'
model = "custom-model"
notify = [
  "echo",
  "done",
]

[projects."/tmp/example"]
trust_level = "trusted"

[hooks.state]
"/tmp/hooks.json:pre_tool_use:0:0" = { enabled = true, trusted_hash = "sha256:abc" }
TOML
chmod 600 "$TMP_CODEX_PRESERVE/.codex/config.toml"

HOME="$TMP_CODEX_PRESERVE" CODEX_HOME="$TMP_CODEX_PRESERVE/.codex" "$DOTAGENTS_DIR/install.sh" --container --no-build --quiet
# Re-run to verify idempotency
HOME="$TMP_CODEX_PRESERVE" CODEX_HOME="$TMP_CODEX_PRESERVE/.codex" "$DOTAGENTS_DIR/install.sh" --container --no-build --quiet

TMP_CODEX_PRESERVE="$TMP_CODEX_PRESERVE" python3 - <<'PY'
import os
import tomllib
from pathlib import Path

home = Path(os.environ["TMP_CODEX_PRESERVE"])
codex = home / ".codex"

assert (codex / "auth.json").read_text(encoding="utf-8") == '{"token":"sentinel-do-not-touch"}\n'
assert (codex / "AGENTS.md.pre-dotagents.bak").read_text(encoding="utf-8") == "# My pre-existing Codex instructions\n"
assert (codex / "config.toml.pre-dotagents.bak").is_file()
assert (codex / "skills/.system/builtin/SKILL.md").is_file()
assert (codex / "skills/my-local-skill/SKILL.md").is_file()
assert (codex / "skills/my-external-skill").is_symlink() and (codex / "skills/my-external-skill/SKILL.md").is_file()
assert (codex / "skills/gh-cli").is_symlink()

cfg = tomllib.loads((codex / "config.toml").read_text(encoding="utf-8"))
assert cfg["model"] == "custom-model", cfg
assert cfg["notify"] == ["echo", "done"], cfg
assert cfg["project_doc_fallback_filenames"] == ["CLAUDE.md", "GEMINI.md"], cfg
assert cfg["project_doc_max_bytes"] == 65536, cfg
assert cfg["personality"] == "pragmatic", cfg
assert cfg["web_search"] == "live", cfg
assert cfg["projects"]["/tmp/example"]["trust_level"] == "trusted", cfg
assert cfg["hooks"]["state"]["/tmp/hooks.json:pre_tool_use:0:0"]["trusted_hash"] == "sha256:abc", cfg
PY

if command -v codex >/dev/null 2>&1; then
    TMP_CODEX_WS="$(mktemp -d)"
    trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "$TMP_CODEX_WS"' EXIT
    CODEX_PROMPT_OUT="$(cd "$TMP_CODEX_WS" && HOME="$TMP_HOME" CODEX_HOME="$TMP_HOME/.codex" codex debug prompt-input "hello")"
    printf '%s' "$CODEX_PROMPT_OUT" | grep -q "No AI Attribution (Default)"
    printf '%s' "$CODEX_PROMPT_OUT" | grep -q "gh-cli"
    printf '%s' "$CODEX_PROMPT_OUT" | grep -q "Senior Code Reviewer"
fi

echo "==> 7. Testing --list-profiles and profile installation in isolated temp HOMEs"
LIST_OUT="$("$DOTAGENTS_DIR/install.sh" --list-profiles)"
for prof in go rust python frontend; do
    printf '%s\n' "$LIST_OUT" | grep -q "  - $prof:"
done

TMP_RUST_PY="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "${TMP_CODEX_WS:-}" "$TMP_RUST_PY"' EXIT
HOME="$TMP_RUST_PY" CODEX_HOME="$TMP_RUST_PY/.codex" "$DOTAGENTS_DIR/install.sh" --container --no-build --profile rust,python --quiet
for expected in rust-best-practices competitive-rust rust-competitive-optimization ruff ty uv gh-cli; do
    [ -L "$TMP_RUST_PY/.claude/skills/$expected" ] && [ -e "$TMP_RUST_PY/.claude/skills/$expected" ]
    [ -L "$TMP_RUST_PY/.codex/skills/$expected" ] && [ -e "$TMP_RUST_PY/.codex/skills/$expected" ]
done
[ ! -e "$TMP_RUST_PY/.claude/skills/apollo-router" ]
[ ! -e "$TMP_RUST_PY/.claude/skills/golang-how-to" ]
[ ! -e "$TMP_RUST_PY/.claude/skills/impeccable" ]
[ ! -e "$TMP_RUST_PY/.codex/skills/apollo-router" ]
[ ! -e "$TMP_RUST_PY/.codex/skills/golang-how-to" ]
[ ! -e "$TMP_RUST_PY/.codex/skills/impeccable" ]
TMP_RUST_PY="$TMP_RUST_PY" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path(os.environ["TMP_RUST_PY"])
skill_paths = [e.get("path", "") for e in json.loads((home / ".gemini/config/skills.json").read_text(encoding="utf-8"))["entries"]]
assert any(p.endswith("/external/apollographql-skills/skills") for p in skill_paths), skill_paths
assert any(p.endswith("/profiles/rust") for p in skill_paths), skill_paths
assert any(p.endswith("/external/astral-agent-plugins/plugins/astral/skills") for p in skill_paths), skill_paths
assert not any("/profiles/frontend" in p for p in skill_paths), skill_paths
assert not any("external/cc-skills-golang" in p for p in skill_paths), skill_paths
PY

TMP_FRONTEND="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "${TMP_CODEX_WS:-}" "$TMP_RUST_PY" "$TMP_FRONTEND"' EXIT
HOME="$TMP_FRONTEND" CODEX_HOME="$TMP_FRONTEND/.codex" "$DOTAGENTS_DIR/install.sh" --container --no-build --profile frontend --quiet
for expected in unslop react-best-practices composition-patterns web-design-guidelines impeccable tailwind-patterns typescript-pro gh-cli; do
    [ -L "$TMP_FRONTEND/.claude/skills/$expected" ] && [ -e "$TMP_FRONTEND/.claude/skills/$expected" ]
    [ -L "$TMP_FRONTEND/.codex/skills/$expected" ] && [ -e "$TMP_FRONTEND/.codex/skills/$expected" ]
done
[ ! -e "$TMP_FRONTEND/.claude/skills/deploy-to-vercel" ]
[ ! -e "$TMP_FRONTEND/.claude/skills/rust-best-practices" ]
[ ! -e "$TMP_FRONTEND/.codex/skills/deploy-to-vercel" ]
[ ! -e "$TMP_FRONTEND/.codex/skills/rust-best-practices" ]

if [ -d "$DOTAGENTS_DIR/external/cc-skills-golang/skills/golang-how-to" ]; then
    TMP_GO="$(mktemp -d)"
    trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "${TMP_CODEX_WS:-}" "$TMP_RUST_PY" "$TMP_FRONTEND" "$TMP_GO"' EXIT
    HOME="$TMP_GO" CODEX_HOME="$TMP_GO/.codex" "$DOTAGENTS_DIR/install.sh" --container --no-build --with-golang-skills --quiet
    [ -L "$TMP_GO/.claude/skills/golang-how-to" ] && [ -e "$TMP_GO/.claude/skills/golang-how-to" ]
    [ -L "$TMP_GO/.claude/skills/golang-testing" ] && [ -e "$TMP_GO/.claude/skills/golang-testing" ]
    [ -L "$TMP_GO/.codex/skills/golang-how-to" ] && [ -e "$TMP_GO/.codex/skills/golang-how-to" ]
    [ -L "$TMP_GO/.codex/skills/golang-testing" ] && [ -e "$TMP_GO/.codex/skills/golang-testing" ]
    TMP_GO="$TMP_GO" python3 - <<'PY'
import json
import os
from pathlib import Path

home = Path(os.environ["TMP_GO"])
skill_paths = [e.get("path", "") for e in json.loads((home / ".gemini/config/skills.json").read_text(encoding="utf-8"))["entries"]]
assert any(p.endswith("/external/cc-skills-golang/skills") for p in skill_paths), skill_paths
PY
fi

TMP_ENV_PROF="$(mktemp -d)"
TMP_REPO="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "${TMP_CODEX_WS:-}" "$TMP_RUST_PY" "$TMP_FRONTEND" "${TMP_GO:-}" "$TMP_ENV_PROF" "$TMP_REPO"' EXIT
HOME="$TMP_ENV_PROF" CODEX_HOME="$TMP_ENV_PROF/.codex" DOTAGENTS_PROFILES="rust" "$DOTAGENTS_DIR/install.sh" --container --no-build --quiet
[ -L "$TMP_ENV_PROF/.claude/skills/rust-best-practices" ] && [ -e "$TMP_ENV_PROF/.claude/skills/rust-best-practices" ]
[ -L "$TMP_ENV_PROF/.codex/skills/rust-best-practices" ] && [ -e "$TMP_ENV_PROF/.codex/skills/rust-best-practices" ]
HOME="$TMP_ENV_PROF" CODEX_HOME="$TMP_ENV_PROF/.codex" DOTAGENTS_PROFILES="rust" "$DOTAGENTS_DIR/install.sh" --container --no-build --profile none --quiet
[ ! -e "$TMP_ENV_PROF/.claude/skills/rust-best-practices" ]
[ ! -e "$TMP_ENV_PROF/.codex/skills/rust-best-practices" ]

git -C "$TMP_REPO" init -q
HOME="$TMP_ENV_PROF" "$TMP_ENV_PROF/.local/bin/dotagents-profile" apply --dir "$TMP_REPO" --profile rust >/dev/null
[ -f "$TMP_REPO/.agents/skills.json" ]
[ -L "$TMP_REPO/.claude/skills/rust-best-practices" ]
[ -L "$TMP_REPO/.codex/skills/rust-best-practices" ]
[ -z "$(git -C "$TMP_REPO" status --porcelain)" ]
HOME="$TMP_ENV_PROF" "$TMP_ENV_PROF/.local/bin/dotagents-profile" status --dir "$TMP_REPO" --json | jq -e '.applied_profiles == ["rust"]' >/dev/null
HOME="$TMP_ENV_PROF" "$TMP_ENV_PROF/.local/bin/dotagents-profile" clear --dir "$TMP_REPO" >/dev/null
[ ! -e "$TMP_REPO/.agents/skills.json" ]
[ ! -e "$TMP_REPO/.claude/skills/rust-best-practices" ]
[ ! -e "$TMP_REPO/.codex/skills/rust-best-practices" ]

TMP_EXTRA="$(mktemp -d)"
trap 'rm -rf "$TMP_HOME" "$TMP_SANDBOX" "$TMP_CODEX_PRESERVE" "${TMP_CODEX_WS:-}" "$TMP_RUST_PY" "$TMP_FRONTEND" "${TMP_GO:-}" "$TMP_ENV_PROF" "$TMP_REPO" "$TMP_EXTRA"' EXIT
mkdir -p "$TMP_EXTRA/skills/profiles/custom-ops/custom-ssh-ops"
printf -- "---\nname: custom-ssh-ops\ndescription: test\n---\n" > "$TMP_EXTRA/skills/profiles/custom-ops/custom-ssh-ops/SKILL.md"
printf '{"version":1,"profiles":{"custom-ops":{"description":"ops","sources":[{"type":"local","path":"profiles/custom-ops"}]}}}\n' > "$TMP_EXTRA/skills/profiles.json"
DOTAGENTS_EXTRA_PROFILES_MANIFEST="$TMP_EXTRA/skills/profiles.json" "$DOTAGENTS_DIR/install.sh" --list-profiles | grep -q "  - custom-ops:"
HOME="$TMP_ENV_PROF" CODEX_HOME="$TMP_ENV_PROF/.codex" DOTAGENTS_EXTRA_PROFILES_MANIFEST="$TMP_EXTRA/skills/profiles.json" "$DOTAGENTS_DIR/install.sh" --container --no-build --profile custom-ops --quiet
[ -L "$TMP_ENV_PROF/.claude/skills/custom-ssh-ops" ] && [ -e "$TMP_ENV_PROF/.claude/skills/custom-ssh-ops" ]
[ -L "$TMP_ENV_PROF/.codex/skills/custom-ssh-ops" ] && [ -e "$TMP_ENV_PROF/.codex/skills/custom-ssh-ops" ]

echo "==> All dotagents verification checks passed."
