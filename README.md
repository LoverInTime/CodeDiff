# CodeDiff：改了一行代码，哪些输入会受影响？

假设一门课规定，**总分达到 10 分就通过**。某次修改把最后一行的 `>=` 改成了 `>`。测 8 分和 12 分都发现不了问题。谁会被误判？

```diff
 def qualifies(score, bonus):
     if score < 0:
         return False
     total = score
     if bonus > 0:
         total = total + 1
-    return total >= 10
+    return total > 10
```

告诉 CodeDiff 这位同学有一次加分机会，工具会找出 **原始分数 9，加 1 分后正好 10 分**。两版算出的总分一样，分歧发生在最后一次比较。至于哪个版本符合要求，要看课程规定。

[项目报告](docs/final-audit.md) · [共享执行的正确性](docs/change-aware.md) · [真实代码筛选](docs/history-audit.md) · [扩展性实验图](docs/scaling.png)

## 跑一次看看

需要 Python 3.10 或更高版本。下载仓库后，在项目根目录执行。以下命令适用于 Windows PowerShell。

```powershell
python -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[test]"
.\.venv\Scripts\codediff compare examples/shared_score/old.py examples/shared_score/new.py --function qualifies --assume "bonus == 1" --trace
```

在 macOS 或 Linux 上，将 `.\.venv\Scripts\` 换成 `.venv/bin/`。激活虚拟环境后可以直接使用 `codediff` 或 `python -m codediff`。下面摘录了这次实际运行的结果。

```text
SAT  找到一组输入，两个版本的返回值不同。
反例输入 {"score": 9, "bonus": 1}
旧版返回 True  新版返回 False  具体执行验证通过

旧版实际走过的代码
  第  2 行  if score < 0  ->  不成立
  第  4 行  total = score  ->  9
  第  5 行  if bonus > 0  ->  成立
  第  6 行  total = total + 1  ->  10
  第  7 行  return total >= 10  ->  True

新版实际走过的代码
  第  2 行  if score < 0  ->  不成立
  第  4 行  total = score  ->  9
  第  5 行  if bonus > 0  ->  成立
  第  6 行  total = total + 1  ->  10
  第  7 行  return total > 10  ->  False
