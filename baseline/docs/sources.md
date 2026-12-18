# 先例地图与检索记录

最后核对日期为 2026-12-18。通过论文原文、项目仓库、官方产品、文档和发布记录检索，采用中英关键词组合。重点为 multi-user feature testing、multi-session Playwright、cross-role workflow、simulation usability human alignment、intervention web agents、waiting list event series、poll ICS time inconsistency。以下是高相关样本，不是系统综述、专利或完整市场检索。仓库和厂商能力为文件陈述，并未逐个实测。本文独立编写软件，未打包任何第三方代码。直接引用或再分发之前需按实际版本核对许可。括号编号与报告对应。

|编号|来源、类型与链接|核验结果|影响与边界|
|---|---|---|---|
|01|[Playwright 隔离](https://playwright.dev/docs/browser-contexts) · [Agents](https://playwright.dev/docs/test-agents) · [Trace](https://playwright.dev/docs/trace-viewer) · [主仓](https://github.com/microsoft/playwright)|多上下文、轨迹、规划/生成/修复已有；主仓 Apache-2.0|直接采用会话底座；规则变更不交给自动修复。|
|02|[Jango](https://usejango.com/) · 厂商页面|不同账号与目标在独立浏览器参与同一个应用|用户操作与观察交互参考，不能主张首次模拟多人。厂商页面不证明成效。|
|03|[SkyTest Agent](https://github.com/oursky/skytest-agent) · 开源仓库|多会话协调、自然语言步骤和截图，仓库标 MIT|外部工作流对照，需锁定版本及相同预算。|
|04|[SWARM](https://github.com/ParthGupta1304/SWARM) · [项目自报记录](https://github.com/ParthGupta1304/SWARM/blob/main/progress.md)|共享演示站、并发屏障、程序断言、去掉步骤或角色进行验证；三次平均 33.3%，合并覆盖 60%|仅 Bazaar 自测。不得用并集冒充单轮能力。参考方法，不复制未知许可代码。|
|05|[qa-persona](https://github.com/andreykuzin/qa-persona/blob/main/README.md) · 方法仓库|角色连续性，先检查 API 和数据库，再进行界面走查|给出反例。后台正确而浏览器失败时应排除控件缺失、自动化出错，再交真人复核。|
|06|[Simian](https://software-lab.org/publications/pldi2017.pdf) · PLDI 2017|筛选潜在冲突操作、双端并发、观察收敛|复用交错搜索思路。不同身份的视图本来就不相同，检查业务关系。|
|07|[MAdroid](https://arxiv.org/abs/2506.17539) · 论文|移动端操作员、协调员、观察员；41 项互动任务完成 82.9%|这是任务完成率，不是缺陷召回率；迁移分工与消融。|
|08|[WebTestPilot](https://arxiv.org/abs/2602.11724) · 论文|将期望与界面符号关联，检查多步行为|候选规则经产品负责人复核再执行，记录错译。|
|09|[WebTestBench](https://arxiv.org/abs/2603.25226) · 论文|清单生成和缺陷发现分阶段评估|分开测“想到了什么”和“实际验证了什么”。不能代替真实多人版本对。|
|10|[BreakingWeb](https://arxiv.org/abs/2609.35814) · 预印本|7 个自托管站、519 对干预任务，保留目标与成功标准|可借鉴单变量界面改动；成对设计本身已有先例。|
|11|[UXAgent](https://arxiv.org/abs/2504.09407) · [代码](https://github.com/neuhai/UXAgent)|合成画像、浏览器连接、行为回看；仓库 README 声明 MIT|可用作独立接收者基线。需要真人确认研究假设。|
|12|[UXCascade](https://arxiv.org/abs/2601.15777) · [原文](https://arxiv.org/html/2601.15777v2)|聚类、定位与修改后复测；8 名 UX 专业人士，局限章节说明修改复模拟限单角色单步|把修改后的验证扩展至双方全程与后续副作用；需实验证实增益。|
|13|[What Would GPT Click](https://arxiv.org/abs/2605.18302) · 预印本|12 项首击测试、3431 人，53% 的任务分布显著不同；画像未稳定改善|足以反对将模拟人头当真人样本。不可直接外推本项目误差。|
|14|[Uxia](https://www.uxia.app/ai-user-test) · 产品|合成用户走查、体验反馈和真人研究工作流|对比报告易读性和研究效率，不拿宣传作商业回报依据。|
|15|[pretix 候补语义](https://pretix.eu/about/en/blog/20170303-release-110/) · [2024.9 修复](https://pretix.eu/about/en/blog/20240927-release-2024-9/) · [代码](https://github.com/pretix/pretix)|取消或扩容后为候补预留，通过限时兑换券领取；修复过系列活动的候补开关；主仓包含多种许可|本项目简化掉异步邮件、库存与券到期，不能称已复现 pretix。自托管时核对许可证和附加条件。|
|16|[Rallly #1789](https://github.com/lukevella/rallly/issues/1789) · [README](https://github.com/lukevella/rallly/blob/main/README.md)|报告纽约 7 月本地 18 时与导出 18Z 不同；项目可自行部署|只做时间算术复核。静态摘录不代表已部署、重现、归因或定位修复提交。|
|17|[QABattle 实务教程](https://www.qabattle.com/blog/playwright-multi-user-browser-contexts)|按业务标识与服务时限分开确认、送达、持久化|时间窗与多身份本身已是工程实践，只作为实现参考。|
|18|[Synthetic Heuristic Evaluation](https://arxiv.org/abs/2507.02306) · 论文|两款应用的启发式评估发现较多问题，也有组件与跨界面理解困难|记录误报审核工时，并将真人任务成败区别于专家启发式评价。|

## 两个外部场景的接入检查

**pretix。** 固定自托管版本与依赖指纹，在本地种一个免费票、两位候补、两个不同场次，隔离邮件。检查释放名额后队首先拿限时券，另一位不能同时获同一名额；先不兑换，验证未直接出票；分别做及时领取、过期后释放、候补关闭时不入列。根据相应版本文档和产品约定确定每个可见状态及时限。用本人拥有的测试数据，不访问真实票务后台。2024.9 指的是开关修复，不能拿该修复当兑换缺陷的对照证据。

**Rallly。** 自托管并隔离日历通知。固定纽约夏季和冬季日期，主办方与投票方各一会话；分别启用与关闭时区转换，保存投票、定档、列表、导出日历的原始时间与时区。先核实期望是当地钟面时间还是同一绝对时刻。没有时区的浮动时间返回待定；使用日期时区库复核夏令时，不能把本次固定 UTC−4 常量用于其他日期。发布前后版本均重置。未知版本、无权重放或无法取得修复证据的个案只进入开发集。
