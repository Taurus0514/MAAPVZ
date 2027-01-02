# UPSTREAM 对齐铁律

> 面向 `MAAPVZ-iOS` 与 upstream（`Taurus0514/MAAPVZ`）同步的不可违反规则。
> 来源：2026-12-30 本轮 49 条（AutoPlay 大功能）+ 前轮 16 条同步的实测教训。
> 与 `AGENTS.md` 铁律并行生效；本文件只约束 upstream 对齐与 iOS 坐标适配。

---

## 一、六条红线

### 1. 按顺序，不跳序

按 upstream 拓扑顺序**旧→新逐条**确认合入，不批量乱序合并。

- **原因**：乱序会让中间版本互相覆盖、后续补丁过时。
- **教训**：本轮曾乱序合入 11 条后全部撤回，改为按拓扑顺序重做，问题消失。

### 2. 坐标三级复用，禁止直接平移

| 优先级 | 依据 | 说明 |
|---|---|---|
| ① | `agent/assets/resource/coords.json` | iOS 实测棋盘 / 卡槽 / 能量豆 / 铲子等 |
| ② | `assets/resource/pipeline` 已有节点 ROI | **同模板 / 同 OCR 文本 / 同功能**的实测值必须复用 |
| ③ | 屏幕中心锚定 `x−122` | 1280→1036；贴左缘、全宽边界保留 |

- **禁区**：正则批量平移不得误伤分辨率元组 `(720,1280)`、滑动终点、UI `minsize`。
- **标注**：所有推算值标「未真机验证」，实测后回填实测坐标。
- **教训**：本轮只查了 `coords.json`，漏掉第 ② 级，全量对照 HEAD 的 125 个 pipeline 文件（476 个 ROI）后查出 **7 处误换算**：

| 位置 | 原推算值 | 应复用实测值 | 来源 |
|---|---|---|---|
| `AutoPlay/selection/level_select.py` 开始战斗 | `[428,526,180,53]` | `[550,526,180,53]` | `功夫13_开始战斗` |
| `get_gold_coins/kungfu13.py` 街机 | `(544,602,168,114)` | `(666,602,168,114)` | `功夫13_使用街机` |
| `get_gold_coins/kungfu13.py` 加速 | `(1022,8,62,64)` | `(895,5,75,70)` | `通用_加速` |
| `get_gold_coins/manager.py` 下一波 | `(1046,167,112,93)` | `(1046,167,113,93)` | `碎片挑战_下一波_ref` |
| `builtin/{egypt8,kungfu13}.json` 加速 | `[1004,5,76,73]` | `[895,5,75,70]` | `通用_加速` |
| `AutoPlay/parsing/job.py` `start_battle_roi` | `[826,640,190,70]` | `[810,645,215,65]` | `无尽挑战_选取植物_开始战斗` |
| `AutoPlay/parsing/job.py` `no_cards_roi` | `[0,640,150,70]` | `[22,660,75,27]` | `无尽挑战_识别开始战斗_清空卡牌` |

> 纯平移并不可靠：如 `GREEN_SEARCH_ROI` 现值为 `[130,392,620,270]`（iOS 实测，旧 `[12,389,606,270]` 漏掉最右列），不是 x−122 的结果。

### 3. 整文件覆盖必须做本地差异合并

上游重写整个文件时，**禁止直接取上游最终版**。先列出 HEAD 中的 iOS 本地定制，逐项保留后再补必要适配。

- **教训**：上游 `91a86100` 重写 `assets/resource/task/get_gold_coins/gold_coins.json`，把本地定制（`6727b561` 引入）的「无尽训练第一关」「无尽训练第二关」两个 case 与 `无尽刷金币_循环次数` option 一并冲掉；对应 pipeline `01_endless_gold_train.json` 仍在，却没了入口。
- **修复口径**：从 HEAD 恢复两个 case 与 option，并补 `"action": "DoNothing"` 覆盖上游新版 `刷金币_前置检查` 默认的 `Custom / FarmWinsAndCoins`。

### 4. 两份 `interface.json` 是「源文件 → 运行副本」

- `assets/interface.json`：**唯一真源**，纳入 Git。
- `install-mxu/interface.json`：本地运行副本，被 `.gitignore` 忽略，MXU 只读它。
- CI 打包由 `tools/install.py` 复制源文件并替换 agent 路径；本地开发需手工同步 task / import / description 及 `./python/Scripts/python.exe`、`./agent/main.py` 等运行路径。

> 只改源文件时，MXU 界面看不到新功能（曾出现「MXU 里找不到禅境花园」）。

### 5. AI 不碰 `git commit` / `git push`

承接 `AGENTS.md` 铁律 8：提交与推送只由用户本人执行。

- 回撤用 `git stash push -u`，不用硬删，随时可恢复。
- 大变更先隔离（stash / worktree），保证稳定版随时可运行，不在主工作区直接叠加大规模推算坐标。

### 6. JSON 注释只用 `//`

Pipeline JSON 支持 `//` 注释与尾逗号，**不支持 `#`**。补丁中的注释同样必须用 `//`。

---

## 二、固定操作流程

```text
git show --binary <commit> > patch
  → 按 diff --git 分段过滤安卓端 / 本地定制文件
  → git add -A && git apply --3way
  → 解冲突 → git reset -q
  → 坐标对照：coords.json → pipeline 已有 ROI → 屏幕中心锚定
  → 跑门禁（全绿）
  → 记录决策到 UPSTREAM-待同步节点清单.md
  → 交用户确认（不 commit / push）
```

---

## 三、门禁命令（全绿才算完成）

| 检查项 | 命令 |
|---|---|
| Python 语法 | `.\.venv\Scripts\python.exe -X utf8 -m compileall -q agent` |
| 资源文件 | `.\.venv\Scripts\python.exe -X utf8 check_resource.py assets\resource` |
| 节点引用 | `.\.venv\Scripts\python.exe -X utf8 agent\jobset\check_graph.py` |
| Agent 自检 | `.\.venv\Scripts\python.exe -X utf8 agent\jobset\selfcheck.py` |
| 单元测试 | `.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests -q` |
| 编辑器 JS（有改动时） | `cd game_assist_tools\endless_setup && node tests\repro_registry.js` |
| 空白/冲突标记 | `git diff --check` |

门禁旧断言与新结构失配时，**更新断言目标，不删自检**。

---

## 四、交付与可追溯性

- 逐条决策记录到 `UPSTREAM-待同步节点清单.md`。
- 真机日志实测结果回填清单；未真机项单列 `UPSTREAM-未真机测试清单.md`。
- 换算 / 推算坐标在未真机跑通前，一律不得标记为「已安全合并」。
- 交付时列出「改了哪些文件 + 建议的 commit message + 跑了哪些门禁」，由用户决定提交与推送。

---

## 五、对齐前快速自检

- [ ] 已读 `AGENTS.md` 与本文件，确认本批 commit 的拓扑顺序
- [ ] 涉及坐标时，已依次对照 `coords.json` 与 `assets/resource/pipeline` 已有 ROI
- [ ] 上游整文件重写已逐项保留 iOS 本地定制
- [ ] `assets/interface.json` 与 `install-mxu/interface.json` 已同步
- [ ] 全部门禁通过，`git diff --check` 无报错
- [ ] 清单已记录决策与「未真机验证」标注
- [ ] 未执行 `git commit` / `git push`
