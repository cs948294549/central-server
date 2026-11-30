"""
转换脚本执行器

意图的每个"模板 × 厂商"绑定各有一段 Python 脚本，入口为：

    def params(inputs) -> dict

脚本把统一入参转成这一台设备传给模板的参数。inputs 就是整个意图的
入参：批次级字段、当前单元的字段，以及固定的设备标识（_hostname、
_sn、_unit_name、_member_id）和同单元设备列表（_devices），全部平铺在
同一个字典里，脚本不再有第二个参数。因为脚本由人编写、存库、
在服务端执行，这里的取舍是：

    - 在独立子进程里跑，带超时与内存上限，超限即杀，不拖垮主服务
    - 子进程内限制内置函数与可导入模块，去掉文件、网络、进程相关能力
    - 进出子进程只传 JSON，不传对象，避免反序列化执行代码
    - 脚本报错带行号，业务错误与代码 bug 区分开

这是"防误写"级别的隔离（死循环、误读文件、误联网），不是对抗恶意代码的
沙箱。编写权限应只给少数运维，并配合审计。
"""
import json
import logging
import multiprocessing
import os
import sys
import traceback

logger = logging.getLogger(__name__)

# 执行限额
DEFAULT_TIMEOUT = 5            # 单个脚本的墙钟超时（秒）
MEMORY_LIMIT = 256 * 1024 * 1024   # 子进程地址空间上限（字节）
MAX_RESULT_BYTES = 2 * 1024 * 1024  # 单次返回的参数 JSON 上限

# 脚本可导入的模块白名单：纯计算，不碰 IO
ALLOWED_MODULES = {
    "ipaddress", "re", "math", "itertools", "collections", "json",
    "string", "functools", "decimal", "fractions", "textwrap",
}

# 允许的内置函数。去掉 open / eval / exec / compile / __import__ / input /
# globals / locals / vars / getattr / setattr / delattr / breakpoint 等。
SAFE_BUILTIN_NAMES = [
    "abs", "all", "any", "bool", "bytes", "callable", "chr", "dict", "divmod",
    "enumerate", "filter", "float", "format", "frozenset", "hasattr", "hash",
    "hex", "int", "isinstance", "issubclass", "iter", "len", "list", "map",
    "max", "min", "next", "oct", "ord", "pow", "range", "repr", "reversed",
    "round", "set", "slice", "sorted", "str", "sum", "tuple", "type", "zip",
    "True", "False", "None", "NotImplemented", "Ellipsis",
    "Exception", "ValueError", "TypeError", "KeyError", "IndexError",
    "ZeroDivisionError", "ArithmeticError", "AttributeError", "RuntimeError",
    "StopIteration", "print",
]

SCRIPT_FILENAME = "<intent_script>"


class IntentBusinessError(Exception):
    """
    脚本主动抛出的业务错误，如"互联网段不够用"。
    信息直接展示给用户，与代码 bug 区分。脚本里通过注入的同名内置使用。
    """
    pass


class IntentScriptError(Exception):
    """
    脚本执行失败。lineno 为脚本内行号（取不到时为 None），
    kind 区分 business（脚本主动抛的业务错误）与 error（代码 bug / 超限）。
    """

    def __init__(self, message, lineno=None, kind="error"):
        super(IntentScriptError, self).__init__(message)
        self.message = message
        self.lineno = lineno
        self.kind = kind

    def to_dict(self):
        return {"message": self.message, "lineno": self.lineno, "kind": self.kind}


def _build_import():
    """只允许导入白名单模块，其余报明确的错"""
    real_import = __import__

    def guarded_import(name, globals=None, locals=None, fromlist=(), level=0):
        root = (name or "").split(".")[0]
        if root not in ALLOWED_MODULES:
            raise ImportError(
                "脚本不允许导入 {}，可用模块：{}".format(
                    name, "、".join(sorted(ALLOWED_MODULES))))
        return real_import(name, globals, locals, fromlist, level)

    return guarded_import


def _safe_builtins():
    import builtins
    table = {}
    for n in SAFE_BUILTIN_NAMES:
        if hasattr(builtins, n):
            table[n] = getattr(builtins, n)
    table["__import__"] = _build_import()
    # 业务错误：脚本里 raise IntentBusinessError("...") 会原样展示给用户
    table["IntentBusinessError"] = IntentBusinessError
    return table


