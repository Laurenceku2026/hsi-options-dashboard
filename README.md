# 恒指期权月度策略看板

基于富途 OpenD 的 **Streamlit 数据看板**：识别 Call/Put 墙（OIC）、ΔOI 资金标签（LC/SC/SP/LP）、近月/次月/季月三盘共振，并叠加恒指日 K 技术指标与紫微备忘栏。

> **声明**：纯看板，无自动下单。富途普通行情无逐笔主动买卖方向，方向标签默认用「ΔOI + 价格涨跌」矩阵；完整公式可在侧栏用假设主动买占比 `r` 扩展（见 `恒指期权自动计算.docx`）。

## 架构示意

```mermaid
flowchart LR
  subgraph cloud [阿里云 ECS]
    OpenD[富途 OpenD]
  end
  subgraph runtime [运行 Streamlit 的位置]
    App[本 App / futu-api]
  end
  Futu[富途行情服务器]
  OpenD <-->|行情| Futu
  App -->|TCP host:port 默认 11111| OpenD
```

- **你的理解基本正确**：阿里云跑 OpenD；App **不是**连阿里「网页」，而是连 OpenD 的 **TCP 端口** 取数。
- **本机 `streamlit run`**：须先 `ssh -L 11111:127.0.0.1:11111 …`，Secrets 里 `FUTU_HOST=127.0.0.1`。
- **Streamlit Cloud（美国机房）**：默认 **访问不到** 你云上 `127.0.0.1`；要在 **同一台 ECS 再跑 Streamlit**，或 VPN/内网把 OpenD 地址配进 Secrets。连不上时设 `USE_MOCK_DATA=true`。

## Streamlit Secrets 写什么

