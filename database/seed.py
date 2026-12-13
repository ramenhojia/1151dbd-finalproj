import os
import re
import sys
from pathlib import Path

import openpyxl
from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent          # database/
PROJECT_DIR = BASE_DIR.parent                       # 專案根目錄
SCHEMA_FILE = BASE_DIR / 'schema.sql'

# 讓 python database/seed.py 也能 import database.db_connection
sys.path.insert(0, str(PROJECT_DIR))
from database.db_connection import get_connection   # noqa: E402
from backend.student_service import preenroll_required   # noqa: E402  必修預選

# excel 放在專案根目錄的 data/ 底下，檔名 = 開課系所 ex: data/et.xlsx
DATA_DIR = PROJECT_DIR / 'data'

# excel 裡沒有學期欄，統一匯入這個學期
TERM = '1151'
 
# 測試帳號的預設密碼
DEFAULT_PASSWORD = '1234'
 
DAY_MAP = {'M': 1, 'T': 2, 'W': 3, 'R': 4, 'F': 5, 'S': 6, 'U': 7}
YEAR_MAP = {'一': 1, '二': 2, '三': 3, '四': 4}
CLASS_MAP = {'甲': 0, '乙': 1, '丙': 2}
PARITY_MAP = {'單': [1], '雙': [0]}
 
# excel 標題 → 程式內的名稱
COLUMNS = {
    '課程代碼': 'code',
    '課程名稱': 'title',
    '英文課名': 'title_en',
    '授課教師': 'teacher',
    '學分數': 'credit',
    '選修必修': 'required',
    '全半學年': 'full_year',
    '上課時數': 'hours',
    '本校加退選人數上限/新生第一學期初選人數上限': 'capacity',
    '教室': 'room',
    '節次': 'periods',
    '備註': 'note',
    '可選班級': 'eligible',
}
 
# 測試學生 ( 學號, 姓名 )
# 姓名不能有數字或括號：教師 agent 改成績的指令 ( Change 王小明's grade to ... ) 只接受文字姓名
# 學期 1151: 115 入學 = 一年級、114 入學 = 二年級、113 = 三年級、112 = 四年級
TEST_STUDENTS = [
    ('B11502003', '王小明'),
    ('B11502005', '林怡君'),
    ('B11502012', '陳建宏'),
    ('B11402101', '張雅婷'),
    ('B11402102', '李志豪'),
    ('B11302001', '黃淑芬'),
    ('B11202001', '吳家豪'),
    ('B11515001', '劉佳穎'),
    ('B11415001', '蔡宗翰'),   # 資料結構 301 班（限資工二甲）
    ('B11415102', '楊心怡'),   # 資料結構 302 班（限資工二乙）
    ('B11215003', '許哲瑋'),
    ('B11504001', '鄭雅琪'),
    ('B11404001', '謝俊傑'),   # 材料實驗(一) 301 班（單號）
    ('B11404002', '郭佩珊'),   # 材料實驗(一) 302 班（雙號）
    ('B11304012', '洪志明'),
]
 
 
# 測試學生的 email：.env 有 DEMO_EMAIL 就用 Gmail 的 + 別名寄到同一個信箱 ( 例：name+b11415001@gmail.com )
# 這樣郵寄功能 demo 時收得到信；email 寫在 .env 不會被 commit。沒設定就用 @example.com 假地址
def student_email(number):
    demo = os.environ.get('DEMO_EMAIL', '').strip()
    if demo and '@' in demo:
        name, domain = demo.split('@', 1)
        return f'{name}+{number.lower()}@{domain}'
    return f'{number.lower()}@example.com'


# demo 用的人滿課程：課碼 → ( 填充學生的學號前 7 碼, 班級名稱 )
# 建立「容量」那麼多位填充學生把這班選滿，學號座號從 91 開始 ( 不在登入頁的測試帳號選單裡 )
# frontend/static/js/demo.js 的 demo 課程表用到這幾班
FULL_SECTIONS = {
    'CS1012701': ('B115150', '資工一甲'),   # Python程式設計：資工二乙02 demo 人滿
    'CS3044701': ('B112150', '資工四甲'),   # 遊戲企劃與設計原理：資工四甲03 demo 人滿
    'ET163A010': ('B115020', '電子一甲'),   # 物理(上) 010 班：電子一甲03 demo 人滿 ( 006 班同時段還可以選 )
    'TX4222701': ('B113040', '材料三甲'),   # 醫療器材概論：材料三甲12 demo 人滿
}


