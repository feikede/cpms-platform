FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/csig /src/services/csig
RUN pip install --no-cache-dir /src/libs/common /src/services/csig
COPY services/csig/csig.yaml /app/csig.yaml
USER 10001
CMD ["csig"]
