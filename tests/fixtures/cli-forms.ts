// Every cc-tty command line the mod and hooks/hooks.json run. What follows
// `export default` is JSON: tests/test_contract.py reads it too. A `<word>` stands
// for any text, or for each of the values listed for it; the `optional` groups of a
// form may come anywhere after its command, and the last word of one that `repeats`
// any number of times.
export default {
  "values": {
    "<state>": ["working", "waiting", "done"],
    "<setting>": ["all", "questions", "off"],
    "<mode>": ["ask", "terminal", "here"],
    "<order>": ["tabs", "waiting", "oldest", "newest"],
    "<side>": ["right", "down", "left", "up"],
    "<session>": "0a1b2c3d-0000-4000-8000-000000000001",
    "<path>": "/work/api",
    "<text>": "fix the login test",
    "<name>": "api",
    "<seconds>": "3"
  },
  "forms": [
    { "argv": ["hook", "session-start"] },
    { "argv": ["hook", "stop"] },
    { "argv": ["hook", "session-end"] },
    { "argv": ["route", "<path>"] },
    { "argv": ["roots", "<path>"], "repeats": true },
    { "argv": ["address", "<session>"] },
    {
      "argv": [
        "signal", "<state>", "--session", "<session>", "--notify", "<setting>",
        "--auto-switch", "<setting>", "--delay", "<seconds>", "--order", "<order>",
        "--hand-over", "<mode>"
      ],
      "optional": [["--bell"], ["--unless-focused"]]
    },
    { "argv": ["auto-name"] },
    { "argv": ["open-tab", "<path>", "--agent", "codex", "--prompt=<text>"] },
    { "argv": ["start-turn", "<session>", "--prompt=<text>"] },
    { "argv": ["open-tab", "<path>", "--prompt=<text>", "--handed-over-by=<session>"], "optional": [["--parent-in-name"]] },
    { "argv": ["open-tab", "<path>", "--run=<text>"], "optional": [["--name=<name>"]] },
    { "argv": ["split", "<side>", "<path>", "--run=<text>"], "optional": [["--name=<name>"]] },
    { "argv": ["focus", "<session>"] },
    { "argv": ["waiting", "where"] },
    {
      "argv": [
        "waiting", "start", "--order", "<order>",
        "--session", "<session>", "--notify", "<setting>",
        "--auto-switch", "<setting>", "--delay", "<seconds>", "--hand-over", "<mode>"
      ]
    },
    { "argv": ["waiting", "to", "<session>", "--from", "<session>"], "optional": [["--pause"], ["--answer"]] },
    { "argv": ["waiting", "id", "<session>"] },
    { "argv": ["waiting", "cancel", "<text>"] },
    { "argv": ["waiting", "resume"] }
  ]
}
