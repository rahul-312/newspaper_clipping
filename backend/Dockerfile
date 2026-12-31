FROM python:3.13-slim
WORKDIR /app
RUN apt-get update && apt-get install -y --no-install-recommends libgl1 libglib2.0-0 libgomp1 && rm -rf /var/lib/apt/lists/*
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd -u 10001 -m press && mkdir /app/data && chown press /app/data
COPY *.py ./
USER press
CMD ["uvicorn","main:app","--host","0.0.0.0","--port","8000"]
