FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/quotes_api /src/services/quotes_api
RUN pip install --no-cache-dir /src/libs/common /src/services/quotes_api
USER 10001
EXPOSE 8097
HEALTHCHECK --interval=30s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8097/health')"
CMD ["uvicorn", "--factory", "quotes_api.app:get_app", "--host", "0.0.0.0", "--port", "8097", "--proxy-headers"]
