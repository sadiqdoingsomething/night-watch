FROM python:3.12-slim
WORKDIR /app
COPY nightwatch/ ./nightwatch/
COPY app.py ./
ENV PORT=8000
EXPOSE 8000
CMD ["python3", "app.py"]
