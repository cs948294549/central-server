"""
意图规划中间方法
api 层只调这里的函数，不直接碰 tables.IntentDB

职责分三块：
    - 意图定义的增删改查（委托给 IntentDB）
    - 保存前的校验：入参 key 唯一、绑定 (tid, vendor) 唯一且厂商在模板内、转换脚本能编译
    - 运行：执行一次意图级转换脚本，按返回的 "ip|tid|vendor" 索引逐条对齐并渲染

一个意图只有一段转换脚本：入参是平铺的参数表，输出是按 (设备IP, 模板, 厂商) 索引的
模板参数字典，一个索引产出一份配置。绑定只声明可用的模板/厂商与下发顺序、模式。
"""
import logging

from tables.IntentDB import IntentDB
from tables.ArchTemplateDB import ArchTemplateDB
from function_poap.intent_runner import run_script, validate_script, IntentScriptError
from function_poap.jinja_template import extract_params

logger = logging.getLogger(__name__)


def _fail(message):
    return {"success": False, "message": message}


def get_intent_list(data):
    """
    获取意图列表
    :param data: {keyword, arch_type, is_active, tid, page, page_size}
    """
    try:
        result = IntentDB().getIntentList(data)
        if result == "failed":
            return _fail("查询失败")
        return {"success": True, "data": result, "message": "查询成功"}
    except Exception as err:
        logger.error("获取意图列表失败: {}".format(err))
        return _fail("查询失败: {}".format(err))


def get_intent_detail(data):
    """
    获取意图详情（含绑定清单与转换脚本）
    :param data: {iid}
    """
    try:
        if not data.get("iid"):
            return _fail("缺少参数 iid")

        result = IntentDB().getIntentDetail(data)
        if result == "failed":
            return _fail("意图不存在")
        return {"success": True, "data": result, "message": "查询成功"}
    except Exception as err:
        logger.error("获取意图详情失败: {}".format(err))
        return _fail("查询失败: {}".format(err))


def _template_vendors():
    """
    取所有模板的 tid -> {name, vendors}，供绑定校验用。
    一次查全量，避免每条绑定查一次库。
    """
    result = ArchTemplateDB().getTemplateList({"page": 1, "page_size": 9999})
    if result == "failed":
        raise RuntimeError("读取模板列表失败")

    table = {}
    for item in (result.get("list") or []):
        table[item["tid"]] = {
            "name": item.get("name") or item["tid"],
            "vendors": item.get("vendors") or [],
        }
    return table


def _validate_intent(data, templates):
    """
    保存前校验，返回错误列表（空列表表示通过）
    """
    errors = []
    if not data.get("name"):
        errors.append("意图名称不能为空")

    seen_key = set()
    for idx, p in enumerate(data.get("input_schema") or []):
        key = (p.get("key") or "").strip()
        if not key:
            errors.append("第 {} 个入参缺少参数名".format(idx + 1))
            continue
        if key in seen_key:
            errors.append("入参 key 重复：{}".format(key))
        seen_key.add(key)

    bindings = data.get("bindings") or []
    if not bindings:
        errors.append("至少绑定一个模板")

    seen_combo = set()
    for idx, b in enumerate(bindings):
        tid = (b.get("tid") or "").strip()
        vendor = (b.get("vendor") or "").strip()
        tpl = templates.get(tid)
        label = "{} / {}".format(tpl["name"] if tpl else (tid or "(未选模板)"),
                                 vendor or "(未选厂商)")

        if not tid:
            errors.append("第 {} 条绑定未选择模板".format(idx + 1))
        elif not tpl:
            errors.append("第 {} 条绑定的模板不存在：{}".format(idx + 1, tid))
        elif not vendor:
            errors.append("绑定 {} 未选择厂商".format(label))
        elif vendor not in tpl["vendors"]:
            errors.append("绑定 {}：模板没有 {} 的配置".format(label, vendor))

        combo = (tid, vendor)
        if combo in seen_combo:
            errors.append("绑定重复：{}".format(label))
        seen_combo.add(combo)

    check = validate_script(data.get("code"))
    if not check["ok"]:
        for e in check["errors"]:
            prefix = "第 {} 行：".format(e["lineno"]) if e.get("lineno") else ""
            errors.append("转换脚本有问题：{}{}".format(prefix, e["message"]))

    return errors


