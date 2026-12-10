// ================
// 聊天泡泡：每頁右下角，點開問 AI 小幫手（英文）
//   加退選：agent 先回覆預覽並附上「確認 / 取消」按鈕，按確認才呼叫 POST /chat/confirm 真的執行
//   POST /chat { message } → 後端依登入身分轉給學生 agent 或老師 agent
//   對話紀錄存在 sessionStorage（換頁還在，關掉分頁就清掉）
//   用法：頁面載入 <script src="static/js/chat.js"></script>（不需要 jQuery）
// ================
(function () {
    var STORE_KEY = 'chatHistory';
    var MAX_SAVED = 30;          // 最多保留幾則
    var MAX_LENGTH = 500;        // 和後端 ChatBody 一樣

    var WELCOME = {
        student: 'Hi! I can look up courses and add or drop them for you. Try: "What course can I take?", ' +
                 '"Add CS3026701", "Drop CS2002301", or "Add ET3502701 with code B5N1R7TE". (English only)',
        instructor: 'Hi! I can look up your sections and rosters. Try: "List my sections for term 1151". (English only)'
    };

    // ---------- 樣式 ----------
    var css = '' +
        '#chatBubble{position:fixed;right:24px;bottom:24px;width:58px;height:58px;border-radius:50%;border:0;' +
        'background:#f0ad4e;color:#fff;font-size:15px;font-weight:700;box-shadow:0 4px 14px rgba(0,0,0,.25);cursor:pointer;z-index:1050}' +
        '#chatBubble:hover{background:#ec971f}' +
        '#chatPanel{position:fixed;right:24px;bottom:94px;width:360px;max-width:calc(100vw - 32px);height:480px;' +
        'max-height:calc(100vh - 120px);background:#fff;border-radius:12px;box-shadow:0 8px 28px rgba(0,0,0,.25);' +
        'display:none;flex-direction:column;overflow:hidden;z-index:1050;font-size:14px}' +
        '#chatPanel.open{display:flex}' +
        '#chatHead{background:#f0ad4e;color:#fff;padding:10px 14px;font-weight:700;display:flex;justify-content:space-between;align-items:center}' +
        '#chatHead button{background:none;border:0;color:#fff;font-size:13px;cursor:pointer;padding:2px 6px}' +
        '#chatLog{flex:1;overflow-y:auto;padding:12px;background:#fafafa}' +
        '.chat-msg{max-width:85%;padding:8px 11px;border-radius:10px;margin:0 0 8px;white-space:pre-wrap;word-wrap:break-word;line-height:1.5}' +
        '.chat-user{margin-left:auto;background:#5cb85c;color:#fff}' +
        '.chat-bot{background:#fff;border:1px solid #e3e3e3;color:#333}' +
        '.chat-error{background:#f2dede;color:#a94442}' +
        '.chat-wait{color:#999;font-style:italic}' +
        '#chatForm{display:flex;border-top:1px solid #e3e3e3}' +
        '#chatInput{flex:1;border:0;padding:10px 12px;font-size:14px;outline:none}' +
        '#chatSend{border:0;background:#5cb85c;color:#fff;padding:0 16px;cursor:pointer}' +
        '#chatSend:disabled{background:#aaa}' +
        '.chat-actions{margin:-2px 0 10px}' +
        '.chat-actions button{border:0;border-radius:6px;padding:5px 14px;margin-right:6px;cursor:pointer;font-size:13px}' +
        '.chat-actions .yes{background:#5cb85c;color:#fff}.chat-actions .no{background:#e0e0e0;color:#333}' +
        '.chat-actions button:disabled{opacity:.5;cursor:default}' +
        '@media print{#chatBubble,#chatPanel{display:none!important}}';
    var style = document.createElement('style');
    style.textContent = css;
    document.head.appendChild(style);

    // ---------- 畫面 ----------
    var bubble = document.createElement('button');
    bubble.id = 'chatBubble';
    bubble.type = 'button';
    bubble.title = 'AI 小幫手';
    bubble.textContent = 'AI';

    var panel = document.createElement('div');
    panel.id = 'chatPanel';
    panel.innerHTML =
        '<div id="chatHead"><span>AI 小幫手</span>' +
        '<span><button type="button" id="chatClear" title="清除對話">清除</button>' +
        '<button type="button" id="chatClose" title="關閉">✕</button></span></div>' +
        '<div id="chatLog"></div>' +
        '<form id="chatForm"><input id="chatInput" autocomplete="off" maxlength="' + MAX_LENGTH + '" placeholder="Ask in English…">' +
        '<button type="submit" id="chatSend">Send</button></form>';

    document.body.appendChild(panel);
    document.body.appendChild(bubble);

    var log = document.getElementById('chatLog');
    var input = document.getElementById('chatInput');
    var send = document.getElementById('chatSend');
    var welcome = WELCOME.student;

    // ---------- 對話紀錄 ----------
    function load() {
        try { return JSON.parse(sessionStorage.getItem(STORE_KEY)) || []; } catch (e) { return []; }
    }
    function save(history) {
        try { sessionStorage.setItem(STORE_KEY, JSON.stringify(history.slice(-MAX_SAVED))); } catch (e) { /* 存不了就算了 */ }
    }

    // 加一則訊息（kind: user / bot / error / wait）；用 textContent，不會被插入 HTML
    function addMessage(kind, text) {
        var div = document.createElement('div');
        div.className = 'chat-msg chat-' + kind;
        div.textContent = text;
        log.appendChild(div);
        log.scrollTop = log.scrollHeight;
        return div;
    }

    function render() {
        log.innerHTML = '';
        addMessage('bot', welcome);
        load().forEach(function (m) { addMessage(m.kind, m.text); });
    }

    function remember(kind, text) {
        var history = load();
        history.push({ kind: kind, text: text });
        save(history);
    }

    // ---------- 送出問題 ----------
    function ask(text) {
        addMessage('user', text);
        remember('user', text);
        var wait = addMessage('wait', 'Thinking…');
        send.disabled = true;

        fetch('/chat', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ message: text })
        })
            .then(function (response) {
                if (response.status === 401) { location.href = '/login.html'; return 'redirect'; }
                return response.json().catch(function () { return null; });
            })
            .then(function (result) {
                if (result === 'redirect') return;
                var ok = result && result.ok === true;
                var text = ok ? result.data.answer
                    : (result && result.message) || 'Something went wrong. Please try again.';
                wait.remove();
                addMessage(ok ? 'bot' : 'error', text);
                remember(ok ? 'bot' : 'error', text);
                if (ok && result.data.confirm) addConfirmButtons(result.data.confirm);
            })
            .catch(function () {
                wait.remove();
                addMessage('error', 'Cannot reach the server.');
            })
            .then(function () {
                send.disabled = false;
                input.focus();
            });
    }

    // ---------- 加退選的確認 / 取消 ----------
    // 按鈕不存進對話紀錄：換頁後就不能再按（後端的預覽 5 分鐘過期、只能用一次）
    function addConfirmButtons(confirm) {
        var box = document.createElement('div');
        box.className = 'chat-actions';
        var yes = document.createElement('button');
        yes.type = 'button'; yes.className = 'yes';
        yes.textContent = confirm.action === 'drop' ? 'Confirm drop' : 'Confirm add';
        var no = document.createElement('button');
        no.type = 'button'; no.className = 'no'; no.textContent = 'Cancel';
        box.appendChild(yes); box.appendChild(no);
        log.appendChild(box);
        log.scrollTop = log.scrollHeight;

        function decide(approved) {
            yes.disabled = no.disabled = true;
            var wait = addMessage('wait', approved ? 'Working…' : 'Cancelling…');
            fetch('/chat/confirm', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                credentials: 'same-origin',
                body: JSON.stringify({ id: confirm.id, approved: approved })
            })
                .then(function (response) { return response.json().catch(function () { return null; }); })
                .then(function (result) {
                    var ok = result && result.ok === true;
                    var text = ok ? result.data.answer : (result && result.message) || 'Something went wrong.';
                    wait.remove();
                    addMessage(ok ? 'bot' : 'error', text);
                    remember(ok ? 'bot' : 'error', text);
                    // 加退選成功：通知頁面重新讀資料（加退選頁、選課清單頁有監聽）
                    if (ok && approved) document.dispatchEvent(new CustomEvent('courses-changed'));
                })
                .catch(function () {
                    wait.remove();
                    addMessage('error', 'Cannot reach the server.');
                });
        }
        yes.addEventListener('click', function () { decide(true); });
        no.addEventListener('click', function () { decide(false); });
    }

    // ---------- 事件 ----------
    bubble.addEventListener('click', function () {
        panel.classList.toggle('open');
        if (panel.classList.contains('open')) input.focus();
    });
    document.getElementById('chatClose').addEventListener('click', function () {
        panel.classList.remove('open');
    });
    document.getElementById('chatClear').addEventListener('click', function () {
        save([]);
        render();
    });
    document.getElementById('chatForm').addEventListener('submit', function (e) {
        e.preventDefault();
        var text = input.value.trim();
        if (!text || send.disabled) return;
        input.value = '';
        ask(text);
    });

    // 依身分換歡迎詞
    fetch('/me', { credentials: 'same-origin' })
        .then(function (response) { return response.ok ? response.json() : null; })
        .then(function (result) {
            if (result && result.ok && WELCOME[result.data.role]) welcome = WELCOME[result.data.role];
            render();
        })
        .catch(render);
})();
