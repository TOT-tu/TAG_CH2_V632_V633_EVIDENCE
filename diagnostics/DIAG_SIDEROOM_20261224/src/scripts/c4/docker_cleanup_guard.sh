#!/usr/bin/env bash
# Remove exactly one named container and prove absence using a successful list query.
set -euo pipefail

[[ $# -ge 1 && $# -le 3 && -n "$1" ]] || {
  echo "usage: $0 CONTAINER_NAME [--status-file PATH]" >&2; exit 2; }
container=$1
status_file=
if [[ $# -eq 3 ]]; then
  [[ "$2" == --status-file && -n "$3" && -d "$(dirname "$3")" && ! -L "$3" ]] || {
    echo INVALID_CLEANUP_STATUS_FILE >&2; exit 2; }
  status_file=$3
fi
[[ "$container" != */* && "$container" != *$'\n'* ]] || { echo INVALID_CONTAINER_NAME >&2; exit 2; }

query_container_id() {
  local listing matches
  if ! listing=$(docker container ls -a --filter "name=^/${container}$" --format '{{.ID}} {{.Names}}'); then
    echo DOCKER_CONTAINER_QUERY_FAILED >&2
    return 3
  fi
  matches=$(awk -v wanted="$container" '$2 == wanted { print $1 }' <<<"$listing")
  if [[ $(grep -c . <<<"$matches" || true) -gt 1 ]]; then
    echo DOCKER_CONTAINER_IDENTITY_AMBIGUOUS >&2
    return 3
  fi
  printf '%s' "$matches"
}

before=$(query_container_id) || exit $?
if [[ -z "$before" ]]; then
  [[ -z "$status_file" ]] || printf 'PASS\n' > "$status_file"
  printf '%s\n' DOCKER_CONTAINER_CONFIRMED_ABSENT
  exit 0
fi
docker rm -f "$before" >/dev/null || { echo DOCKER_CONTAINER_REMOVE_FAILED >&2; exit 3; }
after=$(query_container_id) || exit $?
[[ -z "$after" ]] || { echo DOCKER_CONTAINER_STILL_EXISTS >&2; exit 3; }
[[ -z "$status_file" ]] || printf 'PASS\n' > "$status_file"
printf '%s\n' DOCKER_CONTAINER_REMOVED_AND_CONFIRMED_ABSENT
