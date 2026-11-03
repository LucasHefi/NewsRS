#!/usr/bin/env bash
# Run the pre-installed ACE-Step snapshot without network, audio or user home.
set -euo pipefail
if [ "$#" -lt 2 ] || [ "$#" -gt 3 ]; then
  printf 'Použití: %s CESTA_K_ACE_STEP CESTA_K_PRÁZDNÉMU_VÝSTUPU [oom|cancel]\n' "$0" >&2
  exit 2
fi
probe_script=acestep_dit.py
probe_args=()
if [ "$#" -eq 3 ]; then
  case "$3" in oom|cancel) probe_script=acestep_failure_worker.py; probe_args=("$3");; *) exit 2;; esac
fi
upstream_dir=$(realpath "$1")
output_dir=$(realpath -m "$2")
probe_dir=$(cd -- "$(dirname -- "$0")" && pwd)
case "$output_dir/" in "$upstream_dir/"*) printf 'Výstup musí být mimo adresář enginu.\n' >&2; exit 2;; esac
if [ "$(git -C "$upstream_dir" rev-parse HEAD)" != ca1e85fe9430179831e6bc6be790c332190a3866 ] || ! git -C "$upstream_dir" diff HEAD --quiet -- acestep; then
  printf 'Nesouhlasí revize nebo jsou změněny zdrojové kódy ACE-Step.\n' >&2
  exit 2
fi
(cd -- "$upstream_dir/checkpoints" && sha256sum --status -c "$probe_dir/acestep-sha256.txt") || {
  printf 'Nesouhlasí kontrolní součet souborů modelu.\n' >&2
  exit 2
}
if [ -e "$output_dir" ] && [ -n "$(ls -A -- "$output_dir")" ]; then
  printf 'Výstupní složka musí být prázdná: %s\n' "$output_dir" >&2
  exit 2
fi
mkdir -p -- "$output_dir"
python_link=$(readlink "$upstream_dir/.venv/bin/python")
python_alias=${python_link%/bin/*}
python_root=$(realpath "$python_alias")
for device in /dev/nvidia0 /dev/nvidiactl /dev/nvidia-uvm; do
  [ -e "$device" ] || { printf 'Chybí GPU zařízení: %s\n' "$device" >&2; exit 2; }
done
nvidia-smi --query-gpu=timestamp,memory.used,memory.free,utilization.gpu --format=csv,nounits --loop-ms=1000 > "$output_dir/gpu.csv" &
monitor_pid=$!
trap 'kill "$monitor_pid" 2>/dev/null || true' EXIT
timeout 1200 bwrap --unshare-all --die-with-parent \
  --ro-bind /usr /usr --ro-bind /lib /lib --ro-bind /lib64 /lib64 --ro-bind /etc/ld.so.cache /etc/ld.so.cache \
  --ro-bind "$python_root" "$python_alias" --ro-bind "$upstream_dir" /work \
  --ro-bind "$probe_dir/$probe_script" /probe.py \
  --ro-bind "$upstream_dir/acestep/models/turbo/configuration_acestep_v15.py" /work/checkpoints/acestep-v15-turbo/configuration_acestep_v15.py \
  --ro-bind "$upstream_dir/acestep/models/turbo/modeling_acestep_v15_turbo.py" /work/checkpoints/acestep-v15-turbo/modeling_acestep_v15_turbo.py \
  --bind "$output_dir" /output --proc /proc --dev /dev \
  --dev-bind /dev/nvidia0 /dev/nvidia0 --dev-bind /dev/nvidiactl /dev/nvidiactl --dev-bind /dev/nvidia-uvm /dev/nvidia-uvm \
  --tmpfs /tmp --chdir /work --clearenv --setenv PATH /usr/bin:/bin --setenv USER newsrs \
  --setenv PYTHONPATH /work --setenv PYTHONNOUSERSITE 1 --setenv PYTHONUNBUFFERED 1 \
  --setenv XDG_CACHE_HOME /tmp/cache --setenv HF_HOME /tmp/hf --setenv HF_HUB_OFFLINE 1 \
  --setenv TRANSFORMERS_OFFLINE 1 --setenv HF_HUB_DISABLE_TELEMETRY 1 \
  --setenv ACESTEP_CHECKPOINTS_DIR /work/checkpoints --setenv TOKENIZERS_PARALLELISM false \
  --setenv NUMBA_CACHE_DIR /tmp/numba --setenv MPLCONFIGDIR /tmp/mpl \
  /work/.venv/bin/python /probe.py "${probe_args[@]}" 2>&1 | tee "$output_dir/run.log"