# demo 用的授權碼：課碼 → 授權碼 ( 每組只能用一次 )
# 授權碼可以略過選課範圍、可選班級、人數上限，但不能略過衝堂和 18 學分
# 正式系統是老師發給學生；這裡固定寫死，frontend/auth_code.html 的 demo 表格列的是同一份
DEMO_AUTH_CODES = {
    # 資工系
    'CS4993701': ['K7Q2M9XA', 'P3WZ8L6D'],   # 資工實務校外實習（五）6 學分：不開放電腦選課 ( 資工四甲03 demo 超過 18 學分 )
    'CS2002301': ['H8C4Y2VJ', 'M2T7X5RA'],   # 資料結構 301：限資工二甲 ( 資工二乙02 demo 已選同一門課的 302 班 )
    'CS2012701': ['W6F9P3LC', 'Z4J8N1QE'],   # 密碼學導論：限資工三、四年級
    'CS1005301': ['R3K8T5WN', 'J6P2D9LX'],   # 資訊工程導論：限資工一 ( 材料三甲12 demo 衝堂 )
    # 電子系
    'ET3502701': ['B5N1R7TE', 'Q8D3V6KS'],   # 計算機組織：限本系生 ( 資工二乙02 demo 授權碼加選成功 )
    'ET4802701': ['F4M7Y2HC', 'U9C3V6GZ'],   # 計算機演算法導論：限電子二、三 ( 材料三甲12 demo 授權碼加選成功 )
    # 材料系
    'TX4809701': ['N8E5A2QW', 'D7L4X9BS'],   # 軟物質科學：限三年級以上 ( 電子一甲03 demo 衝堂 )
    'TX4121701': ['G2W6K8RJ', 'Y5H3N7TP'],   # 陶瓷材料：限三年級以上 ( 資工二乙02 demo 衝堂 )
    'TX2113301': ['V6T9B4MS', 'C8Q2F5KD'],   # 有機化學(一)：限材料二甲 ( 電子一甲03 demo 授權碼加選成功 )
}
 
 
# ----------------
# 讀 excel
# ----------------
 
# 去掉 html 標籤與空白，空字串回傳 None
def clean(value):
    if value is None:
        return None
    text = re.sub(r'<[^>]+>', '', str(value)).strip()
    return text or None
 
 
# 讀一個 excel，回傳開課班級 list
# 課程代碼空白的列 = 上一班的其他時段 / 教室
def read_sections(xlsx_path):
    ws = openpyxl.load_workbook(xlsx_path, read_only=True).active
    rows = ws.iter_rows(values_only=True)
    header = [clean(h) for h in next(rows)]
    index = {COLUMNS[h]: i for i, h in enumerate(header) if h in COLUMNS}
 
    sections = []
    for row in rows:
        def get(key):
            return clean(row[index[key]]) if key in index else None
 
        if get('code'):
            teacher = get('teacher')
            sections.append({
                'code': get('code'),
                'title': get('title'),
                'title_en': get('title_en') or get('title'),
                # 多位老師用逗號分隔；名字中間多餘的空白壓成一個 ( ex: 朱  瑾 → 朱 瑾 )
                'teachers': [' '.join(t.split()) for t in re.split(r'[、,，]', teacher) if t.strip()] if teacher else [],
                'credit': int(get('credit') or 0),
                'required': get('required') == '必',
                'full_year': get('full_year') == '全',
                'hours': int(get('hours') or 0),
                'capacity': int(get('capacity')) if get('capacity') else None,
                'note': get('note'),
                'eligible': get('eligible'),
                'schedules': [],
            })
 
        if sections and get('periods'):
            sections[-1]['schedules'].append((get('periods'), get('room')))
 
    return sections
 
 
# ----------------
# 解析節次
# ----------------
 
