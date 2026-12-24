import sys
import types
import unittest
from unittest.mock import patch

from local_llm import LocalGGUFEngine


class LocalGGUFEngineTests(unittest.TestCase):
    def test_retries_cpu_only_after_gpu_initialization_failure(self):
        calls = []

        class FakeLlama:
            def __new__(cls, **options):
                calls.append(options)
                if options["n_gpu_layers"] != 0:
                    raise RuntimeError("CUDA out of memory")
                return object()

        engine = object.__new__(LocalGGUFEngine)
        engine.model_path = "model.gguf"
        engine.n_ctx = 4096
        engine.n_gpu_layers = -1

        with patch.dict(sys.modules, {"llama_cpp": types.SimpleNamespace(Llama=FakeLlama)}):
            with patch("local_llm._register_windows_cuda_dll_dirs"):
                engine._load_llama_model()

        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1]["n_gpu_layers"], 0)
        self.assertFalse(calls[1]["offload_kqv"])
        self.assertEqual(engine.n_gpu_layers, 0)


if __name__ == "__main__":
    unittest.main()
