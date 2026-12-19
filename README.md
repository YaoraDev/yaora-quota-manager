# yaora-quota-manager

**0.1.0-rc.2 · 中文 Skill 与独立命令行工具 · 待复核**

用一份脱敏 JSON 查看多个来源的 5 小时额度、周额度和刷新倒计时。脚本只读标准输入，输出写到终端。它不联网、不保存历史、不读取账号或会话，也不会触发用量。需要 Python 3.11 或更高版本，仅用标准库。

## 首次运行

取得经审核的目录并在目录中打开终端。可以直接运行脚本。要作为 Skill 安装，将完整的 `yaora-quota-manager` 文件夹复制到宿主指定的技能目录，确保路径为 `<技能目录>/yaora-quota-manager/SKILL.md`。若同名目录已存在，先核对来源并备份，避免合并覆盖。让宿主重新加载技能后，用 `$yaora-quota-manager` 指定本地脱敏快照。希望数据仅留在本机时，请直接使用命令行，勿将快照或输出交给联网助手。

先用虚构数据回放。下列命令在同一检查时刻运行。

**PowerShell**

```powershell
python -I -S -B -X utf8 -c 'import subprocess, sys; sys.exit(subprocess.call([sys.executable, ''-I'', ''-S'', ''-B'', ''-X'', ''utf8'', *sys.argv[2:]], stdin=open(sys.argv[1], ''rb'')))' ./examples/demo.json ./scripts/quota.py --now 2030-01-01T04:00:00Z
$LASTEXITCODE
```

**Linux 或 macOS**

```sh
python3 -I -S -B -X utf8 scripts/quota.py --now 2030-01-01T04:00:00Z < examples/demo.json
echo $?
```

应看到 3 条需关注，退出码为 `10`。第一条采集时剩余 12.5%，快照给出的预计刷新时间为北京时间 12:30，距检查时刻 30 分钟。第二条刚到预计刷新时刻，第三条虽显示 100% 但预计刷新时间未知。实际恢复与当前余额需重新核对。未来日期只用于回放。

## 准备自己的快照

在项目和安装目录之外新建 UTF-8 文件，例如上一级的 `quota-local.json`。从自己有权查看的额度界面或已脱敏导出中抄录数字与时间，每个来源或额度池一条记录。以下对象的日期和数值都是虚构的，使用前请替换。

```json
{
  "schema": 1,
  "records": [
    {
      "source": "codex",
      "observed_at": "2030-01-01T12:00:00+08:00",
      "five_hour": {"remaining_percent": 46, "resets_at": "2030-01-01T15:00:00+08:00"}
    }
  ]
}
```

| 字段 | 填写规则 |
| --- | --- |
| `schema` 和 `records` | 必填。版本为整数 1，数组包含 1 至 32 个对象。输入最多 65,536 字节（64 KiB），包括 BOM、空白和末尾换行。 |
| `source` | 仅可填 `codex`、`antigravity` 或 `other`。省略按 `other` 处理。同类记录按输入顺序编号。 |
| `observed_at` | 查看数据的时刻。不可晚于检查时刻。 |
| `five_hour`、`weekly` | 5 小时窗口和周窗口，分别填写。无法确认窗口类型时留空，不要猜测。 |
| `remaining_percent` 或 `used_percent` | 每个窗口二选一。数字 0 至 100，最多两位小数，去掉百分号。已用会换算为剩余。 |
| `resets_at` | 快照给出的预计刷新时刻。只有相对时间且无法确定绝对时刻时省略。距采集时刻最多为对应窗口长度，缺采集时刻则从检查时刻算起。 |
| `window_minutes` | 可选的窗口校验值，5 小时填 300，周填 10080。 |

时间使用 Unix 整数秒或带时区的整秒时间，如 `2030-01-01T04:00:00Z`、`2030-01-01T12:00:00+08:00`。不接受毫秒、无时区时间和 `-00:00`。缺少的时间、百分比和窗口可省略或填 `null`。额外字段、重复字段或无效值会使整批输入失败。

- **Codex** 若已有脱敏数据用 `primary` 和 `secondary` 区分窗口，先确认时长，再把对应窗口的 `used_percent` 和 `resets_at` 填入表中。不要直接传完整导出或会话记录。
- **Antigravity** 将界面中五小时与每周的剩余比例分别填入 `remaining_percent`。若显示 100% 且没有刷新时间，保留 100%，省略刷新时间。
- **其他来源** 只录入确认具有同样含义的窗口。缺少周额度不影响 5 小时结果。无法从当前快照得出可用次数、付费余额或是否已恢复。

