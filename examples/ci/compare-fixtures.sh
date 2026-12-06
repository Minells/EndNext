#!/usr/bin/env bash
# Run only from a trusted checkout. Read candidate data as Git blobs.
set -euo pipefail

baseline_repo=$1
current_repo=$2
baseline_sha=$3
current_sha=$4
output=$5
[[ "$baseline_sha" =~ ^[0-9a-f]{40}$ && "$current_sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
mkdir -p "$output"
output=$(cd "$output" && pwd)
scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
summary=${GITHUB_STEP_SUMMARY:-"$output/summary.md"}
printf '### EndNext evidence provenance\n\n- Baseline from base revision `%s`.\n- Current from candidate revision `%s`.\n\n' \
  "$baseline_sha" "$current_sha" >> "$summary"

copy_blob() {
  local repo=$1 commit=$2 path=$3 target=$4 size
  size=$(git -C "$repo" cat-file -s "$commit:$path" 2>/dev/null) || return 1
  [[ "$size" =~ ^[0-9]+$ && "$size" -le 1048576 ]] || return 1
  git -C "$repo" cat-file blob "$commit:$path" > "$target"
}

baseline_absent() {
  printf 'Baseline unavailable. Restore the trusted base contract and suite fixtures, then rerun the comparison. If a stored artifact expired, regenerate it from the base SHA.\n\n' >> "$summary"
  exit 2
}

# Adapt these paths for your repository. Keep one base-controlled plan for both runs.
inputs=endnext-evidence
mkdir "$scratch/base" "$scratch/current"
copy_blob "$baseline_repo" "$baseline_sha" "$inputs/suite.toml" "$scratch/suite.toml" || baseline_absent
for side in base current; do
  repo=$baseline_repo sha=$baseline_sha
  if [[ "$side" == current ]]; then repo=$current_repo sha=$current_sha; fi
  folder="$scratch/$side"
  cp "$scratch/suite.toml" "$folder/suite.toml"
  if ! copy_blob "$repo" "$sha" "$inputs/contract.json" "$folder/contract.json"; then
    if [[ "$side" == base ]]; then baseline_absent; fi
    printf 'Current contract unavailable. Provide it in the candidate revision and rerun.\n\n' >> "$summary"
    exit 2
  fi
  for fixture in primary.json secondary.json; do
    if ! copy_blob "$repo" "$sha" "$inputs/$fixture" "$folder/$fixture"; then
      if [[ "$side" == base ]]; then baseline_absent; fi
      # Keep missing candidate fixtures visible as incomplete evidence.
      rm -f -- "$folder/$fixture"
    fi
  done
  status=0
  endnext suite "$folder/contract.json" "$folder/suite.toml" --format json > "$output/$side.json" || status=$?
  if [[ "$status" -gt 2 || ! -s "$output/$side.json" ]] || ! endnext report "$output/$side.json" >/dev/null; then
    if [[ "$side" == base ]]; then baseline_absent; fi
    printf 'Current report unavailable. Correct the contract or suite inputs and rerun.\n\n' >> "$summary"
    exit 2
  fi
done

status=0
endnext diff "$output/base.json" "$output/current.json" --format json --summary-file "$summary" > "$output/diff.json" || status=$?
if [[ ! -s "$output/diff.json" ]]; then baseline_absent; fi
if ! python - "$output/diff.json" <<'PY'
import json
import sys
from pathlib import Path

raise SystemExit(not json.loads(Path(sys.argv[1]).read_text())["compared_checks"])
PY
then
  printf 'The baseline and candidate have no comparable checks. Restore matching case identities on the trusted base and rerun.\n\n' >> "$summary"
fi
exit "$status"
