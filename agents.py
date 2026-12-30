"""Every AI agent the island connects to: where it keeps its hooks, and its events in Claude Code's words. No Qt in here.

To add one: a line in AGENTS, its hooks in hooks(), and its words in EVENTS, TOOLS and REPLY if they are new.
Self-check:  python agents.py
"""
import json, os, re, shutil, sys, tempfile
from pathlib import Path
from typing import NamedTuple

import claude_link
from claude_link import CURL, MARK, PORT, visible

HOME = Path.home()
WAIT = 580  # s: how long an agent is kept waiting for a click or a reply; its own limit is 600
HERMES = Path(os.environ.get('HERMES_HOME') or (Path(os.environ.get('LOCALAPPDATA', HOME)) / 'hermes'))


class Agent(NamedTuple):
    name: str
    path: Path        # the file its hooks live in
    signs: tuple = () # any of these exists = it is installed; a plain name = a command
    todo: str = ''    # what only the user can do after connecting


AGENTS = {
    'claude': Agent('Claude', claude_link.SETTINGS, ('settings.json', 'projects', 'claude')),
    'codex': Agent('Codex', Path(os.environ.get('CODEX_HOME') or HOME / '.codex') / 'hooks.json', ('auth.json', 'config.toml'),
                   'Open /hooks in Codex and trust the island'),
    'antigravity': Agent('Antigravity', HOME / '.gemini/config/hooks.json', ('../antigravity', '../antigravity-cli', '../antigravity-ide')),
    'gemini': Agent('Gemini', HOME / '.gemini/settings.json', ('settings.json', 'gemini')),
    'cursor': Agent('Cursor', HOME / '.cursor/hooks.json', ('argv.json', 'cursor-agent')),
    'copilot': Agent('Copilot', HOME / '.copilot/hooks/dynamic-island.json', ('../config.json', 'copilot')),
    'qwen': Agent('Qwen', HOME / '.qwen/settings.json', ('settings.json', 'qwen')),
    'droid': Agent('Droid', HOME / '.factory/settings.json', ('settings.json', 'droid')),
    'hermes': Agent('Hermes', HERMES / 'config.yaml', ('config.yaml',), 'Run hermes in a terminal and answer y'),
}

EVENTS = {
    'BeforeAgent': 'UserPromptSubmit', 'BeforeTool': 'PreToolUse', 'AfterTool': 'PostToolUse', 'AfterAgent': 'Stop',  # Gemini
    'PreInvocation': 'UserPromptSubmit',  # Antigravity
    'beforeSubmitPrompt': 'UserPromptSubmit', 'postToolUse': 'PostToolUse', 'stop': 'Stop', 'sessionEnd': 'SessionEnd',  # Cursor
    'pre_llm_call': 'UserPromptSubmit', 'pre_tool_call': 'PreToolUse', 'post_llm_call': 'Stop', 'pre_approval_request': 'Notification',  # Hermes
}
WAITS = {None, 'ToolPermission', 'permission_prompt', 'elicitation_dialog'}  # the notifications that need the user
TOOLS = {new: old for old, words in {
    'Bash': 'run_command run_shell_command Shell shell terminal Execute bash powershell exec_command',
    'Edit': 'apply_patch ApplyPatch edit_file replace replace_file_content multi_replace_file_content write_to_file write_file patch Create',
    'Read': 'read_file view_file ReadFile LS list_dir', 'Grep': 'grep_search search_files find_by_name codebase_search',
    'WebSearch': 'search_web google_web_search web_search web_fetch web_extract read_url_content FetchUrl',
    'Task': 'invoke_subagent delegate_task spawn_agent', 'AskUserQuestion': 'ask_question ask_user clarify request_user_input'}.items()
    for new in words.split()}

LOG = {}  # chat -> [who, words] the island heard; Claude Code keeps its own record, the others each have another kind


# ---------------- its events ----------------

def last_words(path):
    """The answer at the end of a chat record, for agents that don't send it along. Only their own folders are ever read."""
    path = Path(path or '.').expanduser()
    try:
        if path.suffix != '.jsonl' or not any(HOME / f in path.resolve().parents for f in ('.gemini', '.copilot', '.factory')):
            return ''
        with path.open('rb') as f:
            f.seek(max(0, f.seek(0, 2) - 300_000))
            lines = f.read().decode('utf-8', 'replace').splitlines()
    except OSError:
        return ''
    for ln in reversed(lines):
        try:
            d = json.loads(ln)
            m = next((d[k] for k in ('message', 'data') if isinstance(d.get(k), dict)), d)
        except (ValueError, AttributeError):
            continue
        who, said = str(m.get('role') or d.get('type')), m.get('content')
        if isinstance(said, list):
            said = '\n\n'.join(b['text'] for b in said if isinstance(b, dict) and isinstance(b.get('text'), str))
        if who in ('user', 'USER_INPUT', 'user.message') and said:
            return ''  # its answer isn't written down yet
        if who in ('assistant', 'PLANNER_RESPONSE', 'assistant.message') and isinstance(said, str) and said.strip():
            return said
    return ''


