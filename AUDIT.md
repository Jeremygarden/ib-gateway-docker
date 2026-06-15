# IBKR IB Gateway Docker 落地方案 — 安全审计报告

> **审计日期：** 2026-06-15  
> **审计范围：** `/home/azureuser/ib-gateway-docker` 全部文件  
> **审计文件清单：**
> - `docker-compose.yml` / `docker-compose.paper.yml` / `docker-compose.live.yml`
> - `.env.example`
> - `scripts/healthcheck.sh`
> - `scripts/smoke_test.py`
> - `data_client/ibkr_client.py`
> - `data_client/reconnect.py`
> - `data_client/requirements.txt`

---

## 一、坑点审计表

| # | 坑点描述 | 类别 | 状态 | 备注 / 建议 |
|---|---------|------|------|------------|
| 1 | 2FA (IB Key) 无法完全自动化，首次登录需通过 VNC 手动确认 | [MANUAL] | ⚠️ 已知，文档提及 | `healthcheck.sh` 和 `smoke_test.py` 均在失败输出中提示访问 VNC URL，但无自动化机制。首次部署必须手工操作。 |
| 2 | 同一账号同时只能有一个 Live session（手机等其他客户端会踢掉 Gateway） | [MANUAL] | ❌ 未处理 | 代码层无冲突检测，文档也未提示。需要在 README / 运维 SOP 中强制说明。 |
| 3 | IBKR 每日强制断连时间窗口（通常 23:45–00:45 ET） | [CODE] + [CONFIG] | ⚠️ 部分覆盖 | `reconnect.py` 的 `_reconnect_loop` 有指数退避重连，能处理断连恢复。**但**没有对该时间窗口做特判（如主动跳过、等待更长时间再重连）。建议加 `nightly_window` 检测，见 §三。 |
| 4 | IBC 自动重连后需 re-subscribe 所有 market data | [CODE] | ✅ 已实现 | `reconnect.py` 中 `_resubscribe_all()` 在重连成功后完整回放所有 `_subscriptions` 字典里的订阅记录。 |
| 5 | Paper 账户 market data 依赖 Live 账号的数据订阅包 | [MANUAL] + [CONFIG] | ⚠️ 文档提及，无运行时校验 | `docker-compose.paper.yml` 顶部注释已提示。但代码层没有在连接后主动检测订阅包级别，建议启动时 `reqAccountSummary` 校验。 |
| 6 | Paper 账户 market data 必须通过同一 Gateway 的 live session，否则报 `no market data for competing session` | [MANUAL] + [CONFIG] | ⚠️ 文档提及，无运行时检测 | 代码未检测 `errorCode 10197`（competing session），遇到此错误应记录告警并提示用户关闭其他 session。 |
| 7 | Live 账号没买 OPRA 期权数据包时，Paper 也只有延时数据 | [MANUAL] | ❌ 未处理 | 代码层无法自动订阅付费数据包，需用户在 IBKR 账户管理后台手动购买。建议文档中明确列出所需订阅包清单。 |
| 8 | 必须先订阅 Underlying 股票行情，期权 Greeks 才能正常计算 | [CODE] | ⚠️ 提示存在，但无强制顺序保障 | `ibkr_client.py` 的 `subscribe_ticker` docstring 中有 `⚠️ IMPORTANT` 说明，但没有运行时强制校验（不会拒绝直接订阅期权）。建议加入 underlying 订阅前置检查，见 §三。 |
| 9 | ticker 订阅上限默认 100 个（散户），不能全量订阅期权链 | [CODE] + [CONFIG] | ⚠️ 配置层有限制，代码层无限流 | `.env.example` 中设置了 `MAX_TICKERS=100` / `ATM_STRIKE_RADIUS=5`，但 `ibkr_client.py` 的 `subscribe_ticker` 没有检查当前订阅计数是否超限。建议加 guard，见 §三。 |
| 10 | Windows Docker Desktop 中容器访问宿主机用 `host.docker.internal` | [CONFIG] | ⚠️ 未文档化 | 配置文件默认 `127.0.0.1`，但在 Windows / Mac Docker Desktop 场景下需改为 `host.docker.internal`。`.env.example` 未提示此项。 |
| 11 | Windows 防火墙需放行 4001 / 4002 / 6080 端口 | [MANUAL] | ❌ 文档缺失 | `docker-compose.yml` 端口已正确映射，但没有 README 或脚本提示 Windows 防火墙规则，用户容易踩坑。 |
| 12 | Docker 容器重启后需重新登录（首次 2FA 不能跳过） | [MANUAL] + [CONFIG] | ⚠️ 已知，运维流程缺失 | `restart: unless-stopped` 策略已配置，可以减少重启。但首次 2FA 问题需在运维 SOP 中明确。建议利用 named volumes 持久化 IBC session。 |
| 13 | Error code 体系庞大，散落的 info/error code 需逐一处理 | [CODE] | ❌ 未实现 | `ibkr_client.py` 和 `reconnect.py` 均未注册 `ib.errorEvent` 回调，无结构化错误处理。关键错误码（320, 354, 1100, 1300, 10197 等）需要专门处理，见 §三。 |
| 14 | 断线后 `modelGreeks` 可能返回 `None`，需检测并 re-subscribe | [CODE] | ⚠️ 部分覆盖 | 重连后 `_resubscribe_all()` 会重新发起订阅，但代码层没有主动检测 `ticker.modelGreeks is None` 并触发 re-subscribe。建议加 Greeks 健康检查，见 §三。 |
| 15 | `reqSecDefOptParamsAsync` 返回的合约需 `qualifyContractsAsync` 验证才能订阅 | [CODE] | ❌ 未实现 | 当前代码库无期权链相关代码。合约验证是必须步骤，否则订阅会静默失败。建议单独实现 `option_chain.py` 模块，见 §三。 |

