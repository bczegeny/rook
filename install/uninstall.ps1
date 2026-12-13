param([Alias('-dry-run')][switch]$DryRun, [Alias('-keep-data')][switch]$KeepData, [Alias('-prefix')][string]$Prefix)
$ErrorActionPreference = 'Stop'
$dataHome = if ($env:XDG_DATA_HOME) { $env:XDG_DATA_HOME } else { "$HOME\.local\share" }
$data = Join-Path $dataHome 'rook'
$manifest = "$data\install-manifest.json"
if (!(Test-Path -LiteralPath $manifest)) { Write-Host 'No Windows installation found.'; return }
if (!$Prefix) { $Prefix = "$data\live" }
$Prefix = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
$state = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
if ($state.version -ne 1 -or $state.prefix -ne $Prefix) { throw "Check the installation path in $manifest." }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$DryRun -and $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Run the uninstaller from a normal PowerShell window.'
}
$python = "$data\venv\Scripts\python.exe"
$helper = "$data\rook-helper.exe"
$running = Get-Process -Name rook-helper -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $helper }
if ($running -and $helper -in $state.created) {
    Write-Host 'Stop Rook through its private inbox.'
    if (!$DryRun) {
        Push-Location -LiteralPath "$Prefix\desktop"
        try {
            & $python -c "import relay, sys; sys.exit(0 if (relay.ask_rook('stop', wait=10) or {}).get('ok') else 1)"
            if ($LASTEXITCODE) { throw 'Rook did not acknowledge the stop request. Close Rook and retry.' }
        } finally { Pop-Location }
        foreach ($process in $running) {
            if (!$process.WaitForExit(30000)) { throw 'Rook is still running. Retry after it closes.' }
        }
    }
}
$key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
if ($state.run -and (Get-ItemProperty -LiteralPath $key -Name Rook -ErrorAction SilentlyContinue).Rook -eq $state.run) {
    Write-Host 'Remove the Rook login entry.'
    if (!$DryRun) { Remove-ItemProperty -LiteralPath $key -Name Rook }
}
if ($state.task) {
    $name = "Rook daily restart $($identity.User.Value)"
    $task = Get-ScheduledTask -TaskName $name -TaskPath '\' -ErrorAction SilentlyContinue
    if ($task -and $task.Actions.Count -eq 1 -and $task.Actions.Execute -eq $python -and $task.Actions.Arguments -eq $state.task) {
        Write-Host 'Remove the daily restart task.'
        if (!$DryRun) { Unregister-ScheduledTask -TaskName $name -TaskPath '\' -Confirm:$false }
    }
}

# Run outside both environments so Windows can release their executables.
@'
import hashlib, json, os, shutil, stat, subprocess, sys
from pathlib import Path

data, live = map(Path, sys.argv[1:3])
dry, keep = [value == 'True' for value in sys.argv[3:]]
manifest = data / 'install-manifest.json'
state = json.loads(manifest.read_text(encoding='utf-8-sig'))
owned = set(map(Path, state['created']))


def check(path):
    for part in (*reversed(path.parents), path):
        if part.exists() and part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            sys.exit(f'Refusing redirected path {part}.')


def remove(path, tree=False):
    check(path)
    print('Would remove' if dry else 'Removing', path)
    if dry:
        return
    if tree:
        shutil.rmtree(path, onexc=retry_readonly)
    else:
        path.unlink()


def retry_readonly(func, path, exc):
    if not isinstance(exc, PermissionError):
        raise exc
    os.chmod(path, stat.S_IWRITE)
    func(path)


def matches(path, hashes):
    check(path)
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest() in hashes


check(manifest)
for name in ('rook-helper.exe', 'rook-helper.exe.new', 'rook-helper.exe.old'):
    path = data / name
    if path.exists() and (path in owned or (name.endswith('.old') and state.get('previous_helper'))):
        if matches(path, [state.get('helper'), state.get('previous_helper')]):
            remove(path)

for name in ('venv', 'voice-phonon'):
    folder = data / name
    if folder in owned and folder.exists():
        check(folder)
        names = sorted(str(p.relative_to(folder)) for p in folder.rglob('*') if '__pycache__' not in p.parts)
        if hashlib.sha256(json.dumps(names).encode()).hexdigest() == state.get('inventories', {}).get(name):
            remove(folder, tree=True)
        else:
            print('Keeping changed environment', folder)

recovery = data / 'recovery'
for path in (recovery / 'desk.py', recovery / 'recover.py'):
    if path in owned and path.exists():
        remove(path)

if not keep:
    cache = Path(os.getenv('XDG_CACHE_HOME') or Path.home() / '.cache')
    hub = Path(os.getenv('HF_HOME') or cache / 'huggingface') / 'hub'
    airtype = Path(os.environ['LOCALAPPDATA']) / 'airtype'
    roots = (airtype, hub / 'models--gradium--phonon-31m-en', hub / 'models--gradium--phonon-voices')
    for filename, sha in state['files'].items():
        path = Path(filename)
        if '..' not in path.parts and any(root in path.parents for root in roots) and path.is_file() and matches(path, [sha]):
            remove(path)
    for folder in sorted(owned, key=lambda p: len(p.parts), reverse=True):
        if '..' not in folder.parts and any(folder == root or root in folder.parents for root in (*roots, hub)):
            check(folder)
            if not dry and folder.is_dir() and not any(folder.iterdir()):
                folder.rmdir()
if recovery in owned and recovery.exists() and not dry and not any(recovery.iterdir()):
    recovery.rmdir()

if live in owned and live.exists():
    check(live)
    def git(*args):
        return subprocess.check_output(['git', '-C', live, *args], text=True).strip()
    status = git('status', '--porcelain', '--ignored', '--untracked-files=all')
    changed = [line for line in status.splitlines() if not (line.startswith('!! ') and '/__pycache__/' in line and line.endswith('.pyc'))]
    if (changed or git('rev-parse', 'HEAD') != state.get('commit') or git('stash', 'list')
            or len(git('branch', '--list').splitlines()) > 1):
        print('Keeping the changed checkout', live)
    else:
        remove(live, tree=True)
remove(manifest)
'@ | & uv.exe run --offline --no-project --python 3.12.14 - $data $Prefix "$DryRun" "$KeepData"
if ($LASTEXITCODE) { throw 'Removal stopped. Check the error above and retry.' }
Write-Host 'Rook keeps your settings, notes and logs.'
