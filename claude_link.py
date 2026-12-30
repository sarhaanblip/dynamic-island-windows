"""The Claude Code side of the island: reads hook events and connects/disconnects the hooks. No Qt in here.
The other agents (agents.py) are translated into Claude Code's words first and then use the same functions.

Self-check:  python claude_link.py
"""
import http.client, json, os, re, shutil, sys, tempfile, time
from pathlib import Path

PORT = 47823
SETTINGS = Path.home() / '.claude' / 'settings.json'
QUESTION_TOOLS = {'AskUserQuestion', 'ExitPlanMode'}  # these need a real answer, so they are never Allow / Deny
SHELLS = {'Bash', 'PowerShell'}
CURL = os.path.join(os.environ.get('SystemRoot', r'C:\Windows'), 'System32', 'curl.exe')


# ---------------- hook event -> light + what it is doing ----------------

def base(path):
    return re.split(r'[\\/]', str(path).rstrip('\\/'))[-1]


def server(tool):
    return tool.split('__')[1].replace('_', ' ')


def source(d):
    """The name of a chat inside the island."""
    who, sid = d.get('agent', 'claude'), str(d.get('session_id') or 'x')
    return f'{who}:{sid[:8] if who == "claude" else sid[-8:]}'  # others start their ids with the time, so only the end differs


def doing(tool, inp):
    """Short words for what an agent is doing right now."""
    f = next((inp[k] for k in ('file_path', 'notebook_path', 'path', 'Path', 'TargetFile', 'AbsolutePath') if inp.get(k)), None)
    if tool in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
        return f'Editing {base(f)}' if f else 'Editing'
    if tool == 'Read':
        return f'Reading {base(f)}' if f else 'Reading'
    if tool in SHELLS:
        return ' '.join(str(inp.get('description') or inp.get('command') or inp.get('CommandLine') or 'Running a command').split())
    if tool in ('Grep', 'Glob'):
        return 'Searching files'
    if tool in ('WebSearch', 'WebFetch'):
        return 'Browsing the web'
    if tool in ('Agent', 'Task'):
        return 'Running a helper'
    if tool.startswith('mcp__'):
        return f'Using {server(tool)}'
    return tool


def read_event(d):
    """Hook JSON -> (source, state, detail), or None when it changes nothing."""
    src, ev = source(d), d.get('hook_event_name')
    tool = str(d.get('tool_name', ''))
    if ev == 'PreToolUse':
        if tool in QUESTION_TOOLS:
            return src, 'attention', 'Plan is ready' if tool == 'ExitPlanMode' else 'Has a question'
        inp = d.get('tool_input')
        return src, 'working', doing(tool, inp if isinstance(inp, dict) else {})
    if ev in ('UserPromptSubmit', 'PostToolUse'):
        return src, 'working', 'Thinking'
    if ev == 'Notification':
        return src, 'attention', 'Needs you'
    if ev == 'StopFailure':
        return src, 'attention', 'Stopped: ' + str(d.get('error', 'error')).replace('_', ' ')
    return {'Stop': (src, 'done', ''), 'Interrupt': (src, 'idle', ''), 'SessionEnd': (src, 'end', '')}.get(ev)


# ---------------- permission request -> card text ----------------

def visible(s):
    """Nothing may hide on the card: invisible and text-reversing characters are shown as codes."""
    return ''.join(c if c.isprintable() or c == '\n' else '    ' if c == '\t' else f'<U+{ord(c):04X}>'
                   for c in str(s).replace('\r\n', '\n'))


