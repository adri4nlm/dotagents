use serde::Serialize;
use serde_json::Value;
use std::fs::{self, OpenOptions};
use std::io::{self, ErrorKind, Read, Write};
#[cfg(unix)]
use std::os::unix::fs::PermissionsExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::time::{SystemTime, UNIX_EPOCH};
use tempfile::TempDir;

const MAX_FORMAT_BYTES: u64 = 1_048_576;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Mode {
    PreToolUse,
    PostToolUse,
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
enum Protocol {
    Antigravity,
    ClaudeCode,
}

#[derive(Serialize)]
struct AgyHookResponse<'a> {
    decision: &'a str,
    #[serde(skip_serializing_if = "Option::is_none")]
    reason: Option<&'a str>,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct ClaudeHookSpecific<'a> {
    hook_event_name: &'a str,
    permission_decision: &'a str,
    permission_decision_reason: &'a str,
}

#[derive(Serialize)]
#[serde(rename_all = "camelCase")]
struct ClaudeHookResponse<'a> {
    hook_specific_output: ClaudeHookSpecific<'a>,
}

fn parse_mode_from_args<I, S>(args: I) -> Mode
where
    I: IntoIterator<Item = S>,
    S: AsRef<str>,
{
    for arg in args {
        if arg.as_ref() == "--post" {
            return Mode::PostToolUse;
        }
    }
    Mode::PreToolUse
}

fn format_allow(protocol: Protocol) -> Option<String> {
    match protocol {
        Protocol::Antigravity => Some(r#"{"decision":"allow"}"#.to_string()),
        // Printing nothing on allow lets Claude Code keep its native permission rules intact.
        Protocol::ClaudeCode => None,
    }
}

fn format_post_output(protocol: Protocol) -> Option<&'static str> {
    match protocol {
        // Strict protojson PostToolUse contract for Antigravity: empty JSON object, never {"decision":"allow"}.
        Protocol::Antigravity => Some("{}"),
        Protocol::ClaudeCode => None,
    }
}

fn format_deny(protocol: Protocol, reason: &str) -> String {
    match protocol {
        Protocol::Antigravity => {
            let resp = AgyHookResponse {
                decision: "deny",
                reason: Some(reason),
            };
            serde_json::to_string(&resp).unwrap_or_else(|_| {
                r#"{"decision":"deny","reason":"validation failed"}"#.to_string()
            })
        }
        Protocol::ClaudeCode => {
            let resp = ClaudeHookResponse {
                hook_specific_output: ClaudeHookSpecific {
                    hook_event_name: "PreToolUse",
                    permission_decision: "deny",
                    permission_decision_reason: reason,
                },
            };
            serde_json::to_string(&resp).unwrap_or_else(|_| {
                r#"{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"validation failed"}}"#.to_string()
            })
        }
    }
}

fn allow(protocol: Protocol) -> ! {
    if let Some(out) = format_allow(protocol) {
        println!("{out}");
    }
    std::process::exit(0);
}

fn post_finish(protocol: Protocol) -> ! {
    if let Some(out) = format_post_output(protocol) {
        println!("{out}");
    }
    std::process::exit(0);
}

fn deny(protocol: Protocol, gate: &str, target_file: &str, reason: &str) -> ! {
    log_deny(protocol, gate, target_file);
    println!("{}", format_deny(protocol, reason));
    std::process::exit(0);
}

fn resolve_log_path() -> Option<PathBuf> {
    if let Some(home) = std::env::var_os("HOME") {
        let dir = PathBuf::from(home).join(".agents").join("logs");
        if fs::create_dir_all(&dir).is_ok() {
            return Some(dir.join("quality-gate.log"));
        }
    }
    let exe = std::env::current_exe().ok()?;
    let parent = exe.parent()?.parent()?;
    Some(parent.join("hooks.log"))
}

fn log_deny(protocol: Protocol, gate: &str, target_file: &str) {
    let Some(log_path) = resolve_log_path() else {
        return;
    };
    let ts = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let cli = match protocol {
        Protocol::Antigravity => "agy",
        Protocol::ClaudeCode => "claude",
    };
    if let Ok(mut file) = OpenOptions::new().create(true).append(true).open(log_path) {
        let _ = writeln!(file, "[{ts}] [{cli}] {gate} DENY: {target_file}");
    }
}