---

## 二、部署 Checklist

### 阶段 1：首次部署（一次性）

> 标注：🤚 = MANUAL 手工操作 | 🔧 = AUTO / 脚本自动 | ⚙️ = CONFIG 配置文件

- [ ] 🤚 **IBKR 账户准备**：确认账户已开通 Live / Paper 权限
- [ ] 🤚 **购买数据订阅包**：在 IBKR 账户管理后台订阅所需数据包
  - Stocks: NASDAQ, NYSE Real-Time
  - Options: OPRA (如需期权数据)
  - Underlying stocks（如订阅期权链，必须同时订阅正股行情）
- [ ] ⚙️ **复制 `.env` 文件**：`cp .env.example .env`，填写 `IBKR_USERNAME` / `IBKR_PASSWORD`
- [ ] ⚙️ **修改 VNC 密码**：`.env` 中 `VNC_PASSWORD` 改为强密码（默认 `changeme123` 不可用于生产）
- [ ] ⚙️ **确认端口配置**：Windows/Mac Docker 宿主机访问需把 `host` 改为 `host.docker.internal`
- [ ] 🤚 **Windows 防火墙**（Windows 用户）：手动放行 TCP 4001、4002、6080 入站规则
- [ ] 🔧 **启动容器（Paper 模式）**：
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d
  ```
- [ ] 🤚 **完成首次 2FA 登录**：访问 `http://localhost:6080`（VNC Web UI），等待 IBC 弹出登录对话框，在 IB Key 手机 App 确认授权
- [ ] 🔧 **验证 Gateway 健康**：
  ```bash
  bash scripts/healthcheck.sh --verbose
  python3 scripts/smoke_test.py --all
  ```
- [ ] 🤚 **确保其他 IBKR 客户端（手机 App / TWS）已退出 Live session**，避免 competing session 错误
- [ ] 🔧 **运行连通性冒烟测试**：
  ```bash
  python3 scripts/smoke_test.py --port 4002 --json
  ```

---

### 阶段 2：日常运维

- [ ] 🔧 **每日检查容器状态**：
  ```bash
  docker compose ps
  docker compose logs --tail=50 ibgateway
  ```
- [ ] 🤚 **每日断连窗口（ET 23:45–00:45）确认**：观察 reconnect 日志，确认重连成功
- [ ] 🔧 **定期检查 reconnect 计数**：通过 `IBKRClient.health_check()` 监控 `reconnect_count` 异常增长
- [ ] 🤚 **手机 App 不要在交易时段保持 Live session 登录**，否则会踢掉 Gateway 的 session
- [ ] 🔧 **监控 ticker 订阅数量**：确保不超过 `MAX_TICKERS=100` 上限
- [ ] 🤚 **每次 IBKR 强制更新 Gateway 版本后**：更新 `.env` 中 `TWS_VERSION`，重新启动容器并手动完成 2FA
- [ ] 🔧 **定期备份 `ibgateway-settings` 和 `ibgateway-ibc` Docker volumes**（包含 session 状态）：
  ```bash
  docker run --rm -v ibgateway-settings:/data -v $(pwd):/backup alpine \
    tar czf /backup/ibgateway-settings-backup.tar.gz -C /data .
  ```
- [ ] 🔧 **验证 Paper 模式数据质量**（连接后 30 秒内）：
  ```python
  # 订阅 SPY，检查 bid/ask/last 非 None
  ticker = await client.subscribe_ticker(Stock("SPY", "SMART", "USD"))
  await asyncio.sleep(5)
  assert ticker.bid is not None, "No market data - check live session & subscriptions"
  ```

