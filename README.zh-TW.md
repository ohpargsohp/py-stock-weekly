# taiwan-stock-flow

[English](README.md) | **繁體中文**

台股籌碼週期追蹤工具。每日自動抓取大盤與觀察名單個股的三大法人、融資融券、期貨未平倉、集保股權分散、法說會日期、VIX 恐慌指數等資料,存入 SQLite,並輸出 Excel 報表與給 AI 判讀用的正規化 JSON。

> 想了解內部設計原理、各資料源的細節限制,或想自己新增資料源,請見 [ARCHITECTURE.md](ARCHITECTURE.md)。

## 功能

- 抓取大盤與觀察名單個股的三大法人、融資融券、借券賣出、期貨未平倉、價格結構等籌碼資料,以 SQLite 累積歷史(upsert,重複執行不會重複灌資料)
- 交易日曆:依 TWSE 官方休市公告 + 臺北市颱風假公告,自動判斷當天是否為交易日
- 月營收、財報(毛利率/營益率/EPS,單季與年初累計分開標示)、資產負債表等基本面資料
- 大盤成交金額同時提供 TWSE 總額(`volume_yi`)與媒體報導口徑(`volume_yi_core`,扣除零股、盤後定價、鉅額)
- 單一資料源抓取失敗不會中斷整次執行,失敗原因列在 `data_quality.unavailable`
- 集保股權分散表(千張大戶佔比,週更)、VIX 恐慌指數、法說會日期等總經與事件資料
- 自建訊號判斷:自營商連續買賣超、營收連續成長/衰退、PE 河流圖百分位、大戶佔比連續增減週數;營收與大戶的連續期數在歷史不足時明確輸出 `null` + 原因,PE 百分位在樣本少於 60 天時附上警語,不會把「資料不足」誤標成「有效訊號」
- 資料品質標記:`data_quality.stale` 用交易日曆量化每個落後資料源(期貨 OI、VIX、集保週報、融資融券、借券賣出)的落後天數;`revision`(draft/final)標示這份 JSON 是晚間草稿還是早盤定稿
- 失效資料源防護:每日資料源落後超過 5 個交易日時,數值直接輸出 `null`、從 `verified` 移到 `unavailable`,不會把停更好幾週的數字當成今天的資料
- 自動補抓:融資融券(MI_MARGN)、借券賣出(TWT93U)約 21:00 後才公布,晚間排程當天抓不到時,下一次執行會自動往回補抓缺漏的交易日(平時檢查前 10 個交易日;停更更久時一路補到最後一筆,上限 60 個)
- 止跌閘門:`price_action` 帶前一交易日的 `prev_close`/`prev_low`,並自動算出 `stop_decline`(收盤 > 前日收盤 且 盤中低 > 前日盤中低)與連續天數 `stop_decline_count`
- 匯出 Excel 報表與給 AI 判讀用的正規化 JSON,並可設定自動寄信(失敗只印警告,不影響資料寫入)

## 安裝

```bash
git clone https://github.com/ohpargsohp/taiwan-stock-flow.git
cd taiwan-stock-flow

python -m venv venv
venv\Scripts\activate        # Windows
source venv/bin/activate     # macOS / Linux

pip install -r requirements.txt
```

需求:Python 3.10 以上(相依套件 `truststore` 的最低要求)。需能連線到 `www.twse.com.tw`、`openapi.twse.com.tw`、`openapi.taifex.com.tw`、`opendata.tdcc.com.tw`、`mopsov.twse.com.tw`、`api.stlouisfed.org`、`alerts.ncdr.nat.gov.tw` 這些網域;要用寄信功能則另需 `smtp.gmail.com:465`(公司網路/代理伺服器若有白名單限制請先確認)。

**（必要）建立觀察名單**:複製範本成 `watchlist.py`(已列入 `.gitignore`,不會進版控),沒有這個檔案 `main.py` 無法執行:

```bash
cp watchlist.example.py watchlist.py    # macOS / Linux
copy watchlist.example.py watchlist.py  # Windows
```

再編輯 `watchlist.py` 填入自己想追蹤的股票代號,細節見下方「設定」一節。

**(選用)設定寄信與 VIX**:在專案根目錄建立 `.env`(已列入 `.gitignore`,不會進版控):

```env
SENDER_EMAIL=you@gmail.com
SENDER_APP_PASSWORD=xxxx-xxxx-xxxx-xxxx
EMAIL_TO=receiver@example.com
FRED_API_KEY=your_fred_api_key
```