def translate(key, d):
    """An agent's own event in Claude Code's words. It also goes into the island's own record of the chat."""
    def first(*names):
        return next((d[n] for n in names if d.get(n)), None)
    more = d.get('extra') if isinstance(d.get('extra'), dict) else {}
    call = d.get('toolCall') if isinstance(d.get('toolCall'), dict) else {}
    ev = first('hook_event_name', 'hookEventName')
    folders = first('workspace_roots', 'workspacePaths')
    out = {'agent': key, 'hook_event_name': EVENTS.get(ev, ev), 'session_id': first('session_id', 'rootConversationId', 'conversation_id', 'conversationId', 'sessionId'),
           'cwd': first('cwd') or (folders[0] if isinstance(folders, list) and folders else ''), 'tool_input': first('tool_input') or call.get('args')}
    tool = str(first('tool_name') or call.get('name') or '')
    out['tool_name'] = TOOLS.get(tool, tool)
    if d.get('rootConversationId') not in (None, d.get('conversationId')) and out['hook_event_name'] != 'PreToolUse':
        out['hook_event_name'] = None  # a helper of this agent
    if out['hook_event_name'] == 'Notification' and first('notification_type') not in WAITS:
        out['hook_event_name'] = None
    log = LOG.setdefault(claude_link.source(out), [])
    if out['hook_event_name'] == 'UserPromptSubmit' and not d.get('invocationNum'):
        hear(log, 'me', first('prompt', 'lastUserInput') or more.get('user_message'))
    elif ev == 'afterAgentResponse':  # Cursor says it here, not when it stops
        hear(log, 'ai', first('text'))
    elif out['hook_event_name'] == 'Stop':
        said = first('last_assistant_message', 'prompt_response') or more.get('assistant_response') or last_words(first('transcript_path', 'transcriptPath'))
        hear(log, 'ai', said)
        out['last_assistant_message'] = log[-1][1] if log and log[-1][0] == 'ai' else ''
    return out


def hear(log, who, words):
    words = visible(words).split(MARK)[-1].strip() if isinstance(words, str) else ''
    if words and log and log[-1][0] == who:
        log[-1][1] = words
    elif words:
        log.append([who, words])
        del log[:-40]


def reply(key, words):
    """What the user typed on the island -> what this agent's stop hook has to answer to go on with it."""
    if not words:
        return b'{}'
    said = MARK + words
    return json.dumps({'followup_message': said} if key == 'cursor' else
                      {'decision': {'antigravity': 'continue', 'gemini': 'deny'}.get(key, 'block'), 'reason': said}).encode()


# ---------------- its hooks ----------------

def call(key, kind, secs, shell):
    """The command that hands an event to the island. With the island closed it gives up at once and the agent goes on."""
    args = ['-s', '--connect-timeout', '0.3', '-m', str(secs), '-H', 'X-Island:1', '--data-binary', '@-', f'http://127.0.0.1:{PORT}/agent/{key}/{kind}']
    if shell == 'exe':
        return args
    line = ' '.join([CURL] + args)
    return {'cmd': line + ' & exit 0', 'powershell': line.replace('@-', "'@-'") + '; exit 0', 'none': line}[shell]