def save_intent(data):
    """
    新建或更新意图（按 iid upsert），校验不过直接返回错误清单
    :param data: {iid, name, ..., input_schema, bindings, updated_by, change_summary}
    """
    try:
        if not data.get("iid"):
            return _fail("缺少参数 iid")

        templates = _template_vendors()
        errors = _validate_intent(data, templates)
        if errors:
            return {"success": False, "message": "；".join(errors[:8]),
                    "data": {"errors": errors}}

        result = IntentDB().saveIntent(data)
        if result == "failed":
            return _fail("保存失败")
        return {"success": True, "data": result, "message": "保存成功"}
    except Exception as err:
        logger.error("保存意图失败: {}".format(err))
        return _fail("保存失败: {}".format(err))


def delete_intent(data):
    """删除意图（软删除）"""
    try:
        if not data.get("iid"):
            return _fail("缺少参数 iid")

        if IntentDB().deleteIntent(data) == "failed":
            return _fail("删除失败")
        return {"success": True, "message": "删除成功"}
    except Exception as err:
        logger.error("删除意图失败: {}".format(err))
        return _fail("删除失败: {}".format(err))


def duplicate_intent(data):
    """复制意图"""
    try:
        if not data.get("iid") or not data.get("new_iid"):
            return _fail("缺少必要参数：iid, new_iid")

        result = IntentDB().duplicateIntent(data)
        if result == "failed":
            return _fail("复制失败")
        return {"success": True, "data": result, "message": "复制成功"}
    except Exception as err:
        logger.error("复制意图失败: {}".format(err))
        return _fail("复制失败: {}".format(err))


def get_snapshot_list(data):
    """意图转换脚本的版本列表"""
    try:
        if not data.get("iid"):
            return _fail("缺少参数 iid")

        result = IntentDB().getSnapshotList(data)
        if result == "failed":
            return _fail("查询失败")
        return {"success": True, "data": result, "message": "查询成功"}
    except Exception as err:
        logger.error("获取脚本版本列表失败: {}".format(err))
        return _fail("查询失败: {}".format(err))


def get_snapshot_detail(data):
    """指定版本的脚本快照"""
    try:
        if not data.get("iid") or data.get("version") is None:
            return _fail("缺少参数 iid 或 version")

        result = IntentDB().getSnapshot(data)
        if result == "failed":
            return _fail("快照不存在")
        return {"success": True, "data": result, "message": "查询成功"}
    except Exception as err:
        logger.error("获取脚本快照失败: {}".format(err))
        return _fail("查询失败: {}".format(err))


# ==================== 运行 ====================

def _load_template_configs(tids):
    """
    取这些模板的全部厂商配置：{tid: {name, configs: {vendor: {config_a, params}}}}
    对齐检查和渲染都要用模板的参数清单与配置文本
    """
    table = {}
    for tid in tids:
        detail = ArchTemplateDB().getTemplateDetail({"tid": tid})
        if detail == "failed":
            table[tid] = None
            continue
        table[tid] = {
            "name": detail.get("name") or tid,
            "is_active": detail.get("is_active", 1),
            "configs": detail.get("configs") or {},
        }
    return table


def _is_blank(v):
    if v is None:
        return True
    if isinstance(v, str):
        return v.strip() == ""
    if isinstance(v, (list, tuple, dict)):
        return len(v) == 0
    return False


def _check_align(device, cfg):
    """
    参数对齐：拿模板配置文本里真正引用到的参数，比对脚本产出的 params。
    用 extract_params 而不是参数清单，因为清单可能落后于配置文本。
    """
    info = extract_params(cfg.get("config_a") or "")
    params = device.get("params") or {}

    need = set(info.get("variables") or [])
    need |= set((info.get("collections") or {}).keys())
    need |= set((info.get("objects") or {}).keys())

    missing = sorted([k for k in need if _is_blank(params.get(k))])
    extra = sorted([k for k in params.keys() if k not in need])

    return {
        "ip": device.get("_ip"),
        "tid": device.get("tid"),
        "vendor": device.get("vendor"),
        "ok": not missing,
        "missing": missing,
        "extra": extra,
        "message": "缺参数：{}".format("、".join(missing)) if missing else "",
    }


