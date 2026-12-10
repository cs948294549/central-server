from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class CiscoNXDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")

        self.cmd_prompt = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")

        self.error_prompts = [
            "at '^' marker",
            "Incomplete command",
            "authorization failed"
        ]
        self.next_prompts = [
            # 文件名/路径确认，回车取默认值
            InteractiveAnswer("]?", answer="", desc="default-value"),
            InteractiveAnswer("yes/no]:", answer="yes", exit_answer="no", desc="[yes/no]"),
            InteractiveAnswer(
                "Do you wish to proceed anyway? (y/n)  [n]",
                answer="yes",
                exit_answer="no",
                desc="proceed-anyway"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        ret = self._send_command(f"terminal length 0")
        ret1 = self._send_command(f"terminal width 511")
        if ret:
            prompt, detail = ret
            if prompt is False:
                raise ValueError("{} 执行terminal length 0 失败, 回显{}".format(self.host, detail))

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
