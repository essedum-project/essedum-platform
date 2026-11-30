"""Framework integrations. Hugging Face is optional: if transformers is missing, the
callback still works when driven by hand (its methods take the same arguments)."""
import os
from typing import Any, Dict, Optional

from . import checkpoint
from .metrics import log_metric

try:  # pragma: no cover - depends on the installed image
    from transformers import TrainerCallback as _Base
except Exception:  # noqa: BLE001
    _Base = object


def _last_metrics(state: Any) -> Dict[str, Any]:
    history = getattr(state, "log_history", None) or []
    for entry in reversed(history):
        if "loss" in entry:
            return {"loss": entry["loss"]}
    return {}


class EssedumCallback(_Base):
    """Durability for the standard Hugging Face Trainer.

        trainer.add_callback(EssedumCallback())

    on_log forwards numeric logs as metrics. on_save uploads the Trainer's checkpoint
    directory through the checkpoint manager. To resume, pass the path that
    resume_dir() returns to trainer.train(resume_from_checkpoint=...).
    """

    def on_log(self, args, state, control, logs: Optional[Dict[str, Any]] = None, **kwargs):
        for name, value in (logs or {}).items():
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                log_metric(name, value, state.global_step)
        return control

    def on_save(self, args, state, control, **kwargs):
        local = os.path.join(args.output_dir, f"checkpoint-{state.global_step}")
        if os.path.isdir(local):
            checkpoint.save_directory(local, step=state.global_step,
                                      metrics=_last_metrics(state))
        return control

    @staticmethod
    def resume_dir(dest_dir: str) -> Optional[str]:
        """Download the latest checkpoint into dest_dir. Returns the path, or None if there is none."""
        return dest_dir if checkpoint.download_latest(dest_dir) is not None else None
