"""Build the int8 BGE-M3 ONNX model used at runtime (also run in the Docker build stage).

Measured (150 invoices, 4 threads): size 2268 MB -> 569 MB, 720 -> 259 ms/doc, English P@10 0.98 -> 0.99,
Bangla P@10 0.97 -> 0.95, mean cosine to fp32 vectors 0.981. Quantising only MatMul leaves the ~1 GB word-embedding
table (a Gather) in fp32 (1362 MB), so Gather is quantised too.
Usage: python -m tools.quantize_bge_onnx /opt/models
"""
import os
import shutil
import sys
import tempfile
from pathlib import Path

MODEL = "BAAI/bge-m3"


def quantize(out_dir: str, gather: bool = True, per_channel: bool = False) -> Path:
    from huggingface_hub import snapshot_download
    from onnxruntime.quantization import QuantType, quantize_dynamic

    root = snapshot_download(MODEL, allow_patterns=["onnx/*"])
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        # The HF cache stores symlinks and `onnx` refuses symlinked external data: copy real files first.
        for f in ("model.onnx", "model.onnx_data"):
            shutil.copyfile(os.path.join(root, "onnx", f), os.path.join(tmp, f))
        target = out / "model_int8.onnx"
        quantize_dynamic(
            os.path.join(tmp, "model.onnx"), str(target), weight_type=QuantType.QInt8, per_channel=per_channel,
            op_types_to_quantize=["MatMul", "Gather"] if gather else ["MatMul"],
            extra_options={"MatMulConstBOnly": True},
        )
    shutil.copyfile(os.path.join(root, "onnx", "tokenizer.json"), out / "tokenizer.json")
    return target


if __name__ == "__main__":
    t = quantize(sys.argv[1] if len(sys.argv) > 1 else "/opt/models")
    print(f"wrote {t} ({t.stat().st_size / 1e6:.0f} MB)")