def _parse_index(key):
    """索引格式：设备IP|模板tid|厂商，任一段为空视为非法"""
    parts = str(key or "").split("|")
    if len(parts) != 3:
        return None
    ip, tid, vendor = [x.strip() for x in parts]
    if not ip or not tid or not vendor:
        return None
    return ip, tid, vendor


def _bindings_map(definition):
    return {(b.get("tid"), b.get("vendor")): b for b in (definition.get("bindings") or [])}


def run_intent(data):
    """
    运行意图：执行一次意图级转换脚本，按返回的 "ip|tid|vendor" 索引生成设备意图

    :param data: {iid 或 def, inputs: {平铺参数表}}
    :return: {success, data: {devices, logs, align, elapsed_ms}, message}
    """
    import time

    started = time.time()
    try:
        # 编辑页试运行可以直接传未保存的定义
        definition = data.get("def")
        if not definition:
            if not data.get("iid"):
                return _fail("缺少参数 iid")
            detail = IntentDB().getIntentDetail({"iid": data["iid"]})
            if detail == "failed":
                return _fail("意图不存在")
            definition = detail

        bindings = definition.get("bindings") or []
        if not bindings:
            return _fail("该意图还没有绑定任何模板")
        if not (definition.get("code") or "").strip():
            return _fail("该意图还没有转换脚本")

        binding_map = _bindings_map(definition)
        templates = _load_template_configs(sorted({b.get("tid") for b in bindings if b.get("tid")}))

        inputs = data.get("inputs")
        if not isinstance(inputs, dict):
            return _fail("inputs 必须是 JSON 对象")

        try:
            result = run_script(definition["code"], inputs)
        except IntentScriptError as err:
            where = "第 {} 行：".format(err.lineno) if err.lineno else ""
            kind = "业务校验" if err.kind == "business" else "脚本执行"
            return _fail("{}失败：{}{}".format(kind, where, err.message))

        if not isinstance(result, dict):
            return _fail("转换脚本必须返回字典：{ip|tid|vendor: 模板参数}")
        if not result:
            return _fail("转换脚本返回为空，没有可生成的设备")

        devices = []
        align = []
        logs = []
        for key, params in result.items():
            parsed = _parse_index(key)
            if not parsed:
                return _fail("索引格式应为 ip|tid|vendor：{}".format(key))
            ip, tid, vendor = parsed
            if not isinstance(params, dict):
                return _fail("{} 的参数必须是字典".format(key))

            binding = binding_map.get((tid, vendor))
            if not binding:
                return _fail("{}：没有 {} / {} 的模板绑定".format(key, tid, vendor))
            tpl = templates.get(tid)
            if not tpl:
                return _fail("{}：绑定的模板 {} 不存在".format(key, tid))
            if not tpl.get("is_active", 1):
                return _fail("{}：模板 {} 已停用".format(key, tpl["name"]))
            cfg = (tpl.get("configs") or {}).get(vendor)
            if not cfg:
                return _fail("{}：模板 {} 没有 {} 的配置".format(key, tpl["name"], vendor))

            device = {
                "_ip": ip,
                "tid": tid,
                "vendor": vendor,
                "mode": binding.get("mode") or "create",
                "order": int(binding.get("order", binding.get("sort_order", 10)) or 10),
                "params": params,
            }
            devices.append(device)
            align.append(_check_align(device, cfg))
            logs.append("{} -> {} / {}".format(ip, tpl["name"], vendor))

        # 按下发顺序排好，前端直接按这个顺序分批
        devices.sort(key=lambda x: (x.get("order", 99), x["_ip"]))
        logs.append("共生成 {} 份设备配置（{} 个索引）".format(len(devices), len(result)))

        return {"success": True, "message": "生成成功",
                "data": {"devices": devices, "logs": logs, "align": align,
                         "elapsed_ms": int((time.time() - started) * 1000)}}

    except Exception as err:
        logger.error("运行意图失败: {}".format(err))
        return _fail("运行失败: {}".format(err))


