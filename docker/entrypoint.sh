#!/bin/sh
# Entry point of the MORFEO tools image. The first word says what to run:
#   morfeo ...      the processing block (scan, analyze, train, validate, generate, jmeter, synth-logs)
#   lab ...         the lab (morfeo-lab: doctor, up, deploy, run, stress, resources, bundle...)
#   test            the tests of morfeo-python and morfeo-lab
#   shell           a shell with kubectl, kind and docker ready
#   help            this text
set -e

# The launchers may run the image as the user of the machine (Linux), who has no home in the image
if [ ! -w "${HOME:-/nonexistent}" ]; then
  export HOME=/tmp/morfeo-home
fi
mkdir -p "$HOME"

if [ ! -d /work/morfeo-lab ] || [ ! -d /work/morfeo-python ]; then
  echo "MORFEO: the repository is not mounted on /work. Use the launcher at the root of the repository" >&2
  echo "        (morfeo.cmd / morfeo.ps1 on Windows, ./morfeo on Linux and macOS)." >&2
  exit 2
fi

kubeconfig() {
  # kubectl of the shell: the kind cluster of the lab through the kind network (the lab does it by itself)
  name=$(python -c "import sys; sys.path.insert(0, '/work/morfeo-lab'); from morfeo_lab.config import load_lab; print(load_lab()['cluster']['name'])" 2>/dev/null || echo morfeo)
  if kind get clusters 2>/dev/null | grep -qx "$name"; then
    kind export kubeconfig --internal --name "$name" >/dev/null 2>&1 || true
  fi
}

cmd="${1:-help}"
[ $# -gt 0 ] && shift
case "$cmd" in
  morfeo)
    exec python -m morfeo "$@" ;;
  lab|morfeo-lab)
    exec python -m morfeo_lab "$@" ;;
  test)
    unset MORFEO_CMD   # the tests check the hints of a plain installation
    cd /work/morfeo-python && python -m pytest -q "$@"
    cd /work/morfeo-lab && exec python -m unittest discover -s tests ;;
  shell|sh|bash)
    kubeconfig
    exec /bin/bash "$@" ;;
  help|-h|--help)
    sed -n '2,8p' /usr/local/bin/morfeo-entrypoint | sed 's/^# \{0,1\}//'
    echo "Versions: $(python --version 2>&1), $(kind version 2>&1 | cut -d' ' -f1-2), kubectl $(kubectl version --client 2>/dev/null | head -1 | awk '{print $3}')" ;;
  *)
    exec "$cmd" "$@" ;;
esac
