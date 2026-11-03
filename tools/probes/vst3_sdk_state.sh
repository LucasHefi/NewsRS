#!/bin/sh
# Opt-in synthetic VST3 state/automation test; no OBS or audio device.
set -eu
ulimit -c 0
if [ "$#" -ne 1 ] || [ "$1" != "--run-synthetic-vst3-state" ]; then
  printf '%s\n' 'Pass --run-synthetic-vst3-state to run the isolated VST3 test.' >&2
  exit 2
fi
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_dir=$(CDPATH= cd -- "$script_dir/../.." && pwd)
prior="$project_dir/data/spikes/2026-11-03-vst3-selection"
(cd "$prior" && printf '%s\n' \
 '1b225a3c45c086cb9b3737bfa9ae9624cb6f2217dfdf9b1a8863be4e4313264b  juce.deb' \
 'e2b2e796406bc2b3fbf595238f578c83aac09bd5aaa5f85b211a299021c20f8c  juce-data.deb' \
 '90b437d9a3419d2d152ad3af1b64eaeab4121353694be267511c47d2ced56639  lsp-vst3.deb' \
 | sha256sum --check >&2)
work_dir=$(mktemp -d -t newsrs-vst3-state-XXXXXXXX)
trap 'rm -rf -- "$work_dir"' EXIT HUP INT TERM
mkdir "$work_dir/extracted"
dpkg-deb -x "$prior/juce.deb" "$work_dir/extracted"
dpkg-deb -x "$prior/juce-data.deb" "$work_dir/extracted"
dpkg-deb -x "$prior/lsp-vst3.deb" "$work_dir/extracted"
sdk="$work_dir/extracted/usr/share/juce/modules/juce_audio_processors_headless/format_types/VST3_SDK"
g++ -std=c++17 -O2 -g0 -I "$sdk" "$script_dir/vst3_sdk_state.cpp" \
 "$sdk/public.sdk/source/vst/hosting/module.cpp" "$sdk/public.sdk/source/vst/hosting/module_linux.cpp" \
 "$sdk/public.sdk/source/vst/hosting/hostclasses.cpp" "$sdk/public.sdk/source/vst/hosting/pluginterfacesupport.cpp" \
 "$sdk/public.sdk/source/vst/utility/stringconvert.cpp" "$sdk/public.sdk/source/common/commonstringconvert.cpp" "$sdk/public.sdk/source/common/memorystream.cpp" \
 "$sdk/pluginterfaces/base/funknown.cpp" "$sdk/pluginterfaces/base/coreiids.cpp" \
 "$sdk/public.sdk/source/vst/vstinitiids.cpp" -ldl -pthread -o "$work_dir/probe"
bwrap --die-with-parent --unshare-all --new-session --uid 0 --gid 0 \
 --ro-bind /usr /usr --symlink usr/bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /etc /etc \
 --ro-bind "$work_dir/probe" /work/probe --ro-bind "$work_dir/extracted/usr/lib/vst3/lsp-plugins.vst3" /work/lsp-plugins.vst3 \
 --proc /proc --dev /dev --tmpfs /tmp --perms 1777 --dir /tmp/.X11-unix --clearenv \
 --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 /usr/bin/timeout 45 \
 /usr/bin/xvfb-run -a -s '-screen 0 640x480x24 -nolisten tcp -extension GLX' \
 /bin/sh -c 'xdpyinfo >/dev/null && /work/probe /work/lsp-plugins.vst3 --write-state >/tmp/first-result.json && /work/probe /work/lsp-plugins.vst3 --read-state >/tmp/second-result.json && exec /usr/bin/python3 -c '"'"'import json; a=json.load(open("/tmp/first-result.json")); b=json.load(open("/tmp/second-result.json")); distinct=a["process_id"]!=b["process_id"]; ok=distinct and a["state_written"] and b["restored_from_file"] and a["class_id"]==b["class_id"] and a["bypass_parameter"]==b["bypass_parameter"]; print(json.dumps({"distinct_processes":distinct,"writer":a,"reader":b})); raise SystemExit(0 if ok else 1)'"'"''
