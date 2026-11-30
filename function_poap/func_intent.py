"""
意图规划中间方法
api 层只调这里的函数，不直接碰 tables.IntentDB

职责分三块：
    - 意图定义的增删改查（委托给 IntentDB）
    - 保存前的校验：入参 key 唯一、绑定 (tid, vendor) 唯一且厂商在模板内、脚本能编译
    - 运行：按设备行的 (tid, vendor) 选中脚本逐台执行，再对照模板参数清单做对齐检查
"""
import logging

from tables.IntentDB import IntentDB
from tables.ArchTemplateDB import ArchTemplateDB
from function_poap.intent_runner import run_script, validate_script, IntentScriptError
from function_poap.jinja_template import extract_params

logger = logging.getLogger(__name__)

# 设备行上的保留字段，脚本返回的参数里不允许出现同名 key
RESERVED_KEYS = ("_hostname", "_sn", "_unit_name", "_member_id")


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
    获取意图详情（含全部绑定与脚本）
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

    unit_size = int(data.get("unit_size", 1) or 1)
    if unit_size < 1:
        errors.append("单元设备数至少为 1")

    seen_key = set()
    for idx, p in enumerate(data.get("input_schema") or []):
        key = (p.get("key") or "").strip()
        if not key:
            errors.append("第 {} 个入参缺少参数名".format(idx + 1))
            continue
        if key in seen_key:
            errors.append("入参 key 重复：{}".format(key))
        seen_key.add(key)
        if key in RESERVED_KEYS:
            errors.append("入参 key 不能用保留名：{}".format(key))
        if (p.get("scope") or "unit") not in ("batch", "unit"):
            errors.append("入参 {} 的作用域只能是 batch 或 unit".format(key))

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

        check = validate_script(b.get("code"))
        if not check["ok"]:
            for e in check["errors"]:
                prefix = "第 {} 行：".format(e["lineno"]) if e.get("lineno") else ""
                errors.append("绑定 {} 的脚本有问题：{}{}".format(label, prefix, e["message"]))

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
    """某条绑定的脚本版本列表"""
    try:
        if not data.get("iid") or not data.get("tid") or not data.get("vendor"):
            return _fail("缺少参数 iid、tid 或 vendor")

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
        if (not data.get("iid") or not data.get("tid")
                or not data.get("vendor") or data.get("version") is None):
            return _fail("缺少参数 iid、tid、vendor 或 version")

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
        "hostname": device.get("_hostname"),
        "tid": device.get("tid"),
        "vendor": device.get("vendor"),
        "ok": not missing,
        "missing": missing,
        "extra": extra,
        "message": "缺参数：{}".format("、".join(missing)) if missing else "",
    }


def _device_inputs(batch_inputs, unit, device, prepared):
    """
    脚本拿到的 inputs：一个平铺的字典，就是整个意图的入参。

        批次级字段                     ← 批次填一次的那几项
        当前单元的字段                 ← 单元级入参（不含 devices）
        _hostname/_sn/_unit_name/_member_id  ← 当前设备
        tid / vendor                    ← 当前设备用哪份模板、哪个厂商
        _devices                        ← 同单元全部设备行，供跨设备推导

    单元字段覆盖批次字段；设备标识放在最后，脚本无法用入参覆盖它们。
    """
    merged = dict(batch_inputs or {})
    for k, v in (unit or {}).items():
        if k == "devices":
            continue
        merged[k] = v
    merged.update({
        "_hostname": device["_hostname"],
        "_sn": device["_sn"],
        "_unit_name": device["_unit_name"],
        "_member_id": device["_member_id"],
        "tid": device["tid"],
        "vendor": device["vendor"],
        "_devices": prepared,
    })
    return merged


def run_intent(data):
    """
    运行意图：入参 -> 逐台执行绑定脚本 -> 设备意图 + 对齐结果

    :param data: {iid 或 def, inputs: {批次级字段..., units: [{_unit_name, 单元字段..., devices: [...]}]}}
    :return: {success, data: {devices, logs, align}, message}
    """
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

        binding_map = {}
        for b in bindings:
            binding_map[(b.get("tid"), b.get("vendor"))] = b

        templates = _load_template_configs(sorted({b.get("tid") for b in bindings if b.get("tid")}))

        inputs = data.get("inputs") or {}
        units = inputs.get("units") or []
        if not units:
            return _fail("至少需要一个单元")

        batch_inputs = {k: v for k, v in inputs.items() if k != "units"}
        unit_size = int(definition.get("unit_size", 1) or 1)

        devices = []
        logs = []
        seen_host = set()

        for gi, unit in enumerate(units):
            unit_name = (unit.get("_unit_name") or "单元 {}".format(gi + 1)).strip()
            rows = unit.get("devices") or []
            if not rows:
                return _fail("{} 没有设备行".format(unit_name))
            if len(rows) < unit_size:
                logs.append("{}：设备行 {} 台，少于意图声明的 {} 台".format(
                    unit_name, len(rows), unit_size))

            # 先补齐固定字段，脚本可能要按 devices 做跨设备推导
            prepared = []
            for di, d in enumerate(rows):
                hostname = str(d.get("_hostname") or "").strip()
                member_id = d.get("_member_id", di + 1)
                if not hostname:
                    return _fail("{} 第 {} 台设备缺少主机名".format(unit_name, di + 1))
                if hostname in seen_host:
                    return _fail("主机名重复：{}".format(hostname))
                seen_host.add(hostname)
                prepared.append({
                    "_hostname": hostname,
                    "_sn": str(d.get("_sn") or "").strip(),
                    "_unit_name": unit_name,
                    "_member_id": member_id,
                    "tid": (d.get("tid") or "").strip(),
                    "vendor": (d.get("vendor") or "").strip(),
                })

            for d in prepared:
                err = _run_one(d, batch_inputs, unit, prepared, binding_map,
                               templates, unit_name, devices, logs)
                if err:
                    return err

        logs.append("共生成 {} 台设备意图".format(len(devices)))

        align = []
        for d in devices:
            tpl = templates.get(d["tid"])
            cfg = (tpl or {}).get("configs", {}).get(d["vendor"])
            if not cfg:
                align.append({
                    "hostname": d["_hostname"], "tid": d["tid"], "vendor": d["vendor"],
                    "ok": False, "missing": [], "extra": [],
                    "message": "模板 {} 没有 {} 的配置".format(d["tid"], d["vendor"]),
                })
            else:
                align.append(_check_align(d, cfg))

        # 按下发顺序排好，前端直接按这个顺序分批
        devices.sort(key=lambda x: (x.get("order", 99), x.get("_unit_name", ""),
                                    x.get("_member_id", 0)))

        return {"success": True, "message": "生成成功",
                "data": {"devices": devices, "logs": logs, "align": align}}

    except Exception as err:
        logger.error("运行意图失败: {}".format(err))
        return _fail("运行失败: {}".format(err))