def _apply_limits():
    """
    子进程内收紧资源与环境。

    逐项设置而不是一次性设置：某些平台（如 macOS 的 RLIMIT_AS、容器里被
    收紧过的硬上限）会让单项失败，整块 try 会把后面的限额一起跳过。
    硬上限低于我们想设的值时，退回到硬上限。
    """
    try:
        import resource
    except ImportError:
        logger.warning("当前平台无 resource 模块，转换脚本只有超时保护")
        return

    limits = [
        ("RLIMIT_CPU", (DEFAULT_TIMEOUT + 2, DEFAULT_TIMEOUT + 2)),  # CPU 时间，兜住纯计算死循环
        ("RLIMIT_AS", (MEMORY_LIMIT, MEMORY_LIMIT)),                 # 地址空间
        ("RLIMIT_DATA", (MEMORY_LIMIT, MEMORY_LIMIT)),               # 数据段，AS 不可用时兜底
        ("RLIMIT_FSIZE", (0, 0)),                                    # 禁止写文件
        ("RLIMIT_NOFILE", (16, 16)),
        ("RLIMIT_NPROC", (0, 0)),                                    # 禁止再 fork
        ("RLIMIT_CORE", (0, 0)),
    ]
    failed = []
    for name, (soft, hard) in limits:
        res = getattr(resource, name, None)
        if res is None:
            continue
        try:
            cur_soft, cur_hard = resource.getrlimit(res)
            # 硬上限比期望值更严时按硬上限设，避免 ValueError 整项失败
            if cur_hard != resource.RLIM_INFINITY:
                soft = min(soft, cur_hard)
                hard = min(hard, cur_hard)
            resource.setrlimit(res, (soft, hard))
        except Exception as err:
            failed.append("{}({})".format(name, err))

    # 汇总成一行：每台设备一个子进程，逐项打日志会把日志刷满。
    # macOS 不支持设置 RLIMIT_AS/RLIMIT_DATA，开发机上这行是预期的；
    # 线上 Linux 若出现，说明内存上限没生效，只剩超时保护。
    if failed:
        logger.warning("转换脚本子进程部分限额未生效: {}".format("、".join(failed)))

    # 清掉可能带着凭据的环境变量，脚本本来也读不到 os.environ
    try:
        os.environ.clear()
    except Exception:
        pass


def _script_lineno(exc_info):
    """从 traceback 里取脚本内的行号，忽略执行器自身的栈帧"""
    tb = exc_info[2]
    lineno = None
    while tb is not None:
        if tb.tb_frame.f_code.co_filename == SCRIPT_FILENAME:
            lineno = tb.tb_lineno
        tb = tb.tb_next
    return lineno


