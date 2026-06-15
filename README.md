# IB Gateway Docker 生产部署方案

基于 [extrange/ibkr-docker](https://github.com/extrange/ibkr-docker) 的生产级 Interactive Brokers Gateway Docker 部署方案，附带完整的 Python 数据客户端和期权链 Greeks 订阅。

---

## 目录

- [项目结构](#项目结构)
- [快速开始](#快速开始)
- [Windows Docker Desktop 部署](#windows-docker-desktop-部署)
- [Linux/Mac 部署](#linuxmac-部署)
- [2FA 双因素认证处理](#2fa-双因素认证处理)
- [Paper Trading 说明](#paper-trading-说明)
- [数据客户端使用](#数据客户端使用)
- [常见坑点与解决方案](#常见坑点与解决方案)
- [健康检查与监控](#健康检查与监控)
- [端口说明](#端口说明)
- [常见问题](#常见问题)

---

## 项目结构

```
ib-gateway-docker/
├── docker-compose.yml            # 主部署文件
├── docker-compose.paper.yml      # Paper Trading 覆盖配置
├── docker-compose.live.yml       # Live Trading 覆盖配置（⚠️ 真实资金）
├── .env.example                  # 环境变量模板
├── .gitignore                    # 忽略 .env 等敏感文件
├── README.md                     # 本文档
├── scripts/
│   ├── healthcheck.sh            # 端口连通性检查脚本
│   └── smoke_test.py             # 连接 smoke test（无需真实账号）
└── data_client/
    ├── requirements.txt          # Python 依赖（ib-async）
    ├── ibkr_client.py            # IBKR 连接客户端（含自动重连）
    ├── option_chain.py           # 期权链获取 + Greeks 订阅
    └── reconnect.py              # 重连逻辑（指数退避）
```

---

## 快速开始

### 1. 克隆并配置

```bash
git clone https://github.com/your-org/ib-gateway-docker.git
cd ib-gateway-docker

# 复制环境变量模板
cp .env.example .env

# 编辑 .env，填入你的 IBKR 账号密码
nano .env   # 或 notepad .env（Windows）
```

### 2. 启动 Paper Trading Gateway

```bash
docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d
```

### 3. 检查启动状态

```bash
# 查看容器状态
docker compose ps

# 查看启动日志（需要 60-90 秒）
docker compose logs -f ibgateway

# 健康检查
python3 scripts/smoke_test.py
```

### 4. 完成 2FA 登录

打开浏览器访问 VNC 界面完成登录（见 [2FA 说明](#2fa-双因素认证处理)）：

```
http://localhost:6080
```

---

## Windows Docker Desktop 部署

### 前提条件

1. **安装 Docker Desktop**：https://www.docker.com/products/docker-desktop/
   - 启用 WSL 2 后端（推荐）或 Hyper-V
   - 确保 Docker Desktop 正在运行（系统托盘有鲸鱼图标）

2. **内存分配**：IB Gateway 需要至少 2GB RAM
   - Docker Desktop → Settings → Resources → Memory → 调整为 3GB 以上

3. **端口冲突检查**：确保以下端口未被占用

```powershell
# PowerShell 检查端口
netstat -ano | findstr "4001\|4002\|6080"
```

### Windows 部署步骤

```powershell
# 1. 克隆仓库（PowerShell）
git clone https://github.com/your-org/ib-gateway-docker.git
cd ib-gateway-docker

# 2. 复制并编辑配置
copy .env.example .env
notepad .env

# 3. 启动 Paper Trading（PowerShell）
docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d

# 4. 查看状态
docker compose ps
docker compose logs ibgateway
```

### Windows 防火墙配置

如果从其他机器访问 Gateway（例如从另一台 PC 连接），需要开放端口：

```powershell
# 以管理员身份运行 PowerShell

# 开放 Paper Trading 端口
New-NetFirewallRule -DisplayName "IB Gateway Paper" -Direction Inbound -Protocol TCP -LocalPort 4002 -Action Allow

# 开放 Live Trading 端口（谨慎！）
New-NetFirewallRule -DisplayName "IB Gateway Live" -Direction Inbound -Protocol TCP -LocalPort 4001 -Action Allow

# 开放 VNC 端口（监控用）
New-NetFirewallRule -DisplayName "IB Gateway VNC" -Direction Inbound -Protocol TCP -LocalPort 6080 -Action Allow
```

### Docker Desktop 网络模式（重要）

默认情况下，容器内的 Gateway 监听 `0.0.0.0`，在宿主机上通过 `127.0.0.1:4002` 访问。

如果你在 WSL2 中运行 Python 客户端：
- WSL2 → Windows Docker Desktop：使用宿主机 IP（`192.168.x.x`）或 `host.docker.internal`
- 同一 Windows 机器：使用 `127.0.0.1`

---

## Linux/Mac 部署

```bash
# 确保 Docker 已安装
docker --version
docker compose version

# 启动 Paper Trading
docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d

# 启动 Live Trading（⚠️ 真实资金，谨慎使用！）
docker compose -f docker-compose.yml -f docker-compose.live.yml up -d

# 查看日志
docker compose logs -f ibgateway

# 停止
docker compose down
```

---

## 2FA 双因素认证处理

### 重要说明

IB Gateway 登录需要二次验证（2FA）。首次启动后，你需要手动完成登录。

### 操作步骤

1. **启动容器**后等待约 30 秒

2. **打开 VNC 界面**：在浏览器访问 `http://localhost:6080`（noVNC）

3. **在 VNC 中看到登录界面**：
   - IB Gateway 会显示登录窗口
   - 输入用户名和密码
   - 处理 2FA 验证（手机 App / 短信 / 安全设备）

4. **登录成功**后，API 端口才会开放

### 2FA 方式

| 方式 | 说明 |
|------|------|
| IBKR Mobile App | 推荐。手机 App 弹出确认通知 |
| 短信验证码 | 发送到注册手机 |
| 安全卡 / 设备 | 使用 IB Key 或安全令牌 |
| 固定密码 | 需在 IBKR 账户管理中单独申请开通 |

> 💡 **提示**：使用 IBC（IB Controller）可以自动化部分登录流程，但 2FA 仍需手动确认。

### 2FA 超时问题

如果 2FA 超时（默认 60 秒），容器会重试。查看日志：

```bash
docker compose logs --tail=50 ibgateway
```

---

## Paper Trading 说明

### ⚠️ 重要：Paper Trading 的市场数据限制

**Paper Trading 账户的市场数据依赖于 Live 账户的订阅！**

这是 IBKR 的设计：Paper 账户本身没有独立的市场数据订阅，它"借用"对应 Live 账户的数据权限。

**影响：**
- 如果你的 Live 账户没有特定市场的数据订阅，Paper 账户也无法获取实时数据
- 没有订阅的情况下，会收到延迟数据或错误

**解决方案：**
1. 在 IBKR 账户管理 (Account Management) 中订阅所需市场数据
2. 对于测试，美股基础数据通常是免费的（U.S. Securities Snapshot and Futures Value Bundle）

---

## 数据客户端使用

### 安装依赖

```bash
cd data_client
pip install -r requirements.txt
```

### 基础连接示例

```python
import asyncio
from ibkr_client import IBKRClient, ClientConfig

async def main():
    # 连接 Paper Trading
    config = ClientConfig(host="127.0.0.1", port=4002, client_id=1)
    
    async with IBKRClient(config) as client:
        # 健康检查
        health = await client.health_check()
        print(f"Connected: {health.connected}")
        print(f"Account: {health.account}")
        
        await asyncio.sleep(5)  # 保持连接

asyncio.run(main())
```

### 期权链 Greeks 订阅示例

```python
import asyncio
from ib_async import IB
from option_chain import OptionChainFetcher

async def main():
    ib = IB()
    await ib.connectAsync("127.0.0.1", 4002, clientId=1)
    
    fetcher = OptionChainFetcher(ib)
    
    # 订阅 AAPL 最近到期的 ATM ± 5 档期权
    # 注意：内部会自动先订阅 underlying（必须！）
    tickers = await fetcher.subscribe_atm_chain(
        symbol="AAPL",
        strike_radius=5,  # ATM 上下各 5 档，共 ~20 个合约
    )
    
    print(f"订阅了 {len(tickers)} 个期权")
    
    # 等待 Greeks 填充（约 1-3 秒）
    await asyncio.sleep(3)
    
    # 读取 Greeks
    greeks_list = fetcher.extract_all_greeks("AAPL")
    for g in sorted(greeks_list, key=lambda x: x.strike):
        print(
            f"  {g.right} {g.strike:.0f}: "
            f"delta={g.delta:.3f}  "
            f"gamma={g.gamma:.4f}  "
            f"theta={g.theta:.4f}  "
            f"IV={g.impl_vol:.1%}"
        )
    
    ib.disconnect()

asyncio.run(main())
```

---

## 常见坑点与解决方案

### 1. Ticker 订阅限额（每账户 100 个）

**问题**：IB 每个账户最多同时订阅 100 个 ticker。超出会报错 `Max number of market data subscriptions reached`。

**解决方案**（已内置于 `option_chain.py`）：
- 使用 `strike_radius` 参数只订阅 ATM 附近的合约
- 动态筛选：根据当前价格只保留最相关的合约
- 取消不需要的订阅：`await fetcher.cancel_chain("AAPL")`

```python
# 只订阅 ATM ± 3 档（6 个 strike × 2 个 right = 12 个合约）
tickers = await fetcher.subscribe_atm_chain("AAPL", strike_radius=3)
```

### 2. 必须先订阅 Underlying 才能计算 Greeks

**问题**：直接订阅期权不会触发 Greeks 计算。IB 需要知道标的价格。

**解决方案**（已内置）：
`option_chain.py` 中的 `subscribe_atm_chain()` 会自动先订阅 underlying。

```python
# ⚠️ 错误做法：直接订阅期权
ib.reqMktData(option_contract, "101", False, False)  # Greeks 不会出现！

# ✅ 正确做法：先订阅 underlying
ib.reqMktData(stock_contract, "101", False, False)   # 先订阅 underlying
await asyncio.sleep(1)
ib.reqMktData(option_contract, "101", False, False)  # 再订阅期权，Greeks 才会计算
```

### 3. 断线后需要重新订阅所有 Symbol

**问题**：IB Gateway 断开重连后，所有市场数据订阅都会丢失。

**解决方案**（已内置于 `reconnect.py`）：
- `ReconnectManager` 跟踪所有订阅
- 重连成功后自动 replay 所有订阅
- 支持指数退避（避免过快重试）

```python
from reconnect import ReconnectManager, ReconnectConfig

manager = ReconnectManager(ib, config=ReconnectConfig(
    base_delay=5.0,      # 第一次重连等 5 秒
    max_delay=60.0,      # 最长等 60 秒
    max_attempts=0,      # 无限重试
))

@manager.on_reconnect
async def on_reconnect():
    print("重连成功！所有订阅已自动恢复")
```

### 4. Paper Trading 市场数据依赖 Live Session

见 [Paper Trading 说明](#paper-trading-说明)。

---

## 健康检查与监控

### Shell 健康检查

```bash
# 基础检查（paper 端口）
./scripts/healthcheck.sh

# 检查所有端口
./scripts/healthcheck.sh --vnc

# 检查远程主机
./scripts/healthcheck.sh --host 192.168.1.100

# 只检查 live 端口
./scripts/healthcheck.sh --live-only
```

### Python Smoke Test

```bash
# 检查默认 paper 端口
python3 scripts/smoke_test.py

# 检查所有端口
python3 scripts/smoke_test.py --all

# JSON 输出（适合监控系统）
python3 scripts/smoke_test.py --all --json

# 等待 90 秒后再测试（容器启动时）
python3 scripts/smoke_test.py --wait 90
```

### Docker 内置健康检查

`docker-compose.yml` 已配置健康检查，可通过以下命令查看：

```bash
docker inspect ibgateway | python3 -c "import sys, json; h=json.load(sys.stdin)[0]['State']['Health']; print(h['Status'])"
```

---

## 端口说明

| 端口 | 协议 | 用途 | 默认 |
|------|------|------|------|
| 4001 | TCP | IB Gateway Live Trading API | ✓ |
| 4002 | TCP | IB Gateway Paper Trading API | ✓ |
| 6080 | HTTP/WS | noVNC Web 界面（远程监控） | ✓ |

### 连接示例

```python
# Paper Trading（开发/测试）
ib.connectAsync("127.0.0.1", 4002, clientId=1)

# Live Trading（⚠️ 真实资金！）
ib.connectAsync("127.0.0.1", 4001, clientId=1)
```

---

## 常见问题

### Q: 容器启动后端口不通？

**A:** IB Gateway 需要 60-90 秒完成初始化。等待后再测试：
```bash
sleep 90 && python3 scripts/smoke_test.py
```

### Q: 登录后端口还是不通？

**A:** 检查是否需要 2FA。访问 `http://localhost:6080` 查看 VNC 界面。

### Q: Greeks 全是 None？

**A:** 常见原因：
1. 没有先订阅 underlying（使用 `option_chain.py` 的 `subscribe_atm_chain` 会自动处理）
2. 等待时间不够（需要 1-3 秒填充）
3. 没有市场数据订阅（Paper Trading 需要 Live 账户有订阅）

### Q: 报错 `Max number of market data subscriptions reached`？

**A:** 已超出 100 个 ticker 限额。减小 `strike_radius` 或取消其他订阅。

### Q: Windows Docker Desktop 无法访问 4002 端口？

**A:** 确认：
1. Docker Desktop 正在运行（系统托盘）
2. 容器状态是 `healthy`：`docker compose ps`
3. 没有防火墙阻止（检查 Windows Defender 防火墙）
4. 如果从 WSL2 访问，使用 `host.docker.internal:4002` 代替 `127.0.0.1:4002`

### Q: 如何切换 Live 和 Paper 模式？

```bash
# 停止当前
docker compose down

# 切换到 Live（⚠️ 真实资金！）
docker compose -f docker-compose.yml -f docker-compose.live.yml up -d

# 切换回 Paper
docker compose -f docker-compose.yml -f docker-compose.paper.yml up -d
```

---

## 技术参考

- [extrange/ibkr-docker](https://github.com/extrange/ibkr-docker) - 基础镜像
- [ib-async](https://github.com/ib-api-reloaded/ib_async) - Python IB API（ib_insync 的活跃维护分支）
- [IBC](https://github.com/IbcAlpha/IBC) - IB Controller（自动化登录）
- [IB API 文档](https://interactivebrokers.github.io/tws-api/) - 官方 API 参考

---

## 许可证

MIT License
