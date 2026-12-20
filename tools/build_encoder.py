"""Однократная сборка локального кодировщика. В рабочем приложении PyTorch не нужен.

python tools/build_encoder.py path/to/snapshot
Исходные веса cointegrated/rubert-tiny2, ревизия e8ed3b0c8bbf4fb6984c3de043bf7d2f4e5969ae.
"""
import hashlib
import shutil
import sys
from pathlib import Path

import numpy as np
import onnxruntime as ort
import torch
from safetensors.torch import load_file
from transformers import BertConfig, BertModel


class Encoder(torch.nn.Module):
    def __init__(self, bert):
        super().__init__()
        self.bert = bert
        # Квантуем только словарь, каждый вектор со своим масштабом.
        weights = bert.embeddings.word_embeddings.weight.detach()
        scale = weights.abs().amax(1, keepdim=True).clamp(min=1e-12) / 127
        self.register_buffer("table", (weights / scale).round().to(torch.int8))
        self.register_buffer("scale", scale)

    def forward(self, ids, mask):
        x = self.table[ids].float() * self.scale[ids]
        attention = (1.0 - mask[:, None, None, :].float()) * -10000.
        output = self.bert(inputs_embeds=x, attention_mask=attention, return_dict=False)[0]
        return torch.nn.functional.normalize(output[:, 0, :], dim=-1)


def main(src: Path):
    dest = Path(__file__).resolve().parents[1] / "src/reportaudit/encoder"
    dest.mkdir(exist_ok=True)
    for name, digest in (
        ("model.safetensors", "26ebb6db2a68593c54c74902d7a74f332da66297693f965cc9f1b0af4abf3894"),
        ("tokenizer.json", "45cc9f974145661db6bc020795839d1dc371adc19a9c78b910393209b4fe5efc"),
    ):
        if hashlib.sha256((src / name).read_bytes()).hexdigest() != digest:
            raise SystemExit(f"Контрольная сумма {name} не совпала")
    config = BertConfig.from_json_file(str(src / "config.json"))
    config._attn_implementation = "eager"
    model = BertModel(config, add_pooling_layer=False)
    state = {k[5:]: v for k, v in load_file(src / "model.safetensors").items()
             if k.startswith("bert.") and k[5:] in model.state_dict()}
    model.load_state_dict(state, strict=True)
    encoder = Encoder(model).eval()
    ids = torch.tensor([[2, 253, 74, 3], [2, 169, 3, 0]])
    mask = (ids != 0).long()
    path = dest / "rubert.onnx"
    with torch.no_grad():
        torch.onnx.export(
            encoder, (ids, mask), str(path), input_names=["ids", "mask"], output_names=["features"],
            opset_version=17, dynamo=False, dynamic_axes={
                "ids": {0: "n", 1: "length"}, "mask": {0: "n", 1: "length"}, "features": {0: "n"},
            },
        )
        runtime = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
        sample = torch.tensor([[2, 331, 2551, 982, 1167, 3]])
        ones = torch.ones_like(sample)
        result = runtime.run(None, {"ids": sample.numpy(), "mask": ones.numpy()})[0]
        np.testing.assert_allclose(result, encoder(sample, ones).numpy(), atol=1e-5)
        reference = torch.nn.functional.normalize(model(sample, attention_mask=ones)[0][:, 0, :], dim=-1)
        print(f"cosine vs FP32 = {float(result[0] @ reference[0].numpy()):.6f}")
    shutil.copyfile(src / "tokenizer.json", dest / "tokenizer.json")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
