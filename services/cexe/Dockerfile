FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/cexe /src/services/cexe
RUN pip install --no-cache-dir /src/libs/common /src/services/cexe
COPY services/cexe/migrations /app/migrations
USER 10001
EXPOSE 8099
HEALTHCHECK --interval=15s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8099/health')"
# Genau ein Worker: Idempotenz und MOCK-Konto verlassen sich auf DB-Transaktionen, nicht auf Prozess-Speicher
CMD ["uvicorn", "--factory", "cexe.api:get_app", "--host", "0.0.0.0", "--port", "8099"]
