FROM python:3.12-slim
WORKDIR /app
COPY brain/ brain/
COPY web/ web/
COPY run.py .
RUN mkdir -p /app/data && chown 10001:10001 /app/data
USER 10001:10001
ENV APP_HOST=0.0.0.0 APP_PORT=8787 DATA_DIR=/app/data
EXPOSE 8787
CMD ["python", "-B", "-X", "utf8", "run.py"]