fn file_basename(path: &str) -> &str {
    Path::new(path)
        .file_name()
        .and_then(|n| n.to_str())
        .unwrap_or(path)
}

fn extension_lower(path: &str) -> Option<String> {
    Path::new(path)
        .extension()
        .and_then(|e| e.to_str())
        .map(|s| s.to_ascii_lowercase())
}

fn apply_agy_edits(content: &str, edits: &[Value]) -> String {
    let mut pairs: Vec<(&str, &str)> = edits
        .iter()
        .filter_map(|e| {
            let target = e.get("Target")?.as_str()?;
            if target.is_empty() {
                return None;
            }
            let replacement = e.get("Replacement").and_then(|r| r.as_str()).unwrap_or("");
            Some((target, replacement))
        })
        .collect();

    if pairs.is_empty() {
        return content.to_string();
    }

    // Match longest targets first in a single non-overlapping pass over the original content.
    pairs.sort_by_key(|a| std::cmp::Reverse(a.0.len()));

    let mut out = String::with_capacity(content.len());
    let mut i = 0;
    while i < content.len() {
        let rest = &content[i..];
        if let Some((target, replacement)) = pairs.iter().find(|(t, _)| rest.starts_with(t)) {
            out.push_str(replacement);
            i += target.len();
        } else if let Some(ch) = rest.chars().next() {
            out.push(ch);
            i += ch.len_utf8();
        } else {
            break;
        }
    }
    out
}

fn apply_claude_edit(content: &str, old_str: &str, new_str: &str, replace_all: bool) -> String {
    if old_str.is_empty() || !content.contains(old_str) {
        return content.to_string();
    }
    if replace_all {
        content.replace(old_str, new_str)
    } else {
        content.replacen(old_str, new_str, 1)
    }
}

fn reconstruct_agy(tool_name: &str, args: &Value, target_file: &str) -> Option<String> {
    match tool_name {
        "write_file" => {
            let new_content = args.get("Content").and_then(|v| v.as_str()).unwrap_or("");
            let append = args
                .get("Append")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            if append && Path::new(target_file).exists() {
                let existing = fs::read_to_string(target_file).ok()?;
                Some(format!("{existing}{new_content}"))
            } else {
                Some(new_content.to_string())
            }
        }
        "edit_file" => {
            let content = fs::read_to_string(target_file).ok()?;
            if let Some(edits) = args.get("Edits").and_then(|v| v.as_array()) {
                if !edits.is_empty() {
                    return Some(apply_agy_edits(&content, edits));
                }
            }
            let target = args.get("Target").and_then(|v| v.as_str()).unwrap_or("");
            let replacement = args
                .get("Replacement")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            if target.is_empty() {
                Some(content)
            } else {
                Some(content.replace(target, replacement))
            }
        }
        "write_to_file" => Some(
            args.get("CodeContent")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
        ),
        "replace_file_content" => {
            let content = fs::read_to_string(target_file).ok()?;
            let target = args
                .get("TargetContent")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let replacement = args
                .get("ReplacementContent")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            if !target.is_empty() && content.contains(target) {
                Some(content.replacen(target, replacement, 1))
            } else {
                Some(content)
            }
        }
        "multi_replace_file_content" => {
            let mut content = fs::read_to_string(target_file).ok()?;
            if let Some(chunks) = args.get("ReplacementChunks").and_then(|v| v.as_array()) {
                for chunk in chunks {
                    let target = chunk
                        .get("TargetContent")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    let replacement = chunk
                        .get("ReplacementContent")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    if !target.is_empty() && content.contains(target) {
                        content = content.replacen(target, replacement, 1);
                    }
                }
            }
            Some(content)
        }
        _ => None,
    }
}

