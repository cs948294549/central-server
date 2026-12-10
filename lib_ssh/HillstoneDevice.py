from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class HillStoneDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"([a-zA-Z0-9_()/:.+-]+?)#$")

        self.cmd_prompt = re.compile(r"[a-zA-Z0-9_()/:.+-]+?#$")

        self.error_prompts = [
            "^-----unrecognized keyword run",
            "authorization failed"
        ]
        self.next_prompts = [
            # 文件名/路径确认，回车取默认值
            InteractiveAnswer("]?", answer="", desc="default-value"),
            # 备份起始配置文件不做，排在 y/[n] 通用规则之前
            InteractiveAnswer(
                "Backup start configuration file, are you sure? y/[n]:",
                answer="n",
                desc="backup-startup-config"),
            # 默认值为 y 的确认框
            InteractiveAnswer("[y]/n:", answer="y", exit_answer="n", desc="[y]/n"),
            # 默认值为 n 的确认框，按默认走
            InteractiveAnswer("y/[n]:", answer="n", desc="y/[n]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        ret = self._send_command(f"terminal length 0")
        ret1 = self._send_command(f"terminal width 511")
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
            self._send_command("exit")
            status_init = reg_init.findall(self.current_prompt)
            status_enable = reg_enable.findall(self.current_prompt)
