FROM ubuntu:22.04@sha256:f8094bc50f643efc04935a4bc01e4050c7e117cfaefc6653c8215aa876f7762f
ENV MAMBA_ROOT_PREFIX=/opt/mamba PYTHONNOUSERSITE=1 OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1
RUN --mount=type=bind,source=.,target=/assets,readonly \
    set -eu; mkdir -p /opt/compat; for i in /assets/*.deb; do dpkg-deb -x "$i" /opt/compat; done; \
    /assets/micromamba create --offline --no-rc -p /opt/bop -f /assets/offline.txt -y; \
    /assets/micromamba clean --no-rc --all -y
ENV LD_LIBRARY_PATH=/opt/compat/usr/lib/x86_64-linux-gnu PATH=/opt/bop/bin:$PATH
WORKDIR /source
RUN python -B -c "import numpy, pandas, pyfmi; print(numpy.__version__,pandas.__version__,pyfmi.__version__)"
ENTRYPOINT ["python","-B","-m","protocols.boptest.run"]
