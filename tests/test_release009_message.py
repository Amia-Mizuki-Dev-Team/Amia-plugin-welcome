from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace
import unittest


MODULE_PATH = Path(__file__).resolve().parents[1] / "__init__.py"
SPEC = importlib.util.spec_from_file_location("amia_welcome_release009", MODULE_PATH)
if SPEC is None or SPEC.loader is None:
    raise RuntimeError("unable to load welcome plugin")
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


class Release009WelcomeTests(unittest.TestCase):
    def test_member_cq_preserves_virtual_string_id(self) -> None:
        event = SimpleNamespace(group_id="group-r009", user_id="user-openid-r009")
        value = MODULE._member_cq(event, "add")
        self.assertEqual(value, "[CQ:member,type=add,group_id=group-r009,user_id=user-openid-r009]")


if __name__ == "__main__":
    unittest.main()
