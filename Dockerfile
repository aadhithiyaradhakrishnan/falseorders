FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY falseorders ./falseorders
COPY jobscout ./jobscout
RUN pip install --no-cache-dir . && useradd --create-home app
USER app
EXPOSE 8000
CMD ["uvicorn", "falseorders.api:app", "--host", "0.0.0.0", "--port", "8000"]
