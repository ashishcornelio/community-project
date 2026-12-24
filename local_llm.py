"""
LearnSphere AI - Standalone Local GGUF Downloader & Runner
Downloads quantized .gguf models from Hugging Face Hub on demand and runs
local chat-completion inference via llama-cpp-python (no Ollama required).
"""

import glob
import logging
import os
import re
import threading
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

DEFAULT_GGUF_REPO = "Qwen/Qwen3-8B-GGUF"
DEFAULT_GGUF_FILE = "Qwen3-8B-Q4_K_M.gguf"
DEFAULT_MODELS_DIR = "gguf"
DEFAULT_GPU_LAYERS = -1
DEFAULT_CTX_SIZE = 4096

logger = logging.getLogger(__name__)

_DLL_DIRS_REGISTERED = False


def _register_windows_cuda_dll_dirs() -> None:
    """Ensure Windows can locate CUDA runtime DLLs (e.g. cublas64_*.dll) for ggml-cuda.dll."""
    global _DLL_DIRS_REGISTERED
    if _DLL_DIRS_REGISTERED or os.name != "nt" or not hasattr(os, "add_dll_directory"):
        return
    _DLL_DIRS_REGISTERED = True

    candidates = []
    cuda_root = os.environ.get("CUDA_PATH")
    if cuda_root:
        candidates.extend([os.path.join(cuda_root, "bin", "x64"), os.path.join(cuda_root, "bin")])

    toolkit_base = r"C:\Program Files\NVIDIA GPU Computing Toolkit\CUDA"
    if os.path.isdir(toolkit_base):
        for ver_dir in sorted(glob.glob(os.path.join(toolkit_base, "v*")), reverse=True):
            candidates.extend([os.path.join(ver_dir, "bin", "x64"), os.path.join(ver_dir, "bin")])

    for path in candidates:
        if os.path.isdir(path):
            try:
                os.add_dll_directory(path)
            except OSError:
                pass


def _parse_int_env(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        return default


def resolve_models_dir(models_dir: str | None = None) -> str:
    raw_dir = (models_dir or os.environ.get("LOCAL_MODELS_DIR") or DEFAULT_MODELS_DIR).strip()
    if os.path.isabs(raw_dir):
        return raw_dir
    return os.path.join(BASE_DIR, raw_dir)


def _clean_model_output(text: str) -> str:
    """Remove Qwen3 <think>...</think> reasoning blocks cleanly."""
    cleaned = re.sub(r"<think>.*?</think>", "", text or "", flags=re.DOTALL)
    # If generation hit max_tokens inside an unclosed <think> block, drop the tag prefix
    cleaned = re.sub(r"^<think>.*$", "", cleaned, flags=re.DOTALL)
    return cleaned.strip()


class LocalGGUFEngine:
    """Downloads and executes a local quantized .gguf LLM using llama-cpp-python."""

    def __init__(
        self,
        repo_id: str | None = None,
        filename: str | None = None,
        models_dir: str | None = None,
        n_gpu_layers: int | None = None,
        n_ctx: int | None = None,
    ):
        self.repo_id = (repo_id or os.environ.get("LOCAL_GGUF_REPO") or DEFAULT_GGUF_REPO).strip()
        self.filename = (filename or os.environ.get("LOCAL_GGUF_FILE") or DEFAULT_GGUF_FILE).strip()
        self.models_dir = resolve_models_dir(models_dir)
        self.n_gpu_layers = (
            n_gpu_layers if n_gpu_layers is not None else _parse_int_env("LOCAL_GPU_LAYERS", DEFAULT_GPU_LAYERS)
        )
        self.n_ctx = n_ctx if n_ctx is not None else _parse_int_env("LOCAL_CTX_SIZE", DEFAULT_CTX_SIZE)
        self.model_name = self.filename
        self._lock = threading.Lock()

        self.model_path = self._ensure_model_downloaded()
        self.llm = self._load_llama_model()

    def _ensure_model_downloaded(self) -> str:
        os.makedirs(self.models_dir, exist_ok=True)
        expected_path = os.path.join(self.models_dir, self.filename)
        if os.path.isfile(expected_path):
            return expected_path

        try:
            from huggingface_hub import hf_hub_download
        except ImportError as exc:
            raise ImportError(
                "huggingface-hub is required to auto-download local GGUF models. "
                "Install it with: pip install huggingface-hub"
            ) from exc

        print(f"[LocalGGUFEngine] Downloading {self.filename} from {self.repo_id} into {self.models_dir}...")
        downloaded_path = hf_hub_download(
            repo_id=self.repo_id,
            filename=self.filename,
            local_dir=self.models_dir,
        )
        return downloaded_path

    def _load_llama_model(self):
        _register_windows_cuda_dll_dirs()
        try:
            from llama_cpp import Llama
        except ImportError as exc:
            raise ImportError(
                "llama-cpp-python is required for local GGUF inference. "
                "Install it with: pip install llama-cpp-python"
            ) from exc

        load_options = {
            "model_path": self.model_path,
            "n_ctx": self.n_ctx,
            "n_gpu_layers": self.n_gpu_layers,
            "verbose": False,
        }
        if self.n_gpu_layers == 0:
            load_options.update(n_batch=128, n_ubatch=128, offload_kqv=False)

        try:
            return Llama(**load_options)
        except Exception as gpu_error:
            if self.n_gpu_layers == 0:
                raise

            logger.warning(
                "Local GGUF GPU initialization failed (%s); retrying with CPU-only inference.",
                gpu_error,
            )
            self.n_gpu_layers = 0
            load_options.update(
                n_gpu_layers=0,
                n_batch=128,
                n_ubatch=128,
                offload_kqv=False,
            )
            try:
                return Llama(**load_options)
            except Exception as cpu_error:
                raise RuntimeError(
                    f"Local GGUF initialization failed on GPU ({gpu_error}) "
                    f"and CPU ({cpu_error})."
                ) from cpu_error

    def chat(
        self,
        system_prompt: str,
        user_prompt: str,
        temperature: float = 0.3,
        max_tokens: int = 1024,
    ) -> dict:
        """Run a chat completion against the loaded .gguf model."""
        prompt_text = user_prompt
        if "qwen3" in self.model_name.lower() and "/no_think" not in prompt_text and "/think" not in prompt_text:
            prompt_text = f"{prompt_text}\n/no_think"

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt_text},
        ]
        with self._lock:
            completion = self.llm.create_chat_completion(
                messages=messages,
                temperature=temperature,
                max_tokens=max_tokens,
            )

        raw_content = (
            completion.get("choices", [{}])[0]
            .get("message", {})
            .get("content", "")
            or ""
        )
        content = _clean_model_output(raw_content)

        return {
            "text": content,
            "provider": "local_gguf",
            "model": self.model_name,
        }


