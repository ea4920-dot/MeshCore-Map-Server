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
COPY crc_propagation.py .
COPY crc_engine_config.py .
COPY crc_full_adapter.py .
COPY --from=native-builder /build/crc1812/libmeshcore_p1812.so ./vendor/crc1812/
COPY vendor/crc1812/LICENSE.txt vendor/crc1812/LICENSE-3RD-PARTY.txt vendor/crc1812/NOTICE.txt ./vendor/crc1812/
COPY app.py .
COPY active_probes.py .
COPY coverage.py .
COPY location_lab.py .
COPY repeater_matching.py .
COPY repeater_planner.py .
COPY rf_native.py .
COPY terrain_window_sampler.py .
COPY repeater_sync.py .
COPY site_heatmap.py .
COPY signal_planner.py .
COPY coverage_analysis.py .
COPY rf_link_budget.py .
COPY connectivity_evidence.py .
COPY connectivity_graph.py .
COPY coverage_grid.py .
COPY coverage_gain.py .
COPY coverage_screening.py .
COPY coverage_assessment.py .
COPY stage_b_assessment_runner.py .
COPY stage_b_coverage_adapter.py .
COPY stage_b_evidence_weights.py .
COPY stage_b_search.py .
COPY stage_b_search_assessment.py .
COPY stage_b_search_endpoint.py .
COPY stage_b_resolution_endpoint.py .
COPY stage_b_pair_comparison.py .
COPY stage_b_pair_endpoint.py .
COPY stage_b_site_selection.py .
COPY whole_area_experiment.py .

COPY scripts/repeater_sync_loop.py ./scripts/
COPY scripts/prepare_crc_startup.py ./scripts/
COPY scripts/activate_crc_terrain.py ./scripts/
COPY scripts/start_server.sh ./scripts/

COPY stage_c3_antenna_gain.py .
COPY stage_c3_assessment_service.py .
COPY stage_c3_current_evidence.py .
COPY stage_d3_coverage_confidence.py .
COPY stage_d3_spatial_evidence.py .
COPY stage_d4_planner_evidence.py .
COPY stage_d2_repeater_evidence.py .
COPY stage_d2_locations.py .
COPY stage_c3_backhaul_evidence.py .
COPY stage_c3_backhaul_integration.py .
COPY stage_c3_candidate_pool.py .
COPY stage_c3_evidence.py .
COPY stage_c3_fixed_optimizer.py .
COPY stage_c3_pipeline.py .
COPY stage_c3_practical_selection.py .
COPY stage_c3_planner_policy.py .
COPY stage_c3_screening_policy.py .
COPY stage_c3_planner_validation.py .
COPY stage_c3_planner_response.py .
COPY stage_c3_planner_endpoint.py .
COPY benchmark_c3l.py .
COPY stage_c3_backhaul_endpoint.py .

COPY templates ./templates
COPY static ./static

RUN mkdir -p /data \
    && chown appuser:appuser /data

USER appuser
RUN python -c 'from crc_covlib import simulation as c; s=c.Simulation(); s.SetPropagationModel(c.PropagationModel.ITU_R_P_1812); s.Release()'

# Last, so a new version number doesn't rebuild anything above.
ARG APP_VERSION=dev
ENV APP_VERSION=$APP_VERSION

EXPOSE 8080

CMD ["sh", "scripts/start_server.sh"]
