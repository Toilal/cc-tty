import type { On } from 'claude-code'
import { expect, test } from 'claude-code/testing'
import { watched, withClaudeName } from '../../hooks/watched'

/** A command line, and whether it is offered a pane or a tab. */
const ROWS: [string, boolean][] = [
  ['ssh host uptime', false],
  ['tail -f log | grep -m1 ready', false],
  ['npm run dev:build', false],
  ['npm run dev --help', false],
  ['vite --version', false],
  ['docker compose up --wait', false],
  ['docker login --password-stdin', false],
  ['gh auth login --with-token < token', false],
  ['cd web\nnpm run dev', true],
  ['(npm run dev)', true],
  ['if true; then npm run dev; fi', true],
  ['env PORT=3 npm run dev', true],
  ['uv run uvicorn app:app', true],
  ['sudo tail -f /var/log/syslog', true],
  ['npx --yes vite', true],
  ['./node_modules/.bin/vite', true],
  ['tail -n 100 -f x', true],
  ['docker compose -f a.yml up', true],
  ['npm --prefix web run dev', true],
  ['python manage.py runserver', true],
  ['tsc --watch', true],
  ['sudo -Eu deploy npm run dev', true],
  ['env -iC web npm run dev', true],
  ['command -pv npm run dev', false],
  ["echo $'it\\'s'; npm run dev", true],
  ['echo $\'a\\\'; npm run dev \'', false],
  ['npm run "d\\\nev"', true],
  ['make dev', true],
  ['kubectl logs -f pod', true],
  ['docker logs -f web', true],
  ['journalctl -f', true],
  ['npm run dev', true],
  ['cd web && npm run dev', true],
  ['ssh host', true],
  ['vite build', false],
  ['docker compose up -d', false],
  ["grep 'npm run dev' package.json", false],
  ['cat <<EOF\nnpm run dev\nEOF', false],

  ['PORT=3 pnpm dev', true],
  ['yarn start', true],
  ['npm test', false],
  ['docker-compose logs --follow', true],
  ['docker compose logs', false],
  ['tail -F x', true],
  ['tail -n 5 x', false],
  ['python3 -m http.server 8000', true],
  ['python -m pytest', false],
  ['python -c "import http.server"', false],
  ['flask run', true],
  ['rails s', true],
  ['next build', false],
  ['watch -n 1 date', true],
  ['npm login', true],
  ['aws sso login', true],
  ['echo $(npm run dev)', true],
  ['git commit -m "npm run dev"', false],
  ['npm run dev | tee dev.log', true],
  ['kubectl logs -f pod | head -20', false],
  ['jest --watch', true],
  ['$RUNNER dev', false],

  ['ng test --watch=false', false],
  ['npm test -- --watchAll=false', false],
  ['npx vitest run --watch=false', false],
  ['grep -rn -- "--watch" src', false],
  ['jest --watch=true', true],
  ['jest --watchAll', true],

  ['ng test --watch false', false],
  ['jest --watchAll=0', false],
  ['vitest --watch=no', false],
  ['vitest --watch=False', false],
  ['npm test -- --watch', true],
  ['pnpm test -- --watchAll', true],
  ['jest -- --watch', false],
  ['node --watch server.js', true],
  ['tsc -w', true],
  ['tsc --watch false', false],
  ['grep -rn "--watch" src', false],
  ['rg -e --watchAll src', false],
  ['git grep -n -e --watch', false],
  ['echo --watch', false],
  ['git status', false],
  ['gh pr checks 12 --watch', false],
  ['gh pr checks 12 --watch --fail-fast', false],
  ['gh run watch 4242 --exit-status', false],
  ['gh auth login', true],

  ['timeout 30 npm run dev', false],
  ['timeout -s INT 30 tail -f log', false],
  ['timeout 30 jest --watch', false],
  ['nice npm run dev', true],
  ['nice -n 10 npm run dev', true],
  ['stdbuf -oL tail -f log', true],
  ['stdbuf -o L tail -f log', true],
  ['sudo -u deploy tail -f log', true],
  ['env -C web npm run dev', true],
  ['env -u NODE_ENV PORT=3 npm run dev', true],
  ['PORT=$PORT npm run dev', true],
  ['command nodemon', true],
  ['command -v nodemon', false],
  ['cat hosts | xargs -n 1 ssh', false],
  ['ls *.log | xargs tail -f', true],
  ['uv run --with rich uvicorn app:app', true],
  ['uv run -w rich uvicorn app:app', true],
  ['uv --directory api run uvicorn app:app', true],
  ['uvx --from uvicorn uvicorn app:app', true],
  ['uv run pytest', false],
  ['uv sync', false],
  ['poetry run flask run', true],
  ['pnpm exec vite', true],
  ['pnpm -C web exec vite build', false],
  ['bunx --bun vite', true],

  ['echo "$(date)"', false],
  ['echo "$(npm run dev)"', true],
  ['echo "`npm run dev`"', true],
  ['echo `tail -f log`', true],
  ['echo "$(echo "$(tail -f log)")"', true],
  ['echo "\\$(npm run dev)" "\\`tail -f log\\`"', false],
  ['git commit -m "$(cat <<\'EOF\'\nfix: "npm run dev" hangs\nEOF\n)"', false],
  ['echo "$(cat <<EOF\nnpm run dev\nEOF\n)"', false],
  ['echo "$(cat <<EOF\n"\nEOF\n)"; npm run dev', true],

  ['claude', true],
  ['claude "fix the login"', true],
  ['claude --name api -c', true],
  ['claude -n doctor', true],
  ['claude attach api', true],
  ['claude -p "summarize"', false],
  ['claude --print "summarize"', false],
  ['claude --bg "fix it"', false],
  ['claude mcp list', false],
  ['claude plugin validate --strict plugin', false],
  ['claude doctor', false],
]

