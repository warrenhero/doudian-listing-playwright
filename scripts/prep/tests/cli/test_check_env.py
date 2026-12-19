import unittest
from unittest import mock

import cli.check_env as ce


class CheckBaseTest(unittest.TestCase):
    def call(self, binding, token=None):
        seen = []
        with mock.patch.object(ce, "read_binding", return_value=binding), \
                mock.patch.object(ce, "_run", side_effect=lambda cmd: (seen.append(cmd), (0, ""))[1]):
            result = ce.check_base(token)
        return result, seen

    def test_uses_active_base_not_first_bound_and_passes_user_flag(self):
        binding = {
            "bases": {"a": {"base_token": "bas_a"}, "b": {"base_token": "bas_b"}},
            "active": {"folder": "b"},
            "template_base": {"base_token": "bas_tpl"},
        }
        result, seen = self.call(binding)
        self.assertTrue(result["ok"])
        self.assertEqual(result["detail"], "bas_b")
        self.assertIn("--base-token", seen[0])
        self.assertEqual(seen[0][seen[0].index("--base-token") + 1], "bas_b")
        self.assertIn("--as", seen[0])
        self.assertEqual(seen[0][seen[0].index("--as") + 1], "user")

    def test_falls_back_to_last_batch_then_first_base_then_template(self):
        binding = {
            "bases": {"a": {"base_token": "bas_a"}, "b": {"base_token": "bas_b"}},
            "active": {"folder": "missing"},
            "last_batch": {"folder": "a"},
        }
        self.assertEqual(self.call(binding)[0]["detail"], "bas_a")
        self.assertEqual(self.call({"bases": {"a": {"base_token": "bas_a"}}})[0]["detail"], "bas_a")
        self.assertEqual(self.call({"base_token": "legacy", "template_base": {"base_token": "tpl"}})[0]["detail"],
                         "legacy")
        self.assertEqual(self.call({"template_base": {"base_token": "tpl"}})[0]["detail"], "tpl")

    def test_explicit_token_wins_over_binding(self):
        result, seen = self.call({"bases": {"a": {"base_token": "bas_a"}}}, token="bas_x")
        self.assertEqual(result["detail"], "bas_x")
        self.assertEqual(seen[0][seen[0].index("--base-token") + 1], "bas_x")

    def test_no_binding_is_warning_not_block(self):
        result, seen = self.call({})
        self.assertIsNone(result["ok"])
        self.assertIn("warn", result)
        self.assertEqual(seen, [])


if __name__ == "__main__":
    unittest.main()
