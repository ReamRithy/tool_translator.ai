"""Bounded inference-only memoization for unchanged Seed-VC reference tensors."""
from collections import OrderedDict
import hashlib
import math


def content_key(value):
    if hasattr(value, "detach"):
        value = value.detach().cpu().contiguous().numpy()
    if hasattr(value, "tobytes") and hasattr(value, "shape"):
        return (str(value.dtype), tuple(value.shape), hashlib.sha256(value.tobytes()).digest())
    if isinstance(value, (tuple, list)):
        return tuple(content_key(item) for item in value)
    if isinstance(value, dict):
        return tuple((key, content_key(item)) for key, item in sorted(value.items()))
    return value


class TensorFunctionCache:
    """Two slots retain the reference when source/reference calls alternate."""
    def __init__(self, function, max_entries=2):
        self.function = function
        self.max_entries = max_entries
        self.values = OrderedDict()
        self.hits = 0

    def __call__(self, *args, **kwargs):
        key = content_key((args, kwargs))
        if key in self.values:
            self.hits += 1
            self.values.move_to_end(key)
            return self.values[key]
        result = self.function(*args, **kwargs)
        self.values[key] = result
        while len(self.values) > self.max_entries:
            self.values.popitem(last=False)
        return result


def short_whisper_semantic(original):
    """Fast-mode encoder: avoid running 30 seconds of padding for a short line.

    The pinned Whisper encoder requires matching position-table/input lengths.
    Temporarily shorten both; retain real audio plus 320 ms of context, then
    restore the original model so Quality mode still follows upstream behavior.
    The caller serializes inference and keeps short/full feature caches apart.
    """
    captured = dict(zip(original.__code__.co_freevars,
                        (cell.cell_contents for cell in original.__closure__ or ())))
    model = captured.get("whisper_model")
    extractor = captured.get("whisper_feature_extractor")
    if model is None or extractor is None:
        return original

    def encode(waves):
        import torch
        encoder = model.encoder
        full_positions = encoder.config.max_source_positions
        positions = min(full_positions, max(64, math.ceil(waves.size(-1) / 320) + 16))
        if positions == full_positions:
            return original(waves)
        inputs = extractor([waves.squeeze(0).cpu().numpy()], return_tensors="pt", return_attention_mask=True)
        features = inputs.input_features[..., :positions * 2]
        embedding = encoder.embed_positions
        try:
            encoder.config.max_source_positions = positions
            encoder.embed_positions = torch.nn.Embedding.from_pretrained(embedding.weight[:positions].detach(), freeze=True)
            output = encoder(features.to(device=embedding.weight.device, dtype=encoder.dtype),
                             head_mask=None, output_attentions=False, output_hidden_states=False, return_dict=True)
            return output.last_hidden_state.to(torch.float32)[:, :waves.size(-1) // 320 + 1]
        finally:
            encoder.config.max_source_positions = full_positions
            encoder.embed_positions = embedding

    return encode
