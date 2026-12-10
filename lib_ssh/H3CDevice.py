from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class H3CDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"<(.+?)>$")

        self.cmd_prompt = re.compile(r"(?:^<.*?>$)|(?:^\[.*?]$)")

        self.error_prompts = [
            "found at '^' position",
            "Permission denied",
            "Too many parameters",
            "Wrong parameter",
            "The file name is invalid"
        ]
        self.next_prompts = [
            # save 的第二问：输入配置文件名，回车表示沿用现有文件名。
            # 必须排在 [Y/N] 之前，否则会被上一问残留的提示词误判成确认框
            InteractiveAnswer(
                re.compile(r"press the enter key\)\s*:\s*$", re.I),
                answer="",
                desc="save-filename"),
            # 通用确认框：Are you sure? [Y/N]、overwrite? [Y/N]
            InteractiveAnswer(
                re.compile(r"\[Y/N]\s*:?\s*$", re.I),
                answer="y",
                exit_answer="n",
                desc="[Y/N]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        ret = self._send_command(f"screen disable")
        if ret:
            prompt, detail = ret
            if prompt is False:
                raise ValueError("{} 执行screen disable 失败, 回显{}".format(self.host, detail))

    def _new_terminal(self):
        status = self.init_prompt.findall(self.current_prompt)
        while len(status) == 0:
            logger.debug("设备{} 当前游标位置{}".format(self.host, self.current_prompt))
            self._send_command("return")
            status = self.init_prompt.findall(self.current_prompt)

    def _prepare_command(self, command):
        # 裸 save 会连问三次（确认/文件名/覆盖），改用 save force 一次完成无交互保存
        if command.strip().lower() == "save":
            return "save force"
        return command