`SENDER_APP_PASSWORD` 是 Gmail 的「應用程式密碼」,需先開啟兩步驟驗證後產生:[myaccount.google.com/apppasswords](https://myaccount.google.com/apppasswords)。`FRED_API_KEY` 是 VIX 抓取需要的免費金鑰,註冊即可取得:[fredaccount.stlouisfed.org/apikeys](https://fredaccount.stlouisfed.org/apikeys)。四個變數任一未設定,對應功能會自動略過,不影響其他資料源。

## 使用

### 基本執行

```bash
python main.py            # 抓今天
python main.py 20260713   # 抓指定日期(格式 YYYYMMDD)
```

### 執行時會發生什麼

1. 依 TWSE 官方休市公告判斷今天是否為交易日,印出提示
2. 掃描 `providers/` 下所有資料源,逐一抓取當日資料並 upsert 進 `data/chip.db`,主控台印出每個 provider 的抓取結果;設有補抓窗口的資料源(融資融券、借券賣出)會順便補抓前幾個交易日缺的資料,補到時印出 `🔁` 提示
3. 印出自營商近 6 日買賣方向,連續同向達 5 日以上會提示強烈訊號
4. 若 VIX > 35 印出極端恐慌提示(需先設定 `FRED_API_KEY`)
5. 印出觀察名單個股月營收 YoY 連續成長/衰退達 3 個月以上的提示
6. 印出觀察名單個股 PE 落在自建歷史極端百分位(≤10 或 ≥90,且樣本 ≥60 天)的提示
7. 印出觀察名單個股千張大戶佔比連續增/減達 3 週以上的提示
8. 匯出 `data/chip_report_YYYYMMDD.xlsx`
9. 匯出 `data/weekly_scan_YYYYMMDD.json`
10. 寄出報表(Excel + JSON 附件)至 `.env` 裡設定的 `EMAIL_TO`

`data/` 底下的輸出檔案(資料庫、Excel、JSON)不會進 git,每台機器/每次 clone 都是從零開始累積歷史。

### PE 河流圖歷史回補(選用,建議跑一次)

PE 河流圖統計靠每天累積的 PE 資料才有意義,剛裝好時樣本幾乎是 0。可以跑一次性回補腳本,把過去幾年的每日 PE 補進資料庫:

```bash
python scripts/backfill_pe_history.py            # 回補近 3 年(預設)
python scripts/backfill_pe_history.py --years 5  # 回補近 5 年
```

只需跑一次,之後 `main.py` 每天正常執行就會持續累積,不用重跑。

### 月營收歷史回補(選用,建議跑一次)

同理,「營收 YoY 連續成長/衰退月數」也要靠累積夠多個月的歷史才有意義(不足 6 個月時 JSON 會輸出 `null` + `streak_note`,見 [ARCHITECTURE.md](ARCHITECTURE.md#13-連續趨勢訊號的歷史不足防護),不會拿資料不足硬充有效訊號)。可以跑一次性回補腳本,從 MOPS 歷史彙總頁面把過去的月營收補進資料庫:

```bash
python scripts/backfill_revenue_history.py                 # 回補到 2024 年 1 月(預設)
python scripts/backfill_revenue_history.py --start 202301  # 自訂回補起點(YYYYMM)
```

只需跑一次,之後 `main.py` 每天正常執行,新一期公告後會自動接著累積,不用重跑。

### 成交量口徑重算(僅從 v1.1.0 以前升級時需要)

舊版的 `volume_yi_core` 漏扣盤中零股與鉅額組合交易。升級後跑一次,把既有歷史改成新口徑:

```bash
python scripts/backfill_volume_core.py
```

### 每日自動排程(選用)

程式本身不會自己排程,要「每日自動抓取」需交給作業系統的排程工具,在收盤後執行。各資料源公布時間不同(個股三大法人約 16:00、融資融券/借券賣出約 21:00 後),建議排晚間 20:00。以下時間都是台灣時間;`main.py` 的「今天」取自電腦時鐘,機器不是台灣時區時請明確指定日期。

Windows 請先手動執行一次 `python main.py`:bat 會把輸出寫到 `data\run.log`,而 `data` 資料夾要等第一次執行才會建立。bat 也預設虛擬環境資料夾名稱是 `venv`。

```powershell
# Windows(工作排程器),掛 run_daily.bat(輸出會附加到 data\run.log)
schtasks /create /tn "StockChipTracker" /tr "C:\path\to\taiwan-stock-flow\run_daily.bat" /sc daily /st 20:00
```

```bash
# macOS / Linux(crontab -e,週一到週五 20:00 執行)
0 20 * * 1-5 cd /path/to/taiwan-stock-flow && venv/bin/python main.py
```

20:00 執行時融資融券/借券賣出通常還沒公布,當天會抓到 0 筆,這是正常的——下一次執行會自動補抓回來(見上方「功能」的自動補抓),搭配下面的早盤定稿排程,隔天早上的 JSON 就會是完整的。

**(建議)早盤定稿排程**:期貨未平倉(TAIFEX)、VIX(FRED)都是 T+1 公布,晚間執行時常常還抓不到當天資料,JSON 裡的 `revision` 會是 `"draft"`。融資融券/借券賣出也一樣晚間抓不到。建議在次日開盤前(08:30)另外排一個排程,重跑前一交易日的 JSON 補齊這些資料——不需要手動指定日期,`scripts/run_morning.py` 會自己用交易日曆算出「前一個交易日」(週一執行時會正確抓回上週五,不是週日):

```powershell
# Windows(工作排程器),掛 run_morning.bat
schtasks /create /tn "StockChipTrackerMorning" /tr "C:\path\to\taiwan-stock-flow\run_morning.bat" /sc daily /st 08:30
```

```bash
# macOS / Linux(crontab -e)
30 8 * * 1-5 cd /path/to/taiwan-stock-flow && venv/bin/python scripts/run_morning.py
```

`revision` 欄位不需要手動指定——`export_json.py` 會自動拿「執行當下的實際日期」跟這份報告的 `as_of` 比較,執行日晚於 `as_of` 就會自動標成 `"final"`,細節見 [ARCHITECTURE.md](ARCHITECTURE.md#12-雙排程晚間-draft早盤-finalrevision-不是手動旗標)。

### 查詢歷史資料

所有歷史資料都存在 `data/chip.db`,可直接用任何 SQLite 工具查詢,例如:

```bash
python -c "
import sqlite3
conn = sqlite3.connect('data/chip.db')
for row in conn.execute('SELECT * FROM stock_chip ORDER BY trade_date DESC LIMIT 10'):
    print(row)
"
```

## 資料來源一覽

完整說明(每個來源的更新頻率、限制、怪癖)見 [ARCHITECTURE.md](ARCHITECTURE.md#資料來源)。

| 資料 | 頻率 | 來源 |
| --- | --- | --- |
| 大盤指數、三大法人、融資融券、期貨未平倉 | 逐日 | TWSE / TAIFEX |
| 個股三大法人、融資融券、借券賣出、價格結構、收盤價/PE | 逐日 | TWSE |
| 月營收、財報(損益表/資產負債表) | 逐月/逐季 | TWSE OpenAPI |
| 集保股權分散表(千張大戶佔比) | 逐週 | TDCC OpenData |
| VIX 恐慌指數 | 逐日(需 API Key) | FRED |
| 法人說明會(法說會)日期 | 依公告 | MOPS |

## 設定

**觀察名單**:編輯 `watchlist.py`(建立方式見上方「安裝」),格式是 `{股票代號: 名稱}`,個股相關 provider 只抓這裡列出的標的。每個使用者可以有自己的名單,不會互相覆蓋或進版控。

其餘設定編輯 `config.py`:

- `DB_PATH` / `EXCEL_PATH` / `JSON_PATH`:輸出檔案路徑
- `SLEEP_SEC`:每個 provider 抓取後的間隔秒數,避免對 API 過於頻繁請求

收件地址 `EMAIL_TO` 與 `FRED_API_KEY` 放在 `.env`(見上方「安裝」),不放進 `config.py`,避免個人信箱與金鑰進版控。

## 免責聲明

本專案僅供資訊整理與研究使用,不構成投資建議。資料可能延遲、缺漏或有誤,做任何決定前請以官方來源為準。

本專案與 TWSE、TAIFEX、TDCC、MOPS、FRED 皆無隸屬或背書關係。

## 授權

程式碼以 [MIT License](LICENSE) 授權釋出。

授權範圍只包含程式碼本身;市場資料的權利屬於各資料提供單位,使用時請遵守各單位的使用條款。
