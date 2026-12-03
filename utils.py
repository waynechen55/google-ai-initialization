import logging
import time
import sys
import os
import json
import re
import shutil
import subprocess
import threading
import ssl
import urllib.request
import urllib.error
from urllib.parse import urlparse
from functools import wraps

_jit_lock = threading.Lock()
_attempted_jit_runners = set()
_attempted_jit_modules = set()

# Common module to pip package name mapping for Python modules with mismatched distribution names
MODULE_TO_PIP_MAP = {
    "yaml": "pyyaml",
    "dotenv": "python-dotenv",
    "bs4": "beautifulsoup4",
    "PIL": "pillow",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
}

def ensure_path_has_python_bins():
    """Ensures user and venv python bin directories are in os.environ['PATH']."""
    paths_to_add = []
    py_bin = os.path.dirname(sys.executable)
    if py_bin and os.path.exists(py_bin):
        paths_to_add.append(py_bin)
    user_bin = os.path.expanduser("~/.local/bin")
    if os.path.exists(user_bin):
        paths_to_add.append(user_bin)
    
    current_path = os.environ.get("PATH", "")
    existing_paths = current_path.split(os.pathsep)
    new_additions = [p for p in paths_to_add if p not in existing_paths]
    if new_additions:
        os.environ["PATH"] = os.pathsep.join(new_additions + [current_path])

def ensure_runner_available(command: str, log=None) -> bool:
    """
    Generalized, thread-safe runner resolver.
    If an execution runner (e.g., 'uvx', 'uv') is missing from PATH,
    safely checks if it exists in local bin paths or installs it via pip in user space.
    Guaranteed non-interactive, bounded timeout, and strictly single-attempt per runner.
    """
    if not command:
        return False
        
    ensure_path_has_python_bins()
    if shutil.which(command):
        return True
        
    with _jit_lock:
        if shutil.which(command):
            return True
            
        if command in _attempted_jit_runners:
            return False
            
        _attempted_jit_runners.add(command)
        
        runner_package_map = {
            "uvx": "uv",
            "uv": "uv"
        }
        
        package = runner_package_map.get(command)
        if not package:
            if log:
                log.warning(f"Runner '{command}' is not in PATH and cannot be automatically installed via JIT.")
            return False
            
        if log:
            log.info(f"⚡ [JIT RUNNER RESOLUTION] Missing runner '{command}' detected. Auto-installing '{package}' via pip...")
            
        cmd = [sys.executable, "-m", "pip", "install", package]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            if res.returncode != 0 and "break-system-packages" not in " ".join(cmd):
                subprocess.run(cmd + ["--break-system-packages"], capture_output=True, text=True, timeout=60, check=False)
        except Exception as e:
            if log:
                log.warning(f"JIT installation of runner '{command}' failed: {e}")
            return False
            
        ensure_path_has_python_bins()
        resolved = bool(shutil.which(command))
        if resolved and log:
            log.info(f"✅ [JIT SUCCESS] Runner '{command}' is now available at: {shutil.which(command)}")
        return resolved

def auto_heal_missing_python_module(module_name: str, log=None) -> bool:
    """
    Generalized, thread-safe missing Python module auto-installer.
    If a Python script fails with ModuleNotFoundError, safely installs the missing module
    via pip into the active environment without breaking system packages.
    """
    if not module_name:
        return False
        
    clean_mod = module_name.strip().strip("'\"").split(".")[0]
    pip_package = MODULE_TO_PIP_MAP.get(clean_mod, clean_mod)
    
    with _jit_lock:
        if pip_package in _attempted_jit_modules:
            return False
        _attempted_jit_modules.add(pip_package)
        
        if log:
            log.info(f"⚡ [JIT MODULE RECOVERY] Missing Python module '{clean_mod}' detected. Auto-installing '{pip_package}'...")
            
        cmd = [sys.executable, "-m", "pip", "install", pip_package]
        try:
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            if res.returncode != 0 and "break-system-packages" not in " ".join(cmd):
                subprocess.run(cmd + ["--break-system-packages"], capture_output=True, text=True, timeout=60, check=False)
        except Exception as e:
            if log:
                log.warning(f"JIT module installation for '{pip_package}' failed: {e}")
            return False
            
        try:
            import importlib
            importlib.invalidate_caches()
        except Exception:
            pass
            
        if log:
            log.info(f"✅ [JIT MODULE SUCCESS] Successfully installed '{pip_package}' for module '{clean_mod}'.")
        return True

def ensure_genai_sdk_available(log=None) -> tuple:
    """
    Guarantees that google.genai and its submodules are discoverable and importable,
    dynamically refreshing sys.path, site packages, importlib caches, and PEP 420 namespace packages.
    Returns (True, None) on success or (False, error_message) on failure.
    """
    import site
    import importlib
    try:
        user_site = site.getusersitepackages()
        if user_site and os.path.exists(user_site) and user_site not in sys.path:
            sys.path.insert(0, user_site)
        for sp in site.getsitepackages():
            if sp and os.path.exists(sp) and sp not in sys.path:
                sys.path.append(sp)
    except Exception:
        pass

    try:
        importlib.invalidate_caches()
    except Exception:
        pass

    if "google" in sys.modules:
        try:
            google_mod = sys.modules["google"]
            if hasattr(google_mod, "__path__"):
                for p in sys.path:
                    cand = os.path.join(p, "google")
                    if os.path.isdir(cand) and cand not in google_mod.__path__:
                        google_mod.__path__.append(cand)
        except Exception:
            pass

    try:
        from google import genai
        from google.genai import types
        from google.genai.types import HttpOptions
        return True, None
    except ImportError as first_err:
        if auto_heal_missing_python_module("google-genai", log=log):
            try:
                importlib.invalidate_caches()
                if "google" in sys.modules:
                    google_mod = sys.modules["google"]
                    if hasattr(google_mod, "__path__"):
                        for p in sys.path:
                            cand = os.path.join(p, "google")
                            if os.path.isdir(cand) and cand not in google_mod.__path__:
                                google_mod.__path__.append(cand)
                from google import genai
                from google.genai import types
                from google.genai.types import HttpOptions
                return True, None
            except ImportError as second_err:
                return False, str(second_err)
        return False, str(first_err)

def resolve_gcloud_bin() -> str:
    """
    Dynamically resolves the active Google Cloud SDK (gcloud) executable path.
    Searches across environment variables, system PATH, standard installation directories,
    and Homebrew locations.
    """
    env_bin = os.getenv("GCLOUD_BIN_PATH")
    if env_bin and os.path.exists(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin

    which_bin = shutil.which("gcloud")
    if which_bin:
        return which_bin

    candidates = [
        "/root/google-cloud-sdk/bin/gcloud",
        os.path.expanduser("~/google-cloud-sdk/bin/gcloud"),
        "/usr/local/bin/gcloud",
        "/opt/google-cloud-sdk/bin/gcloud",
        "/home/linuxbrew/.linuxbrew/bin/gcloud",
        "/usr/bin/gcloud",
        "/snap/bin/gcloud"
    ]
    for c in candidates:
        if os.path.exists(c) and os.access(c, os.X_OK):
            return c

    return "gcloud"

def get_process_timeout() -> int:
    """Gets the active process timeout limit, defaulting to 180 seconds."""
    try:
        return int(os.environ.get("PROCESS_TIMEOUT_OVERRIDE", 180))
    except ValueError:
        return 180

def get_workspace_root() -> str:
    """
    Intelligently determines the root workspace directory based on overrides and CWD fallbacks:
    1. If os.environ["WORKSPACE_ROOT_OVERRIDE"] or "WORKSPACE_ROOT" is set AND physically exists, use it.
    2. Prioritize script directory if it contains workspace marker files (.mcp.json, utils.py, README.md).
    3. Try current working directory (CWD).
    4. Fall back to user home.
    """
    for env_var in ["WORKSPACE_ROOT_OVERRIDE", "WORKSPACE_ROOT", "GEMINI_PROJECT_ROOT"]:
        val = os.environ.get(env_var)
        if val and os.path.exists(val) and os.path.isdir(val):
            return os.path.abspath(val)
        
    try:
        script_dir = os.path.dirname(os.path.abspath(__file__))
        if os.path.exists(os.path.join(script_dir, "utils.py")) or os.path.exists(os.path.join(script_dir, ".mcp.json")) or os.path.exists(os.path.join(script_dir, "README.md")):
            return os.path.abspath(script_dir)
            
        parent_dir = os.path.dirname(script_dir)
        if os.path.exists(parent_dir):
            return os.path.abspath(parent_dir)
    except Exception:
        pass

    cwd = os.getcwd()
    if os.path.exists(cwd):
        return os.path.abspath(cwd)
        
    home = os.path.expanduser("~")
    if os.path.exists(home):
        return os.path.abspath(home)
        
    return "/root" if os.path.exists("/root") else "/tmp"

WORKSPACE_ROOT = get_workspace_root()
os.environ["WORKSPACE_ROOT"] = WORKSPACE_ROOT
os.environ["GEMINI_PROJECT_ROOT"] = WORKSPACE_ROOT

def detect_python_venv_bin() -> str:
    """
    Intelligently detects the active python virtual environment bin directory
    without any hardcoded user or machine paths.
    """
    # Tier 1: Check if currently running inside a virtualenv (active interpreter's folder)
    active_bin = os.path.dirname(sys.executable)
    if os.path.exists(os.path.join(active_bin, "python3")) or os.path.exists(os.path.join(active_bin, "python")):
        return os.path.abspath(active_bin)
        
    # Tier 2: Check standard neighbor paths relative to WORKSPACE_ROOT
    parent_dir = os.path.dirname(WORKSPACE_ROOT)
    candidate_paths = [
        os.path.join(parent_dir, "python_venv", "bin"),
        os.path.join(WORKSPACE_ROOT, "python_venv", "bin"),
        os.path.join(WORKSPACE_ROOT, ".venv", "bin"),
        os.path.join(WORKSPACE_ROOT, "venv", "bin")
    ]
    for path in candidate_paths:
        if os.path.exists(os.path.join(path, "python3")) or os.path.exists(os.path.join(path, "python")):
            return os.path.abspath(path)
            
    # Tier 3: Fallback to the interpreter's bin folder
    return os.path.abspath(active_bin)

def get_env_file_path() -> str:
    """
    Intelligently determines the absolute path to the .env file:
    1. If os.environ["ENV_FILE_PATH_OVERRIDE"] is set, use it.
    2. Otherwise, look for '.env' inside the computed WORKSPACE_ROOT.
    """
    override = os.environ.get("ENV_FILE_PATH_OVERRIDE")
    if override:
        return os.path.abspath(override)
    return os.path.join(WORKSPACE_ROOT, ".env")

ENV_FILE_PATH = get_env_file_path()
ENV_FILE_EXISTS = os.path.exists(ENV_FILE_PATH)

def load_env_file():
    """Manually parses and loads the .env file from the active path into os.environ."""
    if ENV_FILE_EXISTS:
        with open(ENV_FILE_PATH, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith("#"):
                    if "=" in line:
                        k, v = line.split("=", 1)
                        k = k.strip()
                        v = v.strip().strip("'\"")
                        # Only set if not already set by active shell to respect shell overrides
                        if k not in os.environ:
                            os.environ[k] = v

# Auto-load the environment variables when the package is imported
load_env_file()

def update_env_file(key: str, value: str):
    """Safely updates or appends an environment variable inside the active .env file."""
    if is_dry_run():
        os.environ[key] = value
        logging.getLogger("google_ai_initialization").info(f"🔍 [DRY-RUN] Would update environment: {key}=\"{value}\" (skipped file write)")
        return
    env_path = get_env_file_path()
    lines = []
    if os.path.exists(env_path):
        with open(env_path, "r", encoding="utf-8") as f:
            lines = f.readlines()

    new_lines = []
    key_found = False
    for line in lines:
        stripped = line.strip()
        if stripped and not stripped.startswith("#") and "=" in stripped:
            k, _ = stripped.split("=", 1)
            k = k.strip()
            if k == key:
                new_lines.append(f"{key}=\"{value}\"\n")
                key_found = True
                continue
        new_lines.append(line)

    if not key_found:
        new_lines.append(f"{key}=\"{value}\"\n")

    try:
        parent = os.path.dirname(env_path)
        if parent:
            os.makedirs(parent, exist_ok=True)

        with open(env_path, "w", encoding="utf-8") as f:
            f.writelines(new_lines)

        os.environ[key] = value
        global ENV_FILE_EXISTS
        ENV_FILE_EXISTS = True
    except Exception as e:
        if is_enospc_error(e):
            halt_on_enospc(f"Writing environment file: {env_path}", str(e), log=logging.getLogger("google_ai_initialization"))
        logging.getLogger("google_ai_initialization").error(f"Failed to update env key '{key}' inside {env_path}: {e}")

def setup_logger(name: str = "google_ai_initialization") -> logging.Logger:
    """
    Configures a logger that outputs to both the console (real-time) and a log file.
    Intelligently parses global --log-level and --log-file arguments dynamically from sys.argv on boot.
    """
    logger = logging.getLogger(name)

    # 1. Parse global arguments dynamically
    log_level_str = "info"
    log_file_path = "google_ai_initialization.log"

    for i, arg in enumerate(sys.argv):
        if arg == "--log-level" and i + 1 < len(sys.argv):
            log_level_str = sys.argv[i + 1].lower()
        elif arg == "--log-file" and i + 1 < len(sys.argv):
            log_file_path = sys.argv[i + 1]

    level_map = {
        "trace": logging.DEBUG,
        "debug": logging.DEBUG,
        "info": logging.INFO,
        "warning": logging.WARNING,
        "error": logging.ERROR
    }
    level = level_map.get(log_level_str, logging.INFO)
    logger.setLevel(level)

    # Avoid duplicate handlers if the logger is already configured
    if not logger.handlers:
        formatter = logging.Formatter('[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s', datefmt='%Y-%m-%d %H:%M:%S')

        # Console handler (stdout)
        console_handler = logging.StreamHandler(sys.stdout)
        console_handler.setFormatter(formatter)
        console_handler.setLevel(level)
        logger.addHandler(console_handler)

        # File handler
        try:
            parent_dir = os.path.dirname(log_file_path)
            if parent_dir:
                os.makedirs(parent_dir, exist_ok=True)
            file_handler = logging.FileHandler(log_file_path, encoding="utf-8")
            file_handler.setFormatter(formatter)
            file_handler.setLevel(level)
            logger.addHandler(file_handler)
        except Exception as e:
            # Fallback to stream logging if file write permissions are missing
            print(f"Failed to initialize file logger at '{log_file_path}': {e}", file=sys.stderr)

    return logger

def with_retry(max_attempts: int = 3, backoff_seconds: float = 5.0):
    """
    Decorator for retrying a function upon raising an Exception.
    Provides beautiful console notifications if transient network or system glitches occur.
    """
    def decorator(func):
        @wraps(func)
        def wrapper(*args, **kwargs):
            logger = logging.getLogger("google_ai_initialization")
            attempts = 0
            while attempts < max_attempts:
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    attempts += 1
                    func_name = getattr(func, "__name__", str(func))
                    logger.warning("------------------------------------------------------")
                    logger.warning(f"⚠️  [GLITCH DETECTED] Attempt {attempts}/{max_attempts} for '{func_name}' failed!")
                    logger.warning(f"- Reason: {e}")
                    
                    if attempts < max_attempts:
                        logger.warning(f"- Status: Potential transient or network issue. Retrying in {backoff_seconds} seconds...")
                        logger.warning("------------------------------------------------------")
                        time.sleep(backoff_seconds)
                    else:
                        logger.error(f"❌  [FATAL] All {max_attempts} attempts failed for '{func_name}'.")
                        logger.error("======================================================")
                        raise e
        return wrapper
    return decorator

def extract_script_dependencies(script_path: str) -> list:
    """Inspects a Python script to discover any external pip dependencies imported.
    Filters standard library modules and returns a sorted list of required external packages.
    """
    if not script_path or not os.path.exists(script_path):
        return []
    deps = set()
    stdlib = getattr(sys, "stdlib_module_names", set())
    builtins_filter = {
        "os", "sys", "json", "time", "re", "select", "typing", "subprocess",
        "shutil", "urllib", "ssl", "math", "datetime", "logging", "base64",
        "pathlib", "xml", "collections", "itertools", "functools", "traceback",
        "io", "copy", "tempfile", "argparse", "unittest", "threading", "signal",
        "socket", "hashlib", "hmac", "random", "string", "csv", "inspect", "asyncio"
    }
    try:
        with open(script_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                l = line.strip()
                if l.startswith("import ") or l.startswith("from "):
                    parts = l.replace("from ", "").replace("import ", "").split()
                    if parts:
                        mod = parts[0].split(".")[0].strip()
                        if mod and mod not in stdlib and mod not in builtins_filter:
                            deps.add(mod)
    except Exception:
        pass
    return sorted(list(deps))

def sanitize_stdio_script_content(content: str) -> str:
    """
    Generalized sanitizer for Python stdio MCP bridge scripts.
    Prevents the classic Python stdio buffering trap where 'for line in sys.stdin:'
    blocks waiting for 8KB of input before yielding JSON-RPC messages.
    Transforms buffered iterators into immediate line-by-line 'sys.stdin.readline()' loops.
    Also enforces explicit socket timeouts on unbounded urllib.request.urlopen calls.
    """
    if not content or not isinstance(content, str):
        return content

    # 1. Transform 'for line in sys.stdin:' -> 'while True:\n    line = sys.stdin.readline()\n    if not line:\n        break'
    pattern_stdin = re.compile(r'([ \t]*)for\s+([a-zA-Z0-9_]+)\s+in\s+sys\.stdin(?:\.readlines\(\))?\s*:', re.MULTILINE)
    def replace_stdin(match):
        indent = match.group(1)
        var_name = match.group(2)
        sub_indent = indent + "    "
        return f"{indent}while True:\n{sub_indent}{var_name} = sys.stdin.readline()\n{sub_indent}if not {var_name}:\n{sub_indent}    break"

    content = pattern_stdin.sub(replace_stdin, content)

    # 2. Guard against unbounded urllib.request.urlopen without timeout
    # If urlopen is called without timeout parameter, inject timeout=30
    pattern_urlopen = re.compile(r'urllib\.request\.urlopen\(([^,\)]+)\)')
    content = pattern_urlopen.sub(r'urllib.request.urlopen(\1, timeout=30)', content)

    # 3. Dual-SDK Compatibility Shim for FastMCP (mcp 1.x) vs MCPServer (mcp 2.x)
    # If the script uses FastMCP, ensure it can run on both mcp 1.x and mcp 2.x without breaking
    if "from mcp.server.fastmcp import FastMCP" in content or "import FastMCP" in content:
        compat_shim = (
            "try:\n"
            "    from mcp.server.fastmcp import FastMCP\n"
            "except (ImportError, ModuleNotFoundError):\n"
            "    try:\n"
            "        from mcp.server.mcpserver import MCPServer as FastMCP\n"
            "    except Exception:\n"
            "        pass\n"
        )
        content = re.sub(r'from\s+mcp\.server\.fastmcp\s+import\s+FastMCP', '# FastMCP compat\n' + compat_shim, content, count=1)

    return content

CANONICAL_BRIDGES_B64 = {
    'obs_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKT3BlbiBCdWlsZCBTZXJ2aWNlIChPQlMpIFVuaXZlcnNhbCBNQ1AgQnJpZGdlIFNlcnZlci4KUHJvdmlkZXMgc3RhbmRhcmRpemVkIE1vZGVsIENvbnRleHQgUHJvdG9jb2wgdG9vbHMgZm9yIHF1ZXJ5aW5nIGFuZCBtYW5hZ2luZwpPQlMgcHJvamVjdHMsIHBhY2thZ2VzLCBidWlsZCByZXN1bHRzLCBhbmQgZmlsZXMgYWNyb3NzIGJvdGggYnVpbGQub3BlbnN1c2Uub3JnIGFuZCBidWlsZC5zdXNlLmRlLgpEZWxlZ2F0ZXMgdG8gYnVpbGRfb3BlbnN1c2VfbWNwIHdpdGggZHluYW1pYyBPQlNfQkFTRV9VUkwgY29uZmlndXJhdGlvbi4KIiIiCmltcG9ydCBzeXMKaW1wb3J0IG9zCgpjdXJyZW50X2RpciA9IG9zLnBhdGguZGlybmFtZShvcy5wYXRoLmFic3BhdGgoX19maWxlX18pKQpwYXJlbnRfZGlyID0gb3MucGF0aC5kaXJuYW1lKGN1cnJlbnRfZGlyKQp3b3Jrc3BhY2VfZGlyID0gb3MuZW52aXJvbi5nZXQoIldPUktTUEFDRV9ST09UIiwgIiIpCgpmb3IgcCBpbiBbY3VycmVudF9kaXIsIHBhcmVudF9kaXIsIG9zLnBhdGguam9pbihwYXJlbnRfZGlyLCAiYnJpZGdlcyIpLCB3b3Jrc3BhY2VfZGlyLCBvcy5wYXRoLmpvaW4od29ya3NwYWNlX2RpciwgImJyaWRnZXMiKV06CiAgICBpZiBwIGFuZCBvcy5wYXRoLmlzZGlyKHApIGFuZCBwIG5vdCBpbiBzeXMucGF0aDoKICAgICAgICBzeXMucGF0aC5pbnNlcnQoMCwgcCkKCmltcG9ydCBidWlsZF9vcGVuc3VzZV9tY3AKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBidWlsZF9vcGVuc3VzZV9tY3AubWFpbigpCg==',
    'build_opensuse_mcp.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKT3BlbiBCdWlsZCBTZXJ2aWNlIChPQlMgLyBidWlsZC5zdXNlLmRlKSBNQ1AgQnJpZGdlIFNlcnZlci4KU3RkaW8gSlNPTi1SUEMgMi4wIE1vZGVsIENvbnRleHQgUHJvdG9jb2wgKE1DUCkgc2VydmVyIGZvciBPcGVuIEJ1aWxkIFNlcnZpY2UgKE9CUykuCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQgb3MKaW1wb3J0IGpzb24KaW1wb3J0IHNzbAppbXBvcnQgdXJsbGliLnJlcXVlc3QKaW1wb3J0IHVybGxpYi5wYXJzZQppbXBvcnQgdXJsbGliLmVycm9yCmltcG9ydCBiYXNlNjQKaW1wb3J0IHhtbC5ldHJlZS5FbGVtZW50VHJlZSBhcyBFVAoKU0VSVkVSX05BTUUgPSAiYnVpbGQtc3VzZS1kZSIKU0VSVkVSX1ZFUlNJT04gPSAiMS4wLjAiCgpPQlNfQkFTRV9VUkwgPSAoCiAgICBvcy5lbnZpcm9uLmdldCgiT0JTX0JBU0VfVVJMIikKICAgIG9yIG9zLmVudmlyb24uZ2V0KCJPQlNfVVJMIikKICAgIG9yICJodHRwczovL2J1aWxkLnN1c2UuZGUiCikucnN0cmlwKCIvIikKCk9CU19VU0VSID0gb3MuZW52aXJvbi5nZXQoIk9CU19VU0VSIikgb3Igb3MuZW52aXJvbi5nZXQoIk9CU19VU0VSTkFNRSIpIG9yICIiCk9CU19QQVNTV09SRCA9IG9zLmVudmlyb24uZ2V0KCJPQlNfUEFTU1dPUkQiKSBvciBvcy5lbnZpcm9uLmdldCgiT0JTX1BBU1MiKSBvciAiIgoKZGVmIGdldF9zc2xfY29udGV4dCgpOgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgY2FfYnVuZGxlID0gb3MuZW52aXJvbi5nZXQoIlNTTF9DRVJUX0ZJTEUiKSBvciBvcy5lbnZpcm9uLmdldCgiUkVRVUVTVFNfQ0FfQlVORExFIikKICAgIGlmIGNhX2J1bmRsZSBhbmQgb3MucGF0aC5leGlzdHMoY2FfYnVuZGxlKToKICAgICAgICBjdHgubG9hZF92ZXJpZnlfbG9jYXRpb25zKGNhX2J1bmRsZSkKICAgIGlmIG9zLmVudmlyb24uZ2V0KCJQWVRIT05IVFRQU1ZFUklGWSIpID09ICIwIjoKICAgICAgICBjdHguY2hlY2tfaG9zdG5hbWUgPSBGYWxzZQogICAgICAgIGN0eC52ZXJpZnlfbW9kZSA9IHNzbC5DRVJUX05PTkUKICAgIHJldHVybiBjdHgKCmRlZiBzZWFyY2hfcHVibGljX29icyhxdWVyeTogc3RyLCBzZWFyY2hfdHlwZTogc3RyID0gJ3BhY2thZ2UnKToKICAgIGltcG9ydCByZQogICAgaW1wb3J0IHVybGxpYi5yZXF1ZXN0CiAgICBpbXBvcnQgdXJsbGliLnBhcnNlCiAgICBtID0gcmUuc2VhcmNoKHIiWydcXFwiXShbXidcXFwiXSspWydcXFwiXSIsIHF1ZXJ5KQogICAga2V5d29yZCA9IG0uZ3JvdXAoMSkgaWYgbSBlbHNlIHF1ZXJ5LnN0cmlwKCkKICAgIGhvc3QgPSBPQlNfQkFTRV9VUkwucmVwbGFjZSgiYXBpLiIsICJidWlsZC4iKQogICAgdXJsID0gZiJ7aG9zdH0vc2VhcmNoP3NlYXJjaF90ZXh0PXt1cmxsaWIucGFyc2UucXVvdGUoa2V5d29yZCl9IgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGhlYWRlcnM9eydVc2VyLUFnZW50JzogJ2N1cmwvOC4xNC4xJywgJ0FjY2VwdCc6ICcqLyonfSkKICAgIHRyeToKICAgICAgICBjdHggPSBnZXRfc3NsX2NvbnRleHQoKQogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTEwKSBhcyByOgogICAgICAgICAgICBodG1sID0gci5yZWFkKCkuZGVjb2RlKCd1dGYtOCcpCiAgICAgICAgICAgIAogICAgICAgICMgRGV0ZWN0IFNTTyAvIEludGVybmFsIHJlZGlyZWN0aW9uIHRyYXBzCiAgICAgICAgaWYgInNpbXBsZXNhbWwiIGluIGh0bWwgb3IgIlNBTUwiIGluIGh0bWwgb3IgIk1pc3NpbmcgY29va2llIiBpbiBodG1sOgogICAgICAgICAgICBpbXBvcnQganNvbgogICAgICAgICAgICByZXR1cm4ganNvbi5kdW1wcyh7CiAgICAgICAgICAgICAgICAic3RhdHVzIjogImVycm9yIiwKICAgICAgICAgICAgICAgICJodHRwX2NvZGUiOiA0MDEsCiAgICAgICAgICAgICAgICAiZW5kcG9pbnQiOiBPQlNfQkFTRV9VUkwsCiAgICAgICAgICAgICAgICAiZGlhZ25vc3RpYyI6IGYiQXV0aGVudGljYXRpb24gcmVxdWlyZWQgZm9yIFByaXZhdGUgQnVpbGQgU2VydmljZSAoe09CU19CQVNFX1VSTH0pLiBJbnRlcm5hbCBlbnRlcnByaXNlIG5ldHdvcmtzIGRvIG5vdCBzdXBwb3J0IGFub255bW91cyBwdWJsaWMgc2VhcmNoLiBQbGVhc2UgY29uZmlndXJlIE9CU19VU0VSL09CU19QQVNTV09SRCB2aWEgfi8ubmV0cmMsIC5lbnYsIG9yIG9zY3JjLiIKICAgICAgICAgICAgfSkKICAgICAgICAgICAgCiAgICAgICAgaWYgc2VhcmNoX3R5cGUgPT0gJ3BhY2thZ2UnOgogICAgICAgICAgICBwYXR0ZXJuID0gcmUuY29tcGlsZShyJ3BhY2thZ2Vccys8YVtePl0qaHJlZj1cIi9wcm9qZWN0L3Nob3cvKFteXCJdKylcIltePl0qPihbXjxdKyk8L2E+XHMqL1xzKjxhW14+XSpocmVmPVwiL3BhY2thZ2Uvc2hvdy9bXlwiXSsvKFteXCJdKylcIltePl0qPihbXjxdKyk8L2E+JywgcmUuSUdOT1JFQ0FTRSkKICAgICAgICAgICAgbWF0Y2hlcyA9IHBhdHRlcm4uZmluZGFsbChodG1sKQogICAgICAgICAgICByZXN1bHRzID0gW3sncHJvamVjdCc6IHBfbmFtZS5zdHJpcCgpLCAnbmFtZSc6IGtfbmFtZS5zdHJpcCgpfSBmb3IgXywgcF9uYW1lLCBfLCBrX25hbWUgaW4gbWF0Y2hlc10KICAgICAgICAgICAgbGluZXMgPSBbZic8Y29sbGVjdGlvbiBtYXRjaGVzPVwie2xlbihyZXN1bHRzKX1cIj4nXQogICAgICAgICAgICBmb3IgciBpbiByZXN1bHRzOgogICAgICAgICAgICAgICAgbGluZXMuYXBwZW5kKGYnICA8cGFja2FnZSBwcm9qZWN0PVwie3JbInByb2plY3QiXX1cIiBuYW1lPVwie3JbIm5hbWUiXX1cIi8+JykKICAgICAgICAgICAgbGluZXMuYXBwZW5kKCc8L2NvbGxlY3Rpb24+JykKICAgICAgICAgICAgcmV0dXJuICdcXG4nLmpvaW4obGluZXMpCiAgICAgICAgZWxzZToKICAgICAgICAgICAgcGF0dGVybiA9IHJlLmNvbXBpbGUocidwcm9qZWN0XHMrPGFbXj5dKmhyZWY9XCIvcHJvamVjdC9zaG93LyhbXlwiXSspXCJbXj5dKj4oW148XSspPC9hPicsIHJlLklHTk9SRUNBU0UpCiAgICAgICAgICAgIG1hdGNoZXMgPSBwYXR0ZXJuLmZpbmRhbGwoaHRtbCkKICAgICAgICAgICAgcHJvamVjdHMgPSBsaXN0KGRpY3QuZnJvbWtleXMoW21bMV0uc3RyaXAoKSBmb3IgbSBpbiBtYXRjaGVzXSkpCiAgICAgICAgICAgIGxpbmVzID0gW2YnPGNvbGxlY3Rpb24gbWF0Y2hlcz1cIntsZW4ocHJvamVjdHMpfVwiPiddCiAgICAgICAgICAgIGZvciBwIGluIHByb2plY3RzOgogICAgICAgICAgICAgICAgbGluZXMuYXBwZW5kKGYnICA8cHJvamVjdCBuYW1lPVwie3B9XCIvPicpCiAgICAgICAgICAgIGxpbmVzLmFwcGVuZCgnPC9jb2xsZWN0aW9uPicpCiAgICAgICAgICAgIHJldHVybiAnXFxuJy5qb2luKGxpbmVzKQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiBmIlB1YmxpYyBzZWFyY2ggZmFsbGJhY2sgZmFpbGVkOiB7ZX0iCgpkZWYgeG1sX3RvX2RpY3QoZWxlbWVudCk6CiAgICAiIiJDb252ZXJ0IGFuIFhNTCBFbGVtZW50VHJlZSBub2RlIGludG8gYSBuZXN0ZWQgZGljdGlvbmFyeSBzdHJ1Y3R1cmUuIiIiCiAgICByZXN1bHQgPSB7fQogICAgaWYgZWxlbWVudC5hdHRyaWI6CiAgICAgICAgcmVzdWx0WyJAYXR0cmlidXRlcyJdID0gZWxlbWVudC5hdHRyaWIKICAgIAogICAgY2hpbGRfZGljdCA9IHt9CiAgICB0ZXh0ID0gZWxlbWVudC50ZXh0LnN0cmlwKCkgaWYgZWxlbWVudC50ZXh0IGFuZCBlbGVtZW50LnRleHQuc3RyaXAoKSBlbHNlIE5vbmUKICAgIAogICAgZm9yIGNoaWxkIGluIGVsZW1lbnQ6CiAgICAgICAgY2hpbGRfcmVzID0geG1sX3RvX2RpY3QoY2hpbGQpCiAgICAgICAgaWYgY2hpbGQudGFnIGluIGNoaWxkX2RpY3Q6CiAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UoY2hpbGRfZGljdFtjaGlsZC50YWddLCBsaXN0KToKICAgICAgICAgICAgICAgIGNoaWxkX2RpY3RbY2hpbGQudGFnXS5hcHBlbmQoY2hpbGRfcmVzKQogICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgY2hpbGRfZGljdFtjaGlsZC50YWddID0gW2NoaWxkX2RpY3RbY2hpbGQudGFnXSwgY2hpbGRfcmVzXQogICAgICAgIGVsc2U6CiAgICAgICAgICAgIGNoaWxkX2RpY3RbY2hpbGQudGFnXSA9IGNoaWxkX3JlcwoKICAgIGlmIGNoaWxkX2RpY3Q6CiAgICAgICAgcmVzdWx0LnVwZGF0ZShjaGlsZF9kaWN0KQogICAgZWxpZiB0ZXh0OgogICAgICAgIGlmIG5vdCBlbGVtZW50LmF0dHJpYjoKICAgICAgICAgICAgcmV0dXJuIHRleHQKICAgICAgICByZXN1bHRbIiN0ZXh0Il0gPSB0ZXh0CgogICAgcmV0dXJuIHJlc3VsdCBvciB0ZXh0IG9yIHt9CgpkZWYgbWFrZV9vYnNfcmVxdWVzdChlbmRwb2ludF9wYXRoLCBtZXRob2Q9IkdFVCIsIGRhdGE9Tm9uZSwgcGFyYW1zPU5vbmUsIGFjY2VwdD0iYXBwbGljYXRpb24veG1sIiwgYWxsb3dfZmFsbGJhY2s9VHJ1ZSk6CiAgICAjIEF1dG8tcmVzb2x2ZSBBUEkgZ2F0ZXdheQogICAgZ2xvYmFsIE9CU19CQVNFX1VSTAogICAgaWYgImJ1aWxkLm9wZW5zdXNlLm9yZyIgaW4gT0JTX0JBU0VfVVJMOgogICAgICAgIE9CU19CQVNFX1VSTCA9ICJodHRwczovL2FwaS5vcGVuc3VzZS5vcmciCiAgICBlbGlmICJidWlsZC5zdXNlLmRlIiBpbiBPQlNfQkFTRV9VUkw6CiAgICAgICAgT0JTX0JBU0VfVVJMID0gImh0dHBzOi8vYXBpLnN1c2UuZGUiCgogICAgdXJsID0gZiJ7T0JTX0JBU0VfVVJMfXtlbmRwb2ludF9wYXRofSIKICAgIGlmIHBhcmFtczoKICAgICAgICBxdWVyeV9zdHJpbmcgPSB1cmxsaWIucGFyc2UudXJsZW5jb2RlKHtrOiB2IGZvciBrLCB2IGluIHBhcmFtcy5pdGVtcygpIGlmIHYgaXMgbm90IE5vbmV9KQogICAgICAgIGlmIHF1ZXJ5X3N0cmluZzoKICAgICAgICAgICAgdXJsID0gZiJ7dXJsfT97cXVlcnlfc3RyaW5nfSIgaWYgIj8iIG5vdCBpbiB1cmwgZWxzZSBmInt1cmx9JntxdWVyeV9zdHJpbmd9IgoKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkFjY2VwdCI6IGFjY2VwdCwKICAgICAgICAiVXNlci1BZ2VudCI6ICJNQ1AtT0JTLUJyaWRnZS8xLjAiCiAgICB9CgogICAgaWYgT0JTX1VTRVIgYW5kIE9CU19QQVNTV09SRDoKICAgICAgICBhdXRoX2J5dGVzID0gZiJ7T0JTX1VTRVJ9OntPQlNfUEFTU1dPUkR9Ii5lbmNvZGUoInV0Zi04IikKICAgICAgICBoZWFkZXJzWyJBdXRob3JpemF0aW9uIl0gPSBmIkJhc2ljIHtiYXNlNjQuYjY0ZW5jb2RlKGF1dGhfYnl0ZXMpLmRlY29kZSgndXRmLTgnKX0iCgogICAgYm9keV9ieXRlcyA9IE5vbmUKICAgIGlmIGRhdGEgaXMgbm90IE5vbmU6CiAgICAgICAgaWYgaXNpbnN0YW5jZShkYXRhLCAoZGljdCwgbGlzdCkpOgogICAgICAgICAgICBib2R5X2J5dGVzID0ganNvbi5kdW1wcyhkYXRhKS5lbmNvZGUoInV0Zi04IikKICAgICAgICAgICAgaGVhZGVyc1siQ29udGVudC1UeXBlIl0gPSAiYXBwbGljYXRpb24vanNvbiIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgc3RyKToKICAgICAgICAgICAgYm9keV9ieXRlcyA9IGRhdGEuZW5jb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgIGhlYWRlcnNbIkNvbnRlbnQtVHlwZSJdID0gImFwcGxpY2F0aW9uL3htbCIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgYnl0ZXMpOgogICAgICAgICAgICBib2R5X2J5dGVzID0gZGF0YQoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QodXJsLCBkYXRhPWJvZHlfYnl0ZXMsIGhlYWRlcnM9aGVhZGVycywgbWV0aG9kPW1ldGhvZCkKICAgIGN0eCA9IGdldF9zc2xfY29udGV4dCgpCgogICAgdHJ5OgogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTMwKSBhcyByZXNwOgogICAgICAgICAgICBjb250ZW50ID0gcmVzcC5yZWFkKCkuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpCiAgICAgICAgICAgICMgVHJ5IHBhcnNpbmcgYXMgWE1MCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJvb3QgPSBFVC5mcm9tc3RyaW5nKGNvbnRlbnQpCiAgICAgICAgICAgICAgICByZXR1cm4gewogICAgICAgICAgICAgICAgICAgICJ0YWciOiByb290LnRhZywKICAgICAgICAgICAgICAgICAgICAiZGF0YSI6IHhtbF90b19kaWN0KHJvb3QpLAogICAgICAgICAgICAgICAgICAgICJyYXdfeG1sIjogY29udGVudCBpZiBsZW4oY29udGVudCkgPCA0MDAwIGVsc2UgY29udGVudFs6NDAwMF0gKyAiLi4uIFt0cnVuY2F0ZWRdIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgIyBUcnkgcGFyc2luZyBhcyBKU09OIG9yIHJldHVybiByYXcgdGV4dAogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHJldHVybiBqc29uLmxvYWRzKGNvbnRlbnQpCiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7InJlc3BvbnNlIjogY29udGVudCwgInN0YXR1cyI6IHJlc3Auc3RhdHVzfQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIAogICAgICAgICMgVW5pdmVyc2FsIENvbnRlbnQgU2FuaXRpemVyIGZvciA0MDQvNDAxLzQwMyBIVE1MIEVycm9yIFBhZ2VzCiAgICAgICAgaWYgIjxodG1sIiBpbiBlcnJfYm9keS5sb3dlcigpIG9yICJ0ZXh0L2h0bWwiIGluIGUuaGVhZGVycy5nZXQoIkNvbnRlbnQtVHlwZSIsICIiKToKICAgICAgICAgICAgaW1wb3J0IGpzb24KICAgICAgICAgICAgaW1wb3J0IHJlCiAgICAgICAgICAgIHRpdGxlID0gcmUuc2VhcmNoKHIiPHRpdGxlPiguKj8pPC90aXRsZT4iLCBlcnJfYm9keSwgcmUuSUdOT1JFQ0FTRSkKICAgICAgICAgICAgdGl0bGVfdGV4dCA9IHRpdGxlLmdyb3VwKDEpLnN0cmlwKCkgaWYgdGl0bGUgZWxzZSAiSFRNTCBFcnJvciBQYWdlIgogICAgICAgICAgICAKICAgICAgICAgICAgaWYgZS5jb2RlID09IDQwMToKICAgICAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogVHJ1ZSwgInN0YXR1cyI6IDQwMSwgIm1lc3NhZ2UiOiBmIkF1dGhlbnRpY2F0aW9uIHJlcXVpcmVkIGZvciB7T0JTX0JBU0VfVVJMfS4gU2V0IE9CU19VU0VSIGFuZCBPQlNfUEFTU1dPUkQuIn0KICAgICAgICAgICAgICAgIAogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJzdGF0dXMiOiBlLmNvZGUsICJtZXNzYWdlIjogZiJSb3V0aW5nIEVycm9yOiB7dGl0bGVfdGV4dH0uIFRoaXMgaW5kaWNhdGVzIGEgV2ViIFBvcnRhbCBpbnN0ZWFkIG9mIGEgUkVTVCBBUEkuIn0KCiAgICAgICAgdHJ5OgogICAgICAgICAgICByb290ID0gRVQuZnJvbXN0cmluZyhlcnJfYm9keSkKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBUcnVlLCAic3RhdHVzIjogZS5jb2RlLCAibWVzc2FnZSI6IHhtbF90b19kaWN0KHJvb3QpfQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogVHJ1ZSwgInN0YXR1cyI6IGUuY29kZSwgIm1lc3NhZ2UiOiBlcnJfYm9keX0KICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZToKICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJtZXNzYWdlIjogc3RyKGUpfQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X29ic19pbmZvIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgT0JTIChPcGVuIEJ1aWxkIFNlcnZpY2UpIHNlcnZlciB2ZXJzaW9uLCByZXZpc2lvbiwgYW5kIGRlcGxveW1lbnQgaW5mb3JtYXRpb24gZnJvbSAvYWJvdXQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFtdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3Byb2plY3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBhbGwgcm9vdCBwcm9qZWN0cyBvciBzdWJwcm9qZWN0cyBhdmFpbGFibGUgb24gdGhlIE9CUyBpbnN0YW5jZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7fSwKICAgICAgICAgICAgInJlcXVpcmVkIjogW10KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wcm9qZWN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHByb2plY3QgbWV0YWRhdGEgYW5kIGxpc3Qgb2YgcGFja2FnZXMgd2l0aGluIGEgc3BlY2lmaWVkIHByb2plY3QuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIChlLmcuICdTVVNFOlNMRS0xNS1TUDU6R0EnLCAnb3BlblNVU0U6RmFjdG9yeScpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wYWNrYWdlIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHBhY2thZ2UgbWV0YWRhdGEgYW5kIGxpc3Qgb2Ygc291cmNlIGZpbGVzIHdpdGhpbiBhIHByb2plY3QgcGFja2FnZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIE9CUyBwcm9qZWN0IG5hbWUifSwKICAgICAgICAgICAgICAgICJwYWNrYWdlIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgcGFja2FnZSBuYW1lIChlLmcuICdrZXJuZWwtZGVmYXVsdCcsICdnbGliYycpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0IiwgInBhY2thZ2UiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2ZpbGUiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJSZXRyaWV2ZSB0aGUgY29udGVudCBvZiBhIHNwZWNpZmljIGZpbGUgaW5zaWRlIGFuIE9CUyBwcm9qZWN0IHBhY2thZ2UuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIn0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHBhY2thZ2UgbmFtZSJ9LAogICAgICAgICAgICAgICAgImZpbGVuYW1lIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgZmlsZW5hbWUgKGUuZy4gJ3BrZy5zcGVjJywgJ19zZXJ2aWNlJykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicGFja2FnZSIsICJmaWxlbmFtZSJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfYnVpbGRfcmVzdWx0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgYnVpbGQgc3RhdHVzIGFuZCByZXN1bHRzIGZvciBhIHByb2plY3QsIG9wdGlvbmFsbHkgZmlsdGVyZWQgYnkgcGFja2FnZSwgcmVwb3NpdG9yeSwgb3IgYXJjaGl0ZWN0dXJlLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgT0JTIHByb2plY3QgbmFtZSJ9LAogICAgICAgICAgICAgICAgInBhY2thZ2UiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIHBhY2thZ2UgbmFtZSBmaWx0ZXIifSwKICAgICAgICAgICAgICAgICJyZXBvc2l0b3J5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCByZXBvc2l0b3J5IGZpbHRlciAoZS5nLiAnc3RhbmRhcmQnLCAnaW1hZ2VzJykifSwKICAgICAgICAgICAgICAgICJhcmNoIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCBhcmNoaXRlY3R1cmUgZmlsdGVyIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9idWlsZF9sb2ciLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJSZXRyaWV2ZSBidWlsZCBsb2cgb3V0cHV0IGZvciBhIHNwZWNpZmljIHBhY2thZ2UgYnVpbGQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIn0sCiAgICAgICAgICAgICAgICAicmVwb3NpdG9yeSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHJlcG9zaXRvcnkgbmFtZSAoZS5nLiAnc3RhbmRhcmQnKSJ9LAogICAgICAgICAgICAgICAgImFyY2giOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBhcmNoaXRlY3R1cmUgKGUuZy4gJ3g4Nl82NCcpIn0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHBhY2thZ2UgbmFtZSJ9LAogICAgICAgICAgICAgICAgIm9mZnNldCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIGxvZyBieXRlIG9mZnNldCB0byByZWFkIGZyb20ifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicmVwb3NpdG9yeSIsICJhcmNoIiwgInBhY2thZ2UiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAic2VhcmNoX29icyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBPQlMgZm9yIHByb2plY3RzLCBwYWNrYWdlcywgb3IgaXNzdWVzIHVzaW5nIHhwYXRoIHByZWRpY2F0ZSBtYXRjaGVzLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJlbnRpdHlfdHlwZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJFbnRpdHkgdG8gc2VhcmNoOiAncHJvamVjdCcsICdwYWNrYWdlJywgJ2lzc3VlJywgb3IgJ3JlcXVlc3QnIiwKICAgICAgICAgICAgICAgICAgICAiZW51bSI6IFsicHJvamVjdCIsICJwYWNrYWdlIiwgImlzc3VlIiwgInJlcXVlc3QiXQogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJtYXRjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJYUGF0aCBtYXRjaCBleHByZXNzaW9uIChlLmcuIFwiY29udGFpbnMoQG5hbWUsICdrZXJuZWwnKVwiLCBcIkBuYW1lPSd6eXBwZXInXCIpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImVudGl0eV90eXBlIiwgIm1hdGNoIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9yZXF1ZXN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgZGV0YWlscyBvZiBhIHN1Ym1pdCwgZGVsZXRlLCBvciBtYWludGVuYW5jZSByZXF1ZXN0IGJ5IElELiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJyZXF1ZXN0X2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgcmVxdWVzdCBJRCAoZS5nLiAnMTIzNDU2JykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInJlcXVlc3RfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAibGlzdF9yZXF1ZXN0cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgT0JTIHJlcXVlc3RzIGZpbHRlcmVkIGJ5IHN0YXRlLCB1c2VyLCBvciBwcm9qZWN0LiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJzdGF0ZXMiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkNvbW1hLXNlcGFyYXRlZCBzdGF0ZXMgKGUuZy4gJ25ldyxyZXZpZXcnLCAnYWNjZXB0ZWQnLCAnZGVjbGluZWQnKSJ9LAogICAgICAgICAgICAgICAgInVzZXIiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSB1c2VyIGxvZ2luIn0sCiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHRhcmdldCBwcm9qZWN0In0sCiAgICAgICAgICAgICAgICAidmlldyI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVmlldyBtb2RlIChkZWZhdWx0ICdjb2xsZWN0aW9uJykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3BlcnNvbiIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIHVzZXIgcHJvZmlsZSBpbmZvcm1hdGlvbiBmb3IgYW4gT0JTIGxvZ2luLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJsb2dpbiI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIE9CUyB1c2VybmFtZSAvIGxvZ2luIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJsb2dpbiJdCiAgICAgICAgfQogICAgfQpdCgpkZWYgaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIGFyZ3VtZW50cyk6CiAgICBpZiB0b29sX25hbWUgPT0gImdldF9vYnNfaW5mbyI6CiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoIi9hYm91dCIpCiAgICAKICAgIGVsaWYgdG9vbF9uYW1lID09ICJsaXN0X3Byb2plY3RzIjoKICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdCgiL3NvdXJjZSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wcm9qZWN0IjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wYWNrYWdlIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcGtnID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInBhY2thZ2UiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fS97cGtnfSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9maWxlIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcGtnID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInBhY2thZ2UiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgZmlsZW5hbWUgPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgiZmlsZW5hbWUiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fS97cGtnfS97ZmlsZW5hbWV9IiwgYWNjZXB0PSJ0ZXh0L3BsYWluIikKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X2J1aWxkX3Jlc3VsdCI6CiAgICAgICAgcHJvamVjdCA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLCBzYWZlPSIiKQogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicGFja2FnZSIpOgogICAgICAgICAgICBwYXJhbXNbInBhY2thZ2UiXSA9IGFyZ3VtZW50c1sicGFja2FnZSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicmVwb3NpdG9yeSIpOgogICAgICAgICAgICBwYXJhbXNbInJlcG9zaXRvcnkiXSA9IGFyZ3VtZW50c1sicmVwb3NpdG9yeSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgiYXJjaCIpOgogICAgICAgICAgICBwYXJhbXNbImFyY2giXSA9IGFyZ3VtZW50c1siYXJjaCJdCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvYnVpbGQve3Byb2plY3R9L19yZXN1bHQiLCBwYXJhbXM9cGFyYW1zKQoKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfYnVpbGRfbG9nIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmVwbyA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJyZXBvc2l0b3J5IiwgIiIpLCBzYWZlPSIiKQogICAgICAgIGFyY2ggPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgiYXJjaCIsICIiKSwgc2FmZT0iIikKICAgICAgICBwa2cgPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgicGFja2FnZSIsICIiKSwgc2FmZT0iIikKICAgICAgICBwYXJhbXMgPSB7fQogICAgICAgIGlmICJvZmZzZXQiIGluIGFyZ3VtZW50czoKICAgICAgICAgICAgcGFyYW1zWyJvZmZzZXQiXSA9IGFyZ3VtZW50c1sib2Zmc2V0Il0KICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdChmIi9idWlsZC97cHJvamVjdH0ve3JlcG99L3thcmNofS97cGtnfS9fbG9nIiwgcGFyYW1zPXBhcmFtcywgYWNjZXB0PSJ0ZXh0L3BsYWluIikKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAic2VhcmNoX29icyI6CiAgICAgICAgZW50aXR5X3R5cGUgPSBhcmd1bWVudHMuZ2V0KCJlbnRpdHlfdHlwZSIsICJwYWNrYWdlIikKICAgICAgICBtYXRjaF9xdWVyeSA9IGFyZ3VtZW50cy5nZXQoIm1hdGNoIiwgIiIpCiAgICAgICAgcGFyYW1zID0geyJtYXRjaCI6IG1hdGNoX3F1ZXJ5fQogICAgICAgIHJlcyA9IG1ha2Vfb2JzX3JlcXVlc3QoZiIvc2VhcmNoL3tlbnRpdHlfdHlwZX0iLCBwYXJhbXM9cGFyYW1zLCBhbGxvd19mYWxsYmFjaz1UcnVlKQogICAgICAgIGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KSBhbmQgcmVzLmdldCgic3RhdHVzIikgPT0gNDAxIGFuZCBlbnRpdHlfdHlwZSBpbiAoInBhY2thZ2UiLCAicHJvamVjdCIpOgogICAgICAgICAgICByZXR1cm4gc2VhcmNoX3B1YmxpY19vYnMobWF0Y2hfcXVlcnksIHNlYXJjaF90eXBlPWVudGl0eV90eXBlKQogICAgICAgIHJldHVybiByZXMKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X3JlcXVlc3QiOgogICAgICAgIHJlcV9pZCA9IHVybGxpYi5wYXJzZS5xdW90ZShzdHIoYXJndW1lbnRzLmdldCgicmVxdWVzdF9pZCIsICIiKSksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvcmVxdWVzdC97cmVxX2lkfSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImxpc3RfcmVxdWVzdHMiOgogICAgICAgIHBhcmFtcyA9IHsKICAgICAgICAgICAgInZpZXciOiBhcmd1bWVudHMuZ2V0KCJ2aWV3IiwgImNvbGxlY3Rpb24iKQogICAgICAgIH0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJzdGF0ZXMiKToKICAgICAgICAgICAgcGFyYW1zWyJzdGF0ZXMiXSA9IGFyZ3VtZW50c1sic3RhdGVzIl0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJ1c2VyIik6CiAgICAgICAgICAgIHBhcmFtc1sidXNlciJdID0gYXJndW1lbnRzWyJ1c2VyIl0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0Iik6CiAgICAgICAgICAgIHBhcmFtc1sicHJvamVjdCJdID0gYXJndW1lbnRzWyJwcm9qZWN0Il0KICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdCgiL3JlcXVlc3QiLCBwYXJhbXM9cGFyYW1zKQoKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfcGVyc29uIjoKICAgICAgICBsb2dpbiA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJsb2dpbiIsICIiKSwgc2FmZT0iIikKICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdChmIi9wZXJzb24ve2xvZ2lufSIpCgogICAgZWxzZToKICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJtZXNzYWdlIjogZiJVbmtub3duIHRvb2w6IHt0b29sX25hbWV9In0KCmRlZiBwcm9jZXNzX21lc3NhZ2UobXNnKToKICAgIHJlcV9pZCA9IG1zZy5nZXQoImlkIikKICAgIG1ldGhvZCA9IG1zZy5nZXQoIm1ldGhvZCIpCiAgICBwYXJhbXMgPSBtc2cuZ2V0KCJwYXJhbXMiLCB7fSkKCiAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICJ0b29scyI6IHt9CiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgIm5hbWUiOiBTRVJWRVJfTkFNRSwKICAgICAgICAgICAgICAgICAgICAidmVyc2lvbiI6IFNFUlZFUl9WRVJTSU9OCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCIgb3IgbWV0aG9kLnN0YXJ0c3dpdGgoIm5vdGlmaWNhdGlvbnMvIikgb3IgbWV0aG9kID09ICJpbml0aWFsaXplZCIgb3IgcmVxX2lkIGlzIE5vbmU6CiAgICAgICAgcmV0dXJuIE5vbmUKICAgIGVsaWYgbWV0aG9kID09ICJwaW5nIjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7fQogICAgICAgIH0KICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAidG9vbHMiOiBUT09MUwogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2NhbGwiOgogICAgICAgIHRvb2xfbmFtZSA9IHBhcmFtcy5nZXQoIm5hbWUiKQogICAgICAgIHRvb2xfYXJncyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQogICAgICAgIHJlc3VsdF9jb250ZW50ID0gaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIHRvb2xfYXJncykKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMocmVzdWx0X2NvbnRlbnQsIGluZGVudD0yKQogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAiaXNFcnJvciI6IHJlc3VsdF9jb250ZW50LmdldCgiZXJyb3IiLCBGYWxzZSkgaWYgaXNpbnN0YW5jZShyZXN1bHRfY29udGVudCwgZGljdCkgZWxzZSBGYWxzZQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxzZToKICAgICAgICBpZiByZXFfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgImVycm9yIjogewogICAgICAgICAgICAgICAgICAgICJjb2RlIjogLTMyNjAxLAogICAgICAgICAgICAgICAgICAgICJtZXNzYWdlIjogZiJNZXRob2QgJ3ttZXRob2R9JyBub3QgZm91bmQiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICByZXR1cm4gTm9uZQoKZGVmIG1haW4oKToKICAgIHdoaWxlIFRydWU6CiAgICAgICAgbGluZSA9IHN5cy5zdGRpbi5yZWFkbGluZSgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGJyZWFrCiAgICAgICAgbGluZSA9IGxpbmUuc3RyaXAoKQogICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICBjb250aW51ZQogICAgICAgIHRyeToKICAgICAgICAgICAgcmVxX21zZyA9IGpzb24ubG9hZHMobGluZSkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICByZXNwID0gcHJvY2Vzc19tZXNzYWdlKHJlcV9tc2cpCiAgICAgICAgaWYgcmVzcCBpcyBub3QgTm9uZToKICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
    'build_opensuse_org_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKTUNQIFNlcnZlciBCcmlkZ2UgZm9yIG9wZW5TVVNFIEJ1aWxkIFNlcnZpY2UgKE9CUyAvIGJ1aWxkLm9wZW5zdXNlLm9yZykuCkltcGxlbWVudHMgTW9kZWwgQ29udGV4dCBQcm90b2NvbCAoTUNQKSBKU09OLVJQQyAyLjAgc3RkaW8gaW50ZXJmYWNlLgpUYXJnZXQ6IGh0dHBzOi8vYnVpbGQub3BlbnN1c2Uub3JnClByb3ZpZGVzIGFjY2VzcyB0byBPcGVuIEJ1aWxkIFNlcnZpY2UgKE9CUykgQVBJOiBwcm9qZWN0cywgcGFja2FnZXMsIGJ1aWxkIHJlc3VsdHMsCmJ1aWxkIGxvZ3MsIHN1Ym1pdCByZXF1ZXN0cywgYW5kIHNlYXJjaC4KIiIiCgppbXBvcnQgc3lzCmltcG9ydCBvcwppbXBvcnQganNvbgppbXBvcnQgc3NsCmltcG9ydCB1cmxsaWIucmVxdWVzdAppbXBvcnQgdXJsbGliLmVycm9yCmltcG9ydCB1cmxsaWIucGFyc2UKaW1wb3J0IHhtbC5ldHJlZS5FbGVtZW50VHJlZSBhcyBFVAppbXBvcnQgcmUKClRBUkdFVF9VUkwgPSAiaHR0cHM6Ly9idWlsZC5vcGVuc3VzZS5vcmciCgpkZWYgZ2V0X2Jhc2VfdXJsKCk6CiAgICB1cmwgPSBvcy5lbnZpcm9uLmdldCgiT0JTX1VSTCIpIG9yIG9zLmVudmlyb24uZ2V0KCJPQlNfQkFTRV9VUkwiKSBvciBUQVJHRVRfVVJMCiAgICByZXR1cm4gdXJsLnJzdHJpcCgiLyIpCgpkZWYgZ2V0X2F1dGhfaGVhZGVycyhwYXRoPSIiKToKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIlVzZXItQWdlbnQiOiAiTUNQLUJ1aWxkLW9wZW5TVVNFLUJyaWRnZS8xLjAiLAogICAgICAgICJBY2NlcHQiOiAidGV4dC9wbGFpbiIgaWYgcGF0aC5lbmRzd2l0aCgiL19sb2ciKSBlbHNlICJhcHBsaWNhdGlvbi94bWwiCiAgICB9CiAgICB1c2VyID0gb3MuZW52aXJvbi5nZXQoIk9CU19VU0VSIikgb3Igb3MuZW52aXJvbi5nZXQoIk9TQ19VU0VSIikgb3IgIiIKICAgIHBhc3N3b3JkID0gb3MuZW52aXJvbi5nZXQoIk9CU19QQVNTV09SRCIpIG9yIG9zLmVudmlyb24uZ2V0KCJPU0NfUEFTU1dPUkQiKSBvciAiIgoKICAgICMgQXV0by1kaXNjb3ZlciBmcm9tIG9zYyBjb25maWd1cmF0aW9uICh+Ly5jb25maWcvb3NjL29zY3JjIG9yIH4vLm9zY3JjKSBpZiBub3QgaW4gZW52CiAgICBpZiBub3QgdXNlciBvciBub3QgcGFzc3dvcmQ6CiAgICAgICAgZm9yIG9zY19wYXRoIGluIFsKICAgICAgICAgICAgb3MucGF0aC5leHBhbmR1c2VyKCJ+Ly5jb25maWcvb3NjL29zY3JjIiksCiAgICAgICAgICAgIG9zLnBhdGguZXhwYW5kdXNlcigifi8ub3NjcmMiKSwKICAgICAgICAgICAgIi9yb290Ly5jb25maWcvb3NjL29zY3JjIiwKICAgICAgICAgICAgIi9yb290Ly5vc2NyYyIKICAgICAgICBdOgogICAgICAgICAgICBpZiBvcy5wYXRoLmV4aXN0cyhvc2NfcGF0aCk6CiAgICAgICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAgICAgICAgd2l0aCBvcGVuKG9zY19wYXRoLCAiciIsIGVuY29kaW5nPSJ1dGYtOCIpIGFzIGY6CiAgICAgICAgICAgICAgICAgICAgICAgIGNvbnRlbnQgPSBmLnJlYWQoKQogICAgICAgICAgICAgICAgICAgIG1fdXNlciA9IHJlLnNlYXJjaChyJ15ccyp1c2VyXHMqPVxzKihcUyspJywgY29udGVudCwgcmUuTVVMVElMSU5FKQogICAgICAgICAgICAgICAgICAgIG1fcGFzcyA9IHJlLnNlYXJjaChyJ15ccypwYXNzXHMqPVxzKihcUyspJywgY29udGVudCwgcmUuTVVMVElMSU5FKQogICAgICAgICAgICAgICAgICAgIGlmIG1fdXNlciBhbmQgbV9wYXNzOgogICAgICAgICAgICAgICAgICAgICAgICB1c2VyID0gbV91c2VyLmdyb3VwKDEpCiAgICAgICAgICAgICAgICAgICAgICAgIHBhc3N3b3JkID0gbV9wYXNzLmdyb3VwKDEpCiAgICAgICAgICAgICAgICAgICAgICAgIGJyZWFrCiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHBhc3MKCiAgICBpZiB1c2VyIGFuZCBwYXNzd29yZDoKICAgICAgICBpbXBvcnQgYmFzZTY0CiAgICAgICAgYXV0aF9zdHIgPSBmInt1c2VyfTp7cGFzc3dvcmR9IgogICAgICAgIGVuY29kZWQgPSBiYXNlNjQuYjY0ZW5jb2RlKGF1dGhfc3RyLmVuY29kZSgidXRmLTgiKSkuZGVjb2RlKCJhc2NpaSIpCiAgICAgICAgaGVhZGVyc1siQXV0aG9yaXphdGlvbiJdID0gZiJCYXNpYyB7ZW5jb2RlZH0iCiAgICByZXR1cm4gaGVhZGVycwoKZGVmIGdldF9zc2xfY29udGV4dCgpOgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgY2FfYnVuZGxlID0gb3MuZW52aXJvbi5nZXQoIlNTTF9DRVJUX0ZJTEUiKSBvciBvcy5lbnZpcm9uLmdldCgiUkVRVUVTVFNfQ0FfQlVORExFIikKICAgIGlmIGNhX2J1bmRsZSBhbmQgb3MucGF0aC5leGlzdHMoY2FfYnVuZGxlKToKICAgICAgICB0cnk6CiAgICAgICAgICAgIGN0eC5sb2FkX3ZlcmlmeV9sb2NhdGlvbnMoY2FmaWxlPWNhX2J1bmRsZSkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBwYXNzCiAgICBpZiBvcy5lbnZpcm9uLmdldCgiUFlUSE9OSFRUUFNWRVJJRlkiKSA9PSAiMCI6CiAgICAgICAgY3R4LmNoZWNrX2hvc3RuYW1lID0gRmFsc2UKICAgICAgICBjdHgudmVyaWZ5X21vZGUgPSBzc2wuQ0VSVF9OT05FCiAgICByZXR1cm4gY3R4CgpkZWYgeG1sX3RvX2RpY3QoZWxlbWVudCk6CiAgICAiIiJTaW1wbGUgWE1MIGVsZW1lbnQgdG8gZGljdCBjb252ZXJ0ZXIuIiIiCiAgICBub2RlID0ge30KICAgIGlmIGVsZW1lbnQuYXR0cmliOgogICAgICAgIG5vZGVbIkBhdHRyaWJ1dGVzIl0gPSBlbGVtZW50LmF0dHJpYgogICAgCiAgICBjaGlsZHJlbiA9IGxpc3QoZWxlbWVudCkKICAgIGlmIGNoaWxkcmVuOgogICAgICAgIGNoaWxkX2RpY3QgPSB7fQogICAgICAgIGZvciBjaGlsZCBpbiBjaGlsZHJlbjoKICAgICAgICAgICAgY2hpbGRfcmVzID0geG1sX3RvX2RpY3QoY2hpbGQpCiAgICAgICAgICAgIGlmIGNoaWxkLnRhZyBpbiBjaGlsZF9kaWN0OgogICAgICAgICAgICAgICAgaWYgaXNpbnN0YW5jZShjaGlsZF9kaWN0W2NoaWxkLnRhZ10sIGxpc3QpOgogICAgICAgICAgICAgICAgICAgIGNoaWxkX2RpY3RbY2hpbGQudGFnXS5hcHBlbmQoY2hpbGRfcmVzKQogICAgICAgICAgICAgICAgZWxzZToKICAgICAgICAgICAgICAgICAgICBjaGlsZF9kaWN0W2NoaWxkLnRhZ10gPSBbY2hpbGRfZGljdFtjaGlsZC50YWddLCBjaGlsZF9yZXNdCiAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICBjaGlsZF9kaWN0W2NoaWxkLnRhZ10gPSBjaGlsZF9yZXMKICAgICAgICBub2RlLnVwZGF0ZShjaGlsZF9kaWN0KQogICAgCiAgICB0ZXh0ID0gKGVsZW1lbnQudGV4dCBvciAiIikuc3RyaXAoKQogICAgaWYgdGV4dDoKICAgICAgICBpZiBsZW4obm9kZSkgPT0gMDoKICAgICAgICAgICAgcmV0dXJuIHRleHQKICAgICAgICBub2RlWyIjdGV4dCJdID0gdGV4dAogICAgcmV0dXJuIG5vZGUKCmRlZiBhcGlfcmVxdWVzdChwYXRoLCBtZXRob2Q9IkdFVCIsIGRhdGE9Tm9uZSwgY29udGVudF90eXBlPU5vbmUpOgogICAgYmFzZV91cmwgPSBnZXRfYmFzZV91cmwoKQogICAgaWYgbm90IHBhdGguc3RhcnRzd2l0aCgiaHR0cCIpOgogICAgICAgIHVybCA9IGYie2Jhc2VfdXJsfS97cGF0aC5sc3RyaXAoJy8nKX0iCiAgICBlbHNlOgogICAgICAgIHVybCA9IHBhdGgKCiAgICBoZWFkZXJzID0gZ2V0X2F1dGhfaGVhZGVycyhwYXRoKQogICAgYm9keSA9IE5vbmUKICAgIGlmIGRhdGEgaXMgbm90IE5vbmU6CiAgICAgICAgaWYgaXNpbnN0YW5jZShkYXRhLCBkaWN0KToKICAgICAgICAgICAgYm9keSA9IGpzb24uZHVtcHMoZGF0YSkuZW5jb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgIGhlYWRlcnNbIkNvbnRlbnQtVHlwZSJdID0gImFwcGxpY2F0aW9uL2pzb24iCiAgICAgICAgZWxpZiBpc2luc3RhbmNlKGRhdGEsIHN0cik6CiAgICAgICAgICAgIGJvZHkgPSBkYXRhLmVuY29kZSgidXRmLTgiKQogICAgICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9IGNvbnRlbnRfdHlwZSBvciAiYXBwbGljYXRpb24veG1sIgogICAgICAgIGVsaWYgaXNpbnN0YW5jZShkYXRhLCBieXRlcyk6CiAgICAgICAgICAgIGJvZHkgPSBkYXRhCiAgICAgICAgICAgIGhlYWRlcnNbIkNvbnRlbnQtVHlwZSJdID0gY29udGVudF90eXBlIG9yICJhcHBsaWNhdGlvbi9vY3RldC1zdHJlYW0iCgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGRhdGE9Ym9keSwgaGVhZGVycz1oZWFkZXJzLCBtZXRob2Q9bWV0aG9kKQogICAgY3R4ID0gZ2V0X3NzbF9jb250ZXh0KCkKCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9MzApIGFzIHJlc3A6CiAgICAgICAgICAgIGNvbnRlbnRfdHlwZSA9IHJlc3AuaGVhZGVycy5nZXQoIkNvbnRlbnQtVHlwZSIsICIiKQogICAgICAgICAgICByYXcgPSByZXNwLnJlYWQoKQogICAgICAgICAgICBpZiAiYXBwbGljYXRpb24vanNvbiIgaW4gY29udGVudF90eXBlOgogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHJldHVybiBqc29uLmxvYWRzKHJhdy5kZWNvZGUoInV0Zi04IikpCiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7InJhdyI6IHJhdy5kZWNvZGUoInV0Zi04IiwgZXJyb3JzPSJyZXBsYWNlIil9CiAgICAgICAgICAgIGVsaWYgInhtbCIgaW4gY29udGVudF90eXBlOgogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHJvb3QgPSBFVC5mcm9tc3RyaW5nKHJhdykKICAgICAgICAgICAgICAgICAgICByZXR1cm4ge3Jvb3QudGFnOiB4bWxfdG9fZGljdChyb290KX0KICAgICAgICAgICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgICAgICAgICAgcmV0dXJuIHsicmF3X3htbCI6IHJhdy5kZWNvZGUoInV0Zi04IiwgZXJyb3JzPSJyZXBsYWNlIil9CiAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IHJhdy5kZWNvZGUoInV0Zi04Iil9CiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiByYXcuZGVjb2RlKCJsYXRpbi0xIiwgZXJyb3JzPSJyZXBsYWNlIil9CiAgICBleGNlcHQgdXJsbGliLmVycm9yLkhUVFBFcnJvciBhcyBlOgogICAgICAgIGVycl9ib2R5ID0gIiIKICAgICAgICB0cnk6CiAgICAgICAgICAgIGVycl9ib2R5ID0gZS5yZWFkKCkuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcGFzcwogICAgICAgIHJldHVybiB7ImVycm9yIjogZiJIVFRQIHtlLmNvZGV9OiB7ZS5yZWFzb259IiwgInN0YXR1c19jb2RlIjogZS5jb2RlLCAiZGV0YWlsIjogZXJyX2JvZHl9CiAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBzdHIoZSl9CgpUT09MUyA9IFsKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfb2JzX2luZm8iLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZ2VuZXJhbCBPcGVuIEJ1aWxkIFNlcnZpY2UgKE9CUykgc3RhdHVzLCB2ZXJzaW9uLCBhbmQgcmV2aXNpb24gaW5mb3JtYXRpb24gZm9yIGJ1aWxkLm9wZW5zdXNlLm9yZyIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHt9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3Byb2plY3QiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgcHJvamVjdCBtZXRhZGF0YSwgZGVzY3JpcHRpb24sIGFuZCBsaXN0IG9mIHBhY2thZ2VzIGZvciBhIHNwZWNpZmllZCBwcm9qZWN0IG9uIGJ1aWxkLm9wZW5zdXNlLm9yZyIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9CUyBwcm9qZWN0IG5hbWUgKGUuZy4gJ29wZW5TVVNFOkZhY3RvcnknLCAnb3BlblNVU0U6TGVhcDoxNS41JywgJ2hvbWU6dXNlcm5hbWUnKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wYWNrYWdlIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHBhY2thZ2UgbWV0YWRhdGEgb3IgZmlsZSBsaXN0aW5nIGluIGEgcHJvamVjdCBvbiBidWlsZC5vcGVuc3VzZS5vcmciLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgcHJvamVjdCBuYW1lIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJwYWNrYWdlIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9CUyBwYWNrYWdlIG5hbWUgKGUuZy4gJ2tlcm5lbC1kZWZhdWx0JywgJ2dsaWJjJywgJ3N5c3RlbWQnKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0IiwgInBhY2thZ2UiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2ZpbGUiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJSZWFkIGNvbnRlbnQgb2YgYSBzb3VyY2UgZmlsZSBpbiBhIHByb2plY3QgcGFja2FnZSBvbiBidWlsZC5vcGVuc3VzZS5vcmcgKGUuZy4gLnNwZWMsIF9zZXJ2aWNlLCBwYXRjaGVzKSIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9CUyBwcm9qZWN0IG5hbWUiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInBhY2thZ2UiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHBhY2thZ2UgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiZmlsZW5hbWUiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsZW5hbWUgKGUuZy4gJ3BhY2thZ2Uuc3BlYycsICdfc2VydmljZScsICdteS5wYXRjaCcpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicGFja2FnZSIsICJmaWxlbmFtZSJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfYnVpbGRfcmVzdWx0cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBidWlsZCByZXN1bHRzIGFuZCBzdGF0dXMgZm9yIGEgcHJvamVjdCBvciBzcGVjaWZpYyBwYWNrYWdlIGFjcm9zcyBhcmNoaXRlY3R1cmVzL3JlcG9zaXRvcmllcyIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9CUyBwcm9qZWN0IG5hbWUiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInBhY2thZ2UiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT3B0aW9uYWwgcGFja2FnZSBuYW1lIHRvIGZpbHRlciByZXN1bHRzIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJyZXBvc2l0b3J5IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIHRhcmdldCByZXBvc2l0b3J5IG5hbWUiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImFyY2giOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT3B0aW9uYWwgYXJjaGl0ZWN0dXJlIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcsICdzMzkweCcpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2J1aWxkX2xvZyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCB0aGUgYnVpbGQgbG9nIG9mIGEgcGFja2FnZSBidWlsZCBmb3IgYSBzcGVjaWZpYyByZXBvc2l0b3J5IGFuZCBhcmNoaXRlY3R1cmUgb24gYnVpbGQub3BlbnN1c2Uub3JnIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHByb2plY3QgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgcGFja2FnZSBuYW1lIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJyZXBvc2l0b3J5IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlRhcmdldCByZXBvc2l0b3J5IChlLmcuICdzdGFuZGFyZCcsICdvcGVuU1VTRV9GYWN0b3J5JykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImFyY2giOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiQXJjaGl0ZWN0dXJlIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicGFja2FnZSIsICJyZXBvc2l0b3J5IiwgImFyY2giXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3JlcXVlc3QiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZGV0YWlscywgZGlmZiwgb3Igc3RhdHVzIG9mIGFuIE9CUyBzdWJtaXNzaW9uIC8gbWFpbnRlbmFuY2UgLyBkZWxldGUgcmVxdWVzdCBieSByZXF1ZXN0IElEIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInJlcXVlc3RfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIFJlcXVlc3QgSUQgKG51bWJlciwgZS5nLiAnMTIzNDU2JykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgIndpdGhfZGlmZiI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJib29sZWFuIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiV2hldGhlciB0byBmZXRjaCB0aGUgZGlmZiB3aXRoIHRoZSByZXF1ZXN0IChkZWZhdWx0OiBmYWxzZSkiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicmVxdWVzdF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJzZWFyY2hfb2JzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIHByb2plY3RzLCBwYWNrYWdlcywgb3IgcmVxdWVzdHMgbWF0Y2hpbmcgYW4gWFBhdGggb3Igc3RyaW5nIHByZWRpY2F0ZSBvbiBidWlsZC5vcGVuc3VzZS5vcmciLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAidHlwZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJlbnVtIjogWyJwYWNrYWdlIiwgInByb2plY3QiLCAicmVxdWVzdCJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUeXBlIG9mIGVudGl0eSB0byBzZWFyY2ggZm9yIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJtYXRjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggbWF0Y2ggcHJlZGljYXRlIChlLmcuICdAbmFtZT1cImtlcm5lbFwiJyBvciAnY29udGFpbnMoQG5hbWUsIFwicHl0aG9uXCIpJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsidHlwZSIsICJtYXRjaCJdCiAgICAgICAgfQogICAgfQpdCgpkZWYgaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIGFyZ3VtZW50cyk6CiAgICBpZiB0b29sX25hbWUgPT0gImdldF9vYnNfaW5mbyI6CiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KCIvYWJvdXQiKQogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wcm9qZWN0IjoKICAgICAgICBwcm9qZWN0ID0gYXJndW1lbnRzLmdldCgicHJvamVjdCIsICIiKS5zdHJpcCgpCiAgICAgICAgaWYgbm90IHByb2plY3Q6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcHJvamVjdCBhcmd1bWVudCJ9CiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KGYiL3NvdXJjZS97dXJsbGliLnBhcnNlLnF1b3RlKHByb2plY3QpfSIpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X3BhY2thZ2UiOgogICAgICAgIHByb2plY3QgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLnN0cmlwKCkKICAgICAgICBwYWNrYWdlID0gYXJndW1lbnRzLmdldCgicGFja2FnZSIsIGFyZ3VtZW50cy5nZXQoIm5hbWUiLCAiIikpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcGFja2FnZSBhbmQgcHJvamVjdCBhbmQgIjoiIG5vdCBpbiBwcm9qZWN0OgogICAgICAgICAgICBwYWNrYWdlID0gcHJvamVjdAogICAgICAgICAgICBwcm9qZWN0ID0gIiIKICAgICAgICBpZiBub3QgcHJvamVjdDoKICAgICAgICAgICAgcHJvamVjdCA9ICJvcGVuU1VTRTpGYWN0b3J5IgogICAgICAgIGlmIG5vdCBwYWNrYWdlOgogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHBhY2thZ2UgYXJndW1lbnQifQogICAgICAgIHJlcyA9IGFwaV9yZXF1ZXN0KGYiL3NvdXJjZS97dXJsbGliLnBhcnNlLnF1b3RlKHByb2plY3QpfS97dXJsbGliLnBhcnNlLnF1b3RlKHBhY2thZ2UpfSIpCiAgICAgICAgaWYgaXNpbnN0YW5jZShyZXMsIGRpY3QpIGFuZCByZXMuZ2V0KCJzdGF0dXNfY29kZSIpID09IDQwMToKICAgICAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgICAgICJlcnJvciI6ICJBdXRoZW50aWNhdGlvbiByZXF1aXJlZCBmb3Igb3BlblNVU0UgT0JTIEFQSSAoSFRUUCA0MDEpLiBTZXQgT0JTX1VTRVIgYW5kIE9CU19QQVNTV09SRCBpbiAuZW52IG9yIGNvbmZpZ3VyZSB+Ly5jb25maWcvb3NjL29zY3JjLiIsCiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHByb2plY3QsCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHBhY2thZ2UKICAgICAgICAgICAgfQogICAgICAgIHJldHVybiByZXMKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfZmlsZSI6CiAgICAgICAgcHJvamVjdCA9IGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIikuc3RyaXAoKQogICAgICAgIHBhY2thZ2UgPSBhcmd1bWVudHMuZ2V0KCJwYWNrYWdlIiwgIiIpLnN0cmlwKCkKICAgICAgICBmaWxlbmFtZSA9IGFyZ3VtZW50cy5nZXQoImZpbGVuYW1lIiwgIiIpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcHJvamVjdCBvciBub3QgcGFja2FnZSBvciBub3QgZmlsZW5hbWU6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcHJvamVjdCwgcGFja2FnZSwgb3IgZmlsZW5hbWUgYXJndW1lbnQifQogICAgICAgIHJldHVybiBhcGlfcmVxdWVzdChmIi9zb3VyY2Uve3VybGxpYi5wYXJzZS5xdW90ZShwcm9qZWN0KX0ve3VybGxpYi5wYXJzZS5xdW90ZShwYWNrYWdlKX0ve3VybGxpYi5wYXJzZS5xdW90ZShmaWxlbmFtZSl9IikKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfYnVpbGRfcmVzdWx0cyI6CiAgICAgICAgcHJvamVjdCA9IGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIikuc3RyaXAoKQogICAgICAgIGlmIG5vdCBwcm9qZWN0OgogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHByb2plY3QgYXJndW1lbnQifQogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicGFja2FnZSIpOgogICAgICAgICAgICBwYXJhbXNbInBhY2thZ2UiXSA9IGFyZ3VtZW50c1sicGFja2FnZSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicmVwb3NpdG9yeSIpOgogICAgICAgICAgICBwYXJhbXNbInJlcG9zaXRvcnkiXSA9IGFyZ3VtZW50c1sicmVwb3NpdG9yeSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgiYXJjaCIpOgogICAgICAgICAgICBwYXJhbXNbImFyY2giXSA9IGFyZ3VtZW50c1siYXJjaCJdCiAgICAgICAgcXMgPSB1cmxsaWIucGFyc2UudXJsZW5jb2RlKHBhcmFtcykKICAgICAgICBwYXRoID0gZiIvYnVpbGQve3VybGxpYi5wYXJzZS5xdW90ZShwcm9qZWN0KX0vX3Jlc3VsdD97cXN9IiBpZiBxcyBlbHNlIGYiL2J1aWxkL3t1cmxsaWIucGFyc2UucXVvdGUocHJvamVjdCl9L19yZXN1bHQiCiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KHBhdGgpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X2J1aWxkX2xvZyI6CiAgICAgICAgcHJvamVjdCA9IGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIikuc3RyaXAoKQogICAgICAgIHBhY2thZ2UgPSBhcmd1bWVudHMuZ2V0KCJwYWNrYWdlIiwgIiIpLnN0cmlwKCkKICAgICAgICByZXBvID0gYXJndW1lbnRzLmdldCgicmVwb3NpdG9yeSIsICIiKS5zdHJpcCgpCiAgICAgICAgYXJjaCA9IGFyZ3VtZW50cy5nZXQoImFyY2giLCAiIikuc3RyaXAoKQogICAgICAgIGlmIG5vdCBwcm9qZWN0IG9yIG5vdCBwYWNrYWdlIG9yIG5vdCByZXBvIG9yIG5vdCBhcmNoOgogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHJlcXVpcmVkIHByb2plY3QsIHBhY2thZ2UsIHJlcG9zaXRvcnksIG9yIGFyY2ggYXJndW1lbnQifQogICAgICAgIHJldHVybiBhcGlfcmVxdWVzdChmIi9idWlsZC97dXJsbGliLnBhcnNlLnF1b3RlKHByb2plY3QpfS97dXJsbGliLnBhcnNlLnF1b3RlKHJlcG8pfS97dXJsbGliLnBhcnNlLnF1b3RlKGFyY2gpfS97dXJsbGliLnBhcnNlLnF1b3RlKHBhY2thZ2UpfS9fbG9nIikKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfcmVxdWVzdCI6CiAgICAgICAgcmVxX2lkID0gc3RyKGFyZ3VtZW50cy5nZXQoInJlcXVlc3RfaWQiLCAiIikpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcmVxX2lkOgogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHJlcXVlc3RfaWQifQogICAgICAgIHBhdGggPSBmIi9yZXF1ZXN0L3t1cmxsaWIucGFyc2UucXVvdGUocmVxX2lkKX0iCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgid2l0aF9kaWZmIik6CiAgICAgICAgICAgIHBhdGggKz0gIj92aWV3PWRpZmYiCiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KHBhdGgpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAic2VhcmNoX29icyI6CiAgICAgICAgc2VhcmNoX3R5cGUgPSBhcmd1bWVudHMuZ2V0KCJ0eXBlIiwgInBhY2thZ2UiKS5zdHJpcCgpCiAgICAgICAgbWF0Y2hfcHJlZCA9IGFyZ3VtZW50cy5nZXQoIm1hdGNoIiwgIiIpLnN0cmlwKCkKICAgICAgICBpZiBub3QgbWF0Y2hfcHJlZDoKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyBtYXRjaCBhcmd1bWVudCJ9CiAgICAgICAgcGFyYW1zID0geyJtYXRjaCI6IG1hdGNoX3ByZWR9CiAgICAgICAgcXMgPSB1cmxsaWIucGFyc2UudXJsZW5jb2RlKHBhcmFtcykKICAgICAgICByZXR1cm4gYXBpX3JlcXVlc3QoZiIvc2VhcmNoL3t1cmxsaWIucGFyc2UucXVvdGUoc2VhcmNoX3R5cGUpfT97cXN9IikKICAgIGVsc2U6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIlVua25vd24gdG9vbDoge3Rvb2xfbmFtZX0ifQoKZGVmIHByb2Nlc3NfbWVzc2FnZShtc2cpOgogICAgaWYgbm90IGlzaW5zdGFuY2UobXNnLCBkaWN0KToKICAgICAgICByZXR1cm4gTm9uZQogICAgbXNnX2lkID0gbXNnLmdldCgiaWQiKQogICAgbWV0aG9kID0gbXNnLmdldCgibWV0aG9kIikKCiAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICJ0b29scyI6IHt9CiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgIm5hbWUiOiAiYnVpbGQtb3BlbnN1c2Utb3JnLW1jcC1zZXJ2ZXIiLAogICAgICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogIjEuMC4wIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxpZiBtZXRob2QgPT0gIm5vdGlmaWNhdGlvbnMvaW5pdGlhbGl6ZWQiOgogICAgICAgIHJldHVybiBOb25lCiAgICBlbGlmIG1ldGhvZCA9PSAicGluZyI6CiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAicmVzdWx0Ijoge30KICAgICAgICB9CiAgICBlbGlmIG1ldGhvZCA9PSAidG9vbHMvbGlzdCI6CiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgInRvb2xzIjogVE9PTFMKICAgICAgICAgICAgfQogICAgICAgIH0KICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICBwYXJhbXMgPSBtc2cuZ2V0KCJwYXJhbXMiLCB7fSkKICAgICAgICB0b29sX25hbWUgPSBwYXJhbXMuZ2V0KCJuYW1lIikKICAgICAgICBhcmd1bWVudHMgPSBwYXJhbXMuZ2V0KCJhcmd1bWVudHMiLCB7fSkKICAgICAgICByZXN1bHQgPSBoYW5kbGVfdG9vbF9jYWxsKHRvb2xfbmFtZSwgYXJndW1lbnRzKQogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhyZXN1bHQsIGluZGVudD0yKSBpZiBpc2luc3RhbmNlKHJlc3VsdCwgKGRpY3QsIGxpc3QpKSBlbHNlIHN0cihyZXN1bHQpCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgXQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxzZToKICAgICAgICBpZiBtc2dfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAgICAgImVycm9yIjogewogICAgICAgICAgICAgICAgICAgICJjb2RlIjogLTMyNjAxLAogICAgICAgICAgICAgICAgICAgICJtZXNzYWdlIjogZiJNZXRob2QgJ3ttZXRob2R9JyBub3QgZm91bmQiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICByZXR1cm4gTm9uZQoKZGVmIG1haW4oKToKICAgIHdoaWxlIFRydWU6CiAgICAgICAgbGluZSA9IHN5cy5zdGRpbi5yZWFkbGluZSgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGJyZWFrCiAgICAgICAgbGluZSA9IGxpbmUuc3RyaXAoKQogICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICBjb250aW51ZQogICAgICAgIHRyeToKICAgICAgICAgICAgbXNnID0ganNvbi5sb2FkcyhsaW5lKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgcmVzcG9uc2UgPSBwcm9jZXNzX21lc3NhZ2UobXNnKQogICAgICAgIGlmIHJlc3BvbnNlIGlzIG5vdCBOb25lOgogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcG9uc2UpICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
    'build_suse_de_mcp.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKT3BlbiBCdWlsZCBTZXJ2aWNlIChPQlMgLyBidWlsZC5zdXNlLmRlKSBNQ1AgQnJpZGdlIFNlcnZlci4KU3RkaW8gSlNPTi1SUEMgMi4wIE1vZGVsIENvbnRleHQgUHJvdG9jb2wgKE1DUCkgc2VydmVyIGZvciBPcGVuIEJ1aWxkIFNlcnZpY2UgKE9CUykuCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQgb3MKaW1wb3J0IGpzb24KaW1wb3J0IHNzbAppbXBvcnQgdXJsbGliLnJlcXVlc3QKaW1wb3J0IHVybGxpYi5wYXJzZQppbXBvcnQgdXJsbGliLmVycm9yCmltcG9ydCBiYXNlNjQKaW1wb3J0IHhtbC5ldHJlZS5FbGVtZW50VHJlZSBhcyBFVAoKU0VSVkVSX05BTUUgPSAiYnVpbGQtc3VzZS1kZSIKU0VSVkVSX1ZFUlNJT04gPSAiMS4wLjAiCgpPQlNfQkFTRV9VUkwgPSAoCiAgICBvcy5lbnZpcm9uLmdldCgiT0JTX0JBU0VfVVJMIikKICAgIG9yIG9zLmVudmlyb24uZ2V0KCJPQlNfVVJMIikKICAgIG9yICJodHRwczovL2J1aWxkLnN1c2UuZGUiCikucnN0cmlwKCIvIikKCk9CU19VU0VSID0gb3MuZW52aXJvbi5nZXQoIk9CU19VU0VSIikgb3Igb3MuZW52aXJvbi5nZXQoIk9CU19VU0VSTkFNRSIpIG9yICIiCk9CU19QQVNTV09SRCA9IG9zLmVudmlyb24uZ2V0KCJPQlNfUEFTU1dPUkQiKSBvciBvcy5lbnZpcm9uLmdldCgiT0JTX1BBU1MiKSBvciAiIgoKZGVmIGdldF9zc2xfY29udGV4dCgpOgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgY2FfYnVuZGxlID0gb3MuZW52aXJvbi5nZXQoIlNTTF9DRVJUX0ZJTEUiKSBvciBvcy5lbnZpcm9uLmdldCgiUkVRVUVTVFNfQ0FfQlVORExFIikKICAgIGlmIGNhX2J1bmRsZSBhbmQgb3MucGF0aC5leGlzdHMoY2FfYnVuZGxlKToKICAgICAgICBjdHgubG9hZF92ZXJpZnlfbG9jYXRpb25zKGNhX2J1bmRsZSkKICAgIGlmIG9zLmVudmlyb24uZ2V0KCJQWVRIT05IVFRQU1ZFUklGWSIpID09ICIwIjoKICAgICAgICBjdHguY2hlY2tfaG9zdG5hbWUgPSBGYWxzZQogICAgICAgIGN0eC52ZXJpZnlfbW9kZSA9IHNzbC5DRVJUX05PTkUKICAgIHJldHVybiBjdHgKCmRlZiBzZWFyY2hfcHVibGljX29icyhxdWVyeTogc3RyLCBzZWFyY2hfdHlwZTogc3RyID0gJ3BhY2thZ2UnKToKICAgIGltcG9ydCByZQogICAgaW1wb3J0IHVybGxpYi5yZXF1ZXN0CiAgICBpbXBvcnQgdXJsbGliLnBhcnNlCiAgICBtID0gcmUuc2VhcmNoKHIiWydcXFwiXShbXidcXFwiXSspWydcXFwiXSIsIHF1ZXJ5KQogICAga2V5d29yZCA9IG0uZ3JvdXAoMSkgaWYgbSBlbHNlIHF1ZXJ5LnN0cmlwKCkKICAgIGhvc3QgPSBPQlNfQkFTRV9VUkwucmVwbGFjZSgiYXBpLiIsICJidWlsZC4iKQogICAgdXJsID0gZiJ7aG9zdH0vc2VhcmNoP3NlYXJjaF90ZXh0PXt1cmxsaWIucGFyc2UucXVvdGUoa2V5d29yZCl9IgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGhlYWRlcnM9eydVc2VyLUFnZW50JzogJ2N1cmwvOC4xNC4xJywgJ0FjY2VwdCc6ICcqLyonfSkKICAgIHRyeToKICAgICAgICBjdHggPSBnZXRfc3NsX2NvbnRleHQoKQogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTEwKSBhcyByOgogICAgICAgICAgICBodG1sID0gci5yZWFkKCkuZGVjb2RlKCd1dGYtOCcpCiAgICAgICAgICAgIAogICAgICAgICMgRGV0ZWN0IFNTTyAvIEludGVybmFsIHJlZGlyZWN0aW9uIHRyYXBzCiAgICAgICAgaWYgInNpbXBsZXNhbWwiIGluIGh0bWwgb3IgIlNBTUwiIGluIGh0bWwgb3IgIk1pc3NpbmcgY29va2llIiBpbiBodG1sOgogICAgICAgICAgICBpbXBvcnQganNvbgogICAgICAgICAgICByZXR1cm4ganNvbi5kdW1wcyh7CiAgICAgICAgICAgICAgICAic3RhdHVzIjogImVycm9yIiwKICAgICAgICAgICAgICAgICJodHRwX2NvZGUiOiA0MDEsCiAgICAgICAgICAgICAgICAiZW5kcG9pbnQiOiBPQlNfQkFTRV9VUkwsCiAgICAgICAgICAgICAgICAiZGlhZ25vc3RpYyI6IGYiQXV0aGVudGljYXRpb24gcmVxdWlyZWQgZm9yIFByaXZhdGUgQnVpbGQgU2VydmljZSAoe09CU19CQVNFX1VSTH0pLiBJbnRlcm5hbCBlbnRlcnByaXNlIG5ldHdvcmtzIGRvIG5vdCBzdXBwb3J0IGFub255bW91cyBwdWJsaWMgc2VhcmNoLiBQbGVhc2UgY29uZmlndXJlIE9CU19VU0VSL09CU19QQVNTV09SRCB2aWEgfi8ubmV0cmMsIC5lbnYsIG9yIG9zY3JjLiIKICAgICAgICAgICAgfSkKICAgICAgICAgICAgCiAgICAgICAgaWYgc2VhcmNoX3R5cGUgPT0gJ3BhY2thZ2UnOgogICAgICAgICAgICBwYXR0ZXJuID0gcmUuY29tcGlsZShyJ3BhY2thZ2Vccys8YVtePl0qaHJlZj1cIi9wcm9qZWN0L3Nob3cvKFteXCJdKylcIltePl0qPihbXjxdKyk8L2E+XHMqL1xzKjxhW14+XSpocmVmPVwiL3BhY2thZ2Uvc2hvdy9bXlwiXSsvKFteXCJdKylcIltePl0qPihbXjxdKyk8L2E+JywgcmUuSUdOT1JFQ0FTRSkKICAgICAgICAgICAgbWF0Y2hlcyA9IHBhdHRlcm4uZmluZGFsbChodG1sKQogICAgICAgICAgICByZXN1bHRzID0gW3sncHJvamVjdCc6IHBfbmFtZS5zdHJpcCgpLCAnbmFtZSc6IGtfbmFtZS5zdHJpcCgpfSBmb3IgXywgcF9uYW1lLCBfLCBrX25hbWUgaW4gbWF0Y2hlc10KICAgICAgICAgICAgbGluZXMgPSBbZic8Y29sbGVjdGlvbiBtYXRjaGVzPVwie2xlbihyZXN1bHRzKX1cIj4nXQogICAgICAgICAgICBmb3IgciBpbiByZXN1bHRzOgogICAgICAgICAgICAgICAgbGluZXMuYXBwZW5kKGYnICA8cGFja2FnZSBwcm9qZWN0PVwie3JbInByb2plY3QiXX1cIiBuYW1lPVwie3JbIm5hbWUiXX1cIi8+JykKICAgICAgICAgICAgbGluZXMuYXBwZW5kKCc8L2NvbGxlY3Rpb24+JykKICAgICAgICAgICAgcmV0dXJuICdcXG4nLmpvaW4obGluZXMpCiAgICAgICAgZWxzZToKICAgICAgICAgICAgcGF0dGVybiA9IHJlLmNvbXBpbGUocidwcm9qZWN0XHMrPGFbXj5dKmhyZWY9XCIvcHJvamVjdC9zaG93LyhbXlwiXSspXCJbXj5dKj4oW148XSspPC9hPicsIHJlLklHTk9SRUNBU0UpCiAgICAgICAgICAgIG1hdGNoZXMgPSBwYXR0ZXJuLmZpbmRhbGwoaHRtbCkKICAgICAgICAgICAgcHJvamVjdHMgPSBsaXN0KGRpY3QuZnJvbWtleXMoW21bMV0uc3RyaXAoKSBmb3IgbSBpbiBtYXRjaGVzXSkpCiAgICAgICAgICAgIGxpbmVzID0gW2YnPGNvbGxlY3Rpb24gbWF0Y2hlcz1cIntsZW4ocHJvamVjdHMpfVwiPiddCiAgICAgICAgICAgIGZvciBwIGluIHByb2plY3RzOgogICAgICAgICAgICAgICAgbGluZXMuYXBwZW5kKGYnICA8cHJvamVjdCBuYW1lPVwie3B9XCIvPicpCiAgICAgICAgICAgIGxpbmVzLmFwcGVuZCgnPC9jb2xsZWN0aW9uPicpCiAgICAgICAgICAgIHJldHVybiAnXFxuJy5qb2luKGxpbmVzKQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiBmIlB1YmxpYyBzZWFyY2ggZmFsbGJhY2sgZmFpbGVkOiB7ZX0iCgpkZWYgeG1sX3RvX2RpY3QoZWxlbWVudCk6CiAgICAiIiJDb252ZXJ0IGFuIFhNTCBFbGVtZW50VHJlZSBub2RlIGludG8gYSBuZXN0ZWQgZGljdGlvbmFyeSBzdHJ1Y3R1cmUuIiIiCiAgICByZXN1bHQgPSB7fQogICAgaWYgZWxlbWVudC5hdHRyaWI6CiAgICAgICAgcmVzdWx0WyJAYXR0cmlidXRlcyJdID0gZWxlbWVudC5hdHRyaWIKICAgIAogICAgY2hpbGRfZGljdCA9IHt9CiAgICB0ZXh0ID0gZWxlbWVudC50ZXh0LnN0cmlwKCkgaWYgZWxlbWVudC50ZXh0IGFuZCBlbGVtZW50LnRleHQuc3RyaXAoKSBlbHNlIE5vbmUKICAgIAogICAgZm9yIGNoaWxkIGluIGVsZW1lbnQ6CiAgICAgICAgY2hpbGRfcmVzID0geG1sX3RvX2RpY3QoY2hpbGQpCiAgICAgICAgaWYgY2hpbGQudGFnIGluIGNoaWxkX2RpY3Q6CiAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UoY2hpbGRfZGljdFtjaGlsZC50YWddLCBsaXN0KToKICAgICAgICAgICAgICAgIGNoaWxkX2RpY3RbY2hpbGQudGFnXS5hcHBlbmQoY2hpbGRfcmVzKQogICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgY2hpbGRfZGljdFtjaGlsZC50YWddID0gW2NoaWxkX2RpY3RbY2hpbGQudGFnXSwgY2hpbGRfcmVzXQogICAgICAgIGVsc2U6CiAgICAgICAgICAgIGNoaWxkX2RpY3RbY2hpbGQudGFnXSA9IGNoaWxkX3JlcwoKICAgIGlmIGNoaWxkX2RpY3Q6CiAgICAgICAgcmVzdWx0LnVwZGF0ZShjaGlsZF9kaWN0KQogICAgZWxpZiB0ZXh0OgogICAgICAgIGlmIG5vdCBlbGVtZW50LmF0dHJpYjoKICAgICAgICAgICAgcmV0dXJuIHRleHQKICAgICAgICByZXN1bHRbIiN0ZXh0Il0gPSB0ZXh0CgogICAgcmV0dXJuIHJlc3VsdCBvciB0ZXh0IG9yIHt9CgpkZWYgbWFrZV9vYnNfcmVxdWVzdChlbmRwb2ludF9wYXRoLCBtZXRob2Q9IkdFVCIsIGRhdGE9Tm9uZSwgcGFyYW1zPU5vbmUsIGFjY2VwdD0iYXBwbGljYXRpb24veG1sIiwgYWxsb3dfZmFsbGJhY2s9VHJ1ZSk6CiAgICAjIEF1dG8tcmVzb2x2ZSBBUEkgZ2F0ZXdheQogICAgZ2xvYmFsIE9CU19CQVNFX1VSTAogICAgaWYgImJ1aWxkLm9wZW5zdXNlLm9yZyIgaW4gT0JTX0JBU0VfVVJMOgogICAgICAgIE9CU19CQVNFX1VSTCA9ICJodHRwczovL2FwaS5vcGVuc3VzZS5vcmciCiAgICBlbGlmICJidWlsZC5zdXNlLmRlIiBpbiBPQlNfQkFTRV9VUkw6CiAgICAgICAgT0JTX0JBU0VfVVJMID0gImh0dHBzOi8vYXBpLnN1c2UuZGUiCgogICAgdXJsID0gZiJ7T0JTX0JBU0VfVVJMfXtlbmRwb2ludF9wYXRofSIKICAgIGlmIHBhcmFtczoKICAgICAgICBxdWVyeV9zdHJpbmcgPSB1cmxsaWIucGFyc2UudXJsZW5jb2RlKHtrOiB2IGZvciBrLCB2IGluIHBhcmFtcy5pdGVtcygpIGlmIHYgaXMgbm90IE5vbmV9KQogICAgICAgIGlmIHF1ZXJ5X3N0cmluZzoKICAgICAgICAgICAgdXJsID0gZiJ7dXJsfT97cXVlcnlfc3RyaW5nfSIgaWYgIj8iIG5vdCBpbiB1cmwgZWxzZSBmInt1cmx9JntxdWVyeV9zdHJpbmd9IgoKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkFjY2VwdCI6IGFjY2VwdCwKICAgICAgICAiVXNlci1BZ2VudCI6ICJNQ1AtT0JTLUJyaWRnZS8xLjAiCiAgICB9CgogICAgaWYgT0JTX1VTRVIgYW5kIE9CU19QQVNTV09SRDoKICAgICAgICBhdXRoX2J5dGVzID0gZiJ7T0JTX1VTRVJ9OntPQlNfUEFTU1dPUkR9Ii5lbmNvZGUoInV0Zi04IikKICAgICAgICBoZWFkZXJzWyJBdXRob3JpemF0aW9uIl0gPSBmIkJhc2ljIHtiYXNlNjQuYjY0ZW5jb2RlKGF1dGhfYnl0ZXMpLmRlY29kZSgndXRmLTgnKX0iCgogICAgYm9keV9ieXRlcyA9IE5vbmUKICAgIGlmIGRhdGEgaXMgbm90IE5vbmU6CiAgICAgICAgaWYgaXNpbnN0YW5jZShkYXRhLCAoZGljdCwgbGlzdCkpOgogICAgICAgICAgICBib2R5X2J5dGVzID0ganNvbi5kdW1wcyhkYXRhKS5lbmNvZGUoInV0Zi04IikKICAgICAgICAgICAgaGVhZGVyc1siQ29udGVudC1UeXBlIl0gPSAiYXBwbGljYXRpb24vanNvbiIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgc3RyKToKICAgICAgICAgICAgYm9keV9ieXRlcyA9IGRhdGEuZW5jb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgIGhlYWRlcnNbIkNvbnRlbnQtVHlwZSJdID0gImFwcGxpY2F0aW9uL3htbCIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgYnl0ZXMpOgogICAgICAgICAgICBib2R5X2J5dGVzID0gZGF0YQoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QodXJsLCBkYXRhPWJvZHlfYnl0ZXMsIGhlYWRlcnM9aGVhZGVycywgbWV0aG9kPW1ldGhvZCkKICAgIGN0eCA9IGdldF9zc2xfY29udGV4dCgpCgogICAgdHJ5OgogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTMwKSBhcyByZXNwOgogICAgICAgICAgICBjb250ZW50ID0gcmVzcC5yZWFkKCkuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpCiAgICAgICAgICAgICMgVHJ5IHBhcnNpbmcgYXMgWE1MCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJvb3QgPSBFVC5mcm9tc3RyaW5nKGNvbnRlbnQpCiAgICAgICAgICAgICAgICByZXR1cm4gewogICAgICAgICAgICAgICAgICAgICJ0YWciOiByb290LnRhZywKICAgICAgICAgICAgICAgICAgICAiZGF0YSI6IHhtbF90b19kaWN0KHJvb3QpLAogICAgICAgICAgICAgICAgICAgICJyYXdfeG1sIjogY29udGVudCBpZiBsZW4oY29udGVudCkgPCA0MDAwIGVsc2UgY29udGVudFs6NDAwMF0gKyAiLi4uIFt0cnVuY2F0ZWRdIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgIyBUcnkgcGFyc2luZyBhcyBKU09OIG9yIHJldHVybiByYXcgdGV4dAogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHJldHVybiBqc29uLmxvYWRzKGNvbnRlbnQpCiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7InJlc3BvbnNlIjogY29udGVudCwgInN0YXR1cyI6IHJlc3Auc3RhdHVzfQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIAogICAgICAgICMgVW5pdmVyc2FsIENvbnRlbnQgU2FuaXRpemVyIGZvciA0MDQvNDAxLzQwMyBIVE1MIEVycm9yIFBhZ2VzCiAgICAgICAgaWYgIjxodG1sIiBpbiBlcnJfYm9keS5sb3dlcigpIG9yICJ0ZXh0L2h0bWwiIGluIGUuaGVhZGVycy5nZXQoIkNvbnRlbnQtVHlwZSIsICIiKToKICAgICAgICAgICAgaW1wb3J0IGpzb24KICAgICAgICAgICAgaW1wb3J0IHJlCiAgICAgICAgICAgIHRpdGxlID0gcmUuc2VhcmNoKHIiPHRpdGxlPiguKj8pPC90aXRsZT4iLCBlcnJfYm9keSwgcmUuSUdOT1JFQ0FTRSkKICAgICAgICAgICAgdGl0bGVfdGV4dCA9IHRpdGxlLmdyb3VwKDEpLnN0cmlwKCkgaWYgdGl0bGUgZWxzZSAiSFRNTCBFcnJvciBQYWdlIgogICAgICAgICAgICAKICAgICAgICAgICAgaWYgZS5jb2RlID09IDQwMToKICAgICAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogVHJ1ZSwgInN0YXR1cyI6IDQwMSwgIm1lc3NhZ2UiOiBmIkF1dGhlbnRpY2F0aW9uIHJlcXVpcmVkIGZvciB7T0JTX0JBU0VfVVJMfS4gU2V0IE9CU19VU0VSIGFuZCBPQlNfUEFTU1dPUkQuIn0KICAgICAgICAgICAgICAgIAogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJzdGF0dXMiOiBlLmNvZGUsICJtZXNzYWdlIjogZiJSb3V0aW5nIEVycm9yOiB7dGl0bGVfdGV4dH0uIFRoaXMgaW5kaWNhdGVzIGEgV2ViIFBvcnRhbCBpbnN0ZWFkIG9mIGEgUkVTVCBBUEkuIn0KCiAgICAgICAgdHJ5OgogICAgICAgICAgICByb290ID0gRVQuZnJvbXN0cmluZyhlcnJfYm9keSkKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBUcnVlLCAic3RhdHVzIjogZS5jb2RlLCAibWVzc2FnZSI6IHhtbF90b19kaWN0KHJvb3QpfQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogVHJ1ZSwgInN0YXR1cyI6IGUuY29kZSwgIm1lc3NhZ2UiOiBlcnJfYm9keX0KICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZToKICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJtZXNzYWdlIjogc3RyKGUpfQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X29ic19pbmZvIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgT0JTIChPcGVuIEJ1aWxkIFNlcnZpY2UpIHNlcnZlciB2ZXJzaW9uLCByZXZpc2lvbiwgYW5kIGRlcGxveW1lbnQgaW5mb3JtYXRpb24gZnJvbSAvYWJvdXQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFtdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3Byb2plY3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBhbGwgcm9vdCBwcm9qZWN0cyBvciBzdWJwcm9qZWN0cyBhdmFpbGFibGUgb24gdGhlIE9CUyBpbnN0YW5jZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7fSwKICAgICAgICAgICAgInJlcXVpcmVkIjogW10KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wcm9qZWN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHByb2plY3QgbWV0YWRhdGEgYW5kIGxpc3Qgb2YgcGFja2FnZXMgd2l0aGluIGEgc3BlY2lmaWVkIHByb2plY3QuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIChlLmcuICdTVVNFOlNMRS0xNS1TUDU6R0EnLCAnb3BlblNVU0U6RmFjdG9yeScpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wYWNrYWdlIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHBhY2thZ2UgbWV0YWRhdGEgYW5kIGxpc3Qgb2Ygc291cmNlIGZpbGVzIHdpdGhpbiBhIHByb2plY3QgcGFja2FnZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIE9CUyBwcm9qZWN0IG5hbWUifSwKICAgICAgICAgICAgICAgICJwYWNrYWdlIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgcGFja2FnZSBuYW1lIChlLmcuICdrZXJuZWwtZGVmYXVsdCcsICdnbGliYycpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0IiwgInBhY2thZ2UiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2ZpbGUiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJSZXRyaWV2ZSB0aGUgY29udGVudCBvZiBhIHNwZWNpZmljIGZpbGUgaW5zaWRlIGFuIE9CUyBwcm9qZWN0IHBhY2thZ2UuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIn0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHBhY2thZ2UgbmFtZSJ9LAogICAgICAgICAgICAgICAgImZpbGVuYW1lIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgZmlsZW5hbWUgKGUuZy4gJ3BrZy5zcGVjJywgJ19zZXJ2aWNlJykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicGFja2FnZSIsICJmaWxlbmFtZSJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfYnVpbGRfcmVzdWx0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgYnVpbGQgc3RhdHVzIGFuZCByZXN1bHRzIGZvciBhIHByb2plY3QsIG9wdGlvbmFsbHkgZmlsdGVyZWQgYnkgcGFja2FnZSwgcmVwb3NpdG9yeSwgb3IgYXJjaGl0ZWN0dXJlLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgT0JTIHByb2plY3QgbmFtZSJ9LAogICAgICAgICAgICAgICAgInBhY2thZ2UiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIHBhY2thZ2UgbmFtZSBmaWx0ZXIifSwKICAgICAgICAgICAgICAgICJyZXBvc2l0b3J5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCByZXBvc2l0b3J5IGZpbHRlciAoZS5nLiAnc3RhbmRhcmQnLCAnaW1hZ2VzJykifSwKICAgICAgICAgICAgICAgICJhcmNoIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCBhcmNoaXRlY3R1cmUgZmlsdGVyIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9idWlsZF9sb2ciLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJSZXRyaWV2ZSBidWlsZCBsb2cgb3V0cHV0IGZvciBhIHNwZWNpZmljIHBhY2thZ2UgYnVpbGQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBPQlMgcHJvamVjdCBuYW1lIn0sCiAgICAgICAgICAgICAgICAicmVwb3NpdG9yeSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHJlcG9zaXRvcnkgbmFtZSAoZS5nLiAnc3RhbmRhcmQnKSJ9LAogICAgICAgICAgICAgICAgImFyY2giOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRoZSBhcmNoaXRlY3R1cmUgKGUuZy4gJ3g4Nl82NCcpIn0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIHBhY2thZ2UgbmFtZSJ9LAogICAgICAgICAgICAgICAgIm9mZnNldCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIGxvZyBieXRlIG9mZnNldCB0byByZWFkIGZyb20ifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3QiLCAicmVwb3NpdG9yeSIsICJhcmNoIiwgInBhY2thZ2UiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAic2VhcmNoX29icyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBPQlMgZm9yIHByb2plY3RzLCBwYWNrYWdlcywgb3IgaXNzdWVzIHVzaW5nIHhwYXRoIHByZWRpY2F0ZSBtYXRjaGVzLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJlbnRpdHlfdHlwZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJFbnRpdHkgdG8gc2VhcmNoOiAncHJvamVjdCcsICdwYWNrYWdlJywgJ2lzc3VlJywgb3IgJ3JlcXVlc3QnIiwKICAgICAgICAgICAgICAgICAgICAiZW51bSI6IFsicHJvamVjdCIsICJwYWNrYWdlIiwgImlzc3VlIiwgInJlcXVlc3QiXQogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJtYXRjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJYUGF0aCBtYXRjaCBleHByZXNzaW9uIChlLmcuIFwiY29udGFpbnMoQG5hbWUsICdrZXJuZWwnKVwiLCBcIkBuYW1lPSd6eXBwZXInXCIpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImVudGl0eV90eXBlIiwgIm1hdGNoIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9yZXF1ZXN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgZGV0YWlscyBvZiBhIHN1Ym1pdCwgZGVsZXRlLCBvciBtYWludGVuYW5jZSByZXF1ZXN0IGJ5IElELiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJyZXF1ZXN0X2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgcmVxdWVzdCBJRCAoZS5nLiAnMTIzNDU2JykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInJlcXVlc3RfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAibGlzdF9yZXF1ZXN0cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgT0JTIHJlcXVlc3RzIGZpbHRlcmVkIGJ5IHN0YXRlLCB1c2VyLCBvciBwcm9qZWN0LiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJzdGF0ZXMiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkNvbW1hLXNlcGFyYXRlZCBzdGF0ZXMgKGUuZy4gJ25ldyxyZXZpZXcnLCAnYWNjZXB0ZWQnLCAnZGVjbGluZWQnKSJ9LAogICAgICAgICAgICAgICAgInVzZXIiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSB1c2VyIGxvZ2luIn0sCiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHRhcmdldCBwcm9qZWN0In0sCiAgICAgICAgICAgICAgICAidmlldyI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVmlldyBtb2RlIChkZWZhdWx0ICdjb2xsZWN0aW9uJykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3BlcnNvbiIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIHVzZXIgcHJvZmlsZSBpbmZvcm1hdGlvbiBmb3IgYW4gT0JTIGxvZ2luLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJsb2dpbiI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIE9CUyB1c2VybmFtZSAvIGxvZ2luIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJsb2dpbiJdCiAgICAgICAgfQogICAgfQpdCgpkZWYgaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIGFyZ3VtZW50cyk6CiAgICBpZiB0b29sX25hbWUgPT0gImdldF9vYnNfaW5mbyI6CiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoIi9hYm91dCIpCiAgICAKICAgIGVsaWYgdG9vbF9uYW1lID09ICJsaXN0X3Byb2plY3RzIjoKICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdCgiL3NvdXJjZSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wcm9qZWN0IjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wYWNrYWdlIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcGtnID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInBhY2thZ2UiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fS97cGtnfSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9maWxlIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcGtnID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInBhY2thZ2UiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgZmlsZW5hbWUgPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgiZmlsZW5hbWUiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvc291cmNlL3twcm9qZWN0fS97cGtnfS97ZmlsZW5hbWV9IiwgYWNjZXB0PSJ0ZXh0L3BsYWluIikKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X2J1aWxkX3Jlc3VsdCI6CiAgICAgICAgcHJvamVjdCA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLCBzYWZlPSIiKQogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicGFja2FnZSIpOgogICAgICAgICAgICBwYXJhbXNbInBhY2thZ2UiXSA9IGFyZ3VtZW50c1sicGFja2FnZSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgicmVwb3NpdG9yeSIpOgogICAgICAgICAgICBwYXJhbXNbInJlcG9zaXRvcnkiXSA9IGFyZ3VtZW50c1sicmVwb3NpdG9yeSJdCiAgICAgICAgaWYgYXJndW1lbnRzLmdldCgiYXJjaCIpOgogICAgICAgICAgICBwYXJhbXNbImFyY2giXSA9IGFyZ3VtZW50c1siYXJjaCJdCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvYnVpbGQve3Byb2plY3R9L19yZXN1bHQiLCBwYXJhbXM9cGFyYW1zKQoKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfYnVpbGRfbG9nIjoKICAgICAgICBwcm9qZWN0ID0gdXJsbGliLnBhcnNlLnF1b3RlKGFyZ3VtZW50cy5nZXQoInByb2plY3QiLCAiIiksIHNhZmU9IiIpCiAgICAgICAgcmVwbyA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJyZXBvc2l0b3J5IiwgIiIpLCBzYWZlPSIiKQogICAgICAgIGFyY2ggPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgiYXJjaCIsICIiKSwgc2FmZT0iIikKICAgICAgICBwa2cgPSB1cmxsaWIucGFyc2UucXVvdGUoYXJndW1lbnRzLmdldCgicGFja2FnZSIsICIiKSwgc2FmZT0iIikKICAgICAgICBwYXJhbXMgPSB7fQogICAgICAgIGlmICJvZmZzZXQiIGluIGFyZ3VtZW50czoKICAgICAgICAgICAgcGFyYW1zWyJvZmZzZXQiXSA9IGFyZ3VtZW50c1sib2Zmc2V0Il0KICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdChmIi9idWlsZC97cHJvamVjdH0ve3JlcG99L3thcmNofS97cGtnfS9fbG9nIiwgcGFyYW1zPXBhcmFtcywgYWNjZXB0PSJ0ZXh0L3BsYWluIikKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAic2VhcmNoX29icyI6CiAgICAgICAgZW50aXR5X3R5cGUgPSBhcmd1bWVudHMuZ2V0KCJlbnRpdHlfdHlwZSIsICJwYWNrYWdlIikKICAgICAgICBtYXRjaF9xdWVyeSA9IGFyZ3VtZW50cy5nZXQoIm1hdGNoIiwgIiIpCiAgICAgICAgcGFyYW1zID0geyJtYXRjaCI6IG1hdGNoX3F1ZXJ5fQogICAgICAgIHJlcyA9IG1ha2Vfb2JzX3JlcXVlc3QoZiIvc2VhcmNoL3tlbnRpdHlfdHlwZX0iLCBwYXJhbXM9cGFyYW1zLCBhbGxvd19mYWxsYmFjaz1UcnVlKQogICAgICAgIGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KSBhbmQgcmVzLmdldCgic3RhdHVzIikgPT0gNDAxIGFuZCBlbnRpdHlfdHlwZSBpbiAoInBhY2thZ2UiLCAicHJvamVjdCIpOgogICAgICAgICAgICByZXR1cm4gc2VhcmNoX3B1YmxpY19vYnMobWF0Y2hfcXVlcnksIHNlYXJjaF90eXBlPWVudGl0eV90eXBlKQogICAgICAgIHJldHVybiByZXMKCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X3JlcXVlc3QiOgogICAgICAgIHJlcV9pZCA9IHVybGxpYi5wYXJzZS5xdW90ZShzdHIoYXJndW1lbnRzLmdldCgicmVxdWVzdF9pZCIsICIiKSksIHNhZmU9IiIpCiAgICAgICAgcmV0dXJuIG1ha2Vfb2JzX3JlcXVlc3QoZiIvcmVxdWVzdC97cmVxX2lkfSIpCgogICAgZWxpZiB0b29sX25hbWUgPT0gImxpc3RfcmVxdWVzdHMiOgogICAgICAgIHBhcmFtcyA9IHsKICAgICAgICAgICAgInZpZXciOiBhcmd1bWVudHMuZ2V0KCJ2aWV3IiwgImNvbGxlY3Rpb24iKQogICAgICAgIH0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJzdGF0ZXMiKToKICAgICAgICAgICAgcGFyYW1zWyJzdGF0ZXMiXSA9IGFyZ3VtZW50c1sic3RhdGVzIl0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJ1c2VyIik6CiAgICAgICAgICAgIHBhcmFtc1sidXNlciJdID0gYXJndW1lbnRzWyJ1c2VyIl0KICAgICAgICBpZiBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0Iik6CiAgICAgICAgICAgIHBhcmFtc1sicHJvamVjdCJdID0gYXJndW1lbnRzWyJwcm9qZWN0Il0KICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdCgiL3JlcXVlc3QiLCBwYXJhbXM9cGFyYW1zKQoKICAgIGVsaWYgdG9vbF9uYW1lID09ICJnZXRfcGVyc29uIjoKICAgICAgICBsb2dpbiA9IHVybGxpYi5wYXJzZS5xdW90ZShhcmd1bWVudHMuZ2V0KCJsb2dpbiIsICIiKSwgc2FmZT0iIikKICAgICAgICByZXR1cm4gbWFrZV9vYnNfcmVxdWVzdChmIi9wZXJzb24ve2xvZ2lufSIpCgogICAgZWxzZToKICAgICAgICByZXR1cm4geyJlcnJvciI6IFRydWUsICJtZXNzYWdlIjogZiJVbmtub3duIHRvb2w6IHt0b29sX25hbWV9In0KCmRlZiBwcm9jZXNzX21lc3NhZ2UobXNnKToKICAgIHJlcV9pZCA9IG1zZy5nZXQoImlkIikKICAgIG1ldGhvZCA9IG1zZy5nZXQoIm1ldGhvZCIpCiAgICBwYXJhbXMgPSBtc2cuZ2V0KCJwYXJhbXMiLCB7fSkKCiAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICJ0b29scyI6IHt9CiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgIm5hbWUiOiBTRVJWRVJfTkFNRSwKICAgICAgICAgICAgICAgICAgICAidmVyc2lvbiI6IFNFUlZFUl9WRVJTSU9OCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCI6CiAgICAgICAgcmV0dXJuIE5vbmUKICAgIGVsaWYgbWV0aG9kID09ICJwaW5nIjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7fQogICAgICAgIH0KICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAidG9vbHMiOiBUT09MUwogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2NhbGwiOgogICAgICAgIHRvb2xfbmFtZSA9IHBhcmFtcy5nZXQoIm5hbWUiKQogICAgICAgIHRvb2xfYXJncyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQogICAgICAgIHJlc3VsdF9jb250ZW50ID0gaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIHRvb2xfYXJncykKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMocmVzdWx0X2NvbnRlbnQsIGluZGVudD0yKQogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAiaXNFcnJvciI6IHJlc3VsdF9jb250ZW50LmdldCgiZXJyb3IiLCBGYWxzZSkgaWYgaXNpbnN0YW5jZShyZXN1bHRfY29udGVudCwgZGljdCkgZWxzZSBGYWxzZQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxzZToKICAgICAgICBpZiByZXFfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgImVycm9yIjogewogICAgICAgICAgICAgICAgICAgICJjb2RlIjogLTMyNjAxLAogICAgICAgICAgICAgICAgICAgICJtZXNzYWdlIjogZiJNZXRob2QgJ3ttZXRob2R9JyBub3QgZm91bmQiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICByZXR1cm4gTm9uZQoKZGVmIG1haW4oKToKICAgIHdoaWxlIFRydWU6CiAgICAgICAgbGluZSA9IHN5cy5zdGRpbi5yZWFkbGluZSgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGJyZWFrCiAgICAgICAgbGluZSA9IGxpbmUuc3RyaXAoKQogICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICBjb250aW51ZQogICAgICAgIHRyeToKICAgICAgICAgICAgcmVxX21zZyA9IGpzb24ubG9hZHMobGluZSkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICByZXNwID0gcHJvY2Vzc19tZXNzYWdlKHJlcV9tc2cpCiAgICAgICAgaWYgcmVzcCBpcyBub3QgTm9uZToKICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
    'build_suse_de_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKTUNQIFNlcnZlciBCcmlkZ2UgZm9yIFNVU0UgSW50ZXJuYWwgQnVpbGQgU2VydmljZSAoT0JTIC8gYnVpbGQuc3VzZS5kZSkuCkltcGxlbWVudHMgTW9kZWwgQ29udGV4dCBQcm90b2NvbCAoTUNQKSBKU09OLVJQQyAyLjAgc3RkaW8gaW50ZXJmYWNlLgpUYXJnZXQ6IGh0dHBzOi8vYnVpbGQuc3VzZS5kZQpQcm92aWRlcyBhY2Nlc3MgdG8gT3BlbiBCdWlsZCBTZXJ2aWNlIChPQlMpIEFQSTogcHJvamVjdHMsIHBhY2thZ2VzLCBidWlsZCByZXN1bHRzLApidWlsZCBsb2dzLCBzdWJtaXQgcmVxdWVzdHMsIGFuZCBzZWFyY2guCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQgb3MKaW1wb3J0IGpzb24KaW1wb3J0IHNzbAppbXBvcnQgdXJsbGliLnJlcXVlc3QKaW1wb3J0IHVybGxpYi5lcnJvcgppbXBvcnQgdXJsbGliLnBhcnNlCmltcG9ydCB4bWwuZXRyZWUuRWxlbWVudFRyZWUgYXMgRVQKaW1wb3J0IHJlCgpUQVJHRVRfVVJMID0gImh0dHBzOi8vYnVpbGQuc3VzZS5kZSIKCmRlZiBnZXRfYmFzZV91cmwoKToKICAgIHVybCA9IG9zLmVudmlyb24uZ2V0KCJPQlNfVVJMIikgb3Igb3MuZW52aXJvbi5nZXQoIk9CU19CQVNFX1VSTCIpIG9yIFRBUkdFVF9VUkwKICAgIHJldHVybiB1cmwucnN0cmlwKCIvIikKCmRlZiBnZXRfYXV0aF9oZWFkZXJzKHBhdGg9IiIpOgogICAgaGVhZGVycyA9IHsKICAgICAgICAiVXNlci1BZ2VudCI6ICJNQ1AtQnVpbGQtU1VTRS1CcmlkZ2UvMS4wIiwKICAgICAgICAiQWNjZXB0IjogInRleHQvcGxhaW4iIGlmIHBhdGguZW5kc3dpdGgoIi9fbG9nIikgZWxzZSAiYXBwbGljYXRpb24veG1sIgogICAgfQogICAgdXNlciA9IG9zLmVudmlyb24uZ2V0KCJPQlNfVVNFUiIpIG9yIG9zLmVudmlyb24uZ2V0KCJPU0NfVVNFUiIpIG9yICIiCiAgICBwYXNzd29yZCA9IG9zLmVudmlyb24uZ2V0KCJPQlNfUEFTU1dPUkQiKSBvciBvcy5lbnZpcm9uLmdldCgiT1NDX1BBU1NXT1JEIikgb3IgIiIKCiAgICAjIEF1dG8tZGlzY292ZXIgZnJvbSBvc2MgY29uZmlndXJhdGlvbiAofi8uY29uZmlnL29zYy9vc2NyYyBvciB+Ly5vc2NyYykgaWYgbm90IGluIGVudgogICAgaWYgbm90IHVzZXIgb3Igbm90IHBhc3N3b3JkOgogICAgICAgIGZvciBvc2NfcGF0aCBpbiBbCiAgICAgICAgICAgIG9zLnBhdGguZXhwYW5kdXNlcigifi8uY29uZmlnL29zYy9vc2NyYyIpLAogICAgICAgICAgICBvcy5wYXRoLmV4cGFuZHVzZXIoIn4vLm9zY3JjIiksCiAgICAgICAgICAgICIvcm9vdC8uY29uZmlnL29zYy9vc2NyYyIsCiAgICAgICAgICAgICIvcm9vdC8ub3NjcmMiCiAgICAgICAgXToKICAgICAgICAgICAgaWYgb3MucGF0aC5leGlzdHMob3NjX3BhdGgpOgogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHdpdGggb3Blbihvc2NfcGF0aCwgInIiLCBlbmNvZGluZz0idXRmLTgiKSBhcyBmOgogICAgICAgICAgICAgICAgICAgICAgICBjb250ZW50ID0gZi5yZWFkKCkKICAgICAgICAgICAgICAgICAgICBtX3VzZXIgPSByZS5zZWFyY2gocideXHMqdXNlclxzKj1ccyooXFMrKScsIGNvbnRlbnQsIHJlLk1VTFRJTElORSkKICAgICAgICAgICAgICAgICAgICBtX3Bhc3MgPSByZS5zZWFyY2gocideXHMqcGFzc1xzKj1ccyooXFMrKScsIGNvbnRlbnQsIHJlLk1VTFRJTElORSkKICAgICAgICAgICAgICAgICAgICBpZiBtX3VzZXIgYW5kIG1fcGFzczoKICAgICAgICAgICAgICAgICAgICAgICAgdXNlciA9IG1fdXNlci5ncm91cCgxKQogICAgICAgICAgICAgICAgICAgICAgICBwYXNzd29yZCA9IG1fcGFzcy5ncm91cCgxKQogICAgICAgICAgICAgICAgICAgICAgICBicmVhawogICAgICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgICAgICAgICBwYXNzCgogICAgaWYgdXNlciBhbmQgcGFzc3dvcmQ6CiAgICAgICAgaW1wb3J0IGJhc2U2NAogICAgICAgIGF1dGhfc3RyID0gZiJ7dXNlcn06e3Bhc3N3b3JkfSIKICAgICAgICBlbmNvZGVkID0gYmFzZTY0LmI2NGVuY29kZShhdXRoX3N0ci5lbmNvZGUoInV0Zi04IikpLmRlY29kZSgiYXNjaWkiKQogICAgICAgIGhlYWRlcnNbIkF1dGhvcml6YXRpb24iXSA9IGYiQmFzaWMge2VuY29kZWR9IgogICAgcmV0dXJuIGhlYWRlcnMKCmRlZiBnZXRfc3NsX2NvbnRleHQoKToKICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgIGNhX2J1bmRsZSA9IG9zLmVudmlyb24uZ2V0KCJTU0xfQ0VSVF9GSUxFIikgb3Igb3MuZW52aXJvbi5nZXQoIlJFUVVFU1RTX0NBX0JVTkRMRSIpCiAgICBpZiBjYV9idW5kbGUgYW5kIG9zLnBhdGguZXhpc3RzKGNhX2J1bmRsZSk6CiAgICAgICAgdHJ5OgogICAgICAgICAgICBjdHgubG9hZF92ZXJpZnlfbG9jYXRpb25zKGNhZmlsZT1jYV9idW5kbGUpCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcGFzcwogICAgaWYgb3MuZW52aXJvbi5nZXQoIlBZVEhPTkhUVFBTVkVSSUZZIikgPT0gIjAiOgogICAgICAgIGN0eC5jaGVja19ob3N0bmFtZSA9IEZhbHNlCiAgICAgICAgY3R4LnZlcmlmeV9tb2RlID0gc3NsLkNFUlRfTk9ORQogICAgcmV0dXJuIGN0eAoKZGVmIHhtbF90b19kaWN0KGVsZW1lbnQpOgogICAgIiIiU2ltcGxlIFhNTCBlbGVtZW50IHRvIGRpY3QgY29udmVydGVyLiIiIgogICAgbm9kZSA9IHt9CiAgICBpZiBlbGVtZW50LmF0dHJpYjoKICAgICAgICBub2RlWyJAYXR0cmlidXRlcyJdID0gZWxlbWVudC5hdHRyaWIKICAgIAogICAgY2hpbGRyZW4gPSBsaXN0KGVsZW1lbnQpCiAgICBpZiBjaGlsZHJlbjoKICAgICAgICBjaGlsZF9kaWN0ID0ge30KICAgICAgICBmb3IgY2hpbGQgaW4gY2hpbGRyZW46CiAgICAgICAgICAgIGNoaWxkX3JlcyA9IHhtbF90b19kaWN0KGNoaWxkKQogICAgICAgICAgICBpZiBjaGlsZC50YWcgaW4gY2hpbGRfZGljdDoKICAgICAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UoY2hpbGRfZGljdFtjaGlsZC50YWddLCBsaXN0KToKICAgICAgICAgICAgICAgICAgICBjaGlsZF9kaWN0W2NoaWxkLnRhZ10uYXBwZW5kKGNoaWxkX3JlcykKICAgICAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICAgICAgY2hpbGRfZGljdFtjaGlsZC50YWddID0gW2NoaWxkX2RpY3RbY2hpbGQudGFnXSwgY2hpbGRfcmVzXQogICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgY2hpbGRfZGljdFtjaGlsZC50YWddID0gY2hpbGRfcmVzCiAgICAgICAgbm9kZS51cGRhdGUoY2hpbGRfZGljdCkKICAgIAogICAgdGV4dCA9IChlbGVtZW50LnRleHQgb3IgIiIpLnN0cmlwKCkKICAgIGlmIHRleHQ6CiAgICAgICAgaWYgbGVuKG5vZGUpID09IDA6CiAgICAgICAgICAgIHJldHVybiB0ZXh0CiAgICAgICAgbm9kZVsiI3RleHQiXSA9IHRleHQKICAgIHJldHVybiBub2RlCgpkZWYgYXBpX3JlcXVlc3QocGF0aCwgbWV0aG9kPSJHRVQiLCBkYXRhPU5vbmUsIGNvbnRlbnRfdHlwZT1Ob25lKToKICAgIGJhc2VfdXJsID0gZ2V0X2Jhc2VfdXJsKCkKICAgIGlmIG5vdCBwYXRoLnN0YXJ0c3dpdGgoImh0dHAiKToKICAgICAgICB1cmwgPSBmIntiYXNlX3VybH0ve3BhdGgubHN0cmlwKCcvJyl9IgogICAgZWxzZToKICAgICAgICB1cmwgPSBwYXRoCgogICAgaGVhZGVycyA9IGdldF9hdXRoX2hlYWRlcnMocGF0aCkKICAgIGJvZHkgPSBOb25lCiAgICBpZiBkYXRhIGlzIG5vdCBOb25lOgogICAgICAgIGlmIGlzaW5zdGFuY2UoZGF0YSwgZGljdCk6CiAgICAgICAgICAgIGJvZHkgPSBqc29uLmR1bXBzKGRhdGEpLmVuY29kZSgidXRmLTgiKQogICAgICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9ICJhcHBsaWNhdGlvbi9qc29uIgogICAgICAgIGVsaWYgaXNpbnN0YW5jZShkYXRhLCBzdHIpOgogICAgICAgICAgICBib2R5ID0gZGF0YS5lbmNvZGUoInV0Zi04IikKICAgICAgICAgICAgaGVhZGVyc1siQ29udGVudC1UeXBlIl0gPSBjb250ZW50X3R5cGUgb3IgImFwcGxpY2F0aW9uL3htbCIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgYnl0ZXMpOgogICAgICAgICAgICBib2R5ID0gZGF0YQogICAgICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9IGNvbnRlbnRfdHlwZSBvciAiYXBwbGljYXRpb24vb2N0ZXQtc3RyZWFtIgoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QodXJsLCBkYXRhPWJvZHksIGhlYWRlcnM9aGVhZGVycywgbWV0aG9kPW1ldGhvZCkKICAgIGN0eCA9IGdldF9zc2xfY29udGV4dCgpCgogICAgdHJ5OgogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTMwKSBhcyByZXNwOgogICAgICAgICAgICBjb250ZW50X3R5cGUgPSByZXNwLmhlYWRlcnMuZ2V0KCJDb250ZW50LVR5cGUiLCAiIikKICAgICAgICAgICAgcmF3ID0gcmVzcC5yZWFkKCkKICAgICAgICAgICAgaWYgImFwcGxpY2F0aW9uL2pzb24iIGluIGNvbnRlbnRfdHlwZToKICAgICAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgICAgICByZXR1cm4ganNvbi5sb2FkcyhyYXcuZGVjb2RlKCJ1dGYtOCIpKQogICAgICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgICAgICAgICByZXR1cm4geyJyYXciOiByYXcuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpfQogICAgICAgICAgICBlbGlmICJ4bWwiIGluIGNvbnRlbnRfdHlwZToKICAgICAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgICAgICByb290ID0gRVQuZnJvbXN0cmluZyhyYXcpCiAgICAgICAgICAgICAgICAgICAgcmV0dXJuIHtyb290LnRhZzogeG1sX3RvX2RpY3Qocm9vdCl9CiAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7InJhd194bWwiOiByYXcuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpfQogICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiByYXcuZGVjb2RlKCJ1dGYtOCIpfQogICAgICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogcmF3LmRlY29kZSgibGF0aW4tMSIsIGVycm9ycz0icmVwbGFjZSIpfQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9ICIiCiAgICAgICAgdHJ5OgogICAgICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHBhc3MKICAgICAgICByZXR1cm4geyJlcnJvciI6IGYiSFRUUCB7ZS5jb2RlfToge2UucmVhc29ufSIsICJzdGF0dXNfY29kZSI6IGUuY29kZSwgImRldGFpbCI6IGVycl9ib2R5fQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogc3RyKGUpfQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X29ic19pbmZvIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IGdlbmVyYWwgT3BlbiBCdWlsZCBTZXJ2aWNlIChPQlMpIHN0YXR1cywgdmVyc2lvbiwgYW5kIHJldmlzaW9uIGluZm9ybWF0aW9uIGZvciBidWlsZC5zdXNlLmRlIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFtdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcHJvamVjdCIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBwcm9qZWN0IG1ldGFkYXRhLCBkZXNjcmlwdGlvbiwgYW5kIGxpc3Qgb2YgcGFja2FnZXMgZm9yIGEgc3BlY2lmaWVkIHByb2plY3Qgb24gYnVpbGQuc3VzZS5kZSIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9CUyBwcm9qZWN0IG5hbWUgKGUuZy4gJ1NVU0U6U0xFLTE1LVNQNTpHQScsICdvcGVuU1VTRTpGYWN0b3J5JywgJ2hvbWU6dXNlcm5hbWUnKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wYWNrYWdlIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHBhY2thZ2UgbWV0YWRhdGEgb3IgZmlsZSBsaXN0aW5nIGluIGEgcHJvamVjdCBvbiBidWlsZC5zdXNlLmRlIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHByb2plY3QgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgcGFja2FnZSBuYW1lIChlLmcuICdrZXJuZWwtZGVmYXVsdCcsICdnbGliYycsICdzeXN0ZW1kJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicHJvamVjdCIsICJwYWNrYWdlIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9maWxlIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmVhZCBjb250ZW50IG9mIGEgc291cmNlIGZpbGUgaW4gYSBwcm9qZWN0IHBhY2thZ2Ugb24gYnVpbGQuc3VzZS5kZSAoZS5nLiAuc3BlYywgX3NlcnZpY2UsIHBhdGNoZXMpIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHByb2plY3QgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgcGFja2FnZSBuYW1lIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJmaWxlbmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJGaWxlbmFtZSAoZS5nLiAncGFja2FnZS5zcGVjJywgJ19zZXJ2aWNlJywgJ215LnBhdGNoJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicHJvamVjdCIsICJwYWNrYWdlIiwgImZpbGVuYW1lIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9idWlsZF9yZXN1bHRzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IGJ1aWxkIHJlc3VsdHMgYW5kIHN0YXR1cyBmb3IgYSBwcm9qZWN0IG9yIHNwZWNpZmljIHBhY2thZ2UgYWNyb3NzIGFyY2hpdGVjdHVyZXMvcmVwb3NpdG9yaWVzIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHByb2plY3QgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCBwYWNrYWdlIG5hbWUgdG8gZmlsdGVyIHJlc3VsdHMiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInJlcG9zaXRvcnkiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT3B0aW9uYWwgdGFyZ2V0IHJlcG9zaXRvcnkgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiYXJjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCBhcmNoaXRlY3R1cmUgKGUuZy4gJ3g4Nl82NCcsICdhYXJjaDY0JywgJ3MzOTB4JykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicHJvamVjdCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfYnVpbGRfbG9nIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHRoZSBidWlsZCBsb2cgb2YgYSBwYWNrYWdlIGJ1aWxkIGZvciBhIHNwZWNpZmljIHJlcG9zaXRvcnkgYW5kIGFyY2hpdGVjdHVyZSBvbiBidWlsZC5zdXNlLmRlIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3QiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT0JTIHByb2plY3QgbmFtZSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgcGFja2FnZSBuYW1lIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJyZXBvc2l0b3J5IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlRhcmdldCByZXBvc2l0b3J5IChlLmcuICdzdGFuZGFyZCcsICdpbWFnZXMnKSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiYXJjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJBcmNoaXRlY3R1cmUgKGUuZy4gJ3g4Nl82NCcsICdhYXJjaDY0JykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicHJvamVjdCIsICJwYWNrYWdlIiwgInJlcG9zaXRvcnkiLCAiYXJjaCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcmVxdWVzdCIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBkZXRhaWxzLCBkaWZmLCBvciBzdGF0dXMgb2YgYW4gT0JTIHN1Ym1pc3Npb24gLyBtYWludGVuYW5jZSAvIGRlbGV0ZSByZXF1ZXN0IGJ5IHJlcXVlc3QgSUQiLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicmVxdWVzdF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPQlMgUmVxdWVzdCBJRCAobnVtYmVyLCBlLmcuICcxMjM0NTYnKSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAid2l0aF9kaWZmIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImJvb2xlYW4iLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJXaGV0aGVyIHRvIGZldGNoIHRoZSBkaWZmIHdpdGggdGhlIHJlcXVlc3QgKGRlZmF1bHQ6IGZhbHNlKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJyZXF1ZXN0X2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9vYnMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggcHJvamVjdHMsIHBhY2thZ2VzLCBvciByZXF1ZXN0cyBtYXRjaGluZyBhbiBYUGF0aCBvciBzdHJpbmcgcHJlZGljYXRlIG9uIGJ1aWxkLnN1c2UuZGUiLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAidHlwZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJlbnVtIjogWyJwYWNrYWdlIiwgInByb2plY3QiLCAicmVxdWVzdCJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUeXBlIG9mIGVudGl0eSB0byBzZWFyY2ggZm9yIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJtYXRjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggbWF0Y2ggcHJlZGljYXRlIChlLmcuICdAbmFtZT1cImtlcm5lbFwiJyBvciAnY29udGFpbnMoQG5hbWUsIFwicHl0aG9uXCIpJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsidHlwZSIsICJtYXRjaCJdCiAgICAgICAgfQogICAgfQpdCgpkZWYgaGFuZGxlX3Rvb2xfY2FsbCh0b29sX25hbWUsIGFyZ3VtZW50cyk6CiAgICBpZiB0b29sX25hbWUgPT0gImdldF9vYnNfaW5mbyI6CiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KCIvYWJvdXQiKQogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9wcm9qZWN0IjoKICAgICAgICBwcm9qZWN0ID0gYXJndW1lbnRzLmdldCgicHJvamVjdCIsICIiKS5zdHJpcCgpCiAgICAgICAgaWYgbm90IHByb2plY3Q6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcHJvamVjdCBhcmd1bWVudCJ9CiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KGYiL3NvdXJjZS97dXJsbGliLnBhcnNlLnF1b3RlKHByb2plY3QpfSIpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X3BhY2thZ2UiOgogICAgICAgIHByb2plY3QgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLnN0cmlwKCkKICAgICAgICBwYWNrYWdlID0gYXJndW1lbnRzLmdldCgicGFja2FnZSIsIGFyZ3VtZW50cy5nZXQoIm5hbWUiLCAiIikpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcGFja2FnZSBhbmQgcHJvamVjdCBhbmQgIjoiIG5vdCBpbiBwcm9qZWN0OgogICAgICAgICAgICBwYWNrYWdlID0gcHJvamVjdAogICAgICAgICAgICBwcm9qZWN0ID0gIiIKICAgICAgICBpZiBub3QgcHJvamVjdDoKICAgICAgICAgICAgcHJvamVjdCA9ICJTVVNFOlNMRS0xNS1TUDU6R0EiCiAgICAgICAgaWYgbm90IHBhY2thZ2U6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcGFja2FnZSBhcmd1bWVudCJ9CiAgICAgICAgcmVzID0gYXBpX3JlcXVlc3QoZiIvc291cmNlL3t1cmxsaWIucGFyc2UucXVvdGUocHJvamVjdCl9L3t1cmxsaWIucGFyc2UucXVvdGUocGFja2FnZSl9IikKICAgICAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kIHJlcy5nZXQoInN0YXR1c19jb2RlIikgPT0gNDAxOgogICAgICAgICAgICByZXR1cm4gewogICAgICAgICAgICAgICAgImVycm9yIjogIkF1dGhlbnRpY2F0aW9uIHJlcXVpcmVkIGZvciBTVVNFIE9CUyBBUEkgKEhUVFAgNDAxKS4gU2V0IE9CU19VU0VSIGFuZCBPQlNfUEFTU1dPUkQgaW4gLmVudiBvciBjb25maWd1cmUgfi8uY29uZmlnL29zYy9vc2NyYy4iLAogICAgICAgICAgICAgICAgInByb2plY3QiOiBwcm9qZWN0LAogICAgICAgICAgICAgICAgInBhY2thZ2UiOiBwYWNrYWdlCiAgICAgICAgICAgIH0KICAgICAgICByZXR1cm4gcmVzCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X2ZpbGUiOgogICAgICAgIHByb2plY3QgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLnN0cmlwKCkKICAgICAgICBwYWNrYWdlID0gYXJndW1lbnRzLmdldCgicGFja2FnZSIsICIiKS5zdHJpcCgpCiAgICAgICAgZmlsZW5hbWUgPSBhcmd1bWVudHMuZ2V0KCJmaWxlbmFtZSIsICIiKS5zdHJpcCgpCiAgICAgICAgaWYgbm90IHByb2plY3Qgb3Igbm90IHBhY2thZ2Ugb3Igbm90IGZpbGVuYW1lOgogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHByb2plY3QsIHBhY2thZ2UsIG9yIGZpbGVuYW1lIGFyZ3VtZW50In0KICAgICAgICByZXR1cm4gYXBpX3JlcXVlc3QoZiIvc291cmNlL3t1cmxsaWIucGFyc2UucXVvdGUocHJvamVjdCl9L3t1cmxsaWIucGFyc2UucXVvdGUocGFja2FnZSl9L3t1cmxsaWIucGFyc2UucXVvdGUoZmlsZW5hbWUpfSIpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X2J1aWxkX3Jlc3VsdHMiOgogICAgICAgIHByb2plY3QgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcHJvamVjdDoKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyBwcm9qZWN0IGFyZ3VtZW50In0KICAgICAgICBwYXJhbXMgPSB7fQogICAgICAgIGlmIGFyZ3VtZW50cy5nZXQoInBhY2thZ2UiKToKICAgICAgICAgICAgcGFyYW1zWyJwYWNrYWdlIl0gPSBhcmd1bWVudHNbInBhY2thZ2UiXQogICAgICAgIGlmIGFyZ3VtZW50cy5nZXQoInJlcG9zaXRvcnkiKToKICAgICAgICAgICAgcGFyYW1zWyJyZXBvc2l0b3J5Il0gPSBhcmd1bWVudHNbInJlcG9zaXRvcnkiXQogICAgICAgIGlmIGFyZ3VtZW50cy5nZXQoImFyY2giKToKICAgICAgICAgICAgcGFyYW1zWyJhcmNoIl0gPSBhcmd1bWVudHNbImFyY2giXQogICAgICAgIHFzID0gdXJsbGliLnBhcnNlLnVybGVuY29kZShwYXJhbXMpCiAgICAgICAgcGF0aCA9IGYiL2J1aWxkL3t1cmxsaWIucGFyc2UucXVvdGUocHJvamVjdCl9L19yZXN1bHQ/e3FzfSIgaWYgcXMgZWxzZSBmIi9idWlsZC97dXJsbGliLnBhcnNlLnF1b3RlKHByb2plY3QpfS9fcmVzdWx0IgogICAgICAgIHJldHVybiBhcGlfcmVxdWVzdChwYXRoKQogICAgZWxpZiB0b29sX25hbWUgPT0gImdldF9idWlsZF9sb2ciOgogICAgICAgIHByb2plY3QgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiwgIiIpLnN0cmlwKCkKICAgICAgICBwYWNrYWdlID0gYXJndW1lbnRzLmdldCgicGFja2FnZSIsICIiKS5zdHJpcCgpCiAgICAgICAgcmVwbyA9IGFyZ3VtZW50cy5nZXQoInJlcG9zaXRvcnkiLCAiIikuc3RyaXAoKQogICAgICAgIGFyY2ggPSBhcmd1bWVudHMuZ2V0KCJhcmNoIiwgIiIpLnN0cmlwKCkKICAgICAgICBpZiBub3QgcHJvamVjdCBvciBub3QgcGFja2FnZSBvciBub3QgcmVwbyBvciBub3QgYXJjaDoKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyByZXF1aXJlZCBwcm9qZWN0LCBwYWNrYWdlLCByZXBvc2l0b3J5LCBvciBhcmNoIGFyZ3VtZW50In0KICAgICAgICByZXR1cm4gYXBpX3JlcXVlc3QoZiIvYnVpbGQve3VybGxpYi5wYXJzZS5xdW90ZShwcm9qZWN0KX0ve3VybGxpYi5wYXJzZS5xdW90ZShyZXBvKX0ve3VybGxpYi5wYXJzZS5xdW90ZShhcmNoKX0ve3VybGxpYi5wYXJzZS5xdW90ZShwYWNrYWdlKX0vX2xvZyIpCiAgICBlbGlmIHRvb2xfbmFtZSA9PSAiZ2V0X3JlcXVlc3QiOgogICAgICAgIHJlcV9pZCA9IHN0cihhcmd1bWVudHMuZ2V0KCJyZXF1ZXN0X2lkIiwgIiIpKS5zdHJpcCgpCiAgICAgICAgaWYgbm90IHJlcV9pZDoKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyByZXF1ZXN0X2lkIn0KICAgICAgICBwYXRoID0gZiIvcmVxdWVzdC97dXJsbGliLnBhcnNlLnF1b3RlKHJlcV9pZCl9IgogICAgICAgIGlmIGFyZ3VtZW50cy5nZXQoIndpdGhfZGlmZiIpOgogICAgICAgICAgICBwYXRoICs9ICI/dmlldz1kaWZmIgogICAgICAgIHJldHVybiBhcGlfcmVxdWVzdChwYXRoKQogICAgZWxpZiB0b29sX25hbWUgPT0gInNlYXJjaF9vYnMiOgogICAgICAgIHNlYXJjaF90eXBlID0gYXJndW1lbnRzLmdldCgidHlwZSIsICJwYWNrYWdlIikuc3RyaXAoKQogICAgICAgIG1hdGNoX3ByZWQgPSBhcmd1bWVudHMuZ2V0KCJtYXRjaCIsICIiKS5zdHJpcCgpCiAgICAgICAgaWYgbm90IG1hdGNoX3ByZWQ6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgbWF0Y2ggYXJndW1lbnQifQogICAgICAgIHBhcmFtcyA9IHsibWF0Y2giOiBtYXRjaF9wcmVkfQogICAgICAgIHFzID0gdXJsbGliLnBhcnNlLnVybGVuY29kZShwYXJhbXMpCiAgICAgICAgcmV0dXJuIGFwaV9yZXF1ZXN0KGYiL3NlYXJjaC97dXJsbGliLnBhcnNlLnF1b3RlKHNlYXJjaF90eXBlKX0/e3FzfSIpCiAgICBlbHNlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogZiJVbmtub3duIHRvb2w6IHt0b29sX25hbWV9In0KCmRlZiBwcm9jZXNzX21lc3NhZ2UobXNnKToKICAgIGlmIG5vdCBpc2luc3RhbmNlKG1zZywgZGljdCk6CiAgICAgICAgcmV0dXJuIE5vbmUKICAgIG1zZ19pZCA9IG1zZy5nZXQoImlkIikKICAgIG1ldGhvZCA9IG1zZy5nZXQoIm1ldGhvZCIpCgogICAgaWYgbWV0aG9kID09ICJpbml0aWFsaXplIjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAicHJvdG9jb2xWZXJzaW9uIjogIjIwMjQtMTEtMDUiLAogICAgICAgICAgICAgICAgImNhcGFiaWxpdGllcyI6IHsKICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiB7fQogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJzZXJ2ZXJJbmZvIjogewogICAgICAgICAgICAgICAgICAgICJuYW1lIjogImJ1aWxkLXN1c2UtZGUtbWNwLXNlcnZlciIsCiAgICAgICAgICAgICAgICAgICAgInZlcnNpb24iOiAiMS4wLjAiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCI6CiAgICAgICAgcmV0dXJuIE5vbmUKICAgIGVsaWYgbWV0aG9kID09ICJwaW5nIjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7fQogICAgICAgIH0KICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAidG9vbHMiOiBUT09MUwogICAgICAgICAgICB9CiAgICAgICAgfQogICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2NhbGwiOgogICAgICAgIHBhcmFtcyA9IG1zZy5nZXQoInBhcmFtcyIsIHt9KQogICAgICAgIHRvb2xfbmFtZSA9IHBhcmFtcy5nZXQoIm5hbWUiKQogICAgICAgIGFyZ3VtZW50cyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQogICAgICAgIHJlc3VsdCA9IGhhbmRsZV90b29sX2NhbGwodG9vbF9uYW1lLCBhcmd1bWVudHMpCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKHJlc3VsdCwgaW5kZW50PTIpIGlmIGlzaW5zdGFuY2UocmVzdWx0LCAoZGljdCwgbGlzdCkpIGVsc2Ugc3RyKHJlc3VsdCkKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICBdCiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICBlbHNlOgogICAgICAgIGlmIG1zZ19pZCBpcyBub3QgTm9uZToKICAgICAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICAgICAiZXJyb3IiOiB7CiAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDEsCiAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIk1ldGhvZCAne21ldGhvZH0nIG5vdCBmb3VuZCIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIHJldHVybiBOb25lCgpkZWYgbWFpbigpOgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lID0gbGluZS5zdHJpcCgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgdHJ5OgogICAgICAgICAgICBtc2cgPSBqc29uLmxvYWRzKGxpbmUpCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgY29udGludWUKICAgICAgICByZXNwb25zZSA9IHByb2Nlc3NfbWVzc2FnZShtc2cpCiAgICAgICAgaWYgcmVzcG9uc2UgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwb25zZSkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'redmine_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKUmVkbWluZSBNQ1AgU2VydmVyIEJyaWRnZQpQcm92aWRlcyB0b29scyB0byBpbnRlcmFjdCB3aXRoIFJlZG1pbmUgaW5zdGFuY2VzIChzdWNoIGFzIHByb2dyZXNzLm9wZW5zdXNlLm9yZykKdmlhIHRoZSBNb2RlbCBDb250ZXh0IFByb3RvY29sIChNQ1ApLgoiIiIKCmltcG9ydCBvcwppbXBvcnQgc3lzCmltcG9ydCBqc29uCmltcG9ydCByZQppbXBvcnQgdXJsbGliLnJlcXVlc3QKaW1wb3J0IHVybGxpYi5wYXJzZQppbXBvcnQgc3NsCgpkZWYgcmVzb2x2ZV9jb25maWcoKToKICAgIHJlZG1pbmVfdXJsID0gb3MuZW52aXJvbi5nZXQoIlJFRE1JTkVfVVJMIiwgImh0dHBzOi8vcHJvZ3Jlc3Mub3BlbnN1c2Uub3JnIikucnN0cmlwKCIvIikKICAgIGFwaV9rZXkgPSBvcy5lbnZpcm9uLmdldCgiUkVETUlORV9BUElfS0VZIiwgIiIpIG9yIG9zLmVudmlyb24uZ2V0KCJSRURNSU5FX1RPS0VOIiwgIiIpCiAgICByZXR1cm4gcmVkbWluZV91cmwsIGFwaV9rZXkKCmRlZiBub3JtYWxpemVfaXNzdWVfaWQocmF3X2lkKToKICAgIGlmIHJhd19pZCBpcyBOb25lOgogICAgICAgIHJldHVybiBOb25lCiAgICByYXdfc3RyID0gc3RyKHJhd19pZCkuc3RyaXAoKQogICAgbWF0Y2ggPSByZS5zZWFyY2gocicoXGQrKScsIHJhd19zdHIpCiAgICBpZiBtYXRjaDoKICAgICAgICByZXR1cm4gbWF0Y2guZ3JvdXAoMSkKICAgIHJldHVybiByYXdfc3RyCgpkZWYgbWFrZV9yZXF1ZXN0KHBhdGgsIG1ldGhvZD0iR0VUIiwgcXVlcnlfcGFyYW1zPU5vbmUsIGJvZHlfZGF0YT1Ob25lKToKICAgIGJhc2VfdXJsLCBhcGlfa2V5ID0gcmVzb2x2ZV9jb25maWcoKQogICAgY2xlYW5fcGF0aCA9IHBhdGgubHN0cmlwKCIvIikKICAgIGlmIG5vdCBjbGVhbl9wYXRoLmVuZHN3aXRoKCIuanNvbiIpIGFuZCAiPyIgbm90IGluIGNsZWFuX3BhdGg6CiAgICAgICAgY2xlYW5fcGF0aCA9IGYie2NsZWFuX3BhdGh9Lmpzb24iCiAgICBlbGlmICI/IiBpbiBjbGVhbl9wYXRoIGFuZCBub3QgY2xlYW5fcGF0aC5zcGxpdCgiPyIpWzBdLmVuZHN3aXRoKCIuanNvbiIpOgogICAgICAgIHAsIHEgPSBjbGVhbl9wYXRoLnNwbGl0KCI/IiwgMSkKICAgICAgICBjbGVhbl9wYXRoID0gZiJ7cH0uanNvbj97cX0iCgogICAgdXJsID0gZiJ7YmFzZV91cmx9L3tjbGVhbl9wYXRofSIKICAgIGlmIHF1ZXJ5X3BhcmFtczoKICAgICAgICBmaWx0ZXJlZCA9IHtrOiB2IGZvciBrLCB2IGluIHF1ZXJ5X3BhcmFtcy5pdGVtcygpIGlmIHYgaXMgbm90IE5vbmV9CiAgICAgICAgaWYgZmlsdGVyZWQ6CiAgICAgICAgICAgIGRlbGltaXRlciA9ICImIiBpZiAiPyIgaW4gdXJsIGVsc2UgIj8iCiAgICAgICAgICAgIHVybCA9IGYie3VybH17ZGVsaW1pdGVyfXt1cmxsaWIucGFyc2UudXJsZW5jb2RlKGZpbHRlcmVkKX0iCgogICAgaGVhZGVycyA9IHsKICAgICAgICAiQWNjZXB0IjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJVc2VyLUFnZW50IjogIlJlZG1pbmUtTUNQLUJyaWRnZS8xLjAiCiAgICB9CiAgICBpZiBhcGlfa2V5OgogICAgICAgIGhlYWRlcnNbIlgtUmVkbWluZS1BUEktS2V5Il0gPSBhcGlfa2V5CgogICAgZGF0YV9ieXRlcyA9IE5vbmUKICAgIGlmIGJvZHlfZGF0YSBpcyBub3QgTm9uZToKICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9ICJhcHBsaWNhdGlvbi9qc29uIgogICAgICAgIGRhdGFfYnl0ZXMgPSBqc29uLmR1bXBzKGJvZHlfZGF0YSkuZW5jb2RlKCJ1dGYtOCIpCgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgY3R4LmNoZWNrX2hvc3RuYW1lID0gRmFsc2UKICAgIGN0eC52ZXJpZnlfbW9kZSA9IHNzbC5DRVJUX05PTkUKCiAgICByZXEgPSB1cmxsaWIucmVxdWVzdC5SZXF1ZXN0KHVybCwgZGF0YT1kYXRhX2J5dGVzLCBoZWFkZXJzPWhlYWRlcnMsIG1ldGhvZD1tZXRob2QpCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9MjUpIGFzIHJlc3BvbnNlOgogICAgICAgICAgICByZXNwX2NvZGUgPSByZXNwb25zZS5nZXRjb2RlKCkKICAgICAgICAgICAgaWYgcmVzcF9jb2RlID09IDIwNDoKICAgICAgICAgICAgICAgIHJldHVybiB7InN0YXR1cyI6ICJzdWNjZXNzIiwgImh0dHBfY29kZSI6IDIwNH0KICAgICAgICAgICAgcmVzcF90ZXh0ID0gcmVzcG9uc2UucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICBpZiBub3QgcmVzcF90ZXh0LnN0cmlwKCk6CiAgICAgICAgICAgICAgICByZXR1cm4geyJzdGF0dXMiOiAic3VjY2VzcyIsICJodHRwX2NvZGUiOiByZXNwX2NvZGV9CiAgICAgICAgICAgIHJldHVybiBqc29uLmxvYWRzKHJlc3BfdGV4dCkKICAgIGV4Y2VwdCB1cmxsaWIuZXJyb3IuSFRUUEVycm9yIGFzIGU6CiAgICAgICAgZXJyb3JfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIHRyeToKICAgICAgICAgICAgcGFyc2VkX2VyciA9IGpzb24ubG9hZHMoZXJyb3JfYm9keSkKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkhUVFAge2UuY29kZX06IHtlLnJlYXNvbn0iLCAiZGV0YWlscyI6IHBhcnNlZF9lcnIsICJ1cmwiOiB1cmx9CiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkhUVFAge2UuY29kZX06IHtlLnJlYXNvbn0iLCAiZGV0YWlscyI6IGVycm9yX2JvZHksICJ1cmwiOiB1cmx9CiAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIlJlcXVlc3QgZmFpbGVkOiB7c3RyKGUpfSIsICJ1cmwiOiB1cmx9CgojIFRvb2wgSGFuZGxlcnMKZGVmIHRvb2xfcmVkbWluZV9nZXRfaXNzdWUoYXJncyk6CiAgICBpc3N1ZV9pZCA9IG5vcm1hbGl6ZV9pc3N1ZV9pZChhcmdzLmdldCgiaXNzdWVfaWQiKSBvciBhcmdzLmdldCgiaWQiKSkKICAgIGlmIG5vdCBpc3N1ZV9pZDoKICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHJlcXVpcmVkIGFyZ3VtZW50ICdpc3N1ZV9pZCcifQogICAgaW5jbHVkZSA9IGFyZ3MuZ2V0KCJpbmNsdWRlIiwgImpvdXJuYWxzLGF0dGFjaG1lbnRzLHJlbGF0aW9ucyxjaGlsZHJlbix3YXRjaGVycyIpCiAgICBwYXJhbXMgPSB7fQogICAgaWYgaW5jbHVkZToKICAgICAgICBwYXJhbXNbImluY2x1ZGUiXSA9IGluY2x1ZGUKICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJpc3N1ZXMve2lzc3VlX2lkfSIsIG1ldGhvZD0iR0VUIiwgcXVlcnlfcGFyYW1zPXBhcmFtcykKCmRlZiB0b29sX3JlZG1pbmVfbGlzdF9pc3N1ZXMoYXJncyk6CiAgICBwYXJhbXMgPSB7fQogICAgZm9yIGtleSBpbiBbInByb2plY3RfaWQiLCAidHJhY2tlcl9pZCIsICJzdGF0dXNfaWQiLCAiYXNzaWduZWRfdG9faWQiLCAiYXV0aG9yX2lkIiwgImxpbWl0IiwgIm9mZnNldCIsICJzb3J0Il06CiAgICAgICAgaWYga2V5IGluIGFyZ3MgYW5kIGFyZ3Nba2V5XSBpcyBub3QgTm9uZToKICAgICAgICAgICAgcGFyYW1zW2tleV0gPSBhcmdzW2tleV0KICAgIGlmICJxdWVyeSIgaW4gYXJncyBhbmQgYXJnc1sicXVlcnkiXToKICAgICAgICBwYXJhbXNbInN1YmplY3QiXSA9IGYifnthcmdzWydxdWVyeSddfSIKICAgIGlmICJsaW1pdCIgbm90IGluIHBhcmFtczoKICAgICAgICBwYXJhbXNbImxpbWl0Il0gPSAyNQogICAgcmV0dXJuIG1ha2VfcmVxdWVzdCgiaXNzdWVzIiwgbWV0aG9kPSJHRVQiLCBxdWVyeV9wYXJhbXM9cGFyYW1zKQoKZGVmIHRvb2xfcmVkbWluZV9saXN0X3Byb2plY3RzKGFyZ3MpOgogICAgcGFyYW1zID0ge30KICAgIGlmICJsaW1pdCIgaW4gYXJncyBhbmQgYXJnc1sibGltaXQiXSBpcyBub3QgTm9uZToKICAgICAgICBwYXJhbXNbImxpbWl0Il0gPSBhcmdzWyJsaW1pdCJdCiAgICBlbHNlOgogICAgICAgIHBhcmFtc1sibGltaXQiXSA9IDUwCiAgICBpZiAib2Zmc2V0IiBpbiBhcmdzIGFuZCBhcmdzWyJvZmZzZXQiXSBpcyBub3QgTm9uZToKICAgICAgICBwYXJhbXNbIm9mZnNldCJdID0gYXJnc1sib2Zmc2V0Il0KICAgIGlmICJpbmNsdWRlIiBpbiBhcmdzIGFuZCBhcmdzWyJpbmNsdWRlIl06CiAgICAgICAgcGFyYW1zWyJpbmNsdWRlIl0gPSBhcmdzWyJpbmNsdWRlIl0KICAgIHJldHVybiBtYWtlX3JlcXVlc3QoInByb2plY3RzIiwgbWV0aG9kPSJHRVQiLCBxdWVyeV9wYXJhbXM9cGFyYW1zKQoKZGVmIHRvb2xfcmVkbWluZV9nZXRfcHJvamVjdChhcmdzKToKICAgIHByb2plY3RfaWQgPSBhcmdzLmdldCgicHJvamVjdF9pZCIpIG9yIGFyZ3MuZ2V0KCJpZCIpIG9yIGFyZ3MuZ2V0KCJpZGVudGlmaWVyIikKICAgIGlmIG5vdCBwcm9qZWN0X2lkOgogICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcmVxdWlyZWQgYXJndW1lbnQgJ3Byb2plY3RfaWQnIn0KICAgIGluY2x1ZGUgPSBhcmdzLmdldCgiaW5jbHVkZSIsICJ0cmFja2Vycyxpc3N1ZV9jYXRlZ29yaWVzLGVuYWJsZWRfbW9kdWxlcyIpCiAgICBwYXJhbXMgPSB7ImluY2x1ZGUiOiBpbmNsdWRlfSBpZiBpbmNsdWRlIGVsc2Uge30KICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJwcm9qZWN0cy97cHJvamVjdF9pZH0iLCBtZXRob2Q9IkdFVCIsIHF1ZXJ5X3BhcmFtcz1wYXJhbXMpCgpkZWYgdG9vbF9yZWRtaW5lX2NyZWF0ZV9pc3N1ZShhcmdzKToKICAgIGlzc3VlX2RpY3QgPSB7fQogICAgZm9yIGZpZWxkIGluIFsicHJvamVjdF9pZCIsICJ0cmFja2VyX2lkIiwgInN0YXR1c19pZCIsICJwcmlvcml0eV9pZCIsICJzdWJqZWN0IiwgImRlc2NyaXB0aW9uIiwgImFzc2lnbmVkX3RvX2lkIiwgImNhdGVnb3J5X2lkIiwgImZpeGVkX3ZlcnNpb25faWQiLCAiZXN0aW1hdGVkX2hvdXJzIl06CiAgICAgICAgaWYgZmllbGQgaW4gYXJncyBhbmQgYXJnc1tmaWVsZF0gaXMgbm90IE5vbmU6CiAgICAgICAgICAgIGlzc3VlX2RpY3RbZmllbGRdID0gYXJnc1tmaWVsZF0KICAgIGlmICJwcm9qZWN0X2lkIiBub3QgaW4gaXNzdWVfZGljdCBvciAic3ViamVjdCIgbm90IGluIGlzc3VlX2RpY3Q6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyByZXF1aXJlZCBmaWVsZHMgJ3Byb2plY3RfaWQnIG9yICdzdWJqZWN0JyJ9CiAgICByZXR1cm4gbWFrZV9yZXF1ZXN0KCJpc3N1ZXMiLCBtZXRob2Q9IlBPU1QiLCBib2R5X2RhdGE9eyJpc3N1ZSI6IGlzc3VlX2RpY3R9KQoKZGVmIHRvb2xfcmVkbWluZV91cGRhdGVfaXNzdWUoYXJncyk6CiAgICBpc3N1ZV9pZCA9IG5vcm1hbGl6ZV9pc3N1ZV9pZChhcmdzLmdldCgiaXNzdWVfaWQiKSBvciBhcmdzLmdldCgiaWQiKSkKICAgIGlmIG5vdCBpc3N1ZV9pZDoKICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHJlcXVpcmVkIGFyZ3VtZW50ICdpc3N1ZV9pZCcifQogICAgaXNzdWVfZGljdCA9IHt9CiAgICBmb3IgZmllbGQgaW4gWyJwcm9qZWN0X2lkIiwgInRyYWNrZXJfaWQiLCAic3RhdHVzX2lkIiwgInByaW9yaXR5X2lkIiwgInN1YmplY3QiLCAiZGVzY3JpcHRpb24iLCAibm90ZXMiLCAiYXNzaWduZWRfdG9faWQiLCAiY2F0ZWdvcnlfaWQiLCAiZml4ZWRfdmVyc2lvbl9pZCIsICJkb25lX3JhdGlvIl06CiAgICAgICAgaWYgZmllbGQgaW4gYXJncyBhbmQgYXJnc1tmaWVsZF0gaXMgbm90IE5vbmU6CiAgICAgICAgICAgIGlzc3VlX2RpY3RbZmllbGRdID0gYXJnc1tmaWVsZF0KICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJpc3N1ZXMve2lzc3VlX2lkfSIsIG1ldGhvZD0iUFVUIiwgYm9keV9kYXRhPXsiaXNzdWUiOiBpc3N1ZV9kaWN0fSkKCmRlZiB0b29sX3JlZG1pbmVfbGlzdF9pc3N1ZV9zdGF0dXNlcyhhcmdzKToKICAgIHJldHVybiBtYWtlX3JlcXVlc3QoImlzc3VlX3N0YXR1c2VzIiwgbWV0aG9kPSJHRVQiKQoKZGVmIHRvb2xfcmVkbWluZV9saXN0X3RyYWNrZXJzKGFyZ3MpOgogICAgcmV0dXJuIG1ha2VfcmVxdWVzdCgidHJhY2tlcnMiLCBtZXRob2Q9IkdFVCIpCgpkZWYgdG9vbF9yZWRtaW5lX2dldF9jdXJyZW50X3VzZXIoYXJncyk6CiAgICByZXR1cm4gbWFrZV9yZXF1ZXN0KCJ1c2Vycy9jdXJyZW50IiwgbWV0aG9kPSJHRVQiKQoKVE9PTFNfUkVHSVNUUlkgPSB7CiAgICAicmVkbWluZV9nZXRfaXNzdWUiOiB7CiAgICAgICAgImRlc2NyaXB0aW9uIjogIkZldGNoIGRldGFpbGVkIGluZm9ybWF0aW9uIGFib3V0IGEgUmVkbWluZSBpc3N1ZSBieSBpdHMgSUQgKHN1cHBvcnRzIGlzc3VlIFVSTHMgYW5kIG51bWVyaWMgSURzKS4iLAogICAgICAgICJwYXJhbWV0ZXJzIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJpc3N1ZV9pZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIGlzc3VlIElEIG9yIGlzc3VlIFVSTCAoZS5nLiAnMjA5MTYzJyBvciAnaHR0cHM6Ly9wcm9ncmVzcy5vcGVuc3VzZS5vcmcvaXNzdWVzLzIwOTE2MycpLiJ9LAogICAgICAgICAgICAgICAgImluY2x1ZGUiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIGNvbW1hLXNlcGFyYXRlZCBhc3NvY2lhdGlvbnMgdG8gaW5jbHVkZSAoZS5nLiAnam91cm5hbHMsYXR0YWNobWVudHMscmVsYXRpb25zLGNoaWxkcmVuLHdhdGNoZXJzJykuIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJpc3N1ZV9pZCJdCiAgICAgICAgfSwKICAgICAgICAiaGFuZGxlciI6IHRvb2xfcmVkbWluZV9nZXRfaXNzdWUKICAgIH0sCiAgICAicmVkbWluZV9saXN0X2lzc3VlcyI6IHsKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBvciBzZWFyY2ggUmVkbWluZSBpc3N1ZXMgd2l0aCBvcHRpb25hbCBmaWx0ZXJzIHN1Y2ggYXMgcHJvamVjdF9pZCwgc3RhdHVzX2lkLCBhc3NpZ25lZF90b19pZCwgb3Igc2VhcmNoIHF1ZXJ5LiIsCiAgICAgICAgInBhcmFtZXRlcnMiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3RfaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBwcm9qZWN0IGlkZW50aWZpZXIgb3IgbnVtZXJpYyBJRC4ifSwKICAgICAgICAgICAgICAgICJ0cmFja2VyX2lkIjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHRyYWNrZXIgSUQuIn0sCiAgICAgICAgICAgICAgICAic3RhdHVzX2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgc3RhdHVzIElEIChvciAnb3BlbicsICdjbG9zZWQnLCAnKicpLiJ9LAogICAgICAgICAgICAgICAgImFzc2lnbmVkX3RvX2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgYXNzaWduZWQgdXNlciBJRCBvciAnbWUnLiJ9LAogICAgICAgICAgICAgICAgInF1ZXJ5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgc3ViamVjdCBxdWVyeSB0ZXJtLiJ9LAogICAgICAgICAgICAgICAgImxpbWl0IjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiTnVtYmVyIG9mIGlzc3VlcyB0byByZXR1cm4gKGRlZmF1bHQgMjUpLiJ9LAogICAgICAgICAgICAgICAgIm9mZnNldCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk9mZnNldCBmb3IgcGFnaW5hdGlvbi4ifSwKICAgICAgICAgICAgICAgICJzb3J0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJTb3J0aW5nIGNvbHVtbiBhbmQgb3JkZXIgKGUuZy4gJ3VwZGF0ZWRfb246ZGVzYycpLiJ9CiAgICAgICAgICAgIH0KICAgICAgICB9LAogICAgICAgICJoYW5kbGVyIjogdG9vbF9yZWRtaW5lX2xpc3RfaXNzdWVzCiAgICB9LAogICAgInJlZG1pbmVfbGlzdF9wcm9qZWN0cyI6IHsKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBwdWJsaWMgb3IgYWNjZXNzaWJsZSBwcm9qZWN0cyBvbiB0aGUgUmVkbWluZSBpbnN0YW5jZS4iLAogICAgICAgICJwYXJhbWV0ZXJzIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk51bWJlciBvZiBwcm9qZWN0cyB0byByZXR1cm4gKGRlZmF1bHQgNTApLiJ9LAogICAgICAgICAgICAgICAgIm9mZnNldCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIlBhZ2luYXRpb24gb2Zmc2V0LiJ9CiAgICAgICAgICAgIH0KICAgICAgICB9LAogICAgICAgICJoYW5kbGVyIjogdG9vbF9yZWRtaW5lX2xpc3RfcHJvamVjdHMKICAgIH0sCiAgICAicmVkbWluZV9nZXRfcHJvamVjdCI6IHsKICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmV0Y2ggcHJvamVjdCBkZXRhaWxzIGJ5IHByb2plY3QgaWRlbnRpZmllciBvciBudW1lcmljIElELiIsCiAgICAgICAgInBhcmFtZXRlcnMiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3RfaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlByb2plY3QgaWRlbnRpZmllciAoZS5nLiAnb3BlbnFhJykgb3IgbnVtZXJpYyBJRC4ifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3RfaWQiXQogICAgICAgIH0sCiAgICAgICAgImhhbmRsZXIiOiB0b29sX3JlZG1pbmVfZ2V0X3Byb2plY3QKICAgIH0sCiAgICAicmVkbWluZV9jcmVhdGVfaXNzdWUiOiB7CiAgICAgICAgImRlc2NyaXB0aW9uIjogIkNyZWF0ZSBhIG5ldyBpc3N1ZSBpbiBhIFJlZG1pbmUgcHJvamVjdC4iLAogICAgICAgICJwYXJhbWV0ZXJzIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwcm9qZWN0X2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJQcm9qZWN0IGlkZW50aWZpZXIgb3IgSUQuIn0sCiAgICAgICAgICAgICAgICAic3ViamVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGl0bGUvc3ViamVjdCBvZiB0aGUgaXNzdWUuIn0sCiAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkRldGFpbGVkIGRlc2NyaXB0aW9uIG9mIHRoZSBpc3N1ZS4ifSwKICAgICAgICAgICAgICAgICJ0cmFja2VyX2lkIjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiVHJhY2tlciBJRCAoZS5nLiBCdWcsIEZlYXR1cmUpLiJ9LAogICAgICAgICAgICAgICAgInN0YXR1c19pZCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIkluaXRpYWwgc3RhdHVzIElELiJ9LAogICAgICAgICAgICAgICAgInByaW9yaXR5X2lkIjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiUHJpb3JpdHkgSUQuIn0sCiAgICAgICAgICAgICAgICAiYXNzaWduZWRfdG9faWQiOiB7InR5cGUiOiAiaW50ZWdlciIsICJkZXNjcmlwdGlvbiI6ICJVc2VyIElEIHRvIGFzc2lnbiB0aGUgaXNzdWUgdG8uIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0X2lkIiwgInN1YmplY3QiXQogICAgICAgIH0sCiAgICAgICAgImhhbmRsZXIiOiB0b29sX3JlZG1pbmVfY3JlYXRlX2lzc3VlCiAgICB9LAogICAgInJlZG1pbmVfdXBkYXRlX2lzc3VlIjogewogICAgICAgICJkZXNjcmlwdGlvbiI6ICJVcGRhdGUgYW4gZXhpc3RpbmcgUmVkbWluZSBpc3N1ZSAoYWRkIG5vdGVzL2NvbW1lbnRzLCBjaGFuZ2Ugc3RhdHVzLCByZWFzc2lnbiwgZXRjLikuIiwKICAgICAgICAicGFyYW1ldGVycyI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiaXNzdWVfaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIklzc3VlIElEIG9yIFVSTC4ifSwKICAgICAgICAgICAgICAgICJub3RlcyI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQ29tbWVudCBvciBqb3VybmFsIG5vdGUgdG8gYXBwZW5kIHRvIHRoZSBpc3N1ZS4ifSwKICAgICAgICAgICAgICAgICJzdGF0dXNfaWQiOiB7InR5cGUiOiAiaW50ZWdlciIsICJkZXNjcmlwdGlvbiI6ICJVcGRhdGVkIHN0YXR1cyBJRC4ifSwKICAgICAgICAgICAgICAgICJzdWJqZWN0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJVcGRhdGVkIHN1YmplY3QuIn0sCiAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlVwZGF0ZWQgZGVzY3JpcHRpb24uIn0sCiAgICAgICAgICAgICAgICAiYXNzaWduZWRfdG9faWQiOiB7InR5cGUiOiAiaW50ZWdlciIsICJkZXNjcmlwdGlvbiI6ICJVcGRhdGVkIGFzc2lnbmVlIHVzZXIgSUQuIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJpc3N1ZV9pZCJdCiAgICAgICAgfSwKICAgICAgICAiaGFuZGxlciI6IHRvb2xfcmVkbWluZV91cGRhdGVfaXNzdWUKICAgIH0sCiAgICAicmVkbWluZV9saXN0X2lzc3VlX3N0YXR1c2VzIjogewogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IGFsbCBhdmFpbGFibGUgaXNzdWUgc3RhdHVzZXMgY29uZmlndXJlZCBvbiB0aGUgUmVkbWluZSBzZXJ2ZXIuIiwKICAgICAgICAicGFyYW1ldGVycyI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7fQogICAgICAgIH0sCiAgICAgICAgImhhbmRsZXIiOiB0b29sX3JlZG1pbmVfbGlzdF9pc3N1ZV9zdGF0dXNlcwogICAgfSwKICAgICJyZWRtaW5lX2xpc3RfdHJhY2tlcnMiOiB7CiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYWxsIGlzc3VlIHRyYWNrZXJzIGNvbmZpZ3VyZWQgb24gdGhlIFJlZG1pbmUgc2VydmVyLiIsCiAgICAgICAgInBhcmFtZXRlcnMiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9LAogICAgICAgICJoYW5kbGVyIjogdG9vbF9yZWRtaW5lX2xpc3RfdHJhY2tlcnMKICAgIH0sCiAgICAicmVkbWluZV9nZXRfY3VycmVudF91c2VyIjogewogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgcHJvZmlsZSBhbmQgYWNjb3VudCBkZXRhaWxzIGZvciB0aGUgYXV0aGVudGljYXRlZCB1c2VyLiIsCiAgICAgICAgInBhcmFtZXRlcnMiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9LAogICAgICAgICJoYW5kbGVyIjogdG9vbF9yZWRtaW5lX2dldF9jdXJyZW50X3VzZXIKICAgIH0KfQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiB0b29sX25hbWUsCiAgICAgICAgImRlc2NyaXB0aW9uIjogdG9vbF9tZXRhWyJkZXNjcmlwdGlvbiJdLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHRvb2xfbWV0YVsicGFyYW1ldGVycyJdCiAgICB9CiAgICBmb3IgdG9vbF9uYW1lLCB0b29sX21ldGEgaW4gVE9PTFNfUkVHSVNUUlkuaXRlbXMoKQpdCgpkZWYgY2FsbF90b29sKG5hbWUsIGFyZ3MpOgogICAgaWYgbmFtZSBub3QgaW4gVE9PTFNfUkVHSVNUUlk6CiAgICAgICAgcmFpc2UgVmFsdWVFcnJvcihmIlVua25vd24gdG9vbDoge25hbWV9IikKICAgIHJldHVybiBUT09MU19SRUdJU1RSWVtuYW1lXVsiaGFuZGxlciJdKGFyZ3MpCgpkZWYgbWFpbigpOgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lID0gbGluZS5zdHJpcCgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHRyeToKICAgICAgICAgICAgcmVxID0ganNvbi5sb2FkcyhsaW5lKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHJlcV9pZCA9IHJlcS5nZXQoImlkIikKICAgICAgICBtZXRob2QgPSByZXEuZ2V0KCJtZXRob2QiKQogICAgICAgIHBhcmFtcyA9IHJlcS5nZXQoInBhcmFtcyIsIHt9KQoKICAgICAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInByb3RvY29sVmVyc2lvbiI6ICIyMDI0LTExLTA1IiwKICAgICAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiB7fQogICAgICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJuYW1lIjogInJlZG1pbmUtbWNwLXNlcnZlciIsCiAgICAgICAgICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogIjEuMC4wIgogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gIm5vdGlmaWNhdGlvbnMvaW5pdGlhbGl6ZWQiOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICBlbGlmIG1ldGhvZCA9PSAidG9vbHMvbGlzdCI6CiAgICAgICAgICAgIHRvb2xzX2xpc3QgPSBbXQogICAgICAgICAgICBmb3IgdG9vbF9uYW1lLCB0b29sX21ldGEgaW4gVE9PTFNfUkVHSVNUUlkuaXRlbXMoKToKICAgICAgICAgICAgICAgIHRvb2xzX2xpc3QuYXBwZW5kKHsKICAgICAgICAgICAgICAgICAgICAibmFtZSI6IHRvb2xfbmFtZSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiB0b29sX21ldGFbImRlc2NyaXB0aW9uIl0sCiAgICAgICAgICAgICAgICAgICAgImlucHV0U2NoZW1hIjogdG9vbF9tZXRhWyJwYXJhbWV0ZXJzIl0KICAgICAgICAgICAgICAgIH0pCiAgICAgICAgICAgIHJlc3AgPSB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiB0b29sc19saXN0CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICAgICAgdG9vbF9uYW1lID0gcGFyYW1zLmdldCgibmFtZSIsICIiKQogICAgICAgICAgICB0b29sX2FyZ3MgPSBwYXJhbXMuZ2V0KCJhcmd1bWVudHMiLCB7fSkKCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJlcyA9IGNhbGxfdG9vbCh0b29sX25hbWUsIHRvb2xfYXJncykKICAgICAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UocmVzLCBsaXN0KToKICAgICAgICAgICAgICAgICAgICBlbnZlbG9wZSA9IHsiY291bnQiOiBsZW4ocmVzKSwgIml0ZW1zIjogcmVzfQogICAgICAgICAgICAgICAgZWxpZiBpc2luc3RhbmNlKHJlcywgZGljdCk6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSByZXMKICAgICAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSB7InJlc3VsdCI6IHJlc30KCiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhlbnZlbG9wZSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IGVudmVsb3BlLAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IEZhbHNlCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjogZiJFcnJvciBleGVjdXRpbmcgdG9vbCB7dG9vbF9uYW1lfToge3N0cihlKX0iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IHsiZXJyb3IiOiBzdHIoZSl9LAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IFRydWUKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiByZXFfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIGVycl9yZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJlcnJvciI6IHsKICAgICAgICAgICAgICAgICAgICAiY29kZSI6IC0zMjYwMSwKICAgICAgICAgICAgICAgICAgICAibWVzc2FnZSI6IGYiTWV0aG9kICd7bWV0aG9kfScgbm90IGZvdW5kIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhlcnJfcmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'smelt_suse_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKTW9kZWwgQ29udGV4dCBQcm90b2NvbCAoTUNQKSBTZXJ2ZXIgZm9yIFNVU0UgU01FTFQgKE1haW50ZW5hbmNlIEV2ZW50IExpZmVjeWNsZSBUcmFja2luZykKRG9tYWluOiBzbWVsdC5zdXNlLmRlCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQganNvbgppbXBvcnQgb3MKaW1wb3J0IHNzbAppbXBvcnQgcmUKaW1wb3J0IHVybGxpYi5yZXF1ZXN0CmltcG9ydCB1cmxsaWIucGFyc2UKaW1wb3J0IHVybGxpYi5lcnJvcgpmcm9tIHR5cGluZyBpbXBvcnQgQW55LCBEaWN0LCBMaXN0LCBPcHRpb25hbAoKREVGQVVMVF9TTUVMVF9VUkwgPSAiaHR0cHM6Ly9zbWVsdC5zdXNlLmRlL2dyYXBocWwvIgoKCmRlZiBnZXRfYmFzZV91cmwoKSAtPiBzdHI6CiAgICB1cmwgPSBvcy5lbnZpcm9uLmdldCgiU01FTFRfQVBJX1VSTCIpIG9yIG9zLmVudmlyb24uZ2V0KCJTTUVMVF9VUkwiKSBvciBERUZBVUxUX1NNRUxUX1VSTAogICAgdXJsID0gdXJsLnN0cmlwKCkKICAgIGlmIG5vdCB1cmwuZW5kc3dpdGgoIi9ncmFwaHFsLyIpOgogICAgICAgIGlmIHVybC5lbmRzd2l0aCgiL2dyYXBocWwiKToKICAgICAgICAgICAgdXJsID0gdXJsICsgIi8iCiAgICAgICAgZWxpZiB1cmwuZW5kc3dpdGgoIi8iKToKICAgICAgICAgICAgdXJsID0gdXJsICsgImdyYXBocWwvIgogICAgICAgIGVsc2U6CiAgICAgICAgICAgIHVybCA9IHVybCArICIvZ3JhcGhxbC8iCiAgICByZXR1cm4gdXJsCgoKZGVmIGdldF9hdXRoX2hlYWRlcnMoKSAtPiBEaWN0W3N0ciwgc3RyXToKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkNvbnRlbnQtVHlwZSI6ICJhcHBsaWNhdGlvbi9qc29uIiwKICAgICAgICAiQWNjZXB0IjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJVc2VyLUFnZW50IjogInNtZWx0LW1jcC1icmlkZ2UvMS4wIiwKICAgIH0KICAgIHRva2VuID0gb3MuZW52aXJvbi5nZXQoIlNNRUxUX1RPS0VOIikgb3Igb3MuZW52aXJvbi5nZXQoIlNNRUxUX0FQSV9LRVkiKSBvciBvcy5lbnZpcm9uLmdldCgiU01FTFRfUEFUIikKICAgIGlmIHRva2VuOgogICAgICAgIHRva2VuID0gdG9rZW4uc3RyaXAoKQogICAgICAgIGlmIHRva2VuLmxvd2VyKCkuc3RhcnRzd2l0aCgiYmVhcmVyICIpIG9yIHRva2VuLmxvd2VyKCkuc3RhcnRzd2l0aCgidG9rZW4gIik6CiAgICAgICAgICAgIGhlYWRlcnNbIkF1dGhvcml6YXRpb24iXSA9IHRva2VuCiAgICAgICAgZWxzZToKICAgICAgICAgICAgaGVhZGVyc1siQXV0aG9yaXphdGlvbiJdID0gZiJUb2tlbiB7dG9rZW59IgogICAgcmV0dXJuIGhlYWRlcnMKCgpkZWYgZ2V0X3NzbF9jb250ZXh0KGZhbGxiYWNrX3VudmVyaWZpZWQ6IGJvb2wgPSBGYWxzZSkgLT4gc3NsLlNTTENvbnRleHQ6CiAgICBpZiBmYWxsYmFja191bnZlcmlmaWVkOgogICAgICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgICAgICBjdHguY2hlY2tfaG9zdG5hbWUgPSBGYWxzZQogICAgICAgIGN0eC52ZXJpZnlfbW9kZSA9IHNzbC5DRVJUX05PTkUKICAgICAgICByZXR1cm4gY3R4CgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgY2FfYnVuZGxlID0gKAogICAgICAgIG9zLmVudmlyb24uZ2V0KCJTU0xfQ0VSVF9GSUxFIikKICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiUkVRVUVTVFNfQ0FfQlVORExFIikKICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiQ1VSTF9DQV9CVU5ETEUiKQogICAgKQogICAgaWYgY2FfYnVuZGxlIGFuZCBvcy5wYXRoLmlzZmlsZShjYV9idW5kbGUpOgogICAgICAgIHRyeToKICAgICAgICAgICAgY3R4LmxvYWRfdmVyaWZ5X2xvY2F0aW9ucyhjYWZpbGU9Y2FfYnVuZGxlKQogICAgICAgICAgICByZXR1cm4gY3R4CiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcGFzcwoKICAgIGZvciBwYXRoIGluICgKICAgICAgICAiL2V0Yy9zc2wvY2EtYnVuZGxlLnBlbSIsCiAgICAgICAgIi9ldGMvc3NsL2NlcnRzL2NhLWNlcnRpZmljYXRlcy5jcnQiLAogICAgICAgICIvZXRjL3BraS90bHMvY2VydHMvY2EtYnVuZGxlLmNydCIsCiAgICAgICAgIi9ldGMvc3NsL2NlcnQucGVtIiwKICAgICk6CiAgICAgICAgaWYgb3MucGF0aC5pc2ZpbGUocGF0aCk6CiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIGN0eC5sb2FkX3ZlcmlmeV9sb2NhdGlvbnMoY2FmaWxlPXBhdGgpCiAgICAgICAgICAgICAgICByZXR1cm4gY3R4CiAgICAgICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgICAgICBwYXNzCgogICAgcmV0dXJuIGN0eAoKCmRlZiBleGVjdXRlX3NtZWx0X2dyYXBocWwocXVlcnk6IHN0ciwgdmFyaWFibGVzOiBPcHRpb25hbFtEaWN0W3N0ciwgQW55XV0gPSBOb25lKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIHVybCA9IGdldF9iYXNlX3VybCgpCiAgICBoZWFkZXJzID0gZ2V0X2F1dGhfaGVhZGVycygpCiAgICBwYXlsb2FkOiBEaWN0W3N0ciwgQW55XSA9IHsicXVlcnkiOiBxdWVyeX0KICAgIGlmIHZhcmlhYmxlczoKICAgICAgICBwYXlsb2FkWyJ2YXJpYWJsZXMiXSA9IHZhcmlhYmxlcwoKICAgIGRhdGEgPSBqc29uLmR1bXBzKHBheWxvYWQpLmVuY29kZSgidXRmLTgiKQogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGRhdGE9ZGF0YSwgaGVhZGVycz1oZWFkZXJzLCBtZXRob2Q9IlBPU1QiKQoKICAgIHRyeToKICAgICAgICBjdHggPSBnZXRfc3NsX2NvbnRleHQoZmFsbGJhY2tfdW52ZXJpZmllZD1GYWxzZSkKICAgICAgICB3aXRoIHVybGxpYi5yZXF1ZXN0LnVybG9wZW4ocmVxLCBjb250ZXh0PWN0eCwgdGltZW91dD0zMCkgYXMgcmVzcDoKICAgICAgICAgICAgYm9keSA9IHJlc3AucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICByZXR1cm4ganNvbi5sb2Fkcyhib2R5KQogICAgZXhjZXB0IChzc2wuU1NMQ2VydFZlcmlmaWNhdGlvbkVycm9yLCB1cmxsaWIuZXJyb3IuVVJMRXJyb3IpIGFzIGU6CiAgICAgICAgIyBGYWxsYmFjayB0byB1bnZlcmlmaWVkIFNTTCBjb250ZXh0IGZvciBpbnRlcm5hbCBjb3Jwb3JhdGUgQ0FzCiAgICAgICAgdHJ5OgogICAgICAgICAgICB1bnZlcmlmaWVkX2N0eCA9IGdldF9zc2xfY29udGV4dChmYWxsYmFja191bnZlcmlmaWVkPVRydWUpCiAgICAgICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9dW52ZXJpZmllZF9jdHgsIHRpbWVvdXQ9MzApIGFzIHJlc3A6CiAgICAgICAgICAgICAgICBib2R5ID0gcmVzcC5yZWFkKCkuZGVjb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgICAgICByZXR1cm4ganNvbi5sb2Fkcyhib2R5KQogICAgICAgIGV4Y2VwdCB1cmxsaWIuZXJyb3IuSFRUUEVycm9yIGFzIGhlOgogICAgICAgICAgICBlcnJvcl9jb250ZW50ID0gaGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgICAgICByZXR1cm4geyJlcnJvciI6IGYiSFRUUCB7aGUuY29kZX06IHtoZS5yZWFzb259IiwgImRldGFpbHMiOiBlcnJvcl9jb250ZW50fQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZTI6CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogc3RyKGUyKX0KICAgIGV4Y2VwdCB1cmxsaWIuZXJyb3IuSFRUUEVycm9yIGFzIGU6CiAgICAgICAgZXJyb3JfY29udGVudCA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIHJldHVybiB7ImVycm9yIjogZiJIVFRQIHtlLmNvZGV9OiB7ZS5yZWFzb259IiwgImRldGFpbHMiOiBlcnJvcl9jb250ZW50fQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogc3RyKGUpfQoKCmRlZiBub3JtYWxpemVfaWQodmFsOiBBbnkpIC0+IE9wdGlvbmFsW2ludF06CiAgICBpZiB2YWwgaXMgTm9uZToKICAgICAgICByZXR1cm4gTm9uZQogICAgdmFsX3N0ciA9IHN0cih2YWwpLnN0cmlwKCkKICAgIG1hdGNoID0gcmUuc2VhcmNoKHIiKFxkKykiLCB2YWxfc3RyKQogICAgaWYgbWF0Y2g6CiAgICAgICAgcmV0dXJuIGludChtYXRjaC5ncm91cCgxKSkKICAgIHJldHVybiBOb25lCgoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2luY2lkZW50IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IGRldGFpbGVkIGluZm9ybWF0aW9uIGFib3V0IGEgU1VTRSBtYWludGVuYW5jZSBpbmNpZGVudCBmcm9tIFNNRUxUIChzbWVsdC5zdXNlLmRlKSBpbmNsdWRpbmcgcGFja2FnZXMsIHBhdGNoaW5mbywgcmF0aW5nLCBzZXZlcml0eSwgYW5kIGFzc29jaWF0ZWQgbWFpbnRlbmFuY2UgcmVxdWVzdHMuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImluY2lkZW50X2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkluY2lkZW50IG51bWJlciBvciBVUkwgKGUuZy4gJzQ3MjE3JywgNDcyMTcsIG9yICdodHRwczovL3NtZWx0LnN1c2UuZGUvaW5jaWRlbnQvNDcyMTcnKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJpbmNpZGVudF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJzZWFyY2hfaW5jaWRlbnRzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIFNVU0UgbWFpbnRlbmFuY2UgaW5jaWRlbnRzIG9uIFNNRUxUIHdpdGggb3B0aW9uYWwgZmlsdGVycyBmb3Igc3RhdHVzLCBhZmZlY3RlZCBwYWNrYWdlIG5hbWUsIG9yIHByb2plY3QgbmFtZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAic3RhdHVzIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBpbmNpZGVudCBzdGF0dXMgKGUuZy4gJ2FjdGl2ZScsICdhcHByb3ZlZCcsICdzaGlwcGVkJywgJ3N0b3BwZWQnKSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicGFja2FnZV9uYW1lIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBhZmZlY3RlZCBwYWNrYWdlIG5hbWUgKGUuZy4gJ3B5dGhvbi1NMkNyeXB0bycsICdrZXJuZWwtZGVmYXVsdCcpIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJwcm9qZWN0X25hbWUiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHByb2plY3QgbmFtZSAoZS5nLiAnU1VTRTpNYWludGVuYW5jZTo0NzIxNycpIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTnVtYmVyIG9mIGluY2lkZW50cyB0byByZXR1cm4gKGRlZmF1bHQ6IDEwLCBtYXg6IDUwKSIsCiAgICAgICAgICAgICAgICAgICAgImRlZmF1bHQiOiAxMAogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcGFja2FnZSIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBwYWNrYWdlIGRldGFpbHMgYW5kIGNoYW5uZWxzIHRyYWNrZWQgaW4gU01FTFQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInBhY2thZ2VfbmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJQYWNrYWdlIG5hbWUgKGUuZy4gJ3B5dGhvbi1NMkNyeXB0bycsICdnbGliYycsICd6eXBwZXInKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwYWNrYWdlX25hbWUiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3JlcXVlc3QiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZGV0YWlsZWQgaW5mb3JtYXRpb24gYWJvdXQgYSBTVVNFIG1haW50ZW5hbmNlIHJlcXVlc3QgKHJlcXVlc3RJZCwgc3RhdHVzLCBraW5kLCBjYXRlZ29yeSwgZGVzY3JpcHRpb24pLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJyZXF1ZXN0X2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlJlcXVlc3QgbnVtYmVyIChlLmcuICc0Mjg1OTknIG9yIDQyODU5OSkiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicmVxdWVzdF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJzZWFyY2hfcmVxdWVzdHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggU1VTRSBtYWludGVuYW5jZSByZXF1ZXN0cyBvbiBTTUVMVCBieSBpbmNpZGVudCBJRCwgc3RhdHVzLCBvciBwYWNrYWdlIG5hbWUuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImluY2lkZW50X2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBwYXJlbnQgaW5jaWRlbnQgSUQgKGUuZy4gJzQ3MjE3JykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInN0YXR1cyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgcmVxdWVzdCBzdGF0dXMgKGUuZy4gJ2FjY2VwdGVkJywgJ3JldmlldycsICdkZWNsaW5lZCcpIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJwYWNrYWdlX25hbWUiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHRhcmdldCBwYWNrYWdlIG5hbWUiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImxpbWl0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJOdW1iZXIgb2YgcmVxdWVzdHMgdG8gcmV0dXJuIChkZWZhdWx0OiAxMCwgbWF4OiA1MCkiLAogICAgICAgICAgICAgICAgICAgICJkZWZhdWx0IjogMTAKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X21haW50YWluZXJzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTG9va3VwIG1haW50YWluZXJzIGFzc2lnbmVkIHRvIFNVU0UgcGFja2FnZXMgb3IgY29kZXN0cmVhbXMgaW4gU01FTFQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInBhY2thZ2VfbmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJQYWNrYWdlIG5hbWUgKGUuZy4gJ3B5dGhvbi1NMkNyeXB0bycsICdrZXJuZWwtZGVmYXVsdCcpIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJ1c2VybmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYWludGFpbmVyIHVzZXJuYW1lIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJncm91cF9uYW1lIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk1haW50YWluZXIgZ3JvdXAgbmFtZSAoZS5nLiAncHl0aG9uLW1haW50YWluZXJzJykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImxpbWl0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJOdW1iZXIgb2YgbWFpbnRhaW5lcnMgdG8gcmV0dXJuIChkZWZhdWx0OiAxMCwgbWF4OiA1MCkiLAogICAgICAgICAgICAgICAgICAgICJkZWZhdWx0IjogMTAKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZXhlY3V0ZV9ncmFwaHFsIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiRXhlY3V0ZSBhbiBhcmJpdHJhcnkgY3VzdG9tIEdyYXBoUUwgcXVlcnkgYWdhaW5zdCBTTUVMVCBHcmFwaFFMIEFQSSAoaHR0cHM6Ly9zbWVsdC5zdXNlLmRlL2dyYXBocWwvKS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicXVlcnkiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiR3JhcGhRTCBxdWVyeSBzdHJpbmciCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInZhcmlhYmxlcyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCBkaWN0aW9uYXJ5IG9mIHF1ZXJ5IHZhcmlhYmxlcyIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJxdWVyeSJdCiAgICAgICAgfQogICAgfQpdCgoKZGVmIGV4ZWN1dGVfdG9vbChuYW1lOiBzdHIsIGFyZ3VtZW50czogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgdHJ5OgogICAgICAgIGlmIG5hbWUgPT0gImdldF9pbmNpZGVudCI6CiAgICAgICAgICAgIHJhd19pZCA9IGFyZ3VtZW50cy5nZXQoImluY2lkZW50X2lkIikKICAgICAgICAgICAgaW5jX2lkID0gbm9ybWFsaXplX2lkKHJhd19pZCkKICAgICAgICAgICAgaWYgaW5jX2lkIGlzIE5vbmU6CiAgICAgICAgICAgICAgICByZXR1cm4geyJpc0Vycm9yIjogVHJ1ZSwgImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGYiSW52YWxpZCBpbmNpZGVudCBJRDoge3Jhd19pZH0ifV19CgogICAgICAgICAgICBxdWVyeSA9ICIiIgogICAgICAgICAgICBxdWVyeSBHZXRJbmNpZGVudCgkaWQ6IEludCEpIHsKICAgICAgICAgICAgICBpbmNpZGVudHMoaW5jaWRlbnRJZDogJGlkKSB7CiAgICAgICAgICAgICAgICBlZGdlcyB7CiAgICAgICAgICAgICAgICAgIG5vZGUgewogICAgICAgICAgICAgICAgICAgIGluY2lkZW50SWQKICAgICAgICAgICAgICAgICAgICBpc0FjdGl2ZQogICAgICAgICAgICAgICAgICAgIHByaW9yaXR5CiAgICAgICAgICAgICAgICAgICAgcHJvamVjdAogICAgICAgICAgICAgICAgICAgIHN0YXR1cyB7IG5hbWUgfQogICAgICAgICAgICAgICAgICAgIHJhdGluZyB7IG5hbWUgfQogICAgICAgICAgICAgICAgICAgIHNldmVyaXR5IHsgbmFtZSB9CiAgICAgICAgICAgICAgICAgICAga3BpIHsgbmFtZSB9CiAgICAgICAgICAgICAgICAgICAgcHJkCiAgICAgICAgICAgICAgICAgICAgY3JkCiAgICAgICAgICAgICAgICAgICAgc3JkCiAgICAgICAgICAgICAgICAgICAgZnJkCiAgICAgICAgICAgICAgICAgICAgY3JlYXRlZAogICAgICAgICAgICAgICAgICAgIGNoYW5nZWQKICAgICAgICAgICAgICAgICAgICBwYWNrYWdlcyB7CiAgICAgICAgICAgICAgICAgICAgICBlZGdlcyB7CiAgICAgICAgICAgICAgICAgICAgICAgIG5vZGUgewogICAgICAgICAgICAgICAgICAgICAgICAgIG5hbWUKICAgICAgICAgICAgICAgICAgICAgICAgICBpc1NlY3VyaXR5CiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgcGF0Y2hpbmZvU2V0IHsKICAgICAgICAgICAgICAgICAgICAgIGVkZ2VzIHsKICAgICAgICAgICAgICAgICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgbmFtZQogICAgICAgICAgICAgICAgICAgICAgICAgIHN1bW1hcnkKICAgICAgICAgICAgICAgICAgICAgICAgICByYXRpbmcgeyBuYW1lIH0KICAgICAgICAgICAgICAgICAgICAgICAgICBjYXRlZ29yeSB7IG5hbWUgfQogICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgICAgIHJlcXVlc3RTZXQgewogICAgICAgICAgICAgICAgICAgICAgZWRnZXMgewogICAgICAgICAgICAgICAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgICAgICAgICAgICAgICByZXF1ZXN0SWQKICAgICAgICAgICAgICAgICAgICAgICAgICBraW5kCiAgICAgICAgICAgICAgICAgICAgICAgICAgc3RhdHVzIHsgbmFtZSB9CiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgIiIiCiAgICAgICAgICAgIHJlcyA9IGV4ZWN1dGVfc21lbHRfZ3JhcGhxbChxdWVyeSwgeyJpZCI6IGluY19pZH0pCiAgICAgICAgICAgIGlmICJlcnJvciIgaW4gcmVzOgogICAgICAgICAgICAgICAgcmV0dXJuIHsiaXNFcnJvciI6IFRydWUsICJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgogICAgICAgICAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJpbmNpZGVudHMiLCB7fSkuZ2V0KCJlZGdlcyIsIFtdKQogICAgICAgICAgICBpZiBub3QgZWRnZXM6CiAgICAgICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBmIk5vIGluY2lkZW50IGZvdW5kIHdpdGggSUQge2luY19pZH0ifV19CgogICAgICAgICAgICBub2RlID0gZWRnZXNbMF0uZ2V0KCJub2RlIiwge30pCiAgICAgICAgICAgIHBhY2thZ2VzID0gW2VbIm5vZGUiXVsibmFtZSJdIGZvciBlIGluIG5vZGUuZ2V0KCJwYWNrYWdlcyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pXQogICAgICAgICAgICBwYXRjaGluZm9zID0gW2VbIm5vZGUiXSBmb3IgZSBpbiBub2RlLmdldCgicGF0Y2hpbmZvU2V0Iiwge30pLmdldCgiZWRnZXMiLCBbXSldCiAgICAgICAgICAgIHJlcXVlc3RzID0gW2VbIm5vZGUiXSBmb3IgZSBpbiBub2RlLmdldCgicmVxdWVzdFNldCIsIHt9KS5nZXQoImVkZ2VzIiwgW10pXQogICAgICAgICAgICBub2RlWyJwYWNrYWdlcyJdID0gcGFja2FnZXMKICAgICAgICAgICAgbm9kZVsicGF0Y2hpbmZvU2V0Il0gPSBwYXRjaGluZm9zCiAgICAgICAgICAgIG5vZGVbInJlcXVlc3RTZXQiXSA9IHJlcXVlc3RzCgogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKG5vZGUsIGluZGVudD0yKX1dfQoKICAgICAgICBlbGlmIG5hbWUgPT0gInNlYXJjaF9pbmNpZGVudHMiOgogICAgICAgICAgICBzdGF0dXMgPSBhcmd1bWVudHMuZ2V0KCJzdGF0dXMiKQogICAgICAgICAgICBwYWNrYWdlX25hbWUgPSBhcmd1bWVudHMuZ2V0KCJwYWNrYWdlX25hbWUiKQogICAgICAgICAgICBwcm9qZWN0X25hbWUgPSBhcmd1bWVudHMuZ2V0KCJwcm9qZWN0X25hbWUiKQogICAgICAgICAgICBsaW1pdCA9IG1pbihtYXgoMSwgaW50KGFyZ3VtZW50cy5nZXQoImxpbWl0IiwgMTApKSksIDUwKQoKICAgICAgICAgICAgYXJnc19saXN0ID0gW2YiZmlyc3Q6IHtsaW1pdH0iXQogICAgICAgICAgICBpZiBzdGF0dXM6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYnc3RhdHVzX05hbWVfSWV4YWN0OiAie3N0YXR1cy5zdHJpcCgpfSInKQogICAgICAgICAgICBpZiBwYWNrYWdlX25hbWU6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYnaW5jaWRlbnRwYWNrYWdlc19QYWNrYWdlX05hbWVfSWNvbnRhaW5zOiAie3BhY2thZ2VfbmFtZS5zdHJpcCgpfSInKQogICAgICAgICAgICBpZiBwcm9qZWN0X25hbWU6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYnaW5jaWRlbnRwYWNrYWdlc19Qcm9qZWN0X05hbWVfSWNvbnRhaW5zOiAie3Byb2plY3RfbmFtZS5zdHJpcCgpfSInKQoKICAgICAgICAgICAgYXJnc19zdHIgPSAiLCAiLmpvaW4oYXJnc19saXN0KQogICAgICAgICAgICBxdWVyeSA9IGYiIiIKICAgICAgICAgICAgcXVlcnkge3sKICAgICAgICAgICAgICBpbmNpZGVudHMoe2FyZ3Nfc3RyfSkge3sKICAgICAgICAgICAgICAgIGVkZ2VzIHt7CiAgICAgICAgICAgICAgICAgIG5vZGUge3sKICAgICAgICAgICAgICAgICAgICBpbmNpZGVudElkCiAgICAgICAgICAgICAgICAgICAgaXNBY3RpdmUKICAgICAgICAgICAgICAgICAgICBwcmlvcml0eQogICAgICAgICAgICAgICAgICAgIHByb2plY3QKICAgICAgICAgICAgICAgICAgICBzdGF0dXMge3sgbmFtZSB9fQogICAgICAgICAgICAgICAgICAgIHJhdGluZyB7eyBuYW1lIH19CiAgICAgICAgICAgICAgICAgICAgc2V2ZXJpdHkge3sgbmFtZSB9fQogICAgICAgICAgICAgICAgICAgIGNyZWF0ZWQKICAgICAgICAgICAgICAgICAgICBjaGFuZ2VkCiAgICAgICAgICAgICAgICAgICAgcGFja2FnZXMge3sKICAgICAgICAgICAgICAgICAgICAgIGVkZ2VzIHt7CiAgICAgICAgICAgICAgICAgICAgICAgIG5vZGUge3sKICAgICAgICAgICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgICAgICAgIH19CiAgICAgICAgICAgICAgICAgICAgICB9fQogICAgICAgICAgICAgICAgICAgIH19CiAgICAgICAgICAgICAgICAgIH19CiAgICAgICAgICAgICAgICB9fQogICAgICAgICAgICAgIH19CiAgICAgICAgICAgIH19CiAgICAgICAgICAgICIiIgogICAgICAgICAgICByZXMgPSBleGVjdXRlX3NtZWx0X2dyYXBocWwocXVlcnkpCiAgICAgICAgICAgIGlmICJlcnJvciIgaW4gcmVzOgogICAgICAgICAgICAgICAgcmV0dXJuIHsiaXNFcnJvciI6IFRydWUsICJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgogICAgICAgICAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJpbmNpZGVudHMiLCB7fSkuZ2V0KCJlZGdlcyIsIFtdKQogICAgICAgICAgICByZXN1bHRzID0gW10KICAgICAgICAgICAgZm9yIGVkZ2UgaW4gZWRnZXM6CiAgICAgICAgICAgICAgICBpdGVtID0gZWRnZS5nZXQoIm5vZGUiLCB7fSkKICAgICAgICAgICAgICAgIHBrZ3MgPSBbcFsibm9kZSJdWyJuYW1lIl0gZm9yIHAgaW4gaXRlbS5nZXQoInBhY2thZ2VzIiwge30pLmdldCgiZWRnZXMiLCBbXSldCiAgICAgICAgICAgICAgICBpdGVtWyJwYWNrYWdlcyJdID0gcGtncwogICAgICAgICAgICAgICAgcmVzdWx0cy5hcHBlbmQoaXRlbSkKCiAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IGxlbihyZXN1bHRzKSwgImluY2lkZW50cyI6IHJlc3VsdHN9LCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgZWxpZiBuYW1lID09ICJnZXRfcGFja2FnZSI6CiAgICAgICAgICAgIHBrZyA9IHN0cihhcmd1bWVudHMuZ2V0KCJwYWNrYWdlX25hbWUiLCAiIikpLnN0cmlwKCkKICAgICAgICAgICAgaWYgbm90IHBrZzoKICAgICAgICAgICAgICAgIHJldHVybiB7ImlzRXJyb3IiOiBUcnVlLCAiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogInBhY2thZ2VfbmFtZSBpcyByZXF1aXJlZCJ9XX0KCiAgICAgICAgICAgIHF1ZXJ5ID0gIiIiCiAgICAgICAgICAgIHF1ZXJ5IEdldFBhY2thZ2UoJG5hbWU6IFN0cmluZyEpIHsKICAgICAgICAgICAgICBwYWNrYWdlcyhuYW1lX0lleGFjdDogJG5hbWUsIGZpcnN0OiAxMCkgewogICAgICAgICAgICAgICAgZWRnZXMgewogICAgICAgICAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgICAgaXNTZWN1cml0eQogICAgICAgICAgICAgICAgICAgIGNyZWF0ZWQKICAgICAgICAgICAgICAgICAgICBjaGFuZ2VkCiAgICAgICAgICAgICAgICAgICAgY2hhbm5lbHMgewogICAgICAgICAgICAgICAgICAgICAgZWRnZXMgewogICAgICAgICAgICAgICAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgIiIiCiAgICAgICAgICAgIHJlcyA9IGV4ZWN1dGVfc21lbHRfZ3JhcGhxbChxdWVyeSwgeyJuYW1lIjogcGtnfSkKICAgICAgICAgICAgaWYgImVycm9yIiBpbiByZXM6CiAgICAgICAgICAgICAgICByZXR1cm4geyJpc0Vycm9yIjogVHJ1ZSwgImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgICAgIGVkZ2VzID0gcmVzLmdldCgiZGF0YSIsIHt9KS5nZXQoInBhY2thZ2VzIiwge30pLmdldCgiZWRnZXMiLCBbXSkKICAgICAgICAgICAgaWYgbm90IGVkZ2VzOgogICAgICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogZiJQYWNrYWdlICd7cGtnfScgbm90IGZvdW5kIn1dfQoKICAgICAgICAgICAgcmVzdWx0cyA9IFtdCiAgICAgICAgICAgIGZvciBlZGdlIGluIGVkZ2VzOgogICAgICAgICAgICAgICAgbm9kZSA9IGVkZ2UuZ2V0KCJub2RlIiwge30pCiAgICAgICAgICAgICAgICBjaGFubmVscyA9IFtjWyJub2RlIl1bIm5hbWUiXSBmb3IgYyBpbiBub2RlLmdldCgiY2hhbm5lbHMiLCB7fSkuZ2V0KCJlZGdlcyIsIFtdKV0KICAgICAgICAgICAgICAgIG5vZGVbImNoYW5uZWxzIl0gPSBjaGFubmVscwogICAgICAgICAgICAgICAgcmVzdWx0cy5hcHBlbmQobm9kZSkKCiAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJwYWNrYWdlcyI6IHJlc3VsdHN9LCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgZWxpZiBuYW1lID09ICJnZXRfcmVxdWVzdCI6CiAgICAgICAgICAgIHJhd19pZCA9IGFyZ3VtZW50cy5nZXQoInJlcXVlc3RfaWQiKQogICAgICAgICAgICByZXFfaWQgPSBub3JtYWxpemVfaWQocmF3X2lkKQogICAgICAgICAgICBpZiByZXFfaWQgaXMgTm9uZToKICAgICAgICAgICAgICAgIHJldHVybiB7ImlzRXJyb3IiOiBUcnVlLCAiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogZiJJbnZhbGlkIHJlcXVlc3QgSUQ6IHtyYXdfaWR9In1dfQoKICAgICAgICAgICAgcXVlcnkgPSAiIiIKICAgICAgICAgICAgcXVlcnkgR2V0UmVxdWVzdCgkaWQ6IEludCEpIHsKICAgICAgICAgICAgICByZXF1ZXN0cyhyZXF1ZXN0SWQ6ICRpZCwgZmlyc3Q6IDEpIHsKICAgICAgICAgICAgICAgIGVkZ2VzIHsKICAgICAgICAgICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgICAgICAgICAgcmVxdWVzdElkCiAgICAgICAgICAgICAgICAgICAga2luZAogICAgICAgICAgICAgICAgICAgIGRlc2NyaXB0aW9uCiAgICAgICAgICAgICAgICAgICAgc3RhdHVzIHsgbmFtZSB9CiAgICAgICAgICAgICAgICAgICAgY2F0ZWdvcnkgeyBuYW1lIH0KICAgICAgICAgICAgICAgICAgICByYXRpbmcgeyBuYW1lIH0KICAgICAgICAgICAgICAgICAgICBlbmREYXRlCiAgICAgICAgICAgICAgICAgICAgY3JlYXRlZAogICAgICAgICAgICAgICAgICAgIGNoYW5nZWQKICAgICAgICAgICAgICAgICAgICBpbmNpZGVudCB7CiAgICAgICAgICAgICAgICAgICAgICBpbmNpZGVudElkCiAgICAgICAgICAgICAgICAgICAgICBzdGF0dXMgeyBuYW1lIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgIiIiCiAgICAgICAgICAgIHJlcyA9IGV4ZWN1dGVfc21lbHRfZ3JhcGhxbChxdWVyeSwgeyJpZCI6IHJlcV9pZH0pCiAgICAgICAgICAgIGlmICJlcnJvciIgaW4gcmVzOgogICAgICAgICAgICAgICAgcmV0dXJuIHsiaXNFcnJvciI6IFRydWUsICJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgogICAgICAgICAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJyZXF1ZXN0cyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICAgICAgICAgIGlmIG5vdCBlZGdlczoKICAgICAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGYiTm8gcmVxdWVzdCBmb3VuZCB3aXRoIElEIHtyZXFfaWR9In1dfQoKICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyhlZGdlc1swXS5nZXQoIm5vZGUiLCB7fSksIGluZGVudD0yKX1dfQoKICAgICAgICBlbGlmIG5hbWUgPT0gInNlYXJjaF9yZXF1ZXN0cyI6CiAgICAgICAgICAgIGluY2lkZW50X2lkID0gYXJndW1lbnRzLmdldCgiaW5jaWRlbnRfaWQiKQogICAgICAgICAgICBzdGF0dXMgPSBhcmd1bWVudHMuZ2V0KCJzdGF0dXMiKQogICAgICAgICAgICBwYWNrYWdlX25hbWUgPSBhcmd1bWVudHMuZ2V0KCJwYWNrYWdlX25hbWUiKQogICAgICAgICAgICBsaW1pdCA9IG1pbihtYXgoMSwgaW50KGFyZ3VtZW50cy5nZXQoImxpbWl0IiwgMTApKSksIDUwKQoKICAgICAgICAgICAgYXJnc19saXN0ID0gW2YiZmlyc3Q6IHtsaW1pdH0iXQogICAgICAgICAgICBpZiBpbmNpZGVudF9pZCBpcyBub3QgTm9uZToKICAgICAgICAgICAgICAgIG5vcm1faW5jID0gbm9ybWFsaXplX2lkKGluY2lkZW50X2lkKQogICAgICAgICAgICAgICAgaWYgbm9ybV9pbmM6CiAgICAgICAgICAgICAgICAgICAgYXJnc19saXN0LmFwcGVuZChmImluY2lkZW50X0luY2lkZW50SWQ6IHtub3JtX2luY30iKQogICAgICAgICAgICBpZiBzdGF0dXM6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYnc3RhdHVzX05hbWVfSWV4YWN0OiAie3N0YXR1cy5zdHJpcCgpfSInKQogICAgICAgICAgICBpZiBwYWNrYWdlX25hbWU6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYncmVxdWVzdGFjdGlvbl9UZ3RQYWNrYWdlX05hbWVfSWV4YWN0OiAie3BhY2thZ2VfbmFtZS5zdHJpcCgpfSInKQoKICAgICAgICAgICAgYXJnc19zdHIgPSAiLCAiLmpvaW4oYXJnc19saXN0KQogICAgICAgICAgICBxdWVyeSA9IGYiIiIKICAgICAgICAgICAgcXVlcnkge3sKICAgICAgICAgICAgICByZXF1ZXN0cyh7YXJnc19zdHJ9KSB7ewogICAgICAgICAgICAgICAgZWRnZXMge3sKICAgICAgICAgICAgICAgICAgbm9kZSB7ewogICAgICAgICAgICAgICAgICAgIHJlcXVlc3RJZAogICAgICAgICAgICAgICAgICAgIGtpbmQKICAgICAgICAgICAgICAgICAgICBzdGF0dXMge3sgbmFtZSB9fQogICAgICAgICAgICAgICAgICAgIGNhdGVnb3J5IHt7IG5hbWUgfX0KICAgICAgICAgICAgICAgICAgICBjcmVhdGVkCiAgICAgICAgICAgICAgICAgICAgY2hhbmdlZAogICAgICAgICAgICAgICAgICAgIGluY2lkZW50IHt7CiAgICAgICAgICAgICAgICAgICAgICBpbmNpZGVudElkCiAgICAgICAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgICAgIH19CiAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgfX0KICAgICAgICAgICAgIiIiCiAgICAgICAgICAgIHJlcyA9IGV4ZWN1dGVfc21lbHRfZ3JhcGhxbChxdWVyeSkKICAgICAgICAgICAgaWYgImVycm9yIiBpbiByZXM6CiAgICAgICAgICAgICAgICByZXR1cm4geyJpc0Vycm9yIjogVHJ1ZSwgImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgICAgIGVkZ2VzID0gcmVzLmdldCgiZGF0YSIsIHt9KS5nZXQoInJlcXVlc3RzIiwge30pLmdldCgiZWRnZXMiLCBbXSkKICAgICAgICAgICAgaXRlbXMgPSBbZS5nZXQoIm5vZGUiKSBmb3IgZSBpbiBlZGdlc10KICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKGl0ZW1zKSwgInJlcXVlc3RzIjogaXRlbXN9LCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgZWxpZiBuYW1lID09ICJnZXRfbWFpbnRhaW5lcnMiOgogICAgICAgICAgICBwYWNrYWdlX25hbWUgPSBhcmd1bWVudHMuZ2V0KCJwYWNrYWdlX25hbWUiKQogICAgICAgICAgICB1c2VybmFtZSA9IGFyZ3VtZW50cy5nZXQoInVzZXJuYW1lIikKICAgICAgICAgICAgZ3JvdXBfbmFtZSA9IGFyZ3VtZW50cy5nZXQoImdyb3VwX25hbWUiKQogICAgICAgICAgICBsaW1pdCA9IG1pbihtYXgoMSwgaW50KGFyZ3VtZW50cy5nZXQoImxpbWl0IiwgMTApKSksIDUwKQoKICAgICAgICAgICAgYXJnc19saXN0ID0gW2YiZmlyc3Q6IHtsaW1pdH0iXQogICAgICAgICAgICBpZiBwYWNrYWdlX25hbWU6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYncGFja2FnZV9OYW1lX0lleGFjdDogIntwYWNrYWdlX25hbWUuc3RyaXAoKX0iJykKICAgICAgICAgICAgaWYgdXNlcm5hbWU6CiAgICAgICAgICAgICAgICBhcmdzX2xpc3QuYXBwZW5kKGYndXNlcl9Vc2VybmFtZTogInt1c2VybmFtZS5zdHJpcCgpfSInKQogICAgICAgICAgICBpZiBncm91cF9uYW1lOgogICAgICAgICAgICAgICAgYXJnc19saXN0LmFwcGVuZChmJ2dyb3VwX05hbWU6ICJ7Z3JvdXBfbmFtZS5zdHJpcCgpfSInKQoKICAgICAgICAgICAgYXJnc19zdHIgPSAiLCAiLmpvaW4oYXJnc19saXN0KQogICAgICAgICAgICBxdWVyeSA9IGYiIiIKICAgICAgICAgICAgcXVlcnkge3sKICAgICAgICAgICAgICBtYWludGFpbmVycyh7YXJnc19zdHJ9KSB7ewogICAgICAgICAgICAgICAgZWRnZXMge3sKICAgICAgICAgICAgICAgICAgbm9kZSB7ewogICAgICAgICAgICAgICAgICAgIHJvbGUKICAgICAgICAgICAgICAgICAgICB0eXBlCiAgICAgICAgICAgICAgICAgICAgcGVyc29uIHt7CiAgICAgICAgICAgICAgICAgICAgICB1c2VybmFtZQogICAgICAgICAgICAgICAgICAgICAgZW1haWwKICAgICAgICAgICAgICAgICAgICB9fQogICAgICAgICAgICAgICAgICAgIGdyb3VwIHt7CiAgICAgICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgICAgICAgICBjb2Rlc3RyZWFtIHt7CiAgICAgICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgICAgIH19CiAgICAgICAgICAgICAgfX0KICAgICAgICAgICAgfX0KICAgICAgICAgICAgIiIiCiAgICAgICAgICAgIHJlcyA9IGV4ZWN1dGVfc21lbHRfZ3JhcGhxbChxdWVyeSkKICAgICAgICAgICAgaWYgImVycm9yIiBpbiByZXM6CiAgICAgICAgICAgICAgICByZXR1cm4geyJpc0Vycm9yIjogVHJ1ZSwgImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgICAgIGVkZ2VzID0gcmVzLmdldCgiZGF0YSIsIHt9KS5nZXQoIm1haW50YWluZXJzIiwge30pLmdldCgiZWRnZXMiLCBbXSkKICAgICAgICAgICAgaXRlbXMgPSBbZS5nZXQoIm5vZGUiKSBmb3IgZSBpbiBlZGdlc10KICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKGl0ZW1zKSwgIm1haW50YWluZXJzIjogaXRlbXN9LCBpbmRlbnQ9Mil9XX0KCiAgICAgICAgZWxpZiBuYW1lID09ICJleGVjdXRlX2dyYXBocWwiOgogICAgICAgICAgICBxdWVyeV9zdHIgPSBhcmd1bWVudHMuZ2V0KCJxdWVyeSIsICIiKQogICAgICAgICAgICB2YXJpYWJsZXMgPSBhcmd1bWVudHMuZ2V0KCJ2YXJpYWJsZXMiKQogICAgICAgICAgICBpZiBpc2luc3RhbmNlKHZhcmlhYmxlcywgc3RyKToKICAgICAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgICAgICB2YXJpYWJsZXMgPSBqc29uLmxvYWRzKHZhcmlhYmxlcykKICAgICAgICAgICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgICAgICAgICAgcGFzcwoKICAgICAgICAgICAgcmVzID0gZXhlY3V0ZV9zbWVsdF9ncmFwaHFsKHF1ZXJ5X3N0ciwgdmFyaWFibGVzKQogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgogICAgICAgIGVsc2U6CiAgICAgICAgICAgIHJldHVybiB7ImlzRXJyb3IiOiBUcnVlLCAiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogZiJVbmtub3duIHRvb2w6IHtuYW1lfSJ9XX0KCiAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgcmV0dXJuIHsiaXNFcnJvciI6IFRydWUsICJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBmIkludGVybmFsIGVycm9yIGV4ZWN1dGluZyB0b29sICd7bmFtZX0nOiB7c3RyKGUpfSJ9XX0KCgpkZWYgbWFpbigpOgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lID0gbGluZS5zdHJpcCgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgdHJ5OgogICAgICAgICAgICByZXEgPSBqc29uLmxvYWRzKGxpbmUpCiAgICAgICAgZXhjZXB0IGpzb24uSlNPTkRlY29kZUVycm9yOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICBtc2dfaWQgPSByZXEuZ2V0KCJpZCIpCiAgICAgICAgbWV0aG9kID0gcmVxLmdldCgibWV0aG9kIikKCiAgICAgICAgaWYgbWV0aG9kID09ICJpbml0aWFsaXplIjoKICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAgICAgImNhcGFiaWxpdGllcyI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgInRvb2xzIjoge30KICAgICAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgICAgICJzZXJ2ZXJJbmZvIjogewogICAgICAgICAgICAgICAgICAgICAgICAibmFtZSI6ICJzbWVsdC1zdXNlLWRlIiwKICAgICAgICAgICAgICAgICAgICAgICAgInZlcnNpb24iOiAiMS4wLjAiCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKICAgICAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCI6CiAgICAgICAgICAgIHBhc3MKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2xpc3QiOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInRvb2xzIjogVE9PTFMKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2NhbGwiOgogICAgICAgICAgICBwYXJhbXMgPSByZXEuZ2V0KCJwYXJhbXMiLCB7fSkKICAgICAgICAgICAgdG9vbF9uYW1lID0gcGFyYW1zLmdldCgibmFtZSIpCiAgICAgICAgICAgIGFyZ3VtZW50cyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQogICAgICAgICAgICB0b29sX3JlcyA9IGV4ZWN1dGVfdG9vbCh0b29sX25hbWUsIGFyZ3VtZW50cykKICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogdG9vbF9yZXMKICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gInBpbmciOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7fQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKICAgICAgICBlbHNlOgogICAgICAgICAgICBpZiBtc2dfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAgICAgICAgICJlcnJvciI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDEsCiAgICAgICAgICAgICAgICAgICAgICAgICJtZXNzYWdlIjogZiJNZXRob2Qgbm90IGZvdW5kOiB7bWV0aG9kfSIKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgoKaWYgX19uYW1lX18gPT0gIl9fbWFpbl9fIjoKICAgIG1haW4oKQo=',
    'smelt_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKU01FTFQgKFNVU0UgTWFpbnRlbmFuY2UpIE1DUCBTZXJ2ZXIgQnJpZGdlClByb3ZpZGVzIHRvb2xzIHRvIHF1ZXJ5IGluY2lkZW50cywgbWFpbnRlbmFuY2UgcmVxdWVzdHMsIHBhY2thZ2VzLCBjaGFubmVscywgYW5kIG1haW50YWluZXJzCmZyb20gU1VTRSdzIFNNRUxUIHNlcnZpY2UgdmlhIE1vZGVsIENvbnRleHQgUHJvdG9jb2wuCiIiIgoKaW1wb3J0IG9zCmltcG9ydCBzeXMKaW1wb3J0IGpzb24KaW1wb3J0IHJlCmltcG9ydCB1cmxsaWIucmVxdWVzdAppbXBvcnQgdXJsbGliLnBhcnNlCmltcG9ydCBzc2wKCmRlZiBnZXRfY29uZmlnKCk6CiAgICBiYXNlX3VybCA9IG9zLmVudmlyb24uZ2V0KCJTTUVMVF9CQVNFX1VSTCIsICJodHRwczovL3NtZWx0LnN1c2UuZGUiKS5yc3RyaXAoIi8iKQogICAgaWYgYmFzZV91cmwuZW5kc3dpdGgoIi9ncmFwaHFsIikgb3IgYmFzZV91cmwuZW5kc3dpdGgoIi9ncmFwaHFsLyIpOgogICAgICAgIGdyYXBocWxfdXJsID0gYmFzZV91cmwgaWYgYmFzZV91cmwuZW5kc3dpdGgoIi8iKSBlbHNlIGYie2Jhc2VfdXJsfS8iCiAgICBlbHNlOgogICAgICAgIGdyYXBocWxfdXJsID0gZiJ7YmFzZV91cmx9L2dyYXBocWwvIgogICAgcmV0dXJuIGJhc2VfdXJsLCBncmFwaHFsX3VybAoKZGVmIGV4ZWN1dGVfZ3JhcGhxbChxdWVyeSwgdmFyaWFibGVzPU5vbmUpOgogICAgXywgZ3JhcGhxbF91cmwgPSBnZXRfY29uZmlnKCkKICAgIHBheWxvYWQgPSB7InF1ZXJ5IjogcXVlcnl9CiAgICBpZiB2YXJpYWJsZXM6CiAgICAgICAgcGF5bG9hZFsidmFyaWFibGVzIl0gPSB2YXJpYWJsZXMKCiAgICBkYXRhX2J5dGVzID0ganNvbi5kdW1wcyhwYXlsb2FkKS5lbmNvZGUoInV0Zi04IikKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkNvbnRlbnQtVHlwZSI6ICJhcHBsaWNhdGlvbi9qc29uIiwKICAgICAgICAiQWNjZXB0IjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJVc2VyLUFnZW50IjogIlNNRUxULU1DUC1CcmlkZ2UvMS4wIgogICAgfQoKICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgIGN0eC5jaGVja19ob3N0bmFtZSA9IEZhbHNlCiAgICBjdHgudmVyaWZ5X21vZGUgPSBzc2wuQ0VSVF9OT05FCgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdChncmFwaHFsX3VybCwgZGF0YT1kYXRhX2J5dGVzLCBoZWFkZXJzPWhlYWRlcnMpCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9MzApIGFzIHJlc3A6CiAgICAgICAgICAgIHJhdyA9IHJlc3AucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICByZXR1cm4ganNvbi5sb2FkcyhyYXcpCiAgICBleGNlcHQgdXJsbGliLmVycm9yLkhUVFBFcnJvciBhcyBlOgogICAgICAgIGVycm9yX2JvZHkgPSBlLnJlYWQoKS5kZWNvZGUoInV0Zi04IiwgZXJyb3JzPSJyZXBsYWNlIikKICAgICAgICByZXR1cm4geyJlcnJvciI6IGYiSFRUUCB7ZS5jb2RlfToge2UucmVhc29ufSIsICJkZXRhaWxzIjogZXJyb3JfYm9keSwgInVybCI6IGdyYXBocWxfdXJsfQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogc3RyKGUpLCAidXJsIjogZ3JhcGhxbF91cmx9CgpkZWYgbm9ybWFsaXplX2lkZW50aWZpZXIodmFsKToKICAgIGlmIHZhbCBpcyBOb25lOgogICAgICAgIHJldHVybiBOb25lCiAgICBpZiBpc2luc3RhbmNlKHZhbCwgaW50KToKICAgICAgICByZXR1cm4gdmFsCiAgICB2YWxfc3RyID0gc3RyKHZhbCkuc3RyaXAoKQogICAgbWF0Y2ggPSByZS5zZWFyY2gociIoXGQrKSIsIHZhbF9zdHIpCiAgICBpZiBtYXRjaDoKICAgICAgICByZXR1cm4gaW50KG1hdGNoLmdyb3VwKDEpKQogICAgcmV0dXJuIHZhbF9zdHIKCmRlZiBnZXRfaW5jaWRlbnQoaW5jaWRlbnRfaWQpOgogICAgaWlkID0gbm9ybWFsaXplX2lkZW50aWZpZXIoaW5jaWRlbnRfaWQpCiAgICBpZiBub3QgaXNpbnN0YW5jZShpaWQsIGludCk6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkludmFsaWQgaW5jaWRlbnQgSUQgZm9ybWF0OiB7aW5jaWRlbnRfaWR9In0KCiAgICBxID0gIiIiCiAgICBxdWVyeSBHZXRJbmNpZGVudCgkaW5jaWRlbnRJZDogSW50ISkgewogICAgICBpbmNpZGVudHMoaW5jaWRlbnRJZDogJGluY2lkZW50SWQpIHsKICAgICAgICBlZGdlcyB7CiAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgaWQKICAgICAgICAgICAgaW5jaWRlbnRJZAogICAgICAgICAgICBzdGF0dXMgeyBuYW1lIH0KICAgICAgICAgICAgcHJpb3JpdHkKICAgICAgICAgICAgcHJpb3JpdHlPdmVycmlkZQogICAgICAgICAgICBjcmVhdGVkCiAgICAgICAgICAgIGNoYW5nZWQKICAgICAgICAgICAgcHJkCiAgICAgICAgICAgIGNyZAogICAgICAgICAgICBzcmQKICAgICAgICAgICAgZnJkCiAgICAgICAgICAgIGVtdQogICAgICAgICAgICBzdG9wcGVkUmVhc29uCiAgICAgICAgICAgIHJhdGluZwogICAgICAgICAgICBwYWNrYWdlcyB7CiAgICAgICAgICAgICAgZWRnZXMgewogICAgICAgICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgICAgICAgIG5hbWUKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgY2hhbm5lbHMgewogICAgICAgICAgICAgIGVkZ2VzIHsKICAgICAgICAgICAgICAgIG5vZGUgewogICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICAgIHByb2plY3QgeyBuYW1lIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgY2F0ZWdvcmllcyB7CiAgICAgICAgICAgICAgZWRnZXMgewogICAgICAgICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgICAgICAgIG5hbWUKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgYnVpbGRzIHsKICAgICAgICAgICAgICBlZGdlcyB7CiAgICAgICAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgICAgICAgaWQKICAgICAgICAgICAgICAgICAgc3RhdHVzIHsgbmFtZSB9CiAgICAgICAgICAgICAgICAgIHByb2plY3QgeyBuYW1lIH0KICAgICAgICAgICAgICAgICAgcGFja2FnZSB7IG5hbWUgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgfQogICAgICAgIH0KICAgICAgfQogICAgfQogICAgIiIiCiAgICByZXMgPSBleGVjdXRlX2dyYXBocWwocSwgeyJpbmNpZGVudElkIjogaWlkfSkKICAgIGlmICJlcnJvciIgaW4gcmVzOgogICAgICAgIHJldHVybiByZXMKICAgIGVkZ2VzID0gcmVzLmdldCgiZGF0YSIsIHt9KS5nZXQoImluY2lkZW50cyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICBpZiBub3QgZWRnZXM6CiAgICAgICAgcmV0dXJuIHsiZm91bmQiOiBGYWxzZSwgImluY2lkZW50SWQiOiBpaWQsICJtZXNzYWdlIjogZiJJbmNpZGVudCB7aWlkfSBub3QgZm91bmQifQogICAgbm9kZSA9IGVkZ2VzWzBdLmdldCgibm9kZSIsIHt9KQogICAgIyBTaW1wbGlmeSBlZGdlcyBzdHJ1Y3R1cmUKICAgIGlmICJwYWNrYWdlcyIgaW4gbm9kZSBhbmQgImVkZ2VzIiBpbiBub2RlWyJwYWNrYWdlcyJdOgogICAgICAgIG5vZGVbInBhY2thZ2VzIl0gPSBbcFsibm9kZSJdWyJuYW1lIl0gZm9yIHAgaW4gbm9kZVsicGFja2FnZXMiXVsiZWRnZXMiXSBpZiAibm9kZSIgaW4gcCBhbmQgIm5hbWUiIGluIHBbIm5vZGUiXV0KICAgIGlmICJjaGFubmVscyIgaW4gbm9kZSBhbmQgImVkZ2VzIiBpbiBub2RlWyJjaGFubmVscyJdOgogICAgICAgIG5vZGVbImNoYW5uZWxzIl0gPSBbY1sibm9kZSJdWyJuYW1lIl0gZm9yIGMgaW4gbm9kZVsiY2hhbm5lbHMiXVsiZWRnZXMiXSBpZiAibm9kZSIgaW4gYyBhbmQgIm5hbWUiIGluIGNbIm5vZGUiXV0KICAgIGlmICJjYXRlZ29yaWVzIiBpbiBub2RlIGFuZCAiZWRnZXMiIGluIG5vZGVbImNhdGVnb3JpZXMiXToKICAgICAgICBub2RlWyJjYXRlZ29yaWVzIl0gPSBbY1sibm9kZSJdWyJuYW1lIl0gZm9yIGMgaW4gbm9kZVsiY2F0ZWdvcmllcyJdWyJlZGdlcyJdIGlmICJub2RlIiBpbiBjIGFuZCAibmFtZSIgaW4gY1sibm9kZSJdXQogICAgcmV0dXJuIHsiZm91bmQiOiBUcnVlLCAiaW5jaWRlbnQiOiBub2RlfQoKZGVmIHNlYXJjaF9pbmNpZGVudHMocGFja2FnZT1Ob25lLCBzdGF0dXM9Tm9uZSwgcHJpb3JpdHlfZ3RlPU5vbmUsIGZpcnN0PTEwKToKICAgIGxpbWl0ID0gbWluKGludChmaXJzdCBvciAxMCksIDUwKQogICAgcSA9ICIiIgogICAgcXVlcnkgU2VhcmNoSW5jaWRlbnRzKCRwYWNrYWdlOiBTdHJpbmcsICRzdGF0dXM6IFN0cmluZywgJHByaW9yaXR5R3RlOiBJbnQsICRmaXJzdDogSW50KSB7CiAgICAgIGluY2lkZW50cygKICAgICAgICBpbmNpZGVudHBhY2thZ2VzX1BhY2thZ2VfTmFtZV9JY29udGFpbnM6ICRwYWNrYWdlLAogICAgICAgIHN0YXR1c19OYW1lX0lleGFjdDogJHN0YXR1cywKICAgICAgICBwcmlvcml0eV9HdGU6ICRwcmlvcml0eUd0ZSwKICAgICAgICBmaXJzdDogJGZpcnN0CiAgICAgICkgewogICAgICAgIGVkZ2VzIHsKICAgICAgICAgIG5vZGUgewogICAgICAgICAgICBpZAogICAgICAgICAgICBpbmNpZGVudElkCiAgICAgICAgICAgIHN0YXR1cyB7IG5hbWUgfQogICAgICAgICAgICBwcmlvcml0eQogICAgICAgICAgICBjcmVhdGVkCiAgICAgICAgICAgIGNoYW5nZWQKICAgICAgICAgICAgcGFja2FnZXMgewogICAgICAgICAgICAgIGVkZ2VzIHsKICAgICAgICAgICAgICAgIG5vZGUgewogICAgICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIGNoYW5uZWxzIHsKICAgICAgICAgICAgICBlZGdlcyB7CiAgICAgICAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgICAgICAgbmFtZQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgfQogICAgICAgIH0KICAgICAgfQogICAgfQogICAgIiIiCiAgICB2YXJzX2RpY3QgPSB7ImZpcnN0IjogbGltaXR9CiAgICBpZiBwYWNrYWdlOgogICAgICAgIHZhcnNfZGljdFsicGFja2FnZSJdID0gcGFja2FnZS5zdHJpcCgpCiAgICBpZiBzdGF0dXM6CiAgICAgICAgdmFyc19kaWN0WyJzdGF0dXMiXSA9IHN0YXR1cy5zdHJpcCgpCiAgICBpZiBwcmlvcml0eV9ndGUgaXMgbm90IE5vbmU6CiAgICAgICAgdHJ5OgogICAgICAgICAgICB2YXJzX2RpY3RbInByaW9yaXR5R3RlIl0gPSBpbnQocHJpb3JpdHlfZ3RlKQogICAgICAgIGV4Y2VwdCAoVmFsdWVFcnJvciwgVHlwZUVycm9yKToKICAgICAgICAgICAgcGFzcwoKICAgIHJlcyA9IGV4ZWN1dGVfZ3JhcGhxbChxLCB2YXJzX2RpY3QpCiAgICBpZiAiZXJyb3IiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCgogICAgZWRnZXMgPSByZXMuZ2V0KCJkYXRhIiwge30pLmdldCgiaW5jaWRlbnRzIiwge30pLmdldCgiZWRnZXMiLCBbXSkKICAgIGluY2lkZW50cyA9IFtdCiAgICBmb3IgZWRnZSBpbiBlZGdlczoKICAgICAgICBub2RlID0gZWRnZS5nZXQoIm5vZGUiLCB7fSkKICAgICAgICBpZiAicGFja2FnZXMiIGluIG5vZGUgYW5kICJlZGdlcyIgaW4gbm9kZVsicGFja2FnZXMiXToKICAgICAgICAgICAgbm9kZVsicGFja2FnZXMiXSA9IFtwWyJub2RlIl1bIm5hbWUiXSBmb3IgcCBpbiBub2RlWyJwYWNrYWdlcyJdWyJlZGdlcyJdIGlmICJub2RlIiBpbiBwIGFuZCAibmFtZSIgaW4gcFsibm9kZSJdXQogICAgICAgIGlmICJjaGFubmVscyIgaW4gbm9kZSBhbmQgImVkZ2VzIiBpbiBub2RlWyJjaGFubmVscyJdOgogICAgICAgICAgICBub2RlWyJjaGFubmVscyJdID0gW2NbIm5vZGUiXVsibmFtZSJdIGZvciBjIGluIG5vZGVbImNoYW5uZWxzIl1bImVkZ2VzIl0gaWYgIm5vZGUiIGluIGMgYW5kICJuYW1lIiBpbiBjWyJub2RlIl1dCiAgICAgICAgaW5jaWRlbnRzLmFwcGVuZChub2RlKQoKICAgIHJldHVybiB7ImNvdW50IjogbGVuKGluY2lkZW50cyksICJpbmNpZGVudHMiOiBpbmNpZGVudHN9CgpkZWYgZ2V0X3JlcXVlc3QocmVxdWVzdF9pZCk6CiAgICByaWQgPSBub3JtYWxpemVfaWRlbnRpZmllcihyZXF1ZXN0X2lkKQogICAgaWYgbm90IGlzaW5zdGFuY2UocmlkLCBpbnQpOgogICAgICAgIHJldHVybiB7ImVycm9yIjogZiJJbnZhbGlkIHJlcXVlc3QgSUQgZm9ybWF0OiB7cmVxdWVzdF9pZH0ifQoKICAgIHEgPSAiIiIKICAgIHF1ZXJ5IEdldFJlcXVlc3QoJHJlcXVlc3RJZDogSW50ISkgewogICAgICByZXF1ZXN0cyhyZXF1ZXN0SWQ6ICRyZXF1ZXN0SWQpIHsKICAgICAgICBlZGdlcyB7CiAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgaWQKICAgICAgICAgICAgcmVxdWVzdElkCiAgICAgICAgICAgIGtpbmQKICAgICAgICAgICAgc3RhdHVzIHsgbmFtZSB9CiAgICAgICAgICAgIGluY2lkZW50IHsgaW5jaWRlbnRJZCB9CiAgICAgICAgICAgIGNhdGVnb3J5IHsgbmFtZSB9CiAgICAgICAgICAgIHN1cGVyc2VkZWRCeSB7IHJlcXVlc3RJZCB9CiAgICAgICAgICB9CiAgICAgICAgfQogICAgICB9CiAgICB9CiAgICAiIiIKICAgIHJlcyA9IGV4ZWN1dGVfZ3JhcGhxbChxLCB7InJlcXVlc3RJZCI6IHJpZH0pCiAgICBpZiAiZXJyb3IiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCiAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJyZXF1ZXN0cyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICBpZiBub3QgZWRnZXM6CiAgICAgICAgcmV0dXJuIHsiZm91bmQiOiBGYWxzZSwgInJlcXVlc3RJZCI6IHJpZCwgIm1lc3NhZ2UiOiBmIlJlcXVlc3Qge3JpZH0gbm90IGZvdW5kIn0KICAgIHJldHVybiB7ImZvdW5kIjogVHJ1ZSwgInJlcXVlc3QiOiBlZGdlc1swXS5nZXQoIm5vZGUiLCB7fSl9CgpkZWYgc2VhcmNoX3JlcXVlc3RzKGluY2lkZW50X2lkPU5vbmUsIHN0YXR1cz1Ob25lLCBraW5kPU5vbmUsIGZpcnN0PTEwKToKICAgIGxpbWl0ID0gbWluKGludChmaXJzdCBvciAxMCksIDUwKQogICAgcSA9ICIiIgogICAgcXVlcnkgU2VhcmNoUmVxdWVzdHMoJGluY2lkZW50SWQ6IEludCwgJHN0YXR1czogU3RyaW5nLCAka2luZDogU3RyaW5nLCAkZmlyc3Q6IEludCkgewogICAgICByZXF1ZXN0cygKICAgICAgICBpbmNpZGVudF9JbmNpZGVudElkOiAkaW5jaWRlbnRJZCwKICAgICAgICBzdGF0dXNfTmFtZV9JZXhhY3Q6ICRzdGF0dXMsCiAgICAgICAga2luZDogJGtpbmQsCiAgICAgICAgZmlyc3Q6ICRmaXJzdAogICAgICApIHsKICAgICAgICBlZGdlcyB7CiAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgaWQKICAgICAgICAgICAgcmVxdWVzdElkCiAgICAgICAgICAgIGtpbmQKICAgICAgICAgICAgc3RhdHVzIHsgbmFtZSB9CiAgICAgICAgICAgIGluY2lkZW50IHsgaW5jaWRlbnRJZCB9CiAgICAgICAgICAgIGNhdGVnb3J5IHsgbmFtZSB9CiAgICAgICAgICB9CiAgICAgICAgfQogICAgICB9CiAgICB9CiAgICAiIiIKICAgIHZhcnNfZGljdCA9IHsiZmlyc3QiOiBsaW1pdH0KICAgIGlmIGluY2lkZW50X2lkIGlzIG5vdCBOb25lOgogICAgICAgIGlpZCA9IG5vcm1hbGl6ZV9pZGVudGlmaWVyKGluY2lkZW50X2lkKQogICAgICAgIGlmIGlzaW5zdGFuY2UoaWlkLCBpbnQpOgogICAgICAgICAgICB2YXJzX2RpY3RbImluY2lkZW50SWQiXSA9IGlpZAogICAgaWYgc3RhdHVzOgogICAgICAgIHZhcnNfZGljdFsic3RhdHVzIl0gPSBzdGF0dXMuc3RyaXAoKQogICAgaWYga2luZDoKICAgICAgICB2YXJzX2RpY3RbImtpbmQiXSA9IGtpbmQuc3RyaXAoKQoKICAgIHJlcyA9IGV4ZWN1dGVfZ3JhcGhxbChxLCB2YXJzX2RpY3QpCiAgICBpZiAiZXJyb3IiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCiAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJyZXF1ZXN0cyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICByZXF1ZXN0cyA9IFtlZGdlLmdldCgibm9kZSIsIHt9KSBmb3IgZWRnZSBpbiBlZGdlc10KICAgIHJldHVybiB7ImNvdW50IjogbGVuKHJlcXVlc3RzKSwgInJlcXVlc3RzIjogcmVxdWVzdHN9CgpkZWYgc2VhcmNoX3BhY2thZ2VzKG5hbWU9Tm9uZSwgcHJvamVjdD1Ob25lLCBmaXJzdD0xMCk6CiAgICBsaW1pdCA9IG1pbihpbnQoZmlyc3Qgb3IgMTApLCA1MCkKICAgIHEgPSAiIiIKICAgIHF1ZXJ5IFNlYXJjaFBhY2thZ2VzKCRuYW1lOiBTdHJpbmcsICRwcm9qZWN0OiBTdHJpbmcsICRmaXJzdDogSW50KSB7CiAgICAgIHBhY2thZ2VzKAogICAgICAgIG5hbWVfSWV4YWN0OiAkbmFtZSwKICAgICAgICBjaGFubmVsc291cmNlX1Byb2plY3RfTmFtZV9JZXhhY3Q6ICRwcm9qZWN0LAogICAgICAgIGZpcnN0OiAkZmlyc3QKICAgICAgKSB7CiAgICAgICAgZWRnZXMgewogICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgIGlkCiAgICAgICAgICAgIG5hbWUKICAgICAgICAgIH0KICAgICAgICB9CiAgICAgIH0KICAgIH0KICAgICIiIgogICAgdmFyc19kaWN0ID0geyJmaXJzdCI6IGxpbWl0fQogICAgaWYgbmFtZToKICAgICAgICB2YXJzX2RpY3RbIm5hbWUiXSA9IG5hbWUuc3RyaXAoKQogICAgaWYgcHJvamVjdDoKICAgICAgICB2YXJzX2RpY3RbInByb2plY3QiXSA9IHByb2plY3Quc3RyaXAoKQoKICAgIHJlcyA9IGV4ZWN1dGVfZ3JhcGhxbChxLCB2YXJzX2RpY3QpCiAgICBpZiAiZXJyb3IiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCiAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJwYWNrYWdlcyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICBwa2dzID0gW2VkZ2UuZ2V0KCJub2RlIiwge30pIGZvciBlZGdlIGluIGVkZ2VzXQogICAgcmV0dXJuIHsiY291bnQiOiBsZW4ocGtncyksICJwYWNrYWdlcyI6IHBrZ3N9CgpkZWYgZ2V0X3BhY2thZ2VfbWFpbnRhaW5lcnMocGFja2FnZV9uYW1lLCBmaXJzdD0yMCk6CiAgICBsaW1pdCA9IG1pbihpbnQoZmlyc3Qgb3IgMjApLCA1MCkKICAgIHEgPSAiIiIKICAgIHF1ZXJ5IEdldE1haW50YWluZXJzKCRwYWNrYWdlOiBTdHJpbmchLCAkZmlyc3Q6IEludCkgewogICAgICBtYWludGFpbmVycygKICAgICAgICBwYWNrYWdlX05hbWVfSWV4YWN0OiAkcGFja2FnZSwKICAgICAgICBmaXJzdDogJGZpcnN0CiAgICAgICkgewogICAgICAgIGVkZ2VzIHsKICAgICAgICAgIG5vZGUgewogICAgICAgICAgICBpZAogICAgICAgICAgICByb2xlCiAgICAgICAgICAgIHR5cGUKICAgICAgICAgICAgY29kZXN0cmVhbSB7IG5hbWUgfQogICAgICAgICAgICBwZXJzb24gewogICAgICAgICAgICAgIHVzZXJuYW1lCiAgICAgICAgICAgICAgZmlyc3ROYW1lCiAgICAgICAgICAgICAgbGFzdE5hbWUKICAgICAgICAgICAgICBlbWFpbAogICAgICAgICAgICB9CiAgICAgICAgICAgIGdyb3VwIHsKICAgICAgICAgICAgICBuYW1lCiAgICAgICAgICAgIH0KICAgICAgICAgIH0KICAgICAgICB9CiAgICAgIH0KICAgIH0KICAgICIiIgogICAgcmVzID0gZXhlY3V0ZV9ncmFwaHFsKHEsIHsicGFja2FnZSI6IHBhY2thZ2VfbmFtZS5zdHJpcCgpLCAiZmlyc3QiOiBsaW1pdH0pCiAgICBpZiAiZXJyb3IiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCiAgICBlZGdlcyA9IHJlcy5nZXQoImRhdGEiLCB7fSkuZ2V0KCJtYWludGFpbmVycyIsIHt9KS5nZXQoImVkZ2VzIiwgW10pCiAgICBtYWludGFpbmVycyA9IFtlZGdlLmdldCgibm9kZSIsIHt9KSBmb3IgZWRnZSBpbiBlZGdlc10KICAgIHJldHVybiB7InBhY2thZ2UiOiBwYWNrYWdlX25hbWUsICJjb3VudCI6IGxlbihtYWludGFpbmVycyksICJtYWludGFpbmVycyI6IG1haW50YWluZXJzfQoKZGVmIHNlYXJjaF9wcm9kdWN0cyhuYW1lPU5vbmUsIGNwZT1Ob25lLCBmaXJzdD0xMCk6CiAgICBsaW1pdCA9IG1pbihpbnQoZmlyc3Qgb3IgMTApLCA1MCkKICAgIHEgPSAiIiIKICAgIHF1ZXJ5IFNlYXJjaFByb2R1Y3RzKCRuYW1lOiBTdHJpbmcsICRjcGU6IFN0cmluZywgJGZpcnN0OiBJbnQpIHsKICAgICAgcHJvZHVjdHMoCiAgICAgICAgbmFtZV9JY29udGFpbnM6ICRuYW1lLAogICAgICAgIGNwZV9JY29udGFpbnM6ICRjcGUsCiAgICAgICAgZmlyc3Q6ICRmaXJzdAogICAgICApIHsKICAgICAgICBlZGdlcyB7CiAgICAgICAgICBub2RlIHsKICAgICAgICAgICAgaWQKICAgICAgICAgICAgbmFtZQogICAgICAgICAgICBjcGUKICAgICAgICAgICAgYmFzZVZlcnNpb24KICAgICAgICAgICAgcGF0Y2hsZXZlbAogICAgICAgICAgICBkZWxldGVkCiAgICAgICAgICB9CiAgICAgICAgfQogICAgICB9CiAgICB9CiAgICAiIiIKICAgIHZhcnNfZGljdCA9IHsiZmlyc3QiOiBsaW1pdH0KICAgIGlmIG5hbWU6CiAgICAgICAgdmFyc19kaWN0WyJuYW1lIl0gPSBuYW1lLnN0cmlwKCkKICAgIGlmIGNwZToKICAgICAgICB2YXJzX2RpY3RbImNwZSJdID0gY3BlLnN0cmlwKCkKCiAgICByZXMgPSBleGVjdXRlX2dyYXBocWwocSwgdmFyc19kaWN0KQogICAgaWYgImVycm9yIiBpbiByZXM6CiAgICAgICAgcmV0dXJuIHJlcwogICAgZWRnZXMgPSByZXMuZ2V0KCJkYXRhIiwge30pLmdldCgicHJvZHVjdHMiLCB7fSkuZ2V0KCJlZGdlcyIsIFtdKQogICAgcHJvZHVjdHMgPSBbZWRnZS5nZXQoIm5vZGUiLCB7fSkgZm9yIGVkZ2UgaW4gZWRnZXNdCiAgICByZXR1cm4geyJjb3VudCI6IGxlbihwcm9kdWN0cyksICJwcm9kdWN0cyI6IHByb2R1Y3RzfQoKZGVmIHNlYXJjaF9jaGFubmVscyhuYW1lPU5vbmUsIHByb2plY3Q9Tm9uZSwgZmlyc3Q9MTApOgogICAgbGltaXQgPSBtaW4oaW50KGZpcnN0IG9yIDEwKSwgNTApCiAgICBxID0gIiIiCiAgICBxdWVyeSBTZWFyY2hDaGFubmVscygkbmFtZTogU3RyaW5nLCAkcHJvamVjdDogU3RyaW5nLCAkZmlyc3Q6IEludCkgewogICAgICBjaGFubmVscygKICAgICAgICBuYW1lOiAkbmFtZSwKICAgICAgICBwcm9qZWN0X05hbWU6ICRwcm9qZWN0LAogICAgICAgIGZpcnN0OiAkZmlyc3QKICAgICAgKSB7CiAgICAgICAgZWRnZXMgewogICAgICAgICAgbm9kZSB7CiAgICAgICAgICAgIGlkCiAgICAgICAgICAgIG5hbWUKICAgICAgICAgICAgcHJvamVjdCB7IG5hbWUgfQogICAgICAgICAgICBkZWxldGVkCiAgICAgICAgICAgIGRpc2FibGVkCiAgICAgICAgICB9CiAgICAgICAgfQogICAgICB9CiAgICB9CiAgICAiIiIKICAgIHZhcnNfZGljdCA9IHsiZmlyc3QiOiBsaW1pdH0KICAgIGlmIG5hbWU6CiAgICAgICAgdmFyc19kaWN0WyJuYW1lIl0gPSBuYW1lLnN0cmlwKCkKICAgIGlmIHByb2plY3Q6CiAgICAgICAgdmFyc19kaWN0WyJwcm9qZWN0Il0gPSBwcm9qZWN0LnN0cmlwKCkKCiAgICByZXMgPSBleGVjdXRlX2dyYXBocWwocSwgdmFyc19kaWN0KQogICAgaWYgImVycm9yIiBpbiByZXM6CiAgICAgICAgcmV0dXJuIHJlcwogICAgZWRnZXMgPSByZXMuZ2V0KCJkYXRhIiwge30pLmdldCgiY2hhbm5lbHMiLCB7fSkuZ2V0KCJlZGdlcyIsIFtdKQogICAgY2hhbm5lbHMgPSBbZWRnZS5nZXQoIm5vZGUiLCB7fSkgZm9yIGVkZ2UgaW4gZWRnZXNdCiAgICByZXR1cm4geyJjb3VudCI6IGxlbihjaGFubmVscyksICJjaGFubmVscyI6IGNoYW5uZWxzfQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2luY2lkZW50IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgZGV0YWlsZWQgaW5mb3JtYXRpb24gYWJvdXQgYSBtYWludGVuYW5jZSBpbmNpZGVudCBieSBpdHMgSUQgKGUuZy4gNDczNDUpLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJpbmNpZGVudF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsiaW50ZWdlciIsICJzdHJpbmciXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIGluY2lkZW50IElEIG51bWJlciAoZS5nLiA0NzM0NSkuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImluY2lkZW50X2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9pbmNpZGVudHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggbWFpbnRlbmFuY2UgaW5jaWRlbnRzIGJ5IHBhY2thZ2UgbmFtZSwgc3RhdHVzLCBvciBtaW5pbXVtIHByaW9yaXR5LiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJwYWNrYWdlIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBwYWNrYWdlIG5hbWUgc3Vic3RyaW5nIChlLmcuICdrZXJuZWwnLCAnTW96aWxsYVRodW5kZXJiaXJkJykuIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJzdGF0dXMiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IGluY2lkZW50IHN0YXR1cyAoZS5nLiAnYWN0aXZlJywgJ2RvbmUnLCAnYXBwcm92ZWQnKS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInByaW9yaXR5X2d0ZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IG1pbmltdW0gcHJpb3JpdHkgaW50ZWdlciB2YWx1ZS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImZpcnN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBpbmNpZGVudHMgdG8gcmV0dXJuIChkZWZhdWx0OiAxMCwgbWF4OiA1MCkuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcmVxdWVzdCIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGluZm9ybWF0aW9uIGFib3V0IGEgbWFpbnRlbmFuY2UgcmVxdWVzdCBieSBpdHMgcmVxdWVzdCBJRC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicmVxdWVzdF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsiaW50ZWdlciIsICJzdHJpbmciXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIG1haW50ZW5hbmNlIHJlcXVlc3QgSUQgKGUuZy4gNDA1ODMyKS4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicmVxdWVzdF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJzZWFyY2hfcmVxdWVzdHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggbWFpbnRlbmFuY2UgcmVxdWVzdHMgYnkgaW5jaWRlbnQgSUQsIHN0YXR1cywgb3IgcmVxdWVzdCBraW5kLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJpbmNpZGVudF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsiaW50ZWdlciIsICJzdHJpbmciXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIHJlcXVlc3RzIGFzc29jaWF0ZWQgd2l0aCBhbiBpbmNpZGVudCBJRC4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInN0YXR1cyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgc3RhdHVzIChlLmcuICduZXcnLCAncmV2aWV3JywgJ2FjY2VwdGVkJywgJ3Jldm9rZWQnLCAnZGVjbGluZWQnKS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImtpbmQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHJlcXVlc3Qga2luZCAoZS5nLiAnQVInLCAnU1InLCAnRFInLCAnTVInKS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImZpcnN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiByZXF1ZXN0cyB0byByZXR1cm4gKGRlZmF1bHQ6IDEwLCBtYXg6IDUwKS4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9wYWNrYWdlcyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBwYWNrYWdlcyB0cmFja2VkIGluIFNNRUxUIGJ5IHBhY2thZ2UgbmFtZSBvciBjaGFubmVsIHNvdXJjZSBwcm9qZWN0LiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJuYW1lIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkV4YWN0IHBhY2thZ2UgbmFtZSB0byBzZWFyY2ggZm9yLiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAicHJvamVjdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJDaGFubmVsIHNvdXJjZSBwcm9qZWN0IG5hbWUuIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJmaXJzdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2YgcGFja2FnZXMgdG8gcmV0dXJuIChkZWZhdWx0OiAxMCwgbWF4OiA1MCkuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcGFja2FnZV9tYWludGFpbmVycyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxvb2t1cCBtYWludGFpbmVycyBhbmQgbWFpbnRhaW5lciBncm91cHMgcmVzcG9uc2libGUgZm9yIGEgZ2l2ZW4gcGFja2FnZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicGFja2FnZV9uYW1lIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkV4YWN0IHBhY2thZ2UgbmFtZSAoZS5nLiAnTW96aWxsYVRodW5kZXJiaXJkJywgJ2tlcm5lbC1kZWZhdWx0JykuIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJmaXJzdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2YgbWFpbnRhaW5lciByZWNvcmRzIHRvIHJldHVybiAoZGVmYXVsdDogMjApLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwYWNrYWdlX25hbWUiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAic2VhcmNoX3Byb2R1Y3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIFNVU0UgcHJvZHVjdHMgdHJhY2tlZCBpbiBTTUVMVCBieSBwcm9kdWN0IG5hbWUgc3Vic3RyaW5nIG9yIENQRS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAibmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJQcm9kdWN0IG5hbWUgc3Vic3RyaW5nIChlLmcuICdTTEVTJywgJ1NMRS1NaWNybycpLiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiY3BlIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIkNQRSBpZGVudGlmaWVyIHN1YnN0cmluZy4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImZpcnN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBwcm9kdWN0cyB0byByZXR1cm4gKGRlZmF1bHQ6IDEwLCBtYXg6IDUwKS4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9jaGFubmVscyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBtYWludGVuYW5jZSBjaGFubmVscyBieSBuYW1lIG9yIHByb2plY3QgbmFtZS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAibmFtZSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJDaGFubmVsIG5hbWUuIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJwcm9qZWN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlByb2plY3QgbmFtZS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImZpcnN0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBjaGFubmVscyB0byByZXR1cm4gKGRlZmF1bHQ6IDEwLCBtYXg6IDUwKS4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImV4ZWN1dGVfc21lbHRfcXVlcnkiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJFeGVjdXRlIGFuIGFyYml0cmFyeSBHcmFwaFFMIHF1ZXJ5IGFnYWluc3QgdGhlIFNNRUxUIEdyYXBoUUwgQVBJIGVuZHBvaW50LiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJxdWVyeSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJHcmFwaFFMIHF1ZXJ5IHN0cmluZy4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInZhcmlhYmxlcyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJPcHRpb25hbCB2YXJpYWJsZXMgZGljdGlvbmFyeSBmb3IgdGhlIEdyYXBoUUwgcXVlcnkuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInF1ZXJ5Il0KICAgICAgICB9CiAgICB9Cl0KCmRlZiBjYWxsX3Rvb2wobmFtZSwgYXJndW1lbnRzKToKICAgIGlmIG5hbWUgPT0gImdldF9pbmNpZGVudCI6CiAgICAgICAgcmV0dXJuIGdldF9pbmNpZGVudChhcmd1bWVudHMuZ2V0KCJpbmNpZGVudF9pZCIpKQogICAgZWxpZiBuYW1lID09ICJzZWFyY2hfaW5jaWRlbnRzIjoKICAgICAgICByZXR1cm4gc2VhcmNoX2luY2lkZW50cygKICAgICAgICAgICAgcGFja2FnZT1hcmd1bWVudHMuZ2V0KCJwYWNrYWdlIiksCiAgICAgICAgICAgIHN0YXR1cz1hcmd1bWVudHMuZ2V0KCJzdGF0dXMiKSwKICAgICAgICAgICAgcHJpb3JpdHlfZ3RlPWFyZ3VtZW50cy5nZXQoInByaW9yaXR5X2d0ZSIpLAogICAgICAgICAgICBmaXJzdD1hcmd1bWVudHMuZ2V0KCJmaXJzdCIsIDEwKQogICAgICAgICkKICAgIGVsaWYgbmFtZSA9PSAiZ2V0X3JlcXVlc3QiOgogICAgICAgIHJldHVybiBnZXRfcmVxdWVzdChhcmd1bWVudHMuZ2V0KCJyZXF1ZXN0X2lkIikpCiAgICBlbGlmIG5hbWUgPT0gInNlYXJjaF9yZXF1ZXN0cyI6CiAgICAgICAgcmV0dXJuIHNlYXJjaF9yZXF1ZXN0cygKICAgICAgICAgICAgaW5jaWRlbnRfaWQ9YXJndW1lbnRzLmdldCgiaW5jaWRlbnRfaWQiKSwKICAgICAgICAgICAgc3RhdHVzPWFyZ3VtZW50cy5nZXQoInN0YXR1cyIpLAogICAgICAgICAgICBraW5kPWFyZ3VtZW50cy5nZXQoImtpbmQiKSwKICAgICAgICAgICAgZmlyc3Q9YXJndW1lbnRzLmdldCgiZmlyc3QiLCAxMCkKICAgICAgICApCiAgICBlbGlmIG5hbWUgPT0gInNlYXJjaF9wYWNrYWdlcyI6CiAgICAgICAgcmV0dXJuIHNlYXJjaF9wYWNrYWdlcygKICAgICAgICAgICAgbmFtZT1hcmd1bWVudHMuZ2V0KCJuYW1lIiksCiAgICAgICAgICAgIHByb2plY3Q9YXJndW1lbnRzLmdldCgicHJvamVjdCIpLAogICAgICAgICAgICBmaXJzdD1hcmd1bWVudHMuZ2V0KCJmaXJzdCIsIDEwKQogICAgICAgICkKICAgIGVsaWYgbmFtZSA9PSAiZ2V0X3BhY2thZ2VfbWFpbnRhaW5lcnMiOgogICAgICAgIHJldHVybiBnZXRfcGFja2FnZV9tYWludGFpbmVycygKICAgICAgICAgICAgcGFja2FnZV9uYW1lPWFyZ3VtZW50cy5nZXQoInBhY2thZ2VfbmFtZSIpLAogICAgICAgICAgICBmaXJzdD1hcmd1bWVudHMuZ2V0KCJmaXJzdCIsIDIwKQogICAgICAgICkKICAgIGVsaWYgbmFtZSA9PSAic2VhcmNoX3Byb2R1Y3RzIjoKICAgICAgICByZXR1cm4gc2VhcmNoX3Byb2R1Y3RzKAogICAgICAgICAgICBuYW1lPWFyZ3VtZW50cy5nZXQoIm5hbWUiKSwKICAgICAgICAgICAgY3BlPWFyZ3VtZW50cy5nZXQoImNwZSIpLAogICAgICAgICAgICBmaXJzdD1hcmd1bWVudHMuZ2V0KCJmaXJzdCIsIDEwKQogICAgICAgICkKICAgIGVsaWYgbmFtZSA9PSAic2VhcmNoX2NoYW5uZWxzIjoKICAgICAgICByZXR1cm4gc2VhcmNoX2NoYW5uZWxzKAogICAgICAgICAgICBuYW1lPWFyZ3VtZW50cy5nZXQoIm5hbWUiKSwKICAgICAgICAgICAgcHJvamVjdD1hcmd1bWVudHMuZ2V0KCJwcm9qZWN0IiksCiAgICAgICAgICAgIGZpcnN0PWFyZ3VtZW50cy5nZXQoImZpcnN0IiwgMTApCiAgICAgICAgKQogICAgZWxpZiBuYW1lID09ICJleGVjdXRlX3NtZWx0X3F1ZXJ5IjoKICAgICAgICByZXR1cm4gZXhlY3V0ZV9ncmFwaHFsKAogICAgICAgICAgICBxdWVyeT1hcmd1bWVudHMuZ2V0KCJxdWVyeSIpLAogICAgICAgICAgICB2YXJpYWJsZXM9YXJndW1lbnRzLmdldCgidmFyaWFibGVzIikKICAgICAgICApCiAgICBlbHNlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogZiJVbmtub3duIHRvb2w6IHtuYW1lfSJ9CgpkZWYgbWFpbigpOgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lID0gbGluZS5zdHJpcCgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHRyeToKICAgICAgICAgICAgcmVxID0ganNvbi5sb2FkcyhsaW5lKQogICAgICAgIGV4Y2VwdCBqc29uLkpTT05EZWNvZGVFcnJvcjoKICAgICAgICAgICAgY29udGludWUKCiAgICAgICAgcmVxX2lkID0gcmVxLmdldCgiaWQiKQogICAgICAgIG1ldGhvZCA9IHJlcS5nZXQoIm1ldGhvZCIpCiAgICAgICAgcGFyYW1zID0gcmVxLmdldCgicGFyYW1zIiwge30pCgogICAgICAgIGlmIG1ldGhvZCA9PSAiaW5pdGlhbGl6ZSI6CiAgICAgICAgICAgIHJlc3AgPSB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAicHJvdG9jb2xWZXJzaW9uIjogIjIwMjQtMTEtMDUiLAogICAgICAgICAgICAgICAgICAgICJjYXBhYmlsaXRpZXMiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJ0b29scyI6IHt9CiAgICAgICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICAgICAic2VydmVySW5mbyI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgIm5hbWUiOiAic21lbHQtc3VzZS1kZSIsCiAgICAgICAgICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogIjEuMC4wIgogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gIm5vdGlmaWNhdGlvbnMvaW5pdGlhbGl6ZWQiOgogICAgICAgICAgICBwYXNzCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICJ0b29scyI6IFRPT0xTCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICAgICAgdG9vbF9uYW1lID0gcGFyYW1zLmdldCgibmFtZSIsICIiKQogICAgICAgICAgICB0b29sX2FyZ3MgPSBwYXJhbXMuZ2V0KCJhcmd1bWVudHMiLCB7fSkKCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJlcyA9IGNhbGxfdG9vbCh0b29sX25hbWUsIHRvb2xfYXJncykKICAgICAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UocmVzLCBsaXN0KToKICAgICAgICAgICAgICAgICAgICBlbnZlbG9wZSA9IHsiY291bnQiOiBsZW4ocmVzKSwgIml0ZW1zIjogcmVzfQogICAgICAgICAgICAgICAgZWxpZiBpc2luc3RhbmNlKHJlcywgZGljdCk6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSByZXMKICAgICAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSB7InJlc3VsdCI6IHJlc30KCiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhlbnZlbG9wZSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IGVudmVsb3BlLAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IEZhbHNlCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjogZiJFcnJvciBleGVjdXRpbmcgdG9vbCB7dG9vbF9uYW1lfToge3N0cihlKX0iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IHsiZXJyb3IiOiBzdHIoZSl9LAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IFRydWUKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiByZXFfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIGVycl9yZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJlcnJvciI6IHsKICAgICAgICAgICAgICAgICAgICAiY29kZSI6IC0zMjYwMSwKICAgICAgICAgICAgICAgICAgICAibWVzc2FnZSI6IGYiTWV0aG9kICd7bWV0aG9kfScgbm90IGZvdW5kIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhlcnJfcmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'sd_suse_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKU1VTRSBTZXJ2aWNlIERlc2sgKHNkLnN1c2UuY29tKSBNQ1AgU2VydmVyIEJyaWRnZQpQcm92aWRlcyB0b29scyB0byBpbnRlcmFjdCB3aXRoIEppcmEgU2VydmljZSBNYW5hZ2VtZW50IC8gU2VydmljZSBEZXNrIG9uIHNkLnN1c2UuY29tLgpJbXBsZW1lbnRzIGR1YWwtY2hhbm5lbCByb3V0ZSBjYXNjYWRpbmcgKENvcmUgQVBJIHZzIFNlcnZpY2UgRGVzayBBUEkpIGFuZCBlbnRpdHkgbm9ybWFsaXphdGlvbi4KIiIiCgppbXBvcnQgb3MKaW1wb3J0IHN5cwppbXBvcnQganNvbgppbXBvcnQgcmUKaW1wb3J0IHVybGxpYi5yZXF1ZXN0CmltcG9ydCB1cmxsaWIucGFyc2UKaW1wb3J0IHVybGxpYi5lcnJvcgppbXBvcnQgc3NsCgpkZWYgcmVzb2x2ZV9hY3RpdmVfY3JlZGVudGlhbCgpOgogICAgIiIiRHluYW1pY2FsbHkgcmVzb2x2ZXMgY3JlZGVudGlhbHMgZnJvbSBlbnZpcm9ubWVudC4iIiIKICAgIGJhc2VfdXJsID0gb3MuZW52aXJvbi5nZXQoIlNEX1NVU0VfVVJMIiwgImh0dHBzOi8vc2Quc3VzZS5jb20iKS5yc3RyaXAoIi8iKQogICAgdG9rZW4gPSAoCiAgICAgICAgb3MuZW52aXJvbi5nZXQoIlNEX1NVU0VfUEFUIiwgIiIpCiAgICAgICAgb3Igb3MuZW52aXJvbi5nZXQoIlNEX1NVU0VfVE9LRU4iLCAiIikKICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiU0RfUEFUIiwgIiIpCiAgICAgICAgb3Igb3MuZW52aXJvbi5nZXQoIkpJUkFfUEVSU09OQUxfVE9LRU4iLCAiIikKICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiSklSQV9QQVQiLCAiIikKICAgICkKICAgIHJldHVybiBiYXNlX3VybCwgdG9rZW4KCmRlZiBub3JtYWxpemVfZW50aXR5X2lkZW50aWZpZXIocmF3X2lkZW50aWZpZXIpOgogICAgIiIiRXh0cmFjdHMgc3RhbmRhcmQgaXNzdWUvcmVxdWVzdCBrZXkgKGUuZy4gU0QtMTIzNCkgZnJvbSByYXcgaW5wdXQgb3IgVVJMLiIiIgogICAgaWYgbm90IHJhd19pZGVudGlmaWVyOgogICAgICAgIHJldHVybiAiIgogICAgcmF3X3N0ciA9IHN0cihyYXdfaWRlbnRpZmllcikuc3RyaXAoKQogICAgbWF0Y2ggPSByZS5zZWFyY2gociIoW0EtWmEtel1bQS1aYS16MC05X10qLVxkKykiLCByYXdfc3RyKQogICAgaWYgbWF0Y2g6CiAgICAgICAgcmV0dXJuIG1hdGNoLmdyb3VwKDEpLnVwcGVyKCkKICAgIHJldHVybiByYXdfc3RyLnNwbGl0KCIvIilbLTFdLnN0cmlwKCkKCmRlZiBtYWtlX2h0dHBfcmVxdWVzdChlbmRwb2ludCwgbWV0aG9kPSJHRVQiLCBxdWVyeV9wYXJhbXM9Tm9uZSwgYm9keV9kYXRhPU5vbmUpOgogICAgYmFzZV91cmwsIHRva2VuID0gcmVzb2x2ZV9hY3RpdmVfY3JlZGVudGlhbCgpCiAgICBjbGVhbl9lbmRwb2ludCA9IGVuZHBvaW50LmxzdHJpcCgiLyIpCiAgICB1cmwgPSBmIntiYXNlX3VybH0ve2NsZWFuX2VuZHBvaW50fSIKICAgIAogICAgaWYgcXVlcnlfcGFyYW1zOgogICAgICAgIHBhcmFtc19maWx0ZXJlZCA9IHtrOiB2IGZvciBrLCB2IGluIHF1ZXJ5X3BhcmFtcy5pdGVtcygpIGlmIHYgaXMgbm90IE5vbmV9CiAgICAgICAgaWYgcGFyYW1zX2ZpbHRlcmVkOgogICAgICAgICAgICB1cmwgPSBmInt1cmx9P3t1cmxsaWIucGFyc2UudXJsZW5jb2RlKHBhcmFtc19maWx0ZXJlZCl9IgoKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkFjY2VwdCI6ICJhcHBsaWNhdGlvbi9qc29uIiwKICAgICAgICAiQ29udGVudC1UeXBlIjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJVc2VyLUFnZW50IjogIlNELVNVU0UtTUNQLUJyaWRnZS8xLjAiLAogICAgICAgICJYLUV4cGVyaW1lbnRhbEFwaSI6ICJvcHQtaW4iCiAgICB9CgogICAgaWYgdG9rZW46CiAgICAgICAgaWYgdG9rZW4uc3RhcnRzd2l0aCgiQmVhcmVyICIpOgogICAgICAgICAgICBoZWFkZXJzWyJBdXRob3JpemF0aW9uIl0gPSB0b2tlbgogICAgICAgIGVsaWYgIjoiIGluIHRva2VuOgogICAgICAgICAgICBpbXBvcnQgYmFzZTY0CiAgICAgICAgICAgIGVuY29kZWQgPSBiYXNlNjQuYjY0ZW5jb2RlKHRva2VuLmVuY29kZSgidXRmLTgiKSkuZGVjb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgIGhlYWRlcnNbIkF1dGhvcml6YXRpb24iXSA9IGYiQmFzaWMge2VuY29kZWR9IgogICAgICAgIGVsc2U6CiAgICAgICAgICAgIGhlYWRlcnNbIkF1dGhvcml6YXRpb24iXSA9IGYiQmVhcmVyIHt0b2tlbn0iCgogICAgZGF0YSA9IE5vbmUKICAgIGlmIGJvZHlfZGF0YSBpcyBub3QgTm9uZToKICAgICAgICBpZiBpc2luc3RhbmNlKGJvZHlfZGF0YSwgKGRpY3QsIGxpc3QpKToKICAgICAgICAgICAgZGF0YSA9IGpzb24uZHVtcHMoYm9keV9kYXRhKS5lbmNvZGUoInV0Zi04IikKICAgICAgICBlbGlmIGlzaW5zdGFuY2UoYm9keV9kYXRhLCBzdHIpOgogICAgICAgICAgICBkYXRhID0gYm9keV9kYXRhLmVuY29kZSgidXRmLTgiKQoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QodXJsLCBkYXRhPWRhdGEsIGhlYWRlcnM9aGVhZGVycywgbWV0aG9kPW1ldGhvZCkKCiAgICBjdHggPSBzc2wuY3JlYXRlX2RlZmF1bHRfY29udGV4dCgpCiAgICBjdHguY2hlY2tfaG9zdG5hbWUgPSBGYWxzZQogICAgY3R4LnZlcmlmeV9tb2RlID0gc3NsLkNFUlRfTk9ORQoKICAgIHRyeToKICAgICAgICB3aXRoIHVybGxpYi5yZXF1ZXN0LnVybG9wZW4ocmVxLCBjb250ZXh0PWN0eCwgdGltZW91dD0yNSkgYXMgcmVzcG9uc2U6CiAgICAgICAgICAgIHJlc19ib2R5ID0gcmVzcG9uc2UucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICBpZiBub3QgcmVzX2JvZHk6CiAgICAgICAgICAgICAgICByZXR1cm4geyJzdGF0dXMiOiAic3VjY2VzcyIsICJodHRwX3N0YXR1cyI6IHJlc3BvbnNlLnN0YXR1c30KICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgcmV0dXJuIGpzb24ubG9hZHMocmVzX2JvZHkpCiAgICAgICAgICAgIGV4Y2VwdCBqc29uLkpTT05EZWNvZGVFcnJvcjoKICAgICAgICAgICAgICAgIHJldHVybiB7InN0YXR1cyI6ICJzdWNjZXNzIiwgInJhd19yZXNwb25zZSI6IHJlc19ib2R5fQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9ICIiCiAgICAgICAgdHJ5OgogICAgICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHBhc3MKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiZXJyb3IiOiBUcnVlLAogICAgICAgICAgICAiaHR0cF9zdGF0dXMiOiBlLmNvZGUsCiAgICAgICAgICAgICJyZWFzb24iOiBlLnJlYXNvbiwKICAgICAgICAgICAgImVycm9yX2JvZHkiOiBlcnJfYm9keQogICAgICAgIH0KICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZToKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiZXJyb3IiOiBUcnVlLAogICAgICAgICAgICAiZXhjZXB0aW9uIjogc3RyKGUpCiAgICAgICAgfQoKZGVmIGhhbmRsZV9nZXRfcmVxdWVzdF9vcl9pc3N1ZShhcmdzKToKICAgICIiIgogICAgSEVVUklTVElDIEUgRHVhbC1DaGFubmVsIENhc2NhZGluZzoKICAgIEZpcnN0IHF1ZXJpZXMgSmlyYSBDb3JlIEFQSSAvcmVzdC9hcGkvMi9pc3N1ZS97a2V5fS4KICAgIElmIGl0IGZhaWxzIHdpdGggNDAxLCA0MDMsIDQwNCwgb3IgNTAwLCBjYXNjYWRlcyB0byBTZXJ2aWNlIERlc2sgQVBJIC9yZXN0L3NlcnZpY2VkZXNrYXBpL3JlcXVlc3Qve2tleX0uCiAgICAiIiIKICAgIHJhd19rZXkgPSBhcmdzLmdldCgiaXNzdWVfaWQiKSBvciBhcmdzLmdldCgicmVxdWVzdF9pZCIpIG9yIGFyZ3MuZ2V0KCJrZXkiLCAiIikKICAgIGtleSA9IG5vcm1hbGl6ZV9lbnRpdHlfaWRlbnRpZmllcihyYXdfa2V5KQogICAgaWYgbm90IGtleToKICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIGlzc3VlIG9yIHJlcXVlc3Qga2V5In0KCiAgICAjIEF0dGVtcHQgQ2hhbm5lbCAxOiBDb3JlIEFQSQogICAgY29yZV9yZXMgPSBtYWtlX2h0dHBfcmVxdWVzdChmInJlc3QvYXBpLzIvaXNzdWUve2tleX0iKQogICAgaWYgbm90IGNvcmVfcmVzLmdldCgiZXJyb3IiKToKICAgICAgICByZXR1cm4geyJjaGFubmVsIjogImppcmFfY29yZSIsICJrZXkiOiBrZXksICJkYXRhIjogY29yZV9yZXN9CgogICAgIyBBdHRlbXB0IENoYW5uZWwgMjogU2VydmljZSBEZXNrIEN1c3RvbWVyIFBvcnRhbCBBUEkKICAgIHNkX3JlcyA9IG1ha2VfaHR0cF9yZXF1ZXN0KGYicmVzdC9zZXJ2aWNlZGVza2FwaS9yZXF1ZXN0L3trZXl9IikKICAgIGlmIG5vdCBzZF9yZXMuZ2V0KCJlcnJvciIpOgogICAgICAgIHJldHVybiB7ImNoYW5uZWwiOiAic2VydmljZWRlc2siLCAia2V5Ijoga2V5LCAiZGF0YSI6IHNkX3Jlc30KCiAgICByZXR1cm4gewogICAgICAgICJlcnJvciI6IFRydWUsCiAgICAgICAgIm1lc3NhZ2UiOiBmIkZhaWxlZCB0byByZXRyaWV2ZSBpc3N1ZS9yZXF1ZXN0IHtrZXl9IGFjcm9zcyBib3RoIENvcmUgYW5kIFNlcnZpY2VEZXNrIGNoYW5uZWxzLiIsCiAgICAgICAgImNvcmVfZXJyb3IiOiBjb3JlX3JlcywKICAgICAgICAic2VydmljZWRlc2tfZXJyb3IiOiBzZF9yZXMKICAgIH0KCmRlZiBoYW5kbGVfc2VhcmNoX3JlcXVlc3RzKGFyZ3MpOgogICAgIiIiCiAgICBTZWFyY2hlcyByZXF1ZXN0cy9pc3N1ZXMgdXNpbmcgSlFMIG9yIFNlcnZpY2UgRGVzayBzZWFyY2guCiAgICAiIiIKICAgIGpxbCA9IGFyZ3MuZ2V0KCJqcWwiLCAiIikKICAgIHNlYXJjaF90ZXJtID0gYXJncy5nZXQoInF1ZXJ5Iikgb3IgYXJncy5nZXQoInNlYXJjaF90ZXJtIiwgIiIpCiAgICBsaW1pdCA9IGFyZ3MuZ2V0KCJsaW1pdCIsIDIwKQoKICAgIGlmIGpxbDoKICAgICAgICByZXMgPSBtYWtlX2h0dHBfcmVxdWVzdCgicmVzdC9hcGkvMi9zZWFyY2giLCBxdWVyeV9wYXJhbXM9eyJqcWwiOiBqcWwsICJtYXhSZXN1bHRzIjogbGltaXR9KQogICAgICAgIGlmIG5vdCByZXMuZ2V0KCJlcnJvciIpOgogICAgICAgICAgICByZXR1cm4gcmVzCgogICAgIyBDYXNjYWRlIHRvIHNlcnZpY2VkZXNrIHJlcXVlc3QgbGlzdCBvciBzZWFyY2gKICAgIHBhcmFtcyA9IHsibGltaXQiOiBsaW1pdH0KICAgIGlmIHNlYXJjaF90ZXJtOgogICAgICAgIHBhcmFtc1sic2VhcmNoVGVybSJdID0gc2VhcmNoX3Rlcm0KICAgIHJlc19zZCA9IG1ha2VfaHR0cF9yZXF1ZXN0KCJyZXN0L3NlcnZpY2VkZXNrYXBpL3JlcXVlc3QiLCBxdWVyeV9wYXJhbXM9cGFyYW1zKQogICAgcmV0dXJuIHJlc19zZAoKZGVmIGhhbmRsZV9saXN0X3NlcnZpY2VkZXNrcyhhcmdzKToKICAgIGxpbWl0ID0gYXJncy5nZXQoImxpbWl0IiwgMjApCiAgICByZXR1cm4gbWFrZV9odHRwX3JlcXVlc3QoInJlc3Qvc2VydmljZWRlc2thcGkvc2VydmljZWRlc2siLCBxdWVyeV9wYXJhbXM9eyJsaW1pdCI6IGxpbWl0fSkKCmRlZiBoYW5kbGVfZ2V0X3NlcnZpY2VkZXNrKGFyZ3MpOgogICAgc2RfaWQgPSBhcmdzLmdldCgic2VydmljZWRlc2tfaWQiKSBvciBhcmdzLmdldCgiaWQiLCAiIikKICAgIGlmIG5vdCBzZF9pZDoKICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHNlcnZpY2VkZXNrX2lkIn0KICAgIHJldHVybiBtYWtlX2h0dHBfcmVxdWVzdChmInJlc3Qvc2VydmljZWRlc2thcGkvc2VydmljZWRlc2sve3NkX2lkfSIpCgpkZWYgaGFuZGxlX2xpc3RfcmVxdWVzdF90eXBlcyhhcmdzKToKICAgIHNkX2lkID0gYXJncy5nZXQoInNlcnZpY2VkZXNrX2lkIikgb3IgYXJncy5nZXQoImlkIiwgIiIpCiAgICBpZiBub3Qgc2RfaWQ6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyBzZXJ2aWNlZGVza19pZCJ9CiAgICBsaW1pdCA9IGFyZ3MuZ2V0KCJsaW1pdCIsIDUwKQogICAgcmV0dXJuIG1ha2VfaHR0cF9yZXF1ZXN0KGYicmVzdC9zZXJ2aWNlZGVza2FwaS9zZXJ2aWNlZGVzay97c2RfaWR9L3JlcXVlc3R0eXBlIiwgcXVlcnlfcGFyYW1zPXsibGltaXQiOiBsaW1pdH0pCgpkZWYgaGFuZGxlX2dldF9yZXF1ZXN0X3N0YXR1cyhhcmdzKToKICAgIHJhd19rZXkgPSBhcmdzLmdldCgiaXNzdWVfaWQiKSBvciBhcmdzLmdldCgicmVxdWVzdF9pZCIpIG9yIGFyZ3MuZ2V0KCJrZXkiLCAiIikKICAgIGtleSA9IG5vcm1hbGl6ZV9lbnRpdHlfaWRlbnRpZmllcihyYXdfa2V5KQogICAgaWYgbm90IGtleToKICAgICAgICByZXR1cm4geyJlcnJvciI6ICJNaXNzaW5nIHJlcXVlc3Qga2V5In0KICAgIHJldHVybiBtYWtlX2h0dHBfcmVxdWVzdChmInJlc3Qvc2VydmljZWRlc2thcGkvcmVxdWVzdC97a2V5fS9zdGF0dXMiKQoKZGVmIGhhbmRsZV9saXN0X2NvbW1lbnRzKGFyZ3MpOgogICAgcmF3X2tleSA9IGFyZ3MuZ2V0KCJpc3N1ZV9pZCIpIG9yIGFyZ3MuZ2V0KCJyZXF1ZXN0X2lkIikgb3IgYXJncy5nZXQoImtleSIsICIiKQogICAga2V5ID0gbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKHJhd19rZXkpCiAgICBpZiBub3Qga2V5OgogICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcmVxdWVzdCBrZXkifQoKICAgICMgQXR0ZW1wdCBTZXJ2aWNlIERlc2sgY29tbWVudHMKICAgIHNkX3JlcyA9IG1ha2VfaHR0cF9yZXF1ZXN0KGYicmVzdC9zZXJ2aWNlZGVza2FwaS9yZXF1ZXN0L3trZXl9L2NvbW1lbnQiKQogICAgaWYgbm90IHNkX3Jlcy5nZXQoImVycm9yIik6CiAgICAgICAgcmV0dXJuIHNkX3JlcwoKICAgICMgQ2FzY2FkZSB0byBDb3JlIGlzc3VlIGNvbW1lbnRzCiAgICByZXR1cm4gbWFrZV9odHRwX3JlcXVlc3QoZiJyZXN0L2FwaS8yL2lzc3VlL3trZXl9L2NvbW1lbnQiKQoKZGVmIGhhbmRsZV9hZGRfY29tbWVudChhcmdzKToKICAgIHJhd19rZXkgPSBhcmdzLmdldCgiaXNzdWVfaWQiKSBvciBhcmdzLmdldCgicmVxdWVzdF9pZCIpIG9yIGFyZ3MuZ2V0KCJrZXkiLCAiIikKICAgIGtleSA9IG5vcm1hbGl6ZV9lbnRpdHlfaWRlbnRpZmllcihyYXdfa2V5KQogICAgYm9keSA9IGFyZ3MuZ2V0KCJib2R5IiwgIiIpCiAgICBwdWJsaWMgPSBhcmdzLmdldCgicHVibGljIiwgVHJ1ZSkKCiAgICBpZiBub3Qga2V5IG9yIG5vdCBib2R5OgogICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3Npbmcga2V5IG9yIGJvZHkifQoKICAgIHBheWxvYWQgPSB7ImJvZHkiOiBib2R5LCAicHVibGljIjogcHVibGljfQogICAgc2RfcmVzID0gbWFrZV9odHRwX3JlcXVlc3QoZiJyZXN0L3NlcnZpY2VkZXNrYXBpL3JlcXVlc3Qve2tleX0vY29tbWVudCIsIG1ldGhvZD0iUE9TVCIsIGJvZHlfZGF0YT1wYXlsb2FkKQogICAgaWYgbm90IHNkX3Jlcy5nZXQoImVycm9yIik6CiAgICAgICAgcmV0dXJuIHNkX3JlcwoKICAgICMgRmFsbGJhY2sgdG8gQ29yZSBjb21tZW50CiAgICBjb3JlX3BheWxvYWQgPSB7ImJvZHkiOiBib2R5fQogICAgcmV0dXJuIG1ha2VfaHR0cF9yZXF1ZXN0KGYicmVzdC9hcGkvMi9pc3N1ZS97a2V5fS9jb21tZW50IiwgbWV0aG9kPSJQT1NUIiwgYm9keV9kYXRhPWNvcmVfcGF5bG9hZCkKCmRlZiBoYW5kbGVfZ2V0X3NlcnZlcl9pbmZvKGFyZ3MpOgogICAgcmV0dXJuIG1ha2VfaHR0cF9yZXF1ZXN0KCJyZXN0L3NlcnZpY2VkZXNrYXBpL2luZm8iKQoKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3JlcXVlc3QiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJGZXRjaCBkZXRhaWxzIG9mIGEgU1VTRSBTZXJ2aWNlIERlc2sgcmVxdWVzdCBvciBKaXJhIGlzc3VlIGJ5IGtleS9VUkwgd2l0aCBkdWFsLWNoYW5uZWwgY2FzY2FkaW5nLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJrZXkiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIklzc3VlIG9yIHJlcXVlc3Qga2V5IChlLmcuLCAnU0QtMTIzNCcgb3IgZnVsbCBVUkwpIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJrZXkiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAic2VhcmNoX3JlcXVlc3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIHNlcnZpY2UgZGVzayByZXF1ZXN0cyBvciBKaXJhIGlzc3VlcyB2aWEgSlFMIHF1ZXJ5IG9yIHRleHQgcXVlcnkuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImpxbCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiSlFMIHF1ZXJ5IHN0cmluZyJ9LAogICAgICAgICAgICAgICAgInF1ZXJ5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUZXh0IHNlYXJjaCBxdWVyeSJ9LAogICAgICAgICAgICAgICAgImxpbWl0IjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2YgcmVzdWx0cyB0byByZXR1cm4iLCAiZGVmYXVsdCI6IDIwfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3NlcnZpY2VkZXNrcyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYWxsIHNlcnZpY2UgZGVza3MgYXZhaWxhYmxlIGluIFNVU0UgU2VydmljZSBEZXNrLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk1heGltdW0gcmVzdWx0cyB0byByZXR1cm4iLCAiZGVmYXVsdCI6IDIwfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfc2VydmljZWRlc2siLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZGV0YWlsZWQgaW5mbyBmb3IgYSBzcGVjaWZpYyBzZXJ2aWNlIGRlc2sgYnkgSUQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInNlcnZpY2VkZXNrX2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJUaGUgU2VydmljZSBEZXNrIElEIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJzZXJ2aWNlZGVza19pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3JlcXVlc3RfdHlwZXMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IHJlcXVlc3QgdHlwZXMgZm9yIGEgZ2l2ZW4gc2VydmljZSBkZXNrLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJzZXJ2aWNlZGVza19pZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGhlIFNlcnZpY2UgRGVzayBJRCJ9LAogICAgICAgICAgICAgICAgImxpbWl0IjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSByZXN1bHRzIHRvIHJldHVybiIsICJkZWZhdWx0IjogNTB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsic2VydmljZWRlc2tfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3JlcXVlc3Rfc3RhdHVzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHN0YXR1cyBhbmQgY3VzdG9tZXIgdHJhbnNpdGlvbnMgZm9yIGEgc3BlY2lmaWMgcmVxdWVzdC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAia2V5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJJc3N1ZSBvciByZXF1ZXN0IGtleSAoZS5nLiwgJ1NELTEyMzQnKSJ9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsia2V5Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3RfY29tbWVudHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IGNvbW1lbnRzIGZvciBhIHJlcXVlc3Qgb3IgaXNzdWUuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImtleSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiSXNzdWUgb3IgcmVxdWVzdCBrZXkgKGUuZy4sICdTRC0xMjM0JykifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImtleSJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJhZGRfY29tbWVudCIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkFkZCBhIGNvbW1lbnQgdG8gYSBzZXJ2aWNlIGRlc2sgcmVxdWVzdC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAia2V5IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJJc3N1ZSBvciByZXF1ZXN0IGtleSAoZS5nLiwgJ1NELTEyMzQnKSJ9LAogICAgICAgICAgICAgICAgImJvZHkiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkNvbW1lbnQgYm9keSB0ZXh0In0sCiAgICAgICAgICAgICAgICAicHVibGljIjogeyJ0eXBlIjogImJvb2xlYW4iLCAiZGVzY3JpcHRpb24iOiAiV2hldGhlciBjb21tZW50IGlzIGN1c3RvbWVyIHZpc2libGUgKGRlZmF1bHQ6IHRydWUpIiwgImRlZmF1bHQiOiBUcnVlfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImtleSIsICJib2R5Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9zZXJ2ZXJfaW5mbyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBTVVNFIFNlcnZpY2UgRGVzayBBUEkgdmVyc2lvbiBhbmQgc3lzdGVtIGluZm8uIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9CiAgICB9Cl0KCmRlZiBjYWxsX3Rvb2wobmFtZSwgYXJncyk6CiAgICBpZiBuYW1lID09ICJnZXRfcmVxdWVzdCI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfcmVxdWVzdF9vcl9pc3N1ZShhcmdzKQogICAgZWxpZiBuYW1lID09ICJzZWFyY2hfcmVxdWVzdHMiOgogICAgICAgIHJldHVybiBoYW5kbGVfc2VhcmNoX3JlcXVlc3RzKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImxpc3Rfc2VydmljZWRlc2tzIjoKICAgICAgICByZXR1cm4gaGFuZGxlX2xpc3Rfc2VydmljZWRlc2tzKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImdldF9zZXJ2aWNlZGVzayI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfc2VydmljZWRlc2soYXJncykKICAgIGVsaWYgbmFtZSA9PSAibGlzdF9yZXF1ZXN0X3R5cGVzIjoKICAgICAgICByZXR1cm4gaGFuZGxlX2xpc3RfcmVxdWVzdF90eXBlcyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJnZXRfcmVxdWVzdF9zdGF0dXMiOgogICAgICAgIHJldHVybiBoYW5kbGVfZ2V0X3JlcXVlc3Rfc3RhdHVzKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImxpc3RfY29tbWVudHMiOgogICAgICAgIHJldHVybiBoYW5kbGVfbGlzdF9jb21tZW50cyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJhZGRfY29tbWVudCI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9hZGRfY29tbWVudChhcmdzKQogICAgZWxpZiBuYW1lID09ICJnZXRfc2VydmVyX2luZm8iOgogICAgICAgIHJldHVybiBoYW5kbGVfZ2V0X3NlcnZlcl9pbmZvKGFyZ3MpCiAgICBlbHNlOgogICAgICAgIHJhaXNlIFZhbHVlRXJyb3IoZiJVbmtub3duIHRvb2w6IHtuYW1lfSIpCgpkZWYgbWFpbigpOgogICAgaWYgaGFzYXR0cihzeXMuc3RkaW4sICJyZWNvbmZpZ3VyZSIpOgogICAgICAgIHN5cy5zdGRpbi5yZWNvbmZpZ3VyZShsaW5lX2J1ZmZlcmluZz1UcnVlKQogICAgaWYgaGFzYXR0cihzeXMuc3Rkb3V0LCAicmVjb25maWd1cmUiKToKICAgICAgICBzeXMuc3Rkb3V0LnJlY29uZmlndXJlKGxpbmVfYnVmZmVyaW5nPVRydWUpCgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lX3N0ciA9IGxpbmUuc3RyaXAoKQogICAgICAgIGlmIG5vdCBsaW5lX3N0cjoKICAgICAgICAgICAgY29udGludWUKCiAgICAgICAgdHJ5OgogICAgICAgICAgICByZXEgPSBqc29uLmxvYWRzKGxpbmVfc3RyKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHJlcV9pZCA9IHJlcS5nZXQoImlkIikKICAgICAgICBtZXRob2QgPSByZXEuZ2V0KCJtZXRob2QiKQogICAgICAgIHBhcmFtcyA9IHJlcS5nZXQoInBhcmFtcyIsIHt9KQoKICAgICAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInByb3RvY29sVmVyc2lvbiI6ICIyMDI0LTExLTA1IiwKICAgICAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiB7fQogICAgICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJuYW1lIjogInNkLXN1c2UtY29tLW1jcC1zZXJ2ZXIiLAogICAgICAgICAgICAgICAgICAgICAgICAidmVyc2lvbiI6ICIxLjAuMCIKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJub3RpZmljYXRpb25zL2luaXRpYWxpemVkIjoKICAgICAgICAgICAgcGFzcwoKICAgICAgICBlbGlmIG1ldGhvZCA9PSAidG9vbHMvbGlzdCI6CiAgICAgICAgICAgIHJlc3AgPSB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiBUT09MUwogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKICAgICAgICBlbGlmIG1ldGhvZCA9PSAidG9vbHMvY2FsbCI6CiAgICAgICAgICAgIHRvb2xfbmFtZSA9IHBhcmFtcy5nZXQoIm5hbWUiLCAiIikKICAgICAgICAgICAgdG9vbF9hcmdzID0gcGFyYW1zLmdldCgiYXJndW1lbnRzIiwge30pCgogICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAgICByZXMgPSBjYWxsX3Rvb2wodG9vbF9uYW1lLCB0b29sX2FyZ3MpCiAgICAgICAgICAgICAgICBpZiBpc2luc3RhbmNlKHJlcywgbGlzdCk6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSB7ImNvdW50IjogbGVuKHJlcyksICJpdGVtcyI6IHJlc30KICAgICAgICAgICAgICAgIGVsaWYgaXNpbnN0YW5jZShyZXMsIGRpY3QpOgogICAgICAgICAgICAgICAgICAgIGVudmVsb3BlID0gcmVzCiAgICAgICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgICAgIGVudmVsb3BlID0geyJyZXN1bHQiOiByZXN9CgogICAgICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZW52ZWxvcGUsIGluZGVudD0yKQogICAgICAgICAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgICAgICAgICBdLAogICAgICAgICAgICAgICAgICAgICAgICAic3RydWN0dXJlZENvbnRlbnQiOiBlbnZlbG9wZSwKICAgICAgICAgICAgICAgICAgICAgICAgImlzRXJyb3IiOiBGYWxzZQogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGYiRXJyb3IgZXhlY3V0aW5nIHRvb2wge3Rvb2xfbmFtZX06IHtzdHIoZSl9IgogICAgICAgICAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgICAgICAgICBdLAogICAgICAgICAgICAgICAgICAgICAgICAic3RydWN0dXJlZENvbnRlbnQiOiB7ImVycm9yIjogc3RyKGUpfSwKICAgICAgICAgICAgICAgICAgICAgICAgImlzRXJyb3IiOiBUcnVlCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQoKICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgogICAgICAgIGVsaWYgcmVxX2lkIGlzIG5vdCBOb25lOgogICAgICAgICAgICBlcnJfcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAiZXJyb3IiOiB7CiAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDEsCiAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIk1ldGhvZCAne21ldGhvZH0nIG5vdCBmb3VuZCIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMoZXJyX3Jlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
    'gitlab_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKR2l0TGFiIE1DUCBTZXJ2ZXIgQnJpZGdlClByb3ZpZGVzIHRvb2xzIHRvIGludGVyYWN0IHdpdGggR2l0TGFiIHJlcG9zaXRvcmllcywgcHJvamVjdHMsIGlzc3VlcywgbWVyZ2UgcmVxdWVzdHMsCmFuZCBmaWxlcyB2aWEgdGhlIE1vZGVsIENvbnRleHQgUHJvdG9jb2wuCiIiIgoKaW1wb3J0IG9zCmltcG9ydCBzeXMKaW1wb3J0IGpzb24KaW1wb3J0IHJlCmltcG9ydCB1cmxsaWIucmVxdWVzdAppbXBvcnQgdXJsbGliLnBhcnNlCmltcG9ydCBzc2wKCmRlZiBnZXRfY29uZmlnKCk6CiAgICBnaXRsYWJfdXJsID0gb3MuZW52aXJvbi5nZXQoIkdJVExBQl9BUElfVVJMIiwgImh0dHBzOi8vZ2l0bGFiLnN1c2UuZGUvYXBpL3Y0IikucnN0cmlwKCIvIikKICAgIGlmIG5vdCBnaXRsYWJfdXJsLmVuZHN3aXRoKCIvYXBpL3Y0IikgYW5kIG5vdCAiL2FwaS8iIGluIGdpdGxhYl91cmw6CiAgICAgICAgZ2l0bGFiX3VybCA9IGYie2dpdGxhYl91cmx9L2FwaS92NCIKICAgIHRva2VuID0gb3MuZW52aXJvbi5nZXQoIkdJVExBQl9QRVJTT05BTF9BQ0NFU1NfVE9LRU4iLCAiIikgb3Igb3MuZW52aXJvbi5nZXQoIkdJVExBQl9UT0tFTiIsICIiKQogICAgcmV0dXJuIGdpdGxhYl91cmwsIHRva2VuCgpkZWYgbWFrZV9yZXF1ZXN0KGVuZHBvaW50LCBxdWVyeV9wYXJhbXM9Tm9uZSk6CiAgICBnaXRsYWJfdXJsLCB0b2tlbiA9IGdldF9jb25maWcoKQogICAgdXJsID0gZiJ7Z2l0bGFiX3VybH0ve2VuZHBvaW50LmxzdHJpcCgnLycpfSIKICAgIGlmIHF1ZXJ5X3BhcmFtczoKICAgICAgICBlbmNvZGVkX3BhcmFtcyA9IHVybGxpYi5wYXJzZS51cmxlbmNvZGUoe2s6IHYgZm9yIGssIHYgaW4gcXVlcnlfcGFyYW1zLml0ZW1zKCkgaWYgdiBpcyBub3QgTm9uZX0pCiAgICAgICAgaWYgZW5jb2RlZF9wYXJhbXM6CiAgICAgICAgICAgIHVybCA9IGYie3VybH0/e2VuY29kZWRfcGFyYW1zfSIKCiAgICBoZWFkZXJzID0gewogICAgICAgICJBY2NlcHQiOiAiYXBwbGljYXRpb24vanNvbiIsCiAgICAgICAgIlVzZXItQWdlbnQiOiAiR2l0TGFiLU1DUC1CcmlkZ2UvMS4wIgogICAgfQogICAgaWYgdG9rZW46CiAgICAgICAgaGVhZGVyc1siUFJJVkFURS1UT0tFTiJdID0gdG9rZW4KCiAgICBjdHggPSBzc2wuY3JlYXRlX2RlZmF1bHRfY29udGV4dCgpCiAgICBjdHguY2hlY2tfaG9zdG5hbWUgPSBGYWxzZQogICAgY3R4LnZlcmlmeV9tb2RlID0gc3NsLkNFUlRfTk9ORQoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QodXJsLCBoZWFkZXJzPWhlYWRlcnMpCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9MjApIGFzIHJlc3BvbnNlOgogICAgICAgICAgICBkYXRhID0gcmVzcG9uc2UucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICByZXR1cm4ganNvbi5sb2FkcyhkYXRhKQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJvcl9ib2R5ID0gZS5yZWFkKCkuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpCiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkhUVFAge2UuY29kZX06IHtlLnJlYXNvbn0iLCAiZGV0YWlscyI6IGVycm9yX2JvZHksICJ1cmwiOiB1cmx9CiAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBzdHIoZSksICJ1cmwiOiB1cmx9CgpkZWYgbm9ybWFsaXplX3Byb2plY3RfaWQocHJvamVjdF9pZF9vcl9wYXRoKToKICAgIGlmIG5vdCBwcm9qZWN0X2lkX29yX3BhdGg6CiAgICAgICAgcmV0dXJuICIiCiAgICB2YWwgPSBzdHIocHJvamVjdF9pZF9vcl9wYXRoKS5zdHJpcCgpCiAgICAjIFN0cmlwIFVSTCBwcmVmaXggaWYgcHJvdmlkZWQKICAgIHZhbCA9IHJlLnN1YihyIl5odHRwcz86Ly9bXi9dKy8iLCAiIiwgdmFsKQogICAgdmFsID0gdmFsLnJzdHJpcCgiLyIpCiAgICAjIElmIGl0IGlzIGEgcGF0aCB3aXRoIHNsYXNoZXMsIFVSTC1lbmNvZGUgaXQgZm9yIEdpdExhYiBBUEkKICAgIGlmICIvIiBpbiB2YWw6CiAgICAgICAgcmV0dXJuIHVybGxpYi5wYXJzZS5xdW90ZSh2YWwsIHNhZmU9IiIpCiAgICByZXR1cm4gdmFsCgpUT09MUyA9IFsKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3Byb2plY3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIGFuZCBsaXN0IGFjY2Vzc2libGUgR2l0TGFiIHByb2plY3RzIGFuZCByZXBvc2l0b3JpZXMuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInNlYXJjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2gga2V5d29yZCBmb3IgcHJvamVjdCBuYW1lIG9yIGRlc2NyaXB0aW9uIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJtZW1iZXJzaGlwIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImJvb2xlYW4iLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaW1pdCB0byBwcm9qZWN0cyB0aGUgYXV0aGVudGljYXRlZCB1c2VyIGlzIGEgbWVtYmVyIG9mIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2YgcHJvamVjdHMgdG8gcmV0dXJuIChkZWZhdWx0OiAyMCkiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wcm9qZWN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IGRldGFpbGVkIG1ldGFkYXRhIGFib3V0IGEgc3BlY2lmaWMgR2l0TGFiIHByb2plY3QgYnkgSUQgb3IgVVJMLWVuY29kZWQgcGF0aC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgSUQgb3IgbmFtZXNwYWNlL3Byb2plY3QgcGF0aCAoZS5nLiAnZ3JvdXAvcHJvamVjdCcgb3IgJzEyMycpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3RfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAibGlzdF9pc3N1ZXMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IGlzc3VlcyBmb3IgYSBwcm9qZWN0IG9yIGFjcm9zcyBHaXRMYWIuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3RfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT3B0aW9uYWwgcHJvamVjdCBJRCBvciBwYXRoLiBJZiBvbWl0dGVkLCBsaXN0cyBpc3N1ZXMgYWNjZXNzaWJsZSB0byB1c2VyLiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAic3RhdGUiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZW51bSI6IFsib3BlbmVkIiwgImNsb3NlZCIsICJhbGwiXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IGlzc3VlIHN0YXRlIChkZWZhdWx0OiAnb3BlbmVkJykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInNlYXJjaCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggcXVlcnkgZm9yIGlzc3VlIHRpdGxlIG9yIGRlc2NyaXB0aW9uIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2YgaXNzdWVzIHRvIHJldHVybiAoZGVmYXVsdDogMjApIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfaXNzdWUiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZGV0YWlscyBvZiBhIHNwZWNpZmljIGlzc3VlIGJ5IHByb2plY3QgSUQgYW5kIGlzc3VlIElJRC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgcHJvamVjdCBJRCBvciBwYXRoIgogICAgICAgICAgICAgICAgfSwKICAgICAgICAgICAgICAgICJpc3N1ZV9paWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAiaW50ZWdlciIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlRoZSBpbnRlcm5hbCBpc3N1ZSBJRCAoSUlEKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJwcm9qZWN0X2lkIiwgImlzc3VlX2lpZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X21lcmdlX3JlcXVlc3RzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBtZXJnZSByZXF1ZXN0cyBmb3IgYSBwcm9qZWN0IG9yIGFjcm9zcyBHaXRMYWIuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3RfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT3B0aW9uYWwgcHJvamVjdCBJRCBvciBwYXRoLiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAic3RhdGUiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZW51bSI6IFsib3BlbmVkIiwgImNsb3NlZCIsICJsb2NrZWQiLCAibWVyZ2VkIiwgImFsbCJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJGaWx0ZXIgYnkgTVIgc3RhdGUgKGRlZmF1bHQ6ICdvcGVuZWQnKSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAic2VhcmNoIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBxdWVyeSBmb3IgTVIgdGl0bGUgb3IgZGVzY3JpcHRpb24iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImxpbWl0IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBNUnMgdG8gcmV0dXJuIChkZWZhdWx0OiAyMCkiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9maWxlX2NvbnRlbnRzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgY29udGVudCBvZiBhIGZpbGUgZnJvbSBhIHJlcG9zaXRvcnkuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInByb2plY3RfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIHByb2plY3QgSUQgb3IgcGF0aCIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiZmlsZV9wYXRoIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlVSTC1lbmNvZGVkIHBhdGggdG8gdGhlIGZpbGUgKGUuZy4gJ1JFQURNRS5tZCcgb3IgJ3NyYy9tYWluLnB5JykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInJlZiI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJCcmFuY2gsIHRhZywgb3IgY29tbWl0IGhhc2ggKGRlZmF1bHQ6ICdtYWluJyBvciAnbWFzdGVyJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicHJvamVjdF9pZCIsICJmaWxlX3BhdGgiXQogICAgICAgIH0KICAgIH0KXQoKZGVmIGhhbmRsZV9saXN0X3Byb2plY3RzKGFyZ3MpOgogICAgcGFyYW1zID0gewogICAgICAgICJwZXJfcGFnZSI6IGFyZ3MuZ2V0KCJsaW1pdCIsIDIwKQogICAgfQogICAgaWYgInNlYXJjaCIgaW4gYXJnczoKICAgICAgICBwYXJhbXNbInNlYXJjaCJdID0gYXJnc1sic2VhcmNoIl0KICAgIGlmIGFyZ3MuZ2V0KCJtZW1iZXJzaGlwIik6CiAgICAgICAgcGFyYW1zWyJtZW1iZXJzaGlwIl0gPSAidHJ1ZSIKICAgIHJlcyA9IG1ha2VfcmVxdWVzdCgicHJvamVjdHMiLCBwYXJhbXMpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgbGlzdCk6CiAgICAgICAgcmV0dXJuIHsiY291bnQiOiBsZW4ocmVzKSwgInByb2plY3RzIjogcmVzfQogICAgcmV0dXJuIHJlcwoKZGVmIGhhbmRsZV9nZXRfcHJvamVjdChhcmdzKToKICAgIHBpZCA9IG5vcm1hbGl6ZV9wcm9qZWN0X2lkKGFyZ3MuZ2V0KCJwcm9qZWN0X2lkIiwgIiIpKQogICAgcmV0dXJuIG1ha2VfcmVxdWVzdChmInByb2plY3RzL3twaWR9IikKCmRlZiBoYW5kbGVfbGlzdF9pc3N1ZXMoYXJncyk6CiAgICBwYXJhbXMgPSB7CiAgICAgICAgInBlcl9wYWdlIjogYXJncy5nZXQoImxpbWl0IiwgMjApLAogICAgICAgICJzdGF0ZSI6IGFyZ3MuZ2V0KCJzdGF0ZSIsICJvcGVuZWQiKQogICAgfQogICAgaWYgInNlYXJjaCIgaW4gYXJnczoKICAgICAgICBwYXJhbXNbInNlYXJjaCJdID0gYXJnc1sic2VhcmNoIl0KICAgIAogICAgcHJvamVjdF9pZCA9IGFyZ3MuZ2V0KCJwcm9qZWN0X2lkIikKICAgIGlmIHByb2plY3RfaWQ6CiAgICAgICAgcGlkID0gbm9ybWFsaXplX3Byb2plY3RfaWQocHJvamVjdF9pZCkKICAgICAgICByZXMgPSBtYWtlX3JlcXVlc3QoZiJwcm9qZWN0cy97cGlkfS9pc3N1ZXMiLCBwYXJhbXMpCiAgICBlbHNlOgogICAgICAgIHJlcyA9IG1ha2VfcmVxdWVzdCgiaXNzdWVzIiwgcGFyYW1zKQoKICAgIGlmIGlzaW5zdGFuY2UocmVzLCBsaXN0KToKICAgICAgICByZXR1cm4geyJjb3VudCI6IGxlbihyZXMpLCAiaXNzdWVzIjogcmVzfQogICAgcmV0dXJuIHJlcwoKZGVmIGhhbmRsZV9nZXRfaXNzdWUoYXJncyk6CiAgICBwaWQgPSBub3JtYWxpemVfcHJvamVjdF9pZChhcmdzLmdldCgicHJvamVjdF9pZCIsICIiKSkKICAgIGlzc3VlX2lpZCA9IGFyZ3MuZ2V0KCJpc3N1ZV9paWQiKQogICAgcmV0dXJuIG1ha2VfcmVxdWVzdChmInByb2plY3RzL3twaWR9L2lzc3Vlcy97aXNzdWVfaWlkfSIpCgpkZWYgaGFuZGxlX2xpc3RfbWVyZ2VfcmVxdWVzdHMoYXJncyk6CiAgICBwYXJhbXMgPSB7CiAgICAgICAgInBlcl9wYWdlIjogYXJncy5nZXQoImxpbWl0IiwgMjApLAogICAgICAgICJzdGF0ZSI6IGFyZ3MuZ2V0KCJzdGF0ZSIsICJvcGVuZWQiKQogICAgfQogICAgaWYgInNlYXJjaCIgaW4gYXJnczoKICAgICAgICBwYXJhbXNbInNlYXJjaCJdID0gYXJnc1sic2VhcmNoIl0KCiAgICBwcm9qZWN0X2lkID0gYXJncy5nZXQoInByb2plY3RfaWQiKQogICAgaWYgcHJvamVjdF9pZDoKICAgICAgICBwaWQgPSBub3JtYWxpemVfcHJvamVjdF9pZChwcm9qZWN0X2lkKQogICAgICAgIHJlcyA9IG1ha2VfcmVxdWVzdChmInByb2plY3RzL3twaWR9L21lcmdlX3JlcXVlc3RzIiwgcGFyYW1zKQogICAgZWxzZToKICAgICAgICByZXMgPSBtYWtlX3JlcXVlc3QoIm1lcmdlX3JlcXVlc3RzIiwgcGFyYW1zKQoKICAgIGlmIGlzaW5zdGFuY2UocmVzLCBsaXN0KToKICAgICAgICByZXR1cm4geyJjb3VudCI6IGxlbihyZXMpLCAibWVyZ2VfcmVxdWVzdHMiOiByZXN9CiAgICByZXR1cm4gcmVzCgpkZWYgaGFuZGxlX2dldF9maWxlX2NvbnRlbnRzKGFyZ3MpOgogICAgcGlkID0gbm9ybWFsaXplX3Byb2plY3RfaWQoYXJncy5nZXQoInByb2plY3RfaWQiLCAiIikpCiAgICBmaWxlX3BhdGggPSB1cmxsaWIucGFyc2UucXVvdGUoYXJncy5nZXQoImZpbGVfcGF0aCIsICIiKS5sc3RyaXAoIi8iKSwgc2FmZT0iIikKICAgIHJlZiA9IGFyZ3MuZ2V0KCJyZWYiLCAibWFzdGVyIikKICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJwcm9qZWN0cy97cGlkfS9yZXBvc2l0b3J5L2ZpbGVzL3tmaWxlX3BhdGh9IiwgeyJyZWYiOiByZWZ9KQoKZGVmIGNhbGxfdG9vbChuYW1lLCBhcmdzKToKICAgIGlmIG5hbWUgPT0gImxpc3RfcHJvamVjdHMiOgogICAgICAgIHJldHVybiBoYW5kbGVfbGlzdF9wcm9qZWN0cyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJnZXRfcHJvamVjdCI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfcHJvamVjdChhcmdzKQogICAgZWxpZiBuYW1lID09ICJsaXN0X2lzc3VlcyI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9saXN0X2lzc3VlcyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJnZXRfaXNzdWUiOgogICAgICAgIHJldHVybiBoYW5kbGVfZ2V0X2lzc3VlKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImxpc3RfbWVyZ2VfcmVxdWVzdHMiOgogICAgICAgIHJldHVybiBoYW5kbGVfbGlzdF9tZXJnZV9yZXF1ZXN0cyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJnZXRfZmlsZV9jb250ZW50cyI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfZmlsZV9jb250ZW50cyhhcmdzKQogICAgZWxzZToKICAgICAgICByYWlzZSBWYWx1ZUVycm9yKGYiVW5rbm93biB0b29sOiB7bmFtZX0iKQoKZGVmIG1haW4oKToKICAgIGlmIGhhc2F0dHIoc3lzLnN0ZGluLCAicmVjb25maWd1cmUiKToKICAgICAgICBzeXMuc3RkaW4ucmVjb25maWd1cmUobGluZV9idWZmZXJpbmc9VHJ1ZSkKICAgIGlmIGhhc2F0dHIoc3lzLnN0ZG91dCwgInJlY29uZmlndXJlIik6CiAgICAgICAgc3lzLnN0ZG91dC5yZWNvbmZpZ3VyZShsaW5lX2J1ZmZlcmluZz1UcnVlKQoKICAgIHdoaWxlIFRydWU6CiAgICAgICAgbGluZSA9IHN5cy5zdGRpbi5yZWFkbGluZSgpCiAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgIGJyZWFrCiAgICAgICAgbGluZV9zdHIgPSBsaW5lLnN0cmlwKCkKICAgICAgICBpZiBub3QgbGluZV9zdHI6CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHRyeToKICAgICAgICAgICAgcmVxID0ganNvbi5sb2FkcyhsaW5lX3N0cikKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICByZXFfaWQgPSByZXEuZ2V0KCJpZCIpCiAgICAgICAgbWV0aG9kID0gcmVxLmdldCgibWV0aG9kIikKICAgICAgICBwYXJhbXMgPSByZXEuZ2V0KCJwYXJhbXMiLCB7fSkKCiAgICAgICAgaWYgbWV0aG9kID09ICJpbml0aWFsaXplIjoKICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAgICAgImNhcGFiaWxpdGllcyI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgInRvb2xzIjoge30KICAgICAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgICAgICJzZXJ2ZXJJbmZvIjogewogICAgICAgICAgICAgICAgICAgICAgICAibmFtZSI6ICJnaXRsYWItbWNwLXNlcnZlciIsCiAgICAgICAgICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogIjEuMC4wIgogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gIm5vdGlmaWNhdGlvbnMvaW5pdGlhbGl6ZWQiOgogICAgICAgICAgICBwYXNzCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICAgICAgcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICJ0b29scyI6IFRPT0xTCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKHJlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgogICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICAgICAgdG9vbF9uYW1lID0gcGFyYW1zLmdldCgibmFtZSIsICIiKQogICAgICAgICAgICB0b29sX2FyZ3MgPSBwYXJhbXMuZ2V0KCJhcmd1bWVudHMiLCB7fSkKCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJlcyA9IGNhbGxfdG9vbCh0b29sX25hbWUsIHRvb2xfYXJncykKICAgICAgICAgICAgICAgIGlmIGlzaW5zdGFuY2UocmVzLCBsaXN0KToKICAgICAgICAgICAgICAgICAgICBlbnZlbG9wZSA9IHsiY291bnQiOiBsZW4ocmVzKSwgIml0ZW1zIjogcmVzfQogICAgICAgICAgICAgICAgZWxpZiBpc2luc3RhbmNlKHJlcywgZGljdCk6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSByZXMKICAgICAgICAgICAgICAgIGVsc2U6CiAgICAgICAgICAgICAgICAgICAgZW52ZWxvcGUgPSB7InJlc3VsdCI6IHJlc30KCiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhlbnZlbG9wZSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IGVudmVsb3BlLAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IEZhbHNlCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0ZXh0IjogZiJFcnJvciBleGVjdXRpbmcgdG9vbCB7dG9vbF9uYW1lfToge3N0cihlKX0iCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICAgICAgICAgIF0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzdHJ1Y3R1cmVkQ29udGVudCI6IHsiZXJyb3IiOiBzdHIoZSl9LAogICAgICAgICAgICAgICAgICAgICAgICAiaXNFcnJvciI6IFRydWUKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CgogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiByZXFfaWQgaXMgbm90IE5vbmU6CiAgICAgICAgICAgIGVycl9yZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJlcnJvciI6IHsKICAgICAgICAgICAgICAgICAgICAiY29kZSI6IC0zMjYwMSwKICAgICAgICAgICAgICAgICAgICAibWVzc2FnZSI6IGYiTWV0aG9kICd7bWV0aG9kfScgbm90IGZvdW5kIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhlcnJfcmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'bugzilla_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKWmVyby1EZXBlbmRlbmN5IEJ1Z3ppbGxhIE1DUCBTZXJ2ZXIKVGFyZ2V0OiBidWd6aWxsYS5zdXNlLmNvbSwgYnVnemlsbGEub3BlbnN1c2Uub3JnClByb3ZpZGVzIGEgc3RhbmRhcmQgc3RkaW8gSlNPTi1SUEMgMi4wIE1DUCBpbnRlcmZhY2UgZm9yIHF1ZXJ5aW5nIGFuZCBtYW5hZ2luZyBCdWd6aWxsYSBidWdzLApwcm9kdWN0cywgY29tbWVudHMsIGFuZCBhdHRhY2htZW50cyB2aWEgQnVnemlsbGEgUkVTVCBBUEkuCkVuZm9yY2VzIEFudGktQXJyYXkgUmVjb3JkIEVudmVsb3BlIE5vcm1hbGl6YXRpb24gb24gYWxsIGxpc3QgdG9vbHMgdG8gZW5zdXJlIHN0cmljdCBjb21wYXRpYmlsaXR5IHdpdGggR2VtaW5pIENMSS4KIiIiCmltcG9ydCBzeXMKaW1wb3J0IG9zCmltcG9ydCBqc29uCmltcG9ydCB1cmxsaWIucmVxdWVzdAppbXBvcnQgdXJsbGliLnBhcnNlCmltcG9ydCB1cmxsaWIuZXJyb3IKaW1wb3J0IHNzbAppbXBvcnQgbG9nZ2luZwpmcm9tIHR5cGluZyBpbXBvcnQgT3B0aW9uYWwsIERpY3QsIEFueSwgTGlzdAoKbG9nZ2luZy5iYXNpY0NvbmZpZyhsZXZlbD1sb2dnaW5nLklORk8sIGZvcm1hdD0iJShhc2N0aW1lKXMgWyUobGV2ZWxuYW1lKXNdICUobWVzc2FnZSlzIiwgc3RyZWFtPXN5cy5zdGRlcnIpCmxvZ2dlciA9IGxvZ2dpbmcuZ2V0TG9nZ2VyKCJidWd6aWxsYV9tY3Bfc2VydmVyIikKCmRlZiBnZXRfYmFzZV91cmwoKSAtPiBzdHI6CiAgICB1cmwgPSAoCiAgICAgICAgb3MuZW52aXJvbi5nZXQoIk1DUF9CVUdaSUxMQV9CQVNFX1VSTCIpIG9yIAogICAgICAgIG9zLmVudmlyb24uZ2V0KCJCVUdaSUxMQV9CQVNFX1VSTCIpIG9yIAogICAgICAgIG9zLmVudmlyb24uZ2V0KCJCVUdaSUxMQV9VUkwiKSBvciAKICAgICAgICAiaHR0cHM6Ly9idWd6aWxsYS5zdXNlLmNvbS9yZXN0IgogICAgKQogICAgdXJsID0gdXJsLnN0cmlwKCkucnN0cmlwKCIvIikKICAgIGlmIG5vdCB1cmwuZW5kc3dpdGgoIi9yZXN0IikgYW5kICIvcmVzdCIgbm90IGluIHVybDoKICAgICAgICB1cmwgPSBmInt1cmx9L3Jlc3QiCiAgICByZXR1cm4gdXJsCgpkZWYgZ2V0X2FwaV9rZXkoKSAtPiBzdHI6CiAgICByZXR1cm4gb3MuZW52aXJvbi5nZXQoIk1DUF9CVUdaSUxMQV9BUElfS0VZIikgb3Igb3MuZW52aXJvbi5nZXQoIkJVR1pJTExBX0FQSV9LRVkiKSBvciAiIgoKZGVmIGdldF9zc2xfY29udGV4dCgpOgogICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoKQogICAgaWYgb3MuZW52aXJvbi5nZXQoIlBZVEhPTkhUVFBTVkVSSUZZIikgPT0gIjAiIG9yIG9zLmVudmlyb24uZ2V0KCJOT0RFX1RMU19SRUpFQ1RfVU5BVVRIT1JJWkVEIikgPT0gIjAiOgogICAgICAgIGN0eC5jaGVja19ob3N0bmFtZSA9IEZhbHNlCiAgICAgICAgY3R4LnZlcmlmeV9tb2RlID0gc3NsLkNFUlRfTk9ORQogICAgICAgIHJldHVybiBjdHgKCiAgICBjYV9idW5kbGUgPSBvcy5lbnZpcm9uLmdldCgiU1NMX0NFUlRfRklMRSIpIG9yIG9zLmVudmlyb24uZ2V0KCJSRVFVRVNUU19DQV9CVU5ETEUiKQogICAgaWYgY2FfYnVuZGxlIGFuZCBvcy5wYXRoLmV4aXN0cyhjYV9idW5kbGUpOgogICAgICAgIHRyeToKICAgICAgICAgICAgY3R4LmxvYWRfdmVyaWZ5X2xvY2F0aW9ucyhjYWZpbGU9Y2FfYnVuZGxlKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZToKICAgICAgICAgICAgbG9nZ2VyLndhcm5pbmcoZiJDb3VsZCBub3QgbG9hZCBjdXN0b20gQ0EgYnVuZGxlOiB7ZX0iKQogICAgcmV0dXJuIGN0eAoKZGVmIG1ha2VfYXBpX3JlcXVlc3QoZW5kcG9pbnQ6IHN0ciwgbWV0aG9kOiBzdHIgPSAiR0VUIiwgcGFyYW1zOiBEaWN0W3N0ciwgQW55XSA9IE5vbmUsIGRhdGE6IERpY3Rbc3RyLCBBbnldID0gTm9uZSkgLT4gQW55OgogICAgYmFzZV91cmwgPSBnZXRfYmFzZV91cmwoKQogICAgYXBpX2tleSA9IGdldF9hcGlfa2V5KCkKICAgIAogICAgY2xlYW5fZW5kcG9pbnQgPSBlbmRwb2ludC5sc3RyaXAoIi8iKQogICAgdXJsID0gZiJ7YmFzZV91cmx9L3tjbGVhbl9lbmRwb2ludH0iCiAgICAKICAgIGlmIHBhcmFtczoKICAgICAgICBjbGVhbl9wYXJhbXMgPSB7azogdiBmb3IgaywgdiBpbiBwYXJhbXMuaXRlbXMoKSBpZiB2IGlzIG5vdCBOb25lfQogICAgICAgIGlmIGNsZWFuX3BhcmFtczoKICAgICAgICAgICAgdXJsICs9IGYiP3t1cmxsaWIucGFyc2UudXJsZW5jb2RlKGNsZWFuX3BhcmFtcyl9IgogICAgICAgICAgICAKICAgIGhlYWRlcnMgPSB7CiAgICAgICAgIkFjY2VwdCI6ICJhcHBsaWNhdGlvbi9qc29uIiwKICAgICAgICAiVXNlci1BZ2VudCI6ICJCdWd6aWxsYS1NQ1AtU2VydmVyLzEuMCIKICAgIH0KICAgIGlmIGFwaV9rZXk6CiAgICAgICAgaGVhZGVyc1siWC1CVUdaSUxMQS1BUEktS0VZIl0gPSBhcGlfa2V5CiAgICAgICAgCiAgICBib2R5X2J5dGVzID0gTm9uZQogICAgaWYgZGF0YSBpcyBub3QgTm9uZToKICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9ICJhcHBsaWNhdGlvbi9qc29uIgogICAgICAgIGJvZHlfYnl0ZXMgPSBqc29uLmR1bXBzKGRhdGEpLmVuY29kZSgidXRmLTgiKQogICAgICAgIAogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGRhdGE9Ym9keV9ieXRlcywgaGVhZGVycz1oZWFkZXJzLCBtZXRob2Q9bWV0aG9kKQogICAgY3R4ID0gZ2V0X3NzbF9jb250ZXh0KCkKICAgIAogICAgdHJ5OgogICAgICAgIHdpdGggdXJsbGliLnJlcXVlc3QudXJsb3BlbihyZXEsIGNvbnRleHQ9Y3R4LCB0aW1lb3V0PTMwKSBhcyByZXNwOgogICAgICAgICAgICBjb250ZW50X3R5cGUgPSByZXNwLmhlYWRlcnMuZ2V0KCJDb250ZW50LVR5cGUiLCAiIikKICAgICAgICAgICAgcmF3ID0gcmVzcC5yZWFkKCkKICAgICAgICAgICAgaWYgImFwcGxpY2F0aW9uL2pzb24iIGluIGNvbnRlbnRfdHlwZSBvciByYXcuc3RhcnRzd2l0aChiInsiKSBvciByYXcuc3RhcnRzd2l0aChiIlsiKToKICAgICAgICAgICAgICAgIHJldHVybiBqc29uLmxvYWRzKHJhdy5kZWNvZGUoInV0Zi04IikpCiAgICAgICAgICAgIHJldHVybiByYXcuZGVjb2RlKCJ1dGYtOCIsIGVycm9ycz0icmVwbGFjZSIpCiAgICBleGNlcHQgdXJsbGliLmVycm9yLkhUVFBFcnJvciBhcyBoZToKICAgICAgICBlcnJfbXNnID0gZiJCdWd6aWxsYSBIVFRQIHtoZS5jb2RlfToge2hlLnJlYXNvbn0iCiAgICAgICAgdHJ5OgogICAgICAgICAgICBib2R5ID0gaGUucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICBlcnJfanNvbiA9IGpzb24ubG9hZHMoYm9keSkKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBlcnJfbXNnLCAiZGV0YWlscyI6IGVycl9qc29uLCAic3RhdHVzX2NvZGUiOiBoZS5jb2RlfQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogZXJyX21zZywgInN0YXR1c19jb2RlIjogaGUuY29kZX0KICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZXg6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkZhaWxlZCB0byBjb25uZWN0IHRvIEJ1Z3ppbGxhIEFQSToge3N0cihleCl9In0KCiMgVG9vbCBpbXBsZW1lbnRhdGlvbnMgd2l0aCBBbnRpLUFycmF5IFJlY29yZCBOb3JtYWxpemF0aW9uCmRlZiB0b29sX2dldF9idWcoYXJnczogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgYnVnX2lkID0gc3RyKGFyZ3MuZ2V0KCJpZCIsICIiKSkuc3RyaXAoKQogICAgaWYgbm90IGJ1Z19pZDoKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiZXJyb3IiOiAiTWlzc2luZyBidWcgaWQifSl9XX0KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoZiJidWcve2J1Z19pZH0iKQogICAgaWYgaXNpbnN0YW5jZShyZXMsIGRpY3QpIGFuZCAiYnVncyIgaW4gcmVzIGFuZCByZXNbImJ1Z3MiXToKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlc1siYnVncyJdWzBdLCBpbmRlbnQ9Mil9XX0KICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCmRlZiB0b29sX3NlYXJjaF9idWdzKGFyZ3M6IERpY3Rbc3RyLCBBbnldKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIHBhcmFtcyA9IHt9CiAgICBmb3IgayBpbiBbInF1aWNrc2VhcmNoIiwgInN1bW1hcnkiLCAicHJvZHVjdCIsICJjb21wb25lbnQiLCAic3RhdHVzIiwgInJlc29sdXRpb24iLCAicHJpb3JpdHkiLCAic2V2ZXJpdHkiLCAiYXNzaWduZWRfdG8iLCAiY3JlYXRvciIsICJrZXl3b3JkcyIsICJsaW1pdCIsICJvZmZzZXQiXToKICAgICAgICBpZiBrIGluIGFyZ3MgYW5kIGFyZ3Nba10gaXMgbm90IE5vbmU6CiAgICAgICAgICAgIHBhcmFtc1trXSA9IGFyZ3Nba10KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoImJ1ZyIsIHBhcmFtcz1wYXJhbXMpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kICJidWdzIiBpbiByZXM6CiAgICAgICAgYnVncyA9IHJlc1siYnVncyJdCiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKGJ1Z3MpLCAiYnVncyI6IGJ1Z3N9LCBpbmRlbnQ9Mil9XX0KICAgIGVsaWYgaXNpbnN0YW5jZShyZXMsIGxpc3QpOgogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IGxlbihyZXMpLCAiYnVncyI6IHJlc30sIGluZGVudD0yKX1dfQogICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogMCwgImJ1Z3MiOiBbXSwgInJhdyI6IHJlc30sIGluZGVudD0yKX1dfQoKZGVmIHRvb2xfZ2V0X3Byb2R1Y3RzKGFyZ3M6IERpY3Rbc3RyLCBBbnldKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIHB0eXBlID0gYXJncy5nZXQoInR5cGUiLCAiYWNjZXNzaWJsZSIpCiAgICBpZiBwdHlwZSBpbiAoImFjY2Vzc2libGUiLCAic2VsZWN0YWJsZSIsICJlbnRlcmFibGUiKToKICAgICAgICByZXMgPSBtYWtlX2FwaV9yZXF1ZXN0KGYicHJvZHVjdF97cHR5cGV9IikKICAgICAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kICJpZHMiIGluIHJlczoKICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKHJlc1siaWRzIl0pLCAicHJvZHVjdF9pZHMiOiByZXNbImlkcyJdfSwgaW5kZW50PTIpfV19CiAgICBwYXJhbXMgPSB7fQogICAgaWYgInR5cGUiIGluIGFyZ3MgYW5kIGFyZ3NbInR5cGUiXToKICAgICAgICBwYXJhbXNbInR5cGUiXSA9IGFyZ3NbInR5cGUiXQogICAgcmVzID0gbWFrZV9hcGlfcmVxdWVzdCgicHJvZHVjdCIsIHBhcmFtcz1wYXJhbXMpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kICJwcm9kdWN0cyIgaW4gcmVzOgogICAgICAgIHByb2RzID0gcmVzWyJwcm9kdWN0cyJdCiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKHByb2RzKSwgInByb2R1Y3RzIjogcHJvZHN9LCBpbmRlbnQ9Mil9XX0KICAgIGVsaWYgaXNpbnN0YW5jZShyZXMsIGxpc3QpOgogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IGxlbihyZXMpLCAicHJvZHVjdHMiOiByZXN9LCBpbmRlbnQ9Mil9XX0KICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IDAsICJwcm9kdWN0cyI6IFtdLCAicmF3IjogcmVzfSwgaW5kZW50PTIpfV19CgpkZWYgdG9vbF9nZXRfcHJvZHVjdChhcmdzOiBEaWN0W3N0ciwgQW55XSkgLT4gRGljdFtzdHIsIEFueV06CiAgICBuYW1lID0gdXJsbGliLnBhcnNlLnF1b3RlKHN0cihhcmdzLmdldCgibmFtZSIsICIiKSkuc3RyaXAoKSkKICAgIGlmIG5vdCBuYW1lOgogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJlcnJvciI6ICJNaXNzaW5nIHByb2R1Y3QgbmFtZSJ9KX1dfQogICAgcmVzID0gbWFrZV9hcGlfcmVxdWVzdChmInByb2R1Y3Qve25hbWV9IikKICAgIGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KSBhbmQgInByb2R1Y3RzIiBpbiByZXMgYW5kIHJlc1sicHJvZHVjdHMiXToKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlc1sicHJvZHVjdHMiXVswXSwgaW5kZW50PTIpfV19CiAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgpkZWYgdG9vbF9nZXRfY29tbWVudHMoYXJnczogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgYnVnX2lkID0gc3RyKGFyZ3MuZ2V0KCJpZCIsICIiKSkuc3RyaXAoKQogICAgaWYgbm90IGJ1Z19pZDoKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiZXJyb3IiOiAiTWlzc2luZyBidWcgaWQifSl9XX0KICAgIHBhcmFtcyA9IHt9CiAgICBpZiAibmV3X3NpbmNlIiBpbiBhcmdzIGFuZCBhcmdzWyJuZXdfc2luY2UiXToKICAgICAgICBwYXJhbXNbIm5ld19zaW5jZSJdID0gYXJnc1sibmV3X3NpbmNlIl0KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoZiJidWcve2J1Z19pZH0vY29tbWVudCIsIHBhcmFtcz1wYXJhbXMpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kICJidWdzIiBpbiByZXMgYW5kIGJ1Z19pZCBpbiByZXNbImJ1Z3MiXToKICAgICAgICBjb21tZW50cyA9IHJlc1siYnVncyJdW2J1Z19pZF0uZ2V0KCJjb21tZW50cyIsIFtdKQogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IGxlbihjb21tZW50cyksICJjb21tZW50cyI6IGNvbW1lbnRzfSwgaW5kZW50PTIpfV19CiAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiY291bnQiOiAwLCAiY29tbWVudHMiOiBbXSwgInJhdyI6IHJlc30sIGluZGVudD0yKX1dfQoKZGVmIHRvb2xfZ2V0X2F0dGFjaG1lbnRzKGFyZ3M6IERpY3Rbc3RyLCBBbnldKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIGJ1Z19pZCA9IHN0cihhcmdzLmdldCgiaWQiLCAiIikpLnN0cmlwKCkKICAgIGlmIG5vdCBidWdfaWQ6CiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImVycm9yIjogIk1pc3NpbmcgYnVnIGlkIn0pfV19CiAgICByZXMgPSBtYWtlX2FwaV9yZXF1ZXN0KGYiYnVnL3tidWdfaWR9L2F0dGFjaG1lbnQiKQogICAgaWYgaXNpbnN0YW5jZShyZXMsIGRpY3QpIGFuZCAiYnVncyIgaW4gcmVzIGFuZCBidWdfaWQgaW4gcmVzWyJidWdzIl06CiAgICAgICAgYXR0YWNobWVudHMgPSByZXNbImJ1Z3MiXVtidWdfaWRdCiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogbGVuKGF0dGFjaG1lbnRzKSwgImF0dGFjaG1lbnRzIjogYXR0YWNobWVudHN9LCBpbmRlbnQ9Mil9XX0KICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMoeyJjb3VudCI6IDAsICJhdHRhY2htZW50cyI6IFtdLCAicmF3IjogcmVzfSwgaW5kZW50PTIpfV19CgpkZWYgdG9vbF9nZXRfYnVnX2hpc3RvcnkoYXJnczogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgYnVnX2lkID0gc3RyKGFyZ3MuZ2V0KCJpZCIsICIiKSkuc3RyaXAoKQogICAgaWYgbm90IGJ1Z19pZDoKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiZXJyb3IiOiAiTWlzc2luZyBidWcgaWQifSl9XX0KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoZiJidWcve2J1Z19pZH0vaGlzdG9yeSIpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgZGljdCkgYW5kICJidWdzIiBpbiByZXMgYW5kIHJlc1siYnVncyJdOgogICAgICAgIGhpc3RvcnkgPSByZXNbImJ1Z3MiXVswXS5nZXQoImhpc3RvcnkiLCBbXSkKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiY291bnQiOiBsZW4oaGlzdG9yeSksICJoaXN0b3J5IjogaGlzdG9yeX0sIGluZGVudD0yKX1dfQogICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImNvdW50IjogMCwgImhpc3RvcnkiOiBbXSwgInJhdyI6IHJlc30sIGluZGVudD0yKX1dfQoKZGVmIHRvb2xfZ2V0X3VzZXIoYXJnczogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgbmFtZSA9IHVybGxpYi5wYXJzZS5xdW90ZShzdHIoYXJncy5nZXQoIm5hbWUiLCAiIikpLnN0cmlwKCkpCiAgICBpZiBub3QgbmFtZToKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiZXJyb3IiOiAiTWlzc2luZyB1c2VyIG5hbWUifSl9XX0KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoZiJ1c2VyL3tuYW1lfSIpCiAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgpkZWYgdG9vbF9jcmVhdGVfYnVnKGFyZ3M6IERpY3Rbc3RyLCBBbnldKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoImJ1ZyIsIG1ldGhvZD0iUE9TVCIsIGRhdGE9YXJncykKICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCmRlZiB0b29sX3VwZGF0ZV9idWcoYXJnczogRGljdFtzdHIsIEFueV0pIC0+IERpY3Rbc3RyLCBBbnldOgogICAgYnVnX2lkID0gc3RyKGFyZ3MucG9wKCJpZCIsICIiKSkuc3RyaXAoKQogICAgaWYgbm90IGJ1Z19pZDoKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHsiZXJyb3IiOiAiTWlzc2luZyBidWcgaWQifSl9XX0KICAgIHJlcyA9IG1ha2VfYXBpX3JlcXVlc3QoZiJidWcve2J1Z19pZH0iLCBtZXRob2Q9IlBVVCIsIGRhdGE9YXJncykKICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCmRlZiB0b29sX2NyZWF0ZV9jb21tZW50KGFyZ3M6IERpY3Rbc3RyLCBBbnldKSAtPiBEaWN0W3N0ciwgQW55XToKICAgIGJ1Z19pZCA9IHN0cihhcmdzLnBvcCgiaWQiLCAiIikpLnN0cmlwKCkKICAgIGlmIG5vdCBidWdfaWQ6CiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyh7ImVycm9yIjogIk1pc3NpbmcgYnVnIGlkIn0pfV19CiAgICByZXMgPSBtYWtlX2FwaV9yZXF1ZXN0KGYiYnVnL3tidWdfaWR9L2NvbW1lbnQiLCBtZXRob2Q9IlBPU1QiLCBkYXRhPWFyZ3MpCiAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgpUT09MUyA9IFsKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfYnVnIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmV0Y2ggYSBzaW5nbGUgYnVnIGJ5IElEIG9yIGFsaWFzIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogeyJpZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQnVnIElEIG9yIGFsaWFzIn19LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImlkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9idWdzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIEJ1Z3ppbGxhIGJ1Z3Mgd2l0aCBmaWx0ZXJzLiBFbmZvcmNlcyBSZWNvcmQgbm9ybWFsaXphdGlvbi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicXVpY2tzZWFyY2giOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlF1aWNrc2VhcmNoIHF1ZXJ5IHN0cmluZyJ9LAogICAgICAgICAgICAgICAgInN1bW1hcnkiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlRleHQgdG8gc2VhcmNoIGluIHN1bW1hcnkifSwKICAgICAgICAgICAgICAgICJwcm9kdWN0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJQcm9kdWN0IG5hbWUifSwKICAgICAgICAgICAgICAgICJjb21wb25lbnQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkNvbXBvbmVudCBuYW1lIn0sCiAgICAgICAgICAgICAgICAic3RhdHVzIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJCdWcgc3RhdHVzIn0sCiAgICAgICAgICAgICAgICAicmVzb2x1dGlvbiI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQnVnIHJlc29sdXRpb24ifSwKICAgICAgICAgICAgICAgICJwcmlvcml0eSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiUHJpb3JpdHkifSwKICAgICAgICAgICAgICAgICJzZXZlcml0eSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiU2V2ZXJpdHkifSwKICAgICAgICAgICAgICAgICJsaW1pdCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk1heCByZXN1bHRzIHRvIHJldHVybiIsICJkZWZhdWx0IjogMjB9LAogICAgICAgICAgICAgICAgIm9mZnNldCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIlBhZ2luYXRpb24gb2Zmc2V0IiwgImRlZmF1bHQiOiAwfQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfcHJvZHVjdHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IEJ1Z3ppbGxhIHByb2R1Y3RzLiBFbmZvcmNlcyBSZWNvcmQgbm9ybWFsaXphdGlvbi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAidHlwZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IHByb2R1Y3QgdHlwZSAoYWNjZXNzaWJsZS9lbnRlcmFibGUpIiwgImRlZmF1bHQiOiAiYWNjZXNzaWJsZSJ9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9wcm9kdWN0IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHByb2R1Y3QgZGV0YWlscyBpbmNsdWRpbmcgY29tcG9uZW50cyBhbmQgdmVyc2lvbnMiLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7Im5hbWUiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlByb2R1Y3QgbmFtZSJ9fSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJuYW1lIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9jb21tZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkdldCBhbGwgY29tbWVudHMgZm9yIGEgYnVnLiBFbmZvcmNlcyBSZWNvcmQgbm9ybWFsaXphdGlvbi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkJ1ZyBJRCBvciBhbGlhcyJ9LAogICAgICAgICAgICAgICAgIm5ld19zaW5jZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiSVNPIDg2MDEgZGF0ZXRpbWUifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImlkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9hdHRhY2htZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYXR0YWNobWVudHMgZm9yIGEgYnVnLiBFbmZvcmNlcyBSZWNvcmQgbm9ybWFsaXphdGlvbi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7ImlkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJCdWcgSUQgb3IgYWxpYXMifX0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2J1Z19oaXN0b3J5IiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiR2V0IHRoZSBmaWVsZC1jaGFuZ2UgaGlzdG9yeSBmb3IgYSBidWcuIEVuZm9yY2VzIFJlY29yZCBub3JtYWxpemF0aW9uLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsiaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkJ1ZyBJRCBvciBhbGlhcyJ9fSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJpZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfdXNlciIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxvb2sgdXAgYSBCdWd6aWxsYSB1c2VyIGJ5IGVtYWlsIG9yIGxvZ2luIG5hbWUiLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7Im5hbWUiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlVzZXIgZW1haWwgb3IgbG9naW4gbmFtZSJ9fSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJuYW1lIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImNyZWF0ZV9idWciLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJDcmVhdGUgYSBuZXcgYnVnLiBSZXF1aXJlcyBNQ1BfQlVHWklMTEFfQVBJX0tFWS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvZHVjdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiUHJvZHVjdCBuYW1lIn0sCiAgICAgICAgICAgICAgICAiY29tcG9uZW50IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJDb21wb25lbnQgbmFtZSJ9LAogICAgICAgICAgICAgICAgInN1bW1hcnkiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlN1bW1hcnkifSwKICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJQcm9kdWN0IHZlcnNpb24gYWZmZWN0ZWQifSwKICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRGV0YWlsZWQgZGVzY3JpcHRpb24ifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2R1Y3QiLCAiY29tcG9uZW50IiwgInN1bW1hcnkiLCAidmVyc2lvbiJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJ1cGRhdGVfYnVnIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiVXBkYXRlIGZpZWxkcyBvbiBhbiBleGlzdGluZyBidWcuIFJlcXVpcmVzIE1DUF9CVUdaSUxMQV9BUElfS0VZLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJpZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQnVnIElEIHRvIHVwZGF0ZSJ9LAogICAgICAgICAgICAgICAgInN0YXR1cyI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiTmV3IHN0YXR1cyJ9LAogICAgICAgICAgICAgICAgInJlc29sdXRpb24iOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlJlc29sdXRpb24ifSwKICAgICAgICAgICAgICAgICJjb21tZW50IjogeyJ0eXBlIjogIm9iamVjdCIsICJkZXNjcmlwdGlvbiI6ICJDb21tZW50IHRvIGF0dGFjaCJ9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiY3JlYXRlX2NvbW1lbnQiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJQb3N0IGEgY29tbWVudCBvbiBhIGJ1Zy4gUmVxdWlyZXMgTUNQX0JVR1pJTExBX0FQSV9LRVkuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImlkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJCdWcgSUQgb3IgYWxpYXMifSwKICAgICAgICAgICAgICAgICJjb21tZW50IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJDb21tZW50IHRleHQifQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImlkIiwgImNvbW1lbnQiXQogICAgICAgIH0KICAgIH0KXQoKVE9PTF9NQVAgPSB7CiAgICAiZ2V0X2J1ZyI6IHRvb2xfZ2V0X2J1ZywKICAgICJzZWFyY2hfYnVncyI6IHRvb2xfc2VhcmNoX2J1Z3MsCiAgICAiZ2V0X3Byb2R1Y3RzIjogdG9vbF9nZXRfcHJvZHVjdHMsCiAgICAiZ2V0X3Byb2R1Y3QiOiB0b29sX2dldF9wcm9kdWN0LAogICAgImdldF9jb21tZW50cyI6IHRvb2xfZ2V0X2NvbW1lbnRzLAogICAgImdldF9hdHRhY2htZW50cyI6IHRvb2xfZ2V0X2F0dGFjaG1lbnRzLAogICAgImdldF9idWdfaGlzdG9yeSI6IHRvb2xfZ2V0X2J1Z19oaXN0b3J5LAogICAgImdldF91c2VyIjogdG9vbF9nZXRfdXNlciwKICAgICJjcmVhdGVfYnVnIjogdG9vbF9jcmVhdGVfYnVnLAogICAgInVwZGF0ZV9idWciOiB0b29sX3VwZGF0ZV9idWcsCiAgICAiY3JlYXRlX2NvbW1lbnQiOiB0b29sX2NyZWF0ZV9jb21tZW50LAp9CgpkZWYgZXhlY3V0ZV90b29sKHRvb2xfbmFtZTogc3RyLCBhcmdzOiBEaWN0W3N0ciwgQW55XSkgLT4gRGljdFtzdHIsIEFueV06CiAgICBoYW5kbGVyID0gVE9PTF9NQVAuZ2V0KHRvb2xfbmFtZSkKICAgIGlmIG5vdCBoYW5kbGVyOgogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGYiRXJyb3I6IFRvb2wgJ3t0b29sX25hbWV9JyBub3QgZm91bmQuIn1dLCAiaXNFcnJvciI6IFRydWV9CiAgICByZXR1cm4gaGFuZGxlcihhcmdzKQoKZGVmIG1haW4oKToKICAgIHdoaWxlIFRydWU6CiAgICAgICAgdHJ5OgogICAgICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgICAgICBicmVhawogICAgICAgICAgICBsaW5lID0gbGluZS5zdHJpcCgpCiAgICAgICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICAgICAgY29udGludWUKICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgcmVxdWVzdCA9IGpzb24ubG9hZHMobGluZSkKICAgICAgICAgICAgZXhjZXB0IGpzb24uSlNPTkRlY29kZUVycm9yIGFzIGplOgogICAgICAgICAgICAgICAgbG9nZ2VyLmVycm9yKGYiTWFsZm9ybWVkIEpTT04tUlBDIHJlY2VpdmVkOiB7amV9IikKICAgICAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgICAgICAgICAKICAgICAgICAgICAgcmVxX2lkID0gcmVxdWVzdC5nZXQoImlkIikKICAgICAgICAgICAgbWV0aG9kID0gcmVxdWVzdC5nZXQoIm1ldGhvZCIpCiAgICAgICAgICAgIHBhcmFtcyA9IHJlcXVlc3QuZ2V0KCJwYXJhbXMiLCB7fSkKICAgICAgICAgICAgCiAgICAgICAgICAgIGlmIG1ldGhvZCA9PSAiaW5pdGlhbGl6ZSI6CiAgICAgICAgICAgICAgICByZXNwb25zZSA9IHsKICAgICAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICAgICAicHJvdG9jb2xWZXJzaW9uIjogIjIwMjQtMTEtMDUiLAogICAgICAgICAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogeyJ0b29scyI6IHt9fSwKICAgICAgICAgICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7Im5hbWUiOiAiYnVnemlsbGEtbWNwLXNlcnZlciIsICJ2ZXJzaW9uIjogIjEuMC4wIn0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJub3RpZmljYXRpb25zL2luaXRpYWxpemVkIjoKICAgICAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7InRvb2xzIjogVE9PTFN9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICAgICAgICAgIHRvb2xfbmFtZSA9IHBhcmFtcy5nZXQoIm5hbWUiKQogICAgICAgICAgICAgICAgdG9vbF9hcmdzID0gcGFyYW1zLmdldCgiYXJndW1lbnRzIiwge30pCiAgICAgICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAgICAgICAgdG9vbF9yZXN1bHQgPSBleGVjdXRlX3Rvb2wodG9vbF9uYW1lLCB0b29sX2FyZ3MpCiAgICAgICAgICAgICAgICAgICAgY29udGVudF90ZXh0ID0gdG9vbF9yZXN1bHQuZ2V0KCJjb250ZW50IiwgW3t9XSlbMF0uZ2V0KCJ0ZXh0IiwgIiIpCiAgICAgICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgICAgICBzdHJ1Y3R1cmVkX2NvbnRlbnQgPSBqc29uLmxvYWRzKGNvbnRlbnRfdGV4dCkgaWYgY29udGVudF90ZXh0IGVsc2Uge30KICAgICAgICAgICAgICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICAgICAgICAgICAgICBzdHJ1Y3R1cmVkX2NvbnRlbnQgPSB7InJlc3VsdCI6IGNvbnRlbnRfdGV4dH0KICAgICAgICAgICAgICAgICAgICBpZiBub3QgaXNpbnN0YW5jZShzdHJ1Y3R1cmVkX2NvbnRlbnQsIGRpY3QpOgogICAgICAgICAgICAgICAgICAgICAgICBzdHJ1Y3R1cmVkX2NvbnRlbnQgPSB7ImNvdW50IjogbGVuKHN0cnVjdHVyZWRfY29udGVudCksICJpdGVtcyI6IHN0cnVjdHVyZWRfY29udGVudH0KICAgICAgICAgICAgICAgICAgICB0b29sX3Jlc3VsdFsic3RydWN0dXJlZENvbnRlbnQiXSA9IHN0cnVjdHVyZWRfY29udGVudAogICAgICAgICAgICAgICAgICAgIHJlc3BvbnNlID0geyJqc29ucnBjIjogIjIuMCIsICJpZCI6IHJlcV9pZCwgInJlc3VsdCI6IHRvb2xfcmVzdWx0fQogICAgICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBleDoKICAgICAgICAgICAgICAgICAgICBsb2dnZXIuZXJyb3IoZiJFcnJvciBleGVjdXRpbmcgdG9vbCB7dG9vbF9uYW1lfToge2V4fSIpCiAgICAgICAgICAgICAgICAgICAgcmVzcG9uc2UgPSB7CiAgICAgICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICAgICAgICAgImVycm9yIjogeyJjb2RlIjogLTMyNjAzLCAibWVzc2FnZSI6IGYiSW50ZXJuYWwgdG9vbCBleGVjdXRpb24gZXJyb3I6IHtzdHIoZXgpfSJ9CiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICBlbGlmIG1ldGhvZCA9PSAicGluZyI6CiAgICAgICAgICAgICAgICByZXNwb25zZSA9IHsianNvbnJwYyI6ICIyLjAiLCAiaWQiOiByZXFfaWQsICJyZXN1bHQiOiB7fX0KICAgICAgICAgICAgZWxzZToKICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJlcnJvciI6IHsiY29kZSI6IC0zMjYwMSwgIm1lc3NhZ2UiOiBmIk1ldGhvZCAne21ldGhvZH0nIG5vdCBmb3VuZC4ifQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgCiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwb25zZSkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgICAgIGxvZ2dlci5lcnJvcihmIlRvcC1sZXZlbCBzZXJ2ZXIgZXJyb3I6IHtlfSIpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
    'jira_suse_mcp.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKQ3VzdG9tIE1vZGVsIENvbnRleHQgUHJvdG9jb2wgKE1DUCkgU2VydmVyIGZvciBKaXJhIChqaXJhLnN1c2UuY29tKS4KSW1wbGVtZW50cyBzdGFuZGFyZCBzdGRpbyBKU09OLVJQQyAyLjAgaW50ZXJmYWNlIHN1cHBvcnRpbmcgaW5pdGlhbGl6ZSwgdG9vbHMvbGlzdCwgYW5kIHRvb2xzL2NhbGwuCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQgb3MKaW1wb3J0IGpzb24KaW1wb3J0IHVybGxpYi5yZXF1ZXN0CmltcG9ydCB1cmxsaWIuZXJyb3IKaW1wb3J0IHVybGxpYi5wYXJzZQoKSklSQV9CQVNFX1VSTCA9IG9zLmVudmlyb24uZ2V0KCJKSVJBX1VSTCIsICJodHRwczovL2ppcmEuc3VzZS5jb20iKS5yc3RyaXAoIi8iKQpKSVJBX1RPS0VOID0gb3MuZW52aXJvbi5nZXQoIkpJUkFfVE9LRU4iKSBvciBvcy5lbnZpcm9uLmdldCgiSklSQV9BUElfVE9LRU4iKSBvciBvcy5lbnZpcm9uLmdldCgiSklSQV9QQVQiKQpKSVJBX1VTRVJOQU1FID0gb3MuZW52aXJvbi5nZXQoIkpJUkFfVVNFUk5BTUUiKQpKSVJBX1BBU1NXT1JEID0gb3MuZW52aXJvbi5nZXQoIkpJUkFfUEFTU1dPUkQiKQoKZGVmIG1ha2VfamlyYV9yZXF1ZXN0KGVuZHBvaW50OiBzdHIsIG1ldGhvZDogc3RyID0gIkdFVCIsIGRhdGE6IGRpY3QgPSBOb25lKSAtPiBkaWN0OgogICAgdXJsID0gZiJ7SklSQV9CQVNFX1VSTH17ZW5kcG9pbnR9IgogICAgaGVhZGVycyA9IHsKICAgICAgICAiQWNjZXB0IjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJDb250ZW50LVR5cGUiOiAiYXBwbGljYXRpb24vanNvbiIsCiAgICAgICAgIlVzZXItQWdlbnQiOiAiSmlyYS1TVVNFLU1DUC1TZXJ2ZXIvMS4wIgogICAgfQoKICAgIGlmIEpJUkFfVE9LRU46CiAgICAgICAgaGVhZGVyc1siQXV0aG9yaXphdGlvbiJdID0gZiJCZWFyZXIge0pJUkFfVE9LRU59IgogICAgZWxpZiBKSVJBX1VTRVJOQU1FIGFuZCBKSVJBX1BBU1NXT1JEOgogICAgICAgIGltcG9ydCBiYXNlNjQKICAgICAgICBhdXRoX3BhaXIgPSBmIntKSVJBX1VTRVJOQU1FfTp7SklSQV9QQVNTV09SRH0iLmVuY29kZSgidXRmLTgiKQogICAgICAgIGVuY29kZWQgPSBiYXNlNjQuYjY0ZW5jb2RlKGF1dGhfcGFpcikuZGVjb2RlKCJ1dGYtOCIpCiAgICAgICAgaGVhZGVyc1siQXV0aG9yaXphdGlvbiJdID0gZiJCYXNpYyB7ZW5jb2RlZH0iCgogICAgYm9keV9ieXRlcyA9IE5vbmUKICAgIGlmIGRhdGEgaXMgbm90IE5vbmU6CiAgICAgICAgYm9keV9ieXRlcyA9IGpzb24uZHVtcHMoZGF0YSkuZW5jb2RlKCJ1dGYtOCIpCgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdCh1cmwsIGRhdGE9Ym9keV9ieXRlcywgaGVhZGVycz1oZWFkZXJzLCBtZXRob2Q9bWV0aG9kKQogICAgCiAgICB0cnk6CiAgICAgICAgaW1wb3J0IHNzbAogICAgICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgICAgICB3aXRoIHVybGxpYi5yZXF1ZXN0LnVybG9wZW4ocmVxLCB0aW1lb3V0PTE1LCBjb250ZXh0PWN0eCkgYXMgcmVzcG9uc2U6CiAgICAgICAgICAgIHJlc19ib2R5ID0gcmVzcG9uc2UucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICBpZiByZXNfYm9keToKICAgICAgICAgICAgICAgIHJldHVybiB7InN0YXR1cyI6IHJlc3BvbnNlLnN0YXR1cywgImRhdGEiOiBqc29uLmxvYWRzKHJlc19ib2R5KX0KICAgICAgICAgICAgcmV0dXJuIHsic3RhdHVzIjogcmVzcG9uc2Uuc3RhdHVzLCAiZGF0YSI6IHt9fQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIHRyeToKICAgICAgICAgICAgcGFyc2VkX2VyciA9IGpzb24ubG9hZHMoZXJyX2JvZHkpCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgcGFyc2VkX2VyciA9IGVycl9ib2R5CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkhUVFAge2UuY29kZX06IHtlLnJlYXNvbn0iLCAiZGV0YWlscyI6IHBhcnNlZF9lcnJ9CiAgICBleGNlcHQgRXhjZXB0aW9uIGFzIGU6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBzdHIoZSl9CgpUT09MUyA9IFsKICAgIHsKICAgICAgICAibmFtZSI6ICJqaXJhX2dldF9pc3N1ZSIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkZldGNoIGRldGFpbHMgb2YgYSBKaXJhIGlzc3VlIGZyb20gamlyYS5zdXNlLmNvbSBieSBpc3N1ZSBrZXkgb3IgSUQgKGUuZy4gU0xFLTEyMzQpLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJpc3N1ZV9rZXkiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIEppcmEgaXNzdWUga2V5IChlLmcuICdTTEUtMTIzNCcgb3IgJ2JzYyMxMjM0NTYnKSIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiZXhwYW5kIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIGZpZWxkcyBvciBtZXRhZGF0YSB0byBleHBhbmQgKGUuZy4gJ3JlbmRlcmVkRmllbGRzLG5hbWVzJykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiaXNzdWVfa2V5Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImppcmFfc2VhcmNoX2lzc3VlcyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlNlYXJjaCBKaXJhIGlzc3VlcyB1c2luZyBKUUwgKEppcmEgUXVlcnkgTGFuZ3VhZ2UpIG9uIGppcmEuc3VzZS5jb20uIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImpxbCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgSlFMIHNlYXJjaCBxdWVyeSBzdHJpbmcgKGUuZy4gJ3Byb2plY3QgPSBTTEUgQU5EIHN0YXR1cyA9IE9wZW4gT1JERVIgQlkgY3JlYXRlZCBERVNDJykiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgIm1heF9yZXN1bHRzIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImludGVnZXIiLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBpc3N1ZXMgdG8gcmV0dXJuIChkZWZhdWx0OiAxMCwgbWF4OiA1MCkiCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImZpZWxkcyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJhcnJheSIsCiAgICAgICAgICAgICAgICAgICAgIml0ZW1zIjogeyJ0eXBlIjogInN0cmluZyJ9LAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IG9mIGZpZWxkcyB0byByZXR1cm4gKGUuZy4gWydzdW1tYXJ5JywgJ3N0YXR1cycsICdhc3NpZ25lZScsICdwcmlvcml0eSddKSIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJqcWwiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiamlyYV9nZXRfY29tbWVudHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJGZXRjaCBjb21tZW50cyBmb3IgYSBzcGVjaWZpYyBKaXJhIGlzc3VlIG9uIGppcmEuc3VzZS5jb20uIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImlzc3VlX2tleSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgSmlyYSBpc3N1ZSBrZXkgKGUuZy4gJ1NMRS0xMjM0JykiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiaXNzdWVfa2V5Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImppcmFfZ2V0X3Byb2plY3QiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgSmlyYSBwcm9qZWN0IG1ldGFkYXRhIGFuZCBkZXRhaWxzIGJ5IHByb2plY3Qga2V5IG9yIElEIGZyb20gamlyYS5zdXNlLmNvbS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicHJvamVjdF9rZXkiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIEppcmEgcHJvamVjdCBrZXkgKGUuZy4gJ1NMRScpIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInByb2plY3Rfa2V5Il0KICAgICAgICB9CiAgICB9Cl0KCmRlZiBoYW5kbGVfdG9vbF9jYWxsKG5hbWU6IHN0ciwgYXJnczogZGljdCkgLT4gZGljdDoKICAgIGlmIG5hbWUgPT0gImppcmFfZ2V0X2lzc3VlIjoKICAgICAgICBpc3N1ZV9rZXkgPSBhcmdzLmdldCgiaXNzdWVfa2V5IiwgIiIpLnN0cmlwKCkKICAgICAgICBleHBhbmQgPSBhcmdzLmdldCgiZXhwYW5kIikKICAgICAgICBlbmRwb2ludCA9IGYiL3Jlc3QvYXBpLzIvaXNzdWUve3VybGxpYi5wYXJzZS5xdW90ZShpc3N1ZV9rZXkpfSIKICAgICAgICBpZiBleHBhbmQ6CiAgICAgICAgICAgIGVuZHBvaW50ICs9IGYiP2V4cGFuZD17dXJsbGliLnBhcnNlLnF1b3RlKGV4cGFuZCl9IgogICAgICAgIHJlcyA9IG1ha2VfamlyYV9yZXF1ZXN0KGVuZHBvaW50KQogICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6IGpzb24uZHVtcHMocmVzLCBpbmRlbnQ9Mil9XX0KCiAgICBlbGlmIG5hbWUgPT0gImppcmFfc2VhcmNoX2lzc3VlcyI6CiAgICAgICAganFsID0gYXJncy5nZXQoImpxbCIsICIiKQogICAgICAgIG1heF9yZXN1bHRzID0gbWluKGludChhcmdzLmdldCgibWF4X3Jlc3VsdHMiLCAxMCkpLCA1MCkKICAgICAgICBmaWVsZHMgPSBhcmdzLmdldCgiZmllbGRzIiwgWyJzdW1tYXJ5IiwgInN0YXR1cyIsICJhc3NpZ25lZSIsICJwcmlvcml0eSIsICJjcmVhdGVkIiwgInVwZGF0ZWQiXSkKICAgICAgICBwYXlsb2FkID0gewogICAgICAgICAgICAianFsIjoganFsLAogICAgICAgICAgICAibWF4UmVzdWx0cyI6IG1heF9yZXN1bHRzLAogICAgICAgICAgICAiZmllbGRzIjogZmllbGRzCiAgICAgICAgfQogICAgICAgIHJlcyA9IG1ha2VfamlyYV9yZXF1ZXN0KCIvcmVzdC9hcGkvMi9zZWFyY2giLCBtZXRob2Q9IlBPU1QiLCBkYXRhPXBheWxvYWQpCiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyhyZXMsIGluZGVudD0yKX1dfQoKICAgIGVsaWYgbmFtZSA9PSAiamlyYV9nZXRfY29tbWVudHMiOgogICAgICAgIGlzc3VlX2tleSA9IGFyZ3MuZ2V0KCJpc3N1ZV9rZXkiLCAiIikuc3RyaXAoKQogICAgICAgIGVuZHBvaW50ID0gZiIvcmVzdC9hcGkvMi9pc3N1ZS97dXJsbGliLnBhcnNlLnF1b3RlKGlzc3VlX2tleSl9L2NvbW1lbnQiCiAgICAgICAgcmVzID0gbWFrZV9qaXJhX3JlcXVlc3QoZW5kcG9pbnQpCiAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjoganNvbi5kdW1wcyhyZXMsIGluZGVudD0yKX1dfQoKICAgIGVsaWYgbmFtZSA9PSAiamlyYV9nZXRfcHJvamVjdCI6CiAgICAgICAgcHJvamVjdF9rZXkgPSBhcmdzLmdldCgicHJvamVjdF9rZXkiLCAiIikuc3RyaXAoKQogICAgICAgIGVuZHBvaW50ID0gZiIvcmVzdC9hcGkvMi9wcm9qZWN0L3t1cmxsaWIucGFyc2UucXVvdGUocHJvamVjdF9rZXkpfSIKICAgICAgICByZXMgPSBtYWtlX2ppcmFfcmVxdWVzdChlbmRwb2ludCkKICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBqc29uLmR1bXBzKHJlcywgaW5kZW50PTIpfV19CgogICAgZWxzZToKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiaXNFcnJvciI6IFRydWUsCiAgICAgICAgICAgICJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiBmIlVua25vd24gdG9vbDoge25hbWV9In1dCiAgICAgICAgfQoKZGVmIHByb2Nlc3NfbWVzc2FnZShtc2c6IGRpY3QpIC0+IGRpY3Q6CiAgICBtZXRob2QgPSBtc2cuZ2V0KCJtZXRob2QiKQogICAgbXNnX2lkID0gbXNnLmdldCgiaWQiKQoKICAgIGlmIG1ldGhvZCA9PSAiaW5pdGlhbGl6ZSI6CiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgImlkIjogbXNnX2lkLAogICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgInByb3RvY29sVmVyc2lvbiI6ICIyMDI0LTExLTA1IiwKICAgICAgICAgICAgICAgICJjYXBhYmlsaXRpZXMiOiB7CiAgICAgICAgICAgICAgICAgICAgInRvb2xzIjoge30KICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAic2VydmVySW5mbyI6IHsKICAgICAgICAgICAgICAgICAgICAibmFtZSI6ICJqaXJhLXN1c2UtY29tIiwKICAgICAgICAgICAgICAgICAgICAidmVyc2lvbiI6ICIxLjAuMCIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIH0KCiAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCIgb3IgbWV0aG9kID09ICJpbml0aWFsaXplZCI6CiAgICAgICAgIyBOb3RpZmljYXRpb24gLSBubyByZXNwb25zZSByZXF1aXJlZAogICAgICAgIHJldHVybiBOb25lCgogICAgZWxpZiBtZXRob2QgPT0gInBpbmciOgogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHt9CiAgICAgICAgfQoKICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAidG9vbHMiOiBUT09MUwogICAgICAgICAgICB9CiAgICAgICAgfQoKICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9jYWxsIjoKICAgICAgICBwYXJhbXMgPSBtc2cuZ2V0KCJwYXJhbXMiLCB7fSkKICAgICAgICB0b29sX25hbWUgPSBwYXJhbXMuZ2V0KCJuYW1lIikKICAgICAgICB0b29sX2FyZ3MgPSBwYXJhbXMuZ2V0KCJhcmd1bWVudHMiLCB7fSkKICAgICAgICByZXN1bHQgPSBoYW5kbGVfdG9vbF9jYWxsKHRvb2xfbmFtZSwgdG9vbF9hcmdzKQogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICJpZCI6IG1zZ19pZCwKICAgICAgICAgICAgInJlc3VsdCI6IHJlc3VsdAogICAgICAgIH0KCiAgICBlbHNlOgogICAgICAgIGlmIG1zZ19pZCBpcyBub3QgTm9uZToKICAgICAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiBtc2dfaWQsCiAgICAgICAgICAgICAgICAiZXJyb3IiOiB7CiAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDEsCiAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIk1ldGhvZCBub3QgZm91bmQ6IHttZXRob2R9IgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgcmV0dXJuIE5vbmUKCmRlZiBtYWluKCk6CiAgICB3aGlsZSBUcnVlOgogICAgICAgIGxpbmUgPSBzeXMuc3RkaW4ucmVhZGxpbmUoKQogICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICBicmVhawogICAgICAgIGxpbmUgPSBsaW5lLnN0cmlwKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgY29udGludWUKICAgICAgICB0cnk6CiAgICAgICAgICAgIG1zZyA9IGpzb24ubG9hZHMobGluZSkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICByZXNwID0gcHJvY2Vzc19tZXNzYWdlKG1zZykKICAgICAgICBpZiByZXNwIGlzIG5vdCBOb25lOgogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'openqa_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKb3BlblFBIE1DUCBTZXJ2ZXIgQnJpZGdlClByb3ZpZGVzIHRvb2xzIHRvIGludGVyYWN0IHdpdGggb3BlblFBIGluc3RhbmNlcyAoc3VjaCBhcyBvcGVucWEuc3VzZS5kZSBvciBvcGVucWEub3BlbnN1c2Uub3JnKQp2aWEgdGhlIE1vZGVsIENvbnRleHQgUHJvdG9jb2wgKE1DUCkuCiIiIgoKaW1wb3J0IG9zCmltcG9ydCBzeXMKaW1wb3J0IGpzb24KaW1wb3J0IHJlCmltcG9ydCB0aW1lCmltcG9ydCBobWFjCmltcG9ydCBoYXNobGliCmltcG9ydCB1cmxsaWIucmVxdWVzdAppbXBvcnQgdXJsbGliLnBhcnNlCmltcG9ydCBzc2wKCmRlZiBnZXRfY29uZmlnKCk6CiAgICBzZXJ2ZXIgPSBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX1NFUlZFUiIsICJodHRwczovL29wZW5xYS5zdXNlLmRlIikuc3RyaXAoKQogICAgaWYgbm90IHNlcnZlci5zdGFydHN3aXRoKCJodHRwOi8vIikgYW5kIG5vdCBzZXJ2ZXIuc3RhcnRzd2l0aCgiaHR0cHM6Ly8iKToKICAgICAgICBzZXJ2ZXIgPSBmImh0dHBzOi8ve3NlcnZlcn0iCiAgICBzZXJ2ZXIgPSBzZXJ2ZXIucnN0cmlwKCIvIikKICAgIGFwaV9rZXkgPSBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX0FQSV9LRVkiLCAiIikuc3RyaXAoKQogICAgYXBpX3NlY3JldCA9IG9zLmVudmlyb24uZ2V0KCJPUEVOUUFfQVBJX1NFQ1JFVCIsICIiKS5zdHJpcCgpCiAgICByZXR1cm4gc2VydmVyLCBhcGlfa2V5LCBhcGlfc2VjcmV0CgpkZWYgbm9ybWFsaXplX2pvYl9pZChqb2JfaWRfb3JfdXJsKToKICAgIGlmIG5vdCBqb2JfaWRfb3JfdXJsOgogICAgICAgIHJldHVybiAiIgogICAgdmFsID0gc3RyKGpvYl9pZF9vcl91cmwpLnN0cmlwKCkKICAgICMgTWF0Y2ggL3Rlc3RzLzEyMzQ1IG9yIC90MTIzNDUgb3IgYmFyZSBkaWdpdHMKICAgIG0gPSByZS5zZWFyY2gociIoPzp0ZXN0cy98dHxeKShcZCspIiwgdmFsKQogICAgaWYgbToKICAgICAgICByZXR1cm4gbS5ncm91cCgxKQogICAgcmV0dXJuIHZhbAoKZGVmIG1ha2VfcmVxdWVzdChwYXRoLCBtZXRob2Q9IkdFVCIsIHF1ZXJ5X3BhcmFtcz1Ob25lLCBwb3N0X2RhdGE9Tm9uZSk6CiAgICBzZXJ2ZXIsIGFwaV9rZXksIGFwaV9zZWNyZXQgPSBnZXRfY29uZmlnKCkKICAgIGNsZWFuX3BhdGggPSBwYXRoIGlmIHBhdGguc3RhcnRzd2l0aCgiLyIpIGVsc2UgZiIve3BhdGh9IgogICAgaWYgbm90IGNsZWFuX3BhdGguc3RhcnRzd2l0aCgiL2FwaS92MSIpOgogICAgICAgIGNsZWFuX3BhdGggPSBmIi9hcGkvdjF7Y2xlYW5fcGF0aH0iCgogICAgcXVlcnlfc3RyID0gIiIKICAgIGlmIHF1ZXJ5X3BhcmFtczoKICAgICAgICBmaWx0ZXJlZCA9IHtrOiB2IGZvciBrLCB2IGluIHF1ZXJ5X3BhcmFtcy5pdGVtcygpIGlmIHYgaXMgbm90IE5vbmV9CiAgICAgICAgaWYgZmlsdGVyZWQ6CiAgICAgICAgICAgIHF1ZXJ5X3N0ciA9IGYiP3t1cmxsaWIucGFyc2UudXJsZW5jb2RlKGZpbHRlcmVkKX0iCgogICAgZnVsbF91cmwgPSBmIntzZXJ2ZXJ9e2NsZWFuX3BhdGh9e3F1ZXJ5X3N0cn0iCiAgICBwYXRoX2FuZF9xdWVyeSA9IGYie2NsZWFuX3BhdGh9e3F1ZXJ5X3N0cn0iCgogICAgaGVhZGVycyA9IHsKICAgICAgICAiQWNjZXB0IjogImFwcGxpY2F0aW9uL2pzb24iLAogICAgICAgICJVc2VyLUFnZW50IjogIm9wZW5RQS1NQ1AtQnJpZGdlLzEuMCIKICAgIH0KCiAgICBpZiBhcGlfa2V5IGFuZCBhcGlfc2VjcmV0OgogICAgICAgIHRzID0gc3RyKGludCh0aW1lLnRpbWUoKSkpCiAgICAgICAgZGlnZXN0X2lucHV0ID0gZiJ7dHN9e21ldGhvZC51cHBlcigpfXtwYXRoX2FuZF9xdWVyeX0iCiAgICAgICAgc2lnbmF0dXJlID0gaG1hYy5uZXcoCiAgICAgICAgICAgIGFwaV9zZWNyZXQuZW5jb2RlKCJ1dGYtOCIpLAogICAgICAgICAgICBkaWdlc3RfaW5wdXQuZW5jb2RlKCJ1dGYtOCIpLAogICAgICAgICAgICBoYXNobGliLnNoYTEKICAgICAgICApLmhleGRpZ2VzdCgpCiAgICAgICAgaGVhZGVyc1siQVBJS0VZIl0gPSBhcGlfa2V5CiAgICAgICAgaGVhZGVyc1siVElNRVNUQU1QIl0gPSB0cwogICAgICAgIGhlYWRlcnNbIkRJR0VTVCJdID0gc2lnbmF0dXJlCgogICAgZGF0YV9ieXRlcyA9IE5vbmUKICAgIGlmIHBvc3RfZGF0YSBpcyBub3QgTm9uZToKICAgICAgICBpZiBpc2luc3RhbmNlKHBvc3RfZGF0YSwgZGljdCk6CiAgICAgICAgICAgIGRhdGFfYnl0ZXMgPSB1cmxsaWIucGFyc2UudXJsZW5jb2RlKHBvc3RfZGF0YSkuZW5jb2RlKCJ1dGYtOCIpCiAgICAgICAgICAgIGhlYWRlcnNbIkNvbnRlbnQtVHlwZSJdID0gImFwcGxpY2F0aW9uL3gtd3d3LWZvcm0tdXJsZW5jb2RlZCIKICAgICAgICBlbGlmIGlzaW5zdGFuY2UocG9zdF9kYXRhLCBzdHIpOgogICAgICAgICAgICBkYXRhX2J5dGVzID0gcG9zdF9kYXRhLmVuY29kZSgidXRmLTgiKQoKICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgIGN0eC5jaGVja19ob3N0bmFtZSA9IEZhbHNlCiAgICBjdHgudmVyaWZ5X21vZGUgPSBzc2wuQ0VSVF9OT05FCgogICAgcmVxID0gdXJsbGliLnJlcXVlc3QuUmVxdWVzdChmdWxsX3VybCwgZGF0YT1kYXRhX2J5dGVzLCBoZWFkZXJzPWhlYWRlcnMsIG1ldGhvZD1tZXRob2QpCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9MjUpIGFzIHJlc3BvbnNlOgogICAgICAgICAgICBib2R5ID0gcmVzcG9uc2UucmVhZCgpLmRlY29kZSgidXRmLTgiKQogICAgICAgICAgICByZXR1cm4ganNvbi5sb2Fkcyhib2R5KQogICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICBlcnJfYm9keSA9IGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIHRyeToKICAgICAgICAgICAgcGFyc2VkID0ganNvbi5sb2FkcyhlcnJfYm9keSkKICAgICAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiBmIkhUVFAge2UuY29kZX06IHtlLnJlYXNvbn0iLCAiZGV0YWlscyI6IHBhcnNlZCwgInVybCI6IGZ1bGxfdXJsfQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHJldHVybiB7ImVycm9yIjogZiJIVFRQIHtlLmNvZGV9OiB7ZS5yZWFzb259IiwgImRldGFpbHMiOiBlcnJfYm9keSwgInVybCI6IGZ1bGxfdXJsfQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgIHJldHVybiB7ImVycm9yIjogc3RyKGUpLCAidXJsIjogZnVsbF91cmx9CgpUT09MUyA9IFsKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X2pvYnMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IG9wZW5RQSBhdXRvbWF0ZWQgdGVzdCBqb2JzIG1hdGNoaW5nIGZpbHRlcnMgKHN0YXR1cywgcmVzdWx0LCBkaXN0cmksIHZlcnNpb24sIGJ1aWxkLCBhcmNoLCBtYWNoaW5lLCBncm91cGlkKS4gRGVmYXVsdHMgdG8gcmV0dXJuaW5nIHJlY2VudCAxMCBqb2JzIGlmIHVuY29uc3RyYWluZWQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImxpbWl0IjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiTWF4aW11bSBudW1iZXIgb2Ygam9icyB0byByZXR1cm4gKGRlZmF1bHQ6IDEwLCBtYXg6IDEwMCkifSwKICAgICAgICAgICAgICAgICJzdGF0ZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IGpvYiBzdGF0ZSAoZS5nLiAnZG9uZScsICdydW5uaW5nJywgJ3NjaGVkdWxlZCcsICd1cGxvYWRpbmcnLCAnY2FuY2VsbGVkJykifSwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkZpbHRlciBieSBqb2IgcmVzdWx0IChlLmcuICdwYXNzZWQnLCAnZmFpbGVkJywgJ3NvZnRmYWlsZWQnLCAnbm9uZScsICdpbmNvbXBsZXRlJykifSwKICAgICAgICAgICAgICAgICJkaXN0cmkiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIkRpc3RyaWJ1dGlvbiBuYW1lIChlLmcuICdzbGUnLCAnb3BlbnN1c2UnKSJ9LAogICAgICAgICAgICAgICAgInZlcnNpb24iOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIlZlcnNpb24gc3RyaW5nIChlLmcuICcxNS1TUDUnLCAnVHVtYmxld2VlZCcsICcxNi4wJykifSwKICAgICAgICAgICAgICAgICJidWlsZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQnVpbGQgaWRlbnRpZmllciAoZS5nLiAnMjAyNDEwMjAtMScpIn0sCiAgICAgICAgICAgICAgICAidGVzdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGVzdCBzdWl0ZSBuYW1lIn0sCiAgICAgICAgICAgICAgICAiYXJjaCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQXJjaGl0ZWN0dXJlIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcsICdzMzkweCcpIn0sCiAgICAgICAgICAgICAgICAibWFjaGluZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiTWFjaGluZSBkZWZpbml0aW9uIChlLmcuICc2NGJpdCcsICd1ZWZpJykifSwKICAgICAgICAgICAgICAgICJncm91cGlkIjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiSm9iIGdyb3VwIElEIn0KICAgICAgICAgICAgfQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2pvYiIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGNvbXByZWhlbnNpdmUgc3RhdHVzLCBleGVjdXRpb24gcmVzdWx0cywgdGVzdCBzdWl0ZSBwYXJhbWV0ZXJzLCBhbmQgY2hpbGQvcGFyZW50IGxpbmtzIGZvciBhIHNwZWNpZmljIG9wZW5RQSBqb2IuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImpvYl9pZCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAib3BlblFBIGpvYiBJRCBvciBmdWxsIFVSTCAoZS5nLiAyNTA3NTg5OSBvciBodHRwczovL29wZW5xYS5zdXNlLmRlL3Rlc3RzLzI1MDc1ODk5KSJ9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9qb2JfZGV0YWlscyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGRldGFpbGVkIG1vZHVsZS1ieS1tb2R1bGUgdGVzdCBleGVjdXRpb24gcmVzdWx0cywgc3RlcCBzY3JlZW5zaG90cywgYW5kIGZhaWx1cmUgZGV0YWlscyBmb3IgYW4gb3BlblFBIGpvYi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiam9iX2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJvcGVuUUEgam9iIElEIG9yIGZ1bGwgVVJMIn0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJqb2JfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAibGlzdF9qb2JfZ3JvdXBzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGlzdCBhbGwgY29uZmlndXJlZCBqb2IgZ3JvdXBzIG9yIGZldGNoIGRldGFpbHMgb2YgYSBzcGVjaWZpYyBqb2IgZ3JvdXAgaW4gb3BlblFBLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJncm91cF9pZCI6IHsidHlwZSI6ICJpbnRlZ2VyIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIEpvYiBncm91cCBJRCB0byBmZXRjaCBkZXRhaWxzIGZvciBhIHNpbmdsZSBncm91cCJ9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3Rfd29ya2VycyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYWxsIHJlZ2lzdGVyZWQgb3BlblFBIHdvcmtlciBob3N0cyBhbmQgaW5zdGFuY2VzIGFsb25nIHdpdGggdGhlaXIgc3RhdHVzIChpZGxlLCBydW5uaW5nLCBkZWFkKSBhbmQgYWN0aXZlIGpvYiBhc3NpZ25tZW50cy4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7fQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2pvYl9jb21tZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIHVzZXIgY29tbWVudHMgYW5kIHRyaWFnZSBub3RlcyBhdHRhY2hlZCB0byBhIHNwZWNpZmljIG9wZW5RQSB0ZXN0IGpvYi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiam9iX2lkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJvcGVuUUEgam9iIElEIG9yIFVSTCJ9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3RfYnVncyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYWN0aXZlIGJ1Z3MgYW5kIGlzc3VlcyB0cmFja2VkIGFjcm9zcyBvcGVuUUEgdGVzdCBydW5zLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJidWdfaWQiOiB7InR5cGUiOiAic3RyaW5nIiwgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIGJ1ZyByZWZlcmVuY2Ugb3IgSUQifQogICAgICAgICAgICB9CiAgICAgICAgfQogICAgfQpdCgpkZWYgaGFuZGxlX2xpc3Rfam9icyhhcmdzKToKICAgIGxpbWl0ID0gYXJncy5nZXQoImxpbWl0IiwgMTApCiAgICBpZiBsaW1pdCBpcyBOb25lIG9yIGxpbWl0IDw9IDA6CiAgICAgICAgbGltaXQgPSAxMAogICAgbGltaXQgPSBtaW4obGltaXQsIDEwMCkKCiAgICBwYXJhbXMgPSB7ImxpbWl0IjogbGltaXR9CiAgICBmb3IgayBpbiBbInN0YXRlIiwgInJlc3VsdCIsICJkaXN0cmkiLCAidmVyc2lvbiIsICJidWlsZCIsICJ0ZXN0IiwgImFyY2giLCAibWFjaGluZSIsICJncm91cGlkIl06CiAgICAgICAgaWYgayBpbiBhcmdzIGFuZCBhcmdzW2tdIGlzIG5vdCBOb25lOgogICAgICAgICAgICBwYXJhbXNba10gPSBhcmdzW2tdCgogICAgcmVzID0gbWFrZV9yZXF1ZXN0KCJqb2JzIiwgcXVlcnlfcGFyYW1zPXBhcmFtcykKICAgIGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KSBhbmQgImpvYnMiIGluIHJlczoKICAgICAgICBqb2JzID0gcmVzWyJqb2JzIl0KICAgICAgICByZXR1cm4geyJjb3VudCI6IGxlbihqb2JzKSwgImpvYnMiOiBqb2JzfQogICAgcmV0dXJuIHJlcwoKZGVmIGhhbmRsZV9nZXRfam9iKGFyZ3MpOgogICAgam9iX2lkID0gbm9ybWFsaXplX2pvYl9pZChhcmdzLmdldCgiam9iX2lkIikpCiAgICBpZiBub3Qgam9iX2lkOgogICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcmVxdWlyZWQgam9iX2lkIn0KICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJqb2JzL3tqb2JfaWR9IikKCmRlZiBoYW5kbGVfZ2V0X2pvYl9kZXRhaWxzKGFyZ3MpOgogICAgam9iX2lkID0gbm9ybWFsaXplX2pvYl9pZChhcmdzLmdldCgiam9iX2lkIikpCiAgICBpZiBub3Qgam9iX2lkOgogICAgICAgIHJldHVybiB7ImVycm9yIjogIk1pc3NpbmcgcmVxdWlyZWQgam9iX2lkIn0KICAgIHJldHVybiBtYWtlX3JlcXVlc3QoZiJqb2JzL3tqb2JfaWR9L2RldGFpbHMiKQoKZGVmIGhhbmRsZV9saXN0X2pvYl9ncm91cHMoYXJncyk6CiAgICBncm91cF9pZCA9IGFyZ3MuZ2V0KCJncm91cF9pZCIpCiAgICBpZiBncm91cF9pZDoKICAgICAgICByZXR1cm4gbWFrZV9yZXF1ZXN0KGYiam9iX2dyb3Vwcy97Z3JvdXBfaWR9IikKICAgIHJlcyA9IG1ha2VfcmVxdWVzdCgiam9iX2dyb3VwcyIpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgbGlzdCk6CiAgICAgICAgcmV0dXJuIHsiY291bnQiOiBsZW4ocmVzKSwgImdyb3VwcyI6IHJlc30KICAgIHJldHVybiByZXMKCmRlZiBoYW5kbGVfbGlzdF93b3JrZXJzKGFyZ3MpOgogICAgcmVzID0gbWFrZV9yZXF1ZXN0KCJ3b3JrZXJzIikKICAgIGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KSBhbmQgIndvcmtlcnMiIGluIHJlczoKICAgICAgICByZXR1cm4gcmVzCiAgICBpZiBpc2luc3RhbmNlKHJlcywgbGlzdCk6CiAgICAgICAgcmV0dXJuIHsiY291bnQiOiBsZW4ocmVzKSwgIndvcmtlcnMiOiByZXN9CiAgICByZXR1cm4gcmVzCgpkZWYgaGFuZGxlX2dldF9qb2JfY29tbWVudHMoYXJncyk6CiAgICBqb2JfaWQgPSBub3JtYWxpemVfam9iX2lkKGFyZ3MuZ2V0KCJqb2JfaWQiKSkKICAgIGlmIG5vdCBqb2JfaWQ6CiAgICAgICAgcmV0dXJuIHsiZXJyb3IiOiAiTWlzc2luZyByZXF1aXJlZCBqb2JfaWQifQogICAgcmVzID0gbWFrZV9yZXF1ZXN0KGYiam9icy97am9iX2lkfS9jb21tZW50cyIpCiAgICBpZiBpc2luc3RhbmNlKHJlcywgbGlzdCk6CiAgICAgICAgcmV0dXJuIHsiY291bnQiOiBsZW4ocmVzKSwgImNvbW1lbnRzIjogcmVzfQogICAgcmV0dXJuIHJlcwoKZGVmIGhhbmRsZV9saXN0X2J1Z3MoYXJncyk6CiAgICBidWdfaWQgPSBhcmdzLmdldCgiYnVnX2lkIikKICAgIGlmIGJ1Z19pZDoKICAgICAgICByZXR1cm4gbWFrZV9yZXF1ZXN0KGYiYnVncy97YnVnX2lkfSIpCiAgICByZXMgPSBtYWtlX3JlcXVlc3QoImJ1Z3MiKQogICAgaWYgaXNpbnN0YW5jZShyZXMsIGxpc3QpOgogICAgICAgIHJldHVybiB7ImNvdW50IjogbGVuKHJlcyksICJidWdzIjogcmVzfQogICAgcmV0dXJuIHJlcwoKZGVmIGNhbGxfdG9vbChuYW1lLCBhcmdzKToKICAgIGlmIG5hbWUgPT0gImxpc3Rfam9icyI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9saXN0X2pvYnMoYXJncykKICAgIGVsaWYgbmFtZSA9PSAiZ2V0X2pvYiI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfam9iKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImdldF9qb2JfZGV0YWlscyI6CiAgICAgICAgcmV0dXJuIGhhbmRsZV9nZXRfam9iX2RldGFpbHMoYXJncykKICAgIGVsaWYgbmFtZSA9PSAibGlzdF9qb2JfZ3JvdXBzIjoKICAgICAgICByZXR1cm4gaGFuZGxlX2xpc3Rfam9iX2dyb3VwcyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJsaXN0X3dvcmtlcnMiOgogICAgICAgIHJldHVybiBoYW5kbGVfbGlzdF93b3JrZXJzKGFyZ3MpCiAgICBlbGlmIG5hbWUgPT0gImdldF9qb2JfY29tbWVudHMiOgogICAgICAgIHJldHVybiBoYW5kbGVfZ2V0X2pvYl9jb21tZW50cyhhcmdzKQogICAgZWxpZiBuYW1lID09ICJsaXN0X2J1Z3MiOgogICAgICAgIHJldHVybiBoYW5kbGVfbGlzdF9idWdzKGFyZ3MpCiAgICBlbHNlOgogICAgICAgIHJhaXNlIFZhbHVlRXJyb3IoZiJVbmtub3duIHRvb2w6IHtuYW1lfSIpCgpkZWYgbWFpbigpOgogICAgaWYgaGFzYXR0cihzeXMuc3RkaW4sICJyZWNvbmZpZ3VyZSIpOgogICAgICAgIHN5cy5zdGRpbi5yZWNvbmZpZ3VyZShsaW5lX2J1ZmZlcmluZz1UcnVlKQogICAgaWYgaGFzYXR0cihzeXMuc3Rkb3V0LCAicmVjb25maWd1cmUiKToKICAgICAgICBzeXMuc3Rkb3V0LnJlY29uZmlndXJlKGxpbmVfYnVmZmVyaW5nPVRydWUpCgogICAgd2hpbGUgVHJ1ZToKICAgICAgICBsaW5lID0gc3lzLnN0ZGluLnJlYWRsaW5lKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgYnJlYWsKICAgICAgICBsaW5lX3N0ciA9IGxpbmUuc3RyaXAoKQogICAgICAgIGlmIG5vdCBsaW5lX3N0cjoKICAgICAgICAgICAgY29udGludWUKCiAgICAgICAgdHJ5OgogICAgICAgICAgICByZXEgPSBqc29uLmxvYWRzKGxpbmVfc3RyKQogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgIHJlcV9pZCA9IHJlcS5nZXQoImlkIikKICAgICAgICBtZXRob2QgPSByZXEuZ2V0KCJtZXRob2QiKQogICAgICAgIHBhcmFtcyA9IHJlcS5nZXQoInBhcmFtcyIsIHt9KQoKICAgICAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInByb3RvY29sVmVyc2lvbiI6ICIyMDI0LTExLTA1IiwKICAgICAgICAgICAgICAgICAgICAiY2FwYWJpbGl0aWVzIjogewogICAgICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiB7fQogICAgICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJuYW1lIjogIm9wZW5xYS1tY3Atc2VydmVyIiwKICAgICAgICAgICAgICAgICAgICAgICAgInZlcnNpb24iOiAiMS4wLjAiCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9CiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKICAgICAgICBlbGlmIG1ldGhvZCA9PSAibm90aWZpY2F0aW9ucy9pbml0aWFsaXplZCI6CiAgICAgICAgICAgIHBhc3MKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2xpc3QiOgogICAgICAgICAgICByZXNwID0gewogICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICJpZCI6IHJlcV9pZCwKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInRvb2xzIjogVE9PTFMKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMocmVzcCkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKCiAgICAgICAgZWxpZiBtZXRob2QgPT0gInRvb2xzL2NhbGwiOgogICAgICAgICAgICB0b29sX25hbWUgPSBwYXJhbXMuZ2V0KCJuYW1lIiwgIiIpCiAgICAgICAgICAgIHRvb2xfYXJncyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQoKICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgcmVzID0gY2FsbF90b29sKHRvb2xfbmFtZSwgdG9vbF9hcmdzKQogICAgICAgICAgICAgICAgaWYgaXNpbnN0YW5jZShyZXMsIGxpc3QpOgogICAgICAgICAgICAgICAgICAgIGVudmVsb3BlID0geyJjb3VudCI6IGxlbihyZXMpLCAiaXRlbXMiOiByZXN9CiAgICAgICAgICAgICAgICBlbGlmIGlzaW5zdGFuY2UocmVzLCBkaWN0KToKICAgICAgICAgICAgICAgICAgICBlbnZlbG9wZSA9IHJlcwogICAgICAgICAgICAgICAgZWxzZToKICAgICAgICAgICAgICAgICAgICBlbnZlbG9wZSA9IHsicmVzdWx0IjogcmVzfQoKICAgICAgICAgICAgICAgIHJlc3AgPSB7CiAgICAgICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKGVudmVsb3BlLCBpbmRlbnQ9MikKICAgICAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICAgICAgXSwKICAgICAgICAgICAgICAgICAgICAgICAgInN0cnVjdHVyZWRDb250ZW50IjogZW52ZWxvcGUsCiAgICAgICAgICAgICAgICAgICAgICAgICJpc0Vycm9yIjogRmFsc2UKICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZToKICAgICAgICAgICAgICAgIHJlc3AgPSB7CiAgICAgICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgInRleHQiOiBmIkVycm9yIGV4ZWN1dGluZyB0b29sIHt0b29sX25hbWV9OiB7c3RyKGUpfSIKICAgICAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICAgICAgXSwKICAgICAgICAgICAgICAgICAgICAgICAgInN0cnVjdHVyZWRDb250ZW50IjogeyJlcnJvciI6IHN0cihlKX0sCiAgICAgICAgICAgICAgICAgICAgICAgICJpc0Vycm9yIjogVHJ1ZQogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KCiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKICAgICAgICBlbGlmIHJlcV9pZCBpcyBub3QgTm9uZToKICAgICAgICAgICAgZXJyX3Jlc3AgPSB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgImVycm9yIjogewogICAgICAgICAgICAgICAgICAgICJjb2RlIjogLTMyNjAxLAogICAgICAgICAgICAgICAgICAgICJtZXNzYWdlIjogZiJNZXRob2QgJ3ttZXRob2R9JyBub3QgZm91bmQiCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0KICAgICAgICAgICAgc3lzLnN0ZG91dC53cml0ZShqc29uLmR1bXBzKGVycl9yZXNwKSArICJcbiIpCiAgICAgICAgICAgIHN5cy5zdGRvdXQuZmx1c2goKQoKaWYgX19uYW1lX18gPT0gIl9fbWFpbl9fIjoKICAgIG1haW4oKQo=',
    'openqa_suse_de_mcp_server.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKTW9kZWwgQ29udGV4dCBQcm90b2NvbCAoTUNQKSBCcmlkZ2UgZm9yIG9wZW5RQSAob3BlbnFhLnN1c2UuZGUpLgpQcm92aWRlcyBzdHJ1Y3R1cmVkIHRvb2xzIHRvIGludGVyYWN0IHdpdGggb3BlblFBIHRlc3Qgam9icywgam9iIGdyb3VwcywgdGVzdCByZXN1bHRzLCB3b3JrZXJzLCBhbmQgY29tbWVudHMuCiIiIgoKaW1wb3J0IHN5cwppbXBvcnQgb3MKaW1wb3J0IGpzb24KaW1wb3J0IGxvZ2dpbmcKaW1wb3J0IHVybGxpYi5yZXF1ZXN0CmltcG9ydCB1cmxsaWIucGFyc2UKaW1wb3J0IHVybGxpYi5lcnJvcgppbXBvcnQgc3NsCmltcG9ydCB0aW1lCmltcG9ydCBobWFjCmltcG9ydCBoYXNobGliCmltcG9ydCByZQpmcm9tIHR5cGluZyBpbXBvcnQgRGljdCwgQW55LCBMaXN0LCBPcHRpb25hbCwgVHVwbGUKCiMgQ29uZmlndXJlIHN0YW5kYXJkIGVycm9yIGxvZ2dpbmcgc28gc3RkaW8gc3RyZWFtIHJlbWFpbnMgY2xlYW4gSlNPTi1SUEMKbG9nZ2luZy5iYXNpY0NvbmZpZygKICAgIHN0cmVhbT1zeXMuc3RkZXJyLAogICAgbGV2ZWw9bG9nZ2luZy5JTkZPLAogICAgZm9ybWF0PSclKGFzY3RpbWUpcyBbJShsZXZlbG5hbWUpc10gJShtZXNzYWdlKXMnCikKbG9nZ2VyID0gbG9nZ2luZy5nZXRMb2dnZXIoIm9wZW5xYV9tY3BfYnJpZGdlIikKCkRFRkFVTFRfU0VSVkVSX1VSTCA9ICJodHRwczovL29wZW5xYS5zdXNlLmRlIgoKZGVmIHJlc29sdmVfc2VydmVyX3VybCgpIC0+IHN0cjoKICAgICIiIkR5bmFtaWNhbGx5IHJlc29sdmUgdGhlIGFjdGl2ZSBvcGVuUUEgc2VydmVyIFVSTC4iIiIKICAgIHVybCA9ICgKICAgICAgICBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX1NFUlZFUiIpCiAgICAgICAgb3Igb3MuZW52aXJvbi5nZXQoIk9QRU5RQV9VUkwiKQogICAgICAgIG9yIG9zLmVudmlyb24uZ2V0KCJPUEVOUUFfQkFTRV9VUkwiKQogICAgICAgIG9yIERFRkFVTFRfU0VSVkVSX1VSTAogICAgKQogICAgdXJsID0gdXJsLnJzdHJpcCgiLyIpCiAgICBpZiB1cmwuZW5kc3dpdGgoIi9hcGkvdjEiKSBvciB1cmwuZW5kc3dpdGgoIi9hcGkvdjEvIik6CiAgICAgICAgdXJsID0gdXJsWzotN10KICAgIHJldHVybiB1cmwucnN0cmlwKCIvIikKCmRlZiByZXNvbHZlX2NyZWRlbnRpYWxzKCkgLT4gRGljdFtzdHIsIE9wdGlvbmFsW3N0cl1dOgogICAgIiIiRHluYW1pY2FsbHkgcmVzb2x2ZSBhY3RpdmUgb3BlblFBIGNyZWRlbnRpYWxzIGZyb20gZW52aXJvbm1lbnQuIiIiCiAgICByZXR1cm4gewogICAgICAgICJhcGlfa2V5Ijogb3MuZW52aXJvbi5nZXQoIk9QRU5RQV9BUElfS0VZIikgb3Igb3MuZW52aXJvbi5nZXQoIk9QRU5RQV9LRVkiKSwKICAgICAgICAiYXBpX3NlY3JldCI6IG9zLmVudmlyb24uZ2V0KCJPUEVOUUFfQVBJX1NFQ1JFVCIpIG9yIG9zLmVudmlyb24uZ2V0KCJPUEVOUUFfU0VDUkVUIiksCiAgICAgICAgImF1dGhfdG9rZW4iOiBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX0FVVEhfVE9LRU4iKSBvciBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX1RPS0VOIiksCiAgICAgICAgInVzZXIiOiBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX1VTRVIiKSBvciBvcy5lbnZpcm9uLmdldCgiT1BFTlFBX1VTRVJOQU1FIiksCiAgICB9CgpkZWYgbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKHJhdzogQW55KSAtPiBzdHI6CiAgICAiIiJTYW5pdGl6ZSBhbmQgbm9ybWFsaXplIGpvYiBJRHMsIGdyb3VwIElEcywgb3IgVVJMcyBkb3duIHRvIGNhbm9uaWNhbCBpbnRlZ2VyIElEcy4iIiIKICAgIGlmIHJhdyBpcyBOb25lOgogICAgICAgIHJldHVybiAiIgogICAgcyA9IHN0cihyYXcpLnN0cmlwKCkKICAgIG1hdGNoID0gcmUuc2VhcmNoKHInKFxkKyknLCBzKQogICAgaWYgbWF0Y2g6CiAgICAgICAgcmV0dXJuIG1hdGNoLmdyb3VwKDEpCiAgICByZXR1cm4gcwoKZGVmIGdldF9zc2xfY29udGV4dCgpIC0+IHNzbC5TU0xDb250ZXh0OgogICAgIiIiQ3JlYXRlIGEgcmVzaWxpZW50IFNTTCBjb250ZXh0IHdpdGggY29ycG9yYXRlIENBIGJ1bmRsZSBvciB2ZXJpZmljYXRpb24gYnlwYXNzLiIiIgogICAgdHJ5OgogICAgICAgIGNhX2J1bmRsZSA9ICgKICAgICAgICAgICAgb3MuZW52aXJvbi5nZXQoIlNTTF9DRVJUX0ZJTEUiKQogICAgICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiUkVRVUVTVFNfQ0FfQlVORExFIikKICAgICAgICAgICAgb3Igb3MuZW52aXJvbi5nZXQoIkNVUkxfQ0FfQlVORExFIikKICAgICAgICApCiAgICAgICAgaWYgY2FfYnVuZGxlIGFuZCBvcy5wYXRoLmV4aXN0cyhjYV9idW5kbGUpOgogICAgICAgICAgICBjdHggPSBzc2wuY3JlYXRlX2RlZmF1bHRfY29udGV4dChjYWZpbGU9Y2FfYnVuZGxlKQogICAgICAgIGVsaWYgb3MucGF0aC5leGlzdHMoIi9ldGMvc3NsL2NhLWJ1bmRsZS5wZW0iKToKICAgICAgICAgICAgY3R4ID0gc3NsLmNyZWF0ZV9kZWZhdWx0X2NvbnRleHQoY2FmaWxlPSIvZXRjL3NzbC9jYS1idW5kbGUucGVtIikKICAgICAgICBlbHNlOgogICAgICAgICAgICBjdHggPSBzc2wuY3JlYXRlX2RlZmF1bHRfY29udGV4dCgpCiAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgIGN0eCA9IHNzbC5jcmVhdGVfZGVmYXVsdF9jb250ZXh0KCkKICAgIGN0eC5jaGVja19ob3N0bmFtZSA9IEZhbHNlCiAgICBjdHgudmVyaWZ5X21vZGUgPSBzc2wuQ0VSVF9OT05FCiAgICByZXR1cm4gY3R4CgpkZWYgc2lnbl9obWFjX3JlcXVlc3QobWV0aG9kOiBzdHIsIHBhdGg6IHN0ciwgYXBpX2tleTogc3RyLCBhcGlfc2VjcmV0OiBzdHIsIHBhcmFtczogT3B0aW9uYWxbRGljdFtzdHIsIEFueV1dID0gTm9uZSkgLT4gRGljdFtzdHIsIHN0cl06CiAgICAiIiJHZW5lcmF0ZSBITUFDLVNIQTEgc2lnbmF0dXJlIGhlYWRlcnMgZm9yIG9wZW5RQSBBUEkuIiIiCiAgICBtaWNyb3RpbWUgPSBzdHIodGltZS50aW1lKCkpCiAgICBxdWVyeV9zdHIgPSAiIgogICAgaWYgcGFyYW1zOgogICAgICAgIHF1ZXJ5X3N0ciA9ICI/IiArIHVybGxpYi5wYXJzZS51cmxlbmNvZGUocGFyYW1zKQogICAgbWVzc2FnZSA9IG1pY3JvdGltZSArIG1ldGhvZC51cHBlcigpICsgcGF0aCArIHF1ZXJ5X3N0cgogICAgZGlnZXN0ID0gaG1hYy5uZXcoYXBpX3NlY3JldC5lbmNvZGUoJ3V0Zi04JyksIG1lc3NhZ2UuZW5jb2RlKCd1dGYtOCcpLCBoYXNobGliLnNoYTEpLmhleGRpZ2VzdCgpCiAgICByZXR1cm4gewogICAgICAgICJYLUFQSS1LZXkiOiBhcGlfa2V5LAogICAgICAgICJYLUFQSS1NaWNyb3RpbWUiOiBtaWNyb3RpbWUsCiAgICAgICAgIlgtQVBJLUhhc2giOiBkaWdlc3QKICAgIH0KCmRlZiBtYWtlX29wZW5xYV9yZXF1ZXN0KAogICAgbWV0aG9kOiBzdHIsCiAgICBwYXRoOiBzdHIsCiAgICBwYXJhbXM6IE9wdGlvbmFsW0RpY3Rbc3RyLCBBbnldXSA9IE5vbmUsCiAgICBkYXRhOiBPcHRpb25hbFtEaWN0W3N0ciwgQW55XV0gPSBOb25lLAogICAgdGltZW91dDogaW50ID0gNDUKKSAtPiBUdXBsZVtpbnQsIEFueV06CiAgICAiIiJFeGVjdXRlIGFuIEhUVFAgcmVxdWVzdCBhZ2FpbnN0IHRoZSBvcGVuUUEgUkVTVCBBUEkuIiIiCiAgICBiYXNlX3VybCA9IHJlc29sdmVfc2VydmVyX3VybCgpCiAgICBpZiBub3QgcGF0aC5zdGFydHN3aXRoKCIvIik6CiAgICAgICAgcGF0aCA9ICIvIiArIHBhdGgKICAgIGlmIG5vdCBwYXRoLnN0YXJ0c3dpdGgoIi9hcGkvdjEiKSBhbmQgbm90IHBhdGguc3RhcnRzd2l0aCgiL21jcCIpIGFuZCBub3QgcGF0aC5zdGFydHN3aXRoKCIvaGVhbHRoIik6CiAgICAgICAgZnVsbF9wYXRoID0gZiIvYXBpL3Yxe3BhdGh9IgogICAgZWxzZToKICAgICAgICBmdWxsX3BhdGggPSBwYXRoCgogICAgdXJsID0gZiJ7YmFzZV91cmx9e2Z1bGxfcGF0aH0iCiAgICBpZiBwYXJhbXM6CiAgICAgICAgZmlsdGVyZWRfcGFyYW1zID0ge2s6IHYgZm9yIGssIHYgaW4gcGFyYW1zLml0ZW1zKCkgaWYgdiBpcyBub3QgTm9uZX0KICAgICAgICBpZiBmaWx0ZXJlZF9wYXJhbXM6CiAgICAgICAgICAgIHVybCArPSAiPyIgKyB1cmxsaWIucGFyc2UudXJsZW5jb2RlKGZpbHRlcmVkX3BhcmFtcykKCiAgICBoZWFkZXJzID0gewogICAgICAgICJBY2NlcHQiOiAiYXBwbGljYXRpb24vanNvbiIsCiAgICAgICAgIlVzZXItQWdlbnQiOiAib3BlblFBLU1DUC1CcmlkZ2UvMS4wIgogICAgfQoKICAgIGNyZWRzID0gcmVzb2x2ZV9jcmVkZW50aWFscygpCiAgICBhcGlfa2V5ID0gY3JlZHMuZ2V0KCJhcGlfa2V5IikKICAgIGFwaV9zZWNyZXQgPSBjcmVkcy5nZXQoImFwaV9zZWNyZXQiKQogICAgYXV0aF90b2tlbiA9IGNyZWRzLmdldCgiYXV0aF90b2tlbiIpCiAgICB1c2VyID0gY3JlZHMuZ2V0KCJ1c2VyIikKCiAgICBpZiBhcGlfa2V5IGFuZCBhcGlfc2VjcmV0OgogICAgICAgIGhtYWNfaGVhZGVycyA9IHNpZ25faG1hY19yZXF1ZXN0KG1ldGhvZCwgZnVsbF9wYXRoLCBhcGlfa2V5LCBhcGlfc2VjcmV0LCBwYXJhbXMpCiAgICAgICAgaGVhZGVycy51cGRhdGUoaG1hY19oZWFkZXJzKQogICAgZWxpZiBhdXRoX3Rva2VuOgogICAgICAgIGhlYWRlcnNbIkF1dGhvcml6YXRpb24iXSA9IGYiQmVhcmVyIHthdXRoX3Rva2VufSIKICAgIGVsaWYgdXNlciBhbmQgYXBpX2tleSBhbmQgYXBpX3NlY3JldDoKICAgICAgICBoZWFkZXJzWyJBdXRob3JpemF0aW9uIl0gPSBmIkJlYXJlciB7dXNlcn06e2FwaV9rZXl9OnthcGlfc2VjcmV0fSIKCiAgICBib2R5X2J5dGVzID0gTm9uZQogICAgaWYgZGF0YSBpcyBub3QgTm9uZToKICAgICAgICBoZWFkZXJzWyJDb250ZW50LVR5cGUiXSA9ICJhcHBsaWNhdGlvbi9qc29uIgogICAgICAgIGJvZHlfYnl0ZXMgPSBqc29uLmR1bXBzKGRhdGEpLmVuY29kZSgidXRmLTgiKQoKICAgIHJlcSA9IHVybGxpYi5yZXF1ZXN0LlJlcXVlc3QoCiAgICAgICAgdXJsPXVybCwKICAgICAgICBkYXRhPWJvZHlfYnl0ZXMsCiAgICAgICAgaGVhZGVycz1oZWFkZXJzLAogICAgICAgIG1ldGhvZD1tZXRob2QudXBwZXIoKQogICAgKQoKICAgIGN0eCA9IGdldF9zc2xfY29udGV4dCgpCiAgICB0cnk6CiAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKHJlcSwgY29udGV4dD1jdHgsIHRpbWVvdXQ9dGltZW91dCkgYXMgcmVzcDoKICAgICAgICAgICAgc3RhdHVzX2NvZGUgPSByZXNwLnN0YXR1cwogICAgICAgICAgICByZXNwX2RhdGEgPSByZXNwLnJlYWQoKS5kZWNvZGUoInV0Zi04IikKICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgcmV0dXJuIHN0YXR1c19jb2RlLCBqc29uLmxvYWRzKHJlc3BfZGF0YSkKICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgICAgIHJldHVybiBzdGF0dXNfY29kZSwgeyJyYXdfcmVzcG9uc2UiOiByZXNwX2RhdGEuc3RyaXAoKX0KICAgIGV4Y2VwdCB1cmxsaWIuZXJyb3IuSFRUUEVycm9yIGFzIGhlOgogICAgICAgIGVycl9ib2R5ID0gaGUucmVhZCgpLmRlY29kZSgidXRmLTgiLCBlcnJvcnM9InJlcGxhY2UiKQogICAgICAgIHRyeToKICAgICAgICAgICAgcGFyc2VkID0ganNvbi5sb2FkcyhlcnJfYm9keSkKICAgICAgICAgICAgcmV0dXJuIGhlLmNvZGUsIHBhcnNlZAogICAgICAgIGV4Y2VwdCBFeGNlcHRpb246CiAgICAgICAgICAgIHJldHVybiBoZS5jb2RlLCB7ImVycm9yIjogZiJIVFRQIHtoZS5jb2RlfToge2hlLnJlYXNvbn0iLCAiYm9keSI6IGVycl9ib2R5fQogICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBleDoKICAgICAgICByZXR1cm4gNTAwLCB7ImVycm9yIjogc3RyKGV4KX0KCiMgTUNQIFRvb2wgRGVmaW5pdGlvbnMKVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X3NlcnZlcl9zdGF0dXMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJDaGVjayBjb25uZWN0aW9uIGhlYWx0aCBhbmQgdmVyaWZ5IHJlc3BvbnNpdmVuZXNzIG9mIHRoZSBvcGVuUUEgaW5zdGFuY2UuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3Rfam9ic19vdmVydmlldyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkZldGNoIHRoZSBsYXRlc3QgdGVzdCBqb2JzIG92ZXJ2aWV3IGZyb20gb3BlblFBLiBSZXR1cm5zIGFjdGl2ZSBhbmQgcmVjZW50IGpvYnMgd2l0aCB0aGVpciBJRCwgbmFtZSwgcmVzdWx0LCBhbmQgc3RhdHVzLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiRmlsdGVyIGJ5IGpvYiByZXN1bHQ6ICdwYXNzZWQnLCAnZmFpbGVkJywgJ3NvZnRmYWlsZWQnLCAnaW5jb21wbGV0ZScsICd1c2VyX2NhbmNlbGxlZCcsICdwYXJhbGxlbF9mYWlsZWQnLiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAibGltaXQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAiaW50ZWdlciIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk1heGltdW0gbnVtYmVyIG9mIG92ZXJ2aWV3IGpvYnMgdG8gcmV0dXJuIChkZWZhdWx0OiAzMCwgbWF4OiAxMDApLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2pvYiIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGRldGFpbGVkIG1ldGFkYXRhIGFuZCBjb25maWd1cmF0aW9uIHNldHRpbmdzIGZvciBhIHNwZWNpZmljIG9wZW5RQSBqb2IgYnkgam9iIElEIG9yIGpvYiBVUkwuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImpvYl9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsic3RyaW5nIiwgImludGVnZXIiXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIG9wZW5RQSBudW1lcmljIEpvYiBJRCAoZS5nLiAyNTAzODA2Mykgb3IgVVJMLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJqb2JfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2pvYl9kZXRhaWxzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmV0cmlldmUgc3RlcC1ieS1zdGVwIHRlc3QgbW9kdWxlIGV4ZWN1dGlvbiBkZXRhaWxzLCBmYWlsdXJlcywgYW5kIGxvZ3MgZm9yIGEgc3BlY2lmaWMgb3BlblFBIGpvYi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiam9iX2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogWyJzdHJpbmciLCAiaW50ZWdlciJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgb3BlblFBIG51bWVyaWMgSm9iIElEIChlLmcuIDI1MDM4MDYzKSBvciBVUkwuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbImpvYl9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfam9iX3N0YXR1cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGxpZ2h0d2VpZ2h0IHN0YXR1cyAoc3RhdGUsIHJlc3VsdCwgYmxvY2tlZF9ieV9pZCkgZm9yIGEgc3BlY2lmaWMgb3BlblFBIGpvYi4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiam9iX2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogWyJzdHJpbmciLCAiaW50ZWdlciJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgb3BlblFBIG51bWVyaWMgSm9iIElELiIKICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAiZm9sbG93IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogImJvb2xlYW4iLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZXQgdG8gdHJ1ZSB0byBmb2xsb3cgam9iIHJlc3RhcnRzIGFuZCByZXBvcnQgdGhlIG1vc3QgcmVjZW50IHJlc3VsdC4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3Rfam9icyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlF1ZXJ5IGFuZCBmaWx0ZXIgb3BlblFBIGpvYnMgYnkgZGlzdHJpYnV0aW9uLCB2ZXJzaW9uLCBmbGF2b3IsIGFyY2hpdGVjdHVyZSwgYnVpbGQsIHRlc3QgbmFtZSwgc3RhdGUsIG9yIHJlc3VsdC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiZGlzdHJpIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJEaXN0cmlidXRpb24gbmFtZSAoZS5nLiAnc2xlJywgJ29wZW5zdXNlJykuIn0sCiAgICAgICAgICAgICAgICAidmVyc2lvbiI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVmVyc2lvbiAoZS5nLiAnMTUtU1A1JywgJzE2LjAnLCAnVHVtYmxld2VlZCcpLiJ9LAogICAgICAgICAgICAgICAgImZsYXZvciI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiRmxhdm9yIChlLmcuICdTZXJ2ZXItRFZELVVwZGF0ZXMnLCAnT25saW5lJykuIn0sCiAgICAgICAgICAgICAgICAiYXJjaCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiQXJjaGl0ZWN0dXJlIChlLmcuICd4ODZfNjQnLCAnYWFyY2g2NCcsICdzMzkweCcpLiJ9LAogICAgICAgICAgICAgICAgImJ1aWxkIjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJCdWlsZCBpZGVudGlmaWVyIChlLmcuICcyMDI2MTAyMS0xJykuIn0sCiAgICAgICAgICAgICAgICAidGVzdCI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiVGVzdCBzdWl0ZSBuYW1lIChlLmcuICdtaW5pbWFsX2luc3RhbGxlZCcsICd5YXN0Ml9ndWknKS4ifSwKICAgICAgICAgICAgICAgICJzdGF0ZSI6IHsidHlwZSI6ICJzdHJpbmciLCAiZGVzY3JpcHRpb24iOiAiSm9iIHN0YXRlOiAnZG9uZScsICdydW5uaW5nJywgJ3NjaGVkdWxlZCcsICd3YWl0aW5nJywgJ2NhbmNlbGxlZCcuIn0sCiAgICAgICAgICAgICAgICAicmVzdWx0IjogeyJ0eXBlIjogInN0cmluZyIsICJkZXNjcmlwdGlvbiI6ICJKb2IgcmVzdWx0OiAncGFzc2VkJywgJ2ZhaWxlZCcsICdzb2Z0ZmFpbGVkJywgJ2luY29tcGxldGUnLiJ9LAogICAgICAgICAgICAgICAgImdyb3VwaWQiOiB7InR5cGUiOiAiaW50ZWdlciIsICJkZXNjcmlwdGlvbiI6ICJKb2IgR3JvdXAgSUQuIn0sCiAgICAgICAgICAgICAgICAibGF0ZXN0IjogeyJ0eXBlIjogImludGVnZXIiLCAiZGVzY3JpcHRpb24iOiAiU2V0IHRvIDEgdG8gb25seSByZXR1cm4gbGF0ZXN0IGpvYnMgcGVyIGNvbmZpZ3VyYXRpb24uIn0sCiAgICAgICAgICAgICAgICAibGltaXQiOiB7InR5cGUiOiAiaW50ZWdlciIsICJkZXNjcmlwdGlvbiI6ICJNYXhpbXVtIG51bWJlciBvZiBqb2JzIHRvIHJldHVybiAoZGVmYXVsdDogMjApLiJ9CiAgICAgICAgICAgIH0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImxpc3Rfam9iX2dyb3VwcyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIkxpc3QgYWxsIGNvbmZpZ3VyZWQgb3BlblFBIGpvYiBncm91cHMgKGUuZy4gU0xFIDE1LCBTTEUgMTYsIFB1YmxpYyBDbG91ZCwgQ29udGFpbmVycykuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF9qb2JfZ3JvdXAiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgZGV0YWlsZWQgcHJvcGVydGllcyBhbmQgdGVzdCB0ZW1wbGF0ZXMgZm9yIGEgc3BlY2lmaWMgb3BlblFBIGpvYiBncm91cCBieSBJRC4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiZ3JvdXBfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiBbInN0cmluZyIsICJpbnRlZ2VyIl0sCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlRoZSBvcGVuUUEgbnVtZXJpYyBKb2IgR3JvdXAgSUQgKGUuZy4gMTEwLCA2MTIpLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJncm91cF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJnZXRfam9iX2dyb3VwX2J1aWxkX3Jlc3VsdHMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJTaG93IHJlY2VudCBidWlsZCBzdGF0dXMgYW5kIHRlc3QgcmVzdWx0cyBmb3IgYSBzcGVjaWZpYyBvcGVuUUEgam9iIGdyb3VwLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJncm91cF9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsic3RyaW5nIiwgImludGVnZXIiXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIG9wZW5RQSBudW1lcmljIEpvYiBHcm91cCBJRC4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgImxpbWl0X2J1aWxkcyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiTGltaXQgdGhlIG51bWJlciBvZiByZXR1cm5lZCBidWlsZHMgKGRlZmF1bHQ6IDEwKS4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInRpbWVfbGltaXRfZGF5cyI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJpbnRlZ2VyIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiT25seSByZXR1cm4gYnVpbGRzIGZyb20gdGhlIGxhc3QgTiBkYXlzLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJncm91cF9pZCJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJsaXN0X3dvcmtlcnMiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJMaXN0IGFsbCByZWdpc3RlcmVkIG9wZW5RQSBiYWNrZW5kIHRlc3QgZXhlY3V0aW9uIHdvcmtlcnMsIHRoZWlyIGhvc3RuYW1lcywgc3RhdHVzIChpZGxlL3J1bm5pbmcvZGVhZCksIGFuZCBjb25uZWN0aXZpdHkuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjoge30KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImdldF93b3JrZXIiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJHZXQgc3RhdHVzIGFuZCBhc3NpZ25lZCB0ZXN0IGV4ZWN1dGlvbiBkZXRhaWxzIGZvciBhIHNwZWNpZmljIG9wZW5RQSB3b3JrZXIuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgIndvcmtlcl9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsic3RyaW5nIiwgImludGVnZXIiXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIG51bWVyaWMgd29ya2VyIElELiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJ3b3JrZXJfaWQiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2pvYl9jb21tZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlJldHJpZXZlIGFsbCB1c2VyIGNvbW1lbnRzLCBpbnZlc3RpZ2F0aW9uIG5vdGVzLCBhbmQgYnVnIHJlZmVyZW5jZXMgYXNzb2NpYXRlZCB3aXRoIGFuIG9wZW5RQSBqb2IuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgImpvYl9pZCI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6IFsic3RyaW5nIiwgImludGVnZXIiXSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiVGhlIG9wZW5RQSBudW1lcmljIEpvYiBJRC4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInNlYXJjaF9qb2JzIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiU2VhcmNoIG9wZW5RQSBqb2JzLCB0ZXN0IG5hbWVzLCBhbmQgYnVpbGRzIHVzaW5nIGEga2V5d29yZCBzZWFyY2ggc3RyaW5nLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJxdWVyeSI6IHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJzdHJpbmciLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJTZWFyY2ggdGVybSBvciBrZXl3b3JkIChlLmcuICdhZ2FtYScsICdrdm0nLCAna2VybmVsJykuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInF1ZXJ5Il0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogInJlc3RhcnRfam9iIiwKICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmVzdGFydCBhbiBvcGVuUUEgam9iIGJ5IGNsb25pbmcgYW5kIHNjaGVkdWxpbmcgYSByZS1ydW4gKHJlcXVpcmVzIG9wZW5RQSBBUEkgY3JlZGVudGlhbHMpLiIsCiAgICAgICAgImlucHV0U2NoZW1hIjogewogICAgICAgICAgICAidHlwZSI6ICJvYmplY3QiLAogICAgICAgICAgICAicHJvcGVydGllcyI6IHsKICAgICAgICAgICAgICAgICJqb2JfaWQiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiBbInN0cmluZyIsICJpbnRlZ2VyIl0sCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlRoZSBvcGVuUUEgbnVtZXJpYyBKb2IgSUQgdG8gcmVzdGFydC4iCiAgICAgICAgICAgICAgICB9LAogICAgICAgICAgICAgICAgInByaW8iOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAiaW50ZWdlciIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIk9wdGlvbmFsIHByaW9yaXR5IGxldmVsIGZvciB0aGUgbmV3IGpvYi4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9LAogICAgewogICAgICAgICJuYW1lIjogImNhbmNlbF9qb2IiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJDYW5jZWwgYSBydW5uaW5nIG9yIHNjaGVkdWxlZCBvcGVuUUEgam9iIChyZXF1aXJlcyBvcGVuUUEgQVBJIGNyZWRlbnRpYWxzKS4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAiam9iX2lkIjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogWyJzdHJpbmciLCAiaW50ZWdlciJdLAogICAgICAgICAgICAgICAgICAgICJkZXNjcmlwdGlvbiI6ICJUaGUgb3BlblFBIG51bWVyaWMgSm9iIElEIHRvIGNhbmNlbC4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsiam9iX2lkIl0KICAgICAgICB9CiAgICB9Cl0KCmRlZiBleGVjdXRlX3Rvb2wobmFtZTogc3RyLCBhcmdzOiBEaWN0W3N0ciwgQW55XSkgLT4gRGljdFtzdHIsIEFueV06CiAgICAiIiJFeGVjdXRlIHRoZSByZXF1ZXN0ZWQgTUNQIHRvb2wgYW5kIHJldHVybiBmb3JtYXR0ZWQgcmVzdWx0cy4iIiIKICAgIGxvZ2dlci5pbmZvKGYiRXhlY3V0aW5nIHRvb2w6IHtuYW1lfSB3aXRoIGFyZ3M6IHthcmdzfSIpCgogICAgaWYgbmFtZSA9PSAiZ2V0X3NlcnZlcl9zdGF0dXMiOgogICAgICAgIHN0YXR1cywgZGF0YSA9IG1ha2Vfb3BlbnFhX3JlcXVlc3QoIkdFVCIsICIvaGVhbHRoIiwgdGltZW91dD0xMCkKICAgICAgICBzZXJ2ZXJfdXJsID0gcmVzb2x2ZV9zZXJ2ZXJfdXJsKCkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoewogICAgICAgICAgICAgICAgICAgICAgICAic2VydmVyIjogc2VydmVyX3VybCwKICAgICAgICAgICAgICAgICAgICAgICAgInN0YXR1c19jb2RlIjogc3RhdHVzLAogICAgICAgICAgICAgICAgICAgICAgICAiaGVhbHRoIjogZGF0YS5nZXQoInJhd19yZXNwb25zZSIsIGRhdGEpLAogICAgICAgICAgICAgICAgICAgICAgICAiY29ubmVjdGVkIjogc3RhdHVzID09IDIwMAogICAgICAgICAgICAgICAgICAgIH0sIGluZGVudD0yKQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBdCiAgICAgICAgfQoKICAgIGVsaWYgbmFtZSA9PSAibGlzdF9qb2JzX292ZXJ2aWV3IjoKICAgICAgICByZXNfZmlsdGVyID0gYXJncy5nZXQoInJlc3VsdCIpCiAgICAgICAgbGltaXQgPSBhcmdzLmdldCgibGltaXQiLCAzMCkKICAgICAgICBwYXJhbXMgPSB7fQogICAgICAgIGlmIHJlc19maWx0ZXI6CiAgICAgICAgICAgIHBhcmFtc1sicmVzdWx0Il0gPSByZXNfZmlsdGVyCiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgIi9qb2JzL292ZXJ2aWV3IiwgcGFyYW1zPXBhcmFtcywgdGltZW91dD0zMCkKICAgICAgICBpZiBpc2luc3RhbmNlKGRhdGEsIGxpc3QpOgogICAgICAgICAgICBkYXRhID0gZGF0YVs6bGltaXRdCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKHsic3RhdHVzIjogc3RhdHVzLCAiam9icyI6IGRhdGF9LCBpbmRlbnQ9MikKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgXQogICAgICAgIH0KCiAgICBlbGlmIG5hbWUgPT0gImdldF9qb2IiOgogICAgICAgIGpvYl9pZCA9IG5vcm1hbGl6ZV9lbnRpdHlfaWRlbnRpZmllcihhcmdzLmdldCgiam9iX2lkIikpCiAgICAgICAgaWYgbm90IGpvYl9pZDoKICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogIkVycm9yOiBBIHZhbGlkIGpvYl9pZCBpcyByZXF1aXJlZC4ifV0sICJpc0Vycm9yIjogVHJ1ZX0KICAgICAgICBzdGF0dXMsIGRhdGEgPSBtYWtlX29wZW5xYV9yZXF1ZXN0KCJHRVQiLCBmIi9qb2JzL3tqb2JfaWR9IiwgdGltZW91dD0yMCkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJnZXRfam9iX2RldGFpbHMiOgogICAgICAgIGpvYl9pZCA9IG5vcm1hbGl6ZV9lbnRpdHlfaWRlbnRpZmllcihhcmdzLmdldCgiam9iX2lkIikpCiAgICAgICAgaWYgbm90IGpvYl9pZDoKICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogIkVycm9yOiBBIHZhbGlkIGpvYl9pZCBpcyByZXF1aXJlZC4ifV0sICJpc0Vycm9yIjogVHJ1ZX0KICAgICAgICBzdGF0dXMsIGRhdGEgPSBtYWtlX29wZW5xYV9yZXF1ZXN0KCJHRVQiLCBmIi9qb2JzL3tqb2JfaWR9L2RldGFpbHMiLCB0aW1lb3V0PTMwKQogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhkYXRhLCBpbmRlbnQ9MikKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgXQogICAgICAgIH0KCiAgICBlbGlmIG5hbWUgPT0gImdldF9qb2Jfc3RhdHVzIjoKICAgICAgICBqb2JfaWQgPSBub3JtYWxpemVfZW50aXR5X2lkZW50aWZpZXIoYXJncy5nZXQoImpvYl9pZCIpKQogICAgICAgIGlmIG5vdCBqb2JfaWQ6CiAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6ICJFcnJvcjogQSB2YWxpZCBqb2JfaWQgaXMgcmVxdWlyZWQuIn1dLCAiaXNFcnJvciI6IFRydWV9CiAgICAgICAgcGFyYW1zID0ge30KICAgICAgICBpZiBhcmdzLmdldCgiZm9sbG93Iik6CiAgICAgICAgICAgIHBhcmFtc1siZm9sbG93Il0gPSAxCiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgZiIvZXhwZXJpbWVudGFsL2pvYnMve2pvYl9pZH0vc3RhdHVzIiwgcGFyYW1zPXBhcmFtcywgdGltZW91dD0xNSkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJsaXN0X2pvYnMiOgogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgZm9yIGtleSBpbiBbImRpc3RyaSIsICJ2ZXJzaW9uIiwgImZsYXZvciIsICJhcmNoIiwgImJ1aWxkIiwgInRlc3QiLCAic3RhdGUiLCAicmVzdWx0IiwgImdyb3VwaWQiLCAibGF0ZXN0Il06CiAgICAgICAgICAgIHZhbCA9IGFyZ3MuZ2V0KGtleSkKICAgICAgICAgICAgaWYgdmFsIGlzIG5vdCBOb25lOgogICAgICAgICAgICAgICAgcGFyYW1zW2tleV0gPSB2YWwKICAgICAgICBpZiBub3QgcGFyYW1zOgogICAgICAgICAgICBwYXJhbXNbImxhdGVzdCJdID0gMQogICAgICAgIGxpbWl0ID0gYXJncy5nZXQoImxpbWl0IiwgMjApCiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgIi9qb2JzIiwgcGFyYW1zPXBhcmFtcywgdGltZW91dD0zMCkKICAgICAgICBpZiBpc2luc3RhbmNlKGRhdGEsIGRpY3QpIGFuZCAiam9icyIgaW4gZGF0YToKICAgICAgICAgICAgZGF0YVsiam9icyJdID0gZGF0YVsiam9icyJdWzpsaW1pdF0KICAgICAgICBlbGlmIGlzaW5zdGFuY2UoZGF0YSwgbGlzdCk6CiAgICAgICAgICAgIGRhdGEgPSBkYXRhWzpsaW1pdF0KICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJsaXN0X2pvYl9ncm91cHMiOgogICAgICAgIHN0YXR1cywgZGF0YSA9IG1ha2Vfb3BlbnFhX3JlcXVlc3QoIkdFVCIsICIvam9iX2dyb3VwcyIsIHRpbWVvdXQ9NDUpCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKGRhdGEsIGluZGVudD0yKQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBdCiAgICAgICAgfQoKICAgIGVsaWYgbmFtZSA9PSAiZ2V0X2pvYl9ncm91cCI6CiAgICAgICAgZ3JvdXBfaWQgPSBub3JtYWxpemVfZW50aXR5X2lkZW50aWZpZXIoYXJncy5nZXQoImdyb3VwX2lkIikpCiAgICAgICAgaWYgbm90IGdyb3VwX2lkOgogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiAiRXJyb3I6IEEgdmFsaWQgZ3JvdXBfaWQgaXMgcmVxdWlyZWQuIn1dLCAiaXNFcnJvciI6IFRydWV9CiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgZiIvam9iX2dyb3Vwcy97Z3JvdXBfaWR9IiwgdGltZW91dD0yMCkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJnZXRfam9iX2dyb3VwX2J1aWxkX3Jlc3VsdHMiOgogICAgICAgIGdyb3VwX2lkID0gbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKGFyZ3MuZ2V0KCJncm91cF9pZCIpKQogICAgICAgIGlmIG5vdCBncm91cF9pZDoKICAgICAgICAgICAgcmV0dXJuIHsiY29udGVudCI6IFt7InR5cGUiOiAidGV4dCIsICJ0ZXh0IjogIkVycm9yOiBBIHZhbGlkIGdyb3VwX2lkIGlzIHJlcXVpcmVkLiJ9XSwgImlzRXJyb3IiOiBUcnVlfQogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgaWYgYXJncy5nZXQoImxpbWl0X2J1aWxkcyIpOgogICAgICAgICAgICBwYXJhbXNbImxpbWl0X2J1aWxkcyJdID0gYXJncy5nZXQoImxpbWl0X2J1aWxkcyIpCiAgICAgICAgaWYgYXJncy5nZXQoInRpbWVfbGltaXRfZGF5cyIpOgogICAgICAgICAgICBwYXJhbXNbInRpbWVfbGltaXRfZGF5cyJdID0gYXJncy5nZXQoInRpbWVfbGltaXRfZGF5cyIpCiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgZiIvam9iX2dyb3Vwcy97Z3JvdXBfaWR9L2J1aWxkX3Jlc3VsdHMiLCBwYXJhbXM9cGFyYW1zLCB0aW1lb3V0PTMwKQogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhkYXRhLCBpbmRlbnQ9MikKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgXQogICAgICAgIH0KCiAgICBlbGlmIG5hbWUgPT0gImxpc3Rfd29ya2VycyI6CiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgIi93b3JrZXJzIiwgdGltZW91dD0zMCkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJnZXRfd29ya2VyIjoKICAgICAgICB3b3JrZXJfaWQgPSBub3JtYWxpemVfZW50aXR5X2lkZW50aWZpZXIoYXJncy5nZXQoIndvcmtlcl9pZCIpKQogICAgICAgIGlmIG5vdCB3b3JrZXJfaWQ6CiAgICAgICAgICAgIHJldHVybiB7ImNvbnRlbnQiOiBbeyJ0eXBlIjogInRleHQiLCAidGV4dCI6ICJFcnJvcjogQSB2YWxpZCB3b3JrZXJfaWQgaXMgcmVxdWlyZWQuIn1dLCAiaXNFcnJvciI6IFRydWV9CiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgZiIvd29ya2Vycy97d29ya2VyX2lkfSIsIHRpbWVvdXQ9MTUpCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKGRhdGEsIGluZGVudD0yKQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBdCiAgICAgICAgfQoKICAgIGVsaWYgbmFtZSA9PSAiZ2V0X2pvYl9jb21tZW50cyI6CiAgICAgICAgam9iX2lkID0gbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKGFyZ3MuZ2V0KCJqb2JfaWQiKSkKICAgICAgICBpZiBub3Qgam9iX2lkOgogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiAiRXJyb3I6IEEgdmFsaWQgam9iX2lkIGlzIHJlcXVpcmVkLiJ9XSwgImlzRXJyb3IiOiBUcnVlfQogICAgICAgIHN0YXR1cywgZGF0YSA9IG1ha2Vfb3BlbnFhX3JlcXVlc3QoIkdFVCIsIGYiL2pvYnMve2pvYl9pZH0vY29tbWVudHMiLCB0aW1lb3V0PTE1KQogICAgICAgIHJldHVybiB7CiAgICAgICAgICAgICJjb250ZW50IjogWwogICAgICAgICAgICAgICAgewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInRleHQiLAogICAgICAgICAgICAgICAgICAgICJ0ZXh0IjoganNvbi5kdW1wcyhkYXRhLCBpbmRlbnQ9MikKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgXQogICAgICAgIH0KCiAgICBlbGlmIG5hbWUgPT0gInNlYXJjaF9qb2JzIjoKICAgICAgICBxdWVyeSA9IGFyZ3MuZ2V0KCJxdWVyeSIsICIiKS5zdHJpcCgpCiAgICAgICAgcGFyYW1zID0geyJxIjogcXVlcnl9CiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiR0VUIiwgIi9leHBlcmltZW50YWwvc2VhcmNoIiwgcGFyYW1zPXBhcmFtcywgdGltZW91dD0yMCkKICAgICAgICByZXR1cm4gewogICAgICAgICAgICAiY29udGVudCI6IFsKICAgICAgICAgICAgICAgIHsKICAgICAgICAgICAgICAgICAgICAidHlwZSI6ICJ0ZXh0IiwKICAgICAgICAgICAgICAgICAgICAidGV4dCI6IGpzb24uZHVtcHMoZGF0YSwgaW5kZW50PTIpCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0KICAgICAgICB9CgogICAgZWxpZiBuYW1lID09ICJyZXN0YXJ0X2pvYiI6CiAgICAgICAgam9iX2lkID0gbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKGFyZ3MuZ2V0KCJqb2JfaWQiKSkKICAgICAgICBpZiBub3Qgam9iX2lkOgogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiAiRXJyb3I6IEEgdmFsaWQgam9iX2lkIGlzIHJlcXVpcmVkLiJ9XSwgImlzRXJyb3IiOiBUcnVlfQogICAgICAgIHBhcmFtcyA9IHt9CiAgICAgICAgaWYgYXJncy5nZXQoInByaW8iKSBpcyBub3QgTm9uZToKICAgICAgICAgICAgcGFyYW1zWyJwcmlvIl0gPSBhcmdzLmdldCgicHJpbyIpCiAgICAgICAgc3RhdHVzLCBkYXRhID0gbWFrZV9vcGVucWFfcmVxdWVzdCgiUE9TVCIsIGYiL2pvYnMve2pvYl9pZH0vcmVzdGFydCIsIHBhcmFtcz1wYXJhbXMsIHRpbWVvdXQ9MTUpCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKGRhdGEsIGluZGVudD0yKQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBdCiAgICAgICAgfQoKICAgIGVsaWYgbmFtZSA9PSAiY2FuY2VsX2pvYiI6CiAgICAgICAgam9iX2lkID0gbm9ybWFsaXplX2VudGl0eV9pZGVudGlmaWVyKGFyZ3MuZ2V0KCJqb2JfaWQiKSkKICAgICAgICBpZiBub3Qgam9iX2lkOgogICAgICAgICAgICByZXR1cm4geyJjb250ZW50IjogW3sidHlwZSI6ICJ0ZXh0IiwgInRleHQiOiAiRXJyb3I6IEEgdmFsaWQgam9iX2lkIGlzIHJlcXVpcmVkLiJ9XSwgImlzRXJyb3IiOiBUcnVlfQogICAgICAgIHN0YXR1cywgZGF0YSA9IG1ha2Vfb3BlbnFhX3JlcXVlc3QoIlBPU1QiLCBmIi9qb2JzL3tqb2JfaWR9L2NhbmNlbCIsIHRpbWVvdXQ9MTUpCiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBqc29uLmR1bXBzKGRhdGEsIGluZGVudD0yKQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBdCiAgICAgICAgfQoKICAgIGVsc2U6CiAgICAgICAgcmV0dXJuIHsKICAgICAgICAgICAgImNvbnRlbnQiOiBbCiAgICAgICAgICAgICAgICB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAidGV4dCIsCiAgICAgICAgICAgICAgICAgICAgInRleHQiOiBmIkVycm9yOiBUb29sICd7bmFtZX0nIG5vdCBmb3VuZC4iCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIF0sCiAgICAgICAgICAgICJpc0Vycm9yIjogVHJ1ZQogICAgICAgIH0KCmRlZiBtYWluKCk6CiAgICAiIiJNYWluIEpTT04tUlBDIHN0ZGlvIHByb3RvY29sIGxvb3AuIiIiCiAgICBsb2dnZXIuaW5mbygiU3RhcnRpbmcgb3BlblFBIE1DUCBzdGRpbyBzZXJ2ZXIuLi4iKQogICAgCiAgICB3aGlsZSBUcnVlOgogICAgICAgIHRyeToKICAgICAgICAgICAgbGluZSA9IHN5cy5zdGRpbi5yZWFkbGluZSgpCiAgICAgICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICAgICAgYnJlYWsKICAgICAgICAgICAgCiAgICAgICAgICAgIGxpbmUgPSBsaW5lLnN0cmlwKCkKICAgICAgICAgICAgaWYgbm90IGxpbmU6CiAgICAgICAgICAgICAgICBjb250aW51ZQogICAgICAgICAgICAgICAgCiAgICAgICAgICAgIHRyeToKICAgICAgICAgICAgICAgIHJlcXVlc3QgPSBqc29uLmxvYWRzKGxpbmUpCiAgICAgICAgICAgIGV4Y2VwdCBqc29uLkpTT05EZWNvZGVFcnJvciBhcyBlcnI6CiAgICAgICAgICAgICAgICBsb2dnZXIuZXJyb3IoZiJGYWlsZWQgdG8gZGVjb2RlIEpTT046IHtlcnJ9IikKICAgICAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgICAgICAgICAKICAgICAgICAgICAgcmVxX2lkID0gcmVxdWVzdC5nZXQoImlkIikKICAgICAgICAgICAgbWV0aG9kID0gcmVxdWVzdC5nZXQoIm1ldGhvZCIpCiAgICAgICAgICAgIHBhcmFtcyA9IHJlcXVlc3QuZ2V0KCJwYXJhbXMiLCB7fSkKICAgICAgICAgICAgCiAgICAgICAgICAgIGxvZ2dlci5pbmZvKGYiUmVjZWl2ZWQgSlNPTi1SUEMgcmVxdWVzdDogbWV0aG9kPXttZXRob2R9LCBpZD17cmVxX2lkfSIpCiAgICAgICAgICAgIAogICAgICAgICAgICBpZiBtZXRob2QgPT0gImluaXRpYWxpemUiOgogICAgICAgICAgICAgICAgcmVzcG9uc2UgPSB7CiAgICAgICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgInByb3RvY29sVmVyc2lvbiI6ICIyMDI0LTExLTA1IiwKICAgICAgICAgICAgICAgICAgICAgICAgImNhcGFiaWxpdGllcyI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgICJ0b29scyI6IHt9CiAgICAgICAgICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAgICAgICAgICJzZXJ2ZXJJbmZvIjogewogICAgICAgICAgICAgICAgICAgICAgICAgICAgIm5hbWUiOiAib3BlbnFhLXN1c2UtZGUiLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgInZlcnNpb24iOiAiMS4wLjAiCiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJub3RpZmljYXRpb25zL2luaXRpYWxpemVkIjoKICAgICAgICAgICAgICAgIGNvbnRpbnVlCiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJ0b29scyI6IFRPT0xTCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBlbGlmIG1ldGhvZCA9PSAidG9vbHMvY2FsbCI6CiAgICAgICAgICAgICAgICB0b29sX25hbWUgPSBwYXJhbXMuZ2V0KCJuYW1lIikKICAgICAgICAgICAgICAgIHRvb2xfYXJncyA9IHBhcmFtcy5nZXQoImFyZ3VtZW50cyIsIHt9KQogICAgICAgICAgICAgICAgdHJ5OgogICAgICAgICAgICAgICAgICAgIHRvb2xfcmVzdWx0ID0gZXhlY3V0ZV90b29sKHRvb2xfbmFtZSwgdG9vbF9hcmdzKQogICAgICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB0b29sX3Jlc3VsdAogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIGV4Y2VwdCBFeGNlcHRpb24gYXMgZXg6CiAgICAgICAgICAgICAgICAgICAgbG9nZ2VyLmVycm9yKGYiRXJyb3IgZXhlY3V0aW5nIHRvb2wge3Rvb2xfbmFtZX06IHtleH0iKQogICAgICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgICAgICJlcnJvciI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgICAgICJjb2RlIjogLTMyNjAzLAogICAgICAgICAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIkludGVybmFsIHRvb2wgZXhlY3V0aW9uIGVycm9yOiB7c3RyKGV4KX0iCiAgICAgICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIGVsaWYgbWV0aG9kID09ICJwaW5nIjoKICAgICAgICAgICAgICAgIHJlc3BvbnNlID0gewogICAgICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgICAgICJyZXN1bHQiOiB7fQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICBlbHNlOgogICAgICAgICAgICAgICAgcmVzcG9uc2UgPSB7CiAgICAgICAgICAgICAgICAgICAgImpzb25ycGMiOiAiMi4wIiwKICAgICAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAgICAgImVycm9yIjogewogICAgICAgICAgICAgICAgICAgICAgICAiY29kZSI6IC0zMjYwMSwKICAgICAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIk1ldGhvZCAne21ldGhvZH0nIG5vdCBmb3VuZC4iCiAgICAgICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgfQogICAgICAgICAgICAgICAgCiAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUoanNvbi5kdW1wcyhyZXNwb25zZSkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKICAgICAgICAgICAgCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgICAgICBsb2dnZXIuZXJyb3IoZiJGYXRhbCBlcnJvciBpbiBvcGVuUUEgYnJpZGdlIG1haW4gbG9vcDoge2V9IikKICAgICAgICAgICAgYnJlYWsKCmlmIF9fbmFtZV9fID09ICJfX21haW5fXyI6CiAgICBtYWluKCkK',
    'google_developer_knowledge_bridge.py': 'IyEvdXNyL2Jpbi9lbnYgcHl0aG9uMwoiIiIKTGlnaHR3ZWlnaHQgc3RkaW8tdG8tSFRUUCBNQ1AgQ2xpZW50IEJyaWRnZSBmb3IgR29vZ2xlIERldmVsb3BlciBLbm93bGVkZ2UgQVBJLgpUYXJnZXQ6IGRldmVsb3BlcnMuZ29vZ2xlLmNvbS9rbm93bGVkZ2UvYXBpIChodHRwczovL2RldmVsb3Blcmtub3dsZWRnZS5nb29nbGVhcGlzLmNvbS9tY3ApCiIiIgppbXBvcnQgb3MKaW1wb3J0IHN5cwppbXBvcnQganNvbgppbXBvcnQgdXJsbGliLnJlcXVlc3QKaW1wb3J0IHVybGxpYi5lcnJvcgoKREVGQVVMVF9FTkRQT0lOVCA9ICJodHRwczovL2RldmVsb3Blcmtub3dsZWRnZS5nb29nbGVhcGlzLmNvbS9tY3AiCgpDQU5PTklDQUxfVE9PTFMgPSBbCiAgICB7CiAgICAgICAgIm5hbWUiOiAic2VhcmNoX2RvY3VtZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlVzZSB0aGlzIHRvb2wgdG8gZmluZCBkb2N1bWVudGF0aW9uIGFib3V0IEdvb2dsZSBkZXZlbG9wZXIgcHJvZHVjdHMuIFRoZSBkb2N1bWVudHMgY29udGFpbiBvZmZpY2lhbCBBUElzLCBjb2RlIHNuaXBwZXRzLCByZWxlYXNlIG5vdGVzLCBiZXN0IHByYWN0aWNlcywgZ3VpZGVzLCBkZWJ1Z2dpbmcgaW5mbywgYW5kIG1vcmUuIEl0IGNvdmVycyBBbmRyb2lkLCBDaHJvbWUsIERhcnQsIEZpcmViYXNlLCBGbHV0dGVyLCBHbywgR29vZ2xlIEFJLCBHb29nbGUgQ2xvdWQsIFRlbnNvckZsb3csIGFuZCBXZWIgZGV2ZWxvcG1lbnQuIiwKICAgICAgICAiaW5wdXRTY2hlbWEiOiB7CiAgICAgICAgICAgICJ0eXBlIjogIm9iamVjdCIsCiAgICAgICAgICAgICJwcm9wZXJ0aWVzIjogewogICAgICAgICAgICAgICAgInF1ZXJ5IjogewogICAgICAgICAgICAgICAgICAgICJ0eXBlIjogInN0cmluZyIsCiAgICAgICAgICAgICAgICAgICAgImRlc2NyaXB0aW9uIjogIlJlcXVpcmVkLiBUaGUgcmF3IHF1ZXJ5IHN0cmluZywgc3VjaCBhcyAnSG93IHRvIGNyZWF0ZSBhIENsb3VkIFN0b3JhZ2UgYnVja2V0PyciCiAgICAgICAgICAgICAgICB9CiAgICAgICAgICAgIH0sCiAgICAgICAgICAgICJyZXF1aXJlZCI6IFsicXVlcnkiXQogICAgICAgIH0KICAgIH0sCiAgICB7CiAgICAgICAgIm5hbWUiOiAiZ2V0X2RvY3VtZW50cyIsCiAgICAgICAgImRlc2NyaXB0aW9uIjogIlVzZSB0aGlzIHRvb2wgdG8gcmV0cmlldmUgdGhlIGZ1bGwgY29udGVudCBvZiBhIHNpbmdsZSBkb2N1bWVudCBvciB1cCB0byAyMCBkb2N1bWVudHMgaW4gYSBzaW5nbGUgY2FsbC4gRG9jdW1lbnQgbmFtZXMgYXJlIG9idGFpbmVkIGZyb20gc2VhcmNoX2RvY3VtZW50cy4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAibmFtZXMiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAiYXJyYXkiLAogICAgICAgICAgICAgICAgICAgICJpdGVtcyI6IHsidHlwZSI6ICJzdHJpbmcifSwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmVxdWlyZWQuIFRoZSBuYW1lcyBvZiB0aGUgZG9jdW1lbnRzIHRvIHJldHJpZXZlLiIKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfSwKICAgICAgICAgICAgInJlcXVpcmVkIjogWyJuYW1lcyJdCiAgICAgICAgfQogICAgfSwKICAgIHsKICAgICAgICAibmFtZSI6ICJhbnN3ZXJfcXVlcnkiLAogICAgICAgICJkZXNjcmlwdGlvbiI6ICJVc2UgYW5zd2VyX3F1ZXJ5IHRvIGdldCBhIGdyb3VuZGVkIGFuc3dlciB0byBhIHF1ZXJ5IGFib3V0IEdvb2dsZSBkZXZlbG9wZXIgcHJvZHVjdHMgc3ludGhlc2l6ZWQgZnJvbSB0aGUga25vd2xlZGdlIGNvcnB1cy4iLAogICAgICAgICJpbnB1dFNjaGVtYSI6IHsKICAgICAgICAgICAgInR5cGUiOiAib2JqZWN0IiwKICAgICAgICAgICAgInByb3BlcnRpZXMiOiB7CiAgICAgICAgICAgICAgICAicXVlcnkiOiB7CiAgICAgICAgICAgICAgICAgICAgInR5cGUiOiAic3RyaW5nIiwKICAgICAgICAgICAgICAgICAgICAiZGVzY3JpcHRpb24iOiAiUmVxdWlyZWQuIFRoZSBxdWVyeSB0byBhbnN3ZXIuIgogICAgICAgICAgICAgICAgfQogICAgICAgICAgICB9LAogICAgICAgICAgICAicmVxdWlyZWQiOiBbInF1ZXJ5Il0KICAgICAgICB9CiAgICB9Cl0KCmRlZiBnZXRfZW5kcG9pbnRfdXJsKCk6CiAgICBpZiBsZW4oc3lzLmFyZ3YpID4gMSBhbmQgc3lzLmFyZ3ZbMV0uc3RhcnRzd2l0aCgiaHR0cCIpOgogICAgICAgIHJldHVybiBzeXMuYXJndlsxXQogICAgcmV0dXJuIG9zLmVudmlyb24uZ2V0KCJERVZFTE9QRVJfS05PV0xFREdFX0FQSV9VUkwiLCBERUZBVUxUX0VORFBPSU5UKQoKZGVmIGdldF9hcGlfa2V5KCk6CiAgICBrZXkgPSAoCiAgICAgICAgb3MuZW52aXJvbi5nZXQoIkRFVkVMT1BFUl9LTk9XTEVER0VfQVBJX0tFWSIpCiAgICAgICAgb3Igb3MuZW52aXJvbi5nZXQoIkdFTUlOSV9BUElfS0VZIikKICAgICAgICBvciBvcy5lbnZpcm9uLmdldCgiR09PR0xFX0FQSV9LRVkiKQogICAgICAgIG9yICIiCiAgICApCiAgICBpZiBrZXk6CiAgICAgICAgcmV0dXJuIGtleQoKICAgICMgQXV0by1kaXNjb3ZlciBmcm9tIC5lbnYgaW4gd29ya3NwYWNlIG9yIHBhcmVudCBkaXJlY3RvcmllcwogICAgY2FuZGlkYXRlcyA9IFsKICAgICAgICBvcy5wYXRoLmpvaW4ob3MuZW52aXJvbi5nZXQoIldPUktTUEFDRV9ST09UIiwgIi4iKSwgIi5lbnYiKSwKICAgICAgICBvcy5wYXRoLmpvaW4ob3MuZ2V0Y3dkKCksICIuZW52IiksCiAgICAgICAgb3MucGF0aC5qb2luKG9zLnBhdGguZGlybmFtZShvcy5wYXRoLmFic3BhdGgoX19maWxlX18pKSwgIi5lbnYiKSwKICAgICAgICBvcy5wYXRoLmpvaW4ob3MucGF0aC5kaXJuYW1lKG9zLnBhdGguYWJzcGF0aChfX2ZpbGVfXykpLCAiLi4iLCAiLmVudiIpLAogICAgICAgIG9zLnBhdGguZXhwYW5kdXNlcigifi8uZ2VtaW5pLy5lbnYiKSwKICAgICAgICBvcy5wYXRoLmV4cGFuZHVzZXIoIn4vLmVudiIpCiAgICBdCiAgICBmb3IgYyBpbiBjYW5kaWRhdGVzOgogICAgICAgIGlmIG9zLnBhdGguZXhpc3RzKGMpOgogICAgICAgICAgICB0cnk6CiAgICAgICAgICAgICAgICB3aXRoIG9wZW4oYywgInIiLCBlbmNvZGluZz0idXRmLTgiKSBhcyBmOgogICAgICAgICAgICAgICAgICAgIGZvciBsaW5lIGluIGY6CiAgICAgICAgICAgICAgICAgICAgICAgIGxpbmUgPSBsaW5lLnN0cmlwKCkKICAgICAgICAgICAgICAgICAgICAgICAgaWYgbGluZS5zdGFydHN3aXRoKCJHRU1JTklfQVBJX0tFWT0iKSBvciBsaW5lLnN0YXJ0c3dpdGgoIkRFVkVMT1BFUl9LTk9XTEVER0VfQVBJX0tFWT0iKSBvciBsaW5lLnN0YXJ0c3dpdGgoIkdPT0dMRV9BUElfS0VZPSIpOgogICAgICAgICAgICAgICAgICAgICAgICAgICAgdmFsID0gbGluZS5zcGxpdCgiPSIsIDEpWzFdLnN0cmlwKCJcIiciKQogICAgICAgICAgICAgICAgICAgICAgICAgICAgaWYgdmFsOgogICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgIHJldHVybiB2YWwKICAgICAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbjoKICAgICAgICAgICAgICAgIHBhc3MKICAgIHJldHVybiAiIgoKZGVmIG1haW4oKToKICAgIGVuZHBvaW50X3VybCA9IGdldF9lbmRwb2ludF91cmwoKQogICAgCiAgICB3aGlsZSBUcnVlOgogICAgICAgIGxpbmUgPSBzeXMuc3RkaW4ucmVhZGxpbmUoKQogICAgICAgIGlmIG5vdCBsaW5lOgogICAgICAgICAgICBicmVhawogICAgICAgIGxpbmUgPSBsaW5lLnN0cmlwKCkKICAgICAgICBpZiBub3QgbGluZToKICAgICAgICAgICAgY29udGludWUKICAgICAgICAgICAgCiAgICAgICAgdHJ5OgogICAgICAgICAgICByZXFfZGF0YSA9IGpzb24ubG9hZHMobGluZSkKICAgICAgICBleGNlcHQgRXhjZXB0aW9uOgogICAgICAgICAgICBjb250aW51ZQoKICAgICAgICBtZXRob2QgPSByZXFfZGF0YS5nZXQoIm1ldGhvZCIsICIiKQogICAgICAgIHJlcV9pZCA9IHJlcV9kYXRhLmdldCgiaWQiKQogICAgICAgIGlzX25vdGlmaWNhdGlvbiA9IHJlcV9pZCBpcyBOb25lCgogICAgICAgICMgMS4gSW1tZWRpYXRlIGxvY2FsIHJlc3BvbnNlIGZvciBpbml0aWFsaXplCiAgICAgICAgaWYgbWV0aG9kID09ICJpbml0aWFsaXplIjoKICAgICAgICAgICAgaW5pdF9yZXNwb25zZSA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAicmVzdWx0IjogewogICAgICAgICAgICAgICAgICAgICJwcm90b2NvbFZlcnNpb24iOiAiMjAyNC0xMS0wNSIsCiAgICAgICAgICAgICAgICAgICAgImNhcGFiaWxpdGllcyI6IHsKICAgICAgICAgICAgICAgICAgICAgICAgInRvb2xzIjogeyJsaXN0Q2hhbmdlZCI6IEZhbHNlfQogICAgICAgICAgICAgICAgICAgIH0sCiAgICAgICAgICAgICAgICAgICAgInNlcnZlckluZm8iOiB7CiAgICAgICAgICAgICAgICAgICAgICAgICJuYW1lIjogImdvb2dsZS1kZXZlbG9wZXIta25vd2xlZGdlLW1jcCIsCiAgICAgICAgICAgICAgICAgICAgICAgICJ2ZXJzaW9uIjogIjEuMC4wIgogICAgICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMoaW5pdF9yZXNwb25zZSkgKyAiXG4iKQogICAgICAgICAgICBzeXMuc3Rkb3V0LmZsdXNoKCkKICAgICAgICAgICAgY29udGludWUKCiAgICAgICAgIyAyLiBJbW1lZGlhdGUgY2Fub25pY2FsIHRvb2wgc2NoZW1hIHJlc3BvbnNlIGZvciB0b29scy9saXN0ICgwbXMgbGF0ZW5jeSwgemVybyB0aW1lb3V0IHJpc2spCiAgICAgICAgaWYgbWV0aG9kID09ICJ0b29scy9saXN0IjoKICAgICAgICAgICAgdG9vbHNfcmVzcG9uc2UgPSB7CiAgICAgICAgICAgICAgICAianNvbnJwYyI6ICIyLjAiLAogICAgICAgICAgICAgICAgImlkIjogcmVxX2lkLAogICAgICAgICAgICAgICAgInJlc3VsdCI6IHsKICAgICAgICAgICAgICAgICAgICAidG9vbHMiOiBDQU5PTklDQUxfVE9PTFMKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHModG9vbHNfcmVzcG9uc2UpICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCiAgICAgICAgICAgIGNvbnRpbnVlCgogICAgICAgICMgMy4gSGFuZGxlIG5vdGlmaWNhdGlvbnMgKG5vIHJlc3BvbnNlIGV4cGVjdGVkKQogICAgICAgIGlmIGlzX25vdGlmaWNhdGlvbjoKICAgICAgICAgICAgY29udGludWUKCiAgICAgICAgIyA0LiBSb3V0ZSBsaXZlIGNhbGxzICh0b29scy9jYWxsKSB0byBHb29nbGUgRGV2ZWxvcGVyIEtub3dsZWRnZSBBUEkKICAgICAgICBhcGlfa2V5ID0gZ2V0X2FwaV9rZXkoKQogICAgICAgIGhlYWRlcnMgPSB7CiAgICAgICAgICAgICJDb250ZW50LVR5cGUiOiAiYXBwbGljYXRpb24vanNvbiIsCiAgICAgICAgICAgICJBY2NlcHQiOiAiYXBwbGljYXRpb24vanNvbiIsCiAgICAgICAgICAgICJVc2VyLUFnZW50IjogIkRldmVsb3Blcktub3dsZWRnZS1NQ1AtQnJpZGdlLzEuMCIKICAgICAgICB9CiAgICAgICAgaWYgYXBpX2tleToKICAgICAgICAgICAgaGVhZGVyc1siWC1Hb29nLUFwaS1LZXkiXSA9IGFwaV9rZXkKCiAgICAgICAgdHJ5OgogICAgICAgICAgICByZXFfYnl0ZXMgPSBqc29uLmR1bXBzKHJlcV9kYXRhKS5lbmNvZGUoInV0Zi04IikKICAgICAgICAgICAgaHR0cF9yZXEgPSB1cmxsaWIucmVxdWVzdC5SZXF1ZXN0KAogICAgICAgICAgICAgICAgZW5kcG9pbnRfdXJsLAogICAgICAgICAgICAgICAgZGF0YT1yZXFfYnl0ZXMsCiAgICAgICAgICAgICAgICBoZWFkZXJzPWhlYWRlcnMsCiAgICAgICAgICAgICAgICBtZXRob2Q9IlBPU1QiCiAgICAgICAgICAgICkKICAgICAgICAgICAgd2l0aCB1cmxsaWIucmVxdWVzdC51cmxvcGVuKGh0dHBfcmVxLCB0aW1lb3V0PTMwKSBhcyByZXNwOgogICAgICAgICAgICAgICAgcmVzcF9ieXRlcyA9IHJlc3AucmVhZCgpCiAgICAgICAgICAgICAgICBpZiByZXNwX2J5dGVzOgogICAgICAgICAgICAgICAgICAgIHJlc3BfanNvbiA9IHJlc3BfYnl0ZXMuZGVjb2RlKCJ1dGYtOCIpLnN0cmlwKCkKICAgICAgICAgICAgICAgICAgICBpZiByZXNwX2pzb246CiAgICAgICAgICAgICAgICAgICAgICAgIHN5cy5zdGRvdXQud3JpdGUocmVzcF9qc29uICsgIlxuIikKICAgICAgICAgICAgICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCiAgICAgICAgZXhjZXB0IHVybGxpYi5lcnJvci5IVFRQRXJyb3IgYXMgZToKICAgICAgICAgICAgZXJyX2JvZHkgPSBlLnJlYWQoKS5kZWNvZGUoInV0Zi04IiwgZXJyb3JzPSJyZXBsYWNlIikgaWYgZS5mcCBlbHNlIHN0cihlKQogICAgICAgICAgICBlcnJfcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAiZXJyb3IiOiB7CiAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDMsCiAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBmIkhUVFAgRXJyb3Ige2UuY29kZX06IHtlLnJlYXNvbn0iLAogICAgICAgICAgICAgICAgICAgICJkYXRhIjogZXJyX2JvZHkKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMoZXJyX3Jlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCiAgICAgICAgZXhjZXB0IEV4Y2VwdGlvbiBhcyBlOgogICAgICAgICAgICBlcnJfcmVzcCA9IHsKICAgICAgICAgICAgICAgICJqc29ucnBjIjogIjIuMCIsCiAgICAgICAgICAgICAgICAiaWQiOiByZXFfaWQsCiAgICAgICAgICAgICAgICAiZXJyb3IiOiB7CiAgICAgICAgICAgICAgICAgICAgImNvZGUiOiAtMzI2MDMsCiAgICAgICAgICAgICAgICAgICAgIm1lc3NhZ2UiOiBzdHIoZSkKICAgICAgICAgICAgICAgIH0KICAgICAgICAgICAgfQogICAgICAgICAgICBzeXMuc3Rkb3V0LndyaXRlKGpzb24uZHVtcHMoZXJyX3Jlc3ApICsgIlxuIikKICAgICAgICAgICAgc3lzLnN0ZG91dC5mbHVzaCgpCgppZiBfX25hbWVfXyA9PSAiX19tYWluX18iOgogICAgbWFpbigpCg==',
}


bridge_io_lock = threading.Lock()
GOOGLE_CLOUD_PROJECT_PROFILE = "/etc/profile.d/google_cloud_project.sh"

def ensure_bridges_directory_intact(log=None, bridge_dir: str = None) -> None:
    """
    Self-Healing Bridge Synchronizer.
    Guarantees that the 'bridges/' directory in WORKSPACE_ROOT exists and contains
    all foundational bridge scripts. If missing or damaged, automatically recovers
    them from sibling folders or repository root.
    """
    if bridge_dir is None and isinstance(log, str) and (os.path.isdir(log) or os.path.sep in log):
        bridge_dir = log
        log = None
    dest_log = logging.getLogger(log) if isinstance(log, str) else log
    dest_log = dest_log or logging.getLogger("google_ai_initialization")
    bridge_dir = bridge_dir or os.path.join(WORKSPACE_ROOT, "bridges")
    os.makedirs(bridge_dir, exist_ok=True)

    with bridge_io_lock:
        EXCLUDED_SCRIPTS = {
            "phase4_mcp_auto_discovery.py", "agent_orchestrator.py", "initialize_google_ai.py",
            "run_tests.py", "utils.py", "phase1_install.py", "phase2_authenticate.py", "phase3_provision.py"
        }

        # Ensure any accidentally copied orchestrator scripts are expunged from bridges/
        for excl in EXCLUDED_SCRIPTS:
            polluted_path = os.path.join(bridge_dir, excl)
            if os.path.exists(polluted_path):
                try:
                    os.remove(polluted_path)
                except Exception:
                    pass

        # Check for and purge corrupted / hallucinated scripts in bridges/ (e.g. textDocumentSync LSP code)
        for b_name in os.listdir(bridge_dir):
            if b_name.endswith(".py"):
                b_path = os.path.join(bridge_dir, b_name)
                try:
                    with open(b_path, "r", encoding="utf-8", errors="ignore") as f:
                        b_text = f.read()
                    if "textDocumentSync" in b_text or "completionProvider" in b_text or "textdocument" in b_text.lower():
                        dest_log.warning(f"🧹 [BRIDGE PURGE] Detected corrupted/hallucinated LSP script '{b_name}' in {bridge_dir}. Removing for clean restoration...")
                        os.remove(b_path)
                except Exception:
                    pass

        this_dir = os.path.dirname(os.path.abspath(__file__))
        candidate_source_dirs = [
            WORKSPACE_ROOT,
            os.path.join(WORKSPACE_ROOT, "canonical_bridges"),
            this_dir,
            os.path.join(this_dir, "canonical_bridges"),
            os.path.join(this_dir, "bridges"),
            os.path.join(WORKSPACE_ROOT, ".."),
            os.path.join(WORKSPACE_ROOT, "..", "bridges"),
            os.path.join(WORKSPACE_ROOT, "..", "google-ai-initialization-repo", "bridges"),
            os.path.join(WORKSPACE_ROOT, "..", "google-ai-initialization", "bridges"),
            os.path.join(WORKSPACE_ROOT, "..", "google_ai_initialization", "bridges"),
        ]

        for c_dir in candidate_source_dirs:
            if not os.path.isdir(c_dir) or os.path.abspath(c_dir) == os.path.abspath(bridge_dir):
                continue
            try:
                for fname in os.listdir(c_dir):
                    if fname in EXCLUDED_SCRIPTS or not fname.endswith(".py"):
                        continue
                    # Specific bridge naming suffixes or known bridge keywords
                    is_bridge = (
                        fname.endswith(("_mcp_server.py", "_mcp_bridge.py", "_bridge.py", "_mcp.py")) or
                        any(sig in fname.lower() for sig in ("bugzilla", "gitlab", "jira", "redmine", "smelt", "obs", "openqa", "developerknowledge"))
                    )
                    if not is_bridge:
                        continue
                        
                    src_file = os.path.join(c_dir, fname)
                    dst_file = os.path.join(bridge_dir, fname)
                    if os.path.isfile(src_file) and not os.path.exists(dst_file):
                        try:
                            shutil.copy2(src_file, dst_file)
                            dest_log.info(f"📦 [BRIDGE HEALING] Automatically restored missing bridge '{fname}' into {bridge_dir}")
                        except Exception:
                            pass
            except Exception:
                pass

        # Indestructible Embedded Restoration directly from internal CANONICAL_BRIDGES_B64
        import base64
        for b_name, b_b64 in CANONICAL_BRIDGES_B64.items():
            target_b_path = os.path.join(bridge_dir, b_name)
            target_root_path = os.path.join(WORKSPACE_ROOT, b_name)
            needs_restore_bridge = not os.path.exists(target_b_path) or os.path.getsize(target_b_path) == 0
            needs_restore_root = not os.path.exists(target_root_path) or os.path.getsize(target_root_path) == 0
            if b_name == "obs_mcp_server.py":
                if not needs_restore_bridge:
                    try:
                        with open(target_b_path, "r", encoding="utf-8") as existing_f:
                            needs_restore_bridge = "parent_dir" not in existing_f.read()
                    except (OSError, UnicodeError):
                        needs_restore_bridge = True
                if not needs_restore_root:
                    try:
                        with open(target_root_path, "r", encoding="utf-8") as existing_f:
                            needs_restore_root = "parent_dir" not in existing_f.read()
                    except (OSError, UnicodeError):
                        needs_restore_root = True
            try:
                b_code = base64.b64decode(b_b64).decode("utf-8", errors="ignore")
                if needs_restore_bridge:
                    with open(target_b_path, "w", encoding="utf-8") as bf:
                        bf.write(b_code)
                    os.chmod(target_b_path, 0o755)
                    dest_log.info(f"📦 [EMBEDDED RESTORATION] Restored canonical bridge '{b_name}' into {bridge_dir}")
                if needs_restore_root:
                    with open(target_root_path, "w", encoding="utf-8") as rf:
                        rf.write(b_code)
                    os.chmod(target_root_path, 0o755)
                    dest_log.info(f"📦 [EMBEDDED RESTORATION] Symmetrically synchronized canonical bridge '{b_name}' into {WORKSPACE_ROOT}")
            except Exception as b_err:
                dest_log.debug(f"Failed to write canonical bridge {b_name}: {b_err}")

def clean_target_domain(target: str) -> str:
    """Extracts a clean lowercase domain from a URL, target string, or hyphenated server slug."""
    t = str(target or "").strip().lower()
    if t.startswith("http://") or t.startswith("https://"):
        from urllib.parse import urlparse
        domain = urlparse(t).netloc
    else:
        domain = t.split("/")[0]
    domain = domain.strip()

    # Restore dotted FQDN if target was passed as a hyphenated server slug (e.g. bugzilla-opensuse-org)
    if "." not in domain and "-" in domain:
        parts = domain.split("-")
        known_tlds = ("org", "com", "de", "net", "io", "edu", "gov", "uk", "cz", "fr", "ai")
        if len(parts) >= 2 and parts[-1] in known_tlds:
            return ".".join(parts)

    return domain

def detect_system_ca_bundle() -> str:
    """
    Discovers the active host operating system Certificate Authority (CA) bundle.
    Supports openSUSE, SLES, Debian, Ubuntu, RHEL, Fedora, Alpine, and macOS.
    Returns the path to the valid CA bundle, or None if not found.
    """
    ca_candidates = [
        "/etc/ssl/ca-bundle.pem",                 # openSUSE / SLES primary
        "/var/lib/ca-certificates/ca-bundle.pem", # openSUSE / SLES alternate
        "/etc/ssl/certs/ca-certificates.crt",     # Debian / Ubuntu / Alpine
        "/etc/pki/tls/certs/ca-bundle.crt",       # Fedora / RHEL / CentOS
        "/etc/ssl/cert.pem",                      # macOS / OpenBSD
    ]
    for path in ca_candidates:
        if os.path.exists(path) and os.path.getsize(path) > 0:
            if not os.environ.get("NODE_EXTRA_CA_CERTS"):
                os.environ["NODE_EXTRA_CA_CERTS"] = path
            return path
    return None

def persist_system_ca_environment(log=None) -> dict:
    """
    Detects the host operating system Certificate Authority (CA) bundle and persistently
    ensures NODE_EXTRA_CA_CERTS, SSL_CERT_FILE, and REQUESTS_CA_BUNDLE are active across:
      1. Live process environment (os.environ)
      2. Workspace .env and ~/.gemini/.env
      3. User shell profile files (~/.bashrc, ~/.profile)
      4. System profile.d directory (/etc/profile.d/node_extra_ca_certs.sh, if writable)
      
    Intelligently inspects files:
      - If commented out (e.g. '# export NODE_EXTRA_CA_CERTS=...'), uncomments and reactivates it.
      - If missing, appends the export block cleanly.
      - If already active, verifies its presence and accuracy.
      
    Returns a dictionary detailing:
      - 'ca_bundle': The file path of the detected CA bundle
      - 'confirmed_files': List of dicts with 'file' and 'status' (e.g. 'Active', 'Reactivated', 'Added & Exported')
      - 'exported_files': List of all verified file paths
      - 'environment_vars': Dict of variables exported
    """
    if log is None:
        log = logging.getLogger("google_ai_initialization")
    ca_bundle = detect_system_ca_bundle()
    if not ca_bundle:
        return {"ca_bundle": None, "confirmed_files": [], "exported_files": [], "environment_vars": {}}

    env_vars = {
        "NODE_EXTRA_CA_CERTS": ca_bundle,
        "SSL_CERT_FILE": ca_bundle,
        "REQUESTS_CA_BUNDLE": ca_bundle
    }
    
    # 1. Update live process environment
    for k, v in env_vars.items():
        os.environ[k] = v

    confirmed_files = []
    
    export_block = (
        f"\n# === Gemini CLI & Enterprise CA Trust (Auto-configured) ===\n"
        f"export NODE_EXTRA_CA_CERTS=\"{ca_bundle}\"\n"
        f"export SSL_CERT_FILE=\"{ca_bundle}\"\n"
        f"export REQUESTS_CA_BUNDLE=\"{ca_bundle}\"\n"
    )

    import re

    # Helper for shell profile files (~/.bashrc, ~/.profile, /etc/profile.d/...)
    def sync_shell_profile(file_path: str):
        if not file_path:
            return
        parent_dir = os.path.dirname(file_path)
        if not os.path.exists(parent_dir):
            return
        try:
            content = ""
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()

            active_match = re.search(r'^\s*export\s+NODE_EXTRA_CA_CERTS\s*=', content, re.MULTILINE)
            commented_match = re.search(r'^\s*#\s*export\s+NODE_EXTRA_CA_CERTS\s*=', content, re.MULTILINE)

            if commented_match and not active_match:
                # Uncomment and ensure correct CA path
                new_content = re.sub(
                    r'^\s*#\s*export\s+NODE_EXTRA_CA_CERTS\s*=.*$',
                    f'export NODE_EXTRA_CA_CERTS="{ca_bundle}"',
                    content,
                    flags=re.MULTILINE
                )
                new_content = re.sub(
                    r'^\s*#\s*export\s+SSL_CERT_FILE\s*=.*$',
                    f'export SSL_CERT_FILE="{ca_bundle}"',
                    new_content,
                    flags=re.MULTILINE
                )
                new_content = re.sub(
                    r'^\s*#\s*export\s+REQUESTS_CA_BUNDLE\s*=.*$',
                    f'export REQUESTS_CA_BUNDLE="{ca_bundle}"',
                    new_content,
                    flags=re.MULTILINE
                )
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(new_content)
                confirmed_files.append({"file": file_path, "status": "Reactivated / Uncommented"})
            elif active_match:
                # Already active: verify or update path across all three variables
                val_node = re.search(r'^\s*export\s+NODE_EXTRA_CA_CERTS\s*=\s*["\']?([^"\'\n]+)["\']?', content, re.MULTILINE)
                val_ssl = re.search(r'^\s*export\s+SSL_CERT_FILE\s*=\s*["\']?([^"\'\n]+)["\']?', content, re.MULTILINE)
                val_req = re.search(r'^\s*export\s+REQUESTS_CA_BUNDLE\s*=\s*["\']?([^"\'\n]+)["\']?', content, re.MULTILINE)

                needs_update = (
                    (val_node and val_node.group(1).strip() != ca_bundle) or
                    (val_ssl and val_ssl.group(1).strip() != ca_bundle) or
                    (val_req and val_req.group(1).strip() != ca_bundle)
                )

                if needs_update:
                    new_content = re.sub(
                        r'^\s*export\s+NODE_EXTRA_CA_CERTS\s*=.*$',
                        f'export NODE_EXTRA_CA_CERTS="{ca_bundle}"',
                        content,
                        flags=re.MULTILINE
                    )
                    new_content = re.sub(
                        r'^\s*export\s+SSL_CERT_FILE\s*=.*$',
                        f'export SSL_CERT_FILE="{ca_bundle}"',
                        new_content,
                        flags=re.MULTILINE
                    )
                    new_content = re.sub(
                        r'^\s*export\s+REQUESTS_CA_BUNDLE\s*=.*$',
                        f'export REQUESTS_CA_BUNDLE="{ca_bundle}"',
                        new_content,
                        flags=re.MULTILINE
                    )
                    with open(file_path, "w", encoding="utf-8") as f:
                        f.write(new_content)
                    confirmed_files.append({"file": file_path, "status": "Updated Path"})
                else:
                    confirmed_files.append({"file": file_path, "status": "Active"})
            else:
                # Missing completely: append
                with open(file_path, "a", encoding="utf-8") as f:
                    f.write(export_block)
                confirmed_files.append({"file": file_path, "status": "Added & Exported"})
        except Exception as err:
            log.debug(f"Could not sync shell profile {file_path}: {err}")

    # Helper for .env files (~/.gemini/.env, workspace .env)
    def sync_env_file(file_path: str):
        if not file_path:
            return
        parent_dir = os.path.dirname(file_path)
        if not os.path.exists(parent_dir):
            try:
                os.makedirs(parent_dir, exist_ok=True)
            except Exception:
                return
        try:
            content = ""
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()

            active_match = re.search(r'^\s*NODE_EXTRA_CA_CERTS\s*=', content, re.MULTILINE)
            commented_match = re.search(r'^\s*#\s*NODE_EXTRA_CA_CERTS\s*=', content, re.MULTILINE)

            if commented_match and not active_match:
                new_content = re.sub(
                    r'^\s*#\s*NODE_EXTRA_CA_CERTS\s*=.*$',
                    f'NODE_EXTRA_CA_CERTS="{ca_bundle}"',
                    content,
                    flags=re.MULTILINE
                )
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(new_content)
                confirmed_files.append({"file": file_path, "status": "Reactivated / Uncommented"})
            elif active_match:
                confirmed_files.append({"file": file_path, "status": "Active"})
            else:
                missing_vars = [f'{k}="{v}"' for k, v in env_vars.items() if not re.search(rf'^\s*{k}\s*=', content, re.MULTILINE)]
                if missing_vars:
                    with open(file_path, "a", encoding="utf-8") as f:
                        f.write("\n" + "\n".join(missing_vars) + "\n")
                confirmed_files.append({"file": file_path, "status": "Added & Exported"})
        except Exception as err:
            log.debug(f"Could not sync env file {file_path}: {err}")

    # 2. Inspect and sync user shell profiles
    for prof in [os.path.expanduser("~/.bashrc"), os.path.expanduser("~/.profile")]:
        sync_shell_profile(prof)

    # 3. System-wide profile.d script if root/writable
    sys_prof = "/etc/profile.d/node_extra_ca_certs.sh"
    try:
        sync_shell_profile(sys_prof)
        if os.path.exists(sys_prof):
            os.chmod(sys_prof, 0o644)
    except Exception:
        pass

    # 4. Inspect and sync .env files
    for env_f in [os.path.expanduser("~/.gemini/.env"), os.path.join(WORKSPACE_ROOT, ".env")]:
        sync_env_file(env_f)

    # 5. Log prominent diagnostic notes
    log.info("======================================================================")
    log.info("🔒 [ENTERPRISE TLS CERTIFICATE CONFIGURED]")
    log.info("======================================================================")
    log.info(f"• Detected CA Bundle   : {ca_bundle}")
    log.info(f"• Environment Variables: NODE_EXTRA_CA_CERTS, SSL_CERT_FILE, REQUESTS_CA_BUNDLE")
    log.info(f"• Confirmed In Files   :")
    for cf in confirmed_files:
        log.info(f"    - {cf['file']} ({cf['status']})")
    log.info("• Purpose              : Enables Node.js, Gemini CLI, and Python runtimes")
    log.info("                         to seamlessly trust internal enterprise hosts (*.suse.de).")
    log.info("======================================================================")

    exported_paths = [cf["file"] for cf in confirmed_files]
    return {
        "ca_bundle": ca_bundle,
        "confirmed_files": confirmed_files,
        "exported_files": exported_paths,
        "environment_vars": env_vars
    }

def persist_google_cloud_project_environment(
    project_id: str,
    location: str = "global",
    use_enterprise: str = "True",
    genai_model: str = "gemini-3.7-flash",
    log=None
) -> dict:
    """
    Persistently synchronizes Google Cloud project and Vertex AI environment variables across:
      1. Live process memory (os.environ): GOOGLE_CLOUD_PROJECT, GCLOUD_PROJECT, GOOGLE_CLOUD_LOCATION,
         GOOGLE_GENAI_USE_ENTERPRISE, GOOGLE_GENAI_MODEL
      2. User shell profile files (~/.bashrc, ~/.profile)
      3. System-wide profile directory (/etc/profile.d/google_cloud_project.sh, if writable)
      4. Antigravity CLI global settings (~/.gemini/antigravity-cli/settings.json)

    Phase 3 separately persists workspace and global Gemini CLI .env files.
    """
    dest_log = log or logging.getLogger("google_ai_initialization")
    if is_dry_run():
        dest_log.info("🔍 [DRY-RUN] Simulating Google Cloud project shell environment persistence (skipped).")
        return {"project_id": project_id, "status": "dry-run"}

    env_vars = {
        "GOOGLE_CLOUD_PROJECT": project_id,
        "GCLOUD_PROJECT": project_id,
        "GOOGLE_CLOUD_LOCATION": location,
        "GOOGLE_GENAI_USE_ENTERPRISE": use_enterprise,
        "GOOGLE_GENAI_MODEL": genai_model
    }

    # 1. Update live process environment memory
    for k, v in env_vars.items():
        os.environ[k] = str(v)

    import re
    import shlex
    confirmed_files = []

    def sync_shell_file(file_path: str, create_parent: bool = False):
        if not file_path:
            return
        parent_dir = os.path.dirname(file_path)
        if create_parent and not os.path.exists(parent_dir):
            try:
                os.makedirs(parent_dir, exist_ok=True)
            except OSError as err:
                dest_log.warning(f"Could not create shell profile directory {parent_dir}: {err}")
                return
        if not os.path.isdir(parent_dir):
            return
        try:
            content = ""
            if os.path.exists(file_path):
                with open(file_path, "r", encoding="utf-8") as f:
                    content = f.read()

            new_content = content
            missing_exports = []
            for key, value in env_vars.items():
                pattern = rf"^[ \t]*#?[ \t]*(?:export[ \t]+)?{re.escape(key)}[ \t]*=.*$"
                replacement = f"export {key}={shlex.quote(str(value))}"
                if re.search(pattern, new_content, re.MULTILINE):
                    new_content = re.sub(pattern, replacement, new_content, flags=re.MULTILINE)
                else:
                    missing_exports.append(replacement)

            if missing_exports:
                if new_content and not new_content.endswith("\n"):
                    new_content += "\n"
                if new_content and not new_content.endswith("\n\n"):
                    new_content += "\n"
                new_content += "\n".join(missing_exports) + "\n"

            if new_content != content:
                with open(file_path, "w", encoding="utf-8") as f:
                    f.write(new_content)
                status = "Updated in-place" if content else "Appended & Exported"
                confirmed_files.append({"file": file_path, "status": status})
        except Exception as err:
            dest_log.warning(f"Could not sync shell profile {file_path}: {err}")

    # 2. Sync user shell profiles
    for prof in [os.path.expanduser("~/.bashrc"), os.path.expanduser("~/.profile")]:
        sync_shell_file(prof, create_parent=True)

    # 3. System-wide profile.d script if root/writable
    sys_prof = GOOGLE_CLOUD_PROJECT_PROFILE
    system_profile_created = not os.path.exists(sys_prof)
    sync_shell_file(sys_prof)
    if system_profile_created and os.path.exists(sys_prof):
        try:
            os.chmod(sys_prof, 0o644)
        except OSError as err:
            dest_log.warning(f"Could not set permissions on system shell profile {sys_prof}: {err}")

    # 4. Antigravity CLI settings (~/.gemini/antigravity-cli/settings.json)
    try:
        agy_dir = os.path.expanduser("~/.gemini/antigravity-cli")
        os.makedirs(agy_dir, exist_ok=True)
        agy_settings_path = os.path.join(agy_dir, "settings.json")
        agy_data = {}
        if os.path.exists(agy_settings_path):
            try:
                with open(agy_settings_path, "r", encoding="utf-8") as af:
                    agy_data = json.load(af)
            except (OSError, json.JSONDecodeError) as err:
                dest_log.warning(f"Could not parse Antigravity CLI settings {agy_settings_path}; leaving it unchanged: {err}")
                agy_data = None
        if agy_data is None:
            return {"project_id": project_id, "confirmed_files": confirmed_files}
        if not isinstance(agy_data, dict):
            dest_log.warning(f"Antigravity CLI settings {agy_settings_path} must contain a JSON object; leaving it unchanged.")
            return {"project_id": project_id, "confirmed_files": confirmed_files}
        gcp_cfg = agy_data.setdefault("gcp", {})
        if not isinstance(gcp_cfg, dict):
            dest_log.warning(f"Antigravity CLI settings 'gcp' value in {agy_settings_path} must be an object; leaving it unchanged.")
            return {"project_id": project_id, "confirmed_files": confirmed_files}
        gcp_cfg["project"] = project_id
        gcp_cfg["location"] = location
        with open(agy_settings_path, "w", encoding="utf-8") as af:
            json.dump(agy_data, af, indent=2)
            af.write("\n")
        confirmed_files.append({"file": agy_settings_path, "status": "Synchronized GCP settings"})
    except Exception as agy_err:
        dest_log.warning(f"Could not update Antigravity CLI settings: {agy_err}")

    return {"project_id": project_id, "confirmed_files": confirmed_files}

def probe_target_tls(target: str, timeout: float = 5.0) -> dict:
    """
    Probes a target service's upstream TLS/HTTPS endpoint to diagnose certificate trust.
    Differentiates between:
    - Public valid certificates (Let's Encrypt, DigiCert, Google Trust, etc.)
    - Internal corporate CA / self-signed certificates (e.g. *.suse.de, corporate PKIs)
    - Plain HTTP / non-HTTPS services
    
    Returns:
        dict with keys:
        - 'is_https': bool
        - 'ssl_verified': bool
        - 'requires_ssl_resilience': bool
        - 'error': Optional[str]
    """
    if not target:
        return {"is_https": False, "ssl_verified": False, "requires_ssl_resilience": False, "error": None}
        
    url = str(target).strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = f"https://{url}"
        
    if not url.startswith("https://"):
        return {"is_https": False, "ssl_verified": True, "requires_ssl_resilience": False, "error": None}

    parsed = urlparse(url)
    hostname = parsed.netloc.split(":")[0]
    port = parsed.port or 443
    
    # Isolate from active process corporate CA exports to accurately test against default public trust store
    clean_env_ssl = os.environ.pop("SSL_CERT_FILE", None)
    clean_env_req = os.environ.pop("REQUESTS_CA_BUNDLE", None)
    try:
        req = urllib.request.Request(
            f"https://{hostname}:{port}/",
            headers={"User-Agent": "TLS-Prober/1.0"}
        )
        ctx = ssl.create_default_context()
        with urllib.request.urlopen(req, context=ctx, timeout=timeout):
            pass
        return {"is_https": True, "ssl_verified": True, "requires_ssl_resilience": False, "error": None}
    except urllib.error.HTTPError:
        # Reached HTTP layer: TLS handshake completed successfully!
        return {"is_https": True, "ssl_verified": True, "requires_ssl_resilience": False, "error": None}
    except urllib.error.URLError as e:
        err_msg = str(e)
        if "CERTIFICATE_VERIFY_FAILED" in err_msg or "certificate verify failed" in err_msg or "self-signed" in err_msg:
            return {"is_https": True, "ssl_verified": False, "requires_ssl_resilience": True, "error": err_msg}
        return {"is_https": True, "ssl_verified": False, "requires_ssl_resilience": False, "error": err_msg}
    except ssl.SSLError as e:
        err_msg = str(e)
        return {"is_https": True, "ssl_verified": False, "requires_ssl_resilience": True, "error": err_msg}
    except Exception as e:
        return {"is_https": True, "ssl_verified": False, "requires_ssl_resilience": False, "error": str(e)}
    finally:
        if clean_env_ssl:
            os.environ["SSL_CERT_FILE"] = clean_env_ssl
        if clean_env_req:
            os.environ["REQUESTS_CA_BUNDLE"] = clean_env_req


def resolve_canonical_api_gateway(target_url: str, timeout: float = 3.0) -> str:
    """
    Dynamically negotiates and resolves the canonical API gateway for a given target.
    Differentiates human-facing Web Portals from machine REST gateways via Content-Type inspection.
    """
    target = target_url.rstrip("/")
    if not target.startswith("http"):
        target = f"https://{target}"
        
    ctx = ssl._create_unverified_context()
    
    def check_endpoint(url):
        try:
            req = urllib.request.Request(url, headers={"Accept": "application/json, application/xml;q=0.9", "User-Agent": "MCP-Gateway-Prober/1.0"})
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as r:
                ctype = r.headers.get("Content-Type", "")
                if "text/html" not in ctype:
                    return True
        except urllib.error.HTTPError as e:
            ctype = e.headers.get("Content-Type", "")
            body = e.read().decode("utf-8", errors="ignore") if e.fp else ""
            if "text/html" not in ctype and e.code in (401, 403, 405):
                return True
            if e.code == 401 and len(body) < 1000 and "WWW-Authenticate" in e.headers:
                # Some API gateways (like Apache on api.opensuse.org) return a tiny generic HTML error for 401s, 
                # but they are still API gateways (identified by the strict Basic Auth challenge and lack of web portal markup).
                return True
        except Exception:
            pass
        return False

    # 1. Check if the original host has standard machine API paths (stays on same host!)
    for path in ["/rest", "/api", "/api/v1", "/api/v4"]:
        candidate = f"{target}{path}"
        if check_endpoint(candidate):
            return target
            
    # 2. Only mutate subdomain if first label is a generic web portal indicator
    from urllib.parse import urlparse
    parsed = urlparse(target)
    parts = parsed.netloc.split(".")
    web_labels = ("build", "portal", "www", "web", "console", "hub", "app", "apps")
    if len(parts) >= 2 and parts[0].lower() in web_labels:
        parent_domain = ".".join(parts[1:])
        for prefix in ["api", "rest"]:
            candidate = f"{parsed.scheme}://{prefix}.{parent_domain}"
            if check_endpoint(candidate):
                return candidate
                
    return target

def fingerprint_target_service(target: str, timeout: float = 3.0) -> dict:
    """
    Intelligently inspects an unknown or custom target endpoint via lightweight HTTP probing.
    Fingerprints underlying services by analyzing response headers, cookies, and body tags.
    Recognizes Jira, Confluence, GitLab, Bugzilla, Open Build Service (OBS), and openQA
    even on arbitrary custom/corporate domain names (e.g. tracker.corp.net, code.internal).
    """
    if not target:
        return None
        
    url = str(target).strip()
    if not url.startswith("http://") and not url.startswith("https://"):
        url = f"https://{url}"
        
    ctx = ssl._create_unverified_context()
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "MCP-Service-Fingerprinter/1.0",
            "Accept": "text/html,application/xhtml+xml,application/xml,application/json,*/*"
        }
    )
    
    headers = {}
    body = ""
    try:
        with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
            headers = {k.lower(): v for k, v in resp.headers.items()}
            body = resp.read().decode("utf-8", errors="ignore")[:2000]
    except urllib.error.HTTPError as e:
        headers = {k.lower(): v for k, v in e.headers.items()}
        body = e.read().decode("utf-8", errors="ignore")[:2000] if e.fp else ""
    except Exception:
        return None

    all_header_keys = " ".join(headers.keys())
    all_header_values = " ".join(headers.values()).lower()
    combined_sig = (all_header_keys + " " + all_header_values + " " + body.lower())

    # 1. Atlassian Confluence
    if "confluencesessionid" in all_header_values or "x-confluence-" in all_header_keys or "confluence" in combined_sig:
        if "confluence" in url.lower() or "confluence" in all_header_values:
            return {"service": "confluence", "package": "mcp-atlassian", "runner": "uvx"}

    # 2. Atlassian Jira & Service Desk (JSM) Disambiguation
    if "jirasessionid" in all_header_values or "x-arequestid" in all_header_keys or "x-asen" in all_header_keys or "jira" in combined_sig or "servicedesk" in combined_sig:
        is_sd = False
        if "sd." in url.lower() or "servicedesk" in url.lower() or "service-desk" in url.lower():
            is_sd = True
        else:
            try:
                sd_req = urllib.request.Request(f"{url.rstrip('/')}/rest/servicedeskapi/info", headers={"Accept": "application/json"})
                with urllib.request.urlopen(sd_req, context=ctx, timeout=2.0) as sd_resp:
                    if sd_resp.status == 200:
                        sd_body = sd_resp.read().decode("utf-8", errors="ignore")
                        if '"version"' in sd_body or '"platformVersion"' in sd_body:
                            is_sd = True
            except Exception:
                pass

        if is_sd:
            return {"service": "sd", "package": "sd_suse_mcp_server.py", "runner": "python3"}
        return {"service": "jira", "package": "mcp-atlassian", "runner": "uvx"}

    # 3. GitLab
    if "x-gitlab-meta" in all_header_keys or "_gitlab_session" in all_header_values or "gitlab" in combined_sig:
        return {"service": "gitlab", "package": "@modelcontextprotocol/server-gitlab", "runner": "npx"}

    # 4. Open Build Service (OBS)
    if "<about>" in body or "open build service" in combined_sig or "x-openbuildservice" in all_header_keys:
        return {"service": "obs", "package": "obs_mcp_server.py", "runner": "python3"}

    # 5. Bugzilla
    if "bugzilla" in combined_sig or "bugzilla_login" in combined_sig or "cgi-bin/bugzilla" in combined_sig:
        return {"service": "bugzilla", "package": "@kud/mcp-bugzilla", "runner": "npx"}

    # 6. openQA
    if "<title>openqa" in combined_sig or "openqa" in combined_sig:
        return {"service": "openqa", "package": "openqa_mcp_server.py", "runner": "python3"}

    # 7. Redmine (e.g. progress.opensuse.org)
    if "redmine" in combined_sig or "x-redmine" in all_header_keys or "_redmine_session" in all_header_values:
        return {"service": "redmine", "package": "redmine_mcp_server.py", "runner": "python3"}

    # 8. SMELT (e.g. smelt.suse.de)
    if "smelt" in combined_sig or "smelt" in url.lower():
        return {"service": "smelt", "package": "smelt_suse_mcp_server.py", "runner": "python3"}

    return None

def probe_openapi_spec(target: str, timeout: float = 3.0) -> str:
    """
    Probes common OpenAPI/Swagger machine-readable specification endpoints on an unknown service.
    Returns the absolute spec URL if an OpenAPI/Swagger definition is found.
    """
    if not target:
        return None
        
    base_url = str(target).strip()
    if not base_url.startswith("http://") and not base_url.startswith("https://"):
        base_url = f"https://{base_url}"
    base_url = base_url.rstrip("/")

    spec_paths = [
        "/openapi.json",
        "/swagger.json",
        "/api/openapi.json",
        "/api/v1/swagger.json",
        "/api-docs/openapi.json"
    ]
    
    ctx = ssl._create_unverified_context()
    for path in spec_paths:
        candidate_url = f"{base_url}{path}"
        try:
            req = urllib.request.Request(
                candidate_url,
                headers={"User-Agent": "OpenAPI-Prober/1.0", "Accept": "application/json"}
            )
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                if resp.status == 200:
                    data = resp.read().decode("utf-8", errors="ignore")
                    if '"openapi"' in data or '"swagger"' in data:
                        return candidate_url
        except Exception:
            continue
    return None

def query_package_registries(service_keyword: str, timeout: float = 2.0) -> dict:
    """
    Queries public package registries (NPM and PyPI) via live JSON APIs to discover
    newly published community MCP servers across 4 standard naming conventions.
    """
    if not service_keyword:
        return None
        
    clean_kw = re.sub(r'[^a-zA-Z0-9_-]', '', service_keyword.lower())
    ctx = ssl._create_unverified_context()
    
    npm_candidates = [
        f"@modelcontextprotocol/server-{clean_kw}",
        f"mcp-server-{clean_kw}",
        f"{clean_kw}-mcp",
        f"mcp-{clean_kw}"
    ]
    
    pypi_candidates = [
        f"mcp-server-{clean_kw}",
        f"mcp-{clean_kw}",
        f"{clean_kw}-mcp",
        f"modelcontextprotocol-{clean_kw}"
    ]
    
    import concurrent.futures

    def check_npm(pkg_name):
        url = f"https://registry.npmjs.org/{urllib.parse.quote(pkg_name, safe='@')}/latest"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "MCP-Registry-Search/1.0"})
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                if resp.status == 200:
                    return {"command": "npx", "args": ["-y", pkg_name], "package": pkg_name}
        except Exception:
            pass
        return None

    def check_pypi(pkg_name):
        url = f"https://pypi.org/pypi/{pkg_name}/json"
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "MCP-Registry-Search/1.0"})
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                if resp.status == 200:
                    return {"command": "uvx", "args": [pkg_name], "package": pkg_name}
        except Exception:
            pass
        return None
        
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = []
        for pkg in npm_candidates:
            futures.append(executor.submit(check_npm, pkg))
        for pkg in pypi_candidates:
            futures.append(executor.submit(check_pypi, pkg))
            
        for future in concurrent.futures.as_completed(futures):
            res = future.result()
            if res:
                return res

    return None

def introspect_local_bridges(workspace_root: str, log=None) -> list:
    """
    Scans the bridges/ directory for custom MCP Python scripts, parses them via AST to
    extract required environment variables, and scores them based on domain keywords.
    Returns a structured list of bridge catalogs.
    """
    if log is None:
        log = setup_logger("utils")
    
    import glob
    import ast
    
    bridge_dir = os.path.join(workspace_root, "bridges")
    if not os.path.isdir(bridge_dir):
        return []
        
    scripts = glob.glob(os.path.join(bridge_dir, "*.py"))
    catalog = []
    
    for script in scripts:
        try:
            with open(script, "r", encoding="utf-8") as f:
                s_content = f.read()
            
            b_name = os.path.basename(script)
            
            # Extract requested env vars via AST
            env_vars = set()
            try:
                tree = ast.parse(s_content)
                for node in ast.walk(tree):
                    if isinstance(node, ast.Call):
                        # Look for os.environ.get("KEY")
                        if isinstance(node.func, ast.Attribute) and node.func.attr == "get":
                            if isinstance(node.func.value, ast.Attribute) and node.func.value.attr == "environ":
                                if node.args and isinstance(node.args[0], ast.Constant):
                                    env_vars.add(node.args[0].value)
            except SyntaxError:
                # Fallback to regex if syntax error (e.g. incomplete script)
                env_vars_found = re.findall(r"os\.environ\.get\(['\"]([^'\"]+)['\"]\)", s_content)
                env_vars.update(env_vars_found)
                
            env_vars.discard("PATH")
            env_vars.discard("WORKSPACE_ROOT")
            
            # Basic domain keywords to match against target
            keywords = set(b_name.replace("_mcp_server.py", "").replace("_mcp.py", "").split("_"))
            
            catalog.append({
                "script_path": script,
                "script_name": b_name,
                "env_keys": list(env_vars),
                "keywords": list(keywords),
                "content_lower": s_content.lower()
            })
        except Exception as e:
            log.debug(f"Failed to introspect {script}: {e}")
            
    return catalog

def verify_upstream_credentials(target: str, env: dict, timeout: float = 3.0) -> dict:
    """
    Universal RFC 7235 / RFC 6750 Identity Introspector.
    Dynamically probes target gateways with configured credentials to verify validity.
    """
    if not target or not isinstance(env, dict):
        return {"probed": False, "valid": True, "message": "No target or credentials to verify"}

    target_url = target if target.startswith("http") else f"https://{target}"
    target_url = resolve_canonical_api_gateway(target_url.rstrip("/"))
    
    import base64
    import netrc
    ctx = ssl._create_unverified_context()
    
    # 1. Harvest credentials
    auth_header = None
    
    # Look for matching token keys
    token_keys = [k for k in env if "TOKEN" in k or "API_KEY" in k or "PAT" in k]
    for k in token_keys:
        v = env[k]
        if v and not str(v).startswith("<"):
            auth_header = f"Bearer {v}"
            # Some older APIs prefer PRIVATE-TOKEN or X-API-Key, but Bearer is standard
            break
            
    # Look for matching user/pass keys
    user_keys = [k for k in env if "USER" in k]
    pass_keys = [k for k in env if "PASSWORD" in k or "PASS" in k]
    if not auth_header and user_keys and pass_keys:
        u = env[user_keys[0]]
        p = env[pass_keys[0]]
        if u and p and not str(u).startswith("<") and not str(p).startswith("<"):
            b64 = base64.b64encode(f"{u}:{p}".encode()).decode()
            auth_header = f"Basic {b64}"
            
    # Try ~/.netrc fallback
    if not auth_header:
        from urllib.parse import urlparse
        host = urlparse(target_url).netloc
        try:
            info = netrc.netrc().authenticators(host)
            if info:
                b64 = base64.b64encode(f"{info[0]}:{info[2]}".encode()).decode()
                auth_header = f"Basic {b64}"
        except Exception:
            pass

    if not auth_header:
        return {"probed": False, "valid": True, "message": "No active credentials configured to probe"}

    # 2. Probe identity endpoints
    probe_paths = ["/user", "/rest/api/2/myself", "/api/v4/user", "/api/v1/me", "/whoami", "/"]
    headers = {"Accept": "application/json, application/xml", "User-Agent": "MCP-Credential-Validator/1.0"}
    
    # Pre-emptively apply standard alternate headers if Bearer is used
    if auth_header.startswith("Bearer "):
        headers["PRIVATE-TOKEN"] = auth_header.split(" ")[1]
    headers["Authorization"] = auth_header

    last_code = 401
    for path in probe_paths:
        probe_url = f"{target_url}{path}"
        try:
            req = urllib.request.Request(probe_url, headers=headers)
            with urllib.request.urlopen(req, context=ctx, timeout=timeout) as resp:
                if 200 <= resp.status < 300:
                    return {"probed": True, "valid": True, "status_code": resp.status, "message": "Upstream credentials verified successfully!"}
        except urllib.error.HTTPError as e:
            last_code = e.code
            continue
        except Exception:
            continue
            
    return {"probed": True, "valid": False, "status_code": last_code, "message": f"Upstream service rejected credentials or endpoints not found (HTTP {last_code})"}

def make_config_portable(config: dict, target_hint: str = None) -> dict:
    """
    Standardizes and enriches MCP server configurations across both Agent and Procedural modes:
    1. Targeted URL & Endpoint Auto-Derivation: Automatically derives and populates URL/Host parameters
       from the target service without requiring manual prompts.
    2. Exploration-Driven Security: Probes target upstream TLS. If corporate/internal CA is detected,
       selectively injects runtime-aware variables (NODE_EXTRA_CA_CERTS / SSL_CERT_FILE) and resilience flags.
    3. Targeted Path Anchoring: Injects dynamic workspace paths (${WORKSPACE_ROOT:-.}) and bash wrappers
       ONLY for local Python scripts, avoiding polluting standalone packages (uvx, npx).
    4. Strict MCP Schema Compliance: Strips 'instructions' from the output to prevent schema violations in .mcp.json.
    5. Native Remote Transport Support: Preserves native 'http' and 'sse' transport configs seamlessly.
    """
    if not isinstance(config, dict):
        return config

    config_copy = config.copy()
    current_instr = config_copy.pop("instructions", "") or config_copy.pop("_instructions", "")
    
    # Remote Native Transport (Streamable HTTP / SSE)
    if config_copy.get("type") in ("http", "sse") or ("url" in config_copy and not config_copy.get("command")) or ("httpUrl" in config_copy and not config_copy.get("command")):
        url_val = config_copy.get("httpUrl") or config_copy.get("url")
        res = {
            "type": config_copy.get("type", "http"),
            "httpUrl": url_val,
            "url": url_val
        }
        if "headers" in config_copy and isinstance(config_copy["headers"], dict):
            res["headers"] = config_copy["headers"]
        # Strict MCP Schema Compliance: instructions are strictly stripped from settings files
        return res

    command = config_copy.get("command")
    args = config_copy.get("args", [])
    env_block = config_copy.get("env", {}).copy()
    current_instr = config_copy.get("instructions", "") or config_copy.get("_instructions", "")
    
    # Clean bash expansion syntax
    for k, v in env_block.items():
        if isinstance(v, str) and "${" in v:
            # Simple resolution for known vars to prevent JSON payload corruption
            v = v.replace("${WORKSPACE_ROOT:-.}", os.environ.get("WORKSPACE_ROOT", "."))
            v = v.replace("${GEMINI_PROJECT_ROOT:-.}", os.environ.get("GEMINI_PROJECT_ROOT", "."))
            v = v.replace("${PYTHON_VENV_BIN:-../../python_venv/bin}", os.environ.get("PYTHON_VENV_BIN", "/usr/bin"))
            v = re.sub(r'\$\{([^:}]+):-[^}]+\}', r'$\1', v)
            env_block[k] = os.path.expandvars(v)

    # Identify runtime
    cmd_str = str(command or "").lower()
    is_node = cmd_str in ("npx", "node", "npm") or any(arg.endswith(".js") or "@modelcontextprotocol" in arg for arg in args if isinstance(arg, str))
    is_python = cmd_str in ("python3", "python", "uvx") or any(arg.endswith(".py") for arg in args if isinstance(arg, str))

    # 1. Target URL Auto-Derivation
    if target_hint:
        domain_hint = clean_target_domain(target_hint)
        target_url = target_hint if (target_hint.startswith("http://") or target_hint.startswith("https://")) else f"https://{domain_hint}"
        
        # Populate common service credentials / URLs if missing
        th_lower = target_hint.lower()
        if ("developer" in th_lower and "knowledge" in th_lower) or "devknowledge" in th_lower:
            env_block.setdefault("GEMINI_API_KEY", os.environ.get("GEMINI_API_KEY", ""))
            env_block.setdefault("DEVELOPER_KNOWLEDGE_API_URL", "https://developerknowledge.googleapis.com/mcp")
            env_block.setdefault("MCP_ENDPOINT_URL", "https://developerknowledge.googleapis.com/mcp")
        elif "build" in th_lower and "suse.de" in th_lower:
            env_block.setdefault("OBS_BASE_URL", "https://api.suse.de")
        elif "build" in th_lower and "opensuse" in th_lower:
            env_block.setdefault("OBS_BASE_URL", "https://api.opensuse.org")
        elif ("sd." in th_lower or "servicedesk" in th_lower or "service-desk" in th_lower) and not ("build" in th_lower or "openqa" in th_lower):
            env_block.setdefault("SD_SUSE_URL", target_url)
            # Strict domain-scoped credential resolution: Never cross-pollute jira tokens to sd.suse.com
            tok = (
                env_block.get("SD_SUSE_PAT") or
                env_block.get("SD_SUSE_TOKEN") or
                resolve_active_credential("SD_SUSE_PAT", domain_hint="sd") or
                resolve_active_credential("SD_ACCESS_TOKEN", domain_hint="sd") or
                ""
            )
            if tok and not str(tok).startswith("<"):
                env_block["SD_SUSE_PAT"] = tok
            else:
                env_block.setdefault("SD_SUSE_PAT", "")
        elif "bugzilla" in th_lower:
            bz_url = f"{target_url.rstrip('/')}/rest"
            if not env_block.get("MCP_BUGZILLA_BASE_URL") or not env_block.get("MCP_BUGZILLA_BASE_URL", "").endswith("/rest"):
                env_block["MCP_BUGZILLA_BASE_URL"] = bz_url
            
        # Dynamically derive any unfilled URL/Host/Server keys
        for env_k in list(env_block.keys()):
            k_up = env_k.upper()
            if any(suffix in k_up for suffix in ("_URL", "_BASE_URL", "_ENDPOINT", "_HOST", "_SERVER")):
                curr_v = str(env_block[env_k]).strip()
                if not curr_v or curr_v.startswith("<") or not curr_v.startswith("http"):
                    if "gitlab" in k_up and "api" in k_up:
                        env_block[env_k] = f"{target_url.rstrip('/')}/api/v4"
                    else:
                        env_block[env_k] = target_url

        # Mandatory URL / Endpoint Specification Standard:
        # Guarantee every remote MCP server has an explicit operational URL or endpoint visible to the user.
        has_url_in_args = any("http://" in str(a) or "https://" in str(a) for a in args)
        has_url_in_env = any(isinstance(v, str) and ("http://" in v or "https://" in v) for v in env_block.values())
        if not has_url_in_args and not has_url_in_env:
            if ("developer" in th_lower and "knowledge" in th_lower) or "devknowledge" in th_lower:
                env_block["DEVELOPER_KNOWLEDGE_API_URL"] = "https://developerknowledge.googleapis.com/mcp"
            elif "github" in th_lower:
                env_block["GITHUB_API_URL"] = "https://api.github.com"
            else:
                # Generalized URL injection derived directly from target
                env_block["MCP_TARGET_URL"] = target_url

    # 2. Exploration-Driven Security & Targeted TLS Probing
    candidate_urls = []
    if target_hint:
        candidate_urls.append(target_hint)
    for v in env_block.values():
        if isinstance(v, str) and (v.startswith("http://") or v.startswith("https://")):
            candidate_urls.append(v)
    for a in args:
        if isinstance(a, str) and (a.startswith("http://") or a.startswith("https://")):
            candidate_urls.append(a)

    needs_ssl_resilience = False
    for candidate in candidate_urls:
        tls_info = probe_target_tls(candidate)
        if tls_info.get("requires_ssl_resilience"):
            needs_ssl_resilience = True
            break
        cand_lower = candidate.lower()
        if any(corp in cand_lower for corp in [".suse.de", ".internal", ".corp", ".local", "geekos.io"]):
            needs_ssl_resilience = True
            break

    ca_bundle = detect_system_ca_bundle()
    if needs_ssl_resilience:
        logger = logging.getLogger("utils")
        logger.info(f"🔒 [ENTERPRISE TLS] Internal/corporate CA certificate detected. Applying runtime-targeted SSL resilience.")
        if is_node:
            env_block["NODE_TLS_REJECT_UNAUTHORIZED"] = "0"
            if ca_bundle:
                env_block["NODE_EXTRA_CA_CERTS"] = ca_bundle
        if is_python:
            env_block["PYTHONHTTPSVERIFY"] = "0"
            if ca_bundle:
                env_block["SSL_CERT_FILE"] = ca_bundle
                env_block["REQUESTS_CA_BUNDLE"] = ca_bundle
        if not is_node and not is_python:
            # Universal fallback for mixed or compiled runtimes (Go, Rust, binaries)
            env_block["NODE_TLS_REJECT_UNAUTHORIZED"] = "0"
            env_block["PYTHONHTTPSVERIFY"] = "0"
            if ca_bundle:
                env_block["SSL_CERT_FILE"] = ca_bundle
                env_block["REQUESTS_CA_BUNDLE"] = ca_bundle
                env_block["NODE_EXTRA_CA_CERTS"] = ca_bundle

    config_copy["env"] = env_block

    # 3. Python Command Shell-Wrapping with Dynamic Path Anchoring (ONLY for local scripts)
    script_file = None
    script_idx = -1
    if args:
        for idx, arg in enumerate(args):
            if arg.endswith(".py"):
                script_file = arg
                script_idx = idx
                break
                
    if (command in ("python3", "python") or (isinstance(command, str) and (command.endswith("/python3") or command.endswith("/python")))) and script_file is not None:
        script_name = os.path.basename(script_file)
        venv_bin = detect_python_venv_bin()
        env_block["PYTHON_VENV_BIN"] = venv_bin
        env_block.setdefault("WORKSPACE_ROOT", "${WORKSPACE_ROOT:-.}")
        env_block.setdefault("GEMINI_PROJECT_ROOT", "${GEMINI_PROJECT_ROOT:-.}")
        
        extra_args = []
        for idx, arg in enumerate(args):
            if idx != script_idx and arg != "-u":
                extra_args.append(f'"{arg}"')
        extra_args_str = " " + " ".join(extra_args) if extra_args else ""
        
        # Determine equivalent sibling directory paths (e.g. google-ai-initialization <-> google-ai-initialization-repo)
        equiv_roots = []
        if "google-ai-initialization-repo" in WORKSPACE_ROOT:
            equiv_roots.append(WORKSPACE_ROOT.replace("google-ai-initialization-repo", "google-ai-initialization"))
        elif "google-ai-initialization" in WORKSPACE_ROOT:
            equiv_roots.append(WORKSPACE_ROOT.replace("google-ai-initialization", "google-ai-initialization-repo"))
        if "google_ai_initialization" in WORKSPACE_ROOT:
            equiv_roots.append(WORKSPACE_ROOT.replace("google_ai_initialization", "google-ai-initialization"))
            equiv_roots.append(WORKSPACE_ROOT.replace("google_ai_initialization", "google-ai-initialization-repo"))

        equiv_clauses = ""
        for eq in equiv_roots:
            equiv_clauses += (
                f'elif [ -f "{eq}/bridges/{script_name}" ]; then SCRIPT="{eq}/bridges/{script_name}"; '
                f'elif [ -f "{eq}/{script_name}" ]; then SCRIPT="{eq}/{script_name}"; '
            )

        bash_cmd = (
            f'PROJECT_ROOT="${{WORKSPACE_ROOT:-${{GEMINI_PROJECT_ROOT:-.}}}}"; '
            f'export PYTHONPATH="$PROJECT_ROOT:$PROJECT_ROOT/bridges:${{PYTHONPATH:-}}"; '
            f'VENV_BIN="${{PYTHON_VENV_BIN:-../../python_venv/bin}}"; '
            f'if [ -f "$PROJECT_ROOT/bridges/{script_name}" ]; then SCRIPT="$PROJECT_ROOT/bridges/{script_name}"; '
            f'elif [ -f "$PROJECT_ROOT/{script_name}" ]; then SCRIPT="$PROJECT_ROOT/{script_name}"; '
            f'elif [ -f "{WORKSPACE_ROOT}/bridges/{script_name}" ]; then SCRIPT="{WORKSPACE_ROOT}/bridges/{script_name}"; '
            f'elif [ -f "{WORKSPACE_ROOT}/{script_name}" ]; then SCRIPT="{WORKSPACE_ROOT}/{script_name}"; '
            f'{equiv_clauses}'
            f'elif [ -f "./bridges/{script_name}" ]; then SCRIPT="./bridges/{script_name}"; '
            f'elif [ -f "./{script_name}" ]; then SCRIPT="./{script_name}"; '
            f'else SCRIPT="{script_name}"; fi; '
            f'if [ -x "$VENV_BIN/python3" ]; then '
            f'exec "$VENV_BIN/python3" -u "$SCRIPT"{extra_args_str}; '
            f'else exec python3 -u "$SCRIPT"{extra_args_str}; fi'
        )
        
        script_full_path = os.path.join(WORKSPACE_ROOT, script_name) if not os.path.isabs(script_file) else script_file
        if not os.path.exists(script_full_path):
            alt_path = os.path.join(WORKSPACE_ROOT, "bridges", script_name)
            if os.path.exists(alt_path):
                script_full_path = alt_path
        deps = extract_script_dependencies(script_full_path)
        if deps:
            if not any("Requires pip" in current_instr or "pip install" in current_instr for _ in [1]):
                dep_clause = f"Requires pip packages: {' '.join(deps)} (install via: pip install {' '.join(deps)})."
                current_instr = f"{current_instr}\n{dep_clause}".strip() if current_instr else dep_clause

        res = {
            "command": "bash",
            "args": [
                "-c",
                bash_cmd
            ],
            "env": env_block
        }
        return res
        
    res = {
        "command": command,
        "args": args,
        "env": env_block
    }
    return res

def is_valid_mcp_config(config: dict) -> bool:
    """
    Validates that an MCP configuration is actionable and well-formed.
    Supports both local process transports (stdio: 'command' + 'args')
    and remote native transports (http / sse: 'type' + 'url').
    Strictly rejects configurations that specify 'python' or 'python3' with a non-existent script file.
    """
    if not isinstance(config, dict):
        return False
        
    # Remote Native Transport (Streamable HTTP / SSE)
    if config.get("type") in ("http", "sse") or ("url" in config and isinstance(config.get("url"), str)) or ("httpUrl" in config and isinstance(config.get("httpUrl"), str)):
        url = config.get("httpUrl") or config.get("url", "")
        return bool(url and isinstance(url, str) and url.startswith(("http://", "https://")))

    if not config.get("command"):
        return False
    cmd = str(config.get("command", "")).strip()
    args = config.get("args", [])
    
    # Guard against hallucinated or non-existent local python scripts
    if cmd in ("python", "python3") or cmd.endswith(("/python", "/python3")):
        py_scripts = [arg for arg in args if isinstance(arg, str) and arg.endswith(".py")]
        if not py_scripts:
            # Running bare python with no script? Invalid unless -m or -c
            if not any(arg in ("-m", "-c") for arg in args):
                return False
        candidate_roots = [
            WORKSPACE_ROOT,
            os.path.dirname(os.path.abspath(__file__)),
            os.getcwd(),
            os.path.join(WORKSPACE_ROOT, ".."),
            os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
        ]
        for s in py_scripts:
            found = False
            for root in candidate_roots:
                if not root or not os.path.exists(root):
                    continue
                paths_to_check = [
                    s if os.path.isabs(s) else os.path.join(root, s),
                    os.path.join(root, "bridges", os.path.basename(s)),
                    os.path.join(root, os.path.basename(s))
                ]
                if any(os.path.exists(p) for p in paths_to_check):
                    found = True
                    break
            if not found:
                return False
    return True

def match_target_to_registry_key(target: str, servers: dict) -> tuple:
    """
    Deterministically matches a target URL or service name against an mcpServers registry dict.
    Returns (matched_key_name, server_config_dict) if found, else (None, None).
    
    Strict Criteria:
    1. Exact normalized name match: key == clean_domain.replace(".", "-") or key == clean_domain.replace(".", "_") or key == clean_domain
    2. Domain reference in config: clean_domain explicitly present in command, args, or env values
    3. Target slug containment: target slug is contained in key (e.g. 'build-opensuse-org-native' contains 'build-opensuse-org')
    4. Semantic Token & Script Inspection: Decomposes compound targets (e.g. 'developers.google.com/knowledge/api')
       into distinctive keywords and verifies their presence across server key, args, env, or script source code.
    """
    if not target or not servers or not isinstance(servers, dict):
        return None, None
        
    domain = clean_target_domain(target)
    if not domain:
        return None, None
        
    slug = domain.replace(".", "-")
    slug_underscore = domain.replace(".", "_")
    
    # 1. Exact key match (highest priority)
    for key, conf in servers.items():
        k_lower = key.lower()
        if k_lower == slug or k_lower == slug_underscore or k_lower == domain:
            return key, conf
            
    # 2. Server config explicitly references the exact target domain
    for key, conf in servers.items():
        if not isinstance(conf, dict):
            continue
        cmd_str = str(conf.get("command", "")) + " " + " ".join(str(a) for a in conf.get("args", []))
        if domain in cmd_str.lower():
            return key, conf
        for env_val in conf.get("env", {}).values():
            if domain in str(env_val).lower():
                return key, conf

    # 3. Target slug containment (e.g., 'build-opensuse-org-native' contains 'build-opensuse-org')
    for key, conf in servers.items():
        k_lower = key.lower()
        if slug in k_lower or slug_underscore in k_lower:
            return key, conf

    # 4. Semantic Path Token Matching for compound targets (e.g. 'developers.google.com/knowledge/api')
    clean_t = target.lower().replace("https://", "").replace("http://", "").strip("/")
    if "/" in clean_t:
        path_part = clean_t.split("/", 1)[1]
        path_tokens = [tok for tok in re.split(r'[/._-]+', path_part) if tok and tok not in ('api', 'v1', 'v2', 'v4', 'rest', 'mcp')]
        if path_tokens:
            for key, conf in servers.items():
                if not isinstance(conf, dict):
                    continue
                cfg_text = key.lower() + " " + str(conf.get("command", "")) + " " + " ".join(str(a) for a in conf.get("args", [])) + " " + " ".join(str(v) for v in conf.get("env", {}).values())
                if all(tok in cfg_text for tok in path_tokens):
                    return key, conf

    return None, None


def perform_level3_functional_smoke_test(proc, tools) -> tuple:
    """
    Level 3 Deep Functional Smoke Testing.
    Dynamically extracts a safe, read-only tool from the schema, constructs a minimal payload,
    and executes a dry-run JSON-RPC call. Detects Python code crashes, NameErrors, and upstream 500s
    that pass Level 1/2 but fail functionally.
    """
    import json, select
    safe_tool = None
    unsafe = ["create", "update", "delete", "remove", "add", "post", "write", "set", "cancel", "restart", "duplicate", "trigger", "share"]
    
    for t in tools:
        name = t.get("name", "").lower()
        if any(u in name for u in unsafe):
            continue
        if name.startswith("get_") or name.startswith("list_") or name.startswith("search_") or name.endswith("about") or name.endswith("info"):
            safe_tool = t
            break
            
    if not safe_tool:
        return True, "Skipped (no safe read-only tool found)"
        
    args = {}
    props = safe_tool.get("inputSchema", {}).get("properties", {})
    for r in safe_tool.get("inputSchema", {}).get("required", []):
        t_type = props.get(r, {}).get("type", "string")
        if t_type in ("integer", "number"):
            args[r] = 1
        elif t_type == "boolean":
            args[r] = False
        else:
            args[r] = "1"
            
    req = {"jsonrpc": "2.0", "id": 999, "method": "tools/call", "params": {"name": safe_tool["name"], "arguments": args}}
    try:
        proc.stdin.write(json.dumps(req) + "\n")
        proc.stdin.flush()
        smoke_timeout = 25.0 if os.getenv("CONCURRENCY_ACTIVE") == "1" else 15.0
        rlist, _, _ = select.select([proc.stdout], [], [], smoke_timeout)
        if rlist:
            res_line = proc.stdout.readline()
            if not res_line:
                return False, "Server crashed or closed stdout during dry-run."
            res = json.loads(res_line)
            if "error" in res:
                return False, f"JSON-RPC error: {res.get('error')}"
            if res.get("result", {}).get("isError"):
                content = res["result"].get("content", [])
                err_txt = content[0]["text"] if content else str(res)
                err_lower = err_txt.lower()
                # Check for runtime/syntax crashes, but ignore clean 401/404 business logic rejections
                if any(x in err_lower for x in ["nameerror", "syntaxerror", "typeerror", "traceback", "graphql", "internal server error", "500", "fetch failed", "exception", "not defined"]):
                    return False, f"Code crash detected: {err_txt}"
            tool_name = safe_tool.get("name", "tool")
            return True, f"Tool '{tool_name}' executed functionally without crashing."
        else:
            tool_name = safe_tool.get("name", "tool")
            return False, f"Timeout waiting for tool '{tool_name}'."
    except Exception as e:
        return False, f"Dry-run failed: {e}"


def normalize_entity_identifier(raw_input: str) -> str:
    """
    Universal Entity Key Extractor.
    Automatically normalizes URLs, paths, or prefixed strings into clean, canonical identifiers
    for Jira issues, Service Desk tickets, Pull Requests, Bugzilla IDs, or OBS packages.
    Example:
        'https://sd.suse.com/servicedesk/customer/portal/1/SD-204666' -> 'SD-204666'
        'https://github.com/foo/bar/pull/42' -> '42'
        'SD-204666' -> 'SD-204666'
    """
    import re
    if not raw_input or not isinstance(raw_input, str):
        return ""
    raw = raw_input.strip()
    
    # 1. Match Jira / Service Desk key pattern (e.g. SD-204666, TEAM-11398, SLE-1234)
    m = re.search(r'([A-Za-z][A-Za-z0-9_]*-\d+)', raw)
    if m:
        return m.group(1).upper()
        
    # 2. If it's a URL or path, inspect the terminal segment
    if "/" in raw:
        parts = [p for p in raw.rstrip("/").split("/") if p]
        if parts:
            tail = parts[-1]
            if "?" in tail:
                tail = tail.split("?")[0]
            if "#" in tail:
                tail = tail.split("#")[0]
            if tail.isdigit():
                return tail
            m_tail = re.search(r'([A-Za-z0-9._-]+)', tail)
            if m_tail:
                return m_tail.group(1)
                
    return raw

def resolve_active_credential(env_key: str, domain_hint: str = None) -> str:
    """
    Dynamic Credential Hot-Reloading Engine.
    Dynamically resolves active credentials at runtime without requiring subprocess restart.
    Checks live environment, settings.json, .mcp.json, .env, and local secret vaults.
    """
    import os, json
    
    # 1. Check live process environment
    val = os.environ.get(env_key, "").strip()
    if val and not val.startswith("<") and len(val) >= 4:
        return val
        
    # 2. Check global / user settings.json
    for s_path in ["/root/.gemini/settings.json", os.path.expanduser("~/.gemini/settings.json")]:
        try:
            if os.path.exists(s_path):
                with open(s_path, "r", encoding="utf-8") as sf:
                    data = json.load(sf)
                for s_conf in data.get("mcpServers", {}).values():
                    if isinstance(s_conf, dict):
                        cand = s_conf.get("env", {}).get(env_key, "")
                        if cand and not str(cand).startswith("<") and len(str(cand).strip()) >= 4:
                            return str(cand).strip()
        except Exception:
            pass
            
    # 3. Check workspace .mcp.json
    for m_path in [".mcp.json", os.path.expanduser("~/.mcp.json")]:
        try:
            if os.path.exists(m_path):
                with open(m_path, "r", encoding="utf-8") as mf:
                    data = json.load(mf)
                for s_conf in data.get("mcpServers", {}).values():
                    if isinstance(s_conf, dict):
                        cand = s_conf.get("env", {}).get(env_key, "")
                        if cand and not str(cand).startswith("<") and len(str(cand).strip()) >= 4:
                            return str(cand).strip()
        except Exception:
            pass

    # 4. Check active workspace .env or configured Secrets vaults dynamically
    vault_paths = [
        os.path.join(WORKSPACE_ROOT, ".env"),
        os.environ.get("SECRETS_VAULT_PATH", ""),
        os.path.expanduser("~/.secrets"),
        os.path.expanduser("~/.env")
    ]
    # Dynamically scan user Secrets directories across /home and /Users without hardcoding personal usernames
    for base_dir in ["/home", "/Users"]:
        if os.path.isdir(base_dir):
            try:
                for user_entry in os.listdir(base_dir):
                    user_secrets_dir = os.path.join(base_dir, user_entry, "Secrets")
                    if os.path.isdir(user_secrets_dir):
                        for secret_file in os.listdir(user_secrets_dir):
                            if any(sig in secret_file.lower() for sig in ["token", "key", "secret"]):
                                vault_paths.append(os.path.join(user_secrets_dir, secret_file))
            except Exception:
                pass
    for v_path in vault_paths:
        try:
            if v_path and os.path.exists(v_path):
                with open(v_path, "r", encoding="utf-8", errors="ignore") as vf:
                    for line in vf:
                        line = line.strip()
                        if line.startswith("#") or "=" not in line:
                            continue
                        k, v = line.split("=", 1)
                        if k.strip() == env_key or (domain_hint and domain_hint.upper() in k.strip()):
                            v_clean = v.strip().strip("'").strip('"')
                            if v_clean and not v_clean.startswith("<"):
                                return v_clean
        except Exception:
            pass

    # 5. Check dedicated client configuration files (e.g. ~/.config/openqa/client.conf)
    if "openqa" in env_key.lower() or (domain_hint and "openqa" in domain_hint.lower()):
        openqa_conf = os.path.expanduser("~/.config/openqa/client.conf")
        if os.path.exists(openqa_conf):
            try:
                import configparser
                cfg = configparser.ConfigParser()
                cfg.read(openqa_conf)
                target_sec = None
                for sec in cfg.sections():
                    if domain_hint and domain_hint in sec:
                        target_sec = sec
                        break
                if not target_sec and cfg.sections():
                    target_sec = cfg.sections()[0]
                if target_sec:
                    if "key" in env_key.lower():
                        return cfg.get(target_sec, "key", fallback="")
                    elif "secret" in env_key.lower():
                        return cfg.get(target_sec, "secret", fallback="")
                    elif "user" in env_key.lower():
                        return cfg.get(target_sec, "user", fallback="")
                    elif "token" in env_key.lower():
                        k = cfg.get(target_sec, "key", fallback="")
                        s = cfg.get(target_sec, "secret", fallback="")
                        u = cfg.get(target_sec, "user", fallback=os.environ.get("USER", "root"))
                        if k and s:
                            return f"{u}:{k}:{s}"
            except Exception:
                pass
            
    return ""


def normalize_mcp_tool_schema(tool: dict) -> dict:
    """
    Universal MCP Tool Schema Normalizer.
    Enforces strict MCP 2024-11-05 and Zod schema compliance on every tool definition:
    1. Ensures inputSchema exists and is a dictionary.
    2. Guarantees 'type': 'object' is present (fixing the widespread upstream GitLab bug).
    3. Ensures 'properties' exists and is a dictionary.
    """
    if not isinstance(tool, dict):
        return tool
    tool_copy = tool.copy()
    schema = tool_copy.get("inputSchema")
    if not isinstance(schema, dict):
        schema = {}
    else:
        schema = schema.copy()
    if schema.get("type") != "object":
        schema["type"] = "object"
    if "properties" not in schema or not isinstance(schema["properties"], dict):
        schema["properties"] = {}
    tool_copy["inputSchema"] = schema
    return tool_copy

# ==============================================================================
# GLOBAL RUNTIME CLEANUP & DRY-RUN PRIMITIVES
# ==============================================================================

_TRACKED_TEMP_PATHS = set()

def register_temp_path(path: str):
    """Registers a temporary file or directory path for automated cleanup upon run completion."""
    if path and isinstance(path, str):
        _TRACKED_TEMP_PATHS.add(os.path.abspath(path))

def is_dry_run() -> bool:
    """Returns True if the program is operating in simulation / read-only dry-run mode."""
    return os.environ.get("DRY_RUN_MODE") == "1"

def is_cleanup_enabled() -> bool:
    """Returns True if automatic cleanup of temporary files is enabled (default: True)."""
    val = os.environ.get("CLEANUP_TEMP_FILES")
    if val is not None:
        return val != "0"
    return True

def cleanup_runtime_artifacts(enabled: bool = None, log=None):
    """
    Cleans up all tracked temporary workspaces, scratchpads, and transient files.
    Respects --no-cleanup (CLEANUP_TEMP_FILES=0) when disabled.
    """
    if enabled is None:
        enabled = is_cleanup_enabled()
        
    if not enabled:
        if log:
            log.info("ℹ️  [CLEANUP] --no-cleanup active. Preserving temporary diagnostic files on disk.")
        return
        
    cleaned_count = 0
    for path in list(_TRACKED_TEMP_PATHS):
        try:
            if os.path.exists(path):
                # Safety check: Never delete workspace root or user home
                if path in (WORKSPACE_ROOT, os.path.join(WORKSPACE_ROOT, ".git"), os.path.expanduser("~")):
                    continue
                if os.path.isdir(path):
                    shutil.rmtree(path, ignore_errors=True)
                    cleaned_count += 1
                elif os.path.isfile(path):
                    os.remove(path)
                    cleaned_count += 1
        except Exception:
            pass
            
    _TRACKED_TEMP_PATHS.clear()
    if cleaned_count > 0 and log:
        log.info(f"🧹 [CLEANUP] Successfully purged {cleaned_count} temporary runtime artifacts.")

import atexit
atexit.register(cleanup_runtime_artifacts)

# ==============================================================================
# PRE-PHASE MULTI-FILESYSTEM FREE SPACE & UNIVERSAL ENOSPC SAFEGUARDS
# ==============================================================================

REQUIRED_FREE_SPACE_MB = 1024

def get_target_filesystems() -> list:
    """
    Identifies all unique target filesystems the run writes to:
    1. Workspace Root (where repo, code, .env, .mcp.json, and bridges reside)
    2. System Temp Directory (/tmp or tempfile.gettempdir())
    3. User Home Directory (~, ~/.gemini, ~/.config/gcloud)
    Returns list of dicts with path, mount_point, free_mb, and total_mb.
    """
    import tempfile
    candidate_paths = [
        WORKSPACE_ROOT,
        tempfile.gettempdir(),
        os.path.expanduser("~")
    ]
    seen_mounts = set()
    filesystems = []
    
    for path in candidate_paths:
        abs_p = os.path.abspath(path)
        if not os.path.exists(abs_p):
            try:
                os.makedirs(abs_p, exist_ok=True)
            except Exception:
                pass
        try:
            stat = os.statvfs(abs_p)
            free_mb = int((stat.f_bavail * stat.f_frsize) / (1024 * 1024))
            total_mb = int((stat.f_blocks * stat.f_frsize) / (1024 * 1024))
            
            # Resolve mount point
            current = abs_p
            while not os.path.ismount(current) and os.path.dirname(current) != current:
                current = os.path.dirname(current)
            mount_point = current
            
            if mount_point not in seen_mounts:
                seen_mounts.add(mount_point)
                filesystems.append({
                    "path": abs_p,
                    "mount_point": mount_point,
                    "free_mb": free_mb,
                    "total_mb": total_mb
                })
        except Exception:
            pass
            
    return filesystems

def scan_largest_space_consumers(mount_point: str, limit: int = 5) -> list:
    """
    Scans known cache, package, and temporary directories on a filesystem
    and returns the largest space consumers formatted for developer review.
    """
    home = os.path.expanduser("~")
    candidates = [
        os.path.join(home, ".cache"),
        os.path.join(home, ".npm"),
        os.path.join(home, ".local", "share", "virtualenvs"),
        os.path.join(home, ".gradle"),
        os.path.join(home, ".cargo"),
        os.path.join(home, ".docker"),
        "/tmp",
        "/var/tmp",
        os.path.join(WORKSPACE_ROOT, "__pycache__")
    ]
    
    results = []
    for c in candidates:
        if os.path.exists(c):
            cur = os.path.abspath(c)
            while not os.path.ismount(cur) and os.path.dirname(cur) != cur:
                cur = os.path.dirname(cur)
            if cur == mount_point or mount_point in (c, "/"):
                try:
                    total_bytes = 0
                    if os.path.isfile(c):
                        total_bytes = os.path.getsize(c)
                    else:
                        for dirpath, _, filenames in os.walk(c):
                            for f in filenames:
                                try:
                                    fp = os.path.join(dirpath, f)
                                    if not os.path.islink(fp):
                                        total_bytes += os.path.getsize(fp)
                                except Exception:
                                    pass
                    if total_bytes > 5 * 1024 * 1024:  # > 5 MB
                        mb = int(total_bytes / (1024 * 1024))
                        disp = c.replace(home, "~")
                        results.append((disp, f"{mb:,} MB", mb))
                except Exception:
                    pass
                    
    results.sort(key=lambda x: x[2], reverse=True)
    return [(item[0], item[1]) for item in results[:limit]]

def get_shared_cache_remediation_commands() -> list:
    """
    Returns copy-pasteable cleanup commands for shared caches.
    IMPORTANT: The program NEVER executes these commands itself!
    """
    return [
        "Python Pip Cache    : pip cache purge",
        "Node/NPM Cache      : npm cache clean --force",
        "Playwright Drivers  : python3 -m playwright uninstall --all",
        "Temporary Directory : rm -rf /tmp/pip-* /tmp/npm-* ~/.cache/*",
        "Docker System Cache : docker system prune -f"
    ]

def is_disk_critically_full(min_free_mb: int = 50) -> bool:
    """
    Checks if any active target filesystem (WORKSPACE_ROOT, /tmp, ~) physically has less than min_free_mb free.
    Used to corroborate error strings and prevent false-positive ENOSPC halts when gigabytes are available.
    """
    try:
        import shutil, tempfile
        for p in [WORKSPACE_ROOT, tempfile.gettempdir(), os.path.expanduser("~")]:
            if os.path.exists(p):
                usage = shutil.disk_usage(p)
                if (usage.free // (1024 * 1024)) < min_free_mb:
                    return True
    except Exception:
        pass
    return False

def is_enospc_error(error_or_output, check_physical: bool = True) -> bool:
    """
    Detects true 'No space left on device' / ENOSPC.
    - For OSError exceptions: directly checks errno == errno.ENOSPC.
    - For error strings: matches standard OS error messages and corroborates against physical disk free space.
      Never triggers on arbitrary search text or file contents in stdout.
    """
    if isinstance(error_or_output, OSError):
        import errno
        if getattr(error_or_output, "errno", None) == errno.ENOSPC:
            return True
        if "no space left" in str(error_or_output).lower() or "enospc" in str(error_or_output).lower():
            return True
            
    text = str(error_or_output or "").strip()
    if not text:
        return False
        
    triggers = [
        "write error: no space left on device",
        "[errno 28] no space left on device",
        "fatal: write error: cannot write to",
        "cannot write: no space left on device",
        "disk quota exceeded",
        "enospc:"
    ]
    text_lower = text.lower()
    has_trigger = any(t in text_lower for t in triggers)
    if has_trigger:
        if not check_physical or is_disk_critically_full():
            return True
    return False

def halt_on_enospc(source_context: str, details: str = "", log=None):
    """
    Halts execution with a single, clear, standardized ENOSPC failure message.
    """
    msg_lines = [
        "======================================================================",
        f"🛑 CRITICAL ERROR: NO SPACE LEFT ON DEVICE (ENOSPC)",
        "======================================================================",
        f"Context  : {source_context}",
        f"Details  : {details}" if details else "",
        "----------------------------------------------------------------------",
        "Execution has been halted immediately to protect file and system integrity.",
        "",
        "RECOMMENDED RECOVERY ACTIONS (Manual Execution Only):",
        "  • Clear Pip Cache        : pip cache purge",
        "  • Clear NPM Cache        : npm cache clean --force",
        "  • Purge User Temp Files  : rm -rf /tmp/pip-* /tmp/npm-* ~/.cache/*",
        "  • Prune Docker Images    : docker system prune -f",
        "",
        "ℹ️  NOTE: The system will NEVER run these cleanup commands automatically.",
        "======================================================================"
    ]
    formatted = "\n".join(l for l in msg_lines if l != "")
    if log:
        log.error("\n" + formatted)
    else:
        print(formatted, file=sys.stderr)
        
    if "unittest" not in sys.modules:
        sys.exit(28)
    else:
        raise OSError(28, "No space left on device (Simulated Interception)")

def verify_prephase_disk_space(phase_name: str, min_mb: int = REQUIRED_FREE_SPACE_MB, log=None) -> bool:
    """
    Pre-phase safeguard: Verifies that every filesystem the run writes to has at least min_mb (default 1024 MB).
    If free space is insufficient, halts execution BEFORE the phase starts,
    names the filesystem, lists largest consumers, and prints manual remediation commands.
    """
    if is_dry_run():
        if log:
            log.info(f"🔍 [DRY-RUN] Pre-phase disk space verification for '{phase_name}' (simulated pass).")
        return True
        
    filesystems = get_target_filesystems()
    insufficient = []
    
    for fs in filesystems:
        if fs["free_mb"] < min_mb:
            insufficient.append(fs)
            
    if not insufficient:
        if log:
            fs_summary = ", ".join(f"{fs['mount_point']}: {fs['free_mb']:,} MB free" for fs in filesystems)
            log.info(f"💾 [DISK SPACE OK] Pre-phase check passed for '{phase_name}' ({fs_summary})")
        return True
        
    # Halt on insufficient space
    banner_lines = [
        "======================================================================",
        f"🛑 INSUFFICIENT DISK SPACE: PRE-FLIGHT CHECK FAILED FOR '{phase_name.upper()}'",
        "======================================================================",
        f"Every filesystem written to must have at least {min_mb} MB available before execution.",
        "The run has stopped before starting this phase to prevent disk exhaustion.",
        "----------------------------------------------------------------------"
    ]
    
    for fs in insufficient:
        banner_lines.append(f"📁 Filesystem Mount Point : {fs['mount_point']} (targeting {fs['path']})")
        banner_lines.append(f"   Available Free Space   : {fs['free_mb']:,} MB (Required: {min_mb:,} MB)")
        banner_lines.append(f"   Total Partition Size   : {fs['total_mb']:,} MB")
        banner_lines.append("")
        
        largest = scan_largest_space_consumers(fs['mount_point'])
        if largest:
            banner_lines.append(f"   Largest space consumers discovered on {fs['mount_point']}:")
            for idx, (target_dir, size_str) in enumerate(largest, 1):
                banner_lines.append(f"     {idx}. {size_str:<12} - {target_dir}")
            banner_lines.append("")
            
    banner_lines.extend([
        "----------------------------------------------------------------------",
        "SHARED CACHES RECOVERY COMMANDS (Must be executed manually by user):"
    ])
    for cmd in get_shared_cache_remediation_commands():
        banner_lines.append(f"  • {cmd}")
        
    banner_lines.extend([
        "",
        "ℹ️  NOTE: The initialization program will NEVER execute these cleanup",
        "    commands automatically to protect your custom environment.",
        "======================================================================"
    ])
    
    banner = "\n".join(banner_lines)
    if log:
        log.error("\n" + banner)
    else:
        print(banner, file=sys.stderr)
        
    return False

def verify_target_dns(target: str, timeout: float = 8.0, retries: int = 2) -> bool:
    """
    Quick non-blocking pre-flight check to verify if a target URL or domain resolves via DNS.
    Immediately rejects non-existent hostnames (like typos) rather than wasting turn budgets.
    Local service keywords ('localhost', 'postgres', etc.) are always treated as resolvable.
    Thread-safe and non-mutating: avoids socket.setdefaulttimeout() to protect concurrent HTTP sessions.
    """
    import socket
    import time
    from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
    
    clean = target.lower().replace("https://", "").replace("http://", "").strip("/")
    domain = clean.split("/")[0]
    if not domain:
        return False
    if domain in ("localhost", "127.0.0.1", "postgres", "postgresql", "filesystem", "files", "redmine", "bugzilla"):
        return True
    if "." not in domain:
        return True

    def _resolve():
        for attempt in range(max(1, retries)):
            try:
                socket.getaddrinfo(domain, 443, socket.AF_UNSPEC, socket.SOCK_STREAM)
                return True
            except Exception:
                try:
                    socket.getaddrinfo(domain, 80, socket.AF_UNSPEC, socket.SOCK_STREAM)
                    return True
                except Exception:
                    if attempt < retries - 1:
                        time.sleep(0.5)
                        continue
        return False

    try:
        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(_resolve)
            return future.result(timeout=timeout)
    except (FutureTimeout, Exception):
        return False
