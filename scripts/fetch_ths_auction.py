#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓取同花顺集合竞价机会，保存为 PWA 同源 JSON。

API Key 只从环境变量 HITHINK_FINANCE_API_KEY 读取；本地测试可通过
--env-file 指定 cloudflare-worker/.dev.vars，脚本不会输出 Key。
"""

from __future__ import annotations

import argparse
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

API_BASE = "https://fuyao.aicubes.cn"
SOURCE = "hithink-financial-api"


def read_env_file(path: Path) -> dict:
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        text = line.strip()
        if not text or text.startswith("#") or "=" not in text:
            continue
        key, value = text.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def api_get(path: str, key: str, retries: int = 3) -> dict:
    url = API_BASE + path
    last_error = None
    for attempt in range(retries):
        request = urllib.request.Request(
            url,
            headers={
                "X-api-key": key,
                "Accept": "application/json",
                "User-Agent": "tiantianban-ths-auction/1.0",
            },
        )
        try:
            with urllib.request.urlopen(request, timeout=25) as response:
                payload = json.load(response)
            if int(payload.get("code", -1)) != 0:
                raise RuntimeError("同花顺业务码异常: %s" % payload.get("message"))
            return payload
        except urllib.error.HTTPError as exc:
            last_error = exc
            if exc.code == 429:
                retry_after = exc.headers.get("Retry-After")
                time.sleep(float(retry_after) if retry_after else 2 * (attempt + 1))
                continue
            raise
        except Exception as exc:
            last_error = exc
            if attempt + 1 < retries:
                time.sleep(2 * (attempt + 1))
    raise RuntimeError("同花顺请求失败: %s" % last_error)


def fetch_dates(key: str) -> list[str]:
    payload = api_get("/api/a-share/special-data/auction-opportunity-dates", key)
    dates = (payload.get("data") or {}).get("dates") or []
    return sorted(str(item) for item in dates)


def fetch_all_items(date: str, key: str) -> dict:
    all_items = []
    first_data = None
    page = 1
    while page <= 100:
        query = urllib.parse.urlencode({"date": date, "page": page, "size": 20})
        payload = api_get(
            "/api/a-share/special-data/auction-stock-opportunities?" + query, key
        )
        data = payload.get("data") or {}
        if first_data is None:
            first_data = data
        items = data.get("item") or []
        all_items.extend(items)
        pagination = data.get("pagination") or {}
        if not pagination.get("has_next") or not items:
            break
        page += 1
        time.sleep(0.08)
    if not all_items:
        raise RuntimeError("该交易日没有同花顺集合竞价数据: %s" % date)
    return {
        "trade_date": date,
        "timestamp": (first_data or {}).get("timestamp"),
        "mode": (first_data or {}).get("mode"),
        "item": all_items,
        "pagination": {
            "page": 1,
            "size": len(all_items),
            "total": len(all_items),
            "has_next": False,
        },
    }


def write_json(path: Path, payload: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    temp.replace(path)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--env-file", type=Path, help="仅本地测试时读取的 .dev.vars")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=Path(__file__).resolve().parents[1] / "ths_auction",
    )
    parser.add_argument("--date", help="指定交易日；默认取同花顺可用日期最后一天")
    args = parser.parse_args()

    key = os.environ.get("HITHINK_FINANCE_API_KEY", "").strip()
    if not key and args.env_file and args.env_file.exists():
        key = read_env_file(args.env_file).get("HITHINK_FINANCE_API_KEY", "").strip()
    if not key:
        raise SystemExit("未配置 HITHINK_FINANCE_API_KEY")

    dates = fetch_dates(key)
    if not dates:
        raise SystemExit("同花顺没有返回可用竞价日期")
    trade_date = args.date or dates[-1]
    data = fetch_all_items(trade_date, key)
    fetched_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    payload = {
        "ok": True,
        "source": SOURCE,
        "fetched_at": fetched_at,
        "data": data,
    }
    out_dir = args.out_dir
    dated_path = out_dir / ("%s.json" % trade_date)
    latest_path = out_dir / "latest.json"
    write_json(dated_path, payload)
    write_json(latest_path, payload)
    saved_dates = sorted(
        item.stem for item in out_dir.glob("????-??-??.json") if item.is_file()
    )
    index_payload = {
        "ok": True,
        "source": SOURCE,
        "updated_at": fetched_at,
        "latest_date": trade_date,
        "dates": saved_dates,
    }
    write_json(out_dir / "index.json", index_payload)
    print(
        "saved %s: %d items, %d available dates, %d saved dates"
        % (trade_date, len(data["item"]), len(dates), len(saved_dates))
    )


if __name__ == "__main__":
    main()