---

### 阶段 3：数据质量监控

- [ ] 🔧 **错误码监控**：注册 `ib.errorEvent`，对关键错误码报警：
  - `1100` / `1300`：Gateway 断连
  - `10197`：competing session（另一个客户端抢占了 session）
  - `354`：数据订阅不足（Requested market data requires additional subscription）
  - `320`：市场数据农场连接失败
  - `2104` / `2106`：数据农场连接状态（info，可忽略）
- [ ] 🔧 **Greeks 健康检查**：订阅期权后 10 秒内验证 `ticker.modelGreeks is not None`
- [ ] 🔧 **订阅数上限保护**：`subscribe_ticker` 调用前检查当前订阅计数 < `MAX_TICKERS`
- [ ] 🔧 **合约验证**（使用 `reqSecDefOptParamsAsync` 时）：调用 `qualifyContractsAsync` 后再订阅
- [ ] 🔧 **Underlying 先行检查**：订阅期权时，验证对应 underlying 已在订阅列表中
- [ ] 🔧 **定期 Greeks 巡检**（每 60 秒）：扫描所有期权 ticker，若 `modelGreeks is None` 自动 re-subscribe
- [ ] 🔧 **数据延迟检测**：监控 `ticker.time` 与本地时钟的差值，超过 30 秒发告警（Paper 账户延时数据标志）

---

## 三、代码层未覆盖坑点 + 建议代码片段

### 3.1 每日强制断连时间窗口特判（坑点 #3）

`reconnect.py` 的 `_reconnect_loop` 在夜间断连窗口期（ET 23:45–00:45）内会用指数退避反复重试，
不必要地消耗资源，且日志噪音大。建议在重连前检测是否处于 IBKR 维护窗口：

```python
# reconnect.py - 在 _reconnect_loop 开头添加

import datetime
import pytz

def _is_ibkr_maintenance_window() -> bool:
    """Check if current time is in IBKR nightly maintenance window (ET 23:45-00:45)."""
    et = pytz.timezone("America/New_York")
    now_et = datetime.datetime.now(et).time()
    # 23:45 to 00:45 ET = maintenance window
    return (
        now_et >= datetime.time(23, 45)
        or now_et < datetime.time(0, 45)
    )

# In _reconnect_loop(), before each attempt:
if _is_ibkr_maintenance_window():
    logger.info("In IBKR maintenance window (ET 23:45-00:45), waiting 5min before retry...")
    await asyncio.sleep(300)
    continue
```

---

### 3.2 错误码结构化处理（坑点 #13）

当前代码库未注册任何 `ib.errorEvent` 处理器，所有错误会被 `ib_async` 默认处理（打印日志后丢弃）。
建议在 `IBKRClient` 构造函数中注册错误处理回调：

```python
# ibkr_client.py - 在 IBKRClient.__init__ 中添加

# 关键错误码定义
_CRITICAL_ERRORS = {
    1100: "Connectivity between IB and TWS has been lost",
    1300: "Socket port has been reset",
    10197: "No market data permissions for competing session",
    354: "Requested market data is not subscribed",
    320: "Server error when reading an API client request",
    10090: "Part of requested market data is not subscribed",
}

_SESSION_ERRORS = {1100, 1300}  # Trigger reconnect
_DATA_ERRORS = {354, 10197}     # Alert user but don't reconnect

def _setup_error_handler(self):
    def on_error(req_id: int, error_code: int, error_string: str, contract=None):
        if error_code in _CRITICAL_ERRORS:
            level = logging.ERROR if error_code in _SESSION_ERRORS else logging.WARNING
            logger.log(level, 
                f"IBKR error [{error_code}] {error_string} "
                f"(reqId={req_id}, contract={contract})"
            )
        if error_code == 10197:
            logger.critical(
                "⚠️  Competing session detected! Another IBKR client (phone/TWS) "
                "is using this account. Market data will be unavailable until "
                "the other session disconnects."
            )
        elif error_code == 354:
            logger.error(
                f"⚠️  Insufficient market data subscription for reqId={req_id}. "
                f"Check IBKR account subscriptions (OPRA for options, NASDAQ/NYSE for stocks)."
            )
    
    self._ib.errorEvent += on_error
```

---

### 3.3 ticker 订阅上限保护（坑点 #9）