def _child(conn, code, payload):
    """子进程入口：编译并执行脚本，结果通过管道回传"""
    _apply_limits()
    try:
        compiled = compile(code, SCRIPT_FILENAME, "exec")
    except SyntaxError as err:
        conn.send({"ok": False, "message": "脚本语法错误：{}".format(err.msg),
                   "lineno": err.lineno, "kind": "error"})
        return
    except Exception as err:
        conn.send({"ok": False, "message": "脚本无法编译：{}".format(err),
                   "lineno": None, "kind": "error"})
        return

    scope = {"__builtins__": _safe_builtins(), "__name__": "intent_script"}

    try:
        exec(compiled, scope)
    except Exception as err:
        conn.send({"ok": False, "message": "脚本加载失败：{}".format(err),
                   "lineno": _script_lineno(sys.exc_info()), "kind": "error"})
        return

    fn = scope.get("params")
    if not callable(fn):
        conn.send({"ok": False, "kind": "error", "lineno": None,
                   "message": "脚本缺少入口函数 params(inputs)"})
        return

    try:
        result = fn(payload["inputs"])
    except IntentBusinessError as err:
        conn.send({"ok": False, "message": str(err),
                   "lineno": _script_lineno(sys.exc_info()), "kind": "business"})
        return
    except Exception as err:
        conn.send({"ok": False,
                   "message": "{}: {}".format(type(err).__name__, err),
                   "lineno": _script_lineno(sys.exc_info()), "kind": "error"})
        return

    if not isinstance(result, dict):
        conn.send({"ok": False, "kind": "error", "lineno": None,
                   "message": "params() 必须返回字典，实际返回 {}".format(type(result).__name__)})
        return

    try:
        text = json.dumps(result, ensure_ascii=False, default=str)
    except Exception as err:
        conn.send({"ok": False, "kind": "error", "lineno": None,
                   "message": "返回值无法序列化成 JSON：{}".format(err)})
        return

    if len(text.encode("utf-8")) > MAX_RESULT_BYTES:
        conn.send({"ok": False, "kind": "error", "lineno": None,
                   "message": "返回的参数过大，超过 {} MB".format(MAX_RESULT_BYTES // 1024 // 1024)})
        return

    conn.send({"ok": True, "params": text})


def run_script(code, inputs, timeout=DEFAULT_TIMEOUT):
    """
    在子进程里执行一段转换脚本，返回该设备的模板参数

    :param code: 脚本文本
    :param inputs: 该设备的完整入参，见下面 run() 的组装说明
    :param timeout: 墙钟超时（秒）
    :return: dict，该设备的模板参数
    :raises IntentScriptError: 脚本语法错误、执行异常、超时、返回值不合规
    """
    if not (code or "").strip():
        raise IntentScriptError("该绑定还没有转换脚本", kind="error")

    payload = {"inputs": inputs or {}}
    # 只传 JSON 可序列化的数据，确保子进程拿不到任何活对象
    try:
        payload = json.loads(json.dumps(payload, ensure_ascii=False, default=str))
    except Exception as err:
        raise IntentScriptError("入参无法序列化：{}".format(err), kind="error")

    # fork 在 Linux 上最快；父进程已有的连接不会被子进程使用（子进程只跑纯计算）
    try:
        ctx = multiprocessing.get_context("fork")
    except ValueError:
        ctx = multiprocessing.get_context("spawn")

    parent_conn, child_conn = ctx.Pipe(duplex=False)
    proc = ctx.Process(target=_child, args=(child_conn, code, payload))
    proc.daemon = True
    proc.start()
    child_conn.close()

    try:
        if parent_conn.poll(timeout):
            try:
                result = parent_conn.recv()
            except EOFError:
                raise IntentScriptError("脚本进程异常退出，未返回结果", kind="error")
        else:
            proc.terminate()
            raise IntentScriptError(
                "脚本执行超过 {} 秒被终止，检查是否有死循环".format(timeout), kind="error")
    finally:
        parent_conn.close()
        proc.join(1)
        if proc.is_alive():
            proc.kill()
            proc.join(1)

    if not result.get("ok"):
        raise IntentScriptError(result.get("message") or "脚本执行失败",
                                lineno=result.get("lineno"),
                                kind=result.get("kind", "error"))

    try:
        return json.loads(result["params"])
    except Exception as err:
        raise IntentScriptError("返回的参数无法解析：{}".format(err), kind="error")


def validate_script(code):
    """
    只校验脚本能否编译、是否有入口函数，不执行业务逻辑
    :return: {"ok": bool, "errors": [{lineno, message}]}
    """
    text = code or ""
    if not text.strip():
        return {"ok": False, "errors": [{"lineno": None, "message": "脚本为空"}]}

    try:
        compile(text, SCRIPT_FILENAME, "exec")
    except SyntaxError as err:
        return {"ok": False, "errors": [
            {"lineno": err.lineno, "message": "语法错误：{}".format(err.msg)}]}
    except Exception as err:
        return {"ok": False, "errors": [
            {"lineno": None, "message": "无法编译：{}".format(err)}]}

    # 入口必须是单参数 params；四参数是早期约定，已废弃
    import re as _re
    m = _re.search(r"^\s*def\s+params\s*\(([^)]*)\)", text, _re.M)
    if not m:
        return {"ok": False, "errors": [
            {"lineno": None, "message": "缺少入口函数 params(inputs)"}]}

    args = [a.strip() for a in m.group(1).split(",") if a.strip()]
    if len(args) != 1:
        return {"ok": False, "errors": [{
            "lineno": text[:m.start()].count("\n") + 1,
            "message": "入口函数只能有一个参数 params(inputs)，当前有 {} 个：{}".format(
                len(args), ", ".join(args))}]}

    return {"ok": True, "errors": []}
