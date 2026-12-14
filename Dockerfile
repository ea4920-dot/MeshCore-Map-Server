FROM rust:bookworm AS rust-toolchain
FROM python:3.12-slim-bookworm AS native-builder
COPY --from=rust-toolchain /usr/local/cargo /usr/local/cargo
COPY --from=rust-toolchain /usr/local/rustup /usr/local/rustup
ENV PATH=/usr/local/cargo/bin:$PATH RUSTUP_HOME=/usr/local/rustup CARGO_HOME=/usr/local/cargo CARGO_BUILD_JOBS=2
RUN apt-get update && apt-get install -y --no-install-recommends build-essential && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir maturin==1.16.0
WORKDIR /build
COPY rust/meshcore_rf_native/Cargo.toml rust/meshcore_rf_native/Cargo.lock rust/meshcore_rf_native/pyproject.toml ./
COPY rust/meshcore_rf_native/src ./src
RUN maturin build --release --locked --interpreter python --out /wheels
COPY vendor/crc1812 /build/crc1812
RUN sh /build/crc1812/build.sh

FROM python:3.12-slim-bookworm AS crc-full-builder
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends build-essential libgeographiclib-dev libtiff-dev binutils && rm -rf /var/lib/apt/lists/*
COPY vendor/crc-full /opt/crc
WORKDIR /opt/crc
COPY scripts/prepare_crc_arm64.py /tmp/prepare_crc_arm64.py
COPY scripts/crc_ml_disabled.cpp /opt/crc/src/crc_ml_disabled.cpp
RUN case "$TARGETARCH:$(uname -m)" in amd64:x86_64|arm64:aarch64) ;; *) exit 1;; esac \
    && mkdir -p python-wrapper/crc_covlib/bin_64bit && python /tmp/prepare_crc_arm64.py && make clean && make prep && make -j1 build \
    && case "$TARGETARCH" in amd64) readelf -h build/release/libcrc-covlib.so | grep 'Advanced Micro Devices X86-64';; arm64) readelf -h build/release/libcrc-covlib.so | grep AArch64;; esac \
    && mkdir -p /crc-runtime/crc_covlib/bin_64bit \
    && cp python-wrapper/crc_covlib/__init__.py python-wrapper/crc_covlib/simulation.py python-wrapper/crc_covlib/LICENSE.txt python-wrapper/crc_covlib/NOTICE.txt /crc-runtime/crc_covlib/ \
    && cp build/release/libcrc-covlib.so /crc-runtime/crc_covlib/bin_64bit/

FROM python:3.12-slim-bookworm

WORKDIR /app
ENV PYTHONPATH=/app:/opt/crc-runtime

COPY requirements.txt .

RUN apt-get update \
    && apt-get install -y --no-install-recommends libexpat1 libgeographiclib23 libtiff6 \
    && pip install --no-cache-dir --only-binary=:all: -r requirements.txt \
    && useradd -u 10001 -m appuser \
    && rm -rf /var/lib/apt/lists/*

COPY --from=native-builder /wheels /wheels
RUN pip install --no-cache-dir /wheels/*.whl && rm -rf /wheels

COPY --from=crc-full-builder /crc-runtime /opt/crc-runtime
COPY --from=crc-full-builder /opt/crc/LICENSE.txt /opt/crc-runtime/licenses/LICENSE.txt
COPY --from=crc-full-builder /opt/crc/LICENSE-3RD-PARTY.txt /opt/crc-runtime/licenses/LICENSE-3RD-PARTY.txt
COPY --from=crc-full-builder /opt/crc/NOTICE.txt /opt/crc-runtime/licenses/NOTICE.txt
COPY rf/__init__.py ./rf/
COPY rf/crc_propagation.py ./rf/
COPY rf/crc_engine_config.py ./rf/
COPY rf/crc_full_adapter.py ./rf/
COPY --from=native-builder /build/crc1812/libmeshcore_p1812.so ./vendor/crc1812/
COPY vendor/crc1812/LICENSE.txt vendor/crc1812/LICENSE-3RD-PARTY.txt vendor/crc1812/NOTICE.txt ./vendor/crc1812/
COPY app.py .
COPY wardriving/__init__.py ./wardriving/
COPY wardriving/protocol.py ./wardriving/
COPY planning/location_lab.py ./planning/
COPY planning/repeater_planner.py ./planning/
COPY rf/rf_native.py ./rf/
COPY rf/terrain_window_sampler.py ./rf/
COPY network/__init__.py ./network/
COPY network/repeater_sync.py ./network/
COPY wardriving/coverage_analysis.py ./wardriving/
COPY rf/rf_link_budget.py ./rf/
COPY network/connectivity_evidence.py ./network/
COPY network/connectivity_graph.py ./network/
COPY rf/coverage_grid.py ./rf/
COPY rf/coverage_gain.py ./rf/
COPY rf/coverage_screening.py ./rf/
COPY rf/coverage_assessment.py ./rf/
COPY planning/area_assessment_runner.py ./planning/
COPY planning/area_coverage_adapter.py ./planning/
COPY planning/area_evidence_weights.py ./planning/
COPY planning/area_search.py ./planning/
COPY planning/area_search_assessment.py ./planning/
COPY planning/area_search_endpoint.py ./planning/
COPY planning/area_resolution_endpoint.py ./planning/
COPY planning/area_pair_comparison.py ./planning/
COPY planning/area_pair_endpoint.py ./planning/
COPY planning/area_site_selection.py ./planning/
COPY planning/whole_area.py ./planning/

COPY scripts/repeater_sync_loop.py ./scripts/
COPY scripts/prepare_crc_startup.py ./scripts/
COPY scripts/activate_crc_terrain.py ./scripts/
COPY scripts/start_server.sh ./scripts/

COPY planning/__init__.py ./planning/
COPY planning/site_assessment.py ./planning/
COPY planning/antenna.py ./planning/
COPY planning/assessment_service.py ./planning/
COPY planning/assessment_validation.py ./planning/
COPY network/current_evidence.py ./network/
COPY network/coverage_confidence.py ./network/
COPY network/spatial_evidence.py ./network/
COPY planning/reception_context.py ./planning/
COPY network/repeater_evidence.py ./network/
COPY network/locations.py ./network/
COPY planning/backhaul_evidence.py ./planning/
COPY planning/backhaul_integration.py ./planning/
COPY planning/candidates.py ./planning/
COPY network/planning_evidence.py ./network/
COPY planning/optimizer.py ./planning/
COPY planning/pipeline.py ./planning/
COPY planning/practical_selection.py ./planning/
COPY planning/policy.py ./planning/
COPY planning/screening_policy.py ./planning/
COPY planning/planner_validation.py ./planning/
COPY planning/planner_response.py ./planning/
COPY planning/planner_endpoint.py ./planning/
COPY planning/report_runner.py ./planning/
COPY planning/backhaul_endpoint.py ./planning/

COPY templates ./templates
COPY static ./static

RUN mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
RUN python -c 'from crc_covlib import simulation as c; s=c.Simulation(); s.SetPropagationModel(c.PropagationModel.ITU_R_P_1812); s.Release()'

EXPOSE 8080

CMD ["sh", "scripts/start_server.sh"]
