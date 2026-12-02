"""Connect your own signed-in Windows WeChat to the portable archive."""
from argparse import ArgumentParser
import base64
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
from urllib.request import Request, urlopen

from keymap import database_files, verified_map, write_exclusive

VERSION = "v0.2.6"
BINARY = "wechat-cli-win32-x64.exe"
PROVIDER_URL = f"https://github.com/TheRaptors/wechat-cli/releases/download/{VERSION}/{BINARY}"
PROVIDER_DIGEST = "81981b382a24f4f2bdea03ccf7ee4313039b318b65c02f684c83f8cfabd7bf79"
PROVIDER_SIZE = 12_357_499
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32/WindowsPowerShell/v1.0/powershell.exe"


def ps_command(source):
    encoded = base64.b64encode(source.encode("utf-16le")).decode()
    return [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def ps_literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def windows_environment():
    if os.name != "nt":
        raise ValueError("This command runs on Windows; use the Mac skill on Apple Silicon")
    source = """$ProgressPreference='SilentlyContinue'
[Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
$ErrorActionPreference='Stop'
$id=[Security.Principal.WindowsIdentity]::GetCurrent()
$pr=[Security.Principal.WindowsPrincipal]::new($id)
$clients=@(Get-CimInstance Win32_Process -Filter "Name='Weixin.exe' OR Name='WeChat.exe'" | ForEach-Object {
  $owner=Invoke-CimMethod -InputObject $_ -MethodName GetOwnerSid -ErrorAction SilentlyContinue
  $signed=$false
  if ($_.ExecutablePath -and $owner.Sid -eq $id.User.Value) {
    $sig=Get-AuthenticodeSignature -LiteralPath $_.ExecutablePath
    $signed=($sig.Status -eq 'Valid' -and $sig.SignerCertificate.Subject -match 'Tencent')
  }
  [pscustomobject]@{same_user=($owner.Sid -eq $id.User.Value);signed=$signed}
})
[pscustomobject]@{
  sid=$id.User.Value
  administrator=$pr.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
  session=[Diagnostics.Process]::GetCurrentProcess().SessionId
  documents=[Environment]::GetFolderPath('MyDocuments')
  clients=$clients
} | ConvertTo-Json -Compress -Depth 4
"""
    run = subprocess.run(ps_command(source), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         timeout=30, check=False)
    if run.returncode:
        raise ValueError("Could not verify WeChat process ownership and publisher")
    return json.loads(run.stdout.decode("utf-8-sig"))


def validate_architecture():
    if platform.machine().lower() not in ("amd64", "x86_64"):
        raise ValueError("The bundled provider profile requires Windows x64")


def discovery(env):
    places = [Path.home() / "Documents"]
    if env["documents"]:
        places.append(Path(env["documents"]))
    if os.environ.get("APPDATA"):
        configs = Path(os.environ["APPDATA"]) / "Tencent/xwechat/config"
        for item in configs.glob("*.ini"):
            if not item.is_file() or item.stat().st_size > 4096:
                continue
            for encoding in ("utf-8-sig", "gbk"):
                try:
                    value = item.read_text(encoding=encoding).strip()
                except (OSError, UnicodeError):
                    continue
                if value and not any(ch in value for ch in "\r\n\x00"):
                    candidate = Path(value)
                    if candidate.is_absolute() and candidate.is_dir():
                        places.append(candidate)
                break
    roots = set()
    for parent in places:
        for base in (parent, parent / "xwechat_files"):
            for item in [base / "db_storage", *base.glob("*/db_storage")]:
                if item.is_dir() and (item / "message").is_dir():
                    roots.add(item.resolve())
    return sorted(roots)


def config_paths(path):
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(data, dict) or not isinstance(data.get("db_dir"), str):
        raise ValueError("Invalid db_dir in config")
    root, files = database_files(path.parent / Path(data["db_dir"]))
    keys = path.parent / Path(data.get("keys_file") or "all_keys.json")
    return root, files, keys


def reusable(config, selected):
    try:
        root, files, keys = config_paths(config)
        if root != selected:
            return None
        records, rejected = verified_map(root, files, keys)
        if len(records) == len(files) and not rejected:
            return records
    except (OSError, ValueError, TypeError):
        pass
    return None


def private_dir(parent, prefix, sid):
    parent.mkdir(parents=True, exist_ok=True)
    path = Path(tempfile.mkdtemp(prefix=prefix, dir=parent))
    result = subprocess.run(
        [str(Path(os.environ["SystemRoot"]) / "System32/icacls.exe"), str(path),
         "/inheritance:r", "/grant:r", f"*{sid}:(OI)(CI)F"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=15
    )
    if result.returncode:
        path.rmdir()
        raise ValueError("Could not create private capture directory")
    return path


def provider(state, sid, local_file=None):
    validate_architecture()
    path = state / VERSION / BINARY
    if path.is_file():
        if path.stat().st_size != PROVIDER_SIZE or hashlib.sha256(path.read_bytes()).hexdigest() != PROVIDER_DIGEST:
            raise ValueError("Cached provider digest differs from the pinned release")
        return path
    # Atomic publication after verifying length and digest. Never execute a partial download.
    if local_file:
        with local_file.expanduser().open("rb") as response:
            data = response.read(PROVIDER_SIZE + 1)
    else:
        request = Request(PROVIDER_URL, headers={"User-Agent": "wechat-key-windows"})
        with urlopen(request, timeout=20) as response:
            data = response.read(PROVIDER_SIZE + 1)
    if len(data) != PROVIDER_SIZE or hashlib.sha256(data).hexdigest() != PROVIDER_DIGEST:
        raise ValueError("Downloaded provider did not match the pinned release")
    path.parent.mkdir(parents=True, exist_ok=True)
    temp_dir = private_dir(state, ".download-", sid)
    tmp = temp_dir / BINARY
    try:
        tmp.write_bytes(data)
        try:
            os.link(tmp, path)
        except FileExistsError:
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest() != PROVIDER_DIGEST:
                raise ValueError("Concurrent provider installation did not match the pinned release")
    finally:
        tmp.unlink(missing_ok=True)
        temp_dir.rmdir()
    return path


def run_provider(exe, source, stage):
    env = dict(os.environ, USERPROFILE=str(stage), PYTHONIOENCODING="utf-8")
    run = subprocess.run([str(exe), "init", "--db-dir", str(source)], cwd=stage, env=env,
                         stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                         timeout=100)
    # The provider can print raw keys. Never log or forward its output.
    decoded = [run.stdout.decode(encoding, errors="replace") for encoding in ("utf-8", "gbk")]
    denied = any("无法打开进程" in text or "access is denied" in text.casefold() for text in decoded)
    return run.returncode, denied


def elevated_provider(exe, source, stage, env):
    # UAC applies only to this hash-verified provider and the selected local account.
    # The child checks the Windows user SID, so alternate admin credentials cannot be used.
    child = f"""
$ProgressPreference='SilentlyContinue'
$ErrorActionPreference='Stop'
if ([Security.Principal.WindowsIdentity]::GetCurrent().User.Value -ne {ps_literal(env['sid'])}) {{ exit 33 }}
$exe={ps_literal(exe)}
if ((Get-FileHash -Algorithm SHA256 -LiteralPath $exe).Hash.ToLowerInvariant() -ne {ps_literal(PROVIDER_DIGEST)}) {{ exit 36 }}
$env:USERPROFILE={ps_literal(stage)}
$env:PYTHONIOENCODING='utf-8'
Set-Location -LiteralPath {ps_literal(stage)}
& $exe init --db-dir {ps_literal(source)} 2>&1 | Out-Null
exit $LASTEXITCODE
"""
    encoded = ps_command(child)[-1]
    parent = f"""
$ProgressPreference='SilentlyContinue'
try {{
  $proc=Start-Process -FilePath {ps_literal(POWERSHELL)} -Verb RunAs -PassThru -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand','{encoded}')
}} catch {{ exit 34 }}
if (-not $proc.WaitForExit(110000)) {{ exit 35 }}
exit $proc.ExitCode
"""
    return subprocess.run(ps_command(parent), stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL, timeout=135).returncode


def choose_root(args, env):
    if args.db_root:
        root, _ = database_files(args.db_root)
        return [root]
    if args.config:
        root, _, _ = config_paths(args.config.expanduser().resolve(strict=True))
        return [root]
    return discovery(env)


def import_archive(config, args):
    script = args.agent_script or Path(__file__).resolve().parents[2] / "wechat-agent/scripts/wechat_agent.py"
    script = script.expanduser()
    if not script.is_file():
        return {"ok": False, "status": "archive_entry_missing", "config": str(config)}
    cmd = [sys.executable, str(script.resolve())]
    if args.archive_home:
        cmd += ["--home", str(args.archive_home)]
    call = subprocess.run(cmd + ["sync", "--wx-config", str(config)], capture_output=True, timeout=600)
    if call.returncode:
        return {"ok": False, "status": "archive_sync_failed", "config": str(config)}
    verify = subprocess.run(cmd + ["check"], capture_output=True, timeout=120)
    if verify.returncode:
        return {"ok": False, "status": "archive_verification_failed", "config": str(config)}
    checked = json.loads(verify.stdout)
    if not checked.get("ok") or not checked.get("messages"):
        return {"ok": False, "status": "archive_verification_failed", "config": str(config)}
    return {"ok": True, "status": "archive_ready", "messages": checked["messages"],
            "inbox_items": checked.get("inbox_items"), "config": str(config)}


def onboard(args, env, state):
    candidates = choose_root(args, env)
    if len(candidates) != 1:
        return {"ok": False, "status": "choose_account" if candidates else "no_account_found",
                "candidates": [str(p) for p in candidates]}
    root, files = database_files(candidates[0])
    existing = ([args.config.expanduser()] if args.config else
                [*sorted(state.glob("keys-*/config.json"), key=lambda p: p.stat().st_mtime, reverse=True),
                 Path.home() / ".wechat-cli/config.json", Path.home() / ".wx-cli/config.json"])
    reuse = next(((path, records) for path in existing if (records := reusable(path, root))), None)
    from_capture = reuse is None
    stages = []
    keep_stages = False
    try:
        if from_capture:
            if not env["clients"]:
                return {"ok": False, "status": "wechat_not_running"}
            if not all(x["same_user"] and x["signed"] for x in env["clients"]):
                return {"ok": False, "status": "wechat_process_not_verified"}
            exe = provider(state, env["sid"], args.provider_file)
            stage = private_dir(state, ".provider-", env["sid"])
            stages.append(stage)
            rc, denied = run_provider(exe, root, stage)
            if rc and denied and not env["administrator"]:
                if not args.request_uac or not env["session"]:
                    return {"ok": False, "status": "needs_elevation"}
                stage = private_dir(state, ".provider-", env["sid"])
                stages.append(stage)
                rc = elevated_provider(exe, root, stage, env)
                if rc in (33, 34, 35):
                    keep_stages = rc == 35
                    return {"ok": False, "status": {33: "alternate_user_rejected",
                            34: "uac_not_approved", 35: "uac_wait_timeout"}[rc]}
            config = stage / ".wechat-cli/config.json"
            if rc or not config.is_file():
                return {"ok": False, "status": "capture_failed"}
            # Re-enumerate after capture because WeChat can create a new shard.
            root, files = database_files(root)
            record = reusable(config, root)
            if not record:
                return {"ok": False, "status": "key_coverage_incomplete", "databases": len(files)}
        else:
            config, record = reuse

        # Keep one private bundle per successful capture. Common replays reuse it.
        if not (config.parent.parent == state and config.parent.name.startswith("keys-")):
            result_dir = private_dir(state, "keys-", env["sid"])
            write_exclusive(result_dir / "all_keys.json", record)
            config = result_dir / "config.json"
            write_exclusive(config, {"db_dir": str(root), "keys_file": "all_keys.json"})
            if not reusable(config, root):
                return {"ok": False, "status": "key_readback_failed"}
    except subprocess.TimeoutExpired:
        keep_stages = True
        raise
    finally:
        if not keep_stages:
            for stage in stages:
                shutil.rmtree(stage, ignore_errors=True)
    result = ({"ok": True, "status": "keys_ready", "config": str(config)}
              if args.keys_only else import_archive(config, args))
    return {**result, "databases": len(files), "reused_keys": not from_capture}


def main():
    parser = ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor")
    install = sub.add_parser("install-provider")
    install.add_argument("--provider-file", type=Path)
    cmd = sub.add_parser("onboard")
    cmd.add_argument("--db-root", type=Path)
    cmd.add_argument("--config", type=Path)
    cmd.add_argument("--provider-file", type=Path)
    cmd.add_argument("--request-uac", action="store_true")
    cmd.add_argument("--keys-only", action="store_true")
    cmd.add_argument("--agent-script", type=Path)
    cmd.add_argument("--archive-home", type=Path)
    args = parser.parse_args()
    try:
        env = windows_environment()
        state = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "WeChatAgentKeys"
        if args.command == "doctor":
            result = {"ok": True, "platform": "windows", "architecture": platform.machine(),
                      "administrator": env["administrator"], "interactive": bool(env["session"]),
                      "wechat_clients": len(env["clients"]),
                      "candidate_count": len(discovery(env))}
        elif args.command == "install-provider":
            result = {"ok": True, "provider": VERSION, "binary": str(provider(state, env["sid"], args.provider_file))}
        else:
            result = onboard(args, env, state)
    except subprocess.TimeoutExpired:
        result = {"ok": False, "status": "timeout"}
    except (OSError, ValueError, TypeError, KeyError) as exc:
        result = {"ok": False, "status": "preflight_failed", "error": str(exc)}
    print(json.dumps(result, ensure_ascii=True))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
