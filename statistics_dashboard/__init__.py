"""داشبورد گرافیکی آمار گروه (ماژول مستقل و فقط‌خواندنی).

اتصال به ربات:  dp.include_router(dashboard_router)  «قبل از» setup_group_tools(dp)
"""
from .handlers import dashboard_router

__all__ = ["dashboard_router"]
