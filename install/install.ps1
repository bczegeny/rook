# Use a normal PowerShell window. Elevated CI runners can inspect the dry run.
param(
    [Alias('-dry-run')][switch]$DryRun,
    [Alias('-yes')][switch]$Yes,
    [Alias('-service')][ValidateSet('yes','no')][string]$Service,
    [Alias('-agent')][ValidateSet('claude','codex','pi')][string]$Agent,
    [Alias('-prefix')][string]$Prefix,
    [Alias('-source')][string]$Source,
    [Alias('-helper-path')][string]$HelperPath,
    [Alias('-build-helper')][switch]$BuildHelper,
    [Alias('-upgrade')][switch]$Upgrade
)
$ErrorActionPreference = 'Stop'
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -or
    [Environment]::OSVersion.Version.Build -lt 19041) { throw 'Use 64-bit PowerShell on Windows 10 version 2004 or later.' }
$identity = [Security.Principal.WindowsIdentity]::GetCurrent()
$principal = [Security.Principal.WindowsPrincipal]::new($identity)
if (!$DryRun -and $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)) {
    throw 'Close the Administrator window. Run the installer in a normal PowerShell window.'
}
if ($BuildHelper -and $HelperPath) { throw 'Choose either -HelperPath or -BuildHelper.' }
$dataHome = if ($env:XDG_DATA_HOME) { $env:XDG_DATA_HOME } else { "$HOME\.local\share" }
$data = Join-Path $dataHome 'rook'
if (!$Prefix) { $Prefix = "$data\live" }
$Prefix = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Prefix)
if ($Source) { $Source = (Resolve-Path -LiteralPath $Source).Path }
if ($HelperPath) { $HelperPath = (Resolve-Path -LiteralPath $HelperPath).Path }
$manifest = "$data\install-manifest.json"
$python = "$data\venv\Scripts\python.exe"
$helper = "$data\rook-helper.exe"
$relay = "$Prefix\desktop\relay.py"

$missing = @()
$git = Get-Command git.exe -ErrorAction SilentlyContinue
if (!$git -or !((Get-Command sh.exe -ErrorAction SilentlyContinue) -or
    (Test-Path -LiteralPath "$(Split-Path (Split-Path $git.Source))\bin\sh.exe"))) {
    $missing += 'Git for Windows with sh.exe. Run winget install Git.Git'
}
$client = 'Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}'
$runtime = 'HKLM:\SOFTWARE\WOW6432Node','HKCU:\SOFTWARE','HKCU:\SOFTWARE\WOW6432Node' | ForEach-Object {
    (Get-ItemProperty -LiteralPath "$_\$client" -Name pv -ErrorAction SilentlyContinue).pv
} | Where-Object { ($_ -as [version]) -gt [version]'0.0.0.0' }
if (!$runtime) { $missing += 'WebView2 Evergreen. Run winget install Microsoft.EdgeWebView2Runtime' }
if (!(Get-Command uv.exe -ErrorAction SilentlyContinue)) { $missing += 'Run winget install astral-sh.uv' }
if (!(Get-Command ffmpeg.exe -ErrorAction SilentlyContinue)) { $missing += 'Run winget install Gyan.FFmpeg' }
$explicitAgent = [bool]$Agent
$agents = if ($Agent) { $Agent } else { 'claude','codex','pi' }
$selectedAgent = $agents | Where-Object { Get-Command $_ -CommandType Application -ErrorAction SilentlyContinue } | Select-Object -First 1
if (!$selectedAgent) { $missing += "Install and sign in to one of these CLIs on PATH: $($agents -join ', ')." }
if ($BuildHelper -and !(Get-Command cargo.exe -ErrorAction SilentlyContinue)) { $missing += 'Install Rust with the MSVC toolchain.' }
if ($Upgrade -and !(Test-Path -LiteralPath $manifest)) { throw "No installation found at $manifest. Omit -Upgrade for a first install." }
Write-Host "Rook checkout: $Prefix. Python 3.12.14 environments: $data. Agent: $selectedAgent."
if ($DryRun) {
    $missing | ForEach-Object { Write-Warning $_ }
    Write-Host 'Dry run. No changes made.'
    return
}
if ($missing) { throw ($missing -join [Environment]::NewLine) }
if (!$Yes -and (Read-Host 'Install Rook and its speech models (about 1 GB)? [y/N]') -notin 'y','yes') { return }

