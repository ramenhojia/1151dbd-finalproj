// 執行方式：node --test tests/test_instructor_chat.cjs
const assert = require('node:assert/strict');
const { once } = require('node:events');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const { test } = require('node:test');
const { runInNewContext } = require('node:vm');
const { BroadcastChannel } = require('node:worker_threads');

const script = readFileSync(join(__dirname, '../frontend/static/js/instructor.js'), 'utf8');
const pending = {
    thread_id: 'a'.repeat(32),
    preview: { section_id: 4, student_name: 'Test Student', current_grade: '80', proposed_grade: '90' },
};

function mockElement() {
    return Object.assign(new EventTarget(), {
        children: [],
        value: '',
        textContent: '',
        append(...items) { this.children.push(...items); },
        replaceChildren(...items) { this.children = items; },
        setAttribute() {},
        focus() {},
    });
}

function tab(t, respond = () => ({}), crossTab = true) {
    const elements = new Map();
    const calls = [];
    const el = id => {
        if (!elements.has(id)) elements.set(id, mockElement());
        return elements.get(id);
    };
    let channel;
    runInNewContext(script, {
        document: { getElementById: el, createElement: mockElement },
        window: new EventTarget(),
        BroadcastChannel: crossTab ? class extends BroadcastChannel {
            constructor(name) {
                super(name);
                channel = this;
                t.after(() => this.close());
            }
        } : undefined,
        api: async (method, url, body) => {
            calls.push({ method, url, body });
            if (method === 'GET') {
                return { ok: true, data: url === '/me' ? { name: 'Test Instructor' } : [] };
            }
            return { ok: true, data: await respond(url) };
        },
    });
    const click = id => el(id).dispatchEvent(new Event('click'));
    const submit = (message, path) => {
        el('agent-input').value = message;
        el('agent-mode').value = path;
        el('agent-form').dispatchEvent(new Event('submit', { cancelable: true }));
    };
    return { el, channel, click, submit, calls };
}

const settle = () => new Promise(resolve => setImmediate(resolve));

test('logout sends only a signal and clears the transcript, draft, and pending preview in both tabs', { timeout: 3000 }, async t => {
    const first = tab(t, () => ({ answer: 'First tab answer.' }));
    const second = tab(t, () => pending);
    first.submit('Show my courses.', '/instructor-agent/query');
    second.submit('Prepare a grade change.', '/instructor-agent/grade-updates/prepare');
    await settle();
    assert.equal(first.el('agent-messages').children.length, 2);
    assert.equal(second.el('agent-preview').hidden, false);

    second.click('agent-close');
    second.click('agent-open');
    assert.equal(second.el('agent-messages').children.length, 1);
    assert.equal(second.el('agent-preview').hidden, false);
    second.el('agent-input').value = 'Unsent draft';

    const received = once(second.channel, 'message');
    first.click('logout');
    const [message] = await received;
    assert.equal(message.data, 'logout');
    for (const current of [first, second]) {
        assert.equal(current.el('agent-messages').children.length, 0);
        assert.equal(current.el('agent-input').value, '');
        assert.equal(current.el('agent-preview').hidden, true);
        assert.equal(current.el('agent-preview-text').textContent, '');
    }
    second.click('agent-confirm');
    second.click('agent-cancel');
    assert.equal(second.calls.filter(call => call.url.endsWith('/confirm')).length, 0);
});

test('a late response cannot restore an Agent preview after another tab logs out', { timeout: 3000 }, async t => {
    let finish;
    const response = new Promise(resolve => { finish = resolve; });
    const first = tab(t);
    const second = tab(t, () => response);
    second.submit('Prepare a grade change.', '/instructor-agent/grade-updates/prepare');
    assert.equal(second.el('agent-messages').children.length, 1);

    const received = once(second.channel, 'message');
    first.click('logout');
    await received;
    finish(pending);
    await settle();
    assert.equal(second.el('agent-messages').children.length, 0);
    assert.equal(second.el('agent-preview').hidden, true);
    second.click('agent-confirm');
    assert.equal(second.calls.filter(call => call.url.endsWith('/confirm')).length, 0);
});

test('logout still clears the current tab when BroadcastChannel is unavailable', async t => {
    const current = tab(t, () => ({ answer: 'Test answer.' }), false);
    current.submit('Show my courses.', '/instructor-agent/query');
    await settle();
    assert.equal(current.el('agent-messages').children.length, 2);
    current.click('logout');
    assert.equal(current.el('agent-messages').children.length, 0);
});
