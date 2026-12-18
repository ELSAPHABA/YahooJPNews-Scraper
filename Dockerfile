FROM python:3.11-slim
WORKDIR /app
ENV PYTHONUNBUFFERED=1 PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock && scrapling install
COPY pyproject.toml README.md ./
COPY src ./src
COPY docker-entrypoint.sh ./
RUN pip install --no-cache-dir --no-deps . && pip check && chmod +x docker-entrypoint.sh
ENTRYPOINT ["./docker-entrypoint.sh"]