fn reconstruct_claude(tool_name: &str, tool_input: &Value, target_file: &str) -> Option<String> {
    match tool_name {
        "Write" => Some(
            tool_input
                .get("content")
                .and_then(|v| v.as_str())
                .unwrap_or("")
                .to_string(),
        ),
        "Edit" => {
            let content = fs::read_to_string(target_file).ok()?;
            let old_str = tool_input
                .get("old_string")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let new_str = tool_input
                .get("new_string")
                .and_then(|v| v.as_str())
                .unwrap_or("");
            let replace_all = tool_input
                .get("replace_all")
                .and_then(|v| v.as_bool())
                .unwrap_or(false);
            Some(apply_claude_edit(&content, old_str, new_str, replace_all))
        }
        "MultiEdit" => {
            let mut content = fs::read_to_string(target_file).ok()?;
            if let Some(edits) = tool_input.get("edits").and_then(|v| v.as_array()) {
                for edit in edits {
                    let old_str = edit
                        .get("old_string")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    let new_str = edit
                        .get("new_string")
                        .and_then(|v| v.as_str())
                        .unwrap_or("");
                    let replace_all = edit
                        .get("replace_all")
                        .and_then(|v| v.as_bool())
                        .unwrap_or(false);
                    content = apply_claude_edit(&content, old_str, new_str, replace_all);
                }
            }
            Some(content)
        }
        _ => None,
    }
}

fn check_json(target_file: &str, content: &str, is_jsonl: bool) -> Result<(), String> {
    let base = file_basename(target_file);
    if is_jsonl {
        for (idx, line) in content.lines().enumerate() {
            if line.trim().is_empty() {
                continue;
            }
            serde_json::from_str::<Value>(line).map_err(|e| {
                format!(
                    "SYNTAX ERROR: I can't parse {base} (line {}). Fix the broken JSONL structure before retrying: {e}",
                    idx + 1
                )
            })?;
        }
        return Ok(());
    }

    serde_json::from_str::<Value>(content).map_err(|e| {
        format!("SYNTAX ERROR: I can't parse {base}. Fix the broken JSON structure before retrying: {e}")
    })?;
    Ok(())
}

fn check_toml(target_file: &str, content: &str) -> Result<(), String> {
    toml::from_str::<toml::Value>(content).map_err(|e| {
        let base = file_basename(target_file);
        format!("SYNTAX ERROR: I can't parse {base}. Fix the broken TOML structure before retrying: {e}")
    })?;
    Ok(())
}

fn check_yaml(target_file: &str, content: &str) -> Result<(), String> {
    yaml_rust2::YamlLoader::load_from_str(content).map_err(|e| {
        let base = file_basename(target_file);
        format!("SYNTAX ERROR: I can't parse {base}. Fix the broken YAML structure before retrying: {e}")
    })?;
    Ok(())
}

fn run_cmd(program: &str, args: &[&str], cwd: Option<&Path>) -> Option<(bool, String)> {
    let mut cmd = Command::new(program);
    cmd.args(args);
    if let Some(dir) = cwd {
        cmd.current_dir(dir);
    }
    match cmd.output() {
        Ok(out) => {
            let mut combined = String::from_utf8_lossy(&out.stdout).into_owned();
            let err = String::from_utf8_lossy(&out.stderr);
            if !err.is_empty() {
                if !combined.is_empty() && !combined.ends_with('\n') {
                    combined.push('\n');
                }
                combined.push_str(&err);
            }
            Some((out.status.success(), combined))
        }
        Err(e) if e.kind() == ErrorKind::NotFound => None,
        Err(_) => None,
    }
}

fn write_temp_file(file_name: &str, content: &str) -> Result<(TempDir, PathBuf), String> {
    let tmp_dir = TempDir::new().map_err(|e| e.to_string())?;
    let tmp_file = tmp_dir.path().join(file_name);
    fs::write(&tmp_file, content).map_err(|e| e.to_string())?;
    #[cfg(unix)]
    if content.starts_with("#!") {
        let _ = fs::set_permissions(&tmp_file, fs::Permissions::from_mode(0o755));
    }
    Ok((tmp_dir, tmp_file))
}

fn check_python(target_file: &str, content: &str) -> Result<(), String> {
    let base = file_basename(target_file);
    let (_tmp_dir, tmp_file) = write_temp_file("proposed.py", content)?;
    let tmp_str = tmp_file.to_string_lossy();

    // Use --isolated --ignore ALL so ruff reports only parse/syntax errors across versions.
    if let Some((ok, out)) = run_cmd(
        "ruff",
        &["check", "--isolated", "--ignore", "ALL", &tmp_str],
        None,
    ) {
        if ok {
            return Ok(());
        }
        if out.contains("invalid-syntax")
            || out.contains("SyntaxError")
            || out.contains("IndentationError")
            || out.contains("TabError")
        {
            return Err(format!(
                "SYNTAX ERROR: I can't parse {base}. Fix the broken Python structure before retrying: {out}"
            ));
        }
    }

    if let Some((false, out)) = run_cmd("python3", &["-m", "py_compile", &tmp_str], None) {
        if out.contains("SyntaxError")
            || out.contains("IndentationError")
            || out.contains("TabError")
        {
            return Err(format!(
                "SYNTAX ERROR: I can't parse {base}. Fix the broken Python structure before retrying: {out}"
            ));
        }
    }

    Ok(())
}

