# Home Assistant add-on wrapper around the published MathQuest image.
# The image already contains /app (MathQuest) and python3; we only replace the
# entrypoint so /data/options.json becomes MATHQUEST_* environment variables.
FROM ghcr.io/kduchrow/mathquest:latest

COPY run.sh /run.sh
RUN chmod +x /run.sh

ENTRYPOINT ["/bin/sh", "/run.sh"]
