FROM python:3.13.18-slim-bookworm
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --locked --no-install-project
COPY src ./src
RUN uv sync --locked
COPY examples ./examples
COPY tests ./tests
COPY contracts ./contracts
COPY scripts ./scripts
RUN chmod -R a+rX /app
ENV PATH="/app/.venv/bin:${PATH}"
CMD ["pytest", "tests/framework", "-q"]