在 [Streamlit Cloud](https://share.streamlit.io) → 你的 App → **Settings → Secrets**，粘贴（与 `.streamlit/secrets.example.toml` 相同）：

```toml
FUTU_HOST = "127.0.0.1"
FUTU_PORT = 11111
UNDERLYING_CODE = "HK.800000"
USE_MOCK_DATA = false
```

| 变量 | 含义 |
|------|------|
| `FUTU_HOST` | OpenD 地址：本机隧道或 ECS 上为 `127.0.0.1` |
| `FUTU_PORT` | OpenD 端口，默认 `11111` |
| `UNDERLYING_CODE` | 恒指代码，默认 `HK.800000` |
| `USE_MOCK_DATA` | `true` = 不连 OpenD，用内置演示数据 |
| `AUTH_SECRET_KEY` | （登录功能停用中，当前不读取）未来恢复登录时用作会话 token 的 HMAC 签名密钥，**不要提交到 GitHub** |

无需填写富途账号密码（已在 OpenD 侧登录）。**不要**把账号、密钥写进 GitHub。

## 访问方式（当前免登录）

看板目前**公开访问，无需账号密码**：打开 `http://115.29.227.169:8501/` 即可看到全部图表、表格、Excel 下载与全局智能解读。未登录时不再显示登录门户，标题列最右侧也没有 ⚙️ 管理员齿轮，朋友可直接打开试用。

`hsi_dashboard/auth.py`（PBKDF2 用户库、HMAC 签名 token、管理员面板）仍保留在仓库中，但**未接入 `app.py`**。这样既能让朋友直接使用，也为日后「注册 / 免费 30 次 / Stripe 专业版」保留可复用基础；恢复门禁只需在 `main()` 重新调用 `ensure_authenticated()` 与 `render_admin_gear()`。

- ECS 磁盘上原有的 `data/users.json`、`.auth_secret` 不再被读取；两者已在 `.gitignore`，仓库为 public，切勿提交
- `scripts/test_auth.py` 测的是该模块自身逻辑，仍可通过；`scripts/test_app_ui.py` 现在验证「免登录直达看板」
- `scripts/init_admin.py` 保留但未启用；日常使用不需要它
- 备份 `data/` 仍会一并备份 OI 快照
- 若日后重新启用登录或收费，务必先在阿里云安全组放行 443 并改用可信 HTTPS，避免账号密码走 8501 明文 HTTP
- Nginx + 自签 HTTPS 配置见 `scripts/ecs_setup_https.sh`（443 需在阿里云安全组放行）

## 本地运行

1. 云端 OpenD 已运行时，在本机建立隧道：

   ```bash
   ssh -L 11111:127.0.0.1:11111 root@115.29.227.169
   ```

2. 安装依赖并启动：

   ```bash
   cd "C:\Users\Laurence\My_data\My project\恒指期权自动计算"
   pip install -r requirements.txt
   streamlit run app.py
   ```

3. 可选：复制 `.streamlit/secrets.example.toml` → `.streamlit/secrets.toml` 修改 `FUTU_HOST` / `FUTU_PORT`。

4. **ΔOI**：首次运行 ΔOI 为 0；勾选侧栏「保存今日 OI 快照」后，次日会读取 `data/oi_snapshots.json` 计算增减。

## 部署到 Streamlit Cloud（GitHub）

1. 在 GitHub 新建仓库并推送本目录（勿提交 `secrets.toml` 与 `data/oi_snapshots.json`）。
2. [share.streamlit.io](https://share.streamlit.io) → New app → 选仓库、`app.py`。
3. **OpenD 连通性**：
   - **推荐**：在同一台阿里云 ECS 上跑 Streamlit（与 OpenD 同机 `127.0.0.1:11111`），或 VPN/专线访问 OpenD 端口。
   - 公网直连 OpenD 有安全风险，不建议裸暴露 11111。
4. 在 App Settings → Secrets 中配置：

   ```toml
   FUTU_HOST = "127.0.0.1"
   FUTU_PORT = 11111
   USE_MOCK_DATA = false
   ```

5. 无 OpenD 时可设 `USE_MOCK_DATA = true` 或界面打开「演示数据」验收 UI。

## 账户与订阅（阶段 B）

当前看板**免登录公开访问**：所有内容可直接浏览，仅以下动作消耗次数（免费 30 次终身）：
手动刷新数据、导出 Excel、全局智能解读。点「升级到专业版」时才要求邮箱 + 密码登录/注册，
专业版不限次数；界面不展示内部规则。

| 路径 | 说明 |
|------|------|
| `hsi_dashboard/store.py` | ECS 本地 SQLite（users / usage_events / subscriptions / processed_events），PBKDF2 密码、HMAC 会话、幂等计数、事件去重 |
| `hsi_dashboard/account_ui.py` | 侧栏账户区、登录/注册、方案选择、计费守卫 |
| `hsi_dashboard/billing.py` / `stripe_billing.py` | test/live 三支 Price 映射、Checkout / Portal REST 封装、Webhook 验签 |
| `stripe_webhook_service.py` | 4242 端口独立 webhook 服务（Nginx 已转发 `/stripe/webhook`） |
| `scripts/hsi-stripe-webhook.service` | systemd unit |
| `scripts/stripe.env.example` | 环境变量模板（不含真实密钥） |
| `scripts/sync_subscriptions.py` | 从 Stripe 直接对账订阅状态的兜底脚本（仅处理 `metadata.app=hsi`），webhook 未送达时可在 ECS 手动运行 |

密钥只放 ECS 的 `/etc/hsi-dashboard/stripe.env`（600），不进 Git；切换环境只需改 `STRIPE_MODE`。
Webhook 事件至少订阅：`checkout.session.completed`、`invoice.paid`、`invoice.payment_failed`、
`customer.subscription.updated`、`customer.subscription.deleted`。

本地验证：

```
.venv/Scripts/python.exe scripts/test_billing.py
.venv/Scripts/python.exe scripts/test_webhook_service.py
.venv/Scripts/python.exe scripts/test_app_ui.py
.venv/Scripts/python.exe scripts/test_lang_switch.py
.venv/Scripts/python.exe scripts/test_checkout_return.py
```

## 公開條款頁（Stripe Checkout 用）

四個靜態頁放在 `site/legal/`，部署腳本 `scripts/ecs_setup_legal.sh` 會把它們裝到 ECS 的
`/var/www/hsi-legal/`，並在 `hsi.techlife-suite.com` 的 443 server 塊加入
`include snippets/hsi-legal.conf;`。腳本可重複執行，會先備份設定、`nginx -t` 失敗自動回滾。

| 頁面 | 公開 URL |
|------|----------|
| 服務條款 | `https://hsi.techlife-suite.com/legal/terms.html` |
| 私隱政策 | `https://hsi.techlife-suite.com/legal/privacy.html` |
| 退款政策 | `https://hsi.techlife-suite.com/legal/refund.html` |
| 免責聲明 | `https://hsi.techlife-suite.com/legal/disclaimer.html` |

Stripe Dashboard 的 Checkout / Customer Portal 設定填 **terms** 與 **privacy** 兩支 URL；
退款與免責已在四頁頂部互鏈，不需另外設定。頁內聯絡一律 `Techlife2027@gmail.com`，
AI 免責只寫「AI 生成內容可能有誤」，不展示內部規則。

部署（在 ECS 上，倉庫已更新後）：

```bash
sudo bash /opt/hsi-options-dashboard/scripts/ecs_setup_legal.sh
```

## 项目结构

| 路径 | 说明 |
|------|------|
| `app.py` | Streamlit 主界面 |
| `hsi_dashboard/data_fetcher.py` | 富途期权链 + 快照 |
| `hsi_dashboard/algorithm.py` | OIC、墙、共振、流向标签 |
| `hsi_dashboard/technical.py` | MACD / RSI / SMA89、开盘时段过滤 |
| `hsi_dashboard/history_store.py` | 本地 OI 日快照 |

## 与说明文档的对应关系

- **看板说明书**：OIC、简化 LC/SC/SP/LP、三盘共振、Streamlit 图表、紫微侧栏 — 已实现。
- **自动计算.docx**：逐笔 `r` 拆分、ΔMoney=ΔOI×50×行权价 — 侧栏 `r` 与 `delta_money_strike` 列预留；无 Tick 时用简化矩阵为主。

## 许可

私有使用；行情数据遵从富途用户协议。