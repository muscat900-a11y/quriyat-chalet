FROM python:3.12-slim
WORKDIR /app
COPY app.py index.html schedule.json ./
ENV DATA_DIR=/data PORT=8080
VOLUME /data
EXPOSE 8080
CMD ["python","app.py"]