def test_script(data):
    """
    单独测试意图的转换脚本：给定平铺 inputs 直接执行，不要求意图已保存

    返回原始字典，并按传入的绑定清单逐条校验索引格式与参数对齐，
    方便编辑页在保存前看到每个 (ip|tid|vendor) 是否齐参。

    :param data: {
        code: str,              脚本全文
        inputs: dict,           平铺参数表
        bindings: [{tid, vendor}] (可选)，提供后按绑定做索引校验与对齐
    }
    :return: {success, data: {ok, params, entries, elapsed_ms}, message}
    """
    import time

    started = time.time()
    try:
        code = data.get("code")
        if not (code or "").strip():
            return _fail("脚本为空")

        check = validate_script(code)
        if not check["ok"]:
            errors = []
            for e in check["errors"]:
                prefix = "第 {} 行：".format(e["lineno"]) if e.get("lineno") else ""
                errors.append("{}{}".format(prefix, e["message"]))
            return {"success": False, "message": "；".join(errors),
                    "data": {"ok": False, "errors": check["errors"]}}

        inputs = data.get("inputs")
        if not isinstance(inputs, dict):
            return _fail("inputs 必须是 JSON 对象")

        try:
            params = run_script(code, inputs)
        except IntentScriptError as err:
            where = "第 {} 行：".format(err.lineno) if err.lineno else ""
            return {
                "success": False,
                "message": "{}{}".format(where, err.message),
                "data": {
                    "ok": False,
                    "kind": err.kind,
                    "lineno": err.lineno,
                    "message": err.message,
                    "elapsed_ms": int((time.time() - started) * 1000),
                },
            }

        # 返回结构不合法不算脚本执行错误，逐条标出问题
        if not isinstance(result, dict):
            return {"success": False,
                    "message": "转换脚本必须返回字典：{ip|tid|vendor: 模板参数}",
                    "data": {"ok": False, "message": "返回值不是字典",
                             "elapsed_ms": int((time.time() - started) * 1000)}}

        # 按传入的绑定清单做索引校验与对齐
        bound = {(b.get("tid"), b.get("vendor")) for b in (data.get("bindings") or [])
                 if b.get("tid") and b.get("vendor")}
        tids = sorted({t for t, _ in bound})
        templates = _load_template_configs(tids) if tids else {}

        entries = []
        for key, params in result.items():
            item = {"key": key, "ok": True, "missing": [], "extra": [], "message": ""}
            parsed = _parse_index(key)
            if not parsed:
                item.update({"ok": False, "message": "索引格式应为 ip|tid|vendor"})
                entries.append(item)
                continue
            ip, tid, vendor = parsed
            item.update({"ip": ip, "tid": tid, "vendor": vendor})
            if not isinstance(params, dict):
                item.update({"ok": False, "message": "该索引的参数不是字典"})
                entries.append(item)
                continue
            if bound and (tid, vendor) not in bound:
                item.update({"ok": False,
                             "message": "模板 {} / {} 没有绑定".format(tid, vendor)})
                entries.append(item)
                continue
            cfg = ((templates.get(tid) or {}).get("configs") or {}).get(vendor)
            if not cfg:
                item.update({"ok": False,
                             "message": "模板 {} 没有 {} 的配置".format(tid, vendor)})
                entries.append(item)
                continue
            al = _check_align({"_ip": ip, "tid": tid, "vendor": vendor, "params": params}, cfg)
            item.update({"ok": al["ok"], "missing": al["missing"],
                         "extra": al["extra"], "message": al["message"]})
            entries.append(item)

        return {
            "success": True,
            "message": "执行成功",
            "data": {
                "ok": True,
                "params": result,
                "entries": entries,
                "elapsed_ms": int((time.time() - started) * 1000),
            },
        }

    except Exception as err:
        logger.error("测试转换脚本失败: {}".format(err))
        return _fail("测试失败: {}".format(err))
