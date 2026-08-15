# -*- coding: utf-8 -*-
"""Mojang 版本清单 / 下载 / 镜像测试。

注意：沙箱环境禁止在随机的 tmpXXXXXX 子目录写入，
因此测试夹具使用工作区内的固定路径 test_tmp/。
"""

import json
import os
import shutil
import unittest
from pathlib import Path

from mcpeer.servermgr import mojang

_WORKSPACE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_TMP_ROOT = Path(_WORKSPACE) / "test_tmp"


def _write_json(path, obj):
    path.write_text(json.dumps(obj), encoding="utf-8")


class TestMojang(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if _TMP_ROOT.exists():
            shutil.rmtree(_TMP_ROOT, ignore_errors=True)
        _TMP_ROOT.mkdir(parents=True, exist_ok=True)

    def setUp(self):
        self.base = _TMP_ROOT

    def _make_manifest(self):
        manifest = self.base / "manifest.json"
        _write_json(manifest, {
            "latest": {"release": "1.21.4", "snapshot": "25w02a"},
            "versions": [
                {"id": "1.21.4", "type": "release",
                 "url": (self.base / "v_1_21_4.json").as_uri()},
                {"id": "25w02a", "type": "snapshot",
                 "url": (self.base / "v_25w02a.json").as_uri()},
                {"id": "1.8.9", "type": "old_beta",
                 "url": (self.base / "v_1_8_9.json").as_uri()},
            ],
        })
        return manifest

    def _make_version_json(self):
        vjson = self.base / "v_1_21_4.json"
        _write_json(vjson, {
            "id": "1.21.4",
            "downloads": {"server": {"url": (self.base / "server_1_21_4.jar").as_uri()}},
        })
        return vjson

    def test_fetch_version_list(self):
        manifest = self._make_manifest()
        lst = mojang.fetch_version_list("official", url=manifest.as_uri())
        ids = [v["id"] for v in lst]
        self.assertIn("1.21.4", ids)
        self.assertIn("25w02a", ids)
        self.assertNotIn("1.8.9", ids)  # old_beta 不应出现

    def test_server_jar_url(self):
        self._make_manifest()
        self._make_version_json()
        url = mojang.server_jar_url("1.21.4", "official",
                                    manifest_url=(self.base / "manifest.json").as_uri())
        self.assertEqual(url, (self.base / "server_1_21_4.jar").as_uri())

    def test_bmclapi_url(self):
        url = mojang.server_jar_url("1.21.4", "bmclapi")
        self.assertEqual(url, f"{mojang.BMCLAPI_BASE}/version/1.21.4/server")

    def test_download(self):
        src = self.base / "fake.jar"
        src.write_bytes(b"FAKEJAR" * 1000)
        dest_dir = self.base / "out"
        dest_dir.mkdir(exist_ok=True)
        dest = dest_dir / "server.jar"
        mojang.download(src.as_uri(), str(dest))
        self.assertEqual(dest.read_bytes(), b"FAKEJAR" * 1000)

    def test_download_progress(self):
        src = self.base / "fake2.jar"
        src.write_bytes(b"x" * 4096)
        dest = self.base / "out2.jar"
        steps = []
        mojang.download(src.as_uri(), str(dest), progress_cb=lambda d, t: steps.append((d, t)))
        self.assertGreater(len(steps), 0)
        self.assertEqual(steps[-1][0], 4096)


if __name__ == "__main__":
    unittest.main()
