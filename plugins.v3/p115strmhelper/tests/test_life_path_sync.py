"""
生活事件路径同步测试模块
"""

import importlib
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from types import ModuleType, SimpleNamespace
from typing import Any
from unittest import SkipTest, TestCase
from unittest.mock import MagicMock, patch


def _load_life_module() -> Any:
    """
    按插件包路径加载生活事件模块

    :return Any: 已加载的生活事件模块
    """
    plugin_root = Path(__file__).resolve().parents[1]
    package_name = "app.plugins.p115strmhelper"
    package = ModuleType(package_name)
    package.__path__ = [str(plugin_root)]
    sys.modules[package_name] = package
    return importlib.import_module("app.plugins.p115strmhelper.helper.life.client")


class TestMonitorLifeRenamePathSync(TestCase):
    """
    测试生活事件重命名的路径同步
    """

    @classmethod
    def setUpClass(cls) -> None:
        """
        加载生活事件模块，缺少插件运行依赖时跳过本组测试
        """
        try:
            cls.life_module = _load_life_module()
        except ModuleNotFoundError as exc:
            if exc.name not in {"aligo", "diskcache"}:
                raise
            raise SkipTest(f"缺少插件运行依赖: {exc.name}") from exc

    def test_non_media_folder_rename_syncs_database_and_cache(self) -> None:
        """
        非媒体目录文件夹重命名时同步数据库和目录缓存
        """
        module = self.life_module
        monitor = object.__new__(module.MonitorLife)
        database = MagicMock()
        database.get_by_id.return_value = {"path": "/待整理(手动)/电影"}
        cache = MagicMock()
        cache.get_dir_by_id.return_value = "/待整理(手动)/电影"
        config = MagicMock()
        config.monitor_life_enabled = True
        config.monitor_life_paths = "/媒体库#/local/media"
        config.monitor_life_event_modes = ["rename"]
        config.pan_transfer_enabled = False
        config.pan_transfer_paths = None
        config.pan_transfer_unrecognized_path = None
        config.get_ios_ua_app.return_value = {}
        event = {
            "file_id": 10,
            "file_category": 0,
            "type": 20,
            "file_name": "电影",
        }

        with (
            patch.object(module, "configer", config),
            patch.object(module, "FileDbHelper", return_value=database),
            patch.object(module, "idpathcacher", cache),
            patch.object(module, "get_path", return_value="/待整理/电影") as get_path,
        ):
            monitor._client = MagicMock()
            monitor.rename(event)

        get_path.assert_called_once()
        database.update_path_prefix_batch.assert_called_once_with(
            "/待整理(手动)/电影", "/待整理/电影", False
        )
        cache.update_path_prefix.assert_called_once_with(
            "/待整理(手动)/电影", "/待整理/电影"
        )
        cache.add_cache.assert_called_once_with(id=10, directory="/待整理/电影")

    def test_transfer_path_rename_reuses_resolved_path(self) -> None:
        """
        待整理目录内文件重命名时复用路径查询结果触发整理
        """
        module = self.life_module
        monitor = object.__new__(module.MonitorLife)
        monitor.rmt_mediaext = [".mkv"]
        database = MagicMock()
        database.get_by_id.return_value = {"path": "/待整理(手动)/电影.mkv"}
        cache = MagicMock()
        config = MagicMock()
        config.monitor_life_enabled = True
        config.monitor_life_paths = "/媒体库#/local/media"
        config.monitor_life_event_modes = ["rename"]
        config.pan_transfer_enabled = True
        config.pan_transfer_paths = "/待整理"
        config.pan_transfer_unrecognized_path = None
        config.get_ios_ua_app.return_value = {}
        event = {
            "file_id": 11,
            "file_category": 1,
            "type": 24,
            "file_name": "电影.mkv",
            "file_size": 100,
            "pick_code": "pick-code",
            "update_time": 1,
        }

        with (
            patch.object(module, "configer", config),
            patch.object(module, "FileDbHelper", return_value=database),
            patch.object(module, "idpathcacher", cache),
            patch.object(
                module, "get_path", return_value="/待整理/电影.mkv"
            ) as get_path,
            patch.object(monitor, "media_transfer") as media_transfer,
        ):
            monitor._client = MagicMock()
            monitor.rename(event)

        get_path.assert_called_once()
        media_transfer.assert_called_once_with(
            event=event,
            file_path=Path("/待整理/电影.mkv"),
            rmt_mediaext=[".mkv"],
        )

    def test_parent_path_resolution_uses_database_without_api(self) -> None:
        """
        重命名后的父目录从数据库解析时不再访问 115 路径接口
        """
        module = self.life_module
        monitor = object.__new__(module.MonitorLife)
        database = MagicMock()
        database.get_by_id.return_value = {"path": "/待整理"}
        cache = MagicMock()
        cache.get_dir_by_id.return_value = None

        with (
            patch.object(module, "FileDbHelper", return_value=database),
            patch.object(module, "idpathcacher", cache),
            patch.object(module, "get_path") as get_path,
        ):
            monitor._client = MagicMock()
            result = monitor._get_path_by_cid(10)

        self.assertEqual(result, Path("/待整理"))
        get_path.assert_not_called()


