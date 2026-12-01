#!/usr/bin/env bash
# Disposable Windows Enterprise evaluation VMs for installer compatibility tests.
# No activation keys, VM disks or Windows installation media are published.
set -euo pipefail

case "${1:-}" in
  Windows10)
    iso_url='https://software-static.download.prss.microsoft.com/dbazure/988969d5-f34g-4e03-ac9d-1f9786c66750/19045.2006.220908-0225.22h2_release_svc_refresh_CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso'
    iso_sha='ef7312733a9f5d7d51cfa04ac497671995674ca5e1058d5164d6028f0938d668'
    ;;
  Windows11)
    iso_url='https://software-static.download.prss.microsoft.com/dbazure/888969d5-f34g-4e03-ac9d-1f9786c66749/26200.6584.250915-1905.25h2_ge_release_svc_refresh_CLIENTENTERPRISEEVAL_OEMRET_x64FRE_en-us.iso'
    iso_sha='a61adeab895ef5a4db436e0a7011c92a2ff17bb0357f58b13bbc4062e535e7b9'
    ;;
  *) echo 'Usage: check_windows_vm.sh Windows10|Windows11' >&2; exit 2 ;;
esac

test "${GITHUB_ACTIONS:-}" = true
test "${RUNNER_OS:-}" = Linux
test -c /dev/kvm
test -n "${RUNNER_TEMP:-}"
root="$RUNNER_TEMP/erechnung-client-vm"
# Refuse reused storage: every test must start with a clean Windows installation.
mkdir "$root"
mkdir "$root/oem" "$root/storage" "$root/logs" "$root/oem/current" "$root/oem/baseline"
container="erechnung-client-${GITHUB_RUN_ID}-${GITHUB_RUN_ATTEMPT}"
image='dockurr/windows@sha256:59f8bed19cfd49cf1701debe34f9df6311e61a4e2ae68aa9f41206e2184e31cc'
cleanup() {
  # Capture the actual guest screen even if first logon or the test task fails.
  # QMP is a private Unix socket inside this disposable container, never a port.
  docker exec -i "$container" python3 - > "$root/logs/monitor.log" 2>&1 <<'PY' || true
import json
import socket
with socket.socket(socket.AF_UNIX) as connection:
    connection.settimeout(8)
    connection.connect('/tmp/erechnung-qmp.sock')
    stream = connection.makefile('rwb', buffering=0)
    print(stream.readline().decode().strip())
    for command in [
        {'execute': 'qmp_capabilities'},
        {'execute': 'screendump', 'arguments': {'filename': '/shared/vm-desktop.png', 'format': 'png'}},
    ]:
        stream.write(json.dumps(command).encode() + b'\n')
        while True:
            response = json.loads(stream.readline())
            if 'return' in response or 'error' in response:
                print(response)
                break
PY
  docker logs "$container" > "$root/logs/vm.log" 2>&1 || true
  docker rm -f "$container" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '%s\n' "product=$1" "image=$image" "iso=$iso_url" "iso_sha256=$iso_sha" > "$root/logs/source.log"
curl --fail --location --retry 3 --max-time 900 --output "$root/windows.iso" "$iso_url"
printf '%s  %s\n' "$iso_sha" "$root/windows.iso" | sha256sum --check
cp installer/*-setup.exe "$root/oem/current/"
cp baseline/*-setup.exe "$root/oem/baseline/"
cp -R ui-test "$root/oem/ui-test"
cp scripts/windows-vm/install.bat "$root/oem/"
printf '%s' "$1" > "$root/oem/product.txt"
# Windows PowerShell 5.1 needs a BOM to read the Unicode installation test path.
python3 - "$root/oem" <<'PY'
import sys
from pathlib import Path
destination = Path(sys.argv[1])
for source in [Path('scripts/check_windows_installer.ps1'), *Path('scripts/windows-vm').glob('*.ps1')]:
    (destination / source.name).write_text(source.read_text(), encoding='utf-8-sig')
PY

docker run --detach --name "$container" \
  --device /dev/kvm --device /dev/net/tun --cap-add NET_ADMIN \
  --env RAM_SIZE=6G --env CPU_CORES=4 --env DISK_SIZE=64G \
  --env 'ARGUMENTS=-qmp unix:/tmp/erechnung-qmp.sock,server=on,wait=off' \
  --mount "type=bind,source=$root/windows.iso,target=/custom.iso,readonly" \
  --mount "type=bind,source=$root/oem,target=/oem,readonly" \
  --mount "type=bind,source=$root/storage,target=/storage" \
  --mount "type=bind,source=$root/logs,target=/shared" \
  "$image"
# No RDP/VNC/SMB ports are published; only this ephemeral VM sees the test files.
deadline=$((SECONDS + 2700))
prepared_at=0
while (( SECONDS < deadline )); do
  if [[ -f "$root/logs/result.txt" ]]; then
    for log in "$root/logs/prepare.log" "$root/logs/run.log"; do
      [[ ! -f "$log" ]] || cat "$log"
    done
    result=$(tr -d '\r\n ' < "$root/logs/result.txt")
    if [[ "$result" != PASS ]]; then
      echo "::error::$1 installer checks failed; see VM logs."
      exit 1
    fi
    printf '### %s x64\n\nStandard user, fresh install, native UI, PDF/XML, version upgrade, restart and uninstall: PASS.\n' "$1" >> "$GITHUB_STEP_SUMMARY"
    if [[ $1 == Windows10 ]]; then
      printf 'Missing WebView2, offline failure and online recovery: PASS.\n' >> "$GITHUB_STEP_SUMMARY"
    else
      printf 'Installation with the Windows 11 built-in WebView2 runtime: PASS.\n' >> "$GITHUB_STEP_SUMMARY"
    fi
    exit 0
  fi
  if [[ $(docker inspect --format '{{.State.Running}}' "$container") != true ]]; then
    docker logs --tail 60 "$container"
    echo '::error::Windows VM stopped before producing a test result.'
    exit 1
  fi
  if [[ $1 == Windows11 && -f "$root/logs/prepare.log" && ! -f "$root/logs/run.log" ]]; then
    (( prepared_at != 0 )) || prepared_at=$SECONDS
    if (( SECONDS - prepared_at > 720 )); then
      echo '::error::Windows 11 did not start or publish its standard-user test within twelve minutes of preparation.'
      exit 1
    fi
  fi
  docker logs --tail 3 "$container"
  for log in "$root/logs/prepare.log" "$root/logs/run.log"; do
    [[ ! -f "$log" ]] || tail -n 4 "$log"
  done
  sleep 20
done
echo '::error::Windows VM timed out before producing a test result.'
exit 1
