FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY services/tax_ledger_ui /src/services/tax_ledger_ui
RUN pip install --no-cache-dir /src/services/tax_ledger_ui
USER 10001
EXPOSE 8001
CMD ["uvicorn", "tax_ledger_ui.app:app", "--host", "0.0.0.0", "--port", "8001", "--proxy-headers"]
