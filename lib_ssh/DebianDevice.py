from lib_ssh.SSHDeviceBase import SSHDeviceBase, InteractiveAnswer
import re
import logging

logger = logging.getLogger(__name__)

class DebianDevice(SSHDeviceBase):
    def __init__(self, host, username, password):
        init_prompt = re.compile(r"(.+[$#])$")

        self.cmd_prompt = re.compile(r"(.+[$#])$")

        self.error_prompts = [
            "found at '^' position",
            "Permission denied"
        ]
        self.next_prompts = [
            InteractiveAnswer(
                re.compile(r"\[Y/N]\s*:?\s*$", re.I),
                answer="y",
                exit_answer="n",
                desc="[Y/N]"),
        ]

        super().__init__(host, username, password, port=22, connect_timeout=15, timeout=10, init_prompt=init_prompt)

    def _set_terminal(self):
        pass

    def _new_terminal(self):
        pass
