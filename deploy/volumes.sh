#!/usr/bin/env bash
# Offline same-version, same-architecture migration of the two Compose volumes.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
mode=${1:?export or import}
directory=${2:?absolute private directory required}
[[ "$directory" = /* ]] || exit 2
volumes=(knowledge_assistant_postgres_data knowledge_assistant_neo4j_data)
image=pgvector/pgvector:pg16
docker image inspect "$image" >/dev/null
case "$mode" in
  export)
    for volume in "${volumes[@]}"; do
      docker volume inspect "$volume" >/dev/null
      running=$(docker ps -q --filter "volume=$volume")
      if [[ -n "$running" ]]; then echo "Stop writers and databases before export" >&2; exit 1; fi
    done
    mkdir -m 700 "$directory"
    for volume in "${volumes[@]}"; do
      docker run --rm --network none -v "$volume:/source:ro" --entrypoint tar "$image" \
        --numeric-owner -C /source -czf - . > "$directory/$volume.tgz"
    done
    (cd "$directory" && sha256sum -- *.tgz > SHA256SUMS)
    ;;
  import)
    (cd "$directory" && sha256sum -c SHA256SUMS)
    existing=$(docker volume ls --format '{{.Name}}')
    for volume in "${volumes[@]}"; do
      if grep -Fxq "$volume" <<<"$existing"; then echo "Refusing existing $volume" >&2; exit 1; fi
      tar -tzf "$directory/$volume.tgz" >/dev/null
    done
    for volume in "${volumes[@]}"; do
      docker volume create "$volume" >/dev/null
      docker run --rm -i --network none -v "$volume:/target" --entrypoint tar "$image" \
        --numeric-owner -C /target -xzpf - < "$directory/$volume.tgz"
    done
    ;;
  *) exit 2 ;;
esac