def hooks(key):
    """Event -> the island's hooks, in the form this agent wants them."""
    if key == 'claude':
        return claude_link.our_hooks()
    shell = {'gemini': 'powershell', 'cursor': 'powershell', 'copilot': 'exe', 'qwen': 'exe', 'hermes': 'none'}.get(key, 'cmd')
    limit = 'timeoutSec' if key == 'copilot' else 'timeout'

    def hook(kind='hook', secs=5, **more):
        run = call(key, kind, WAIT + 15 if secs == 600 else secs - 1, shell)
        h = {'type': 'command', 'command': run} if shell != 'exe' else {'type': 'command', 'exec' if key == 'copilot' else 'command': CURL, 'args': run}
        return {**h, limit: secs * (1000 if key == 'gemini' else 1), **more}

    def each(events, h, **more):
        return {ev: [{**more, 'hooks': [h]}] for ev in events.split()}
    behind = hook(**{'async': True})
    if key == 'codex':
        return {**each('UserPromptSubmit PreToolUse PostToolUse', behind), **each('Interrupt SessionEnd', hook(secs=3)),
                **each('Stop', hook('stop', 600)), **each('PermissionRequest', hook('permission', 600))}
    if key == 'qwen':
        return {**each('UserPromptSubmit PreToolUse PostToolUse StopFailure', behind), **each('SessionEnd', hook()),
                **each('Stop', hook('stop', 600)), **each('PermissionRequest', hook('permission', 600))}
    if key == 'droid':
        return {**each('UserPromptSubmit PreToolUse PostToolUse Notification SessionEnd', hook()), **each('Stop', hook('stop', 600))}
    if key == 'gemini':
        return {**each('BeforeAgent BeforeTool AfterTool Notification SessionEnd', hook()), **each('AfterAgent', hook('stop', 600))}
    if key == 'antigravity':
        return {**each('PreToolUse PostToolUse', hook(), matcher='*'), 'PreInvocation': [hook()], 'Stop': [hook('stop', 600)]}
    if key == 'cursor':
        return {**{ev: [hook()] for ev in ('beforeSubmitPrompt', 'postToolUse', 'afterAgentResponse', 'sessionEnd')},
                'stop': [hook('stop', 600, loop_limit=None)]}
    if key == 'copilot':  # no PreToolUse: with the island closed its error would forbid the tool
        return {**{ev: [hook()] for ev in ('UserPromptSubmit', 'PostToolUse', 'SessionEnd', 'notification')}, 'Stop': [hook('stop', 600)]}
    return {ev: [{'command': call(key, 'hook', 4, shell), 'timeout': 5}] for ev in ('pre_llm_call', 'pre_tool_call', 'post_llm_call', 'pre_approval_request')}


def installed(key):
    a = AGENTS[key]
    return any((a.path.parent / s).exists() or ('.' not in s and shutil.which(s)) for s in a.signs)


def place(key, a):
    """(file, the key in it that holds the hooks, what a new file starts with)"""
    if key == 'droid' and a.path.with_name('hooks.json').exists():
        return a.path.with_name('hooks.json'), None, None  # it wins over settings.json
    return a.path, 'dynamic-island' if key == 'antigravity' else 'hooks', {'version': 1} if key in ('cursor', 'copilot') else None


def connected(key):
    a = AGENTS[key]
    if key == 'hermes':
        try:
            return a.path.read_text('utf-8').count(f':{PORT}/agent/hermes/') == len(hooks(key))
        except (OSError, UnicodeError):
            return False
    path, under, _ = place(key, a)
    return claude_link.connected(path, lambda: hooks(key), under)


def connect(key, on=True):
    """Raises if its settings can't be read or changed safely."""
    a = AGENTS[key]
    if key == 'hermes':
        return connect_yaml(a.path, hooks(key), on)
    path, under, start = place(key, a)
    if on or (path.exists() and f'127.0.0.1:{PORT}/' in path.read_text('utf-8-sig')):
        claude_link.connect(on, path, lambda: hooks(key), under, start)


def connect_yaml(path, ours, on):
    """Hermes: a block of our own at the end of its config. Anything smarter would need a YAML library and could lose its comments."""
    old = path.read_bytes().decode('utf-8')
    text = re.sub(r'\n*# Dynamic Island, start\r?\n.*?# Dynamic Island, end\r?\n?', '\n', old, flags=re.S)
    if f':{PORT}/' in text or (on and re.search(r'^hooks\s*:', text, re.M)):
        raise ValueError(f'{path.name} already has hooks: of its own')
    if on:
        text = text.rstrip() + '\n\n# Dynamic Island, start\nhooks:\n' + ''.join(
            f"  {ev}:\n    - command: '{h['command']}'\n      timeout: {h['timeout']}\n" for ev, (h,) in ours.items()) + '# Dynamic Island, end\n'
    if text != old:
        claude_link.save(path, text)


