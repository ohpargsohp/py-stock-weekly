"""一次性重算 market_index.volume_yi_core(媒體口徑成交金額)的歷史資料。

v1.2.0 之前的 volume_yi_core 漏扣「盤中零股」與「鉅額交易(股票組合)」,單日可能高估
數百億元。這支腳本用修正後的公式逐日重算資料庫裡既有的每一天,避免同一欄新舊口徑混用。
某天的明細抓不到時保留原值並列出日期,用 --dates 重跑那幾天即可。

用法:
    python scripts/backfill_volume_core.py                             # 重算全部
    python scripts/backfill_volume_core.py --dates 20261211,20261223   # 只重算指定日期
"""
import argparse
import os
import sqlite3
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

if sys.stdout.encoding and sys.stdout.encoding.lower() != "utf-8":
    sys.stdout.reconfigure(encoding="utf-8")

import config
from providers.market_index import fetch_core_volume_yi


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dates", help="只重算這些日期,YYYYMMDD 以逗號分隔")
    args = parser.parse_args()

    conn = sqlite3.connect(config.DB_PATH)
    rows = conn.execute(
        "SELECT trade_date, volume_yi, volume_yi_core FROM market_index "
        "ORDER BY trade_date DESC"
    ).fetchall()
    if args.dates:
        wanted = set(args.dates.split(","))
        rows = [r for r in rows if r[0] in wanted]
    failed = []
    for d, total, old in rows:
        new = fetch_core_volume_yi(d, total)
        if new is None:
            failed.append(d)
        else:
            conn.execute("UPDATE market_index SET volume_yi_core = ? WHERE trade_date = ?", (new, d))
            conn.commit()
        print(f"{d} 總額 {total:,.2f} | core {old} -> {new if new is not None else '抓取失敗,保留原值'}",
              flush=True)
        time.sleep(config.SLEEP_SEC)
    conn.close()
    print(f"完成:重算 {len(rows) - len(failed)} 天" + (f",失敗 {len(failed)} 天:{','.join(failed)}" if failed else ""))


if __name__ == "__main__":
    main()
