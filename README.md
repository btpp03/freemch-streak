# freemch-streak

FreeMcHosting 每日签到（Rewards daily streak）自动化：每天自动登录 → 领当日 credits → 报余额。

日收益：Day 1 = 0.5 → Day 7 = 3.5 → 第 8 天起每天 3.5 credits（无上限）。
免费服成本：默认配额约 0.275 credits/天（3 天扣 0.825），余额上限 25。

## 一次性配置

1. **仓库 Settings → Secrets and variables → Actions** 添加：

| Secret | 必填 | 说明 |
|---|---|---|
| `FMCH_EMAIL` | ✅ | 账号邮箱（如 btpp05@gmail.com） |
| `FMCH_PASSWORD` | ✅ | 账号密码 |
| `PROXY_SERVER` | 推荐 | 住宅出口，如 `socks5://user:pass@host:port`；GA 机房 IP 大概率过不了 Turnstile |
| `NODE_LINK` | 可选 | vless:// 节点，workflow 会自动起 sing-box 并给出 `socks5://127.0.0.1:1080`（此时 `PROXY_SERVER` 填这个值） |
| `TG_BOT_TOKEN` / `TG_CHAT_ID` | 可选 | 成功/失败都发 Telegram |

2. **手动跑一次验证**：Actions → `FreeMcHosting daily streak` → Run workflow。

3. **定时**：仓库里的 `schedule` 是 00:10 UTC（北京 08:10）。GitHub 原生定时经常不触发，建议在 cron-job.org 建一个每天 00:10 UTC 的 job，请求：

```
POST https://api.github.com/repos/<owner>/freemch-streak/actions/workflows/daily.yml/dispatches
Authorization: Bearer <有 repo 权限的 PAT>
Accept: application/vnd.github+json
Body: {"ref":"main"}
```

## 退出码

| 码 | 含义 | 处理 |
|---|---|---|
| 0 | 领取成功/今日已领 | — |
| 1 | 登录失败（密码或 Turnstile） | 看 artifact 里的截图，多半是出口 IP 不行 |
| 3 | 30 天人机校验到期 | Rewards 被锁，需要人工解一次 4 字符校验 |

## 本地调试

```bash
pip install playwright && python -m playwright install chromium
FMCH_EMAIL=... FMCH_PASSWORD=... PROXY_SERVER=socks5://127.0.0.1:1080 \
FMCH_CHROME=/path/to/chrome \
xvfb-run -a -s "-screen 0 1400x1000x24" python claim.py
```

`FMCH_CHROME` 可选：本机已有 chromium 时指定可跳过 `playwright install`。
