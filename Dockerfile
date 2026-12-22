FROM python:3.12-slim
WORKDIR /app
COPY app.py recording.py index.html /app/
RUN mkdir /data && chown 10001:10001 /data
USER 10001:10001
ENV PYTHONUNBUFFERED=1 DATA_DIR=/data
EXPOSE 5055
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:5055/health',timeout=3)"
CMD ["python", "/app/app.py"]
