#!/bin/bash
set -euo pipefail
mkdir -p crc-terrain-results
for variant in wgs40-nearest wgs25-nearest wgs25-bilinear utm50-nearest; do
  dest="$PWD/dem-data-crc-variants/$variant"
  if [ ! -d "$dest" ]; then
    python3 scripts/prepare_crc_variants.py dem-data "$dest" "$variant"
  fi
  echo "Testing $variant"
  docker run --rm --platform linux/arm64 --cpus=2 --memory=1g --memory-swap=1g \
    -v "$PWD/dem-data:/original:ro" -v "$dest:/prepared:ro" \
    -v "$PWD/rf/crc_propagation.py:/validation/rf/crc_propagation.py:ro" \
    -v "$PWD/rf/crc_full_adapter.py:/validation/rf/crc_full_adapter.py:ro" \
    -v "$PWD/scripts/validate_crc_legacy.py:/validation/validate_crc_legacy.py:ro" \
    meshcore-crc-validation:arm64 /original /prepared | tee "crc-terrain-results/$variant.jsonl"
done
python3 scripts/summarize_crc_variants.py crc-validation-arm64.jsonl crc-terrain-results/*.jsonl
