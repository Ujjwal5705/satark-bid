"""Runs the official Patram 1.5 weights on one Modal GPU, behind an OpenAI compatible address.

    uvx modal run deploy/modal_app.py::download    fetch the weights once, on a machine without GPU
    uvx modal deploy deploy/modal_app.py           start serving
    uvx modal app stop patram15                    stop serving

The first request wakes the server. Without work for five minutes it goes back to sleep and costs nothing.

It follows vllm_patch/launch_vllm.sh of the model repository: vLLM 0.30.0, bfloat16 and 32,768 tokens of
context. Two Modal secrets are needed. huggingface-secret holds HF_TOKEN for an account that accepted the
terms of the model, and patram-server-key holds VLLM_API_KEY, the key that clients have to send.
"""

import json
import subprocess

import modal

REPO = "bharatgenai/Patram1.5-7B"
REVISION = "02bef1fe7f87ee19288aacca852a7314567e3d96"
NAME = "Patram1.5-7B"
MODEL = f"/weights/{NAME}"
MODELS = "/usr/local/lib/python3.12/dist-packages/vllm/model_executor/models"
MINUTES = 60

app = modal.App("patram15")
weights = modal.Volume.from_name("patram15-weights", create_if_missing=True)
light = modal.Image.debian_slim(python_version="3.12").pip_install("huggingface_hub")
# the image only has python3, and Modal looks for python
serving = modal.Image.from_registry(
    "vllm/vllm-openai:v0.30.0",
    setup_dockerfile_commands=["RUN command -v python || ln -s $(command -v python3) /usr/local/bin/python"],
).entrypoint([])


@app.function(image=light, volumes={"/weights": weights}, timeout=40 * MINUTES, cpu=2, memory=4096,
              secrets=[modal.Secret.from_name("huggingface-secret", required_keys=["HF_TOKEN"])])
def download():
    from huggingface_hub import snapshot_download

    snapshot_download(REPO, revision=REVISION, local_dir=MODEL)
    weights.commit()
    print(subprocess.run(["du", "-sh", MODEL], capture_output=True, text=True).stdout)


@app.server(image=serving, gpu="L40S", cpu=4, memory=32768, volumes={"/weights": weights.read_only()},
            secrets=[modal.Secret.from_name("patram-server-key", required_keys=["VLLM_API_KEY"])],
            port=8000, unauthenticated=True, startup_timeout=15 * MINUTES, scaledown_window=5 * MINUTES,
            max_containers=1, target_concurrency=32)
class Patram:
    @modal.enter()
    def start(self):
        patch = f"{MODEL}/vllm_patch"
        subprocess.run(["cp", f"{patch}/patram15_vllm0.30.0_patched.py", f"{MODELS}/patram15.py"], check=True)
        subprocess.run(["python3", f"{patch}/register_arch.py"], check=True)
        self.server = subprocess.Popen([
            "vllm", "serve", MODEL, "--served-model-name", NAME, "--host", "0.0.0.0", "--port", "8000",
            "--dtype", "bfloat16", "--max-model-len", "32768", "--gpu-memory-utilization", "0.90",
            # the default on this GPU is 2048, less than one page image needs
            "--max-num-batched-tokens", "8192",
            "--limit-mm-per-prompt", json.dumps({"image": 5, "video": 0}),
            "--chat-template", f"{patch}/chat_template_trained.jinja", "--trust-remote-code"])

    @modal.exit()
    def stop(self):
        self.server.terminate()
