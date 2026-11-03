#!/bin/sh
# Opt-in SDK VST3 crash/bypass test: JACK dummy only, no OBS or devices.
set -eu
if [ "$#" -lt 1 ] || [ "$#" -gt 2 ] || [ "$1" != "--run-synthetic-vst3-recovery" ] || { [ "$#" -eq 2 ] && [ "$2" != "--test-stall" ]; }; then
  printf '%s\n' 'Pass --run-synthetic-vst3-recovery and optionally --test-stall.' >&2
  exit 2
fi
stall_option=${2:-}
script_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
project_dir=$(CDPATH= cd -- "$script_dir/../.." && pwd)
prior="$project_dir/data/spikes/2026-11-03-vst3-selection"
jack_deb=/tmp/newsrs-vst-spike/jackd2_1.9.22~dfsg-5build1_amd64.deb
(cd "$prior" && printf '%s\n' \
 '1b225a3c45c086cb9b3737bfa9ae9624cb6f2217dfdf9b1a8863be4e4313264b  juce.deb' \
 'e2b2e796406bc2b3fbf595238f578c83aac09bd5aaa5f85b211a299021c20f8c  juce-data.deb' \
 '90b437d9a3419d2d152ad3af1b64eaeab4121353694be267511c47d2ced56639  lsp-vst3.deb' \
 | sha256sum --check >&2)
printf '%s  %s\n' 'ac69cc91328da233f89d4bdd59206344db3daf1a944369de1bdb9ce26211ce67' "$jack_deb" | sha256sum --check >&2
work_dir=$(mktemp -d -t newsrs-vst3-jack-XXXXXXXX)
trap 'rm -rf -- "$work_dir"' EXIT HUP INT TERM
mkdir "$work_dir/extracted"
for package in "$prior/juce.deb" "$prior/juce-data.deb" "$prior/lsp-vst3.deb" "$jack_deb"; do
  dpkg-deb -x "$package" "$work_dir/extracted"
done
sdk="$work_dir/extracted/usr/share/juce/modules/juce_audio_processors_headless/format_types/VST3_SDK"
g++ -std=c++17 -O2 -g0 -I "$sdk" "$script_dir/vst3_sdk_jack_host.cpp" \
 "$sdk/public.sdk/source/vst/hosting/module.cpp" "$sdk/public.sdk/source/vst/hosting/module_linux.cpp" \
 "$sdk/public.sdk/source/vst/hosting/hostclasses.cpp" "$sdk/public.sdk/source/vst/hosting/pluginterfacesupport.cpp" \
 "$sdk/public.sdk/source/vst/utility/stringconvert.cpp" "$sdk/public.sdk/source/common/commonstringconvert.cpp" \
 "$sdk/pluginterfaces/base/funknown.cpp" "$sdk/pluginterfaces/base/coreiids.cpp" \
 "$sdk/public.sdk/source/vst/vstinitiids.cpp" -ldl -pthread -l:libjack.so.0 -o "$work_dir/sdkhost"
bwrap --die-with-parent --unshare-all --new-session --uid 0 --gid 0 \
 --ro-bind /usr /usr --symlink usr/bin /bin --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /etc /etc \
 --ro-bind "$work_dir/sdkhost" /work/sdkhost --ro-bind "$work_dir/extracted/usr" /work/deps \
 --ro-bind "$script_dir/vst3_dummy_recovery.py" /work/probe.py \
 --proc /proc --dev /dev --tmpfs /tmp --perms 1777 --dir /tmp/.X11-unix --clearenv \
 --setenv PATH /usr/bin:/bin --setenv HOME /tmp --setenv LANG C.UTF-8 --setenv NEWSRS_VST_ISOLATED 1 \
 /usr/bin/timeout 60 /usr/bin/python3 /work/probe.py --root /work/deps --plugin sdk-vst3-compressor --preconnected-dry --auto-dry ${stall_option:+"$stall_option"}