```python
# ibkr_client.py - subscribe_ticker 方法开头添加上限检查

MAX_TICKERS = int(os.getenv("MAX_TICKERS", "100"))

async def subscribe_ticker(self, contract, generic_tick_list="", snapshot=False):
    self._require_connected()
    
    # Guard: enforce subscription limit
    current_count = self._reconnect_mgr.tracked_subscription_count
    if current_count >= MAX_TICKERS:
        raise RuntimeError(
            f"Subscription limit reached ({current_count}/{MAX_TICKERS}). "
            f"Cancel unused tickers before subscribing new ones. "
            f"Use ATM_STRIKE_RADIUS env var to limit option chain window."
        )
    
    ticker = self._ib.reqMktData(contract, generic_tick_list, snapshot, False)
    # ... rest of method
```

---

### 3.4 Underlying 先行订阅检查（坑点 #8）

```python
# ibkr_client.py - 在 subscribe_ticker 中增加期权前置检查

from ib_async import Option

async def subscribe_ticker(self, contract, generic_tick_list="", snapshot=False):
    self._require_connected()
    
    # Guard: for options, ensure underlying is already subscribed
    if isinstance(contract, Option):
        underlying_symbol = contract.symbol
        underlying_subscribed = any(
            rec.contract.symbol == underlying_symbol and not isinstance(rec.contract, Option)
            for rec in self._reconnect_mgr._subscriptions.values()
        )
        if not underlying_subscribed:
            logger.warning(
                f"⚠️  Subscribing to option {contract.symbol} without underlying subscription! "
                f"modelGreeks will be None until underlying {underlying_symbol} is also subscribed. "
                f"Subscribe to Stock('{underlying_symbol}', 'SMART', 'USD') first."
            )
    # ... rest of method
```

---

### 3.5 Greeks None 检测与自动 re-subscribe（坑点 #14）

```python
# data_client/greeks_watchdog.py - 新增文件

import asyncio
import logging
from ib_async import Option

logger = logging.getLogger(__name__)

class GreeksWatchdog:
    """
    Periodically checks option tickers for None modelGreeks and re-subscribes.
    Call start() after connecting and subscribing option tickers.
    """
    def __init__(self, client, interval_seconds: float = 60.0):
        self._client = client
        self._interval = interval_seconds
        self._task = None

    async def start(self):
        self._task = asyncio.create_task(self._watch_loop())

    async def stop(self):
        if self._task:
            self._task.cancel()

    async def _watch_loop(self):
        while True:
            await asyncio.sleep(self._interval)
            await self._check_greeks()

    async def _check_greeks(self):
        ib = self._client.ib
        bad_tickers = []
        
        for ticker in ib.tickers():
            contract = ticker.contract
            if not isinstance(contract, Option):
                continue
            if ticker.modelGreeks is None:
                bad_tickers.append(ticker)
        
        if bad_tickers:
            logger.warning(f"Greeks watchdog: {len(bad_tickers)} option(s) have None modelGreeks, re-subscribing...")
            for ticker in bad_tickers:
                try:
                    ib.cancelMktData(ticker.contract)
                    await asyncio.sleep(0.1)
                    ib.reqMktData(ticker.contract, "100,101,104,106", False, False)
                    logger.debug(f"  Re-subscribed {ticker.contract.symbol} {ticker.contract.strike} {ticker.contract.right}")
                except Exception as e:
                    logger.error(f"  Failed to re-subscribe {ticker.contract.symbol}: {e}")
```

---

### 3.6 合约验证（坑点 #15）