for (const [command, asks] of ROWS) {
  test(`watched(${JSON.stringify(command)}) is ${asks}`, () => {
    expect(watched(command)).toBe(asks)
  })
}

const BROKEN = [
  '(', ')', '$(', '`', '"', "'", '\\', '|', '<<', 'sudo', 'env', 'uv run', 'npx', '${',
  '"$(', '"`', '"${', '"$((', '`\\', '"$(cat <<EOF', '$(`"$(', 'timeout', 'timeout 5', 'nice -n', 'stdbuf -o', 'command -v', 'uv --directory',
  '--watch', 'jest --watch=', 'npm test --', 'constructor --watch',
  '('.repeat(20_000), '$('.repeat(20_000), '"$('.repeat(20_000), 'echo ' + '`'.repeat(20_001),
]

test('never throws', () => {
  for (const command of BROKEN) {
    expect(() => watched(command)).not.toThrow()
  }
})

test('run_commands_never wins over what cc-tty knows', () => {
  expect(watched('ssh host', { also: [], never: ['ssh'] })).toBe(false)
  expect(watched('ssh host; npm run dev', { also: [], never: ['ssh'] })).toBe(true)
})

test('run_commands_also adds commands by their first words, whole', () => {
  const rules = { also: ['just serve'], never: [] }
  expect(watched('just serve --port 3', rules)).toBe(true)
  expect(watched('env PORT=3 just serve', rules)).toBe(true)
  expect(watched('just serve-docs', rules)).toBe(false)
  expect(watched('just', rules)).toBe(false)
})

test('run_commands_never wins over run_commands_also', () => {
  expect(watched('just serve', { also: ['just serve'], never: ['just'] })).toBe(false)
})

const NAMED = [
  ['claude', 'api#3592', "claude --name 'api#3592'"],
  ['claude -w fix-3592 "Reprends le ticket, puis l\'MR"', 'api#3592', "claude --name 'api#3592' -w fix-3592 'Reprends le ticket, puis l'\\''MR'"],
  ['/usr/local/bin/claude --model opus', 'web', '/usr/local/bin/claude --name web --model opus'],
  ["env FOO='a b' claude 'fix it?'", 'web', "env FOO='a b' claude --name web 'fix it?'"],
  ["FOO='a b' claude", 'web', "FOO='a b' claude --name web"],
] as const

for (const [command, name, named] of NAMED) {
  test(`withClaudeName(${JSON.stringify(command)}) names the session as it starts`, () => {
    expect(withClaudeName(command, name)).toBe(named)
  })
}

