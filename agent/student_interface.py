# student_interface.py
# 給 backend/app.py 呼叫的學生 agent 入口：檢查身分 → 跑 graph → 回傳 Result
# 不把例外或工具的原始錯誤傳給網頁
#
# 加退選流程 ( human-in-the-loop )：
#   1. query()：模型呼叫 request_add_course / request_drop_course，工具試跑規則並產生預覽
#      要做的事暫存在這裡 ( _pending )，回傳 data['confirm'] = {'id': ...}，聊天視窗顯示「確認 / 取消」
#   2. confirm()：學生按確認 → 用暫存的內容呼叫真正的 student_service.add_course / drop_course
#      暫存只能用一次、5 分鐘過期、只有同一位學生能確認；模型完全碰不到真正的寫入

import re
import secrets
import threading
import time

from langchain_core.messages import AIMessage, HumanMessage, ToolMessage

from agent.student_graph import build_student_graph
from agent.student_tools import StudentToolContext, codes_in, one_at_a_time_reply
from backend import student_service
from backend.service_contracts import Principal, Result


MAX_MESSAGE_LENGTH = 500
PENDING_SECONDS = 5 * 60        # 預覽多久內要按確認

# 想加退選但模型沒有呼叫加退選工具時 ( 小模型偶爾會直接回答「已經幫你加選了」 )，改回這段固定訊息
WRITE_REQUEST = re.compile(r'\b(add|adding|enrol+|enrol+ing|register|drop|dropping|withdraw|remove|sign\s*up)\b', re.IGNORECASE)
READ_QUESTION = re.compile(r'^\s*(what|which|how\s+many|list|show)\b', re.IGNORECASE)
WRITE_TOOLS = {'request_add_course', 'request_drop_course'}
WRITE_HELP = ('To add or drop a course, tell me the course code, for example: '
              '"Add CS3026701", "Drop CS2002301", or "Add ET3502701 with code B5N1R7TE".')

# 一次只加退選一門
ONE_AT_A_TIME = ('I can add or drop one course at a time. '
                 'Please send one course per message, for example: "Add CS3026701".')

# 問題裡有學號 → 不交給 LLM ( 工具本來就只查得到登入者自己，這裡是讓回答清楚 )
STUDENT_NUMBER = re.compile(r'\b[bB]\d{8}\b')
OTHERS_REPLY = "I can only show your own registration data. Try asking: What courses am I taking?"


class StudentAgentInterface:
    """每個 backend process 建立一次就好 ( graph 編譯一次重複使用 )"""

    def __init__(self):
        self._graph = build_student_graph()
        self._pending = {}              # user_id → 等待確認的加退選
        self._lock = threading.Lock()

    def query(self, principal: Principal | None, term: str, message: str) -> Result:
        error = _check_student(principal)
        if error:
            return error
        if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE_LENGTH:
            return Result(False, 'invalid_input', f'Enter a question of 1 to {MAX_MESSAGE_LENGTH} characters.', None)
        message = message.strip()
        if STUDENT_NUMBER.search(message):
            return _answer(OTHERS_REPLY)

        # 一次只加退選一門：要加退選、訊息裡又有兩個以上課碼 → 不交給 LLM，請學生一門一門送
        codes = codes_in(message)
        if len(codes) > 1 and WRITE_REQUEST.search(message) and not READ_QUESTION.match(message):
            return _answer(one_at_a_time_reply(message, codes))

        context = StudentToolContext(principal, term, message)
        try:
            messages = self._graph.invoke({'messages': [HumanMessage(content=message)]}, context=context)['messages']
        except Exception:
            # 最常見的原因：Ollama 沒開
            return Result(False, 'internal_error', 'The assistant is unavailable. Check that Ollama is running.', None)

        calls = [call['name'] for m in messages if isinstance(m, AIMessage) for call in m.tool_calls]
        called = set(calls)
        final = messages[-1]

        # 模型一次呼叫了兩個以上加退選工具 ( ex: 用課名說兩門課 )：預覽和暫存的可能對不上，全部不採用
        if sum(name in WRITE_TOOLS for name in calls) > 1:
            return _answer(ONE_AT_A_TIME)

        # 加退選工具產生了預覽 → 暫存，等學生按確認
        if context.pending:
            action_id = secrets.token_hex(16)
            with self._lock:
                self._pending[principal.user_id] = {**context.pending, 'id': action_id,
                                                    'expires': time.time() + PENDING_SECONDS}
            return _answer(str(final.content).strip(), confirm={'id': action_id, 'action': context.pending['action']})

        # 想加退選、模型卻沒有呼叫加退選工具 → 不採用模型的回答
        if WRITE_REQUEST.search(message) and not READ_QUESTION.match(message) and not called & WRITE_TOOLS:
            return _answer(WRITE_HELP)

        # return_direct 的工具 ( 我能選的課、加退選預覽 )：工具結果就是回答
        if isinstance(final, ToolMessage) and final.status == 'success' and str(final.content).strip():
            return _answer(str(final.content).strip())
        if isinstance(final, AIMessage) and not final.tool_calls and final.text.strip():
            return _answer(final.text.strip())
        return Result(False, 'internal_error', 'The assistant did not return an answer.', None)

    def confirm(self, principal: Principal | None, action_id: str, approved: bool) -> Result:
        error = _check_student(principal)
        if error:
            return error
        if not isinstance(action_id, str) or not re.fullmatch(r'[0-9a-f]{32}', action_id) or type(approved) is not bool:
            return Result(False, 'invalid_input', 'Invalid confirmation.', None)

        # 只能用一次：不管確認或取消，先從暫存拿掉
        with self._lock:
            pending = self._pending.get(principal.user_id)
            if pending is None or not secrets.compare_digest(pending['id'], action_id):
                return Result(False, 'not_found', 'This request is no longer pending. Please ask again.', None)
            del self._pending[principal.user_id]
        if time.time() > pending['expires']:
            return Result(False, 'not_found', 'This request expired. Please ask again.', None)
        if not approved:
            return _answer('Cancelled. Nothing was changed.')

        name = f"{pending['code']} {pending['title']}"
        if pending['action'] == 'add':
            result = student_service.add_course(principal, pending['section_id'], pending['auth_code'])
            if result.ok:
                return _answer(f'Added {name}. You now have {result.data.total_credits} credits. '
                               'A confirmation email will be sent to you.')
        else:
            result = student_service.drop_course(principal, pending['section_id'])
            if result.ok:
                return _answer(f'Dropped {name}. It is back in your wishlist. '
                               'A confirmation email will be sent to you.')
        # 預覽之後情況變了 ( ex: 名額被搶走 )：回傳真正的錯誤
        return Result(False, result.code, f'Could not complete it: {result.message}', None)


def _check_student(principal):
    if principal is None:
        return Result(False, 'unauthenticated', 'Authentication is required.', None)
    if principal.role != 'student':
        return Result(False, 'forbidden', 'Student access is required.', None)
    return None


def _answer(text, confirm=None):
    data = {'answer': text}
    if confirm:
        data['confirm'] = confirm
    return Result(True, 'ok', text, data)