def card(d):
    """Permission request -> {'title', 'body', 'where'}. The body always holds the complete input."""
    tool, inp = str(d.get('tool_name', '')), d.get('tool_input')
    inp = dict(inp) if isinstance(inp, dict) else {'input': inp}
    if tool in SHELLS and 'command' in inp:
        title, lines = 'Run this command?', [str(inp.pop('command'))]
        inp.pop('description', None)  # written by the AI, so it must not stand in for the command
        inp.pop('timeout', None)
    elif tool in ('Edit', 'Write') and 'file_path' in inp:
        f = inp.pop('file_path')
        title, lines = f'{tool} {base(f)}?', [str(f)]
        for key, mark in (('old_string', '- '), ('new_string', '+ '), ('content', '+ ')):
            if key in inp:
                lines += [mark + ln for ln in str(inp.pop(key)).split('\n')]
    elif tool.startswith('mcp__'):
        title, lines = f'Use {server(tool)}?', [tool]
    else:
        title, lines = f'Use {tool}?', []
    lines += [f'{k}: {v if isinstance(v, str) else json.dumps(v, ensure_ascii=False)}' for k, v in inp.items()]
    return {'title': visible(title).replace('\n', ' '), 'body': visible('\n'.join(lines)),
            'where': visible(base(d.get('cwd') or ''))}


def answer(decision):
    """Island button -> hook reply. None = no decision, Claude Code keeps asking in its own window."""
    if decision not in ('allow', 'deny'):
        return b''
    d = {'behavior': decision}
    if decision == 'deny':
        d['message'] = 'The user pressed Deny on Dynamic Island.'
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PermissionRequest', 'decision': d}}).encode()


# ---------------- Claude's own questions ----------------

def questions(inp):
    """The questions if the island can show all of it as simple buttons, else None (Claude asks in its own window)."""
    qs = inp.get('questions') if isinstance(inp, dict) else None
    if not isinstance(qs, list) or not 1 <= len(qs) <= 4:
        return None
    for q in qs:
        opts = q.get('options') if isinstance(q, dict) else None
        if (not isinstance(opts, list) or not 2 <= len(opts) <= 4 or q.get('multiSelect') or not isinstance(q.get('question'), str)
                or not all(isinstance(o, dict) and isinstance(o.get('label'), str) and not o.get('preview') for o in opts)):
            return None
    return qs if len({q['question'] for q in qs}) == len(qs) else None


def reply(inp, answers):
    """{question: chosen label} -> hook reply. None = not answered here."""
    if not answers:
        return b''
    return json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'allow',
                                              'updatedInput': {**inp, 'answers': answers}}}).encode()


# ---------------- Claude stopped: the island can reply into the same chat ----------------

def asks(text):
    """The question Claude ended with, or '' when it just finished."""
    for ln in [ln.strip(' *_`>#') for ln in str(text or '').splitlines() if ln.strip(' *_`>#-')][-2:]:
        if ln.endswith(('?', '？', '؟')):
            return re.sub(r'\*\*|__|`', '', ln)
    return ''


MARK = 'The user replied to you from Dynamic Island, a small window on their desktop. Their message:\n\n'


def record(path, tail):
    """The end of Claude Code's own record of a chat, and the size of all of it. No other file is ever read."""
    path = Path(path or '.')
    try:
        if path.suffix != '.jsonl' or SETTINGS.parent / 'projects' not in path.resolve().parents:
            return '', 0
        with path.open('rb') as f:
            size = f.seek(0, 2); f.seek(max(0, size - tail))
            return f.read().decode('utf-8', 'replace'), size
    except OSError:
        return '', 0


def chat_name(path):
    """The name this chat has in Claude's own window, if it has one."""
    names = re.findall(r'"type":\s*"custom-title",\s*"customTitle":\s*("(?:[^"\\]|\\.)*")', record(path, 300_000)[0])
    try:
        return visible(json.loads(names[-1])).strip() if names else ''
    except ValueError:
        return ''


