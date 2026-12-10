from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class HuaweiDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"<(.+?)>$")

        self.cmd_prompt = re.compile(r"(?:^(?:HRP_[MS])?<.*?>$)|(?:^(?:HRP_[MS])?\[.*?]$)")

        self.error_prompts = [
            "found at '^' position",
            "Error:"
        ]
        self.next_prompts = [
            # 配置文件名确认，回车沿用现有文件名
            InteractiveAnswer(
                re.compile(r"press the enter key\)\s*:\s*$", re.I),
                answer="",
                desc="save-filename"),
            # 通用确认框：[Y/N]、[yes/no]、y/n 等变体
            InteractiveAnswer(
                re.compile(r"\[Y.*/.+].?\s*$", re.I),
                answer="y",
                exit_answer="n",
                desc="[Y/N]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=45, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        ret = self._send_command(f"screen-length 0 temporary")
        if ret:
            prompt, detail = ret
            if prompt is False:
                raise ValueError("{} 执行screen-length 0 temporary 失败, 回显{}".format(self.host, detail))

    def _new_terminal(self):
        status = self.init_prompt.findall(self.current_prompt)
        while len(status) == 0:
            logger.debug("设备{} 当前游标位置{}".format(self.host, self.current_prompt))
            self._send_command("return")
            status = self.init_prompt.findall(self.current_prompt)
