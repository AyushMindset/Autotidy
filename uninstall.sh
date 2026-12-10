#!/bin/bash
# Stops AutoTidy. Your sorted files stay where they are.
LABEL=com.autotidy.agent
launchctl bootout "gui/$(id -u)/$LABEL" >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/$LABEL.plist"
launchctl bootout "gui/$(id -u)/com.autotidy.widget" >/dev/null 2>&1 || true
rm -f "$HOME/Library/LaunchAgents/com.autotidy.widget.plist"
echo "AutoTidy stopped. (History kept in ~/.autotidy - delete that folder to remove it completely.)"