if __name__ == "__main__":
    import time

    print("=== LearnSphere AI: Standalone Local GGUF Setup & Smoke Test ===")
    repo = (os.environ.get("LOCAL_GGUF_REPO") or DEFAULT_GGUF_REPO).strip()
    filename = (os.environ.get("LOCAL_GGUF_FILE") or DEFAULT_GGUF_FILE).strip()
    models_dir = resolve_models_dir()
    gpu_layers = _parse_int_env("LOCAL_GPU_LAYERS", DEFAULT_GPU_LAYERS)
    ctx_size = _parse_int_env("LOCAL_CTX_SIZE", DEFAULT_CTX_SIZE)

    print(f"Repository  : {repo}")
    print(f"GGUF File   : {filename}")
    print(f"Models Dir  : {models_dir}")
    print(f"GPU Layers  : {gpu_layers} (-1 = full offload, 0 = CPU only)")
    print(f"Context Size: {ctx_size}")

    _register_windows_cuda_dll_dirs()
    try:
        import llama_cpp
    except ImportError:
        print("llama-cpp-python is NOT installed yet.")
        print("CPU install : pip install llama-cpp-python huggingface-hub")
        print(
            "CUDA install: pip install llama-cpp-python huggingface-hub "
            "--extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cu124"
        )
        raise SystemExit(1)

    t0 = time.time()
    engine = LocalGGUFEngine(
        repo_id=repo,
        filename=filename,
        models_dir=models_dir,
        n_gpu_layers=gpu_layers,
        n_ctx=ctx_size,
    )
    print(f"Model loaded in {time.time() - t0:.2f}s from: {engine.model_path}")
    print(f"GPU Layers Used: {engine.n_gpu_layers} (-1 = full offload, 0 = CPU only)")
    supports_gpu = getattr(llama_cpp, "llama_supports_gpu_offload", None)
    if callable(supports_gpu):
        print(f"CUDA/GPU Offload Supported: {supports_gpu()}")

    t1 = time.time()
    reply = engine.chat(
        system_prompt="You are a concise Karnataka Class 10 Science tutor.",
        user_prompt="In two simple sentences, state Newton's Second Law of Motion.",
        temperature=0.2,
        max_tokens=150,
    )
    print(f"Inference completed in {time.time() - t1:.2f}s")
    print(f"Provider: {reply['provider']} | Model: {reply['model']}")
    print("Sample Output:\n" + reply["text"])
