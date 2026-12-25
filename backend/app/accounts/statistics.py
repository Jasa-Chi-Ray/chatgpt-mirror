"""Period selection shared by the user list and conversation details."""
from datetime import date, datetime, time
from zoneinfo import ZoneInfo

from django.utils import timezone
from rest_framework.exceptions import ValidationError


STATISTICS_TIMEZONE = ZoneInfo("Asia/Shanghai")


def statistics_period(query):
    period = query.get("statistics_period", "total")
    if period not in ("total", "day"):
        raise ValidationError("统计周期无效")
    payload = {}
    selected = None
    if period == "day":
        raw = query.get("statistics_date") or timezone.localdate(timezone=STATISTICS_TIMEZONE).isoformat()
        try:
            selected = date.fromisoformat(raw)
            if selected.isoformat() != raw or selected.year < 1970:
                raise ValueError()
        except (TypeError, ValueError):
            raise ValidationError("请选择有效的统计日期（YYYY-MM-DD）")
        payload["day_start"] = int(datetime.combine(selected, time.min, STATISTICS_TIMEZONE).timestamp())
    return payload, {
        "statistics_period": period,
        "statistics_date": selected.isoformat() if selected else None,
        "statistics_timezone": str(STATISTICS_TIMEZONE),
    }


def message_count_period(query, period_payload, period_meta):
    period = query.get("message_count_period", period_meta["statistics_period"])
    if period not in ("total", "day"):
        raise ValidationError("消息数统计周期无效")
    # Explicit date selection keeps all columns on that date. The independent
    # daily switch changes only the message count in the cumulative list.
    if period_meta["statistics_period"] == "day":
        payload, meta = period_payload, period_meta
    else:
        payload, meta = statistics_period({"statistics_period": period})
    return payload, {"message_count_period": meta["statistics_period"],
                     "message_count_date": meta["statistics_date"]}