# Use the pinned interpreter for atomic file replacement and ZIP inspection on both PowerShell 5 and 7.
$running = Get-Process -Name rook-helper -ErrorAction SilentlyContinue | Where-Object { $_.Path -eq $helper }
$options = @($data,$Prefix,$selectedAgent,"$explicitAgent","$BuildHelper","$([bool]$running)")
$options += if ($Source) { $Source } else { '-' }
$options += if ($HelperPath) { $HelperPath } else { '-' }
@'
import hashlib, json, os, shutil, stat, subprocess, sys, tempfile, urllib.error, urllib.request, zipfile
from pathlib import Path

data, live = map(Path, sys.argv[1:3])
agent, explicit, build, running, source, local = sys.argv[3:]
repo = os.getenv('ROOK_REPO') or 'topmass/rook'
ref = os.getenv('ROOK_REF') or 'main'
manifest = data / 'install-manifest.json'
helper = data / 'rook-helper.exe'
python = data / 'venv/Scripts/python.exe'
voice = data / 'voice-phonon/Scripts/python.exe'
ua = 'Rook-Installer/1.0'


def check(path):
    for part in (*reversed(path.parents), path):
        try:
            if part.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                sys.exit(f'Refusing redirected path {part}')
        except FileNotFoundError:
            pass


check(manifest)
check(live)
data.mkdir(parents=True, exist_ok=True)
state = {'version': 1, 'prefix': str(live), 'created': [], 'files': {}, 'run': '', 'task': ''}
if manifest.exists():
    state = json.loads(manifest.read_text(encoding='utf-8-sig'))
    if state['version'] != 1 or Path(state['prefix']) != live:
        sys.exit(f'Check the existing installation in {manifest}.')


def save():
    with tempfile.NamedTemporaryFile(dir=data, mode='w', encoding='utf-8', delete=False) as out:
        json.dump(state, out, indent=2)
    os.replace(out.name, manifest)


def claim(path):
    if str(path) not in state['created']:
        state['created'].append(str(path))
        save()


def owned(path):
    check(path)
    if path.exists() and str(path) not in state['created']:
        sys.exit(f'The installer does not own {path}. Move it aside before you retry.')


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def run(*args, **kw):
    subprocess.run(args, check=True, **kw)


def git(*args):
    return subprocess.check_output(['git', '-C', live, *args], text=True).strip()


def download(url, dest):
    with urllib.request.urlopen(urllib.request.Request(url, headers={'User-Agent': ua}), timeout=90) as response:
        with dest.open('wb') as out:
            shutil.copyfileobj(response, out)


for path in (live, data / 'venv', data / 'voice-phonon', data / 'recovery', helper,
             helper.with_suffix('.exe.new')):
    owned(path)
for path in (helper, helper.with_suffix('.exe.new')):
    if path.exists() and digest(path) not in (state.get('helper'), state.get('previous_helper')):
        sys.exit(f'The installed helper changed. Check {path} before updating.')


def inventory(folder):
    names = sorted(str(p.relative_to(folder)) for p in folder.rglob('*') if '__pycache__' not in p.parts)
    return hashlib.sha256(json.dumps(names).encode()).hexdigest()


