"""MTaaS smoke trainer. No dataset and no ML library needed.
Entry point: python -m essedum_train.run smoke_train:main
"""
import json
import subprocess
import sys
import time

from essedum_train.errors import PermanentError


def say(session, msg):
    print(msg, flush=True)
    session.log(msg)


def gpu_report(session, burn_seconds):
    try:
        out = subprocess.run(["nvidia-smi", "-L"], capture_output=True, text=True, timeout=30)
        say(session, "nvidia-smi -L: " + ((out.stdout or out.stderr).strip() or "no output"))
    except FileNotFoundError:
        say(session, "nvidia-smi: not in this image (normal for a CPU pod)")
    try:
        import torch
    except ImportError:
        say(session, "torch: not installed (CUDA check skipped)")
        return
    say(session, f"torch {torch.__version__} cuda_available={torch.cuda.is_available()} devices={torch.cuda.device_count()}")
    if torch.cuda.is_available():
        say(session, f"device 0: {torch.cuda.get_device_name(0)}")
        if burn_seconds > 0:
            a = torch.randn(4096, 4096, device="cuda")
            end = time.time() + burn_seconds
            while time.time() < end:
                (a @ a).sum().item()
            say(session, f"GPU busy-loop finished ({burn_seconds}s)")


def eat_memory(session):
    say(session, "mode=oom: allocating memory until the container is killed")
    hog = []
    while True:
        hog.append(bytearray(50 * 1024 * 1024))
        time.sleep(0.05)


def main(session):
    p = session.ctx.params
    epochs = int(p.get("epochs", 2))
    per_epoch = int(p.get("steps_per_epoch", 20))
    delay = float(p.get("step_seconds", 2))
    every = int(p.get("checkpoint_every", 10))
    mode = str(p.get("mode", "normal"))
    crash_at = int(p.get("crash_at_step", 25))
    total = epochs * per_epoch

    say(session, f"run={session.ctx.run_id} attempt={session.ctx.attempt} steps={total} mode={mode} "
                 f"resume_from={session.ctx.resume_from or '-'}")
    gpu_report(session, int(p.get("gpu_burn_seconds", 0)))

    if mode == "permanent_error":
        raise PermanentError("mode=permanent_error: simulated bad parameters")
    if mode == "oom":
        eat_memory(session)

    start, loss = 0, 1.0
    resume = session.resume_state()
    if resume is not None:
        state = json.loads(resume.files["state.json"])
        start, loss = state["step"] + 1, state["loss"]
        say(session, f"RESUMED from checkpoint step {resume.step}; continuing at step {start}")

    for step in range(start, total):
        loss = loss * 0.97 + 0.001
        session.log_metric("loss", round(loss, 6), step)
        say(session, f"step {step}/{total - 1} loss={loss:.4f}")
        if step % every == 0:
            session.save_checkpoint({"state.json": json.dumps({"step": step, "loss": loss}).encode()},
                                    step=step, metrics={"loss": loss}, epoch=step // per_epoch, wait=True)
            say(session, f"checkpoint saved at step {step}")
        if step == crash_at and (mode == "crash_always" or (mode == "crash_once" and session.ctx.attempt == 1)):
            say(session, f"simulated crash at step {step}")
            sys.exit(1)
        time.sleep(delay)
    say(session, "done")