def selftest():
    global HOME
    t = lambda key, **d: translate(key, d)
    d = t('codex', session_id='0199-aaaa-codexone', hook_event_name='PreToolUse', tool_name='Bash', tool_input={'command': 'npm test'}, cwd='C:/shop')
    assert claude_link.read_event(d) == ('codex:codexone', 'working', 'npm test')
    d = t('antigravity', conversationId='x-antigrav', hookEventName='PreToolUse', toolCall={'name': 'edit_file', 'args': {'Path': 'a/b.py'}}, workspacePaths=['C:/w'])
    assert claude_link.read_event(d) == ('antigravity:antigrav', 'working', 'Editing b.py') and d['cwd'] == 'C:/w'
    assert t('antigravity', conversationId='kid', rootConversationId='x-antigrav', hookEventName='Stop')['hook_event_name'] is None
    assert claude_link.read_event(t('gemini', session_id='g', hook_event_name='Notification', notification_type='ToolPermission'))[1] == 'attention'
    assert claude_link.read_event(t('droid', session_id='g', hook_event_name='Notification', notification_type='idle_prompt')) is None
    # the chat as the island hears it
    t('cursor', conversation_id='cursor01', hook_event_name='beforeSubmitPrompt', prompt='fix it')
    t('cursor', conversation_id='cursor01', hook_event_name='afterAgentResponse', text='Looking')
    t('cursor', conversation_id='cursor01', hook_event_name='afterAgentResponse', text='Fixed. Ship it?')
    d = t('cursor', conversation_id='cursor01', hook_event_name='stop', status='completed')
    assert d['last_assistant_message'] == 'Fixed. Ship it?' and LOG['cursor:cursor01'] == [['me', 'fix it'], ['ai', 'Fixed. Ship it?']]
    t('codex', session_id='c', hook_event_name='UserPromptSubmit', prompt=MARK + 'yes'); assert LOG['codex:c'] == [['me', 'yes']]
    d = t('hermes', session_id='h', hook_event_name='post_llm_call', extra={'user_message': 'hi', 'assistant_response': 'Hello'})
    assert d['hook_event_name'] == 'Stop' and d['last_assistant_message'] == 'Hello'
    assert json.loads(reply('gemini', 'go'))['decision'] == 'deny' and json.loads(reply('codex', 'go')) == {'decision': 'block', 'reason': MARK + 'go'}
    assert json.loads(reply('cursor', 'go')) == {'followup_message': MARK + 'go'} and reply('codex', '') == b'{}'

    old_home, old = HOME, dict(AGENTS)
    with tempfile.TemporaryDirectory() as tmp:
        HOME = Path(tmp).resolve()
        rec = HOME / '.gemini' / 'x.jsonl'; rec.parent.mkdir()
        rec.write_text('\n'.join(map(json.dumps, [{'type': 'USER_INPUT', 'content': 'hi'}, {'type': 'PLANNER_RESPONSE', 'content': 'Which one?'}, {'type': 'TOOL', 'content': 'x'}])), 'utf-8')
        assert last_words(rec) == 'Which one?' and last_words(None) == ''
        rec.write_text(rec.read_text('utf-8') + '\n' + json.dumps({'message': {'role': 'user', 'content': [{'type': 'text', 'text': 'b'}]}}), 'utf-8'); assert last_words(rec) == ''
        shutil.copy(rec, HOME / 'other.jsonl'); assert last_words(HOME / 'other.jsonl') == ''
        for key, a in old.items():  # connect, twice, and take it back: whatever the user had stays
            AGENTS[key] = a = a._replace(path=HOME / key / a.path.name)
            mine = {'command': 'my-own-hook'}
            before = {'x': 'é', 'hooks': {'Stop': [mine], 'stop': [{'hooks': [mine]}], 'enabled': True}}
            a.path.parent.mkdir()
            a.path.write_text('model: é  # mine\n' if key == 'hermes' else json.dumps(before), 'utf-8')
            assert not connected(key)
            connect(key); connect(key); assert connected(key), key
            text = a.path.read_text('utf-8'); assert text.count(f':{PORT}/') == sum(map(len, hooks(key).values())), key
            assert 'my-own-hook' in text or key == 'hermes'
            connect(key, False); assert not connected(key)
            after = a.path.read_text('utf-8')
            assert after.strip() == 'model: é  # mine' if key == 'hermes' else {**json.loads(after), 'version': 0} == {**before, 'version': 0}, (key, after)
        (HOME / 'droid' / 'hooks.json').write_text('{"hooksDisabled": false}', 'utf-8')
        connect('droid'); assert 'Stop' in json.loads((HOME / 'droid' / 'hooks.json').read_text('utf-8')) and connected('droid')
        AGENTS['hermes'].path.write_text('hooks:\n  pre_llm_call: []\n', 'utf-8')
        try:
            connect('hermes')
        except ValueError:
            pass
        else:
            raise AssertionError('must not add a second hooks: to a YAML file')
    HOME = old_home; AGENTS.update(old); LOG.clear()
    print('agents ok')


if __name__ == '__main__':
    selftest()
