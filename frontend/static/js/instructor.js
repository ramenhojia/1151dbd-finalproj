/* global api, $ */
(() => {
    'use strict';

    const byId = id => document.getElementById(id);
    const make = (tag, text) => {
        const node = document.createElement(tag);
        node.textContent = text;
        return node;
    };
    const errorText = {
        forbidden: '您沒有這項操作的權限。',
        invalid_input: '輸入格式不正確，請檢查後再試。',
        not_found: '找不到指定的資料，或確認要求已失效。',
        not_enrolled: '學生目前未修讀此班，無法修改成績。',
        retryable_conflict: '資料正由其他操作更新，請稍後再試。',
        internal_error: '暫時無法完成操作，請稍後再試。'
    };
    function feedback(id, text, tone = 'muted') {
        const node = byId(id);
        node.textContent = text;
        node.className = 'text-' + tone + (id === 'agent-status' ? ' agent-status' : '');
    }
    async function request(method, url, body) {
        const result = await api(method, url, body);
        if (!result.ok) throw new Error(errorText[result.code] || '無法完成操作。');
        return result.data;
    }
    const fillCells = (row, values) => values.forEach(value => row.append(make('td', value)));
    const button = (label, action) => {
        const node = make('button', label);
        node.type = 'button';
        node.className = 'btn btn-default btn-sm';
        node.addEventListener('click', action);
        return node;
    };

    let section;
    let students = [];
    let page = 1;
    let rosterRequest = 0;
    let gradeEdit;
    let leaving = false;
    let codeRequest = 0;
    const issuingSections = new Set();

    async function loadProfile() {
        try {
            const profile = await request('GET', '/me');
            byId('instructor-name').textContent = profile.name;
            const details = ['教師', profile.username, profile.dept_name, profile.email].filter(Boolean);
            byId('instructor-profile').replaceChildren(...details.map(text => make('li', text)));
        } catch {
            byId('instructor-profile').replaceChildren(make('li', '無法載入帳號資料'));
        }
    }

    async function loadSections() {
        try {
            const sections = await request('GET', '/my-sections');
            for (const item of sections) {
                const row = document.createElement('tr');
                fillCells(row, [item.course_code, item.title, item.section_number, item.term]);
                row.insertCell().append(button('查看名單', () => loadRoster(item, true)));
                byId('sections').append(row);
            }
            byId('sections-table').hidden = sections.length === 0;
            feedback('sections-status', sections.length ? '' : '本學期沒有授課班級。');
        } catch (error) {
            feedback('sections-status', '無法載入班級。' + error.message, 'danger');
        }
    }

    async function loadRoster(item, show = false, success = '') {
        const sequence = ++rosterRequest;
        section = item;
        if (show) {
            page = 1;
            byId('student-search').value = '';
            loadAuthCodes(item);
        }
        byId('roster').hidden = false;
        byId('roster-content').hidden = true;
        byId('roster-course').textContent = [item.course_code, item.title, item.section_number + ' 班', item.term + ' 學期'].join(' · ');
        feedback('roster-status', '載入學生名單中…');
        try {
            const result = await request('GET', '/sections/' + item.section_id + '/students?status=all');
            if (sequence !== rosterRequest) return;
            students = result;
            renderRoster();
            byId('roster-content').hidden = false;
            feedback('roster-status', success, 'success');
        } catch (error) {
            if (sequence !== rosterRequest) return;
            feedback('roster-status', (success ? success + ' ' : '') + '無法載入名單。' + error.message, 'danger');
        }
        if (show) {
            byId('roster').scrollIntoView({ behavior: 'smooth' });
            byId('roster-heading').focus({ preventScroll: true });
        }
    }

    function renderRoster() {
        const term = byId('student-search').value.trim().toLowerCase();
        const matches = students.filter(student =>
            String(student.student_id).includes(term) || student.name.toLowerCase().includes(term));
        const perPage = Number(byId('page-size').value);
        const pages = Math.max(1, Math.ceil(matches.length / perPage));
        page = Math.max(1, Math.min(pages, page));
        const offset = (page - 1) * perPage;
        const rows = matches.slice(offset, offset + perPage).map(student => {
            const row = document.createElement('tr');
            fillCells(row, [student.student_id, student.name, student.status === 'enrolled' ? '已選修' : '已退選', student.grade ?? '—']);
            const cell = row.insertCell();
            if (student.status === 'enrolled') cell.append(button('修改成績', () => editGrade(student)));
            else cell.textContent = '—';
            return row;
        });
        if (!rows.length) {
            const row = document.createElement('tr');
            const cell = row.insertCell();
            cell.colSpan = 5;
            cell.textContent = students.length ? '沒有符合搜尋條件的學生。' : '這個班級目前沒有學生。';
            rows.push(row);
        }
        byId('students').replaceChildren(...rows);
        byId('page-summary').textContent = '第 ' + page + ' / ' + pages + ' 頁，共 ' + matches.length + ' 筆';
        byId('prev-page').disabled = page === 1;
        byId('next-page').disabled = page === pages;
    }

    const authCodesUrl = item => '/sections/' + item.section_id + '/auth-codes';

    async function loadAuthCodes(item, issued = 0) {
        if (leaving) return;
        const sequence = ++codeRequest;
        byId('authorization-codes').hidden = false;
        byId('auth-codes-section').textContent = [item.course_code, item.section_number + ' 班', item.term + ' 學期'].join(' · ');
        byId('auth-code-rows').replaceChildren();
        byId('auth-code-table').hidden = true;
        byId('issue-auth-codes').disabled = true;
        feedback('auth-code-status', '載入授權碼中…');
        const current = () => !leaving && sequence === codeRequest;
        const success = issued ? '已產生 ' + issued + ' 組授權碼。' : '';
        try {
            const codes = await request('GET', authCodesUrl(item));
            if (!current()) return;
            const timestamp = value => value ? new Date(value).toLocaleString('zh-TW') : '—';
            const rows = codes.map(code => {
                const row = document.createElement('tr');
                const used = Boolean(code.used_at);
                fillCells(row, [
                    code.code, timestamp(code.issued_at), code.issued_by || '—',
                    used ? '已使用' : '未使用',
                    [code.student_number, code.student_name].filter(Boolean).join(' ') || '—',
                    timestamp(code.used_at)
                ]);
                const actions = row.insertCell();
                if (used) actions.textContent = '—';
                else actions.append(button('複製', async () => {
                    if (!current()) return;
                    try {
                        await navigator.clipboard.writeText(code.code);
                        if (current()) feedback('auth-code-status', '已複製授權碼。', 'success');
                    } catch {
                        if (current()) feedback('auth-code-status', '無法使用剪貼簿，請選取授權碼後手動複製。', 'danger');
                    }
                }));
                return row;
            });
            byId('auth-code-rows').replaceChildren(...rows);
            byId('auth-code-table').hidden = !rows.length;
            feedback('auth-code-status', success || (rows.length ? '' : '這個班級目前沒有授權碼。'), success ? 'success' : 'muted');
        } catch (error) {
            if (current()) feedback('auth-code-status', success + '無法載入授權碼。' + error.message, 'danger');
        } finally {
            if (current()) byId('issue-auth-codes').disabled = issuingSections.has(item.section_id);
        }
    }

    byId('auth-code-form').addEventListener('submit', async event => {
        event.preventDefault();
        const item = section;
        if (leaving || !item || byId('issue-auth-codes').disabled || issuingSections.has(item.section_id)) return;
        const count = Number(byId('auth-code-count').value);
        if (!Number.isInteger(count) || count < 1 || count > 10) {
            feedback('auth-code-status', '每次可產生 1 到 10 組授權碼。', 'danger');
            return;
        }
        issuingSections.add(item.section_id);
        byId('issue-auth-codes').disabled = true;
        feedback('auth-code-status', '正在產生授權碼…');
        try {
            const codes = await request('POST', authCodesUrl(item), { count });
            if (!leaving && section === item) await loadAuthCodes(item, codes.length);
        } catch (error) {
            if (!leaving && section === item) {
                feedback('auth-code-status', '無法產生授權碼。' + error.message, 'danger');
            }
        } finally {
            issuingSections.delete(item.section_id);
            if (!leaving && section === item) byId('issue-auth-codes').disabled = false;
        }
    });

    function editGrade(student) {
        gradeEdit = { section, student };
        byId('grade-context').textContent = section.title + ' · ' + student.name + '（' + student.student_id + '） · 目前成績：' + (student.grade ?? '未登錄');
        byId('new-grade').value = student.grade ?? '';
        feedback('grade-status', '');
        $('#grade-modal').modal({ backdrop: 'static', keyboard: false });
    }

    byId('grade-form').addEventListener('submit', async event => {
        event.preventDefault();
        if (!gradeEdit || byId('grade-save').disabled) return;
        const { section: target, student } = gradeEdit;
        const grade = byId('new-grade').value;
        if (!/^\d+(\.\d{1,2})?$/.test(grade) || Number(grade) > 100) {
            feedback('grade-status', '請輸入 0 到 100，最多兩位小數。', 'danger');
            return;
        }
        byId('grade-save').disabled = byId('grade-cancel').disabled = true;
        feedback('grade-status', '儲存成績中…');
        try {
            await request('PUT', '/sections/' + target.section_id + '/grades/' + student.student_id, { grade });
            $('#grade-modal').modal('hide');
            if (section === target) loadRoster(target, false, '成績已更新。');
        } catch (error) {
            feedback('grade-status', error.message, 'danger');
        } finally {
            byId('grade-save').disabled = byId('grade-cancel').disabled = false;
        }
    });

    byId('export-grades').addEventListener('click', async () => {
        const target = section;
        const control = byId('export-grades');
        control.disabled = true;
        feedback('roster-status', '產生 Excel 檔案中…');
        try {
            const response = await fetch('/sections/' + target.section_id + '/grades.xlsx', { cache: 'no-store' });
            if (response.status === 401) {
                location.assign('/login.html');
                return;
            }
            if (!response.ok) throw new Error(errorText[(await response.json()).code] || '無法匯出 Excel。');
            const url = URL.createObjectURL(await response.blob());
            const link = document.createElement('a');
            link.href = url;
            link.download = /filename="([^"]+)"/.exec(response.headers.get('Content-Disposition') || '')?.[1] || 'Grades.xlsx';
            link.click();
            setTimeout(() => URL.revokeObjectURL(url), 1000);
            if (section === target) feedback('roster-status', '已下載 Excel 檔案。', 'success');
        } catch (error) {
            if (section === target) feedback('roster-status', error.message, 'danger');
        } finally {
            control.disabled = false;
        }
    });

    for (const [id, event] of [['student-search', 'input'], ['page-size', 'change']]) {
        byId(id).addEventListener(event, () => { page = 1; renderRoster(); });
    }
    byId('prev-page').addEventListener('click', () => { page--; renderRoster(); });
    byId('next-page').addEventListener('click', () => { page++; renderRoster(); });

    let pending;
    const logoutChannel = typeof BroadcastChannel === 'function'
        ? new BroadcastChannel('instructor-logout') : null;
    function showAgent(open) {
        byId('agent-panel').hidden = !open;
        byId('agent-open').hidden = open;
        byId('agent-open').setAttribute('aria-expanded', String(open));
        byId(open ? 'agent-input' : 'agent-open').focus();
        if (open) byId('agent-messages').scrollTop = byId('agent-messages').scrollHeight;
    }
    function addMessage(text, user = false) {
        const entry = make('p', text);
        entry.className = 'agent-message' + (user ? ' agent-message-user' : '');
        const messages = byId('agent-messages');
        messages.append(entry);
        messages.scrollTop = messages.scrollHeight;
    }
    function clearPreview() {
        pending = null;
        byId('agent-preview').hidden = true;
        byId('agent-preview-text').textContent = '';
    }
    function clearInstructorSession() {
        leaving = true;
        byId('auth-code-rows').replaceChildren();
        byId('authorization-codes').hidden = true;
        byId('auth-codes-section').textContent = '';
        feedback('auth-code-status', '');
        clearPreview();
        byId('agent-input').value = '';
        byId('agent-messages').replaceChildren();
        feedback('agent-status', '');
        // 對話與 thread ID 只存在此頁記憶體。
    }
    byId('agent-open').addEventListener('click', () => showAgent(true));
    byId('agent-close').addEventListener('click', () => showAgent(false));
    byId('logout').addEventListener('click', () => {
        clearInstructorSession();
        logoutChannel?.postMessage('logout');
    });
    logoutChannel?.addEventListener('message', event => {
        if (event.data === 'logout') clearInstructorSession();
    });
    window.addEventListener('pagehide', clearInstructorSession);
    window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });

    byId('agent-form').addEventListener('submit', async event => {
        event.preventDefault();
        const message = byId('agent-input').value.trim();
        if (!message || pending || leaving || byId('agent-send').disabled) return;
        const url = byId('agent-mode').value;
        byId('agent-send').disabled = true;
        byId('agent-input').value = '';
        addMessage(message, true);
        feedback('agent-status', '處理中…');
        try {
            const data = await request('POST', url, { message });
            if (leaving) return;
            if (data.preview) {
                pending = data;
                const preview = data.preview;
                byId('agent-preview-text').textContent =
                    ['學生：' + preview.student_name, '班級 ID：' + preview.section_id,
                     '目前成績：' + (preview.current_grade ?? '未登錄'), '新成績：' + preview.proposed_grade].join('\n');
                byId('agent-preview').hidden = false;
                feedback('agent-status', '請核對預覽後選擇確認或取消。');
            } else {
                addMessage(data.answer);
                feedback('agent-status', '');
            }
        } catch (error) {
            if (!leaving) feedback('agent-status', error.message, 'danger');
        } finally {
            byId('agent-send').disabled = Boolean(pending);
        }
    });

    async function decide(approved) {
        if (!pending || leaving || byId('agent-confirm').disabled) return;
        const { thread_id: threadId, preview } = pending;
        byId('agent-confirm').disabled = byId('agent-cancel').disabled = true;
        feedback('agent-status', approved ? '儲存成績中…' : '取消中…');
        try {
            await request('POST', '/instructor-agent/grade-updates/' + threadId + '/confirm', { approved });
            if (leaving) return;
            addMessage(approved ? '成績已更新。' : '已取消成績修改。');
            feedback('agent-status', '');
            if (approved && section?.section_id === preview.section_id) loadRoster(section, false, '成績已更新。');
        } catch (error) {
            if (!leaving) feedback('agent-status', approved ? error.message + ' 請先重新查看名單以確認成績。' : error.message, 'danger');
        } finally {
            clearPreview();
            byId('agent-send').disabled = byId('agent-confirm').disabled = byId('agent-cancel').disabled = false;
        }
    }
    byId('agent-confirm').addEventListener('click', () => decide(true));
    byId('agent-cancel').addEventListener('click', () => decide(false));

    loadProfile();
    loadSections();
})();
