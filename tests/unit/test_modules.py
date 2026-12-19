#!/usr/bin/env python3
"""Test module imports: verify all modules in __init__.py import successfully."""
import sys
import os
import unittest
import importlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "src"))

# List of modules expected to be in utils/
EXPECTED_MODULES = [
    "about",
    "addr",
    "apt",
    "command",
    "completion",
    "completion_paths",
    "cronjob",
    "curl_utils",
    "disk",
    "dns",
    "env_detect",
    "file",
    "fleet",
    "fleet_auth",
    "fleet_discovery",
    "git_utils",
    "gpg",
    "helpers",
    "host",
    "init_action",
    "interface",
    "laravel",
    "log",
    "magento2",
    "mssql",
    "php_utils",
    "port",
    "registry",
    "route",
    "server",
    "service",
    "serviceContext",
    "serviceScheduler",
    "ssh",
    "sshfs_macos",
    "ssl",
    "style",
    "system",
    "system_info",
    "system_os",
    "system_service",
    "vm",
    "wireguard_macos",
]


class TestModuleImports(unittest.TestCase):
    """Tests cho việc import tất cả modules."""

    def test_all_modules_import(self):
        """Tất cả modules phải import được không lỗi."""
        failed = []
        for mod_name in EXPECTED_MODULES:
            full_name = f"utils.{mod_name}"
            try:
                importlib.import_module(full_name)
            except Exception as e:
                failed.append(f"{full_name}: {e}")
        if failed:
            self.fail(f"Không import được modules:\n" + "\n".join(failed))

    def test_no_removed_modules(self):
        """Các module đã xóa không được import nữa."""
        # `helpers` được giữ lại (đã thu gọn rồi mở rộng lại ở 5.8.7) nên
        # không nằm trong danh sách này.
        removed_modules = [
            "alias",
            "env_config",
            "wg",
            "vpn",
            "mysql_utils",
            "ddns",
            "dhcpd",
            "dns_technitium",
            "httpd",
            "swap",
            "ufw",
            "user",
        ]
        for mod_name in removed_modules:
            full_name = f"utils.{mod_name}"
            try:
                importlib.import_module(full_name)
                self.fail(f"Module đã xóa '{full_name}' vẫn còn tồn tại")
            except ModuleNotFoundError:
                pass  # Expected


if __name__ == "__main__":
    unittest.main(verbosity=2)
