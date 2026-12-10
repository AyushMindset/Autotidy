#!/bin/bash
# AutoTidy installer. Run once:  bash ~/Downloads/AutoTidy/install.sh
set -e
SRC="$(cd "$(dirname "$0")" && pwd)"
APP="$HOME/.autotidy"
PY=/usr/bin/python3
LABEL=com.autotidy.agent
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"

if ! xcode-select -p >/dev/null 2>&1 || ! "$PY" -c 'import sys' >/dev/null 2>&1; then
  echo "Python 3 is not set up yet. Run:  xcode-select --install   then run this installer again."
  exit 1
fi

mkdir -p "$APP" "$HOME/Library/LaunchAgents"
cp "$SRC/autotidy.py" "$APP/autotidy.py"
"$PY" "$APP/autotidy.py" init

# The tidy-up is now run by the widget app, so the old background job is removed.
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$PLIST"
: > "$APP/agent.log"

# ---- desktop widget (small native app, built here with Apple's own compiler) ----
WLABEL=com.autotidy.widget
WAPP="$APP/AutoTidyWidget.app"
WPLIST="$HOME/Library/LaunchAgents/$WLABEL.plist"
rm -f "$HOME/Library/Application Support/Übersicht/widgets/autotidy-widget.jsx"
launchctl bootout "gui/$(id -u)/$WLABEL" >/dev/null 2>&1 || true
mkdir -p "$WAPP/Contents/MacOS"
cat > "$WAPP/Contents/Info.plist" <<INFOEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$WLABEL</string>
  <key>CFBundleName</key><string>AutoTidyWidget</string>
  <key>CFBundleExecutable</key><string>AutoTidyWidget</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSUIElement</key><true/>
</dict></plist>
INFOEOF
BUILT=yes
: > "$SRC/build-log.txt"
if [ -x "$WAPP/Contents/MacOS/AutoTidyWidget" ] && cmp -s "$SRC/widget.swift" "$WAPP/widget.swift.src"; then
  echo "Desktop widget is already up to date."
else
  echo "Building the desktop widget (takes up to a minute)..."
  if xcrun swiftc -O -swift-version 5 "$SRC/widget.swift" -o "$WAPP/Contents/MacOS/AutoTidyWidget" > "$SRC/build-log.txt" 2>&1; then
    cp "$SRC/widget.swift" "$WAPP/widget.swift.src"
  else
    BUILT=no
  fi
fi
if [ "$BUILT" = yes ]; then
  cat > "$WPLIST" <<WPEOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>$WLABEL</string>
  <key>ProgramArguments</key><array><string>$WAPP/Contents/MacOS/AutoTidyWidget</string></array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><true/>
  <key>LimitLoadToSessionType</key><string>Aqua</string>
  <key>ProcessType</key><string>Interactive</string>
  <key>StandardErrorPath</key><string>$APP/widget.log</string>
</dict></plist>
WPEOF
  launchctl bootstrap "gui/$(id -u)" "$WPLIST" 2>/dev/null || launchctl load -w "$WPLIST"
  sleep 2
  if pgrep -x AutoTidyWidget >/dev/null; then
    echo "WIDGET: running - look at the top-left of your desktop, next to the Dock."
  else
    echo "WIDGET: built but not running (details in ~/.autotidy/widget.log)."
  fi
else
  echo "WIDGET: build FAILED - details saved in $SRC/build-log.txt"
fi
{ echo "== status"; pgrep -lx AutoTidyWidget; ls -la "$APP"; tail -5 "$APP/widget.log" 2>/dev/null; echo "== agent.log"; tail -5 "$APP/agent.log"; } >> "$SRC/build-log.txt" 2>&1

echo
echo ">>> macOS will now ask whether AutoTidyWidget may access your Desktop and Downloads folders."
echo ">>> Click ALLOW on both. Without that it cannot sort anything."
echo "Summary page: ~/Desktop/AutoTidy Summary.html"
