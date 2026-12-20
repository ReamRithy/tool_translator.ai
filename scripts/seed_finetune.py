"""Select a profile's fine-tuned Seed-VC weights in the serialized inference worker."""
import hashlib
from pathlib import Path
import re


def checkpoint_path(directory, checkpoint):
    if not isinstance(checkpoint, str) or not re.fullmatch(r"[0-9a-f]{64}", checkpoint):
        raise ValueError("Invalid fine-tuned Seed-VC model ID.")
    return Path(directory) / "finetuned" / (checkpoint + ".safetensors")


def file_digest(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


class FineTunedWeights:
    """Only the flow model changes. Cached speaker and content features stay valid."""
    def __init__(self, cfm, base_file):
        self.cfm = cfm
        self.base_file = Path(base_file)
        self.base_digest = None
        self.originals = {}
        self.active = ""
        self.reference = ""

    def select(self, checkpoint, reference_digest):
        if checkpoint == self.active:
            if checkpoint and reference_digest != self.reference:
                raise ValueError("The recording does not match this fine-tuned voice.")
            return

        import torch
        parameters = dict(self.cfm.named_parameters())
        updates = {}
        if checkpoint:
            from safetensors import safe_open
            path = checkpoint_path(self.base_file.parent.parent, checkpoint)
            if not path.is_file() or file_digest(path) != checkpoint:
                raise ValueError("The fine-tuned Seed-VC model is missing or damaged.")
            if not self.base_digest:
                self.base_digest = file_digest(self.base_file)
            with safe_open(str(path), framework="pt", device="cpu") as weights:
                meta = weights.metadata() or {}
                if meta.get("base_sha256") != self.base_digest:
                    raise ValueError("This voice needs a different Seed-VC base model.")
                if meta.get("reference_sha256") != reference_digest:
                    raise ValueError("The recording does not match this fine-tuned voice.")
                for name in weights.keys():
                    tensor = weights.get_tensor(name)
                    if (name not in parameters or tensor.shape != parameters[name].shape
                            or not tensor.is_floating_point() or not torch.isfinite(tensor).all()):
                        raise ValueError("Invalid fine-tuned Seed-VC weights.")
                    updates[name] = tensor
                if not updates:
                    raise ValueError("The fine-tuned Seed-VC model is empty.")

        # Restore before switching, even if two profiles update different layers.
        with torch.no_grad():
            for name, original in self.originals.items():
                parameters[name].copy_(original)
            self.originals.clear()
            for name, value in updates.items():
                self.originals[name] = parameters[name].detach().to("cpu", copy=True)
                parameters[name].copy_(value)
        self.active = checkpoint
        self.reference = reference_digest
