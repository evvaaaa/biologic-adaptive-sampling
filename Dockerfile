FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project
COPY src ./src
RUN uv sync --locked --no-dev --no-editable \
    && useradd --create-home --uid 10001 queueserver \
    && mkdir -p /data /home/queueserver/.ipython/profile_default \
    && chown -R queueserver:queueserver /data /home/queueserver/.ipython

COPY --chown=queueserver:queueserver startup /home/queueserver/.ipython/profile_default/startup
USER queueserver
CMD ["start-re-manager", "--ipython-dir", "/home/queueserver/.ipython", \
     "--use-ipython-kernel", "ON", \
     "--redis-addr", "redis:6379", "--redis-name-prefix", "biologic", \
     "--existing-plans-devices", "/data/existing_plans_and_devices.yaml", \
     "--user-group-permissions", "/home/queueserver/.ipython/profile_default/startup/user_group_permissions.yaml", \
     "--device-max-depth", "2", \
     "--zmq-control-addr", "tcp://*:60615", \
     "--zmq-info-addr", "tcp://*:60625", \
     "--zmq-publish-console", "ON"]