with tempfile.TemporaryDirectory(dir=data) as work:
    stage = Path(work)
    if not live.exists():
        live.parent.mkdir(parents=True, exist_ok=True)
        remote = ['--branch', ref, '--', f'https://github.com/{repo}.git'] if source == '-' else ['--no-local', '--', source]
        run('git', 'clone', '--depth', '1', *remote, stage / 'live')
        (stage / 'live').rename(live)
        claim(live)
    elif source == '-' or Path(source) != live:
        if git('status', '--porcelain'):
            sys.exit(f'Save your changes in {live} before updating.')
        remote = f'https://github.com/{repo}.git' if os.getenv('ROOK_REPO') else 'origin'
        branch = os.getenv('ROOK_REF') or git('branch', '--show-current') or ref
        git('fetch', '--', remote if source == '-' else source, branch if source == '-' else 'HEAD')
        git('merge-base', '--is-ancestor', 'HEAD', 'FETCH_HEAD')
        git('merge', '--ff-only', 'FETCH_HEAD')
    elif git('rev-parse', 'HEAD') != state.get('commit'):
        sys.exit('The live checkout has a local commit. Use a separate source directory.')
    state['commit'] = git('rev-parse', 'HEAD')
    save()

    for exe, kind in ((python, 'rook'), (voice, 'voice')):
        folder = exe.parents[1]
        inventories = state.setdefault('inventories', {})
        if folder.exists() and folder.name in inventories and inventories[folder.name] != inventory(folder):
            sys.exit(f'The contents of {folder} changed. Move the environment aside before updating.')
        if not folder.exists():
            run('uv', 'venv', '--python', '3.12.14', '--relocatable', stage / kind)
            (stage / kind).rename(folder)
            claim(folder)
        # Both environments link the same NumPy wheel from uv's cache.
        try:
            run('uv', 'pip', 'install', '--python', exe, '--require-hashes', '--only-binary', ':all:',
                '--link-mode', 'hardlink', '-r', live / f'install/requirements-{kind}-windows.txt')
            if exe == python:
                run('uv', 'pip', 'install', '--python', python, '--no-deps',
                    'airtype @ git+https://github.com/topmass/airtype-for-omarchy@fe4815a480e40a68b220dadc8b23d61dbd4c3340')
        finally:
            inventories[folder.name] = inventory(folder)
            save()

    sys.path[:0] = [str(live / 'desktop'), str(data / 'venv/Lib/site-packages')]
    import desk, settings
    if not (data / 'recovery').exists():
        desk.ensure_dir(data / 'recovery')
        claim(data / 'recovery')
    for src, dest in [('deploy.py', 'recover.py'), ('desk.py', 'desk.py')]:
        target = data / 'recovery' / dest
        owned(target)
        shutil.copyfile(live / 'desktop' / src, stage / dest)
        os.replace(stage / dest, target)
        claim(target)
    saved, previous = settings.read_settings(strict=True)
    if 'agent' not in saved or explicit == 'True':
        if not saved:
            saved.update(voice_engine='small', voice='Miles', voice_medium='sound-engineer',
                         voice_pace=-0.2, recogniser_model='en')
        saved['agent'] = agent
        settings.write_settings(saved, previous)

    def install_model(path, expected, fetch):
        check(path)
        if path.exists():
            if digest(path) != expected:
                sys.exit(f'Unexpected SHA-256 for {path}. Move the file aside and retry.')
            return
        temp = stage / 'model.tmp'
        fetch(temp)
        if digest(temp) != expected:
            sys.exit(f'Invalid SHA-256 for {path.name}.')
        missing = []
        for folder in path.parents:
            if folder.exists():
                break
            missing.append(folder)
        path.parent.mkdir(parents=True, exist_ok=True)
        for folder in reversed(missing):
            claim(folder)
        shutil.move(temp, path)
        state['files'][str(path)] = expected
        save()

    hub = Path(os.getenv('HF_HOME') or desk.cache_dir() / 'huggingface') / 'hub'
    model_rev = '92741c5b07d085ff840e26fea8ce43110b87852f'
    voices_rev = 'da6c9ec0d47be8df5c87c730a3aa97187f3229c3'
    for name, rev, hashes in [('phonon-31m-en', model_rev, {
        'config.json': 'b5d0f88353638370d94035b7d73d7d6577c0554d78f8d7ecfd40490aae39ae85',
        'model.q8.gguf': 'a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae',
        'tokenizer.json': '691a00068fa7b989f2f3e5ae5daa2d1a5bb319f2d5360deafcfb19a8bb6e7936',
        'default-voice.safetensors': 'dc537478eaadc1a5257fcda2e3501ab81e14c111a5d95a5838f350db2afd0f1a',
    }), ('phonon-voices', voices_rev, {
        'voices.jsonl': '874f34998ce581b94f2b8912aa015639f52b5fd62eba3ba11e1b64dcaed7d802',
        'voices/d9XCyhjo4JhkHF1d.safetensors': 'eab20e4f159b48cfbc01b1885804e24f681f80e7a64f909182763a4e3361bee8',
    })]:
        for filename, sha in hashes.items():
            path = hub / f'models--gradium--{name}' / 'snapshots' / rev / filename
            url = f'https://huggingface.co/gradium/{name}/resolve/{rev}/{filename}'
            install_model(path, sha, lambda temp: download(url, temp))

    airtype = Path(os.environ['LOCALAPPDATA']) / 'airtype'
    check(airtype)
    if not airtype.exists():
        airtype.mkdir()
        claim(airtype)
    if not (airtype / 'Cache').exists():
        (airtype / 'Cache').mkdir()
        claim(airtype / 'Cache')
    from airtype.asr import default_model_dir, ensure_model_download
    from airtype.registry import MODEL_REGISTRY
    spec = MODEL_REGISTRY['parakeet-unified-en-0.6b-int8']
    asr = default_model_dir(spec)

    def fetch_asr(temp):
        if not asr.is_relative_to(airtype):
            sys.exit(f'Install Parakeet in your custom AirType folder first: {asr}')
        urllib.request.install_opener(opener)
        directory = ensure_model_download(spec, model_dir=stage / spec.dir_name)
        shutil.copyfile(directory / filename, temp)

    opener = urllib.request.build_opener()
    opener.addheaders = [('User-Agent', ua)]
    for filename, sha in {
        'encoder.int8.onnx': '6716910b7a0833997fec7a410494c995d70124001a0e9b66d6370d6aced577e0',
        'decoder.int8.onnx': 'a5e223392c90e75f8144cdb5eb95af7625db389e39edef2bd1a9c872b3298fe6',
        'joiner.int8.onnx': '869f43f7d24595c55581ad3bf249a935fb8a71389fbdaa7504b9f46f93140f8a',
        'tokens.txt': 'dc0b4584ab2e4ddbf888425c076c61b736e7356a015250db7d307e6f1a8188ff',
    }.items():
        install_model(asr / filename, sha, fetch_asr)
    run(python, '-c', 'import airtype.pipeline, onnxruntime, sherpa_onnx, sounddevice, soundfile')
    # The speech check synthesizes a sentence offline and transcribes it with Parakeet.
    desk.ensure_dir(desk.runtime_dir())
    run(python, live / 'desktop/relay.py', 'verify', '--only', 'models,speech')

    version = '0.1.0'
    archive = f'rook-helper-{version}-x86_64-pc-windows-msvc.zip'
    release = f'https://github.com/{repo}/releases/download/particles-v{version}'
    binary = Path(local) if local != '-' else None
    if not binary and build != 'True':
        try:
            download(f'{release}/SHA256SUMS.txt', stage / 'SHA256SUMS.txt')
            download(f'{release}/{archive}', stage / archive)
            binary = stage / archive
        except urllib.error.URLError as error:
            print(f'Windows helper unavailable: {error}', file=sys.stderr)
    if binary and binary.suffix.lower() not in ('.exe', '.zip'):
        sys.exit('Use -HelperPath with a local executable or a release ZIP.')
    if binary and binary.suffix.lower() == '.zip':
        sums = binary.with_name('SHA256SUMS.txt').read_text(encoding='utf-8-sig')
        entries = [line.split() for line in sums.splitlines() if line.split()[1:] == [binary.name]]
        if entries != [[digest(binary), binary.name]]:
            sys.exit(f'Invalid or missing release checksum for {binary.name}.')
        with zipfile.ZipFile(binary) as package:
            binary = Path(package.extract('rook-helper.exe', stage))
    if not binary and (build == 'True' or shutil.which('cargo')):
        run('cargo', 'build', '--locked', '--release', '--manifest-path', live / 'windows/rook-helper/Cargo.toml',
            '--target-dir', stage / 'target')
        binary = stage / 'target/release/rook-helper.exe'
    if binary:
        target = helper.with_suffix('.exe.new') if running == 'True' else helper
        old = helper.with_suffix('.exe.old')
        check(old)
        if old.exists():
            if digest(old) != state.get('previous_helper'):
                sys.exit(f'Refusing to replace {old}.')
            old.unlink()
        if target == helper:
            helper.with_suffix('.exe.new').unlink(missing_ok=True)
        if target != helper and helper.exists():
            state['previous_helper'] = digest(helper)
        shutil.copyfile(binary, stage / 'verified.exe')
        os.replace(stage / 'verified.exe', target)
        state['helper'] = digest(target)
        claim(target)
        save()
    elif not helper.exists():
        print('This preview has no native launcher. WebGL can render the browser view only. '
              'Use -HelperPath or -BuildHelper for desktop startup and talk keys.', file=sys.stderr)