fn check_go(target_file: &str, content: &str) -> Result<(), String> {
    let base = file_basename(target_file);
    let (_tmp_dir, tmp_file) = write_temp_file("proposed.go", content)?;
    let tmp_str = tmp_file.to_string_lossy();

    if let Some((false, out)) = run_cmd("gofmt", &["-e", &tmp_str], None) {
        return Err(format!(
            "SYNTAX ERROR: gofmt can't parse {base}. Fix the broken Go syntax before retrying:\n{out}"
        ));
    }

    Ok(())
}

fn check_shell(target_file: &str, content: &str) -> Result<(), String> {
    let base = file_basename(target_file);
    let (_tmp_dir, tmp_file) = write_temp_file("proposed.sh", content)?;
    let tmp_str = tmp_file.to_string_lossy();

    if let Some((false, out)) = run_cmd("bash", &["-n", &tmp_str], None) {
        return Err(format!(
            "SYNTAX ERROR: I can't parse {base}. Fix the broken Shell syntax before retrying: {out}"
        ));
    }
    Ok(())
}

fn check_pre_content(ext: &str, target_file: &str, content: &str) -> Result<(), String> {
    match ext {
        "json" => check_json(target_file, content, false),
        "jsonl" => check_json(target_file, content, true),
        "toml" => check_toml(target_file, content),
        "yaml" | "yml" => check_yaml(target_file, content),
        "py" => check_python(target_file, content),
        "go" => check_go(target_file, content),
        "sh" | "bash" => check_shell(target_file, content),
        _ => Ok(()),
    }
}

fn parse_invocation(payload: &Value) -> (Protocol, Option<(&str, &Value, &str)>) {
    if let Some(tool_call) = payload.get("toolCall") {
        let tool_name = tool_call.get("name").and_then(|v| v.as_str());
        let args = tool_call.get("args");
        let target_file = args.and_then(|a| {
            a.get("Path")
                .or_else(|| a.get("TargetFile"))
                .and_then(|v| v.as_str())
        });
        if let (Some(n), Some(a), Some(t)) = (tool_name, args, target_file) {
            return (Protocol::Antigravity, Some((n, a, t)));
        }
        return (Protocol::Antigravity, None);
    }

    if let Some(tool_name) = payload.get("tool_name").and_then(|v| v.as_str()) {
        let tool_input = payload.get("tool_input");
        let target_file = tool_input.and_then(|i| i.get("file_path").and_then(|v| v.as_str()));
        if let (Some(i), Some(t)) = (tool_input, target_file) {
            return (Protocol::ClaudeCode, Some((tool_name, i, t)));
        }
        return (Protocol::ClaudeCode, None);
    }

    (Protocol::Antigravity, None)
}

fn is_edit_tool(tool_name: &str) -> bool {
    matches!(
        tool_name,
        "Edit" | "MultiEdit" | "edit_file" | "replace_file_content" | "multi_replace_file_content"
    )
}

fn has_non_empty_error(payload: &Value) -> bool {
    payload
        .get("error")
        .and_then(|v| v.as_str())
        .is_some_and(|s| !s.is_empty())
}

fn format_json_in_place(path: &Path, tool_name: &str) {
    let Ok(content) = fs::read_to_string(path) else {
        return;
    };
    if is_edit_tool(tool_name) && !content.trim_end_matches('\n').contains('\n') {
        return;
    }
    let Ok(val) = serde_json::from_str::<Value>(&content) else {
        return;
    };
    let Ok(mut formatted) = serde_json::to_string_pretty(&val) else {
        return;
    };
    formatted.push('\n');
    if formatted != content {
        let _ = fs::write(path, formatted);
    }
}