# 'T2,R3,R4' → [(2, '2'), (4, '3'), (4, '4')]
# 'TA' = 週二 A 節
def parse_periods(text, valid_periods):
    result = []
    for token in text.split(','):
        token = token.strip()
        day = DAY_MAP.get(token[:1])
        period = token[1:]
        if day and period in valid_periods:
            result.append((day, period))
        else:
            print(f'  ! 無法解析節次 {token}，略過')
    return result
 
 
# ----------------
# 解析分班規則
# ----------------
 
# 可選班級 ex: 四電子系一單、四不分系一甲、四各系三+
ELIGIBLE_PATTERN = re.compile(r'^四(.+?)([一二三四])(\+?)([甲乙丙]?)([單雙]?)$')
 
# 備註 ex: 學號單數 / 電子系學號除4餘3
NOTE_PATTERN = re.compile(r'^(.*?)學號(?:除(\d+)餘(\d+)|([單雙])數)')
 
 
# 回傳分班規則 list
# 不在 departments 裡的系所 ( ex: 電機系 ) 直接略過
def parse_eligible(eligible, note, dept_by_name):
    rules = []
 
    for item in re.split(r'[、,，]', eligible or ''):
        item = item.strip()
        m = ELIGIBLE_PATTERN.match(item)
        if not m:
            if item:
                print(f'  ! 無法解析可選班級 {item}，略過')
            continue
 
        dept_name, year, plus, class_char, parity = m.groups()
 
        # 各系 = 不限系
        if dept_name == '各系':
            dept_id = None
        elif dept_name in dept_by_name:
            dept_id = dept_by_name[dept_name]
        else:
            continue
 
        # 「三+」拆成 3、4 年級
        if plus:
            years = range(YEAR_MAP[year], 5)
        else:
            years = [YEAR_MAP[year]]
 
        for y in years:
            rules.append({
                'label': item,
                'dept_id': dept_id,
                'year_level': y,
                'class_no': CLASS_MAP.get(class_char),
                'divisor': 2 if parity else None,
                'remainders': PARITY_MAP.get(parity),
                'dept_name': dept_name,
            })
 
    # 備註「加退選開放外系 / 全校…」：可選班級裡的「各系」只在加退選有效，初選只開放本系
    #   ex: 軟物質科學 可選班級「四各系三+、四材料系三、四材料系四」→ 初選只有材料系三、四年級能選
    if '加退選開放' in (note or ''):
        for rule in rules:
            if rule['dept_id'] is None:
                rule['add_drop_only'] = True

    # 備註的學號規則，套用到還沒有除數的規則
    for segment in (note or '').split('／'):
        m = NOTE_PATTERN.match(segment.strip())
        if not m:
            continue
 
        prefix, divisor, remainder, parity = m.groups()
        if parity:
            divisor = 2
            remainders = PARITY_MAP[parity]
        else:
            divisor = int(divisor)
            remainders = [int(remainder)]
 
        for rule in rules:
            # 備註有寫系名 ( ex: 電子系學號除4餘3 ) 就只套用到該系
            if rule['divisor'] is None and (not prefix or prefix == rule['dept_name']):
                rule['divisor'] = divisor
                rule['remainders'] = remainders
 
    return rules
 
 
# 由備註判斷選課範圍
def parse_scope(note):
    note = note or ''
    if '不開放電腦選課' in note:
        return 'closed'
    if '限本系生' in note:
        return 'dept'
    return 'open'
 
 
# 人數上限：優先用 excel「本校加退選人數上限」欄 ( demo 用 5 ~ 8 人 )，
# 沒有的話才看備註「限70人」→ 70
def parse_capacity(sec):
    if sec['capacity']:
        return sec['capacity']
    m = re.search(r'限(\d+)人', sec['note'] or '')
    return int(m.group(1)) if m else None
 
 
# ----------------
# 寫入資料庫
# ----------------
 
def create_user(cur, username, role):
    cur.execute(
        'insert into users (username, password, role) values (%s, %s, %s) returning user_id',
        (username, generate_password_hash(DEFAULT_PASSWORD), role),
    )
    return cur.fetchone()['user_id']
 
 