## 查看与定时预检

使用自己的文件时去掉 `--now`。默认检查当前时间，显示 UTC+08:00。用 `--warn-minutes` 调整提前提示分钟数，默认 30，可设为 0 到 300 的整数。用 `--json` 获取结构化输出。

```powershell
python -I -S -B -X utf8 -c 'import subprocess, sys; sys.exit(subprocess.call([sys.executable, ''-I'', ''-S'', ''-B'', ''-X'', ''utf8'', *sys.argv[2:]], stdin=open(sys.argv[1], ''rb'')))' ../quota-local.json ./scripts/quota.py --warn-minutes 15 --json
```

PowerShell 示例以二进制打开快照，并将文件直接交给子进程的标准输入，保留原始字节。PowerShell 的文本管道可能重新编码或追加换行，使恰好 64 KiB 的文件超过上限。长选项须完整拼写，例如 `--version`。

`five_hour_counts` 按预计刷新时间分组。`due` 表示已到或已过，`soon` 表示距离预计刷新大于零且不超过设定分钟数，`later` 表示还早，`unknown` 表示缺失。倒计时以秒表示，已到期为 0，未知为 `null`。采集满一小时标为 `stale`，无采集时间标为 `unknown`。一小时是本工具的提醒阈值。所有百分比仅代表采集时状态。

| 退出码 | 含义 |
| --- | --- |
| 0 | 检查成功，无需关注。 |
| 2 | 输入或参数无效。检查时间格式、范围及字段。无部分结果。 |
| 3 | 脚本检测到输出写入或刷新失败。输出可能只写了一部分，也可能已产生完整字节。两种情况均应丢弃。 |
| 10 | 检查成功且有提醒。任一窗口已到期、即将到期或剩余为零，或 5 小时窗口缺时间或比例，或采集时间缺失、已满一小时。每条记录最多计一次。 |

上表适用于实际运行检查的脚本。旧版将有提醒记为 `1`。Shell 打不开重定向文件、找不到命令或调用链失败时也可能返回通用错误码。自动化应直接启动脚本并捕获标准输出和标准错误，确认子进程为 `0` 或 `10`、标准错误为空、标准输出是以换行收尾的一份完整 UTF-8 JSON，并校验 `attention_count` 与各条 `attention` 和退出码一致。启动失败、超时、其他退出码和任一校验失败均按运行失败处理。

**可选的定时示例**　可在 Skill 目录运行以下 POSIX shell 命令。示例只在校验通过后输出需关注的条数。文件打不开或子进程结果无效时抛出运行错误。调度器可能保存输出，请关闭外发和不必要的日志。

```sh
python3 -I -S -B -X utf8 - <<'PY'
import json
import subprocess
import sys

with open('../quota-local.json', 'rb') as snapshot:
    result = subprocess.run(
        [sys.executable, '-I', '-S', '-B', '-X', 'utf8',
         'scripts/quota.py', '--warn-minutes', '15', '--json'],
        stdin=snapshot, capture_output=True, timeout=10,
    )
if result.returncode not in (0, 10) or result.stderr or not result.stdout.endswith(b'\n'):
    raise SystemExit('Quota check did not produce a successful report.')
report = json.loads(result.stdout.decode('utf-8'))
rows = report['records']
count = report['attention_count']
if (type(rows) is not list or not 1 <= len(rows) <= 32
        or any(type(row['attention']) is not bool for row in rows)
        or type(count) is not int or count != sum(row['attention'] for row in rows)
        or result.returncode != (10 if count else 0)):
    raise SystemExit('Quota report is inconsistent.')
print(count)
PY
```

重复检查同一份快照会重复提醒。工具不会刷新数据或去重。看到到期提示时，请在自己的界面重新核对并更新快照。

## 隐私与维护

仅提供最少的数值和时刻。不要填写姓名、邮箱、账号标识、凭据、原始日志或自定义标签。时间和用量组合也可能暴露活动规律，共享前请再次检查。维护、测试、来源与回退见 [HANDOFF.md](HANDOFF.md)。
