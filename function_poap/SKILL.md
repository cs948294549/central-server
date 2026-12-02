# 意图转换脚本开发流程

适用场景：新做一个「意图规划」，用一段 Python 转换脚本把一张平铺入参表推导成多台设备的模板参数，前端保存后由 `/intent/run` 执行。

核心约束先记住三条：

- 一个意图只有一段脚本，入口固定 `def params(inputs) -> dict`，返回 `{"设备IP|模板tid|厂商": 模板参数}`。
- 模板参数**只认 `config_a` 里真正引用到的名字**（`jinja_template.extract_params`），不认模板的「参数清单」。清单可能落后于配置文本，甚至字段名不一致，一律以 `config_a` 为准。
- 脚本在独立子进程沙箱里跑：只能用白名单模块（`ipaddress / re / math / itertools / collections / json / string / functools / decimal / fractions / textwrap`），不能用 `open / eval / exec / os / socket`；`IntentBusinessError` 由沙箱注入，脚本里直接 `raise`。

---

## 步骤 1：拿到原始模板

需要两样东西，缺一不可：

1. **模板 tid**（前端「添加模板绑定」里能看到的 `tpl_xxx`）。
2. **该厂商的 `config_a` 全文**（模板详情接口 `/arch_template/detail` → `configs[vendor].config_a`）。

一个意图涉及多个角色（如 rsw、csw）就逐个模板拿。把每个模板的 `config_a` 原文完整贴出来，后面的参数映射全靠它。

同时确认绑定：模板必须已有该厂商配置，并且在意图的「模板绑定」里加过 `(tid, vendor)`，否则运行时报「没有 xx / yy 的模板绑定」。

---

## 步骤 2：整理参数映射，再回前端加字段

### 2.1 从 `config_a` 提取真正需要的参数

`extract_params` 把引用分成三类，脚本输出必须覆盖这三类：

| 类别 | 模板写法 | 脚本里输出成 | 例 |
| --- | --- | --- | --- |
| variables | `{{ mgmt_ip }}` | 标量 | `"mgmt_ip": "10.0.0.1"` |
| objects | `{{ to_core1_ip.net_local }}`（没有 for 遍历） | 字典 | `"to_core1_ip": {"net_local": "...", "ip_remote": "..."}` |
| collections | `{% for p in peerlink_ports %}{{ p.local }}` | 字典列表 | `"peerlink_ports": [{"local": "Eth1/51", "remote": "Eth1/51"}]` |

> `{% if 参数 %}` 也算一次引用；只要出现过 `a.b`，`a` 就归到 objects，不再算标量。

### 2.2 逐项决定：填 / 推导 / 不要

对每个模板参数写一行结论，原则是**能推导的就不要再加字段**：

- 同一行（同一组设备）里能互相推出的：对端主机名、对端管理 IP、对端口 VLAN IP —— 直接取配对行里的另一半。
- 位置固定的：vpc 优先级、hsrp 优先级 —— 写死常量表，不占字段。
- 用网段能算出来的：网关 VIP、设备地址、/30 两端地址 —— 只收一个网段字符串，脚本里用 `ipaddress` 拆。
- 占位列表：模板只跑 `loop.index` 的（如 `server_slots`）—— 只收数量，脚本里 `list(range(1, n+1))`。
- 两个模板都**没引用**的字段（例如 `idc`）—— 不要加，加了只会变成 extra。

定下字段后，再倒着检查一遍：每个 `input_schema` 字段都要能说清「它被哪个模板参数消费、或者参与哪条推导」。

### 2.3 确定表格的行语义

明细表的每一行代表什么，必须在脚本里写清楚：

- 设备表：一行一台设备？还是一行一对（rsw1/rsw2 共用一个 `member_id`）？
- 互联表：一行一条物理连接，用两端的**管理 IP** 关联到设备行，而不是靠角色名猜。

跨表关联键优先用管理 IP；`member_id` 只用于排序（决定谁是 core1/core2）和报错定位，不承担关联职责。

### 2.4 前端加字段

在意图「入参」页按上面的结论逐条添加：

- 顶层标量用 `string / int / select`；顶层列表用 `string-list / port-list`（序列化成**数组**）。
- 明细表用 `table`，列类型只能在 `string / int / select / port-list` 里选，列里**不能再嵌套表**。
- **注意**：表格行里的 `port-list` 列序列化成的是**逗号分隔字符串**，不是数组。脚本里要自己切：

  ```python
  def _ports(text):
      return [x.strip() for x in str(text or "").replace("，", ",").split(",") if x.strip()]
  ```

