import time

import paramiko
import re
from abc import ABC, abstractmethod
import logging

logger = logging.getLogger(__name__)

def _remove_control_characters(text):
    """移除字符串中的控制字符和ANSI转义序列"""
    # 移除ANSI转义序列
    ansi_escape = re.compile(r'\x1B(?:[@-Z\\-_]|\[[0-?]*[ -/]*[@-~])', re.I)
    text = ansi_escape.sub('', text)
    # 移除其他控制字符（保留换行符）
    text = ''.join(char for char in text if ord(char) >= 32 or char in '\n\t')
    return text


# 退出视图类命令，这类命令触发的二次确认通常要答"否"（放弃保存而不是保存）
EXIT_COMMANDS = ("quit", "return", "exit", "end")


class InteractiveAnswer:
    """
    一条交互提示应答规则：设备在命令执行过程中抛出提示词，按规则回填对应内容

    Args:
        pattern: 提示词。传字符串时按字面量匹配回显末尾；传已编译正则时直接用于匹配回显末尾
        answer:  命中后发送的内容（不含换行，基类统一补 "\\n"）。空串表示只回车
        exit_answer: 当前执行的是 EXIT_COMMANDS 中的命令时改发的内容，None 表示不区分
        desc:    规则说明，仅用于日志
    """

    __slots__ = ("pattern", "answer", "exit_answer", "desc")

    def __init__(self, pattern, answer="y", exit_answer=None, desc=""):
        if isinstance(pattern, str):
            # 字面量提示词：锚定到回显末尾，允许尾部残留空白
            self.pattern = re.compile(re.escape(pattern) + r"\s*$", re.I)
            self.desc = desc or pattern
        else:
            self.pattern = pattern
            self.desc = desc or pattern.pattern
        self.answer = answer
        self.exit_answer = exit_answer

    def answer_for(self, command):
        if self.exit_answer is not None and command.strip().lower() in EXIT_COMMANDS:
            return self.exit_answer
        return self.answer


