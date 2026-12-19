"""Phase B 显式上报接线回归：假 Provider 断言 record 参数 + 降级路径零抛。

加载配方沿用 test_notice_gate_handlers.py（importlib 直接加载仓根
__init__.py，无需运行中的 nonebot 实例）。
"""

from __future__ import annotations

import asyncio
import importlib.util
import unittest
from pathlib import Path
from types import SimpleNamespace

MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_su_record", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def _fake_core(provider) -> SimpleNamespace:
    async def call_provider_safe(func, *args, **kwargs):
        return await func(*args, **kwargs)

    return SimpleNamespace(
        registry=SimpleNamespace(get_stats_provider=lambda name: provider),
        call_provider_safe=call_provider_safe,
    )


class SuRecordTests(unittest.TestCase):
    def setUp(self):
        self._orig_core = MODULE.core
        self.addCleanup(setattr, MODULE, "core", self._orig_core)

    def test_record_called_with_contract_kwargs(self):
        calls = []

        class FakeProvider:
            async def record(self, **kwargs):
                calls.append(kwargs)
                return {"queued": 1}

        MODULE.core = _fake_core(FakeProvider())
        asyncio.run(
            MODULE._su_record(
                MODULE.NOTICE_KIND_LABELS[MODULE.NOTICE_KIND_WELCOME],
                trigger_user=123,
                trigger_group=456,
            )
        )
        self.assertEqual(
            calls,
            [
                {
                    # 钉死真源值：NOTICE_KIND_LABELS 漂移时本断言必须报警。
                    "feature": "入群欢迎",
                    "plugin": "Amia-plugin-welcome",
                    "delta": 1,
                    "source": "explicit",
                    "trigger_user": "123",
                    "trigger_group": "456",
                }
            ],
        )

    def test_missing_core_or_provider_degrades_silently(self):
        MODULE.core = None
        asyncio.run(MODULE._su_record(MODULE.NOTICE_KIND_LABELS[MODULE.NOTICE_KIND_LEAVE]))
        MODULE.core = _fake_core(None)
        asyncio.run(
            MODULE._su_record(
                MODULE.NOTICE_KIND_LABELS[MODULE.NOTICE_KIND_LEAVE], trigger_user=1
            )
        )


if __name__ == "__main__":
    unittest.main()
