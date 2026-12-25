# Home Assistant add-on wrapper around the published EulerQuest image.
# The image already contains /app (EulerQuest) and python3; we only replace the
# entrypoint so /data/options.json becomes MATHQUEST_* environment variables.
FROM ghcr.io/kduchrow/eulerquest:latest

COPY run.sh /run.sh
RUN chmod +x /run.sh

ENTRYPOINT ["/bin/sh", "/run.sh"]