def history(path, last='', n=12, tail=3_000_000):
    """[who, words] of this chat. Of every turn only Claude's final message, like in its window."""
    out, (text, size) = [], record(path, tail)
    for ln in text.splitlines():
        try:
            d = json.loads(ln)
            who, said = {'user': 'me', 'assistant': 'ai'}[d['type']], d['message']['content']
        except (ValueError, KeyError, TypeError):
            continue  # half a line, or not a message
        if d.get('isSidechain') or not isinstance(said, (str, list)):
            continue
        said = said if isinstance(said, str) else '\n\n'.join(b['text'] for b in said if isinstance(b, dict) and b.get('type') == 'text')
        if who == 'me':
            if MARK in said:
                said = said.split(MARK, 1)[1].split('\n</system-reminder>')[0]
            else:
                said = re.sub(r'<system-reminder>.*?</system-reminder>', '', said, flags=re.S).strip()
                if d.get('isMeta') or d.get('isCompactSummary') or said.startswith(('<', '[Request interrupted')):
                    continue
        said = visible(said).strip()
        if said and who == 'ai' and out and out[-1][0] == 'ai':
            out[-1][1] = said
        elif said:
            out.append([who, said])
    if size > tail and tail < 50_000_000 and not any(who == 'me' for who, _ in out):  # screenshots make a record long
        return history(path, last, n, tail * 5)
    last = visible(last or '').strip()
    if last and out and out[-1][0] == 'ai':
        out[-1][1] = last
    elif last:
        out.append(['ai', last])
    return out[-n:]


def wait_for_reply(url):
    """The Stop hook. It runs in the background; ending with exit code 2 wakes the same chat with what was printed."""
    host, path = re.fullmatch(r'http://([\w.:]+)(/\w+)', url).groups()
    body, env = sys.stdin.buffer.read(), os.environ
    if env.get('CLAUDE_CODE_SESSION_ATTENDED') == '0' or env.get('CLAUDE_CODE_ENTRYPOINT') == 'sdk-cli':
        path = '/hook'  # a script runs this Claude, nobody chats with it: only the light changes
    try:
        c = http.client.HTTPConnection(host, timeout=5)
        c.connect(); c.sock.settimeout(None)  # the reply can take hours
        c.request('POST', path, body, {'Content-Type': 'application/json', 'X-Island': '1'})
        r = c.getresponse(); words = r.read().decode() if r.status == 200 else ''
    except (OSError, http.client.HTTPException, UnicodeError):
        return 0  # the island is closed
    if not words.strip():
        return 0
    sys.stdout.buffer.write((MARK + words).encode())
    sys.stdout.flush()
    return 2


# ---------------- connect / disconnect ----------------

def our_hooks():
    """Status events go through curl in the background: with the island closed, Windows needs 2 s to refuse a
    connection, and an http hook would make every Claude step wait for that."""
    status = {'type': 'command', 'command': CURL, 'timeout': 5, 'async': True,
              'args': ['-s', '-m', '3', '-H', 'Content-Type: application/json', '-H', 'X-Island: 1',
                       '--data-binary', '@-', f'http://127.0.0.1:{PORT}/hook']}
    out = {ev: [{'hooks': [dict(status)]}] for ev in
           ('UserPromptSubmit', 'PreToolUse', 'PostToolUse', 'Stop', 'StopFailure', 'Interrupt', 'SessionEnd')}
    out['Stop'] = [{'hooks': [{'type': 'command', 'command': str(Path(sys.executable).with_name('python.exe')), 'asyncRewake': True, 'timeout': 4 * 3600,
                               'args': [str(Path(__file__).resolve()), '--wait', f'http://127.0.0.1:{PORT}/stop']}]}]
    del out['SessionEnd'][0]['hooks'][0]['async']  # Claude is closing, so a background hook could be cut off
    out['Notification'] = [{'matcher': 'permission_prompt|elicitation_dialog', 'hooks': [dict(status)]}]
    def wait(path):
        return {'type': 'http', 'url': f'http://127.0.0.1:{PORT}/{path}', 'timeout': 600, 'headers': {'X-Island': '1'}}
    out['PermissionRequest'] = [{'hooks': [wait('permission')]}]
    out['PreToolUse'].append({'matcher': 'AskUserQuestion', 'hooks': [wait('question')]})
    return out


def is_ours(hook):
    return f'127.0.0.1:{PORT}/' in json.dumps(hook)


def load(path):
    return json.loads(path.read_text('utf-8-sig')) if path.exists() else {}


def connected(path=SETTINGS, ours=our_hooks, under='hooks'):
    """All of the island's hooks are there. After an update that needs another one this is False, so they are added again."""
    try:
        s = load(path)
        hooks = s.get(under, {}) if under else s
        return all(g in hooks.get(ev, []) for ev, groups in ours().items() for g in groups)
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        return False


