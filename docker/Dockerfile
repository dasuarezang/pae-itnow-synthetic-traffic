# The MORFEO tools image: everything MORFEO needs on a machine, so that the machine only needs Docker.
#
#   Python 3.12 with the libraries of morfeo-python and morfeo-lab (pinned in requirements.txt)
#   the Docker client and buildx: kind and the lab use the Docker of the machine through its socket
#   kind and kubectl, pinned and checked
#   git (morfeo-lab bundle packs the code with it)
#
# The code of MORFEO is not copied in: the launchers (morfeo.ps1, morfeo) mount the repository on /work and the image
# runs it from there (PYTHONPATH). The image changes only when a tool or a library changes; its tag is docker/VERSION.
#
#   docker build -t morfeo/tools:$(cat docker/VERSION) docker        (the launchers do it when the image is missing)
FROM docker:28.5.1-cli AS docker-cli

FROM python:3.12.12-slim-bookworm
ARG TARGETARCH
ARG KIND_VERSION=0.27.0
ARG KUBECTL_VERSION=1.31.2

COPY --from=docker-cli /usr/local/bin/docker /usr/local/bin/docker
COPY --from=docker-cli /usr/local/libexec/docker/cli-plugins/docker-buildx /usr/local/libexec/docker/cli-plugins/docker-buildx

RUN apt-get update \
 && apt-get install -y --no-install-recommends git \
 && rm -rf /var/lib/apt/lists/*

COPY requirements.txt install_tools.py /opt/morfeo/
RUN pip install --no-cache-dir -r /opt/morfeo/requirements.txt \
 && python /opt/morfeo/install_tools.py --arch "${TARGETARCH}" --kind "${KIND_VERSION}" --kubectl "${KUBECTL_VERSION}"

COPY entrypoint.sh /usr/local/bin/morfeo-entrypoint
RUN chmod 0755 /usr/local/bin/morfeo-entrypoint

# MORFEO_CONTAINER tells the lab it runs here (morfeo_lab/container.py): it reaches the cluster through the kind network
ENV MORFEO_CONTAINER=1 \
    PYTHONPATH=/work/morfeo-python/src:/work/morfeo-lab \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    LANG=C.UTF-8
WORKDIR /work
ENTRYPOINT ["morfeo-entrypoint"]
CMD ["help"]