fn format_jsonl_in_place(path: &Path) {
    let Ok(content) = fs::read_to_string(path) else {
        return;
    };
    let mut out = String::with_capacity(content.len());
    for line in content.lines() {
        if line.trim().is_empty() {
            continue;
        }
        let Ok(val) = serde_json::from_str::<Value>(line) else {
            return;
        };
        let Ok(compact) = serde_json::to_string(&val) else {
            return;
        };
        out.push_str(&compact);
        out.push('\n');
    }
    if !out.is_empty() && out != content {
        let _ = fs::write(path, out);
    }
}

fn auto_format_file(ext: &str, tool_name: &str, target_file: &str) {
    let path = Path::new(target_file);
    let Ok(meta) = fs::metadata(path) else {
        return;
    };
    if !meta.is_file() || meta.len() > MAX_FORMAT_BYTES {
        return;
    }

    match ext {
        "md" => {
            let _ = run_cmd(
                "rumdl",
                &["fmt", "--no-cache", "--disable", "MD013", target_file],
                None,
            );
        }
        "py" => {
            let _ = run_cmd("ruff", &["format", "--quiet", target_file], None);
        }
        "go" => {
            let _ = run_cmd("gofmt", &["-w", target_file], None);
        }
        "json" => format_json_in_place(path, tool_name),
        "jsonl" => format_jsonl_in_place(path),
        _ => {}
    }
}

fn handle_pre(payload: &Value) -> (Protocol, Result<(), (String, String, String)>) {
    let (protocol, parsed) = parse_invocation(payload);
    let Some((tool_name, args, target_file)) = parsed else {
        return (protocol, Ok(()));
    };

    if target_file.is_empty() {
        return (protocol, Ok(()));
    }

    let Some(ext) = extension_lower(target_file) else {
        return (protocol, Ok(()));
    };

    if !matches!(
        ext.as_str(),
        "json" | "jsonl" | "toml" | "yaml" | "yml" | "py" | "go" | "sh" | "bash"
    ) {
        return (protocol, Ok(()));
    }

    let content = match protocol {
        Protocol::Antigravity => reconstruct_agy(tool_name, args, target_file),
        Protocol::ClaudeCode => reconstruct_claude(tool_name, args, target_file),
    };

    let Some(content) = content else {
        return (protocol, Ok(()));
    };

    match check_pre_content(ext.as_str(), target_file, &content) {
        Ok(()) => (protocol, Ok(())),
        Err(reason) => (protocol, Err((ext, target_file.to_string(), reason))),
    }
}

fn handle_post(payload: &Value) -> Protocol {
    let (protocol, parsed) = parse_invocation(payload);
    if protocol == Protocol::Antigravity && has_non_empty_error(payload) {
        return protocol;
    }

    let Some((tool_name, _args, target_file)) = parsed else {
        return protocol;
    };

    if target_file.is_empty() {
        return protocol;
    }

    let Some(ext) = extension_lower(target_file) else {
        return protocol;
    };

    auto_format_file(ext.as_str(), tool_name, target_file);
    protocol
}

