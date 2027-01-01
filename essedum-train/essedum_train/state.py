"""Training state helpers: fixed file names for a checkpoint's model, optimizer and RNG state (design: Durability).

    ckpt/000012000/model.safetensors   model weights (safetensors)
    ckpt/000012000/optimizer.pt        optimizer state (torch.save)
    ckpt/000012000/rng_state.pt        python, numpy and torch RNG state, so a resumed run continues the same sequence

torch, safetensors and numpy are imported only when used, so the SDK still installs without them.
rng_state.pt is a pickle. It is read only from the run's own checkpoint, after the manifest SHA-256 check.
"""
import io
import pickle
import random

MODEL_FILE = "model.safetensors"
OPTIMIZER_FILE = "optimizer.pt"
RNG_FILE = "rng_state.pt"


def _state_dict(model):
    return model.state_dict() if hasattr(model, "state_dict") else model


def model_to_bytes(model) -> bytes:
    """model: a torch module or a {name: tensor} state dict. Shared tensors must be cloned first (safetensors rule)."""
    from safetensors.torch import save
    return save({k: v.detach().contiguous() for k, v in _state_dict(model).items()})


def load_model(model, data: bytes):
    """Loads model.safetensors bytes into a module. Returns the state dict."""
    from safetensors.torch import load
    state = load(data)
    model.load_state_dict(state)
    return state


def optimizer_to_bytes(optimizer) -> bytes:
    import torch
    buf = io.BytesIO()
    torch.save(optimizer.state_dict(), buf)
    return buf.getvalue()


def load_optimizer(optimizer, data: bytes):
    import torch
    optimizer.load_state_dict(torch.load(io.BytesIO(data), map_location="cpu", weights_only=True))


def capture_rng() -> bytes:
    state = {"python": random.getstate()}
    try:
        import numpy
        state["numpy"] = numpy.random.get_state()
    except ImportError:
        pass
    try:
        import torch
        state["torch"] = torch.get_rng_state()
        if torch.cuda.is_available():
            state["torch_cuda"] = torch.cuda.get_rng_state_all()
    except ImportError:
        pass
    return pickle.dumps(state)


def restore_rng(data: bytes):
    state = pickle.loads(data)
    random.setstate(state["python"])
    if "numpy" in state:
        import numpy
        numpy.random.set_state(state["numpy"])
    if "torch" in state:
        import torch
        torch.set_rng_state(state["torch"])
        if "torch_cuda" in state and torch.cuda.is_available():
            torch.cuda.set_rng_state_all(state["torch_cuda"])


def training_files(model, optimizer=None, extra: dict = None) -> dict:
    """The checkpoint file set: model, optimizer (when given), RNG state, plus any extra {name: bytes}."""
    files = {MODEL_FILE: model_to_bytes(model), RNG_FILE: capture_rng()}
    if optimizer is not None:
        files[OPTIMIZER_FILE] = optimizer_to_bytes(optimizer)
    files.update(extra or {})
    return files


def restore_files(files: dict, model, optimizer=None):
    """Applies a loaded checkpoint ({name: bytes}) to the model, optimizer and RNGs."""
    if MODEL_FILE in files:
        load_model(model, files[MODEL_FILE])
    if optimizer is not None and OPTIMIZER_FILE in files:
        load_optimizer(optimizer, files[OPTIMIZER_FILE])
    if RNG_FILE in files:
        restore_rng(files[RNG_FILE])
