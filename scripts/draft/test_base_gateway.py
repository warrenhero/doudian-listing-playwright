#!/usr/bin/env python3
"""Synthetic tests for base_gateway: lark-cli output must be decoded as UTF-8 on every platform."""
import json
import subprocess
import unittest
from unittest import mock

import base_gateway


class ReadRowsEncodingTest(unittest.TestCase):
    def test_read_rows_decodes_lark_cli_as_utf8(self):
        payload = {"ok": True, "data": {"record_id_list": ["r1"], "data": [["蓝色"]], "fields": ["颜色"],
                                        "field_id_list": ["f1"], "has_more": False}}
        done = subprocess.CompletedProcess(["lark-cli"], 0,
                                           stdout=json.dumps(payload, ensure_ascii=False), stderr="")
        with mock.patch.object(base_gateway.subprocess, "run", return_value=done) as run:
            rows = base_gateway.read_rows("bas_1", "商品资料")
        self.assertEqual(run.call_args.kwargs.get("encoding"), "utf-8")
        self.assertEqual(rows[0]["颜色"], "蓝色")


if __name__ == "__main__":
    unittest.main()