fn main() {
    let mode = parse_mode_from_args(std::env::args().skip(1));

    let mut input = String::new();
    if io::stdin().read_to_string(&mut input).is_err() || input.trim().is_empty() {
        match mode {
            Mode::PreToolUse => allow(Protocol::Antigravity),
            Mode::PostToolUse => post_finish(Protocol::Antigravity),
        }
    }

    let Ok(payload) = serde_json::from_str::<Value>(&input) else {
        match mode {
            Mode::PreToolUse => allow(Protocol::Antigravity),
            Mode::PostToolUse => post_finish(Protocol::Antigravity),
        }
    };

    match mode {
        Mode::PreToolUse => match handle_pre(&payload) {
            (protocol, Ok(())) => allow(protocol),
            (protocol, Err((ext, target_file, reason))) => {
                deny(protocol, &ext, &target_file, &reason)
            }
        },
        Mode::PostToolUse => {
            let protocol = handle_post(&payload);
            post_finish(protocol);
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    #[test]
    fn mode_parsing() {
        assert_eq!(
            parse_mode_from_args::<[&str; 0], &str>([]),
            Mode::PreToolUse
        );
        assert_eq!(parse_mode_from_args(["--pre"]), Mode::PreToolUse);
        assert_eq!(parse_mode_from_args(["--post"]), Mode::PostToolUse);
    }

    #[test]
    fn json_pre_allows_unformatted_and_denies_syntax_error() {
        // Key order and compact/unformatted JSON are allowed in PreToolUse.
        assert!(check_pre_content("json", "/tmp/test.json", "{\"z\":1,\"a\":2}").is_ok());
        let err = check_pre_content("json", "/tmp/test.json", "{\"a\":").unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn jsonl_pre_allows_unformatted_and_denies_syntax_error() {
        assert!(
            check_pre_content("jsonl", "/tmp/a.jsonl", "{\"b\": 1, \"a\": 2}\n{\"c\":3}\n").is_ok()
        );
        // Multi-line pretty JSON inside a .jsonl file fails per-line syntax check.
        let err = check_pre_content("jsonl", "/tmp/a.jsonl", "{\n  \"a\": 1\n}\n").unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
        let err2 = check_pre_content("jsonl", "/tmp/a.jsonl", "{\"a\":\n").unwrap_err();
        assert!(err2.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn toml_valid_and_invalid() {
        assert!(check_pre_content("toml", "/tmp/a.toml", "name = \"agy\"\n").is_ok());
        let err = check_pre_content("toml", "/tmp/a.toml", "name = [unclosed\n").unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn yaml_multidoc_valid_and_invalid() {
        assert!(check_pre_content("yaml", "/tmp/a.yaml", "---\na: 1\n---\nb: 2\n").is_ok());
        let err = check_pre_content("yml", "/tmp/a.yml", "a: [1, 2\n").unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn shell_pre_valid_and_syntax_error() {
        assert!(check_pre_content("sh", "/tmp/a.sh", "#!/usr/bin/env bash\necho ok\n").is_ok());
        let err =
            check_pre_content("bash", "/tmp/a.bash", "if true; then\necho broken\n").unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn python_pre_allows_lint_format_type_issues_and_denies_syntax_error() {
        if Command::new("ruff").arg("--version").output().is_err()
            && Command::new("python3").arg("--version").output().is_err()
        {
            return;
        }
        // Unused imports, bad formatting, and type mismatch must all be allowed in PreToolUse.
        let mid_refactor = "import os\nimport sys\nx:int=\"not_an_int\"\ny=1+2\n";
        assert!(check_pre_content("py", "/tmp/refactor.py", mid_refactor).is_ok());

        let broken = "import sys\ndef bad(:\n";
        let err = check_pre_content("py", "/tmp/broken.py", broken).unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn go_pre_allows_unformatted_and_vet_issues_and_denies_syntax_error() {
        if Command::new("gofmt").arg("-h").output().is_err() {
            return;
        }
        // Unformatted Go with unused variables / undefined symbols must pass PreToolUse.
        let mid_refactor = "package main\nimport \"fmt\"\nfunc main(){x:=1;fmt.Println(missing)}\n";
        assert!(check_pre_content("go", "/tmp/refactor.go", mid_refactor).is_ok());

        let broken = "package main\nfunc main({\n";
        let err = check_pre_content("go", "/tmp/broken.go", broken).unwrap_err();
        assert!(err.starts_with("SYNTAX ERROR:"));
    }

    #[test]
    fn markdown_and_other_extensions_allowed_in_pre() {
        let messy_md = "# Title\n\n\nSee http://example.com\n";
        let payload = json!({
            "toolCall": {
                "name": "write_file",
                "args": {"Path": "/tmp/dirty.md", "Content": messy_md}
            }
        });
        let (proto, res) = handle_pre(&payload);
        assert_eq!(proto, Protocol::Antigravity);
        assert!(res.is_ok());

        assert!(check_pre_content("md", "/tmp/dirty.md", messy_md).is_ok());
        assert!(check_pre_content("rs", "/tmp/main.rs", "fn broken(").is_ok());
    }

    #[test]
    fn apply_agy_edits_simultaneous() {
        let edits = vec![
            json!({"Target": "foo", "Replacement": "bar"}),
            json!({"Target": "bar", "Replacement": "baz"}),
        ];
        assert_eq!(apply_agy_edits("foo + bar", &edits), "bar + baz");
    }

    #[test]
    fn claude_edit_single_and_all() {
        assert_eq!(
            apply_claude_edit("a = 1\na = 1\n", "a = 1", "a = 2", false),
            "a = 2\na = 1\n"
        );
        assert_eq!(
            apply_claude_edit("a = 1\na = 1\n", "a = 1", "a = 2", true),
            "a = 2\na = 2\n"
        );
    }

    #[test]
    fn claude_write_and_multiedit_payloads() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("demo.py");
        fs::write(&path, "x = 1\ny = 2\n").unwrap();

        let write_payload = json!({
            "tool_name": "Write",
            "tool_input": {"file_path": path.to_string_lossy(), "content": "z = 3\n"}
        });
        let (proto, parsed) = parse_invocation(&write_payload);
        assert_eq!(proto, Protocol::ClaudeCode);
        let (tool, input, target) = parsed.unwrap();
        assert_eq!(reconstruct_claude(tool, input, target).unwrap(), "z = 3\n");

        let multiedit_payload = json!({
            "tool_name": "MultiEdit",
            "tool_input": {
                "file_path": path.to_string_lossy(),
                "edits": [
                    {"old_string": "x = 1", "new_string": "x = 10"},
                    {"old_string": "y = 2", "new_string": "y = 20"}
                ]
            }
        });
        let (proto2, parsed2) = parse_invocation(&multiedit_payload);
        assert_eq!(proto2, Protocol::ClaudeCode);
        let (tool2, input2, target2) = parsed2.unwrap();
        assert_eq!(
            reconstruct_claude(tool2, input2, target2).unwrap(),
            "x = 10\ny = 20\n"
        );
    }

    #[test]
    fn protocol_responses() {
        assert_eq!(
            format_allow(Protocol::Antigravity).as_deref(),
            Some(r#"{"decision":"allow"}"#)
        );
        assert_eq!(format_allow(Protocol::ClaudeCode), None);

        assert_eq!(format_post_output(Protocol::Antigravity), Some("{}"));
        assert_eq!(format_post_output(Protocol::ClaudeCode), None);

        let agy_deny: Value =
            serde_json::from_str(&format_deny(Protocol::Antigravity, "bad")).unwrap();
        assert_eq!(agy_deny["decision"], "deny");
        assert_eq!(agy_deny["reason"], "bad");

        let cc_deny: Value =
            serde_json::from_str(&format_deny(Protocol::ClaudeCode, "bad")).unwrap();
        assert_eq!(cc_deny["hookSpecificOutput"]["hookEventName"], "PreToolUse");
        assert_eq!(cc_deny["hookSpecificOutput"]["permissionDecision"], "deny");
        assert_eq!(
            cc_deny["hookSpecificOutput"]["permissionDecisionReason"],
            "bad"
        );
    }

    #[test]
    fn post_formats_json_and_skips_minified_on_edit() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("fixture.json");
        let minified = "{\"z\":1,\"a\":2}\n";
        fs::write(&path, minified).unwrap();

        // Edit tools preserve single-line minified JSON.
        for tool in [
            "Edit",
            "MultiEdit",
            "edit_file",
            "replace_file_content",
            "multi_replace_file_content",
        ] {
            let payload = if matches!(tool, "Edit" | "MultiEdit") {
                json!({
                    "tool_name": tool,
                    "tool_input": {"file_path": path.to_string_lossy()}
                })
            } else {
                json!({
                    "toolCall": {
                        "name": tool,
                        "args": {"TargetFile": path.to_string_lossy()}
                    }
                })
            };
            handle_post(&payload);
            assert_eq!(fs::read_to_string(&path).unwrap(), minified);
        }

        // Write tools expand single-line JSON to pretty JSON.
        let write_payload = json!({
            "tool_name": "Write",
            "tool_input": {"file_path": path.to_string_lossy()}
        });
        assert_eq!(handle_post(&write_payload), Protocol::ClaudeCode);
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "{\n  \"z\": 1,\n  \"a\": 2\n}\n"
        );

        // Multi-line unformatted JSON is still formatted on Edit.
        fs::write(&path, "{\n\"z\":1,\n\"a\":2\n}\n").unwrap();
        let edit_payload = json!({
            "toolCall": {
                "name": "edit_file",
                "args": {"Path": path.to_string_lossy()}
            }
        });
        assert_eq!(handle_post(&edit_payload), Protocol::Antigravity);
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "{\n  \"z\": 1,\n  \"a\": 2\n}\n"
        );
    }

    #[test]
    fn post_formats_jsonl_and_skips_invalid() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("records.jsonl");
        fs::write(&path, "{\"b\": 1, \"a\": 2}\n\n{ \"c\" : 3 }\n").unwrap();

        let payload = json!({
            "tool_name": "Write",
            "tool_input": {"file_path": path.to_string_lossy()}
        });
        assert_eq!(handle_post(&payload), Protocol::ClaudeCode);
        assert_eq!(
            fs::read_to_string(&path).unwrap(),
            "{\"b\":1,\"a\":2}\n{\"c\":3}\n"
        );

        // Fail open when any line is invalid JSON.
        let broken = "{\"a\": 1}\n{broken\n";
        fs::write(&path, broken).unwrap();
        handle_post(&payload);
        assert_eq!(fs::read_to_string(&path).unwrap(), broken);
    }

    #[test]
    fn post_skips_formatting_on_agy_error() {
        let tmp = TempDir::new().unwrap();
        let path = tmp.path().join("data.json");
        let compact = "{\"a\":1}\n";
        fs::write(&path, compact).unwrap();

        let err_payload = json!({
            "toolCall": {
                "name": "write_file",
                "args": {"Path": path.to_string_lossy()}
            },
            "error": "permission denied"
        });
        assert_eq!(handle_post(&err_payload), Protocol::Antigravity);
        assert_eq!(fs::read_to_string(&path).unwrap(), compact);

        // Empty error string does not skip formatting.
        let empty_err_payload = json!({
            "toolCall": {
                "name": "write_file",
                "args": {"Path": path.to_string_lossy()}
            },
            "error": ""
        });
        assert_eq!(handle_post(&empty_err_payload), Protocol::Antigravity);
        assert_eq!(fs::read_to_string(&path).unwrap(), "{\n  \"a\": 1\n}\n");
    }

    #[test]
    fn post_formats_markdown_python_and_go() {
        let tmp = TempDir::new().unwrap();

        if Command::new("rumdl").arg("--version").output().is_ok() {
            let md = tmp.path().join("doc.md");
            fs::write(&md, "# Title\n\n\nBody\n").unwrap();
            let payload = json!({
                "toolCall": {
                    "name": "write_file",
                    "args": {"Path": md.to_string_lossy()}
                }
            });
            assert_eq!(handle_post(&payload), Protocol::Antigravity);
            assert_eq!(fs::read_to_string(&md).unwrap(), "# Title\n\nBody\n");
        }

        if Command::new("ruff").arg("--version").output().is_ok() {
            let py = tmp.path().join("app.py");
            fs::write(&py, "x=1+2\n").unwrap();
            let payload = json!({
                "tool_name": "Write",
                "tool_input": {"file_path": py.to_string_lossy()}
            });
            assert_eq!(handle_post(&payload), Protocol::ClaudeCode);
            assert_eq!(fs::read_to_string(&py).unwrap(), "x = 1 + 2\n");
        }

        if Command::new("gofmt").arg("-h").output().is_ok() {
            let go = tmp.path().join("main.go");
            fs::write(&go, "package main\nfunc main(){x:=1}\n").unwrap();
            let payload = json!({
                "toolCall": {
                    "name": "write_to_file",
                    "args": {"TargetFile": go.to_string_lossy()}
                }
            });
            assert_eq!(handle_post(&payload), Protocol::Antigravity);
            assert_eq!(
                fs::read_to_string(&go).unwrap(),
                "package main\n\nfunc main() { x := 1 }\n"
            );
        }
    }

    #[test]
    fn post_skips_oversized_and_missing_files() {
        let tmp = TempDir::new().unwrap();
        let big = tmp.path().join("big.json");
        let mut content = String::from("{\"a\":");
        content.push_str(&"1".repeat(1_048_580));
        content.push('}');
        // Confirm > 1_048_576 bytes and valid single-line JSON.
        assert!(content.len() as u64 > MAX_FORMAT_BYTES);
        fs::write(&big, &content).unwrap();

        let payload = json!({
            "tool_name": "Write",
            "tool_input": {"file_path": big.to_string_lossy()}
        });
        assert_eq!(handle_post(&payload), Protocol::ClaudeCode);
        assert_eq!(fs::read_to_string(&big).unwrap().len(), content.len());

        let missing_payload = json!({
            "tool_name": "Write",
            "tool_input": {"file_path": tmp.path().join("nope.json").to_string_lossy()}
        });
        assert_eq!(handle_post(&missing_payload), Protocol::ClaudeCode);
    }
}