```python
# data_client/option_chain.py - 建议新增文件（核心片段）

from ib_async import IB, Stock, Option
from typing import List, Optional
import logging

logger = logging.getLogger(__name__)

async def get_qualified_option_contracts(
    ib: IB,
    symbol: str,
    exchange: str = "SMART",
    expiry: Optional[str] = None,  # "YYYYMMDD"
    strike_radius: int = 5,         # ATM ± N strikes
) -> List[Option]:
    """
    Fetch and qualify option contracts for a symbol.
    
    MUST call qualifyContractsAsync before subscribing!
    reqSecDefOptParamsAsync returns "definition" objects that aren't
    directly usable as subscription contracts.
    
    Args:
        ib: Connected IB instance
        symbol: Underlying symbol, e.g. "AAPL"
        expiry: Expiry date "YYYYMMDD", or None for nearest expiry
        strike_radius: ATM window: subscribe ATM ± strike_radius strikes
    
    Returns:
        List of fully qualified Option contracts ready for reqMktData
    """
    # Step 1: Get option chain parameters
    params = await ib.reqSecDefOptParamsAsync(symbol, "", "STK", 0)
    if not params:
        raise ValueError(f"No option chain found for {symbol}")
    
    # Pick SMART exchange params
    smart_params = next((p for p in params if p.exchange == "SMART"), params[0])
    
    # Step 2: Get current underlying price for ATM selection
    underlying = Stock(symbol, exchange, "USD")
    [und_details] = await ib.qualifyContractsAsync(underlying)
    und_ticker = ib.reqMktData(underlying, "", True, False)  # snapshot
    await asyncio.sleep(2)
    
    atm_price = und_ticker.last or und_ticker.midpoint() or und_ticker.close
    if not atm_price:
        raise ValueError(f"Cannot determine ATM price for {symbol}")
    
    # Step 3: Filter strikes near ATM
    all_strikes = sorted(smart_params.strikes)
    atm_idx = min(range(len(all_strikes)), key=lambda i: abs(all_strikes[i] - atm_price))
    strikes = all_strikes[max(0, atm_idx - strike_radius):atm_idx + strike_radius + 1]
    
    # Step 4: Pick expiry
    expiries = sorted(smart_params.expirations)
    target_expiry = expiry or (expiries[0] if expiries else None)
    if not target_expiry:
        raise ValueError(f"No expirations found for {symbol}")
    
    # Step 5: Build and QUALIFY contracts
    raw_contracts = [
        Option(symbol, target_expiry, strike, right, "SMART")
        for strike in strikes
        for right in ["C", "P"]
    ]
    
    # qualifyContractsAsync fills in conId, multiplier, etc.
    # Contracts that fail validation are excluded
    qualified = await ib.qualifyContractsAsync(*raw_contracts)
    logger.info(f"Qualified {len(qualified)}/{len(raw_contracts)} option contracts for {symbol} exp={target_expiry}")
    
    return qualified
```

---

## 四、人工待办事项汇总

以下事项**无法通过代码或配置自动化**，必须由运维人员手动完成：

| 优先级 | 事项 | 时机 |
|--------|------|------|
| 🔴 高 | 首次部署：VNC 手动完成 2FA 登录 | 首次启动、每次清除 session 后 |
| 🔴 高 | 在 IBKR 后台购买所需市场数据订阅包（OPRA / NYSE / NASDAQ） | 一次性，账户开户后 |
| 🔴 高 | 确保交易时段内不在手机 App 或 TWS 上保持 Live session 登录 | 每个交易日 |
| 🟡 中 | Windows 用户：手动配置防火墙放行 4001 / 4002 / 6080 端口 | 首次部署 |
| 🟡 中 | Windows / Mac Docker 用户：`.env` 中 Gateway host 改为 `host.docker.internal` | 首次部署 |
| 🟡 中 | 每日断连窗口（ET 23:45–00:45）后确认 Gateway 已自动重连（查看日志） | 每日运维 |
| 🟡 中 | IBKR 强制版本升级后：更新 `TWS_VERSION`，重启容器并重新完成 2FA | 版本升级时 |
| 🟢 低 | 定期备份 Docker volumes（`ibgateway-settings` / `ibgateway-ibc`） | 每周 |
| 🟢 低 | 审查并更新 IBC 配置（`ibgateway-ibc` volume 内的 `config.ini`）中 `AcceptIncomingConnectionAction=accept` | 首次部署 |

---

## 五、代码覆盖度总结

| 模块 | 已覆盖坑点 | 未覆盖坑点 |
|------|-----------|-----------|
| `reconnect.py` | #4（re-subscribe）、#3（部分，有退避但无时间窗口特判） | #3（夜间窗口特判）、#14（Greeks None 检测）|
| `ibkr_client.py` | #8（文档提示）、#4（通过 ReconnectManager） | #9（无订阅上限 guard）、#8（无运行时强制校验）、#13（无 errorEvent 注册）|
| `docker-compose.yml` | #1（VNC 提示）、#12（restart policy） | #2（无 session 冲突检测）、#11（无防火墙说明）|
| `docker-compose.paper.yml` | #5（注释提示） | #6（无 competing session 检测）|
| `.env.example` | #9（MAX_TICKERS）| #10（未提示 host.docker.internal）|
| `healthcheck.sh` | #1（VNC URL 提示）| — |
| `scripts/smoke_test.py` | #1（VNC 提示）| — |
| **缺失模块** | — | #15（option_chain.py + qualify）、#7（OPRA 检测）、#6（competing session 告警）|

**总体评估：** 基础框架（连接管理、自动重连、re-subscribe）实现质量良好，核心数据流已覆盖最高优先级坑点（#4）。主要缺口集中在**错误码处理**（#13）、**订阅上限保护**（#9）、**期权合约验证**（#15）和**Greeks 健康检查**（#14），建议在 `data_client/` 下按本报告 §三 的代码片段补充实现。
