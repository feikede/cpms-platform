# Build-Kontext ist das Repo-Root (siehe compose.yml).
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY libs/common /src/libs/common
COPY services/cpms /src/services/cpms
COPY services/cpms/migrations /app/migrations
RUN pip install --no-cache-dir /src/libs/common /src/services/cpms
USER 10001
EXPOSE 8098
ENTRYPOINT ["cpms"]
CMD ["api"]
