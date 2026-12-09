FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/tax_ledger /src/services/tax_ledger
RUN pip install --no-cache-dir /src/libs/common /src/services/tax_ledger
COPY services/tax_ledger/migrations /app/migrations
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "--factory", "tax_ledger.api:get_app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
