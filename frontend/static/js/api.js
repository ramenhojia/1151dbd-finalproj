/* api.js：選課頁面共用（first_round、add_drop、auth_code、course_list）
 *   - api()：呼叫後端 API，回傳 { ok, code, message, data }
 *   - 顯示用的小函式：訊息、空白列、HTML 跳脫、人數、選課限制
 */

// 呼叫後端；session 過期（401）就回登入頁
function api(method, url, body) {
    return fetch(url, {
        method: method,
        headers: body ? { 'Content-Type': 'application/json' } : {},
        body: body ? JSON.stringify(body) : undefined
    }).then(function (response) {
        if (response.status === 401) {
            location.href = 'login.html';
            throw new Error('unauthenticated');
        }
        return response.json().catch(function () {
            return { ok: false, code: 'internal_error', message: '伺服器錯誤（' + response.status + '）', data: null };
        });
    });
}

// 後端錯誤碼 → 中文訊息（沒有列到的就顯示後端的英文訊息）
var ERROR_TEXT = {
    wrong_phase: '目前階段不開放這個操作',
    not_eligible: '不符合這門課的可選班級（系所、年級、班別或座號）',
    dept_only: '這門課限本系生選修',
    section_closed: '這門課不開放電腦選課',
    code_required: '這門課需要授權碼',
    section_full: '這門課已額滿，可以向老師索取授權碼',
    invalid_code: '授權碼錯誤，或不是這門課的授權碼',
    code_used: '這組授權碼已經使用過了',
    not_enrolled: '您沒有選這門課',
    already_enrolled: '您已經選上這門課',
    duplicate_course: '已選或已登記同一門課的其他班',
    schedule_conflict: '衝堂',
    credit_limit: '超過 18 學分上限',
    already_in_list: '已經在清單裡了',
    not_found: '查無此課程',
    invalid_input: '輸入格式不正確',
    email_failed: '寄信失敗'
};

// 依 Result 顯示訊息；成功時顯示 successText
function showResult(result, successText) {
    if (result.ok) {
        showMessage(successText, true);
    } else {
        var text = ERROR_TEXT[result.code] || result.message;
        // 衝堂、學分、輸入錯誤等，後端訊息比較詳細，一起顯示
        if (ERROR_TEXT[result.code] && ['schedule_conflict', 'credit_limit', 'duplicate_course', 'invalid_input', 'email_failed'].indexOf(result.code) >= 0) {
            text += '（' + result.message + '）';
        }
        showMessage(text, false);
    }
}

// 頁面上方的訊息（ok = true 綠色，false 紅色）
function showMessage(text, ok) {
    $('#message')
        .removeClass('alert-success alert-danger')
        .addClass(ok ? 'alert-success' : 'alert-danger')
        .text(text)
        .show();
}

// 表格沒有資料時顯示的那一列
function emptyRow(colspan, text) {
    return '<tr class="empty-row"><td colspan="' + colspan + '">' + text + '</td></tr>';
}

// 資料庫來的文字放進 HTML 前先跳脫，避免 <、& 等字元弄壞畫面
function escapeHtml(text) {
    return String(text == null ? '' : text)
        .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;').replace(/'/g, '&#39;');
}

// 已選人數 / 人數上限
function seatText(course) {
    if (course.capacity == null) return course.enrolled_count + ' / 不限';
    var text = course.enrolled_count + ' / ' + course.capacity;
    return course.enrolled_count >= course.capacity ? '<span class="text-danger">' + text + '（額滿）</span>' : text;
}

// 選課限制：選課範圍 + 可選班級
var SCOPE_TEXT = { dept: '限本系生', code_only: '需授權碼', closed: '不開放電腦選課' };
function limitText(course) {
    var parts = [];
    if (SCOPE_TEXT[course.enroll_scope]) parts.push('<span class="text-danger">' + SCOPE_TEXT[course.enroll_scope] + '</span>');
    if (course.eligible_classes) parts.push(escapeHtml(course.eligible_classes));
    return parts.join('<br>') || '—';
}

// 學生不能選這門課的原因（後端 blocked 欄位 → 簡短中文）
var BLOCKED_TEXT = {
    already_enrolled: '已選上',
    duplicate_course: '已選上同課程其他班',
    section_closed: '不開放電腦選課',
    code_required: '需授權碼',
    dept_only: '限本系生',
    not_eligible: '不符合可選班級'
};