def _run_one(d, batch_inputs, unit, prepared, binding_map, templates,
             unit_name, devices, logs):
    """
    执行一台设备的脚本。成功时把结果塞进 devices 并返回 None；
    失败时返回给 api 层的错误字典，错误信息带足定位信息。
    """
    who = "{} {}".format(unit_name, d["_hostname"])
    tid, vendor = d["tid"], d["vendor"]

    if not tid or not vendor:
        return _fail("{}：未选择模板或厂商".format(who))

    binding = binding_map.get((tid, vendor))
    if not binding:
        combos = "、".join(sorted(
            "{}/{}".format(k[0], k[1]) for k in binding_map.keys()))
        return _fail("{}：没有 {} / {} 的绑定脚本，已有绑定：{}".format(who, tid, vendor, combos))

    tpl = templates.get(tid)
    if not tpl:
        return _fail("{}：绑定的模板 {} 不存在".format(who, tid))
    if not tpl.get("is_active", 1):
        return _fail("{}：模板 {} 已停用".format(who, tpl["name"]))
    if vendor not in (tpl.get("configs") or {}):
        return _fail("{}：模板 {} 没有 {} 的配置".format(who, tpl["name"], vendor))

    try:
        inputs = _device_inputs(batch_inputs, unit, d, prepared)
        params = run_script(binding.get("code"), inputs)
    except IntentScriptError as err:
        where = "第 {} 行：".format(err.lineno) if err.lineno else ""
        kind = "业务校验" if err.kind == "business" else "脚本执行"
        return _fail("{}：{}失败（{} / {}）{}{}".format(
            who, kind, tpl["name"], vendor, where, err.message))

    bad = [k for k in RESERVED_KEYS if k in params]
    if bad:
        return _fail("{}：脚本返回的参数不能包含保留字段 {}（{} / {}）".format(
            who, "、".join(bad), tpl["name"], vendor))

    devices.append({
        "_hostname": d["_hostname"],
        "_sn": d["_sn"],
        "_unit_name": d["_unit_name"],
        "_member_id": d["_member_id"],
        "tid": tid,
        "vendor": vendor,
        "mode": binding.get("mode") or "create",
        "order": int(binding.get("order", binding.get("sort_order", 10)) or 10),
        "params": params,
    })
    logs.append("{} -> {} / {}（脚本 v{}）".format(
        who, tpl["name"], vendor, binding.get("version", 1)))
    return None


def test_script(data):
    """
    单独测试一段转换脚本：给定 inputs，执行脚本并返回结果

    不要求意图已保存，编辑页可以直接测当前编辑框里的脚本。
    与正式运行的区别只在入口：这里不按设备行选绑定，直接用传进来的脚本。

    :param data: {
        code: str,              脚本全文
        inputs: dict,           该设备的完整 inputs
        tid: str (可选),        用于参数对齐
        vendor: str (可选),     用于参数对齐
    }
    :return: {success, data: {ok, params, align, elapsed_ms}, message}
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

        # 带了 tid/vendor 就顺带用真实模板做参数对齐
        align = None
        tid = (data.get("tid") or "").strip()
        vendor = (data.get("vendor") or "").strip()
        if tid and vendor:
            templates = _load_template_configs([tid])
            cfg = (templates.get(tid) or {}).get("configs", {}).get(vendor)
            if cfg:
                align = _check_align({"_hostname": inputs.get("_hostname"),
                                      "tid": tid, "vendor": vendor,
                                      "params": params}, cfg)
            else:
                align = {"ok": False, "missing": [], "extra": [],
                         "message": "模板 {} 没有 {} 的配置".format(tid, vendor)}

        return {
            "success": True,
            "message": "执行成功",
            "data": {
                "ok": True,
                "params": params,
                "align": align,
                "elapsed_ms": int((time.time() - started) * 1000),
            },
        }

    except Exception as err:
        logger.error("测试转换脚本失败: {}".format(err))
        return _fail("测试失败: {}".format(err))