'@ | & uv.exe run --no-project --python 3.12.14 - @options
if ($LASTEXITCODE) { throw "Rook installation failed with exit code $LASTEXITCODE." }

$state = Get-Content -LiteralPath $manifest -Raw -Encoding UTF8 | ConvertFrom-Json
if (!$Service) { $Service = if ($Upgrade -and !$state.run) { 'no' } else { 'yes' } }
function Save-Startup {
    $temp = "$manifest.$([guid]::NewGuid()).tmp"
    [IO.File]::WriteAllText($temp, ($state | ConvertTo-Json -Depth 6))
    [IO.File]::Replace($temp, $manifest, [System.Management.Automation.Language.NullString]::Value)
}

if (!(Test-Path -LiteralPath $helper)) { Write-Warning 'Rook needs the helper for login startup.'; return }
$launch = '--launch "{0}" "{1}\desktop\rook.py" --keys' -f $python,$Prefix
if ($Service -eq 'yes') {
    $key = 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run'
    $command = '"{0}" {1}' -f $helper,$launch
    $taskName = "Rook daily restart $($identity.User.Value)"
    $arguments = '"{0}" daily-restart' -f $relay
    $current = (Get-ItemProperty -LiteralPath $key -Name Rook -ErrorAction SilentlyContinue).Rook
    $task = Get-ScheduledTask -TaskName $taskName -TaskPath '\' -ErrorAction SilentlyContinue
    if ($null -ne $current -and (!$state.run -or $current -ne $state.run)) { throw 'The existing Rook login entry belongs to you.' }
    if ($task -and (!$state.task -or $task.Actions.Count -ne 1 -or $task.Actions.Execute -ne $python -or
        $task.Actions.Arguments -ne $state.task)) { throw 'The existing daily restart task belongs to you.' }
    if (!$task) {
        $action = New-ScheduledTaskAction -Execute $python -Argument $arguments
        $trigger = New-ScheduledTaskTrigger -Daily -At '04:30'
        $user = New-ScheduledTaskPrincipal -UserId $identity.Name -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Principal $user | Out-Null
        $state.task = $arguments
        Save-Startup
    }
    if ($null -eq $current) {
        if (!(Test-Path -LiteralPath $key)) { New-Item -Path $key | Out-Null }
        New-ItemProperty -LiteralPath $key -Name Rook -Value $command -PropertyType String | Out-Null
        $state.run = $command
        Save-Startup
    }
}
if ($running -and ($Upgrade -or (Test-Path -LiteralPath "$helper.new"))) {
    $reason = if (Test-Path -LiteralPath "$helper.new") { 'Windows helper upgrade' } else { 'Windows upgrade' }
    $restartArgs = @($relay, 'restart', '--reason', $reason)
    if ($Upgrade) { $restartArgs += @('--timeout', '1h') }
    & $python @restartArgs
    if ($LASTEXITCODE) { throw 'The update is installed. Retry relay.py restart when Rook is idle.' }
} elseif (!$running -and $Service -eq 'yes') {
    Start-Process -FilePath $helper -ArgumentList $launch -WorkingDirectory $Prefix
}
Write-Host "To check Rook, run & '$python' '$relay' verify"
