def dealer_streak(conn, days=6):
    """大盤自營商(自行買賣)近 N 日方向,判斷連續同向(核心指標)"""
    return conn.execute("""
        SELECT trade_date, dealer_self_net FROM market_chip
        ORDER BY trade_date DESC LIMIT ?
    """, (days,)).fetchall()


def revenue_streak(conn, stock_id, periods=6):
    """個股近 N 期月營收 YoY 增減(%),用來判斷連續正/負成長(營收動能核心指標)。
    只回傳實際有 YoY 數字的期別,依 period DESC 排序(最新一期在前)。"""
    return conn.execute("""
        SELECT period, revenue_yoy_pct FROM monthly_revenue
        WHERE stock_id = ? AND revenue_yoy_pct IS NOT NULL
        ORDER BY period DESC LIMIT ?
    """, (stock_id, periods)).fetchall()


def revenue_history_count(conn, stock_id):
    """個股目前累積了幾期有 YoY 數字的月營收,用來判斷 revenue_streak() 算出來的
    連續月數是否可信——資料庫剛起步、只累積 1~2 期時,streak 一定等於期數本身,
    是「資料不足」而非「真的只連續 1 個月」,呼叫端應依此決定要不要輸出 streak。"""
    return conn.execute("""
        SELECT COUNT(*) FROM monthly_revenue
        WHERE stock_id = ? AND revenue_yoy_pct IS NOT NULL
    """, (stock_id,)).fetchone()[0]


def holder_history_count(conn, stock_id):
    """個股 holder_distribution 目前累積了幾週的快照,用來判斷 holder_pct_streak()
    算出來的連續加碼/派發週數是否可信——理由同 revenue_history_count():
    資料庫剛起步只有 1 週快照時,streak 必然等於現有週數本身,是「資料不足」
    而非「真的只連續這麼多週」。"""
    return conn.execute(
        "SELECT COUNT(*) FROM holder_distribution WHERE stock_id = ?", (stock_id,)
    ).fetchone()[0]


def holder_pct_streak(conn, stock_id, weeks=6):
    """個股近 N 期千張大戶(TDCC 持股分級最高級距)佔集保庫存比例的週對週增減,
    用來判斷連續加碼/派發週數(大戶籌碼動向核心指標)。
    holder_distribution 是每週更新一次的快照,回傳 (trade_date, 較前一期增減百分點)、
    最新一期在前,格式比照 dealer_streak 方便呼叫端用同一套「連續同向」邏輯處理。"""
    rows = conn.execute("""
        SELECT trade_date, big_holder_pct FROM holder_distribution
        WHERE stock_id = ? ORDER BY trade_date DESC LIMIT ?
    """, (stock_id, weeks + 1)).fetchall()
    return [(rows[i][0], round(rows[i][1] - rows[i + 1][1], 2)) for i in range(len(rows) - 1)]


def single_quarter_income(conn, stock_id, period):
    """個股單季損益(毛利率/營益率/淨利率/EPS)。TWSE t187ap06 是年初至該季累計,
    Q2~Q4 要減掉同年度前一季的累計才是單季;Q1 累計就是單季。
    資料庫缺前一季(例如中途才加入觀察名單)時回 None,不拿累計數字充當單季。
    EPS 相減是近似值:各期加權平均股數不同,與公司自結的單季 EPS 可能有些微差異。"""
    cols = ("revenue", "gross_profit", "operating_income", "net_income", "eps")

    def cumulative(p):
        return conn.execute(
            f"SELECT {', '.join(cols)} FROM financial_income WHERE stock_id = ? AND period = ?",
            (stock_id, p),
        ).fetchone()

    year, quarter = period[:4], int(period[5:])
    cur = cumulative(period)
    prev = cumulative(f"{year}Q{quarter - 1}") if quarter > 1 else (0,) * len(cols)
    if not cur or not prev:
        return None

    revenue, gross, operating, net, eps = (
        c - p if c is not None and p is not None else None for c, p in zip(cur, prev)
    )

    def pct(v):
        return round(v / revenue * 100, 2) if v is not None and revenue else None

    return {
        "gross_margin_pct": pct(gross),
        "operating_margin_pct": pct(operating),
        "net_margin_pct": pct(net),
        "eps": round(eps, 2) if eps is not None else None,
    }


def pe_river(conn, stock_id):
    """個股歷史 PE 統計(自建版河流圖):用這支程式每天累積的 stock_quote.pe
    算出目前 PE 落在歷史分布的第幾百分位、歷史最小/最大值。
    這不是官方河流圖,樣本量完全取決於累積了多久的每日資料
    (或是否跑過 scripts/backfill_pe_history.py 回補歷史),資料點太少時
    百分位不具參考意義,呼叫端應自行依 sample_days 判斷是否要顯示警語。
    """
    rows = conn.execute("""
        SELECT trade_date, pe FROM stock_quote
        WHERE stock_id = ? AND pe IS NOT NULL
        ORDER BY trade_date
    """, (stock_id,)).fetchall()
    if not rows:
        return None

    pes_sorted = sorted(r[1] for r in rows)
    since, _ = rows[0]
    latest_date, latest_pe = rows[-1]
    n = len(pes_sorted)
    rank = sum(1 for v in pes_sorted if v <= latest_pe)
    return {
        "sample_days": n,
        "since": since,
        "as_of": latest_date,
        "current_pe": latest_pe,
        "min_pe": pes_sorted[0],
        "max_pe": pes_sorted[-1],
        "percentile": round(rank / n * 100, 1),
    }


def stop_decline_streak(conn, stock_id, days=20):
    """個股止跌訊號:「收盤 > 前一交易日收盤 且 盤中低 > 前一交易日盤中低」。
    回傳 (prev_row, streak):prev_row 是最新一天的前一交易日那筆 stock_price_action
    (不相鄰或查無則為 None),streak 是從最新一天往回連續符合止跌條件的天數(0 = 今天不符合)。

    每一對比較都要求兩筆資料在交易日曆上真的相鄰(previous_trading_day 相符)——
    資料庫漏抓某一天時,拿更早一天的低點來比會得出假訊號,遇到缺口直接停止往回數。
    最新一天自己就沒有相鄰前一日時,streak 回傳 None(無法判斷,不是 0)。"""
    from core.calendar import previous_trading_day

    rows = conn.execute("""
        SELECT trade_date, close, low FROM stock_price_action
        WHERE stock_id = ? ORDER BY trade_date DESC LIMIT ?
    """, (stock_id, days + 1)).fetchall()
    if len(rows) < 2 or previous_trading_day(rows[0][0]) != rows[1][0]:
        return None, None

    streak = 0
    for i in range(len(rows) - 1):
        (d, close, low), (pd, prev_close, prev_low) = rows[i], rows[i + 1]
        if i > 0 and previous_trading_day(d) != pd:
            break
        if None in (close, low, prev_close, prev_low) or not (close > prev_close and low > prev_low):
            break
        streak += 1
    return rows[1], streak
