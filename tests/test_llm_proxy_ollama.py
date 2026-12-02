"""Ollama compatibility helpers for Llama Chat /props shim."""
from __future__ import annotations

import unittest

from app.api.routes_llm_proxy import _synthetic_props, is_ollama_backend, llm_origin


class OllamaProxyTests(unittest.TestCase):
    def test_detect_ollama_port(self):
        self.assertTrue(is_ollama_backend("http://127.0.0.1:11434/v1"))
        self.assertTrue(is_ollama_backend("http://localhost:11434/v1"))
        self.assertFalse(is_ollama_backend("http://127.0.0.1:8080/v1"))

    def test_llm_origin_strips_v1(self):
        self.assertEqual(llm_origin("http://127.0.0.1:11434/v1"), "http://127.0.0.1:11434")

    def test_synthetic_props_shape(self):
        props = _synthetic_props("qwen2.5:1.5b")
        self.assertEqual(props["model_alias"], "qwen2.5:1.5b")
        self.assertEqual(props["build_info"], "ollama-compat")
        self.assertIn("n_ctx", props["default_generation_settings"])
        self.assertTrue(props["chat_template"])


if __name__ == "__main__":
    unittest.main()