# 同名老師只建立一次，帳號 teacher1、teacher2 ...
def get_or_create_instructor(cur, name, dept_id, cache):
    if name in cache:
        return cache[name]
 
    n = len(cache) + 1
    user_id = create_user(cur, f'teacher{n}', 'instructor')
    cur.execute(
        '''
        insert into instructors (user_id, name, email, dept_id)
        values (%s, %s, %s, %s)
        returning instructor_id
        ''',
        (user_id, name, f'teacher{n}@example.com', dept_id),
    )
    cache[name] = cur.fetchone()['instructor_id']
    return cache[name]
 
 
# 課程代碼前六碼相同 = 同一門課，只建立一次
def get_or_create_course(cur, sec, dept_id):
    course_code = sec['code'][:-3]
 
    cur.execute('select course_id from courses where course_code = %s', (course_code,))
    row = cur.fetchone()
    if row:
        return row['course_id']
 
    cur.execute(
        '''
        insert into courses (course_code, title, title_en, credit, dept_id,
                             is_required, is_full_year, weekly_hours)
        values (%s, %s, %s, %s, %s, %s, %s, %s)
        returning course_id
        ''',
        (course_code, sec['title'], sec['title_en'], sec['credit'], dept_id,
         sec['required'], sec['full_year'], sec['hours']),
    )
    return cur.fetchone()['course_id']
 
 
def import_excel(cur, xlsx_path, dept_by_name, valid_periods, instructor_cache):
    # 檔名 = 開課系所
    dept_id = xlsx_path.stem
    print(f'匯入 {xlsx_path.name} ( 開課系所 {dept_id} )')
 
    for sec in read_sections(xlsx_path):
        course_id = get_or_create_course(cur, sec, dept_id)
        rules = parse_eligible(sec['eligible'], sec['note'], dept_by_name)
        scope = parse_scope(sec['note'])
 
        # 可選班級全是系統中沒有的系 → 沒有學生能選
        if sec['eligible'] and not rules:
            print(f'  ! {sec["code"]} 可選班級皆不在系統內，設為 closed')
            scope = 'closed'
 
        # 開課班級
        cur.execute(
            '''
            insert into sections (section_code, course_id, term, section_no,
                                  capacity, enroll_scope, note)
            values (%s, %s, %s, %s, %s, %s, %s)
            returning section_id
            ''',
            (sec['code'], course_id, TERM, sec['code'][-3:],
             parse_capacity(sec), scope, sec['note']),
        )
        section_id = cur.fetchone()['section_id']
 
        # 授課教師
        for name in sec['teachers']:
            instructor_id = get_or_create_instructor(cur, name, dept_id, instructor_cache)
            cur.execute(
                '''
                insert into section_instructors (section_id, instructor_id)
                values (%s, %s)
                on conflict do nothing
                ''',
                (section_id, instructor_id),
            )
 
        # 上課時段
        for periods_text, room in sec['schedules']:
            for day, period in parse_periods(periods_text, valid_periods):
                cur.execute(
                    '''
                    insert into schedules (section_id, day_of_week, period_code, room)
                    values (%s, %s, %s, %s)
                    on conflict do nothing
                    ''',
                    (section_id, day, period, room),
                )
 
        # 分班規則
        for r in rules:
            cur.execute(
                '''
                insert into section_eligible_classes
                    (section_id, label, dept_id, year_level, class_no, divisor, allowed_remainders, add_drop_only)
                values (%s, %s, %s, %s, %s, %s, %s, %s)
                ''',
                (section_id, r['label'], r['dept_id'], r['year_level'], r['class_no'],
                 r['divisor'], r['remainders'], r.get('add_drop_only', False)),
            )
 
 
def create_test_students(cur):
    required_count = 0
    for number, name in TEST_STUDENTS:
        user_id = create_user(cur, number, 'student')
 
        cur.execute(
            '''
            insert into students (user_id, student_number, name, email)
            values (%s, %s, %s, %s)
            returning student_id
            ''',
            (user_id, number, name, student_email(number)),
        )
        student_id = cur.fetchone()['student_id']
 
        # 預設為初選階段
        cur.execute(
            '''
            insert into term_phases (student_id, term, phase)
            values (%s, %s, 'first')
            ''',
            (student_id, TERM),
        )

        # 必修預選 ( 規則寫在 backend/student_service.py 的 preenroll_required )
        required_count += len(preenroll_required(cur, student_id, TERM))
 
    print(f'建立 {len(TEST_STUDENTS)} 位測試學生 ( 密碼: {DEFAULT_PASSWORD} )')
    print(f'必修預選 {required_count} 筆')
 
 
