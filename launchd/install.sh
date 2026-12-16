#!/bin/sh
# Install or print Rook's macOS user LaunchAgent (~/Library/LaunchAgents/com.rook.companion.plist).
# The default Python host runs directly or through the Tier 2 app. The legacy signed helper is available via --host helper.
# Usage: launchd/install.sh [--print] [--daily] [--host python|helper] [--tier 1|2] [--reload] [--app PATH] [--python PATH] [--workspace PATH]
# With --print, prints the plist to stdout and changes nothing on disk.
# With --daily, the plist is <label>.daily instead: relay.py daily-restart at 04:30, as the Linux rook-daily.timer.
set -eu

here=$(cd "$(dirname "$0")/.." && pwd)
print_only=0
daily=0
reload=0
host="${ROOK_MAC_HOST:-python}"
tier="${ROOK_MAC_TIER:-1}"
app="${ROOK_APP:-$HOME/Applications/Rook.app}"
python_bin="${ROOK_PYTHON:-$here/.venv/bin/python}"
python_home="${ROOK_PYTHON_HOME:-}"
site_packages="${ROOK_SITE_PACKAGES:-}"
workspace="${ROOK_WORKSPACE:-$HOME/Work}"
label="${ROOK_LAUNCHD_LABEL:-com.rook.companion}"

while [ "$#" -gt 0 ]; do
	case "$1" in
		--print) print_only=1; shift ;;
		--daily) daily=1; shift ;;
		--host) host="$2"; shift 2 ;;
		--tier) tier="$2"; shift 2 ;;
		--reload) reload=1; shift ;;
		--app) app="$2"; shift 2 ;;
		--python) python_bin="$2"; shift 2 ;;
		--python-home) python_home="$2"; shift 2 ;;
		--site-packages) site_packages="$2"; shift 2 ;;
		--workspace) workspace="$2"; shift 2 ;;
		*) echo "Usage: $0 [--print] [--daily] [--host helper|python] [--tier 1|2] [--reload] [--app PATH] [--python PATH] [--python-home PATH] [--site-packages PATH] [--workspace PATH]" >&2; exit 2 ;;
	esac
done

case "$host" in helper|python) ;; *) echo "Use --host helper or --host python." >&2; exit 2 ;; esac
case "$tier" in 1|2) ;; *) echo "Use --tier 1 or --tier 2." >&2; exit 2 ;; esac
launch="		<string>${app}/Contents/MacOS/RookHelper</string>
		<string>--launch</string>
		<string>${python_bin}</string>"
environment="		<string>${HOME}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>"
tier2_env=""
if [ "$host" = python ]; then
	program="$python_bin"
	if [ "$tier" = 2 ]; then
		program="$app/Contents/MacOS/Rook"
		if [ -z "$python_home" ] && [ -x "$python_bin" ]; then
			python_home=$("$python_bin" -c 'import sys; print(sys.base_prefix)' 2>/dev/null || true)
		fi
		if [ -z "$site_packages" ] && [ -x "$python_bin" ]; then
			site_packages=$("$python_bin" -c 'import sysconfig; print(sysconfig.get_path("purelib"))' 2>/dev/null || true)
		fi
		if [ -n "$python_home" ]; then
			tier2_env="${tier2_env}
		<key>PYTHONHOME</key><string>${python_home}</string>"
		fi
		if [ -n "$site_packages" ]; then
			tier2_env="${tier2_env}
		<key>ROOK_SITE_PACKAGES</key><string>${site_packages}</string>"
		fi
	fi
	launch="		<string>$program</string>"
	environment="		<string>${HOME}/.local/bin:${HOME}/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin</string>
		<key>ROOK_MAC_HOST</key><string>python</string>
		<key>ROOK_MAC_TIER</key><string>$tier</string>"
fi

if [ "$daily" -eq 1 ]; then
	# launchd runs a missed time after the Mac wakes; daily-restart still waits until Rook is idle.
	plist=$(cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>${label}.daily</string>
	<key>ProgramArguments</key>
	<array>
		<string>${python_bin}</string>
		<string>${here}/desktop/relay.py</string>
		<string>daily-restart</string>
	</array>
	<key>WorkingDirectory</key>
	<string>${here}</string>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key>
${environment}
		<key>ROOK_LAUNCHD_LABEL</key>
		<string>${label}</string>
	</dict>
	<key>StartCalendarInterval</key>
	<dict>
		<key>Hour</key>
		<integer>4</integer>
		<key>Minute</key>
		<integer>30</integer>
	</dict>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>StandardOutPath</key>
	<string>${HOME}/Library/Logs/rook-daily.log</string>
	<key>StandardErrorPath</key>
	<string>${HOME}/Library/Logs/rook-daily.log</string>
</dict>
</plist>
EOF
)
	label="${label}.daily"
else
	plist=$(cat <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
	<key>Label</key>
	<string>${label}</string>
	<key>ProgramArguments</key>
	<array>
${launch}
		<string>${here}/desktop/rook.py</string>
		<string>--workspace</string>
		<string>${workspace}</string>
		<string>--keys</string>
	</array>
	<key>WorkingDirectory</key>
	<string>${here}</string>
	<key>EnvironmentVariables</key>
	<dict>
		<key>PATH</key>
${environment}${tier2_env}
		<key>PYTHONUNBUFFERED</key>
		<string>1</string>
		<key>ROOK_LAUNCHD_LABEL</key>
		<string>${label}</string>
	</dict>
	<key>RunAtLoad</key>
	<true/>
	<key>KeepAlive</key>
	<dict>
		<key>SuccessfulExit</key>
		<false/>
	</dict>
	<key>ThrottleInterval</key>
	<integer>5</integer>
	<key>LimitLoadToSessionType</key>
	<string>Aqua</string>
	<key>StandardOutPath</key>
	<string>${HOME}/Library/Logs/rook.out.log</string>
	<key>StandardErrorPath</key>
	<string>${HOME}/Library/Logs/rook.err.log</string>
</dict>
</plist>
EOF
)
fi

if [ "$print_only" -eq 1 ]; then
	printf '%s\n' "$plist"
	exit 0
fi

dest="$HOME/Library/LaunchAgents/${label}.plist"
mkdir -p "$HOME/Library/LaunchAgents" "$HOME/Library/Logs"
printf '%s\n' "$plist" > "$dest"
echo "Wrote $dest."
if [ "$reload" -eq 1 ]; then
	domain="gui/$(id -u)"
	if launchctl print "$domain/$label" >/dev/null 2>&1; then
		launchctl bootout "$domain/$label"
	fi
	launchctl bootstrap "$domain" "$dest"
	exit 0
fi
echo "Start it with: launchctl bootstrap gui/$(id -u) $dest"
echo "Stop it with:  launchctl bootout gui/$(id -u)/${label}"
