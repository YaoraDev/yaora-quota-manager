"""离线读取脱敏快照。标准输入、输出均为 UTF-8。"""

import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from decimal import Decimal

VERSION = "0.1.0-rc.2"
ATTENTION_EXIT = 10
OUTPUT_ERROR_EXIT = 3
ZONE = timezone(timedelta(hours=8))
MAX_BYTES = 65536
SOURCES = {"codex": "Codex", "antigravity": "Antigravity", "other": "其他"}
STATES = {"due": "已到期", "soon": "即将到期", "later": "未到期", "unknown": "未知"}
ISO = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")


class InputError(ValueError):
    """仅允许固定提示，不引用原始输入。"""


def require(condition, message):
    if not condition:
        raise InputError(message)


def unique_object(pairs):
    obj = dict(pairs)
    require(len(obj) == len(pairs), "字段重复")
    return obj


def reject_constant(_):
    raise InputError("非法数字")


def fields(obj, allowed):
    require(isinstance(obj, dict) and obj.keys() <= allowed, "对象格式错误或包含未允许字段")


def timestamp(value):
    if type(value) is int:
        epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
        return (epoch + timedelta(seconds=value)).astimezone(ZONE)
    require(type(value) is str and ISO.fullmatch(value) and not value.endswith("-00:00"),
            "时间须为带时区的整秒时间或 Unix 整数秒")
    return datetime.fromisoformat(value).astimezone(ZONE)


def parse_input(raw):
    require(len(raw) <= MAX_BYTES, "输入超过 64 KiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique_object,
                      parse_float=Decimal, parse_constant=reject_constant)
    fields(data, {"schema", "records"})
    require(type(data.get("schema")) is int and data["schema"] == 1, "需要 schema 1")
    rows = data.get("records")
    require(isinstance(rows, list) and 1 <= len(rows) <= 32, "需要 1 至 32 条记录")
    return rows


def remaining(obj):
    require(not {"used_percent", "remaining_percent"} <= obj.keys(), "百分比只能选择一种口径")
    value = obj.get("used_percent", obj.get("remaining_percent"))
    if value is None:
        return None
    require(type(value) in (int, Decimal) and 0 <= value <= 100, "百分比须在 0 到 100 之间")
    number = Decimal(value)
    require(number == number.quantize(Decimal("0.01")), "百分比最多保留两位小数")
    return float(100 - number if "used_percent" in obj else number)


def window(obj, minutes, observed, now, warning):
    if obj is None:
        obj = {}
    fields(obj, {"window_minutes", "resets_at", "remaining_percent", "used_percent"})
    duration = obj.get("window_minutes", minutes)
    require(type(duration) is int and duration == minutes, "窗口长度不匹配")
    reset = obj.get("resets_at")
    seconds, state = None, "unknown"
    if reset is not None:
        reset = timestamp(reset)
        require(reset - (observed or now) <= timedelta(minutes=minutes), "刷新时间超出窗口")
        seconds = max(0, int((reset - now).total_seconds()))
        state = "due" if seconds == 0 else "soon" if seconds <= warning * 60 else "later"
    return {"remaining_percent": remaining(obj), "resets_at": reset.isoformat() if reset else None,
            "seconds_left": seconds, "state": state}


def summarize(rows, now, warning):
    results = []
    for index, row in enumerate(rows, 1):
        fields(row, {"source", "observed_at", "five_hour", "weekly"})
        source = row.get("source", "other")
        require(type(source) is str and source in SOURCES, "来源不在允许列表")
        observed = row.get("observed_at")
        freshness = "unknown"
        if observed is not None:
            observed = timestamp(observed)
            require(observed <= now, "采集时间晚于检查时间")
            freshness = "stale" if now - observed >= timedelta(hours=1) else "recent"
        short = window(row.get("five_hour"), 300, observed, now, warning)
        week = window(row.get("weekly"), 10080, observed, now, warning)
        attention = (freshness != "recent" or short["state"] != "later"
                     or short["remaining_percent"] in (None, 0)
                     or week["state"] in ("due", "soon") or week["remaining_percent"] == 0)
        results.append({"index": index, "source": source, "freshness": freshness,
                        "observed_at": observed.isoformat() if observed else None,
                        "five_hour": short, "weekly": week, "attention": attention})
    counts = Counter(r["five_hour"]["state"] for r in results)
    return {"checked_at": now.isoformat(), "warn_minutes": warning,
            "five_hour_counts": {key: counts[key] for key in STATES},
            "attention_count": sum(r["attention"] for r in results), "records": results}