def create_demo_auth_codes(cur):
    for section_code, codes in DEMO_AUTH_CODES.items():
        # 發放教師：這班的授課教師
        cur.execute(
            '''
            select si.instructor_id
            from sections as sec
            join section_instructors as si on si.section_id = sec.section_id
            where sec.section_code = %s
            order by si.instructor_id
            limit 1
            ''',
            (section_code,),
        )
        row = cur.fetchone()
        if row is None:
            print(f'略過授權碼：{section_code} 沒有授課教師')
            continue
        for code in codes:
            cur.execute(
                '''
                insert into authorization_codes (code, section_id, issued_by)
                select %s, section_id, %s from sections where section_code = %s
                ''',
                (code, row['instructor_id'], section_code),
            )
    print(f'建立 demo 授權碼 {sum(len(c) for c in DEMO_AUTH_CODES.values())} 組')
 
 
# 填充學生的姓名：姓 11 個、名 10 個，長度互質，前 110 位不會重複 ( 也不和上面的測試學生重複 )
FILLER_SURNAMES = '周徐孫馬朱胡高林何羅宋'
FILLER_GIVEN_NAMES = ['子涵', '宇軒', '品妍', '承恩', '欣妤', '柏翰', '詩涵', '冠宇', '芷晴', '睿哲']


def filler_name(index):
    return FILLER_SURNAMES[index % len(FILLER_SURNAMES)] + FILLER_GIVEN_NAMES[index % len(FILLER_GIVEN_NAMES)]


def create_full_sections(cur):
    count = 0
    for section_code, (prefix, _class_name) in FULL_SECTIONS.items():
        cur.execute('select section_id, capacity from sections where section_code = %s', (section_code,))
        section = cur.fetchone()
        for seat in range(91, 91 + section['capacity']):
            number = f'{prefix}{seat}'
            user_id = create_user(cur, number, 'student')
            cur.execute(
                '''
                insert into students (user_id, student_number, name, email)
                values (%s, %s, %s, %s)
                returning student_id
                ''',
                (user_id, number, filler_name(count), f'{number.lower()}@example.com'),
            )
            student_id = cur.fetchone()['student_id']
            # 直接寫入選課紀錄，不經過選課規則
            cur.execute(
                "insert into enrollments (student_id, section_id, status) values (%s, %s, 'enrolled')",
                (student_id, section['section_id']),
            )
            count += 1
    print(f'建立 {count} 位填充學生，選滿 {len(FULL_SECTIONS)} 班 ( demo 人滿 )')


def main():
    conn = get_connection()          # 讀 .env 的 DATABASE_URL，回傳 dict row
    try:
        with conn.cursor() as cur:
            # 重建所有表
            cur.execute(SCHEMA_FILE.read_text(encoding='utf-8'))
            conn.commit()
            print('已執行 schema.sql')
 
            # 系所名稱縮寫 → dept_id ex: 電子系 → et
            cur.execute('select class_name, dept_id from departments')
            dept_by_name = {row['class_name']: row['dept_id'] for row in cur.fetchall()}
 
            cur.execute('select period_code from periods')
            valid_periods = {row['period_code'] for row in cur.fetchall()}
 
            xlsx_files = sorted(DATA_DIR.glob('*.xlsx'))
            if not xlsx_files:
                raise SystemExit(f'找不到 excel：{DATA_DIR}/*.xlsx')

            instructor_cache = {}
            for xlsx_path in xlsx_files:
                import_excel(cur, xlsx_path, dept_by_name, valid_periods, instructor_cache)
            print(f'建立 {len(instructor_cache)} 位教師 ( 帳號 teacher1 起，密碼: {DEFAULT_PASSWORD} )')
 
            create_test_students(cur)
            create_demo_auth_codes(cur)
            create_full_sections(cur)
 
        conn.commit()
        print('完成')
 
    except Exception:
        # 任何錯誤 → 全部還原
        conn.rollback()
        raise
 
    finally:
        conn.close()
 
 
if __name__ == '__main__':
    main()