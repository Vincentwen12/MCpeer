# -*- coding: utf-8 -*-
"""Java 检测与版本解析测试。"""

import unittest

from mcpeer.servermgr import java


class TestJavaParse(unittest.TestCase):
    def test_parse_versions(self):
        cases = {
            'java version "1.8.0_392"': 8,
            'openjdk version "17.0.9" 2023-10-17': 17,
            'openjdk version "21.0.5" 2024-10-15': 21,
            'java version "11.0.22"': 11,
        }
        for text, expected in cases.items():
            self.assertEqual(java.parse_version(text), expected, text)

    def test_parse_invalid(self):
        self.assertIsNone(java.parse_version("no version here"))
        self.assertIsNone(java.parse_version(""))

    def test_find_java_no_crash(self):
        # 不依赖系统是否有 java，仅验证不抛异常
        try:
            path = java.find_java()
        except Exception as exc:  # pragma: no cover
            self.fail(f"find_java 异常: {exc}")


if __name__ == "__main__":
    unittest.main()
