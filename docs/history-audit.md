# 历史提交筛选与函数级分析

以下为旧版白名单的历史记录。请用[当时的提交](https://github.com/LoverInTime/CodeDiff/tree/18fa485d35aabf6a551299d18215dd3e6e8acf98)复现零命中结果。新版的五对函数体修改见[项目报告](impact.md)。

## 取样规则

读取公开仓库的 Git 对象，固定筛选终点，逐个检查路径范围内可见的非合并提交。同一文件和同名顶层函数在父子两个 blob 中都存在才计入候选；排除新增、删除、重命名、方法、重复定义、带装饰器的函数和当前 CPython 无法按 UTF-8 解析的文件。计数单位是一次历史修改中的函数版本对，同一函数可以多次出现。

按 AST 结构变化先筛选。对 TheAlgorithms/Python 另做一次包含纯文本编辑的筛选，保留首轮的零命中结果。原样截取函数定义，没有剥离注解、文档字符串或替换运算符。调用实际白名单及签名校验后，再对入围样本运行分析。版本对和修改原文见 [样本快照](../experiments/history_cases.json)，测量见 [逐轮记录](../experiments/history_results.csv)。这里测量独立函数在整数输入上的关系；未执行上游文件，也未对库的其他输入类型或调用环境作等价结论。

| 仓库与固定终点 | Git 路径规则 | 修改文件事件 | 被筛选的函数对 | 通过语法及签名 |
|---|---|---:|---:|---:|
| [keon/algorithms](https://github.com/keon/algorithms/tree/bd1d152f9ec7331c69be662831610b003b10fc7a) | algorithms/**/*.py，结构变化 | 1064 | 838 | 0 |
| [TheAlgorithms/Python](https://github.com/TheAlgorithms/Python/tree/30507bbe41397065728167fb09aa820f9fce8dc7) | *.py，结构变化 | 6411 | 4550 | 0 |
| 同一 TheAlgorithms 历史 | *.py，含文本变化 | 6411 | 5615 | 7 |
| [HypothesisWorks/hypothesis](https://github.com/HypothesisWorks/hypothesis/tree/b71cb96a400685529d0e0fd98e4d18cf818701e9) | hypothesis-python/src/hypothesis/internal/*.py，结构变化 | 2814 | 848 | 0 |
| [sympy/sympy](https://github.com/sympy/sympy/tree/f1e93aadeed73e1cbfe34a82687b857707e3f140) | sympy/polys/*.py 和 sympy/logic/*.py，含测试，结构变化 | 10867 | 8504 | 0 |

四个互不重叠的结构变化筛选共检查 14,740 对，没有一对同时通过当前的双侧语法及签名门槛。该结果受顶层函数、路径和编码筛选规则影响，不能据此估计整个 Python 生态的支持率。SymPy 的实际拒绝例包括 assert、默认参数和函数体说明字符串。详见 [逐仓库原始统计及拒绝样例](../experiments/history_screening.json)。

星号按 Git pathspec 匹配，覆盖匹配前缀下的子目录。路径选择偏向可能包含小型纯函数的代码。TheAlgorithms 两行是重叠样本，不应相加。带类型注解的 `is_palindrome` 未通过签名校验；Hypothesis 的 `_natural_simpler_chars` 含不受支持的表达式语句。仅返回缺失、算术以外的操作、调用和对象访问等也会使真实函数超出子集。[回文函数所在修改](https://github.com/TheAlgorithms/Python/commit/6e03a48579ca212a08b36be00378f887dc41a003) · [Hypothesis 修改](https://github.com/HypothesisWorks/hypothesis/commit/08f6bbb1b79fd9c4104c8eb83814c46d72f4947e)

## 实际测量

公共前缀覆盖率分别取匹配的顶层语句数除以两侧顶层语句数。表内每侧路径均已完整探索；三轮计数一致。每个样本的四种策略各预热一次，记录三轮，轮换顺序。原始 CSV 保留时间；这些微小函数的计时不足以概括仓库性能。

| TheAlgorithms 版本对 | 内容 | 前缀覆盖 旧/新 | 每侧路径 | 基础版 访问对/SMT | 共享版 访问对/SMT | 结论 |
|---|---|---|---:|---:|---:|---|
| AVL 树辅助函数 my_max | 两参数间增加空格 | 2/2、2/2 | 2 | 4/4 | 0/0 | UNSAT |
| Simpson 源文件中的 f | 算术与注释空格 | 2/2、2/2 | 1 | 1/1 | 0/0 | UNSAT |
| 梯形积分源文件中的 f | 缩进、空格和注释 | 2/2、2/2 | 1 | 1/1 | 0/0 | UNSAT |
| Simpson 源文件中较早的 f | Tab 改为空格 | 2/2、2/2 | 1 | 1/1 | 0/0 | UNSAT |

前三行来自一次 Black 格式整理，父提交为 `07f04a2e5523f91954d7c468e94b395457ea3b7d`；第四行的父提交为 `2ad5be99192ade89c26752fb9d6fb7c32bc0337f`。另有三对仅含 pass 的占位函数，语法筛选通过，执行阶段四种策略均报 UNSUPPORTED（缺少显式返回），已保留在记录中。这组成功样本全部属于格式编辑，共享版可以复用完整返回。它们说明工具能识别此类历史修改，仅凭这些样本无法估计真实缺陷检出率。[Black 提交](https://github.com/TheAlgorithms/Python/commit/9eac17a4083ad08c4bb0520cb0b8e5ce385f9ce0) · [早期格式修改](https://github.com/TheAlgorithms/Python/commit/897f1d0fb4c4f78dd8a7e82820e843f7f9f38738) · [占位函数提交](https://github.com/TheAlgorithms/Python/commit/234b0a77c4d6186c9f0326233af84a8f75b35b6e)

## 复现

已安装 CodeDiff 的环境中，从项目根目录执行。重新分析冻结样本无需网络。若需重新筛选或核实摘录，先取得该仓库的 bare clone。校验命令同时核对直接父提交、函数原文和装饰器。

```powershell
python -m experiments.history_cases
git clone --bare https://github.com/TheAlgorithms/Python.git "$env:TEMP/codediff-upstream.git"
python -m experiments.history_cases --verify TheAlgorithms/Python "$env:TEMP/codediff-upstream.git"
python -m experiments.screen_history "$env:TEMP/codediff-upstream.git" 30507bbe41397065728167fb09aa820f9fce8dc7 '*.py' --include-text
```
