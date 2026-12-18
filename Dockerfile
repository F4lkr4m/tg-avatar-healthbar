FROM python:3.13-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY requirements-app.txt .
RUN pip install --no-cache-dir -r requirements-app.txt
COPY health/*.py health/
COPY scripts/render.py scripts/
COPY main.py .
USER 1000:1000
CMD ["python", "main.py", "start"]