class TestMonitorLifeOverwriteStrmSync(TestCase):
    """
    测试网盘同名文件覆盖后本地 STRM 的内容同步
    """

    pan_path = "/媒体库/电影 (2024)/电影 (2024).mkv"

    @classmethod
    def setUpClass(cls) -> None:
        """
        加载生活事件模块，缺少插件运行依赖时跳过本组测试
        """
        try:
            cls.life_module = _load_life_module()
        except ModuleNotFoundError as exc:
            if exc.name not in {"aligo", "diskcache"}:
                raise
            raise SkipTest(f"缺少插件运行依赖: {exc.name}") from exc

    def setUp(self) -> None:
        """
        准备内容为旧 pickcode 的本地 STRM 与监控实例
        """
        module = self.life_module
        temp_dir = TemporaryDirectory()
        self.addCleanup(temp_dir.cleanup)
        self.strm_path = Path(temp_dir.name) / "电影 (2024)" / "电影 (2024).strm"
        self.strm_path.parent.mkdir()
        self.strm_path.write_text("url?pickcode=old", encoding="utf-8")

        self.config = MagicMock()
        self.config.monitor_life_enabled = True
        self.config.monitor_life_paths = f"{temp_dir.name}#/媒体库"
        self.config.monitor_life_event_modes = ["rename", "remove"]
        self.config.monitor_life_rename_auto_related_files = False
        self.config.pan_transfer_enabled = False
        self.config.pan_transfer_paths = None
        self.config.pan_transfer_unrecognized_path = None
        self.config.get_ios_ua_app.return_value = {}
        self.config.get_config.side_effect = lambda key: getattr(self.config, key)

        self.database = MagicMock()
        self.storage = MagicMock()
        getter = MagicMock()
        getter.return_value.get_strm_url.side_effect = (
            lambda pickcode, *_args, **_kwargs: f"url?pickcode={pickcode}"
        )
        for name, value in {
            "configer": self.config,
            "FileDbHelper": MagicMock(return_value=self.database),
            "idpathcacher": MagicMock(),
            "get_path": MagicMock(return_value=self.pan_path),
            "StrmUrlGetter": getter,
            "StorageChain": MagicMock(return_value=self.storage),
        }.items():
            patcher = patch.object(module, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

        self.monitor = object.__new__(module.MonitorLife)
        self.monitor._client = MagicMock()
        self.monitor.rmt_mediaext = [".mkv"]
        self.monitor.rmt_mediaext_set = {".mkv"}

    def _strm_text(self) -> str:
        """
        读取本地 STRM 内容

        :return str: STRM 文本
        """
        return self.strm_path.read_text(encoding="utf-8")

    def _rename(self) -> None:
        """
        触发新文件重命名为同名路径的事件
        """
        self.monitor.rename(
            {
                "file_id": 12,
                "file_category": 1,
                "type": 24,
                "file_name": "电影 (2024).mkv",
                "pick_code": "new",
            }
        )

    def test_rename_without_old_path_updates_existing_strm(self) -> None:
        """
        旧路径未知且目标 STRM 已存在时写入新 pickcode
        """
        self.database.get_by_id.return_value = None
        self._rename()
        self.assertEqual(self._strm_text(), "url?pickcode=new")

    def test_rename_without_old_strm_updates_existing_strm(self) -> None:
        """
        旧路径没有本地 STRM 且目标 STRM 已存在时写入新 pickcode
        """
        self.database.get_by_id.return_value = {"path": "/媒体库/电影 (2024)/临时.mkv"}
        self._rename()
        self.assertEqual(self._strm_text(), "url?pickcode=new")

    def _remove(self, fileitem: Any) -> None:
        """
        触发旧文件的删除事件

        :param fileitem (Any): 网盘同路径当前的文件项
        """
        self.storage.get_file_item.return_value = fileitem
        self.database.get_by_id.return_value = {"path": self.pan_path}
        self.monitor.remove(
            {
                "file_id": 11,
                "file_category": 1,
                "type": 22,
                "file_name": "电影 (2024).mkv",
                "parent_id": 1,
                "pick_code": "old",
            }
        )

    def test_remove_of_replaced_file_updates_strm(self) -> None:
        """
        删除旧文件时网盘同路径已是新文件，STRM 写入新 pickcode
        """
        self._remove(SimpleNamespace(type="file", pickcode="new"))
        self.assertEqual(self._strm_text(), "url?pickcode=new")
        self.database.upsert_batch.assert_called_once()

    def test_remove_of_replaced_file_does_not_create_strm(self) -> None:
        """
        本地没有 STRM 时删除事件不新建
        """
        self.strm_path.unlink()
        self._remove(SimpleNamespace(type="file", pickcode="new"))
        self.assertFalse(self.strm_path.exists())
