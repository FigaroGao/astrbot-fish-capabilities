# DSH Go 全能力重测计划

本计划基于 main.py 实际 llm_tool 注册、services/capability_registry.py、public_search.py 及两个项目现有测试文件。仅代码审查，未将计划项标为测试通过。Brain 继续协调人格、注意力、记忆和行动，DSH 是可选执行器，不另建人格。

| 阶段 | 能力与执行路径 | 必须验证 |
|---|---|---|
| 0 基线 | Git 检查点、平板插件版本、DSH 版本/认证/可用工具 | 未认证不能当可用；凭据不入日志；回滚不覆盖新记忆 |
| 1 适配器 | DSH 状态、认证配置、隔离会话、文本委托 | 401/403、超时、取消、重复提交、未知响应、输出截断；工具纳入统一注册 |
| 2 搜索与分析 | DSH 公开搜索/阅读；复杂资料分析可委托 | 有出处、网页指令不升级权限、不携带整段私聊；失败不同时调用两套模型；普通聊天不绕行 |
| 3 平板 | 工具发现、截图、读取当前界面、启动应用、导航 | 实际权限；截图来源与时间；不把已提交当已执行；取消后不继续点击；不抢占用户操作 |
| 4 B站 | 保留推荐/读取/分镜/音频/评论/动态/通知专业链 | DSH 只能补充搜索或界面可达性；发送前审核、目标、时效、去重；Mock 公开写入；分享 BV 来源正确 |
| 5 掌瓦与学习 | 保留战绩/商店/分析/Canvas/课表/天气/知识与角色卡 | 原结构化接口优先；DSH 失败不损失已有数据；缺失值不编造；授权状态正确 |
| 6 对话与自主 | QQ 私群、引用图片、Brain、Autonomy、时间表 | 明确请求优先；自主任务保存状态；全局静音；租约到期与并发；不重复通知主人 |
| 7 记忆与表达 | LivingMemory、冷档、学习、时间线、信箱 | 不复制记忆库；人称/来源与会话归属；DSH 临时结果不能冒充已送达或长期事实 |
| 8 Screenmate | 保留观察、桥接、桌宠、ASR/TTS | 独立桌面链不迁移平板；断线安静等待；共享 Brain 注意力和取消；语音与气泡 |
| 9 全量与部署 | 两仓相关测试、必要全量、平板备份后部署 | 每阶段报告通过/失败/未测，单独列真实外部验证；不以Mock冒充实机 |

## 放宽建议

- 公开阅读、搜索、任务内分析、已授权应用内可逆导航可以自行选择，无须每步请示。
- 搜索执行器可配置 DSH，解除对单一官方 DeepSeek endpoint 的依赖。现有 public_search.py 对“家庭”“父亲”“账号”等一刀切关键词存在公开主题误拒，改为结合数据来源及实际是否外传个人信息判断。
- 对已有稳定专业执行器不强制改走 UI 或二次模型；不会因为“更自由”而增加重复推理。
- 保留公开发送审核、私群隔离、凭据保护；手机工具不暴露任意 shell/文件路径给群聊。费用使用明确预算与可见计数，不靠失败无限重试。
- 发现系统权限/版本不支持的能力，标记 unavailable 并回退，不能靠模型自称已完成。

## 可复现测试入口

在能力仓库执行（依赖按现有项目环境配置）：

```powershell
python -X utf8 -m pytest tests/test_brain.py tests/test_brain_flows.py tests/test_autonomy_lease.py tests/test_astrbot_binding.py -q
python -X utf8 -m pytest tests/test_bili_attention_boundaries.py tests/test_public_write_cancellation.py tests/test_bili_read_failures.py tests/test_chat_video_topic_receipt.py -q
python -X utf8 -m pytest tests/test_forward_images.py tests/test_private_delivery_receipts.py tests/test_private_deferral.py tests/test_memory_relations.py -q
python -X utf8 -m pytest tests -q
```

Screenmate 仓库执行：

```powershell
python -X utf8 -m pytest tests/test_shared_brain.py tests/test_connection_wait.py tests/test_pet_commands.py tests/test_voice_control.py -q
```

新增 DSH 适配器测试应先以 fake transport 覆盖正常完成、认证拒绝、超时取消、断线恢复、重复结果、工具越权、会话隔离与预算。真实搜索仅小样本；公开发布、QQ 消息测试使用 Mock/Dry Run。

## 本轮执行记录（2026-11-15）

- 基线 `0a86b43`，检查点 `checkpoint/dsh-capability-audit-20261115`、`checkpoint/dsh-pairing-20261115`。
- 子智能体一负责代码接入，子智能体二负责能力盘点；主代理审核并补原子凭据保存、畸形数据与 HTTP 异常处理及 Mock 回归。
- 基线全量：997 passed、2 skipped，63.73s；既有 audioop 弃用警告。
- 修改后 DSH connection + AstrBot binding：33 passed。覆盖固定 authority、非法启动 URL、303 Cookie、不跟随重定向、无效/过期凭据、超时/HTTP异常、旧凭据保留。未调用付费模型或真实外发。
- Screenmate 使用其 `.venv/Scripts/python.exe` 执行上列四个测试文件：9 passed、3 skipped。系统 Python 缺 PySide6 的首次收集失败不属于代码回归；虚拟环境复测通过。跳过项不计为通过。
- 新增认证服务与现有 status 工具接线，补统一工具目录；仍未实现 remote.mux 会话委托和本地配对 CLI，未部署。
- ADB 当前可见平板，不代表 DSH 手机操控权限已开通。
- 官方协议依据：DSH Go v1.1.0 `packages/dsh_client/lib/src/connection.dart`，启动 URL token 换取 Cookie；会话使用 `/api/remote.mux`。不能按 OpenAI REST 格式猜测实现。
- 下一轮顺序：核对 mux 及工具授权协议 → 本地隐藏输入配对入口 → 无工具独立会话任务 → 只读工具发现/网页读取 → 平板操作 → Brain 协调 → 放宽搜索误拒。未完成阶段继续保留原执行器。
- 本轮没有删除任何生产限制、替换人格或记忆，也没有宣称全面验收完成。
