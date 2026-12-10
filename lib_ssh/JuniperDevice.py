from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class JuniperDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"(.+?)>$")

        self.cmd_prompt = re.compile(r"(?:.+?#$)|(?:.+?>$)")

        self.error_prompts = []
        self.next_prompts = [
            # 文件名/路径确认，回车取默认值
            InteractiveAnswer("]?", answer="", desc="default-value"),
            InteractiveAnswer("yes/no]:", answer="yes", desc="[yes/no]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        pass

    def _new_terminal(self):
        reg_init = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")
        reg_enable = re.compile(r"[a-zA-Z0-9_()/:.+-]+?\(config.*?\)#$")
        status_init = reg_init.findall(self.current_prompt)
        status_enable = reg_enable.findall(self.current_prompt)
        while len(status_init) == 1 and len(status_enable) == 1:
            logger.debug("设备{} 当前游标位置{}".format(self.host, self.current_prompt))
            self._send_command("end")
            status_init = reg_init.findall(self.current_prompt)
            status_enable = reg_enable.findall(self.current_prompt)

    def _prepare_command(self, command):
        # show 类命令补 |no-more，避免分页
        show_reg = re.compile(r"sho?w?\s+")
        if len(show_reg.findall(command)) > 0:
            if "no-more" not in command:
                command += "|no-more"
        return command

    def _check_error(self, output):
        # 命令错误 Invalid input/Invalid command：Juniper 用 ^ 标位置配合错误文案
        if "^" in output and ("unknown command" in output or "error" in output):
            return True
        # AAA受限
        if "authorization failed" in output:
            return True
        return False
