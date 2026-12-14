# Only the trusted build recipe, builder and normalized requirements enter this context.
ARG BASE=fskx-runner:local
FROM ${BASE} AS builder
USER 1000:1000
SHELL ["/bin/sh", "-ec"]
ENV HOME=/tmp/home MAMBA_ROOT_PREFIX=/tmp/mamba CONDA_PKGS_DIRS=/tmp/packages \
    OPENBLAS_NUM_THREADS=1 PIP_DISABLE_PIP_VERSION_CHECK=1
COPY --chown=1000:1000 requirements.json builder.py /opt/publication/
RUN mkdir -p /tmp/home && /opt/conda/bin/python -I -B /opt/publication/builder.py
RUN --network=none mkdir -p /tmp/root/usr/local/bin && \
    cd / && tar -cf /tmp/loader.tar bin lib lib64 usr/lib64 usr/lib/x86_64-linux-gnu \
        etc/ld.so.cache etc/passwd etc/group usr/share/zoneinfo usr/share/locale usr/lib/locale \
        usr/bin/sh usr/bin/dash usr/bin/bash usr/bin/cat usr/bin/stat usr/bin/timeout \
        usr/bin/tar usr/bin/mkdir usr/bin/ls usr/bin/rm usr/bin/sed usr/bin/uname \
        usr/bin/env usr/bin/dirname usr/bin/basename usr/bin/tr usr/bin/readlink \
        usr/bin/which usr/bin/which.debianutils etc/alternatives/which && \
    tar -xf /tmp/loader.tar -C /tmp/root && \
    for name in Rscript python3; do \
        if test -x /opt/publication/env/bin/$name; then \
            ln -s /opt/publication/env/bin/$name /tmp/root/usr/local/bin/$name; \
        fi; \
    done

FROM scratch
COPY --from=builder /tmp/root/ /
COPY --from=builder /opt/publication/env/ /opt/publication/env/
COPY --from=builder /opt/publication/installed.json /opt/publication/installed.json
ENV PATH=/usr/local/bin:/opt/publication/env/bin:/usr/bin:/bin LANG=C.UTF-8 TZ=UTC
USER 1000:1000
WORKDIR /tmp
