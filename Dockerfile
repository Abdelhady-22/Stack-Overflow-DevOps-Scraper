FROM python:3.12-slim

WORKDIR /app

# Install dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy source code
COPY *.py ./
COPY so_config.yaml .

# Create output directories
RUN mkdir -p so_raw so_staging so_processed logs

# .env should be mounted at runtime
# docker run --env-file .env ...

ENTRYPOINT ["python", "so_run_all.py"]
