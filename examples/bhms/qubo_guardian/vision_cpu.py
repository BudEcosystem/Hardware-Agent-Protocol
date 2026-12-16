"""Optional inference-only acceleration for the local Grounding DINO decoder.

Imported only after a CPU detector has been loaded. No global patches, changed
weights, proposal pruning or changes to the processor and scoring thresholds.
"""
from __future__ import annotations

import logging

import torch
from torch import nn


class _DecoderAttention(nn.Module):
    """Avoid materializing per-head score matrices that the detector discards."""

    def __init__(self, layer: nn.Module):
        super().__init__()
        self.layer = layer

    def forward(self, queries, keys, values, attention_mask=None, output_attentions=False):
        layer = self.layer
        if self.training or not torch.is_inference_mode_enabled() or attention_mask is not None:
            return layer(queries, keys, values, attention_mask, output_attentions)

        def heads(tensor):
            return tensor.unflatten(-1, (layer.num_attention_heads, layer.attention_head_size)).transpose(1, 2)

        context = nn.functional.scaled_dot_product_attention(
            heads(layer.query(queries)), heads(layer.key(keys)), heads(layer.value(values)),
        )
        projected = layer.out_proj(context.transpose(1, 2).flatten(2))
        # The HF 4.57.1 decoder always unpacks a pair internally, even when the
        # top-level detector has output_attentions disabled and drops the weights.
        return (projected, None) if output_attentions else (projected,)


def enable_cpu_attention(model, inputs, reference) -> bool:
    """Keep the optimized path only after checking all warm-up proposals against the original."""
    import transformers

    if (transformers.__version__ != "4.57.1" or model.training or model.config.output_attentions
            or not hasattr(nn.functional, "scaled_dot_product_attention")):
        return False
    original = []
    enabled = False
    try:
        for block in model.model.decoder.layers:
            original.append((block, block.self_attn))
            block.self_attn = _DecoderAttention(block.self_attn).eval()
        with torch.inference_mode():
            trial = model(**inputs)
            enabled = bool(original) and all(
                torch.allclose(a, b, rtol=0, atol=1e-4)
                for a, b in ((trial.logits.sigmoid(), reference.logits.sigmoid()),
                             (trial.pred_boxes, reference.pred_boxes))
            )
    except (AttributeError, RuntimeError, TypeError, ValueError):
        logging.getLogger(__name__).warning("CPU attention probe failed. Keeping the original detector.")
    finally:
        if not enabled:
            for block, layer in original:
                block.self_attn = layer
    return enabled
