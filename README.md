# 钟表游丝校准台 · cc-watchhair-lab

其他垂类 · 钟表游丝校准台（从零新建，禁同皮换骨）。

- 端口：**14300**
- 栈：tornado
- 导航壳：timeline / 主题 gunmetal
- 主链：机芯入台 → 游丝选配 → 摆轮装校 → 等时性测 → 位差测 → 温度补偿 → 走时走字 → 出厂检定签
- 登录：`dispatcher` / `watchhair`；`observer` / `watchhair`
- 禁同骨：切向/粗磨/克拉/品位证/回测批/风控尺
- 15 切口：`题库/watchhair_15切口规划_20261204.md`

```powershell
cd claude-workspace/scripts
python _smoke_lab_access.py --dir ..\cc-watchhair-lab --keep-up
```

## watchhair-15 · 南糯出厂放行（签章 + 承运单号 + 封箱指纹 三捆死）

放行落账必须把「出厂检定签章（`seal_code` 且签状态为已签发/已放行/已封/正式）」
「承运单号 `carrier_no`」「封箱指纹 `box_fingerprint`」捆死；缺承运单号或缺封箱指纹，
正式放行不立，点击放行即抛 `ReleaseBlocked`（HTTP 400，`missing` 列出 `signature` /
`carrier_no` / `box_fingerprint`），单事务整笔回滚——放行条数不增、半截承运不留账、
签章灯不亮冒充已放行。

- 数据账册（`backend/db.py`）：`ship_carrier`（一签一页承运附页，`cert_id UNIQUE`）、
  `ship_release`（正式放行单，`release_no UNIQUE` + `cert_id UNIQUE` 硬兜底）、
  `ship_intent`（乙案切流物化包）、`rate_archive`（乙案活走字只读快照层）。
- 领域口：`backend/services/ship_svc.py` 是列表灯态 / 详情 / 复核 / 两套读集合的
  唯一读模型 `release_board()`；`hair_gate.snapshot()/triage()` 把四条放行就绪检查与
  「签章席 / 承运附页」红项分发到全部五页与检定闸。
- 甲案：`POST /api/certs/{id}/release`（可同捆携带承运字段，失败随事务回滚）。
- 乙案：`POST /api/certs/{id}/intent` 物化意图并冻结关联活走字到 `rate_archive`
  （正式侧 `ship_release` 先不落，活表后续可改而归档不变，两套读集合分叉）；
  补承运后 `POST /api/ship/intents/{id}/promote` 走同一门闩升正，
  `.../withdraw` 整笔撤回；重复升正/重复放行幂等返回同一 `release_no`。
- 其他口：`GET /api/ship/board|releases|carrier-set|intents`、`GET /api/certs/{id}`
  （详情写出四灯与缺项）、`POST /api/certs/{id}/carrier`。写口仅 `dispatcher`
  （`observer` 只读，写返回 403）。
- 前端五页（`frontend/`）按 出厂检定签 → 走时走字 → 温度补偿 → 位差测 → 机芯入台
  走查：`certs.html` 放行台四灯/承运输入/甲乙动作/详情/复核/物化包；`rates.html`
  放行集合口径面板（活表可刷状态但不进放行）；`temps.html` 承运读数联读（空集红）；
  位差/机芯页经 `common.js` 的 triage 渲染收到三红分发。

### 测试（TDD：三个 wh_ship 文件先红后绿）

```bash
python3 -m venv /tmp/whvenv && /tmp/whvenv/bin/pip install pytest==8.3.3 tornado==6.4.1
/tmp/whvenv/bin/python -m pytest tests/test_wh_ship_alpha.py \
  tests/test_wh_ship_beta.py tests/test_wh_ship_race.py -v
/tmp/whvenv/bin/python -m pytest tests/ -v
```

- `tests/test_wh_ship_alpha.py`：甲案缺项整笔回滚、半截承运回滚、灯态、三面同缺、HTTP/403。
- `tests/test_wh_ship_beta.py`：乙案物化不落正式、归档冻结、活表改不动归档、升正门闩与幂等。
- `tests/test_wh_ship_race.py`：Barrier 并发双发/四发只落一单、`UNIQUE` 硬约束、幂等同单号。

### 交付脚本（仅标准库，先起服务）

```bash
WATCHHAIR_DATA=/tmp/wh-live-data WATCHHAIR_PORT=14300 \
  PYTHONPATH=backend /tmp/whvenv/bin/python backend/main.py
python3 scripts/wh_five_pages_check.py            # 五页走查 + 契约标记（28 项）
python3 scripts/wh_ship_race_requests.py          # 偷放行红探针 + 并发双请求双单核对
python3 scripts/wh_beta_flow_check.py             # 乙案物化/分叉/归档/升正全链路
python3 scripts/wh_carrier_rate_reconcile.py      # 承运+活表联查账实核对
```

实测留证目录：`/tmp/wh-evidence/`（红阶段日志 `red-run-*.log`、全量绿 `full-run-final.log`、
live 五页/race/beta/reconcile 日志）。最终全量 `20 passed`。
