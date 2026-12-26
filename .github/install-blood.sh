#!/usr/bin/env bash
# Installs the Blood release this repository is pinned to, checked against its published SHA-256.
set -euo pipefail
version=0.0.23
case $(uname -s)-$(uname -m) in
Linux-x86_64) target=linux-x86_64 sum=22bc7b4896607dfc0d69dab91db54416b94367b81646e77d12054f682866ec9a ;;
Linux-aarch64) target=linux-arm64 sum=d91624e00ac7560d213b17b6e0e44bd147710971a15a4fbd6985bf6efb506d7e ;;
Darwin-arm64) target=macos-arm64 sum=f211878a859e2c230a952092a10b07979783afc18d68ab321f4ea927c3e34355 ;;
*) echo "no Blood $version release for this machine" >&2; exit 1 ;;
esac
dir=${RUNNER_TEMP:-/tmp}/blood-$version
mkdir -p "$dir"
curl -fsSL -o "$dir.tar.gz" "https://github.com/anomalyco/blood/releases/download/v$version/blood-$version-$target.tar.gz"
echo "$sum  $dir.tar.gz" | shasum -a 256 -c -
tar xzf "$dir.tar.gz" -C "$dir"
if [ -n "${GITHUB_PATH:-}" ]; then echo "$dir" >>"$GITHUB_PATH"; else echo "add $dir to PATH"; fi
"$dir/blood" --version