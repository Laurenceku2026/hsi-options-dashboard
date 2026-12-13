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

看板目前**公开访问，无需账号密码**：打开 `http://115.29.227.169:8501/` 或 `https://hsi.techlife-suite.com/` 即可看到全部图表、表格与解读，朋友可直接打开试用，不受管理员功能影响。

标题列最右侧的 ⚙️ 齿轮对所有人可见，但只是**管理员入口**：点击后需输入独立的管理员账号密码，验证通过才进入用户管理页；普通访客点开只会看到登录框，返回即可继续用看板。管理员不是公开 `users` 表里的账号，不占免费次数，也不出现在被管理的用户列表中。详见「管理员控制台」。

- `hsi_dashboard/auth.py` 提供 PBKDF2 用户库与 HMAC 签名 token；`hsi_dashboard/admin_ui.py` 提供独立的管理员会话（独立 cookie `hsi_admin`、2 小时过期、连续失败锁定）
- `scripts/test_auth.py` 验证登录模块自身逻辑；`scripts/test_app_ui.py` 验证「免登录直达看板 + 齿轮可见」
- `scripts/init_admin.py` 是早期本地脚本，与现在这套管理员体系无关，保留但未启用
- ECS 磁盘上原有的 `data/users.json`、`.auth_secret` 不再被读取；两者已在 `.gitignore`，仓库为 public，切勿提交
- 备份 `data/` 仍会一并备份 OI 快照
- 账号密码走 8501 明文 HTTP 有风险，正式使用请走 `https://hsi.techlife-suite.com/`。该域名是橙云 CNAME（DNS 里显示为 `Tunnel → hsi-webhook`），由 Cloudflare 边缘终止 TLS 后经现有 Cloudflared Tunnel 回源 ECS 的 `127.0.0.1:8080`（Nginx 纯 HTTP，同时反代 8501 与 `/legal/` 四页静态条款），因此绕开阿里云大陆 ECS 对未备案域名的 SNI 拦截，且有 Let's Encrypt 可信证书、不再弹证书警告。旧入口 `https://115.29.227.169/` 仍可用但为自签证书；Nginx 配置见 `scripts/ecs_setup_https.sh`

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

升级付款为**一次点击直达**：打开方案 dialog 时即按当前账号与方案预先建立 Stripe Checkout Session 并缓存（换账号或换方案才重建），
所以「前往付款」本身就是一个链接按钮，点击后在新分页直接打开 Stripe 付款页，不再需要先创建 Session、再点「开启付款页」。
付款完成后 Stripe 以 `success_url` 回到本站，`handle_checkout_return()` 自动登录并即时升为专业版；Session 建立失败时 dialog 显示「重试」。

**付款后快速返回**（2026-12-13）：`success_url` / `cancel_url` 落在访客**当前访问的地址**——`account_ui.current_app_origin()` 读 Nginx 的
`X-Forwarded-Proto` / `X-Forwarded-Host`（直连 8501 时读 `Host`），经 `stripe_billing.safe_return_base()` 白名单校验后才交给 Stripe，
因此不会跳去另一个域名重新做 DNS/TLS 握手，原有会话 cookie 也仍在作用域内；不可信 Host 或 live 模式下的 http 地址一律回退到
`https://hsi.techlife-suite.com`。返回页只做**一次** Stripe API（`expand[]=subscription`、10 秒超时），不 `st.rerun()`、不往网址写 token，
所以整份 Streamlit 脚本只跑一轮就显示看板。Webhook 与 `sync_subscriptions.py` 仍作为兜底。

注意：付款成功后 Stripe 自己托管的确认页（绿色按钮 / 自动跳转倒计时）由 Stripe 渲染，Checkout Session API 没有参数可跳过；
点该页的绿色按钮即可立即返回。若将来要连这一步也省掉，需要改用 Stripe Payment Links 的 "Don't show confirmation page"
或 Embedded Checkout（会失去按账号自动登录的能力，需另行设计）。

| 路径 | 说明 |
|------|------|
| `hsi_dashboard/store.py` | ECS 本地 SQLite（users / usage_events / subscriptions / processed_events），PBKDF2 密码、HMAC 会话、幂等计数、事件去重 |
| `hsi_dashboard/account_ui.py` | 侧栏账户区、登录/注册、方案选择、计费守卫 |
| `hsi_dashboard/billing.py` / `stripe_billing.py` | test/live 三支 Price 映射、Checkout / Portal REST 封装、Webhook 验签 |
| `stripe_webhook_service.py` | 4242 端口独立 webhook 服务；公网入口 `https://hooks.techlife-suite.com/stripe/webhook` 经 Cloudflare Tunnel → `127.0.0.1:4242`（绕开大陆 ECS 对 TLS 1.2 + SNI 的拦截） |
| `scripts/hsi-stripe-webhook.service` | systemd unit |
| `scripts/stripe.env.example` | 环境变量模板（不含真实密钥） |
| `scripts/sync_subscriptions.py` | 从 Stripe 直接对账订阅状态的兜底脚本（仅处理 `metadata.app=hsi`），webhook 未送达时可在 ECS 手动运行 |

