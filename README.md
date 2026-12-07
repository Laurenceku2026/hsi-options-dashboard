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
| `AUTH_SECRET_KEY` | 会话 token 的 HMAC 签名密钥；ECS 上必填，随机生成，**不要提交到 GitHub** |

无需填写富途账号密码（已在 OpenD 侧登录）。**不要**把账号、密钥写进 GitHub。

## 登录与用户管理（ECS 本地）

全站登录门禁，用户库在 ECS 磁盘 `data/users.json`（PBKDF2 哈希、权限 0600），无 Supabase 等外部身份服务。

首次部署在服务器上生成管理员账号（明文密码只从环境变量读取，不落盘）：

```bash
cd /opt/hsi-options-dashboard
HSI_ADMIN_PASSWORD='<admin-password>' .venv/bin/python scripts/init_admin.py \
    --username <admin-username> --role admin
```

- 新增用户：同上改 `--username` / `--role viewer`；重置密码加 `--reset`
- 右上角 ⚙️：登录后修改密码、查看用户、手动新增用户、登出；不提供公开注册
- 改密码或停用账号会立即让所有旧会话失效；连续 5 次密码错误锁定 60 秒
- 备份 `data/` 即同时备份用户库与 OI 快照；`users.json`、`.auth_secret`、`*.key/crt` 已在 `.gitignore`
- 测试：`scripts/test_auth.py`（纯逻辑）、`scripts/test_app_ui.py`（登录门禁 + 已登录首屏）

Nginx + 自签 HTTPS 配置见 `scripts/ecs_setup_https.sh`（443 需在阿里云安全组放行）。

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