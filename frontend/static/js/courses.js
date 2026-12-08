/* 三個選課頁面共用的資料和函式。
 *
 * 目前還沒有連接資料庫，所以：
 *   - 課程資料是寫死在 COURSES 裡的範例
 *   - 學生的待選清單、志願、已選課程存在瀏覽器的 localStorage
 *     （重新整理或換頁都還在；按「重設 Demo 資料」可以清掉）
 * 之後接上後端時，把這些換成呼叫 API 就好（標 TODO 的地方）。
 */

/* ---------- 範例資料 ---------- */

// 上課時間的寫法：星期代碼 + 節次，例如 M3 = 星期一第 3 節
//   M 一、T 二、W 三、R 四、F 五
// TODO: 之後改成從資料庫 courses / sections / schedules 讀
var COURSES = [
    { code: 'CS2002301', title: '資料結構',       credits: 3, teacher: '王老師', times: ['M3', 'M4', 'W2'], room: 'TR-313', capacity: 8, enrolled: 3 },
    { code: 'CS2022301', title: '數位系統設計',   credits: 3, teacher: '林老師', times: ['T3', 'T4', 'R2'], room: 'TR-412', capacity: 8, enrolled: 5 },
    { code: 'CS3026701', title: '作業系統',       credits: 3, teacher: '陳老師', times: ['T3', 'T4', 'F6'], room: 'RB-105', capacity: 6, enrolled: 6 },  // 和數位系統設計衝堂；已額滿
    { code: 'CS3009701', title: 'Python 程式設計', credits: 3, teacher: '張老師', times: ['W6', 'W7', 'W8'], room: 'TR-509', capacity: 7, enrolled: 2 },
    { code: 'CS4004701', title: '人工智慧',       credits: 3, teacher: '李老師', times: ['R6', 'R7', 'R8'], room: 'IB-201', capacity: 5, enrolled: 4 },
    { code: 'CS4993701', title: '密碼學',         credits: 3, teacher: '吳老師', times: ['F2', 'F3', 'F4'], room: 'TR-310', capacity: 5, enrolled: 5 },  // 已額滿，要用授權碼
    { code: 'CS3505701', title: '電腦圖學導論',   credits: 3, teacher: '黃老師', times: ['M6', 'M7', 'M8'], room: 'TR-311', capacity: 6, enrolled: 1 },
    { code: 'GE1001301', title: '體育',           credits: 0, teacher: '周老師', times: ['T6', 'T7'],       room: '體育館', capacity: 8, enrolled: 7 },
    { code: 'CS4101701', title: '專題研究',       credits: 4, teacher: '鄭老師', times: ['W3', 'W4'],       room: 'RB-501', capacity: 5, enrolled: 0 },
];

// 老師發放的授權碼：課碼 → 授權碼列表（每組只能用一次）
// TODO: 之後改成從資料庫 authorization_codes 讀
var AUTH_CODES = {
    'CS4993701': ['K7Q2M9XA', 'P3WZ8L6D'],
    'CS3026701': ['B5N1R7TE'],
    'CS4004701': ['H8C4Y2VJ'],
};

var MAX_CREDITS = 18;   // 學分上限

/* ---------- 學生的選課狀態（存在 localStorage） ---------- */

var STORAGE_KEY = 'courseDemo';

// 第一次使用時的狀態：所有課程都在待選清單
function defaultState() {
    return {
        wishlist: COURSES.map(function (c) { return c.code; }),  // 待選清單
        choices: [],          // 初選登記志願（陣列順序就是志願序）
        enrolled: [],         // 已選上的課（加退選、授權碼選課）
        usedAuthCodes: [],    // 已經用掉的授權碼
    };
}

function loadState() {
    var saved = localStorage.getItem(STORAGE_KEY);
    return saved ? JSON.parse(saved) : defaultState();
}

function saveState(state) {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state));
}

function resetState() {
    localStorage.removeItem(STORAGE_KEY);
}

/* ---------- 查詢用的小函式 ---------- */

// 用課碼找課程，找不到回傳 null（不分大小寫）
function findCourse(code) {
    code = String(code || '').trim().toUpperCase();
    for (var i = 0; i < COURSES.length; i++) {
        if (COURSES[i].code === code) return COURSES[i];
    }
    return null;
}

// 上課節次顯示成文字，例如 "M3 M4 W2"
function timeText(course) {
    return course.times.join(' ');
}

// 已選人數 / 限制人數；自己有選的話要再加 1
function seatText(course, state) {
    var count = course.enrolled + (state.enrolled.indexOf(course.code) >= 0 ? 1 : 0);
    return count + ' / ' + course.capacity;
}

// 一串課碼的總學分
function totalCredits(codes) {
    return codes.reduce(function (sum, code) { return sum + findCourse(code).credits; }, 0);
}

// 找出 codes 裡面和 course 上課時間重疊的課；沒有衝堂回傳 null
function findConflict(course, codes) {
    for (var i = 0; i < codes.length; i++) {
        var other = findCourse(codes[i]);
        var overlap = other.times.some(function (t) { return course.times.indexOf(t) >= 0; });
        if (overlap) return other;
    }
    return null;
}

/* ---------- 加選檢查 ---------- */

// 檢查能不能把 course 加進已選課程，可以的話回傳空字串，否則回傳錯誤訊息。
// skipCapacity = true 代表用授權碼加選：可以略過人數上限，但衝堂和學分不能略過。
function checkEnroll(course, state, skipCapacity) {
    if (state.enrolled.indexOf(course.code) >= 0) {
        return '您已經選了這門課';
    }
    if (!skipCapacity && course.enrolled >= course.capacity) {
        return '此課程已額滿，請使用授權碼選課';
    }
    if (totalCredits(state.enrolled) + course.credits > MAX_CREDITS) {
        return '加選後超過 ' + MAX_CREDITS + ' 學分上限';
    }
    var conflict = findConflict(course, state.enrolled);
    if (conflict) {
        return '與「' + conflict.title + '」衝堂';
    }
    return '';
}

/* ---------- 畫面用的小函式 ---------- */

// 頁面上方顯示訊息（ok = true 綠色，false 紅色）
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

// 每頁底部「重設 Demo 資料」按鈕
$(function () {
    $('#resetDemo').on('click', function () {
        if (confirm('確定要清除所有選課資料，回到初始狀態？')) {
            resetState();
            location.reload();
        }
    });
});
