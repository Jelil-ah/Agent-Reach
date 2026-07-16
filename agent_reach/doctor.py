# -*- coding: utf-8 -*-
"""Environment health checker — powered by channels.

Each channel knows how to check itself. Doctor just collects the results.
"""

from typing import Dict, Optional

from agent_reach.channels import get_all_channels
from agent_reach.config import Config


def check_all(config: Config, deep: bool = False) -> Dict[str, dict]:
    """Check all channels and return status dict.

    A single misbehaving channel must never take the whole report down,
    so per-channel exceptions degrade to status="error".

    deep=False (default) is the plain, backward-compatible report: only
    check()/active_backend, same shape as before this flag existed.

    deep=True additionally runs each channel's optional deep probe (see
    Channel.deep_probe) — a real operation, not just an auth/status check —
    but only on channels check() already reported "ok", and only for
    channels that implement one. A failing deep probe never erases the
    normal diagnostic data: it downgrades that channel's status to "warn"
    and adds the raw evidence under the "capability" key.
    """
    results = {}
    for ch in get_all_channels():
        try:
            status, message = ch.check(config)
            active = getattr(ch, "active_backend", None)
        except Exception as e:  # noqa: BLE001 — doctor must survive any channel
            # Channels are registry singletons: a stale active_backend from a
            # previous check must not leak into an errored result.
            status, message, active = "error", f"体检异常：{e}", None
        entry = {
            "status": status,
            "name": ch.description,
            "message": message,
            "tier": ch.tier,
            "backends": ch.backends,
            "active_backend": active,
        }
        if deep and status == "ok":
            capability = _run_deep_probe(ch, config)
            if capability is not None:
                entry["capability"] = capability
                if capability.get("status") == "error":
                    entry["status"] = "warn"
                    entry["check_message"] = message
                    entry["message"] = capability["message"]
        results[ch.name] = entry
    return results


def _run_deep_probe(ch, config) -> Optional[dict]:
    """Run a channel's optional deep probe. Returns None if the channel has
    none. Never raises — a probe blowing up must not take doctor down.
    """
    deep_probe = getattr(ch, "deep_probe", None)
    if not callable(deep_probe):
        return None
    try:
        result = deep_probe(config)
    except Exception as e:  # noqa: BLE001 — a broken probe must not break doctor
        return {
            "probed": True,
            "backend": getattr(ch, "active_backend", None),
            "operation": "unknown",
            "status": "error",
            "message": f"深度探测异常：{e}",
        }
    if result is None:
        return None
    if not isinstance(result, dict):
        return _invalid_deep_probe(ch, "返回值不是字典")
    if result.get("status") not in {"ok", "error", "skipped"}:
        return _invalid_deep_probe(ch, "缺少有效 status")
    if not isinstance(result.get("message"), str):
        return _invalid_deep_probe(ch, "缺少有效 message")
    return result


def _invalid_deep_probe(ch, reason: str) -> dict:
    return {
        "probed": True,
        "backend": getattr(ch, "active_backend", None),
        "operation": "unknown",
        "status": "error",
        "message": f"深度探测返回格式无效：{reason}",
    }


def _name_msg(r: dict, escape) -> str:
    """Render one channel line; show the active backend when there is a choice."""
    text = f"[bold]{escape(r['name'])}[/bold] — {escape(r['message'])}"
    active = r.get("active_backend")
    if active and len(r.get("backends", [])) > 1:
        text += f" [dim]（当前后端：{escape(active)}）[/dim]"
    return text


def format_report(results: Dict[str, dict]) -> str:
    """Format results as a readable text report (with Rich markup)."""
    def escape(value: str) -> str:
        try:
            from rich.markup import escape as rich_escape
        except ImportError:
            return value
        return rich_escape(value)

    lines = []
    lines.append("[bold cyan]Agent Reach 状态[/bold cyan]")
    lines.append("[cyan]" + "=" * 40 + "[/cyan]")
    lines.append("图例：[green]✅[/green] 可用  [yellow][!][/yellow] 已装但需配置/登录  [red][X][/red] 未安装")

    ok_count = sum(1 for r in results.values() if r["status"] == "ok")
    total = len(results)

    # Tier 0 — zero config
    lines.append("")
    lines.append("[bold]✅ 装好即用：[/bold]")
    for key, r in results.items():
        if r["tier"] == 0:
            name_msg = _name_msg(r, escape)
            if r["status"] == "ok":
                lines.append(f"  [green]✅[/green] {name_msg}")
            elif r["status"] == "warn":
                lines.append(f"  [yellow][!][/yellow]  {name_msg}")
            elif r["status"] in ("off", "error"):
                lines.append(f"  [red][X][/red]  {name_msg}")

    # Tier 1 — needs free key / login
    tier1 = {k: r for k, r in results.items() if r["tier"] == 1}
    tier1_active = {
        k: r for k, r in tier1.items()
        if r["status"] == "ok" or "capability" in r
    }
    tier1_inactive = {k: r for k, r in tier1.items() if k not in tier1_active}
    if tier1_active:
        lines.append("")
        lines.append("[bold]可选渠道（已安装）：[/bold]")
        for key, r in tier1_active.items():
            icon = "[green]✅[/green]" if r["status"] == "ok" else "[yellow][!][/yellow]"
            lines.append(f"  {icon} {_name_msg(r, escape)}")

    # Tier 2 — optional complex setup
    tier2 = {k: r for k, r in results.items() if r["tier"] == 2}
    tier2_active = {
        k: r for k, r in tier2.items()
        if r["status"] == "ok" or "capability" in r
    }
    tier2_inactive = {k: r for k, r in tier2.items() if k not in tier2_active}
    if tier2_active:
        if not tier1_active:
            lines.append("")
            lines.append("[bold]可选渠道（已安装）：[/bold]")
        for key, r in tier2_active.items():
            icon = "[green]✅[/green]" if r["status"] == "ok" else "[yellow][!][/yellow]"
            lines.append(f"  {icon} {_name_msg(r, escape)}")

    lines.append("")
    status_color = "green" if ok_count == total else ("yellow" if ok_count > 0 else "red")
    lines.append(f"状态：[{status_color}]{ok_count}/{total}[/{status_color}] 个渠道可用")

    # Summarize inactive optional channels in one line instead of listing each
    all_inactive = list(tier1_inactive.values()) + list(tier2_inactive.values())
    if all_inactive:
        names = [r["name"] for r in all_inactive]
        lines.append(
            f"还有 {len(names)} 个可选渠道可以解锁（{'、'.join(names)}），"
            "告诉你的 Agent「帮我装 XXX」即可"
        )

    # Security check: config file permissions (Unix only)
    import stat
    import sys

    config_path = Config.CONFIG_DIR / "config.yaml"
    if config_path.exists() and sys.platform != "win32":
        try:
            mode = config_path.stat().st_mode
            if mode & (stat.S_IRGRP | stat.S_IROTH):
                lines.append("")
                lines.append(
                    "[bold red][!]  安全提示：config.yaml 权限过宽（其他用户可读）[/bold red]"
                )
                lines.append("   修复：chmod 600 ~/.agent-reach/config.yaml")
        except OSError:
            pass

    return "\n".join(lines)