```

`--trace` 显示反例实际经过的判断、赋值和返回行，源码由 AST 还原，空格可能稍有不同。去掉它仍会验证反例。给上面的命令再加 `--assume "score != 9"`，就排除了唯一会触发差异的原始分数。此时结果为 UNSAT。

## 怎么读结果

| 结果 | 表示什么 | 退出码 |
|---|---|---:|
| SAT | 找到具体输入，两版返回值确实不同 | 1 |
| UNSAT | 在给定条件和支持的语义下，没有输入能使两版返回值不同 | 0 |
| UNKNOWN | 至少一次必要求解得不出结论，也没找到能验证的反例 | 2 |
| UNSUPPORTED | 代码或输入条件超出语言子集 | 2 |
| INCOMPLETE | 用尽分析预算或反例验证失败 | 2 |

多条 `--assume` 必须同时满足。条件相互矛盾时也会得到 UNSAT，因为没有输入可供比较。启用区间分析且能直接证明条件矛盾时，命令行会提示检查条件。SAT 只证明行为有变化，判断变化是否合理还需要看需求。

## 它怎么找到 9 分？

1. **保留未知数。** [解析器](codediff/parser.py) 检查两份函数。两边的 `score` 代表同一个未知整数。工具读取语法树，不导入用户文件。
2. **沿分支推导。** [符号执行器](codediff/symbolic_executor.py) 记录每条路径成立的条件和变量的当前表达式。在加分路径上，`total` 变成 `score + 1`。另一个分支上的 `total` 仍是 `score`。
3. **让两版给出不同答案。** [差异检测器](codediff/differential.py) 在每对路径上同时要求输入合法、两条路径都走得通、两个返回值不同。在本例的加分路径上，这意味着 `score + 1 >= 10` 且 `score + 1 <= 10`。Z3 解得 `score = 9`。
4. **拿答案跑一遍。** [具体解释器](codediff/concrete_executor.py) 将这个输入代入两版 AST，检查输入条件和实际返回值。只有验证成功，用户才会看到反例。

## 两种浪费，怎么分别减少？

| 开关 | 省下的工作 | 运行示例 |
|---|---|---|
| `--interval` | 已知 x 大于 100，就跳过要求 x 小于 0 的分支 | [相关判断](examples/interval_gate)中每侧路径从 13 条降到 3 条 |
| `--prune` | 发现两条路径要求同一判断同时成立和不成立，就跳过这次求解 | 仍然要访问这个组合 |
| `--shared-prefix` | 相同开头只执行一次。只有来自同一条公共路径的后继才需要配对 | [四个独立判断](examples/prefix_four)中每侧仍有 16 条路径，组合从 256 对降到 16 对 |
| `--resync` | 启用共享前缀，并检查差异是否在被读取前已经被覆盖 | 仅处理满足[充分条件](docs/change-aware.md)的直线代码 |

默认独立探索，开关可以组合。以下命令在已激活的环境中运行，删除最后的优化开关即可对照基础版。

```sh
codediff compare examples/interval_gate/old.py examples/interval_gate/new.py --function f --interval
codediff compare examples/prefix_four/old.py examples/prefix_four/new.py --function f --shared-prefix
python -m pytest -q
```

## 可信度和适用范围

- **验证。** 120 项自动化测试。另用 CPython 穷举 256 对生成程序的有限输入域，七种策略共 1,792 次判定与对照结果一致。[逐例记录](experiments/oracle.csv)
- **限制。** 两版须有同名函数和顺序一致的普通整数参数。支持单变量赋值、嵌套条件、显式返回、`pass`、整数加减乘、比较、逻辑运算和双参数 `min/max`。不支持循环、容器、浮点数、其他调用、类型注解、默认参数、函数体文档字符串及外部副作用。具体比较遵循 Python 的 `!=`，所以 `True` 和 `1` 视为相等。
- **预算。** 默认每侧最多 256 条完整路径、共访问 65,536 对路径、每次求解最多 2,000 毫秒。可通过 `--max-paths`、`--max-pairs`、`--timeout-ms` 调整。终端的求解耗时只累计 Z3 检查时间。实验报告另计总耗时。
- **真实代码。** 选定仓库中 14,740 对结构变化均未通过两侧语法与签名检查。放宽至文本修改后成功分析了 4 对格式编辑。现有证据只能说明它在上述子集里的表现。[筛选记录与拒绝原因](docs/history-audit.md)

详细计数、超时处理及复现步骤见[项目报告](docs/final-audit.md)。[文件校验清单](docs/freeze.sha256)记录当前提交的项目文件。重跑实验会产生新的耗时，若需保留原始数据请另选输出路径。

## 附录：区间分析与路径对剪枝的早期实验

在项目根目录运行以下命令可重新生成原始数据。

```powershell
.\.venv\Scripts\python -m experiments.benchmark --repeats 4 | Set-Content -Encoding ascii experiments/results.csv
```

原有六例覆盖算术、比较、分支、边界错误、嵌套及等价重构。新增三例分别检查多层互斥阈值（correlated）、含负号、乘法、min/max 和重赋值的等价重构（reassigned），以及同一骨架上仅在 `x == -5` 出现的真实差异（reassigned_boundary）。

本次环境为 Windows、Python 3.12.7、Z3 5.4.1。所有方法使用相同输入域 [-1000, 1000] 和相同的前置条件。随机测试每例重置种子 42，独立均匀采样，预算 1000 次，过滤掉的样本也计入预算。符号策略均使用默认分析上限，找到已验证的反例即停止。每例运行四轮，四种符号策略轮换起始顺序。每轮每种符号策略的结果均为 6 SAT、3 UNSAT，随机测试检出 3 组差异。共 180 行逐次记录。见 [benchmark.py](experiments/benchmark.py) 和 [results.csv](experiments/results.csv)。

| 策略 | 创建状态 | 完整路径 | 区间剪除分支 | 已访问路径对 | 跳过路径对 | SMT 调用 | SMT 耗时 ms | 总耗时 ms |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 基础 | 228 | 70 | 0 | 250 | 0 | 250 | 61.606 | 251.416 |
| 路径对剪枝 | 228 | 70 | 0 | 250 | 218 | 32 | 29.166 | 76.974 |
| 区间引导 | 128 | 34 | 22 | 26 | 0 | 26 | 27.005 | 63.808 |
| 两者同时启用 | 128 | 34 | 22 | 26 | 12 | 14 | 24.217 | 56.360 |

计数按一轮九例求和，四轮计数一致。状态数统计两侧实际创建的初始状态、赋值后状态、进入分支的状态和返回状态。`pass` 与透传已返回状态不额外计数。完整路径为两侧出口路径数之和；访问的路径对含随后被路径对剪枝跳过的组合。区间剪除数统计实际尝试进入但证为空的分支，不估算该分支的后代。两种耗时分别取每轮九例累计值的四轮中位数。SMT 耗时仅含 `check()`，总耗时含解析、状态探索、构造约束、求解及命中后的回放。

| 案例 | 基础版单侧路径 | 区间版单侧路径 | 基础版两侧状态 | 区间版两侧状态 |
|---|---:|---:|---:|---:|
| 多层互斥阈值 | 13 | 3 | 92 | 24 |
| 重赋值等价重构 | 6 | 2 | 44 | 28 |
| 重赋值边界差异 | 6 | 2 | 44 | 28 |

原有六例的路径数均未改变。新增三例中，重赋值两例共用程序骨架。此表与 results.csv 保留了第二阶段的实测数据。第三阶段另行记录共享执行实验，见 [中位数汇总](experiments/change_summary.csv)。
