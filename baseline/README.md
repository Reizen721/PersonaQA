# PersonaQA｜跨角色交接验收预研包

2026-12-18 · 本地研究原型 · Python 3.10+ · 仅使用虚构测试数据

**目标**是发现发起人的成功回执与接收人下一步之间的差异。功能状态由确定性规则检查，合成用户只提出待真人验证的体验问题。未训练模型，未部署公共服务，未接入真实客户。实验没有任意网址入口。

## 一分钟复现

解压后在本目录执行。Windows 可将 python 换成 py -3。默认只向本地回环地址发送请求。所有默认结果写入 local_run，包内 results 保留原始记录。

```bash
python -B regression.py
python -B runner.py --case claim_evaporates
python -B -m unittest discover -v
python -B -m unittest discover -s validation -v
python -B validation/score.py
```

第一个命令重放 28 个已知变体各三次。打印 FAIL 表示按合约识别到故障。命令退出码 0 表示对预先声明的故障、正常和缺证样例都给出了预期结果。最后的工具在没有真实数据时返回 NO_DATA。请先打开 results/PersonaQA_Evidence.html 看样例，再读 docs/START_HERE.md、docs/PILOT.md、docs/sources.md、validation/README.md。

## 复核每次迭代

```bash
python -B lab.py
python -B first_check.py
python -B runner.py
python -B locked_test.py
python -B regression.py
python -B calendar_check.py
```

1. lab.py 建立独立 Cookie 会话，驱动自建标准库 HTTP 站点，解析服务端 HTML 的字段与按钮。16 个开发样例，含 9 个故障、6 个正常、1 个观测不全。每次重建服务器。三种判定在同轨迹上读取不同字段，不是三种智能体。四条独立文字首选按 cases/first_choice.json 重放，不会再向模型请求答案。
2. first_check.py 校验冻结的 v1 核心文件，与独立编写者只读站点而写的 6 个额外变体对比，首次检出 1/4 故障。独立编写者为同次研究的另一模型上下文，非外部研究者。漏报保留。散列可核对文件一致性，不能作为第三方时间戳。保存 LF 换行。
3. runner.py v2 每拍检查组织方、领取后重新读取 A 与 B，在已见的 22 项上回归。locked_test.py 核验 v2 指纹并重放另一位只读过两个站点文件的模型编写者给出的新 6 项。扩展需求包含按钮可用状态，首次亦检出 1/4。两次含义不同，不应相加或作为真实缺陷估计。
4. regression.py v3 加上所有者、数量与按钮可用检查，重新跑全部 28 个已见项。仅简化解析示例站的 button disabled。HTML 不能证明实际像素可见、可点击、键盘或读屏可用、后台真实落库、消息已送达。参考路径已知、任务串行、模拟拍数不等于真实秒数。v3 是同题回归，仍需新版本对。结果与用例名只提供给外层测试器，不进入 judge；同进程不构成正式盲测隔离。
5. calendar_check.py 只用公开工单的时间作静态复算。results/calendar.json 将复述和构造对照分开。
6. evidence.py 从 results 的存档生成离线证据索引。events.jsonl 为 v1 开发记录，challenge_v1 为首批新增；v2_http 与 holdout_v2 分别为二版回归与扩展；v3 为最终已知样例。每条为一次运行，events 是观察序列。完整测试日志位于 results/unittest.txt。

## 浏览器与真人试测

```bash
python -B fixture.py --case vague --after-release
```

用本机打开终端地址，选择小川。手动演示默认展示已到期状态；若不加 --after-release，可先以阿禾操作。角色在同一 Cookie 范围中切换；并行手动使用时应开独立浏览器配置。演示结束按 Ctrl+C。正式真人试测改用 `python -B user_pilot.py 1` 和 `python -B pilot_summary.py`，先阅读 docs/PILOT.md。默认地址仅本机访问。

可选 Playwright 骨架只覆盖 v2 参考路径，尚未完成浏览器实跑。以下命令供具备浏览器依赖的隔离开发机使用，第三方下载按实际平台网络配置。预研环境 Python Playwright 包为 1.62.0，安装应锁本地已验证的版本与配套 Chromium。

```bash
python -m pip install playwright
python -m playwright install chromium
python -B runner.py --engine browser --case base --repeat 1
```

## 正式评估边界

没有正式客户数据、真人参与数据、真实应用版本对或自主多智能体胜率。需求转条款与文字首选各为单轮离线观察，未做端到端模型探索。用户自带模型、网页自动探索、实时协商调度、生产级证据隔离、跨应用泛化与自动 PR 均属后续迭代。禁止将本包样例混进正式评测。CSV 模板留空是有意为之。观测用户同意后按协议在本地留存，勿提交 private_study、实际凭据、原始对话或会话快照。

## 观测点消融

`python -B evidence_budget.py` 用最终版留存轨迹的首次运行，枚举 7 个附加观测点的 128 种组合。基本点总保留取消回执、截止时接收状态、领取回执和最终名单（以及准备与启动）。额外点为前两拍各角色观察、截止预留及 A、B 回读。按“至少一个局部规则失败”的并集做离线覆盖，局部检查和 v1 终态对照不同。整个轨迹缺证的案例各策略同样不评分。组合排序存在并列，默认选最先枚举到的组合，同时列出全部并列值。使用的规则已见到两个挑战集，结果仅用于说明选点风险；离线删除一个观察点不代表在线可以免做该步骤，也不能推断节时。证据在 results/budget.json。

## 去标签的模型判读

阅读 reading/README.md。一次离线小试里单评审、两名分工评审均正确判断全部 28 条已采集的合成轨迹，未见分工优于单评审的证据。可运行 `python -B reading/compare.py` 检查记录的判断。该试验不计入真实多智能体评测。
