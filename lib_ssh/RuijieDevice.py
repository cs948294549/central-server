from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class RuijieDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")

        self.cmd_prompt = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")

        self.error_prompts = [
            "at '^' marker",
            "authorization failed"
        ]
        self.next_prompts = [
            # 文件名/路径确认，回车取默认值
            InteractiveAnswer("]?", answer="", desc="default-value"),
            InteractiveAnswer("yes/no]:", answer="yes", exit_answer="no", desc="[yes/no]"),
            # 冒号可有可无，合并原先的两条规则
            InteractiveAnswer(
                re.compile(r"Y/N]\s*:?\s*$", re.I),
                answer="Y",
                exit_answer="N",
                desc="[Y/N]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        ret = self._send_command(f"terminal length 0")
        if ret:
            prompt, detail = ret
            if prompt is False:
                raise ValueError("{} 执行terminal length 0失败, 回显{}".format(self.host, detail))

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
