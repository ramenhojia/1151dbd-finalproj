// nav.js：每一頁導覽列共用（放在 bootstrap.min.js 後面載入）
//   1. 右上角顯示登入者姓名、系所年級          GET /me
//   2. 加一個「目前階段」選單，可以切換階段      GET /phase、PUT /phase
//   3. 依階段把不開放的功能變灰（初選時不能加退選，加退選時不能初選登記）

(function () {
    var ACADEMIC_YEAR = 115;            // 目前學年（1151 → 115），用來算年級
    var CLASS_NAMES = ['甲', '乙', '丙', '丁'];
    var PHASE_NAMES = { 'first': '初選', 'add-drop': '加退選' };

    // 各階段「不開放」的頁面
    var CLOSED_PAGES = {
        'first': ['add_drop.html', 'auth_code.html'],
        'add-drop': ['first_round.html']
    };

    // 呼叫後端 API，回傳 { ok, code, message, data }
    function api(method, url, body) {
        return fetch(url, {
            method: method,
            headers: body ? { 'Content-Type': 'application/json' } : {},
            body: body ? JSON.stringify(body) : undefined
        }).then(function (response) {
            if (response.status === 401) {          // session 過期 → 回登入頁
                location.href = 'login.html';
                throw new Error('unauthenticated');
            }
            return response.json();
        });
    }

    // ---------- 1. 登入者資料 ----------
    function showProfile() {
        api('GET', '/me').then(function (result) {
            if (!result.ok) return;
            var me = result.data;
            var detail = me.role === 'student'
                ? [me.student_number,
                   '學士班 ' + me.dept_name + ' ' + (ACADEMIC_YEAR - me.entry_year + 1) + '年' + (CLASS_NAMES[me.class_no] || '') + '班']
                : ['教師', me.dept_name];

            // 右上角第一個項目（不是階段選單）就是姓名
            var userItem = document.querySelector('.navbar-right > li:not([data-phase-menu])');
            userItem.querySelector('.text-success').textContent = me.name;

            // index.html 的姓名是下拉選單，有兩行可以填；其他頁只有姓名 → 改成滑鼠移上去顯示
            var lines = userItem.querySelectorAll('.dropdown-menu span');
            if (lines.length >= 2) {
                lines[0].textContent = detail[0];
                lines[1].textContent = detail[1];
            } else {
                userItem.querySelector('a').title = detail.join('　');
            }

            // 只有學生有選課階段（老師呼叫 /phase 會被拒絕）
            if (me.role === 'student') showPhase();
        });
    }

    // ---------- 2. 階段選單 ----------
    // 插在右上角姓名的左邊，樣式照範例：
    //   1. 初選（目前）
    //   2. 加退選 — 點此切換      ← 只能往前切，切換時抽籤
    //   ─────────
    //   重置我的選課（回到初選）
    var PHASE_ORDER = ['first', 'add-drop'];

    // 抽籤未中選的原因（後端回傳的 code → 中文）
    var LOTTERY_REASONS = {
        not_drawn: '未中籤',
        duplicate_course: '已選上同課程其他班',
        already_enrolled: '已在選課清單中',
        schedule_conflict: '衝堂',
        credit_limit: '超過 18 學分',
        not_eligible: '不符合可選班級',
        dept_only: '限本系生',
        section_closed: '不開放電腦選課',
        code_required: '需要授權碼'
    };

    function buildPhaseMenu(phase) {
        var index = PHASE_ORDER.indexOf(phase);
        var items = PHASE_ORDER.map(function (key, i) {
            var label = (i + 1) + '. ' + PHASE_NAMES[key];
            if (i < index)       return '<li class="disabled"><a href="#">✓ ' + label + '</a></li>';
            if (i === index)     return '<li class="active"><a href="#">▶ ' + label + '（目前）</a></li>';
            if (i === index + 1) return '<li><a href="#" data-phase="' + key + '">' + label + ' — 點此切換</a></li>';
            return '<li class="disabled"><a href="#">' + label + '</a></li>';
        }).join('');

        var li = document.createElement('li');
        li.className = 'dropdown';
        li.setAttribute('data-phase-menu', '');
        li.innerHTML =
            '<a href="#" class="dropdown-toggle" data-toggle="dropdown" role="button" style="font-size:18px;">' +
            '  <span class="text-success">目前階段：' + PHASE_NAMES[phase] + '</span> <span class="caret"></span>' +
            '</a>' +
            '<ul class="dropdown-menu">' +
            '  <li class="dropdown-header">Demo：切換我的選課階段（不影響其他學生）</li>' +
            items +
            '  <li class="divider"></li>' +
            '  <li><a href="#" data-phase-reset>↺ 重置我的選課（回到初選）</a></li>' +
            '</ul>';

        // 目前階段、已完成的階段點了不做事
        li.querySelectorAll('.dropdown-menu a:not([data-phase]):not([data-phase-reset])').forEach(function (link) {
            link.addEventListener('click', function (event) { event.preventDefault(); });
        });

        // 切到下一階段 → PUT /phase（切到加退選時後端會抽籤）
        li.querySelectorAll('[data-phase]').forEach(function (link) {
            link.addEventListener('click', function (event) {
                event.preventDefault();
                var next = link.getAttribute('data-phase');
                if (next === 'add-drop' && !confirm('切換到加退選後會進行初選抽籤，而且不能切回初選（可以用「重置」）。確定要切換嗎？')) return;
                api('PUT', '/phase', { phase: next }).then(function (result) {
                    if (!result.ok) { alert(result.message); return; }
                    // 重新整理後顯示抽籤結果
                    sessionStorage.setItem('phaseNotice', JSON.stringify({ type: 'lottery', data: result.data }));
                    location.reload();
                });
            });
        });

        // 重置 → POST /phase/reset
        li.querySelector('[data-phase-reset]').addEventListener('click', function (event) {
            event.preventDefault();
            if (!confirm('重置後會清掉這學期的選課結果（待選清單和志願會保留），回到初選並重新預選必修。確定嗎？')) return;
            api('POST', '/phase/reset').then(function (result) {
                if (!result.ok) { alert(result.message); return; }
                sessionStorage.setItem('phaseNotice', JSON.stringify({ type: 'reset', data: result.data }));
                location.reload();
            });
        });

        var right = document.querySelector('.navbar-right');
        right.insertBefore(li, right.firstElementChild);
    }

    // 切換或重置後，在導覽列下方顯示結果（只顯示一次）
    function showPhaseNotice() {
        var saved = sessionStorage.getItem('phaseNotice');
        if (!saved) return;
        sessionStorage.removeItem('phaseNotice');
        var notice = JSON.parse(saved);

        var box = document.createElement('div');
        box.className = 'alert alert-info alert-dismissible';
        box.innerHTML = '<button type="button" class="close" data-dismiss="alert">&times;</button>';

        function line(text, bold) {
            var p = document.createElement(bold ? 'strong' : 'div');
            p.textContent = text;
            box.appendChild(p);
        }
        function courseText(course) {
            return course.section_code + ' ' + course.title;
        }

        if (notice.type === 'lottery') {
            var lottery = notice.data.lottery;
            line('已切換至「加退選」', true);
            if (!lottery) {
                // 本來就在加退選，沒有抽籤
            } else if (lottery.won.length + lottery.lost.length === 0) {
                line('沒有登記初選志願，所以沒有抽籤。');
            } else {
                line('抽籤完成：中選 ' + lottery.won.length + ' 門、未中選 ' + lottery.lost.length + ' 門');
                lottery.won.forEach(function (c) { line('　✓ 中選：' + courseText(c)); });
                lottery.lost.forEach(function (c) {
                    line('　✗ 未中選：' + courseText(c) + '（' + (LOTTERY_REASONS[c.reason] || c.reason) + '）');
                });
                if (lottery.lost.length) line('未中選的課已放回待選清單，可以在加退選直接加選。');
            }
        } else {
            line('已重置，回到「初選」', true);
            var required = notice.data.required;
            line(required.length ? '必修預選 ' + required.length + ' 門：' + required.map(courseText).join('、')
                                 : '沒有需要預選的必修課。');
        }

        document.querySelector('nav').parentElement.insertAdjacentElement('afterend', box);
    }

    // ---------- 3. 不開放的功能變灰 ----------
    function disableClosedPages(phase) {
        CLOSED_PAGES[phase].forEach(function (page) {
            document.querySelectorAll('.navbar-nav a[href="' + page + '"]').forEach(function (link) {
                var item = link.closest('li');
                item.classList.add('disabled');                 // Bootstrap 3 的灰色樣式
                link.title = PHASE_NAMES[phase] + '階段不開放';
                link.addEventListener('click', function (event) { event.preventDefault(); });
            });
        });

        // 下拉選單裡的項目全部不開放 → 導覽列上的選單本身也變灰
        document.querySelectorAll('.navbar-nav:not(.navbar-right) > li.dropdown').forEach(function (menu) {
            var items = menu.querySelectorAll('.dropdown-menu li');
            var closed = menu.querySelectorAll('.dropdown-menu li.disabled');
            if (items.length > 0 && items.length === closed.length) menu.classList.add('disabled');
        });

        // 目前所在的頁面本身不開放 → 顯示提示
        var current = location.pathname.split('/').pop();
        if (CLOSED_PAGES[phase].indexOf(current) !== -1) {
            var notice = document.createElement('div');
            notice.className = 'alert alert-warning text-center';
            notice.textContent = '目前是「' + PHASE_NAMES[phase] + '」階段，這個功能尚未開放。可以由右上角「目前階段」切換。';
            document.querySelector('nav').parentElement.insertAdjacentElement('afterend', notice);
        }
    }

    function showPhase() {
        api('GET', '/phase').then(function (result) {
            if (!result.ok) return;
            buildPhaseMenu(result.data);
            disableClosedPages(result.data);
            showPhaseNotice();
        });
    }

    // 不開放的項目：文字是 text-success（綠色）會蓋掉 Bootstrap 的灰色，這裡補上
    var style = document.createElement('style');
    style.textContent =
        '.navbar-nav li.disabled .text-success, .navbar-nav li.disabled > a { color: #b0b0b0 !important; cursor: not-allowed; }';
    document.head.appendChild(style);

    showProfile();      // 學生的話，載入完姓名後會接著 showPhase()
})();
