# -*- coding: utf-8 -*-
"""Tests for doctor module."""

import pytest

import agent_reach.doctor as doctor
from agent_reach.config import Config


class _StubChannel:
    def __init__(self, name, description, tier, status, message, backends=None,
                 active_backend=None):
        self.name = name
        self.description = description
        self.tier = tier
        self._status = status
        self._message = message
        self.backends = backends or []
        self.active_backend = active_backend

    def check(self, config=None):
        return self._status, self._message


@pytest.fixture
def tmp_config(tmp_path):
    return Config(config_path=tmp_path / "config.yaml")


class TestDoctor:
    def test_check_all_collects_channel_results(self, tmp_config, monkeypatch):
        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _StubChannel("web", "网页", 0, "ok", "可抓取网页", ["requests"],
                             active_backend="requests"),
                _StubChannel("github", "GitHub", 0, "warn", "gh 未安装", ["gh"]),
                _StubChannel("exa_search", "全网语义搜索", 1, "off", "mcporter 未配置", ["Exa"]),
            ],
        )

        results = doctor.check_all(tmp_config)

        assert results == {
            "web": {
                "status": "ok",
                "name": "网页",
                "message": "可抓取网页",
                "tier": 0,
                "backends": ["requests"],
                "active_backend": "requests",
            },
            "github": {
                "status": "warn",
                "name": "GitHub",
                "message": "gh 未安装",
                "tier": 0,
                "backends": ["gh"],
                "active_backend": None,
            },
            "exa_search": {
                "status": "off",
                "name": "全网语义搜索",
                "message": "mcporter 未配置",
                "tier": 1,
                "backends": ["Exa"],
                "active_backend": None,
            },
        }

    def test_format_report(self):
        report = doctor.format_report(
            {
                "web": {
                    "status": "ok",
                    "name": "网页",
                    "message": "可抓取网页",
                    "tier": 0,
                    "backends": ["requests"],
                },
                "exa_search": {
                    "status": "off",
                    "name": "全网语义搜索",
                    "message": "mcporter 未配置",
                    "tier": 1,
                    "backends": ["Exa"],
                },
                "xiaohongshu": {
                    "status": "warn",
                    "name": "小红书",
                    "message": "MCP 已配置，但健康检查超时",
                    "tier": 2,
                    "backends": ["mcporter"],
                },
            }
        )

        # Strip Rich markup tags for assertion (PR #170 added [bold], [yellow] etc.)
        import re
        plain = re.sub(r"\[[^\]]*\]", "", report)
        assert "Agent Reach" in plain
        assert "装好即用：" in plain
        assert "1/3 个渠道可用" in plain
        # Inactive optional channels should be summarized in one line
        assert "可选渠道可以解锁" in plain


