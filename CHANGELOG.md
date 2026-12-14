# CHANGELOG

<!-- version list -->

## v0.16.0 (2026-12-14)

### Bug Fixes

- A claude started in a named tab or pane takes its name as it starts
  ([`235d42c`](https://github.com/Toilal/cc-tty/commit/235d42c3c9e21c7c4e9b3a6a200ce0c8e17116d9))

- A report's pid links no session whose start is unknown
  ([`9fa6acc`](https://github.com/Toilal/cc-tty/commit/9fa6acc98c95047186b79b7ee184b7fd7273a565))

- A session waiting for you leaves the questions waiting once you go to it, answered or not
  ([`bc5c138`](https://github.com/Toilal/cc-tty/commit/bc5c138ff055c82968ac6d3f250fe75fb028dc87))

- An answer read as waiting on you rings no bell in the terminal you are on
  ([`3fc3c72`](https://github.com/Toilal/cc-tty/commit/3fc3c725d4098e73f21506531b2ab7a27f056e6e))

- Run_in_terminal keeps Claude Code's allow, so an organization's security plugin no longer asks on
  every call
  ([`23dbf24`](https://github.com/Toilal/cc-tty/commit/23dbf2482ef2dfe40fd8a26c94a45a6e3a3b2a11))

- Run_in_terminal no longer asks before every command in auto mode
  ([`fb5cc43`](https://github.com/Toilal/cc-tty/commit/fb5cc43341c3159ebdca01dacbf6acbe6473e09b))

- The Remote Control name is passed as one argument, so a name starting with a dash starts the
  session
  ([`b483dad`](https://github.com/Toilal/cc-tty/commit/b483dad4f4834285ab8ec674de521dc00b39d0cd))

### Features

- A Claude tab opened from a session with Remote Control on starts with Remote Control on
  ([`8ad9901`](https://github.com/Toilal/cc-tty/commit/8ad99016c95f438435238d2de83b4f858bba6e5e))

- A finished turn whose answer leaves something to you waits for you as a question does
  ([`03674ee`](https://github.com/Toilal/cc-tty/commit/03674ee1926f1f413b58cb2a8e50497324eb4a4e))

- A finished turn's answer is read as the turn ends, classify_answers_delay at 0 by default
  ([`a46f0a5`](https://github.com/Toilal/cc-tty/commit/a46f0a5467ad893061d7bc4a3e6d86d9f68f2bfb))

- A tab a hand-over opens is named after the session handing it over and its repository
  ([`32facd0`](https://github.com/Toilal/cc-tty/commit/32facd0a93119f07cfc9d2d443fdce4c00de541f))

- Send to an open tab offers first the session already working on a task with this one
  ([`832b120`](https://github.com/Toilal/cc-tty/commit/832b1209e9da6d88b3f5b734756be41758a63dad))


## v0.15.1 (2026-12-09)

### Bug Fixes

- The account probe of a new tab no longer stops the session that opens it
  ([`97c691b`](https://github.com/Toilal/cc-tty/commit/97c691bcdc49f67bbef1d4adee1125c0a0aa5685))


## v0.15.0 (2026-12-08)

### Bug Fixes

- Run_in_terminal asks where a command it does not know to need a terminal runs
  ([`0b056ae`](https://github.com/Toilal/cc-tty/commit/0b056ae941cbfe82b3880b088cc7c1c4e360c593))

### Features

- An interactive claude is a command the Bash guard offers a pane or a tab
  ([`b3d819a`](https://github.com/Toilal/cc-tty/commit/b3d819a3398f0b174f091f16fe3aa0b830e1d3b7))


## v0.14.2 (2026-12-07)

### Bug Fixes

- Claude started in a command tab cc-tty opened takes the tab's name
  ([`3e47f9e`](https://github.com/Toilal/cc-tty/commit/3e47f9ec279319d650b2f3587107a3d63b8a398e))


## v0.14.1 (2026-12-07)

### Bug Fixes

- A new session is named even when another plugin keeps classic.SessionStart from cc-tty
  ([`2fb9932`](https://github.com/Toilal/cc-tty/commit/2fb993255111f36e2ebfa81687bb1ed1646f75ca))


## v0.14.0 (2026-12-07)

### Bug Fixes

- A command tab runs on the account a new Claude session there would, not the terminal's default
  ([`af78540`](https://github.com/Toilal/cc-tty/commit/af785406ff18ea4b1d132e78cae9a9afae65897d))

### Features

- Restore --closed reopens a session left with /exit, Ctrl+D or a logout, as a closed tab can end it
  ([`51ac3e6`](https://github.com/Toilal/cc-tty/commit/51ac3e6dbf02882bc070954e638d29a10027f688))


## v0.13.0 (2026-12-07)

### Features

- Doctor compares the cc-tty on the PATH to the plugin's version
  ([`9cd3a1a`](https://github.com/Toilal/cc-tty/commit/9cd3a1acfa2e2e4a65e8ffdbfa47ced1f0319003))


## v0.12.0 (2026-12-07)

### Bug Fixes

- A stopped command's tab keeps its name
  ([`cff7180`](https://github.com/Toilal/cc-tty/commit/cff71807b5350ad1195d011d4615ad7b829a1e48))

### Features

- Rename to cc-tty, the terminal driven through backends, Ghostty the reference
  ([`1aca30c`](https://github.com/Toilal/cc-tty/commit/1aca30c5e83d7ef369bf7fc7ed6b830ccd4ae9bb))

- The session-start hook sets the terminal up, split needs no setup by hand
  ([`f540102`](https://github.com/Toilal/cc-tty/commit/f5401029d1508589b077a56bbd66472bf9d4526b))


## v0.11.2 (2026-12-07)

### Bug Fixes

- A Claude session sees no prompt or reply of another account's sessions
  ([`9d5c5b2`](https://github.com/Toilal/cc-ghostty/commit/9d5c5b2476d23c74c94c87c866e2c79d2e8668f1))

- Only a plugin run from a checkout reloads at a file's request
  ([`ee3906f`](https://github.com/Toilal/cc-ghostty/commit/ee3906fd462735531ba07b54229ba48c319a53de))

- Tell a resumed session from Claude Code's start, not from its messages
  ([`ce16734`](https://github.com/Toilal/cc-ghostty/commit/ce167348852a08ad09becd7875ba237a3d0960a1))

- The mod reads the prompt box once as it loads, never polling it
  ([`c4cadf5`](https://github.com/Toilal/cc-ghostty/commit/c4cadf5878668cefdf42aad9d5b85af62b453f0f))

- The tool descriptions tie their use to the user's choice
  ([`c2206bc`](https://github.com/Toilal/cc-ghostty/commit/c2206bc9b4975e0b431a0b459c32cae3422f2e96))


## v0.11.1 (2026-12-06)

### Bug Fixes

- A command or a name starting with a dash opens its pane or tab
  ([`fca156d`](https://github.com/Toilal/cc-ghostty/commit/fca156d8430e69a64de6fea5e01c159b8655b31b))

- A failure in the Bash run hook never runs the command run_in_terminal checks
  ([`0dbe7fa`](https://github.com/Toilal/cc-ghostty/commit/0dbe7fa97641cbbfdce5951cf497ac589b582f08))

- Reach another account's session only through a socket of the user's own
  ([`0fa7bb6`](https://github.com/Toilal/cc-ghostty/commit/0fa7bb6e3e710a14b9ff2287f18a01cff67ac664))

- The hand-over question shows the whole task
  ([`a45898a`](https://github.com/Toilal/cc-ghostty/commit/a45898a92b18b8ed8a967dd91654ca282565b51e))

- **linux**: A pane runs its command under fish and other shells not like sh
  ([`6041842`](https://github.com/Toilal/cc-ghostty/commit/604184204a94266fa9b862fe73c347ce503ee86d))

- **linux**: Close a tab with SIGHUP, as closing it yourself would
  ([`3dad077`](https://github.com/Toilal/cc-ghostty/commit/3dad077bf79320e21a7f817c0182076e6d13b47c))

- **macos**: Read a process's environment past its command line
  ([`81e2eac`](https://github.com/Toilal/cc-ghostty/commit/81e2eac97646c1d643659394efc0b2c648474e9a))


## v0.11.0 (2026-12-06)

### Features

- A privacy policy, the directory listing's fields and a Try it section
  ([`a7e12ed`](https://github.com/Toilal/cc-ghostty/commit/a7e12ed89fc38a1023ba2100d24953b1773b0bc9))


## v0.10.0 (2026-12-06)

### Features

- Install only the plugin's folder, not the whole repository
  ([`d6fdb9a`](https://github.com/Toilal/cc-ghostty/commit/d6fdb9a029eea5428d68eb97ccbe5444ae2427fc))


## v0.9.0 (2026-12-06)

### Bug Fixes

- Doctor, split and waiting --help say what the code and the docs say
  ([`b9ba2b4`](https://github.com/Toilal/cc-ghostty/commit/b9ba2b4e5ed6bcb46baff09f1cadd1d6d7b1a40f))

- **attention**: Leave automatic switches off for a session whose auto_switch is unset or unknown
  ([`56c7d3d`](https://github.com/Toilal/cc-ghostty/commit/56c7d3dd34c5756ede8dfafcd64f976716d36e45))

- **band**: The hint band keeps to the width the footer leaves it
  ([`43c536f`](https://github.com/Toilal/cc-ghostty/commit/43c536fc8294ae85d251f205cf0b85701f118e61))

- **band**: The walking keys are left alone while no band shows
  ([`f96cd37`](https://github.com/Toilal/cc-ghostty/commit/f96cd370566c3c81ded08ea960226ecf1b869d32))

- **cli**: A process cc-ghostty starts itself never imports from the current directory
  ([`b4ba304`](https://github.com/Toilal/cc-ghostty/commit/b4ba304ef8cbbf253d540cda6245488011c460c7))

- **cli**: Go through the queue with next, one session a call
  ([`f613217`](https://github.com/Toilal/cc-ghostty/commit/f613217ee1900156994fc2fd8ec6cb1eae44c1a3))

- **dbus**: Find the session bus at $XDG_RUNTIME_DIR/bus without DBUS_SESSION_BUS_ADDRESS
  ([`14d7040`](https://github.com/Toilal/cc-ghostty/commit/14d7040728ef2a90b418897b69907aa5d07a0ca5))

- **ghostty**: The CLI and the mod tell a session in Ghostty by one rule
  ([`ed386b6`](https://github.com/Toilal/cc-ghostty/commit/ed386b6f305d71ac4979e13c4cfa8eccb54453cb))

- **layout**: Recognise a session whose name starts with a non-word character
  ([`373a323`](https://github.com/Toilal/cc-ghostty/commit/373a323aba5caba2e1fb94f72c4b36ac2dc6d627))

- **linux**: Open tabs in the caller's window by its surface id, and fill a new window without
  taking the focus
  ([`4a50fce`](https://github.com/Toilal/cc-ghostty/commit/4a50fcea916e69bcd915ba3e1df800d5227ea8bb))

- **linux**: Tell when the accessibility bus's socket is gone, and what brings it back
  ([`fc5a05a`](https://github.com/Toilal/cc-ghostty/commit/fc5a05acdccd53c413c5a89c3ecfbfaa61678380))

- **list**: Cut the last prompt and reply of --json as --summary does
  ([`296a189`](https://github.com/Toilal/cc-ghostty/commit/296a189c7f6c4186e4e8ec6ada867df8ebd54ccb))

- **macos**: A session outside Ghostty still splits the focused terminal
  ([`80fed6a`](https://github.com/Toilal/cc-ghostty/commit/80fed6a1cc351703ce6409c8a501a3da4524b493))

- **macos**: End a command with one line when AppleScript fails
  ([`7ae28b2`](https://github.com/Toilal/cc-ghostty/commit/7ae28b2e540b9253724e84ac49889789bb1afacc))

- **macos**: List a new tab's terminal before its shell reports its directory
  ([`cde9495`](https://github.com/Toilal/cc-ghostty/commit/cde94957d03602b68d8553f3ec8d2fbae1648f66))

- **macos**: Refuse a split whose terminal is not found
  ([`dc71da2`](https://github.com/Toilal/cc-ghostty/commit/dc71da2fd0dea3ba420451a2ae7130dfad40f85a))

- **mod**: A new tab that fails to open refuses the call that was handed over
  ([`7b7ab65`](https://github.com/Toilal/cc-ghostty/commit/7b7ab65fcfac88ff7e6dcc2ce7b38291f64a51e0))

- **mod**: A question raised on run_in_terminal itself is not replaced by Bash's verdict
  ([`a4d77f0`](https://github.com/Toilal/cc-ghostty/commit/a4d77f022947c949e668056a818461c09de7bfcc))

- **mod**: A run_in_terminal command meets the PreToolUse hooks set on Bash
  ([`b3385ac`](https://github.com/Toilal/cc-ghostty/commit/b3385ac6e706dc77258811ccdd3ecbee6219936e))

- **mod**: A test run with --watch=false is not offered a pane
  ([`3b8fec6`](https://github.com/Toilal/cc-ghostty/commit/3b8fec6eb9214cb475b99b03073f59eab0f65f7b))

- **mod**: An answer typed in the user's own words is no consent
  ([`d169ff0`](https://github.com/Toilal/cc-ghostty/commit/d169ff067924c226b00a3ec3248afc84c8e2ace6))

- **mod**: Give run_in_terminal's check call a result Claude Code accepts as Bash's
  ([`91a94ec`](https://github.com/Toilal/cc-ghostty/commit/91a94ec8754d9a3b68385f8461434b053162b0ba))

- **mod**: Hand a task over to, and report back to, a session of another Claude account
  ([`4ae154d`](https://github.com/Toilal/cc-ghostty/commit/4ae154d9631817a994ddf1afdbff537bc40aed8b))

- **mod**: Leave gh's waits and background commands to Bash, unasked
  ([`24304f7`](https://github.com/Toilal/cc-ghostty/commit/24304f784d68b701c4f4471a6ab9137a595d62f7))

- **mod**: Read a handed-over task out of the envelope Claude Code delivers it in
  ([`cbcfdcb`](https://github.com/Toilal/cc-ghostty/commit/cbcfdcb907b5588dd37809a4134d8ee150c79b08))

- **mod**: Report_back delivers only to a session whose task the plugin sent
  ([`7fb169a`](https://github.com/Toilal/cc-ghostty/commit/7fb169ac075d00a12ae458cf6478cd6fa1df1f93))

- **mod**: Run_in_terminal's directory is part of the permission decision
  ([`b9bdead`](https://github.com/Toilal/cc-ghostty/commit/b9bdeadd4234184685d1027a780ef4314d10ce43))

- **mod**: The cross-repository guard asks about each repository a command changes
  ([`f774ca6`](https://github.com/Toilal/cc-ghostty/commit/f774ca6a296c7d67bb617cff5d018f57b7e7e049))

- **mod**: The cross-repository guard reads a command behind its wrappers
  ([`fd61a70`](https://github.com/Toilal/cc-ghostty/commit/fd61a70cc19684af6b06d395ac9d0be73edeb8eb))

- **mod**: The hand-over question shows the task that is sent
  ([`9a74a81`](https://github.com/Toilal/cc-ghostty/commit/9a74a81f7513dd96622f1a55f538426255a70a09))

- **mod**: Uv's short options take their value before the command
  ([`0b337bb`](https://github.com/Toilal/cc-ghostty/commit/0b337bbc17e5a3c1aee2d05c4f86ea5ee780cbee))

- **procs**: On macOS a process is recognised whatever the time zone it is asked in
  ([`1289d56`](https://github.com/Toilal/cc-ghostty/commit/1289d56101eda53973b5aa6d7af4dedffd6f8ecc))

- **repos**: The worktrees of a bare repository count as one repository
  ([`2c6bd4b`](https://github.com/Toilal/cc-ghostty/commit/2c6bd4bea12a38328a0bd73d5232c2363aa9ed9b))

- **restore**: A conversation back from the background is restored as itself
  ([`f0b6a66`](https://github.com/Toilal/cc-ghostty/commit/f0b6a663cde62d4b81e63894af076131d3b20d83))

- **restore**: A conversation left with /resume is not restored
  ([`b51bdaf`](https://github.com/Toilal/cc-ghostty/commit/b51bdafa4c0edfc0f78332a1bbfbb06c46db4a28))

- **restore**: A tab whose session went on elsewhere is not restored as it was
  ([`c222f77`](https://github.com/Toilal/cc-ghostty/commit/c222f77b4e2d385e9e66a18fd162f58edcc6e10d))

- **restore**: Sessions a hard crash took down are one batch
  ([`fcebc7b`](https://github.com/Toilal/cc-ghostty/commit/fcebc7b522dcbe720b0de2b770d6408ea055eb91))

- **restore**: The first dating pass dates what it finds gone at its last activity, not at the boot
  ([`47bd766`](https://github.com/Toilal/cc-ghostty/commit/47bd766dbed43cfbd4f938cd0214462d84a729fc))

- **restore**: Two restores close together reopen each session once
  ([`2b21a4e`](https://github.com/Toilal/cc-ghostty/commit/2b21a4eb94bc5cde8de866034a1f9e19cc2afcee))

- **runs**: A login shell that is not sh-like hands a tab's command line to sh
  ([`5567d25`](https://github.com/Toilal/cc-ghostty/commit/5567d256ee635521f928c266ff5ffad34441f3bb))

- **runs**: A tab follows its own interactive session, not one that session runs
  ([`a51d06d`](https://github.com/Toilal/cc-ghostty/commit/a51d06dbf3d9cf327dacac59f3a944d1490e35b1))

- **runs**: A tab's name loses its control characters before it titles the tab
  ([`b59d13e`](https://github.com/Toilal/cc-ghostty/commit/b59d13e30920875cf8bdaa9ffc35d167bbd5ef92))

- **runs**: A tab's record drops its first prompt once its session has taken it
  ([`956e1b9`](https://github.com/Toilal/cc-ghostty/commit/956e1b97d645ec99f719c2415f34a81e03fd02b9))

- **skills**: Pre-approve only cc-ghostty lines that open or close nothing
  ([`8f8ea08`](https://github.com/Toilal/cc-ghostty/commit/8f8ea0857973de7c6968ece25706cdadfe2912db))

- **skills**: Show command lines the CLI takes and messages it prints
  ([`3d7cd17`](https://github.com/Toilal/cc-ghostty/commit/3d7cd178cb553d5d35b7e084633ce3d63c47f9bc))

- **split**: Fail on Linux when no pane ran the command
  ([`6a7c80c`](https://github.com/Toilal/cc-ghostty/commit/6a7c80c765c68641eb73bc74fc12a5423bb91b65))

- **state**: A record keeps the fields a later version stored in it
  ([`04dc9e4`](https://github.com/Toilal/cc-ghostty/commit/04dc9e4cfb932ebb09d42303b17bf7fee7be053e))

- **state**: A state file that is not valid UTF-8, or a file of Claude's that holds no object, is
  skipped
  ([`f21c4d2`](https://github.com/Toilal/cc-ghostty/commit/f21c4d23cc43b88bbca7f33859f724c097c3fa74))

- **state**: An id that is no file name names no session, tab or state record
  ([`4728f95`](https://github.com/Toilal/cc-ghostty/commit/4728f956423226d9ba6681415712e3aec3d26eec))

- **state**: The launcher, restore and the config-dir index change their files under the state lock
  ([`6b25c3c`](https://github.com/Toilal/cc-ghostty/commit/6b25c3c89f9b5b0db9e990b3d49c5ee992cb0e2a))

- **state**: The state directory and its files are for their owner only, whatever the umask
  ([`66b724d`](https://github.com/Toilal/cc-ghostty/commit/66b724d2c9046cc7838696a4a1075b49f4c2ff0e))

- **watcher**: A session's options reach the watcher as its mod loads
  ([`36ada7d`](https://github.com/Toilal/cc-ghostty/commit/36ada7db379e117ee3a8f2f96ff987c0df0c91ce))

- **watcher**: A walk by hand pauses the switches for 10 minutes
  ([`7665bad`](https://github.com/Toilal/cc-ghostty/commit/7665bad815460f99f60479c57c8b092b5ba50b5d))

- **watcher**: An earlier watcher is told by the end of its command line, not by a mention of it
  ([`cf7410a`](https://github.com/Toilal/cc-ghostty/commit/cf7410adff5a08327f756e53542954ade7fa75cc))

- **watcher**: Clear a stale countdown, keep the log bounded, time the idle read
  ([`3d3fedd`](https://github.com/Toilal/cc-ghostty/commit/3d3fedd3148bcb969aab9facf4583dd42b8e5891))

- **watcher**: Replace the running watcher after a plugin update
  ([`37e4637`](https://github.com/Toilal/cc-ghostty/commit/37e4637a1ef24f3f64b2789ce85daa803d9e4d22))

- **watcher**: Start fewer processes on macOS
  ([`7298158`](https://github.com/Toilal/cc-ghostty/commit/7298158d355566c53ed2971022d01024f307449a))

- **watcher**: Wait for the keys to rest before moving on from an answered question
  ([`5614018`](https://github.com/Toilal/cc-ghostty/commit/56140180a7e686ad7a3d8bebe60ca49d4f0627e7))

### Features

- **cli**: Leave the plugin's own commands out of --help
  ([`979ab5e`](https://github.com/Toilal/cc-ghostty/commit/979ab5ec1bed14e5e922c7a708a008ae6249c60f))

- **doctor**: Tell how many sessions matched a tab
  ([`d322d54`](https://github.com/Toilal/cc-ghostty/commit/d322d540107b5b08da3e117910c46a26b2a6f8cb))


## v0.8.0 (2026-12-05)

### Bug Fixes

- **cli**: Open-tab, open-tabs and split fail when Ghostty cannot be driven
  ([`684dc67`](https://github.com/Toilal/cc-ghostty/commit/684dc67dc22b9e57bc5547e7682dcd4e2d62f95d))

- **cli**: Start claude with its prompt after --
  ([`59003f5`](https://github.com/Toilal/cc-ghostty/commit/59003f50566ff76ff69c5f2a51771b5136cf4995))

- **ghostty**: Bound every Ghostty call on Linux, and survive a killed split
  ([`eb72d1b`](https://github.com/Toilal/cc-ghostty/commit/eb72d1ba0f6b62196ed64340796f23204eabc4fc))

- **ghostty**: Leave a Ghostty that is not running closed on macOS
  ([`4fea6f6`](https://github.com/Toilal/cc-ghostty/commit/4fea6f60abb27875aca7b239b348628888cd9233))

- **ghostty**: Open a plan's tabs in order, bringing the caller back before the first only
  ([`c71e962`](https://github.com/Toilal/cc-ghostty/commit/c71e962a3cdb13fa63cab52b41bdf5e8f13d877a))

- **hand-over**: Report a task an open tab did not get, and ask again
  ([`b7c0c3e`](https://github.com/Toilal/cc-ghostty/commit/b7c0c3e2e9e1f0dcb31908b1a8e11a3bb002833a))

- **linux**: Every tab of a new window, asked of its tab bar
  ([`dee94b7`](https://github.com/Toilal/cc-ghostty/commit/dee94b7105949f7d8ecee3af7527e73fb4df4a24))

- **mod**: Ask about the places a Bash command writes, with their paths resolved
  ([`3c69ea5`](https://github.com/Toilal/cc-ghostty/commit/3c69ea5f411abfe70381ea64c480339f43a48d7b))

- **mod**: Bound the CLI calls by what they do, retry a failed root, route a directory once
  ([`8f415e1`](https://github.com/Toilal/cc-ghostty/commit/8f415e18079f20426a12ac80bae3c9001bab1daf))

- **mod**: Commands for a pane or a tab meet Claude Code's permissions
  ([`8d1fe34`](https://github.com/Toilal/cc-ghostty/commit/8d1fe34d8328d0c18cd576c3aa8306f24e005544))

- **mod**: Record a session's states one signal process at a time
  ([`f8dd6f0`](https://github.com/Toilal/cc-ghostty/commit/f8dd6f0b59d72838ff60d9d37c303c5ec819c856))

- **mod**: The Bash guard reads each command for those that keep running
  ([`2cea498`](https://github.com/Toilal/cc-ghostty/commit/2cea498b6db13db7d2079dbb3c6fbac4c2f78179))

- **procs**: Take an unreadable ps table for a failed one, not for every process dead
  ([`7f4a56e`](https://github.com/Toilal/cc-ghostty/commit/7f4a56e62df30bda221fa9151b7ca0267de455e0))

- **restore**: Reopen each tab once, on the conversation Claude moved to the background
  ([`3bae620`](https://github.com/Toilal/cc-ghostty/commit/3bae6203f4eb73b02c94678d913711ed378a0786))

- **skills**: Shorter descriptions, window folded into tab, current band text
  ([`00a7cb2`](https://github.com/Toilal/cc-ghostty/commit/00a7cb2da7904eaf9b36eb422bd6aecf8e762653))

- **watcher**: Mark visited only the state the watcher saw
  ([`14e5e99`](https://github.com/Toilal/cc-ghostty/commit/14e5e9962f04d763594db30d249f325542b69a58))

- **watcher**: Survive a failing tick, and stop asking for an idle time the desktop cannot tell
  ([`3672dc6`](https://github.com/Toilal/cc-ghostty/commit/3672dc6513a64f6ee01269eb2283405531f03edf))

### Features

- **band**: At the end of the prompt's footer by default, and only once another session is open
  ([`19fa752`](https://github.com/Toilal/cc-ghostty/commit/19fa7521aba81960aadc275f23cf32006ce4d5ba))

- **band**: Its keys with a modifier walk it even with a draft in the prompt box
  ([`0ad8fb9`](https://github.com/Toilal/cc-ghostty/commit/0ad8fb9e1594985b65628153f472a1cc78ba04b4))

- **band**: Offer the session at work even when it is the only one, from another session
  ([`54ed1b3`](https://github.com/Toilal/cc-ghostty/commit/54ed1b3854e1a64e527130856e875631841f63aa))

- **doctor**: Catch the failures users actually hit
  ([`3f999a6`](https://github.com/Toilal/cc-ghostty/commit/3f999a6d81ed2580124e669249a24ce7772a08a3))

- **doctor**: Mask home paths, emails and terminal titles by default
  ([`be6e34b`](https://github.com/Toilal/cc-ghostty/commit/be6e34b6ae41bbe8faabb668b960850d49610504))

- **hand-over**: Report_back delivers only to sessions that handed a task over
  ([`b675030`](https://github.com/Toilal/cc-ghostty/commit/b67503054f243835748296e63f660fd1a92737e3))

- **mod**: Options to turn off the cross-repository question and automatic naming
  ([`392a63f`](https://github.com/Toilal/cc-ghostty/commit/392a63f0b4dde451c009253969e16397deff6906))

- **restore**: Choose sessions by name or repository
  ([`ed05d39`](https://github.com/Toilal/cc-ghostty/commit/ed05d39faf8f4855f74fd8963f25d4ce753c2e22))

- **state**: One helper for the state files, atomic and locked
  ([`d402233`](https://github.com/Toilal/cc-ghostty/commit/d4022332fc55cc82aa319ba67348d4aeef0bf2d6))

### Performance Improvements

- A watcher and a mod that cost next to nothing while sessions run
  ([`a04052e`](https://github.com/Toilal/cc-ghostty/commit/a04052e86cb1f6f78b5c0bbcddbe91ac29edb1c9))

- **linux**: Read Ghostty's tabs over the accessibility bus, and let the watcher snapshot them
  ([`c9eef3e`](https://github.com/Toilal/cc-ghostty/commit/c9eef3e3afc4b00f135790d874497270a66af1b0))

- **procs**: One ps per process on macOS, one table per poll, stale entries told apart
  ([`6bedc2f`](https://github.com/Toilal/cc-ghostty/commit/6bedc2f7b966948cfe44e0a9553f7967216c7e39))

- **registry**: Index the config dirs of the records, read at each state change
  ([`e828de7`](https://github.com/Toilal/cc-ghostty/commit/e828de7bcfe52c65d54291d2ac37eb1636d45a43))

- **restore**: Read no transcript of a session older than --since
  ([`9944da2`](https://github.com/Toilal/cc-ghostty/commit/9944da2cb17816e34c13609b7e9fd254ba171071))

- **state**: Try a held state lock again every 10 ms
  ([`2620d51`](https://github.com/Toilal/cc-ghostty/commit/2620d5159b4b612f4a72fc233c69197cf59f9605))


## v0.7.0 (2026-12-04)

### Bug Fixes

- **ghostty**: Open a tab in the window of the session asking for it, not the focused one
  ([`7444e64`](https://github.com/Toilal/cc-ghostty/commit/7444e645a26c237dc9941e0e2690e6009b742d0b))

### Features

- **runs**: Leave a stopped command in its tab's shell history, to run it again
  ([`3acc233`](https://github.com/Toilal/cc-ghostty/commit/3acc2336711fe68754f9b29f4e5555338b36fa37))

- **waiting**: Cycle through the busy sessions with ↓ or 1, counted on the band
  ([`31d983d`](https://github.com/Toilal/cc-ghostty/commit/31d983d97e1e981b450d0d5d91f38bf1882e4863))

- **waiting**: Draw the band as plainly as its hint: no brackets, the same colors
  ([`12a4129`](https://github.com/Toilal/cc-ghostty/commit/12a412957ba67e268698bfc28194e9e5858c83e3))

- **waiting**: Order the band as Ghostty's tabs, and go answer the questions with 0
  ([`4bb3b8a`](https://github.com/Toilal/cc-ghostty/commit/4bb3b8afa6a837ae8cf2038fae7fd25dd6050f41))

- **waiting**: Pick the keys that walk the band, and name them on it
  ([`f1ce774`](https://github.com/Toilal/cc-ghostty/commit/f1ce77434fa2ea11ece55fb147ecdd3822255c64))

- **waiting**: Walk the sessions in Ghostty from a band, with optional automatic switches
  ([`efc1c63`](https://github.com/Toilal/cc-ghostty/commit/efc1c63d6cb1dc618e82e68a8cb468ebb570c51f))


## v0.6.0 (2026-12-04)

### Features

- **attention**: Ring a session's tab when it waits for you
  ([`6c4464c`](https://github.com/Toilal/cc-ghostty/commit/6c4464c03970edc022cd57edf9694fa12a7e15b1))


## v0.5.2 (2026-12-04)

### Bug Fixes

- **hand-over**: Ask only when a command changes another repository
  ([`718ae0c`](https://github.com/Toilal/cc-ghostty/commit/718ae0c2aad8575711bce9a434153805fe0fa0de))

- **mod**: Tell Claude when to use the tools in their descriptions
  ([`69ba0e4`](https://github.com/Toilal/cc-ghostty/commit/69ba0e4bb459ccf37b5cf4eb3b07e2708ba8b1f3))

- **tabs**: Start new sessions on the account a new terminal there would pick
  ([`8521203`](https://github.com/Toilal/cc-ghostty/commit/852120386a626b9cb72ffa878cb7ac2a347654b7))


## v0.5.1 (2026-12-03)

### Bug Fixes

- **hand-over**: Leave repositories in a temporary directory to the session
  ([`395c233`](https://github.com/Toilal/cc-ghostty/commit/395c2331c5b0f131da15400b8a20dd95654feabf))


## v0.5.0 (2026-12-03)

### Bug Fixes

- **hand-over**: Let a request for another tab win over "Keep working here"
  ([`8882816`](https://github.com/Toilal/cc-ghostty/commit/888281687bb4228504d01230dd22442a27533168))

### Features

- Run on Python 3.9, the python3 macOS ships
  ([`08adaeb`](https://github.com/Toilal/cc-ghostty/commit/08adaeb8f72ea69fa43880906a0399102f9215c9))

- **hand-over**: Remember "Keep working here" per repository for an hour
  ([`994e811`](https://github.com/Toilal/cc-ghostty/commit/994e8113db5b0a7c0b13aac3982a85b2b423a3e4))

- **hand-over**: The session that gets a task keeps the one that handed it over posted
  ([`252acc0`](https://github.com/Toilal/cc-ghostty/commit/252acc0aefe14456a7252c256495943ad8c69bdc))


## v0.4.0 (2026-12-03)

### Bug Fixes

- Leave the name of resumed sessions and of sessions in tabs cc-ghostty opened
  ([`cb682a8`](https://github.com/Toilal/cc-ghostty/commit/cb682a871c213c2147af1fc4937c335c1563434f))

### Features

- **restore**: Fill the window it runs from when that window holds only its tab
  ([`8e4a680`](https://github.com/Toilal/cc-ghostty/commit/8e4a6808c3a7b047d80173f0ed58c6bb7e88d23b))


## v0.3.2 (2026-12-03)

### Bug Fixes

- Let a prompt or a question through when the mod fails on it
  ([`5ef0bec`](https://github.com/Toilal/cc-ghostty/commit/5ef0bec0af4f5963aabc65b29cffa1d4f9403890))


## v0.3.1 (2026-12-03)

### Bug Fixes

- Give the plugin an icon, drawn by demo/icon/build.py
  ([`8bbbb66`](https://github.com/Toilal/cc-ghostty/commit/8bbbb66fbac8193365af4614a58f27f4507e24a7))


## v0.3.0 (2026-12-03)

### Bug Fixes

- Wait for a slow pane or tab instead of reporting it failed
  ([`1cc4159`](https://github.com/Toilal/cc-ghostty/commit/1cc4159c345215a92c353460ffc139ccd52634e7))

### Features

- Run a command where the request says, over the setting and the question
  ([`eb9a0ce`](https://github.com/Toilal/cc-ghostty/commit/eb9a0ce1c72036415de2a625cbb235ebdc29a782))


## v0.2.1 (2026-12-03)

### Bug Fixes

- Install the plugin over HTTPS, without a GitHub SSH key
  ([`c9e7061`](https://github.com/Toilal/cc-ghostty/commit/c9e70618356b1ced6a5a29d3dab8812c67abe0ca))


## v0.2.0 (2026-12-03)

### Bug Fixes

- Ask through $.ui.ask, which Claude Code requires, and keep each option's description
  ([`c7e10cf`](https://github.com/Toilal/cc-ghostty/commit/c7e10cfb9dbe8a93b2dcdcc48985225b30eb75c8))

- Let Ctrl-C stop a command run in a pane or tab
  ([`9f7507b`](https://github.com/Toilal/cc-ghostty/commit/9f7507b044d59d12496293b118ab39225ce4bd34))

- Offer a pane only for commands run, not for text in quotes
  ([`430d29a`](https://github.com/Toilal/cc-ghostty/commit/430d29a46914f915e395ebbb157314ef53fa66ef))

### Features

- Describe each option, offer what Claude Code does first, and let run_commands answer
  ([`a37bfee`](https://github.com/Toilal/cc-ghostty/commit/a37bfee5626c2d2855271e483b4208a7f68173b8))


## v0.1.0 (2026-12-03)

- Initial Release
