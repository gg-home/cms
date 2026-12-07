"""Exercise the translation refresh boundary without requiring Home Assistant Core."""
import ast
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

ROOT = Path(__file__).resolve().parents[1] / "custom_components" / "cms"


class TranslationCacheTests(unittest.IsolatedAsyncioTestCase):
    def helper(self, translation):
        tree = ast.parse((ROOT / "translation_cache.py").read_text(encoding="utf-8"))
        func = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef))
        namespace = {"DOMAIN": "cms", "translation": translation, "_LOGGER": logging.getLogger(__name__)}
        exec(compile(ast.Module(body=[func], type_ignores=[]), "<translation refresh>", "exec"), namespace)
        return namespace["async_refresh_translations"]

    async def test_refresh_only_cms_and_preload(self):
        hass = object()
        api = SimpleNamespace(async_invalidate_translations=Mock(), async_load_integrations=AsyncMock())
        await self.helper(api)(hass)
        api.async_invalidate_translations.assert_called_once_with(hass, {"cms"})
        api.async_load_integrations.assert_awaited_once_with(hass, {"cms"})

    async def test_older_core_does_not_use_private_cache(self):
        api = SimpleNamespace(async_load_integrations=AsyncMock())
        await self.helper(api)(object())
        api.async_load_integrations.assert_not_awaited()

    async def test_translation_failure_does_not_interrupt_control(self):
        api = SimpleNamespace(async_invalidate_translations=Mock(side_effect=RuntimeError("test")),
                              async_load_integrations=AsyncMock())
        with self.assertLogs(__name__, level="WARNING"):
            await self.helper(api)(object())
        api.async_load_integrations.assert_not_awaited()

    def test_setup_invokes_refresh(self):
        tree = ast.parse((ROOT / "__init__.py").read_text(encoding="utf-8"))
        setup = next(n for n in tree.body if isinstance(n, ast.AsyncFunctionDef)
                     and n.name == "async_setup_entry")
        self.assertTrue(any(isinstance(n, ast.Await) and isinstance(n.value, ast.Call)
                            and isinstance(n.value.func, ast.Name)
                            and n.value.func.id == "async_refresh_translations"
                            for n in ast.walk(setup)))
