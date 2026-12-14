# Runpod PyTorch 2.8 / CUDA 12.8 image selected by user.
FROM runpod/pytorch:1.5.0-cu1281-torch280-ubuntu2404
ARG ST_VERSION
ARG TRANSFORMERS_VERSION
ARG TOKENIZERS_VERSION
ARG MODEL_REVISION
RUN test -n "$ST_VERSION" && test -n "$TRANSFORMERS_VERSION" \
    && test -n "$TOKENIZERS_VERSION" && test -n "$MODEL_REVISION" || \
    (echo 'ERROR: supply production package versions + immutable model revision' && exit 1)
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HF_HUB_DISABLE_TELEMETRY=1 HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 \
    TOKENIZERS_PARALLELISM=false MODEL_PATH=/opt/models/bge-reranker-v2-m3 \
    MODEL_REVISION=${MODEL_REVISION}
WORKDIR /app
RUN python -m pip install --no-cache-dir \
    "runpod==1.7.9" "sentence-transformers==${ST_VERSION}" \
    "transformers==${TRANSFORMERS_VERSION}" "tokenizers==${TOKENIZERS_VERSION}" \
    && python -c 'import torch; assert torch.__version__.startswith("2.8.0"), torch.__version__'
RUN HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0 python -c \
    'import os; from huggingface_hub import snapshot_download; snapshot_download(repo_id="BAAI/bge-reranker-v2-m3", revision=os.environ["MODEL_REVISION"], local_dir=os.environ["MODEL_PATH"])'
COPY handler.py validation.py ./
CMD ["python", "-u", "handler.py"]