class _DeepStubChannel(_StubChannel):
    def __init__(self, *args, capability=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._capability = capability

    def deep_probe(self, config=None):
        return self._capability


class TestDoctorDeep:
    def test_deep_false_is_backward_compatible(self, tmp_config, monkeypatch):
        """deep defaults to False and must not add a "capability" key or touch status."""
        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _DeepStubChannel(
                    "twitter", "Twitter/X 推文", 1, "ok", "twitter-cli 完整可用",
                    ["twitter-cli"], active_backend="twitter-cli",
                    capability={"probed": True, "backend": "twitter-cli",
                                "operation": "search", "status": "error",
                                "message": "search 404"},
                ),
            ],
        )

        results = doctor.check_all(tmp_config)

        assert results == {
            "twitter": {
                "status": "ok",
                "name": "Twitter/X 推文",
                "message": "twitter-cli 完整可用",
                "tier": 1,
                "backends": ["twitter-cli"],
                "active_backend": "twitter-cli",
            }
        }

    def test_deep_downgrades_ok_channel_on_probe_failure(self, tmp_config, monkeypatch):
        """A failing deep probe must downgrade ok->warn without erasing the
        normal diagnostic fields, and expose the raw evidence."""
        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _DeepStubChannel(
                    "twitter", "Twitter/X 推文", 1, "ok", "twitter-cli 完整可用",
                    ["twitter-cli"], active_backend="twitter-cli",
                    capability={"probed": True, "backend": "twitter-cli",
                                "operation": "search", "status": "error",
                                "message": "twitter search 深度探测失败：HTTP 404"},
                ),
            ],
        )

        results = doctor.check_all(tmp_config, deep=True)
        entry = results["twitter"]

        assert entry["status"] == "warn"
        assert entry["message"] == "twitter search 深度探测失败：HTTP 404"
        assert entry["check_message"] == "twitter-cli 完整可用"
        assert entry["tier"] == 1
        assert entry["backends"] == ["twitter-cli"]
        assert entry["active_backend"] == "twitter-cli"
        assert entry["capability"] == {
            "probed": True,
            "backend": "twitter-cli",
            "operation": "search",
            "status": "error",
            "message": "twitter search 深度探测失败：HTTP 404",
        }

    def test_deep_keeps_ok_when_probe_succeeds(self, tmp_config, monkeypatch):
        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _DeepStubChannel(
                    "twitter", "Twitter/X 推文", 1, "ok", "twitter-cli 完整可用",
                    ["twitter-cli"], active_backend="twitter-cli",
                    capability={"probed": True, "backend": "twitter-cli",
                                "operation": "search", "status": "ok",
                                "message": "twitter search 深度探测通过，真实检索成功"},
                ),
            ],
        )

        results = doctor.check_all(tmp_config, deep=True)
        entry = results["twitter"]

        assert entry["status"] == "ok"
        assert entry["message"] == "twitter-cli 完整可用"
        assert entry["capability"]["status"] == "ok"

    def test_deep_skips_channels_without_deep_probe(self, tmp_config, monkeypatch):
        """Channels that don't implement deep_probe must not get a capability key."""
        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _StubChannel("web", "网页", 0, "ok", "可抓取网页", ["requests"],
                             active_backend="requests"),
            ],
        )

        results = doctor.check_all(tmp_config, deep=True)

        assert "capability" not in results["web"]
        assert results["web"]["status"] == "ok"

    def test_deep_does_not_probe_non_ok_channel(self, tmp_config, monkeypatch):
        """No point burning a real API call proving an already-broken setup is broken."""
        probed = []

        class _Chan(_StubChannel):
            def deep_probe(self, config=None):
                probed.append(True)
                return {"probed": True, "backend": None, "operation": "search",
                        "status": "ok", "message": "should not run"}

        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [_Chan("twitter", "Twitter/X 推文", 1, "warn", "未认证", ["twitter-cli"])],
        )

        results = doctor.check_all(tmp_config, deep=True)

        assert probed == []
        assert "capability" not in results["twitter"]
        assert results["twitter"]["status"] == "warn"

    def test_deep_invalid_probe_result_is_contained(self, tmp_config, monkeypatch):
        class _MalformedChannel(_StubChannel):
            def deep_probe(self, config=None):
                return {"message": "missing status"}

        monkeypatch.setattr(
            doctor,
            "get_all_channels",
            lambda: [
                _MalformedChannel(
                    "twitter", "Twitter/X 推文", 1, "ok", "twitter-cli 完整可用",
                    ["twitter-cli"], active_backend="twitter-cli",
                )
            ],
        )

        entry = doctor.check_all(tmp_config, deep=True)["twitter"]

        assert entry["status"] == "warn"
        assert entry["capability"]["status"] == "error"
        assert "格式无效" in entry["message"]

    def test_text_report_shows_failed_deep_probe_as_installed_warning(self):
        report = doctor.format_report({
            "twitter": {
                "status": "warn",
                "name": "Twitter/X 推文",
                "message": "twitter search 深度探测失败：HTTP 404",
                "check_message": "twitter-cli 完整可用",
                "tier": 1,
                "backends": ["twitter-cli", "OpenCLI"],
                "active_backend": "twitter-cli",
                "capability": {"status": "error"},
            }
        })

        assert "可选渠道（已安装）" in report
        assert "HTTP 404" in report
        assert "可以解锁" not in report


def test_stale_active_backend_does_not_leak_into_errored_result(monkeypatch):
    """渠道单例上一轮的 active_backend 不得泄漏进本轮异常结果(Codex review 发现)。"""
    from agent_reach import doctor

    class _ExplodingChannel:
        name = "boom"
        description = "爆炸渠道"
        tier = 0
        backends = ["a", "b"]
        active_backend = "a"  # 上一轮成功的残留

        def check(self, config=None):
            raise RuntimeError("boom")

    monkeypatch.setattr(doctor, "get_all_channels", lambda: [_ExplodingChannel()])
    results = doctor.check_all(config=None)
    assert results["boom"]["status"] == "error"
    assert results["boom"]["active_backend"] is None
