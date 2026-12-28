import unittest
import usage_tools as u


class Cases(unittest.TestCase):
    def test_mentions(self):
        for cmd in [
            "echo agentbridge context",
            "cat notes.md",
            'rg "graphify def" file',
            "python3 - <<EOF\nagentbridge context\nEOF",
        ]:
            self.assertIsNone(u.command(cmd))

    def test_invocations(self):
        self.assertEqual(
            u.command("agentbridge -p x context --since xyz"),
            ("AgentBridge", "context · since"),
        )
        self.assertEqual(u.command("~/.local/bin/graphify def fn"), ("Graphify", "def"))
        self.assertEqual(
            u.command("cat ~/.agents/skills/test-driven-development/SKILL.md"),
            ("TDD", "SKILL.md"),
        )

    def test_mcp(self):
        i = {
            "type": "McpToolCall",
            "server": "agentbridge",
            "tool": "get_project_context",
            "status": "completed",
            "arguments": {"since": "abc"},
            "result": {"content": [{"type": "text", "text": "да"}]},
        }
        self.assertEqual(
            u.parse(i), ("AgentBridge", "get_project_context · since", 4, 0)
        )

    def test_binary(self):
        self.assertEqual(u.size([{"type": "image", "data": "abc"}]), 0)