const LEFT = [
  'claude --name mine', 'claude -n mine', 'claude --name=mine', 'claude -r', 'claude --resume abc', 'claude -c',
  'claude --continue', 'claude --from-pr 12', 'claude --teleport', 'claude -p "say hi"', 'claude --bg "work"',
  'claude mcp list', 'claude attach api', 'claude "$PROMPT"', 'claude $(cat prompt)', 'claude ~/notes', 'claude > log', 'claude | tee log',
  'cd api && claude', 'claude; ls', 'timeout 60 claude', 'npm run dev', 'claude-other', '',
]

for (const command of LEFT) {
  test(`withClaudeName(${JSON.stringify(command)}) leaves the command as it is`, () => {
    expect(withClaudeName(command, 'web')).toBe(command)
  })
}

test('withClaudeName never throws', () => {
  for (const command of BROKEN) {
    expect(() => withClaudeName(command, 'web')).not.toThrow()
  }
})

const ran = { exitCode: 0, stdout: '', stderr: '', isStdoutTruncated: false, isStderrTruncated: false }

/** A session in Ghostty whose Bash calls Claude Code allows: the questions asked
 * where a command should run, each answered "Run it here". */
function session(on: On) {
  const asked: string[] = []
  on('env.get', (_, e) => ({ value: e.name === 'GHOSTTY_SURFACE_ID' ? '1a' : undefined }))
  on('settings.read', () => ({ value: {} }))
  on('session.cwd', () => ({ value: '/work/web' }))
  on('session.root', () => ({ value: '/work/web' }))
  on('session.id', () => ({ value: 's1' }))
  on('tool.check', { tool: 'Bash' }, () => ({ decision: 'allow' as const, rule: 'Bash' }))
  on('tool.run', { tool: 'Bash' }, () => ({ result: 'ran here' }))
  on('process.run', (_, e) =>
    e.argv[2] === 'route' ? { value: { ...ran, stdout: JSON.stringify({ root: '/work/web', sessions: [], temporary: false }) } } : { value: ran },
  )
  on('tool.call', { tool: 'AskUserQuestion' }, (_, e) => {
    const q = (e as unknown as { questions: { question: string }[] }).questions[0]
    if (q === undefined) return { deny: 'no question' }
    asked.push(q.question)
    return { result: { questions: [q], answers: { [q.question]: 'Run it here' } } }
  })
  return asked
}

for (const [command, asks] of ROWS) {
  test(`the Bash guard ${asks ? 'asks' : 'does not ask'} where ${JSON.stringify(command)} runs`, async ($, on) => {
    const asked = session(on)

    const done = await $.tool.call({ tool: 'Bash', command })

    expect(asked).toHaveLength(asks ? 1 : 0)
    expect(done.result).toBe('ran here')
  })
}

test('run_commands_never silences ssh', { options: { run_commands_never: ['ssh'] } }, async ($, on) => {
  const asked = session(on)

  await $.tool.call({ tool: 'Bash', command: 'ssh host' })

  expect(asked).toEqual([])
})

test('run_commands_also asks for its commands only', { options: { run_commands_also: ['just serve'] } }, async ($, on) => {
  const asked = session(on)

  await $.tool.call({ tool: 'Bash', command: 'just serve --port 3' })
  await $.tool.call({ tool: 'Bash', command: 'just serve-docs' })

  expect(asked).toEqual(['Where should `just serve --port 3` run?'])
})

test('a command Claude runs in the background is not asked about', async ($, on) => {
  const asked = session(on)

  const done = await $.tool.call({ tool: 'Bash', command: 'npm run dev', run_in_background: true })

  expect(asked).toEqual([])
  expect(done.result).toBe('ran here')
})

test('a command run here once is not asked about again', async ($, on) => {
  const asked = session(on)

  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })
  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })

  expect(asked).toHaveLength(1)
})

test('run_commands here asks for nothing', { options: { run_commands: 'here', run_commands_also: ['just serve'] } }, async ($, on) => {
  const asked = session(on)

  await $.tool.call({ tool: 'Bash', command: 'npm run dev' })
  await $.tool.call({ tool: 'Bash', command: 'just serve' })

  expect(asked).toEqual([])
})
