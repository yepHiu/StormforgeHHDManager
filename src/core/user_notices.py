"""User-facing notice strings that must stay consistent between UI, docs, and tests."""

# Windows tray Safe Remove is hooked: QUERYREMOVE is deferred, then the in-app
# offline/SLEEP/eject transaction runs. If the hook is not registered, the user
# must use the in-app button or the drive may be removed without ATA SLEEP.
TRAY_SAFE_REMOVE_HINT = (
    "从 Windows 托盘点「安全删除硬件」时，本程序会先拦截弹出请求，"
    "再按「先卸载、后停转」执行 ATA SLEEP。"
    "若启动时未能注册该拦截，请改用本程序内的「停转并安全弹出」按钮，"
    "否则 Windows 可能在停转前移除设备。"
)

SMART_DEFAULT_SECONDS = 86400
SMART_MIN_SECONDS = 300  # UI minimum: 5 minutes
SMART_MAX_SECONDS = 86400
SMART_SHORT_INTERVAL_MINUTES = 60
SLEEP_TIMER_MIN_MINUTES = 0
SLEEP_TIMER_MAX_MINUTES = 60


def shutdown_service_warning(available):
    """Return a visible warning when the pre-shutdown service is not running."""
    if available:
        return ""
    return (
        "关机停转服务未运行：关机时可能无法在断电前对外置硬盘执行停转，"
        "存在不安全关机（SMART 0xC0）风险。请以管理员身份重新启动本程序。"
    )


def smart_interval_warning(minutes):
    """Warn when a short SMART interval will disturb spun-up disks."""
    try:
        minutes = int(minutes)
    except (TypeError, ValueError):
        return ""
    if minutes < SMART_SHORT_INTERVAL_MINUTES:
        return (
            f"当前 SMART 间隔为 {minutes} 分钟，会对已转起来的硬盘反复发送检测指令，"
            "可能打断休眠并增加启停次数。建议保持 24 小时，除非正在排查故障。"
        )
    return ""


def clamp_smart_interval_seconds(seconds, default=SMART_DEFAULT_SECONDS):
    try:
        value = int(seconds)
    except (TypeError, ValueError):
        return default
    if value < SMART_MIN_SECONDS:
        return SMART_MIN_SECONDS
    if value > SMART_MAX_SECONDS:
        return SMART_MAX_SECONDS
    return value


def clamp_sleep_timer_minutes(minutes, default=0):
    try:
        value = int(minutes)
    except (TypeError, ValueError):
        return default
    if value < SLEEP_TIMER_MIN_MINUTES:
        return SLEEP_TIMER_MIN_MINUTES
    if value > SLEEP_TIMER_MAX_MINUTES:
        return SLEEP_TIMER_MAX_MINUTES
    return value