密钥只放 ECS 的 `/etc/hsi-dashboard/stripe.env`（600），不进 Git；切换环境只需改 `STRIPE_MODE`。
Webhook 事件至少订阅：`checkout.session.completed`、`invoice.paid`、`invoice.payment_failed`、
`customer.subscription.updated`、`customer.subscription.deleted`。

Webhook 公网链路（2026-12-13 起）：Stripe → Cloudflare 边缘（TLS 1.2/1.3）→ Cloudflared Tunnel `hsi-webhook` → ECS `127.0.0.1:4242`。`hooks.techlife-suite.com` 为橙云 CNAME 指向隧道，ECS 上 `cloudflared` 以 systemd 服务常驻；Stripe endpoint 改域名不需要更换 `whsec_`。原因：阿里云大陆 ECS 对未备案域名的 `TLS 1.2 + SNI` 会直接 RST，而 Stripe webhook 只支持 TLS 1.2，故须借 Cloudflare 边缘终止 TLS 后走隧道回源。

## 管理员控制台

右上角 ⚙️ → 输入管理员账号密码 → 用户管理页。功能：

- **用户列表**：邮箱、方案（免费 / 专业版）、状态（启用 / 停用）、已用次数、剩余次数、登录次数、注册时间、最后登录时间
- **新增用户**：可自定义密码，输入框预设 `1234567`；可选免费 / 专业版
- **单用户操作**：设为专业版 / 免费、启用 / 停用、重置用量计数、重置密码（预设 `1234567`）、删除（需勾选确认）
- **最近登录**：展开可看该用户最后 5 次登录时间。`login_history` 表在每次成功登录时写入（普通登录、注册、Checkout 付款返回自动登录都计入）

| 路径 | 说明 |
|------|------|
| `hsi_dashboard/admin_ui.py` | 管理员登录、会话、用户管理页 |
| `hsi_dashboard/store.py` | `login_history` 表 + `list_accounts` / `admin_create_user` / `admin_delete_user` / `admin_set_password` / `admin_set_tier` / `admin_set_active` / `admin_reset_usage` |
| `scripts/admin.env.example` | 环境变量模板（不含真实凭据） |

**凭据不进 Git**：管理员账号与密码摘要只放 ECS 的 `/etc/hsi-dashboard/admin.env`（600），由 systemd drop-in `admin-env.conf` 以 `EnvironmentFile=` 注入 `hsi-streamlit`。优先用 `HSI_ADMIN_PASSWORD_SHA256`（本机算好 SHA-256 摘要再写入，env 文件里不存明文），也支持 `HSI_ADMIN_PASSWORD` 明文回退；本地开发可改用 `.streamlit/secrets.toml` 同名变量。变量未配置时齿轮只显示「管理员未配置」，不会留任何后门。生成摘要：

```bash
python3 -c "import hashlib; print(hashlib.sha256(b'YOUR_PASSWORD').hexdigest())"
```

管理员会话由 `store.server_secret()` 签发独立 HMAC cookie，与公开用户 `hsi_auth` 域分离；管理员用户名变更或服务端签名密钥轮换后旧会话立即失效，会话本身 2 小时过期。

本地验证：

```
.venv/Scripts/python.exe scripts/test_billing.py
.venv/Scripts/python.exe scripts/test_webhook_service.py
.venv/Scripts/python.exe scripts/test_app_ui.py
.venv/Scripts/python.exe scripts/test_lang_switch.py
.venv/Scripts/python.exe scripts/test_checkout_return.py
.venv/Scripts/python.exe scripts/test_checkout_direct.py
.venv/Scripts/python.exe scripts/test_checkout_fast_return.py
.venv/Scripts/python.exe scripts/test_admin_store.py
.venv/Scripts/python.exe scripts/test_admin_ui.py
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
| `hsi_dashboard/admin_ui.py` | 右上角 ⚙️ 管理员登录与用户管理页 |
| `hsi_dashboard/data_fetcher.py` | 富途期权链 + 快照 |
| `hsi_dashboard/algorithm.py` | OIC、墙、共振、流向标签 |
| `hsi_dashboard/technical.py` | MACD / RSI / SMA89、开盘时段过滤 |
| `hsi_dashboard/history_store.py` | 本地 OI 日快照 |

## 与说明文档的对应关系

- **看板说明书**：OIC、简化 LC/SC/SP/LP、三盘共振、Streamlit 图表、紫微侧栏 — 已实现。
- **自动计算.docx**：逐笔 `r` 拆分、ΔMoney=ΔOI×50×行权价 — 侧栏 `r` 与 `delta_money_strike` 列预留；无 Tick 时用简化矩阵为主。

## 许可

私有使用；行情数据遵从富途用户协议。