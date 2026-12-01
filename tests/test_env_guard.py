"""The pre-tool hook must block commands that dump the environment and allow normal ones."""
import json, pathlib, subprocess, sys, unittest

HOOK = pathlib.Path(__file__).resolve().parent.parent / "security" / "block_env_dump.py"


def blocked(command):
    out = subprocess.run([sys.executable, str(HOOK)], input=json.dumps({"tool_input": {"command": command}}),
                         capture_output=True, text=True).stdout
    return "deny" in out


class EnvGuard(unittest.TestCase):
    def test_blocks_dumps(self):
        for cmd in ["env", "printenv", "export $(true)", "cat /proc/self/environ", "set", "declare -x"]:
            self.assertTrue(blocked(cmd), cmd)

    def test_allows_normal_commands(self):
        for cmd in ["ls -la", "env FOO=1 node app.js", "echo 'env is a command'", "python3 script.py"]:
            self.assertFalse(blocked(cmd), cmd)


if __name__ == "__main__":
    unittest.main()