class SSHDeviceBase(ABC):
    """
    SSH设备抽象基类
    提供SSH连接和命令执行的通用功能
    必须被继承才能使用，不能单独实例化
    """
    
    def __init__(self, host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=None):
        """
        初始化SSH连接
        
        Args:
            host: 设备IP地址
            username: 用户名
            password: 密码
            port: SSH端口，默认为22
            connect_timeout: 登陆超时时间，部分华为设备会卡30s
            timeout: 连接超时时间，默认为10秒
        """
        if self.__class__ is SSHDeviceBase:
            raise TypeError("抽象基类SSHDeviceBase不能直接实例化，请使用具体的子类")
            
        self.host = host
        self.username = username
        self.password = password
        self.port = port
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        self.client = None
        self.ssh_shell = None
        self.current_prompt = None

        # 子类未声明时给默认值，保证基类 _send_command 可用
        if not hasattr(self, "error_prompts"):
            self.error_prompts = []
        if not hasattr(self, "next_prompts"):
            self.next_prompts = []
        if not hasattr(self, "cmd_prompt"):
            # 命令执行中识别提示符的正则，默认与登录提示符一致
            self.cmd_prompt = init_prompt
        # 单条命令允许的交互应答次数上限，防止提示词不匹配时无限灌应答
        if not hasattr(self, "max_interactive_answers"):
            self.max_interactive_answers = 10

        # 先设置init_prompt属性，再调用_establish()
        if init_prompt:
            self.init_prompt = init_prompt
            logger.info("初始化参数===={}".format(str(init_prompt)))
            self._establish()
        else:
            raise ValueError("缺失初始化提示词匹配规则")
    
    def _establish(self):
        """
        建立SSH连接
        内部方法，由子类继承使用
        兼容 Paramiko 2.x 和 3.x/5.x 版本
        """
        self.client = paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())

        try:
            # 检查 Paramiko 版本
            paramiko_version = tuple(map(int, paramiko.__version__.split('.')[:2]))

            if paramiko_version >= (3, 0):
                # Paramiko 3.x/5.x: 需要显式禁用算法限制
                logger.info(f"使用 Paramiko {paramiko.__version__}，启用老旧设备兼容模式")

                # Paramiko 5.x 需要显式指定要移除的禁用算法
                # 通过传入禁用列表为空来启用这些算法
                self.client.connect(
                    hostname=self.host,
                    port=self.port,
                    username=self.username,
                    password=self.password,
                    allow_agent=False,
                    look_for_keys=False,
                    timeout=self.connect_timeout,
                    disabled_algorithms={
                        'pubkeys': [],      # 启用所有公钥算法
                        'keys': [],         # 启用所有密钥算法
                        'kex': [],          # 启用所有密钥交换算法
                        'ciphers': [],      # 启用所有加密算法
                        'macs': [],         # 启用所有 MAC 算法
                        'compression': []   # 启用所有压缩算法
                    }
                )

            else:
                # Paramiko 2.x: 使用传统的 connect 方法（默认支持旧算法）
                logger.info(f"使用 Paramiko {paramiko.__version__}，使用传统连接方式")

                self.client.connect(
                    hostname=self.host,
                    port=self.port,
                    username=self.username,
                    password=self.password,
                    allow_agent=False,
                    look_for_keys=False,
                    timeout=self.connect_timeout
                )

            # 创建交互式shell
            self.ssh_shell = self.client.invoke_shell(width=300)
            self.ssh_shell.settimeout(self.timeout)

            # 读取初始提示符
            self._init_terminal()

        except Exception as e:
            print(f"SSH连接失败: {e}")
            self.close()
            raise
    
    def _init_terminal(self):
        """
        初始化终端，读取提示符
        内部方法，由子类继承使用
        """
        line_data = ""
        retry = 1
        while True:
            try:
                line = self.ssh_shell.recv(1024)

                line_data += line.decode('utf-8', 'ignore').replace("\r", "")
                logger.debug("回显\n{}: {}".format(self.host, str(line_data)))
                last_line = line_data.strip().split("\n")[-1]
                logger.debug("最后一行\n{}".format(str(last_line)))
                if len(self.init_prompt.findall(last_line))>0:
                    self.current_prompt = self.init_prompt.findall(last_line)[0]
                    break
            except Exception as e:
                logger.warning("{}: 超时重试{}，异常原因{}".format(self.host, retry, str(e)))
                retry += 1
                if retry >= 3:
                    break
                else:
                    self.ssh_shell.sendall("\n".encode("utf-8", "ignore"))

        if self.current_prompt:
            logger.info("登陆设备 {} 成功, 当前prompt为{}".format(self.host, self.current_prompt))
            self._set_terminal()
        else:
            logger.info("登陆设备 {} 失败, 回显为{}".format(self.host, line_data))
            self.close()

    @abstractmethod
    def _set_terminal(self):
        """
        执行terminal length命令，不同厂家命令不同，有的不需要该命令
        """
        pass

    def _prepare_command(self, command):
        """
        下发前对命令做厂商特定改写，默认原样返回
        """
        return command

    def _check_error(self, output):
        """
        判断回显是否属于命令被设备拒绝，默认按 error_prompts 做包含匹配

        Returns:
            bool: True 表示命令失败
        """
        # 清理控制字符后再检查，避免进度条等特殊字符误匹配
        cleaned = _remove_control_characters(output)
        for error_prompt in self.error_prompts:
            if error_prompt in cleaned:
                return True
        return False

    def _answer_interactive(self, command, pending, answered_count):
        """
        回显停在交互提示上时按 next_prompts 规则应答

        规则按声明顺序匹配，命中第一条即停，所以具体规则要放在通用规则之前。
        匹配只针对"上次应答之后新收到的回显"的末尾（规则正则自带 $ 锚定），
        不对累积缓存做包含匹配，否则前一问的提示词会残留在缓存里，
        导致后续每一问都被错误应答。

        Args:
            pending: 上次应答之后新收到的回显片段

        Returns:
            bool: True 表示已发送应答
        """
        tail = pending.strip()
        if not tail:
            return False

        for rule in self.next_prompts:
            if not rule.pattern.search(tail):
                continue
            if answered_count >= self.max_interactive_answers:
                logger.warning(
                    "设备{} 执行命令{} 交互应答已达上限{}，停止应答，当前提示{}".format(
                        self.host, command, self.max_interactive_answers, rule.desc))
                return False
            answer = rule.answer_for(command)
            logger.info("设备{} 执行命令{} 命中交互提示[{}]，应答{}".format(
                self.host, command, rule.desc, repr(answer)))
            self.ssh_shell.sendall((answer + "\n").encode("utf-8", "ignore"))
            return True
        return False

    def _send_command(self, command):
        """
        下发单条命令并读取回显，过程中按 next_prompts 自动应答交互提示

        Args:
            command: 要执行的命令

        Returns:
            tuple: (提示符, 命令输出)；命令被设备拒绝时提示符为 False；
            None 表示读不到回显（连接已失效），上层需重建连接
        """
        command = self._prepare_command(command)
        logger.info("设备{} 配置-执行命令{}".format(self.host, command))
        self.ssh_shell.sendall((command + "\n").encode('utf-8'))

        cmd_cache = ''
        answered_count = 0
        # 已应答提示的截止位置，用于只拿新回显去匹配，避免老提示词反复命中
        answered_offset = 0
        while True:
            try:
                line = self.ssh_shell.recv(30000)
                if not line:
                    break
                cmd_cache += line.decode("utf-8", "ignore").replace("\r", "")
                last_line = cmd_cache.strip().split("\n")[-1]
                prompt = self.cmd_prompt.findall(last_line)
                if len(prompt) > 0:
                    self.current_prompt = prompt[0]
                    cmd_cache = cmd_cache.replace(self.current_prompt, "")
                    if self._check_error(cmd_cache):
                        return False, cmd_cache.strip()
                    return prompt[0], cmd_cache.strip()

                if self._answer_interactive(command, cmd_cache[answered_offset:], answered_count):
                    answered_count += 1
                    answered_offset = len(cmd_cache)
            except Exception as e:
                logger.warning("设备{} 执行失败, 执行命令 {}， 失败原因{}".format(self.host, command, str(e)))
                break

    @abstractmethod
    def _new_terminal(self):
        """
        内部方法，由子类继承使用
        将视图恢复到初始状态
        """
        pass

    def exec_commands(self, commands):
        """
        统一方法，执行命令列表返回结果
        Args:
            commands: 命令列表
        Returns:
            dict: 命令执行结果字典，单条命令被设备拒绝时对应 value 为 "failed: 原因"
            None: 连接已失效（命令下发后读不到回显），上层需要销毁连接重建
        """
        if not isinstance(commands, list):
            return "failed"
        try:
            self._new_terminal()
            result = {}
            error_flag = False
            for idx, i in enumerate(commands):
                i = i.strip()
                if error_flag:
                    result["[{}]{}".format(idx, i)] = "failed"
                    continue

                respond = self._send_command(i)
                # time.sleep(10)
                if respond:
                    prompt, detail = respond
                    if prompt is False:
                        result["[{}]{}".format(idx, i)] = "failed: {}".format(_remove_control_characters(detail.strip()))
                        error_flag = True
                        continue
                    else:
                        result["[{}]{}".format(idx, i)] = _remove_control_characters(detail.strip())
                else:
                    # result["[{}]{}".format(idx, i)] = "failed"
                    # error_flag = True
                    # continue
                    logger.warning("设备{} 执行命令{}读不到回显，连接已失效，已采集回显{}".format(self.host, i, str(result)))
                    return None
            return result
        except Exception as e:
            logger.error("设备{} 执行命令{}失败,失败原因{}".format(self.host, str(commands), str(e)))
    
    def close(self):
        """
        关闭SSH连接
        """
        try:
            if hasattr(self, 'ssh_shell') and self.ssh_shell is not None:
                self.ssh_shell.close()
                self.ssh_shell = None
            if hasattr(self, 'client') and self.client is not None:
                self.client.close()
                self.client = None
        except Exception as e:
            logger.warning("{}关闭连接异常, 异常原因{}".format(self.host, str(e)))

    def ping(self):
        if self.ssh_shell:
            ret = self._send_command("  ")
            if not ret:
                self._establish()
        else:
            self._establish()
