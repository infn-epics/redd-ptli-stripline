# The shared framework image: Python, pythonSoftIOC, p4p, pyepics, iocmng.
ARG BASE=ghcr.io/infn-epics/epik8s-softioc-mng:2.8.1
FROM ${BASE}
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp
WORKDIR /opt/ioc
COPY pyproject.toml README.md ./
COPY src/ ./src/
RUN pip install --no-cache-dir . && pyioc check --devtype stripline-scope
LABEL org.epik8s.pyioc.devtypes="stripline-scope" org.epik8s.iocmng.version="2.8.1"
# ioc-chart starts it with `start: pyioc-run` (the IOC entry is in /tmp/iocconfig.yaml);
# the pod runs as uid 1000, so nothing here may need root at run time.
HEALTHCHECK NONE
ENTRYPOINT []
CMD ["pyioc-run"]
