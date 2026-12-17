# ---- stage 1: download the official fp32 BGE-M3 ONNX (2.2 GB) and quantise it to int8 (0.57 GB).
#      Nothing from this stage except the result is copied into the final image.
FROM python:3.12-slim AS quantizer
ENV HF_HOME=/opt/hf PYTHONPATH=/q
WORKDIR /q
RUN pip install --no-cache-dir onnx onnxruntime huggingface_hub numpy
COPY tools/__init__.py tools/quantize_bge_onnx.py tools/
RUN python -m tools.quantize_bge_onnx /models

# ---- stage 2: runtime
FROM python:3.12-slim
RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr tesseract-ocr-eng libgl1 libglib2.0-0 \
    && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=quantizer /models /opt/models
COPY . .
ENV PYTHONPATH=/app
RUN useradd -m app && mkdir -p /data/uploads && chown app /data/uploads
USER app
