"""Build a command and stdin payload. Only explicit live runs may use Codex."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from .config import Unavailable, require

PYTHON = [sys.executable, "-I", "-B", "-S"]
CLEAN = {"PATH": os.defpath, "LC_ALL": "C"}
MACOS_CODEX = (
    "/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex"
)
OVERRIDES = {
    "OPENAI_BASE_URL",
    "OPENAI_API_BASE",
    "OPENAI_API_TYPE",
    "OPENAI_ORG_ID",
    "OPENAI_PROJECT_ID",
    "AZURE_OPENAI_ENDPOINT",
    "CODEX_BASE_URL",
    "CODEX_API_BASE",
    "CODEX_MODEL_PROVIDER",
    "CODEX_PROVIDER",
    "CODEX_AUTH_MODE",
    "CODEX_ACCESS_TOKEN",
    "OPENAI_ACCESS_TOKEN",
    "OPENAI_AUTH_TOKEN",
    "CODEX_PROFILE",
    "CODEX_CONFIG",
    "CODEX_AUTH_TOKEN",
    "CHATGPT_BASE_URL",
    "OPENAI_API_KEY",
    "CODEX_API_KEY",
    "AZURE_OPENAI_API_KEY",
}


def codex_env():
    return {key: os.environ[key] for key in ("HOME", "PATH", "CODEX_HOME") if key in os.environ}


def find_codex():
    path = shutil.which("codex")
    if not path and sys.platform == "darwin":
        path = shutil.which(MACOS_CODEX)
    # Keep the same binary when the working directory changes for execution.
    return os.path.abspath(path) if path else None


def codex_command(profile, executable="codex"):
    command = [
        executable,
        "--ask-for-approval",
        "never",
        "--no-daemon",
        "exec",
        "--json",
        "--ephemeral",
        "--ignore-user-config",
        "--ignore-rules",
        "--no-subagents",
        "--disable",
        "multi_agent_v2",
        "--skip-git-repo-check",
        "--sandbox",
        "workspace-write",
    ]
    settings = {
        "model_provider": "openai",
        "forced_login_method": "chatgpt",
        "sandbox_workspace_write.exclude_slash_tmp": True,
        "sandbox_workspace_write.exclude_tmpdir_env_var": True,
        "sandbox_workspace_write.network_access": False,
        "web_search": "disabled",
    }
    if "model" in profile:
        command += ["--model", profile["model"]]
    if "reasoning_effort" in profile:
        settings["model_reasoning_effort"] = profile["reasoning_effort"]
    for key, value in settings.items():
        command.extend(["-c", f"{key}={json.dumps(value)}"])
    return command + ["-"]


def preflight(profile):
    """Never return raw status text, which can contain account or key details."""
    executable = find_codex()
    result = {
        "codex_path": executable,
        "version": None,
        "flags_supported": False,
        "chatgpt_verified": False,
        "environment_clear": not any(os.environ.get(k) for k in OVERRIDES),
    }
    if not executable:
        return result

    def probe(args):
        proc = subprocess.run(
            args, capture_output=True, stdin=subprocess.DEVNULL, env=codex_env(), timeout=10
        )
        return proc.returncode, proc.stdout, proc.stderr

    try:
        code, out, _ = probe([executable, "--version"])
        if not code and out.startswith(b"codex-cli "):
            result["version"] = out.decode().strip()
        code, help_text, _ = probe(codex_command(profile, executable)[:-1] + ["--help"])
        result["flags_supported"] = not code and b"Usage: codex exec" in help_text
        code, out, err = probe([executable, "login", "status"])
        lines = [
            line.strip()
            for line in (out + b"\n" + err).splitlines()
            if line.strip() and not line.startswith(b"WARNING:")
        ]
        result["chatgpt_verified"] = not code and lines == [b"Logged in using ChatGPT"]
    except (OSError, subprocess.TimeoutExpired, UnicodeError):
        pass
    return result


def authorize(profile, live, overages_off, checks):
    if profile["provider"] == "fake":
        require(not live and not overages_off, "live options require a Codex profile")
        return
    require(live, "Codex requires --live")
    require(overages_off, "confirm paid overages are disabled with --overages-off")
    require(checks["environment_clear"], "remove conflicting auth/provider environment overrides")
    require(checks["codex_path"], "Codex CLI not found. Check your PATH or ChatGPT installation.")
    require(checks["version"] and checks["flags_supported"], "incompatible Codex CLI")
    require(checks["chatgpt_verified"], "ChatGPT subscription login could not be verified")
    if not checks["sandbox"]:
        raise Unavailable("restricted verification unavailable, refusing live execution")


def invocation(task, profile, solution, executable=None, instructions=""):
    if profile["provider"] == "fake":
        request = {
            "target": task["allowed_paths"][0],
            "scenario": profile["scenario"],
            "source": solution.decode() if solution is not None else "",
        }
        return (
            PYTHON + [str(Path(__file__).with_name("fake.py"))],
            json.dumps(request).encode(),
            CLEAN,
        )
    prompt = (
        task["prompt"]
        + "\nOnly change "
        + ", ".join(task["allowed_paths"])
        + ". Leave no extra files, including __pycache__. Use python3 -B for checks."
    )
    # A missing CLI can still be previewed. authorize() blocks its execution.
    if instructions:
        prompt += "\n\n" + instructions
    return codex_command(profile, executable or "codex"), prompt.encode(), codex_env()
