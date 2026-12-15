# CRC-Covlib integration

Upstream: https://github.com/ic-crc/crc-covlib

Source archive supplied for this migration: `crc-covlib-main.zip`, whose ZIP comment identifies commit `62e7b871e28db6aaa93ab2e3864d9f89dd147a68`. Verify the local vendor tree against that archive before claiming exact provenance. Local build adaptations are in `scripts/prepare_crc_arm64.py` and `scripts/crc_ml_disabled.cpp`; ARM64 disables the unavailable CRC-ML implementation. The P.1812 engine is retained. The AMD64 build requires the upstream static CRC-ML library. Original notices are retained; sample terrain, upstream examples and prebuilt Windows distributions are not required by this application. ITU proprietary maps are not distributed. The runtime package includes the upstream wrapper notices and the full upstream root licence and third-party notices under `/opt/crc-runtime/licenses/`.