def describe(data):
    pct = data["remaining_percent"]
    amount = "未知" if pct is None else f"{pct:g}%"
    reset = data["resets_at"] or "未知"
    left = data["seconds_left"]
    label = STATES[data["state"]]
    if left:
        minutes, seconds = divmod(left, 60)
        label += f"，还剩 {minutes // 60}时{minutes % 60}分{seconds}秒"
    if left == 0:
        label += "，请重新核对"
    return f"采集时剩余 {amount}，预计刷新时间 {reset}（{label}）"


def render(report):
    counts = report["five_hour_counts"]
    lines = [f"检查时间 {report['checked_at']}，提前 {report['warn_minutes']} 分钟提示",
             "5 小时窗口 · " + "，".join(f"{label} {counts[key]}" for key, label in STATES.items())
             + f"。需关注 {report['attention_count']} 条（含周额度及采集状态）"]
    for row in report["records"]:
        freshness = {"stale": "已满一小时", "recent": "一小时内", "unknown": "时效未知"}[row["freshness"]]
        flag = "需关注" if row["attention"] else "无提示"
        lines.append(f"#{row['index']:02} {SOURCES[row['source']]} · {flag} · "
                     f"采集时间 {row['observed_at'] or '未知'}（{freshness}）")
        lines.append("  5 小时  " + describe(row["five_hour"]))
        lines.append("  周额度  " + describe(row["weekly"]))
    lines.append("仅反映快照。预计刷新时间已到时，当前余额和实际恢复情况仍未知。")
    return "\n".join(lines)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, "参数错误，请使用 --help 查看用法。\n")


def write_report(report, as_json):
    text = json.dumps(report, ensure_ascii=False, indent=2) if as_json else render(report)
    pending = memoryview((text + "\n").encode("utf-8"))
    if sys.stdout is None:
        raise OSError("stdout is unavailable")
    buffer = sys.stdout.buffer
    # Bypass buffering so a failed write cannot be retried at interpreter shutdown.
    stream = getattr(buffer, "raw", buffer)
    while pending:
        written = stream.write(pending)
        if not written:
            raise OSError("stdout made no progress")
        pending = pending[written:]
    stream.flush()


def main():
    parser = Parser(prog="quota.py", description="从标准输入读取脱敏额度 JSON 快照。",
                    allow_abbrev=False)
    parser.add_argument("--now", help="指定检查时间，例如 2030-01-01T04:00:00Z")
    parser.add_argument("--warn-minutes", type=int, default=30, help="提前提示分钟数，默认 30，范围 0–300")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    parser.add_argument("--version", action="version", version=VERSION)
    args = parser.parse_args()
    if not 0 <= args.warn_minutes <= 300:
        parser.error("range")
    if sys.stdin.isatty():
        parser.exit(2, "请通过管道或输入重定向提供脱敏 JSON 快照。\n")
    try:
        rows = parse_input(sys.stdin.buffer.read(MAX_BYTES + 1))
        now = timestamp(args.now) if args.now is not None else datetime.now(ZONE).replace(microsecond=0)
        report = summarize(rows, now, args.warn_minutes)
    except InputError as error:
        parser.exit(2, f"输入无效，{error}。详见 README.md。\n")
    except (ValueError, OverflowError, ArithmeticError, RecursionError, OSError):
        parser.exit(2, "输入无效，请检查脱敏字段、数值范围、时间与窗口长度。详见 README.md。\n")
    try:
        write_report(report, args.json)
    except (OSError, ValueError):
        try:
            if sys.stderr is not None:
                sys.stderr.write("无法完整写入结果。\n")
                sys.stderr.flush()
        except (OSError, ValueError):
            pass
        return OUTPUT_ERROR_EXIT
    return ATTENTION_EXIT if report["attention_count"] else 0


if __name__ == "__main__":
    sys.exit(main())