- 数量类字段即使填成 `string` 也能用，脚本里做 `int()` 兜底即可（建议后续统一改成 `int`）。
- 编辑器里类型切换留下的 `columns` 残留字段不影响运行，不用管；但如果类型确实是 `string`，脚本按字符串读。

---

## 步骤 3：写脚本 → 本地调试 → 前端入库

### 3.1 按固定骨架写

新建意图时「插入模板」会给出骨架。结构固定为：

```python
TEMPLATES = {
    "rsw": {"tid": "tpl_xxx", "vendor": "cisco_nx"},
    "csw": {"tid": "tpl_yyy", "vendor": "cisco_nx"},
}

def build_device(row, inputs):   # 或直接在 params 里按角色分支
    ...

def params(inputs):
    ...
    return out   # {"ip|tid|vendor": {...}}
```

要点：

- 不同角色走不同模板、参数形状完全不同，**按角色分支**，不要拿一份参数字典塞给所有绑定。
- 先建查找表（csw by mgmt / rsw by mgmt / link by 两端），再逐台设备组装，避免重复遍历。
- 所有业务错误统一 `raise IntentBusinessError("...")`，信息里带上具体行号/设备 IP 名称，方便前端直接展示。
- 输出只放模板需要的东西；多余 key 不报错但会出现在 `extra` 里，干扰排查。

### 3.2 本地调试放 `function_poap/test.py`

Web 编辑器贴长脚本不方便，开发期统一写到：

```
/Users/weidian/netops/projects/central-server/function_poap/test.py
```

本地直接 `python test.py` 跑时要注意：

- `IntentBusinessError` 只在沙箱里注入，本地会 `NameError`。文件头临时加：

  ```python
  class IntentBusinessError(Exception):
      pass
  ```

- 自备一份样例 `inputs` JSON（真实 IP/网段/端口，覆盖多组设备、多个互联），调 `params(sample)` 打印结果，核对每个索引的 key 集合。
- 该文件只作草稿，不进库；脚本的**唯一权威版本在数据库**。

### 3.3 前端提交入库

1. 把调试好的脚本粘贴到意图「转换脚本」页。
2. 点「测试」调 `/intent/test`，传同一份 inputs，检查每条 `entries`：
   - `missing` 为空 → 参数齐了；
   - `extra` 里出现任何模板没引用的 key → 回脚本删掉；
   - `message` 非空 → 按提示修。
3. 再点「运行转换」走一遍完整流程（`/intent/run`），看设备清单、对齐列、渲染预览是否正常。
4. 确认无误后「保存」，脚本内容变化会自动升版本并写快照；绑定以最后一次提交为准，提交里没有的绑定会被删除。

---

## 常见报错对照

| 报错 | 原因 | 处理 |
| --- | --- | --- |
| `未找到 X / vendor 的模板配置` | 前端列表接口不带 `configs`，或绑定缺失/厂商不匹配 | 确认绑定 `(tid, vendor)`；渲染预览走详情接口 |
| `索引格式应为 ip|tid|vendor` | key 拼错、任一段为空 | 检查 `_emit` |
| `缺参数：a、b` | 脚本没输出模板引用的名字 | 对照 `config_a` 补上，注意 objects/collections 形状 |
| `互联表第 N 行：X 不在 rsw 对列里` | 互联表关联 IP 填成了环回/其他地址 | 关联字段统一用管理 IP |
| `至少需要两个可用地址（如 /30）` | 网段少了掩码，被当成 /32 | 补 `/30`；或 `_net()` 里对无掩码输入默认补 `/30` |
| `测试失败: name 'result' is not defined` | 后端 `test_script` 变量名历史 bug（已修） | 确认 `func_intent.py` 中赋值为 `result` |
| IDE 报「未解析的引用 IntentBusinessError」 | 该类是沙箱运行期注入，静态分析看不到 | 忽略，不影响运行 |

---

## 提交前检查清单

- [ ] 每个 `input_schema` 字段都能对上一个模板参数或一条推导规则，没有无用字段。
- [ ] 脚本输出覆盖 `config_a` 中全部 variables / objects / collections，`missing` 为空。
- [ ] 没有多余的 extra key。
- [ ] 表格行语义（一行一对/一台/一条连接）已明确，跨表关联用管理 IP。
- [ ] /30 分配方向、优先级、聚合口编号等固定约定与现网规范一致。
- [ ] 样例行覆盖：多组设备、至少一个 /30 互联、缺少字段时的报错分支。
- [ ] 已通过 `/intent/test` 与 `/intent/run` 两轮验证并保存入库。