def save(path, text):
    """Keep a copy of the old file, then swap the new one in."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f'{path.name}.bak-island-{time.strftime("%Y%m%d-%H%M%S")}'))
    tmp = path.with_name(path.name + '.island-tmp')
    tmp.write_bytes(text.encode('utf-8'))  # bytes: the file keeps its own kind of line ends
    os.replace(tmp, path)


def connect(on=True, path=SETTINGS, ours=our_hooks, under='hooks', start=None):
    """Add (or remove) the island's hooks and leave everything else as it was. Raises if the file can't be read.
    under = the key that holds the hooks, None if the whole file does. start = what a new file needs besides them."""
    s = {**(start or {}), **load(path)}
    hooks = s.get(under, {}) if under else s
    for ev in [ev for ev, groups in hooks.items() if isinstance(groups, list)]:
        for g in hooks[ev]:
            if isinstance(g, dict) and 'hooks' in g:
                g['hooks'] = [h for h in g['hooks'] if not is_ours(h)]
        left = [g for g in hooks[ev] if not isinstance(g, dict) or (g['hooks'] if 'hooks' in g else not is_ours(g))]
        if left or not hooks[ev]:
            hooks[ev] = left
        else:
            del hooks[ev]
    if on:
        for ev, groups in ours().items():
            hooks.setdefault(ev, []).extend(groups)
    if under and hooks:
        s[under] = hooks
    elif under:
        s.pop(under, None)
    save(path, json.dumps(s, indent=2, ensure_ascii=False) + '\n')


def selftest():
    ev = lambda name, **k: read_event({'session_id': 'abcdefghij', 'hook_event_name': name, **k})
    assert ev('PreToolUse', tool_name='Edit', tool_input={'file_path': r'C:\x\cart.py'}) == \
        ('claude:abcdefgh', 'working', 'Editing cart.py')
    assert ev('PreToolUse', tool_name='AskUserQuestion', tool_input={})[1] == 'attention'
    assert ev('PreToolUse', tool_name='mcp__my_server__go', tool_input=None)[2] == 'Using my server'
    assert ev('Interrupt')[1] == 'idle' and ev('Stop')[1] == 'done' and ev('SessionEnd')[1] == 'end'
    assert ev('StopFailure', error='rate_limit')[2] == 'Stopped: rate limit' and ev('PreCompact') is None

    c = card({'tool_name': 'Bash', 'cwd': r'C:\My App', 'tool_input': {'command': 'echo hi\nrm -rf x', 'description': 'Say hi'}})
    assert c == {'title': 'Run this command?', 'body': 'echo hi\nrm -rf x', 'where': 'My App'}, c
    c = card({'tool_name': 'Bash', 'tool_input': {'command': 'ls', 'dangerouslyDisableSandbox': True}})
    assert 'dangerouslyDisableSandbox: true' in c['body']  # unknown extras are shown, never dropped
    c = card({'tool_name': 'Edit', 'tool_input': {'file_path': 'a/b.py', 'old_string': 'x', 'new_string': 'y\nz'}})
    assert c['title'] == 'Edit b.py?' and c['body'] == 'a/b.py\n- x\n+ y\n+ z'
    c = card({'tool_name': 'mcp__my_server__go', 'tool_input': {'a': 1}})
    assert c['title'] == 'Use my server?' and c['body'] == 'mcp__my_server__go\na: 1'
    assert visible('a\u202eb\u200bc\x1b') == 'a<U+202E>b<U+200B>c<U+001B>'
    assert card({'tool_name': 'X', 'tool_input': None})['body'] == 'input: null'
    assert answer(None) == b'' and json.loads(answer('allow'))['hookSpecificOutput']['decision'] == {'behavior': 'allow'}

    q = {'question': 'Which one?', 'header': 'Pick', 'options': [{'label': 'A'}, {'label': 'B'}], 'multiSelect': False}
    assert questions({'questions': [q]}) == [q] and questions({'questions': [q, q]}) is None and questions(None) is None
    assert questions({'questions': [{**q, 'multiSelect': True}]}) is None and questions({'questions': [{**q, 'options': []}]}) is None
    out = json.loads(reply({'questions': [q]}, {'Which one?': 'B'}))['hookSpecificOutput']
    assert out['permissionDecision'] == 'allow' and out['updatedInput'] == {'questions': [q], 'answers': {'Which one?': 'B'}}
    assert reply({}, None) == b''

    global SETTINGS
    old_settings = SETTINGS
    with tempfile.TemporaryDirectory() as tmp:
        SETTINGS = Path(tmp).resolve() / 'settings.json'
        p = SETTINGS.parent / 'projects' / 'x' / 'a.jsonl'; p.parent.mkdir(parents=True)
        say = lambda t, c, **k: json.dumps({'type': t, 'message': {'content': c}, **k})
        p.write_text('\n'.join(['half a li', say('user', 'fix the bug'), say('assistant', [{'type': 'text', 'text': 'Looking.'}, {'type': 'tool_use'}]),
                                say('user', [{'type': 'tool_result', 'content': 'x'}]), say('assistant', 'helper', isSidechain=True),
                                say('user', '<system-reminder>\nStop hook: ' + MARK + 'yes\n\nplease\n</system-reminder>'), say('user', 'a summary', isCompactSummary=True),
                                say('assistant', 'Fi'), json.dumps({'type': 'custom-title', 'customTitle': 'shop "2"'})]), 'utf-8')
        assert chat_name(p) == 'shop "2"' and chat_name(None) == ''
        assert history(p, 'Fixed. Ship it?') == [['me', 'fix the bug'], ['ai', 'Looking.'], ['me', 'yes\n\nplease'], ['ai', 'Fixed. Ship it?']], history(p, 'Fixed. Ship it?')
        other = Path(tmp) / 'secret.jsonl'; shutil.copy(p, other)
        assert history(other, 'Hi') == [['ai', 'Hi']] and history(None) == []  # only Claude's own records are read
    SETTINGS = old_settings
    assert asks('Tests pass. **Ship `v2` now?**') == 'Tests pass. Ship v2 now?'
    assert asks('Done.\n\n**Want me to push it?**\n') == 'Want me to push it?' and asks('Why? Because.\nAll done.') == '' and asks(None) == ''

    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / '.claude' / 'settings.json'
        connect(True, p); assert connected(p)                      # no file yet
        connect(False, p); assert load(p) == {} and not connected(p)
        old = {'type': 'command', 'command': 'py', 'args': [f'http://127.0.0.1:{PORT}/set/claude/done']}
        mine = {'type': 'command', 'command': 'my-own-hook'}
        before = {'model': 'é', 'hooks': {'Stop': [{'hooks': [mine, old]}], 'PreCompact': [{'hooks': [mine]}]}}
        p.write_text(json.dumps(before), 'utf-8')
        connect(True, p); connect(True, p)                         # twice must not double up
        s = load(p)
        s['hooks']['Stop'][1]['hooks'][0]['timeout'] = 5; p.write_text(json.dumps(s), 'utf-8'); assert not connected(p)  # an older version of ours
        connect(True, p); s = load(p)
        assert s['model'] == 'é' and s['hooks']['Stop'][0]['hooks'] == [mine] and len(s['hooks']['Stop']) == 2
        assert len(s['hooks']['PermissionRequest']) == 1 and old not in s['hooks']['Stop'][1]['hooks']
        connect(False, p)
        assert load(p) == {'model': 'é', 'hooks': {'Stop': [{'hooks': [mine]}], 'PreCompact': [{'hooks': [mine]}]}}
        p.write_text('{broken', 'utf-8')
        try:
            connect(True, p)
        except ValueError:
            assert p.read_text('utf-8') == '{broken'
        else:
            raise AssertionError('must refuse a broken file')
    print('claude_link ok')


if __name__ == '__main__':
    sys.exit(wait_for_reply(sys.argv[2]) if sys.argv[1:2] == ['--wait'] else selftest())
