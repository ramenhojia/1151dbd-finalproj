begin;

drop table if exists
    users,
    departments,
    students,
    instructors,
    periods,
    courses,
    sections,
    section_eligible_classes,
    section_instructors,
    schedules,
    enrollments,
    authorization_codes,
    term_phases,
    wishlists,
    first_round_choices,
    email_outbox
cascade;

drop function if exists is_eligible(integer, integer);
drop function if exists is_eligible(integer, integer, boolean);


-----------------
-- 帳號
-----------------
create table users (
    user_id         int generated always as identity primary key,
    username        varchar(50) not null unique,                                            -- 登入帳號 ex: B11502001 / teacher1
    password        varchar(255) not null,                                                  -- 密碼
    role            varchar(20) not null check (role in ('student', 'instructor'))          -- 身份: student / instructor
);


-----------------
-- 系所
-----------------
create table departments (
    dept_id         varchar(10) primary key,                                                -- 系所英文代碼 ex: cs / et / tx
    dept_code       char(2) unique not null check (dept_code ~ '^[0-9]{2}$'),               -- 學號第五、六碼 ex: 15 / 02 / 04
    class_name      varchar(10) unique not null,                                            -- 系所名稱縮寫 ex: 資工系 / 電子系 / 材料系 ( 顯示、對應 excel 可選班級 )
    name            varchar(50) unique not null,                                            -- 系所全名 ex: 資訊工程系 / 電子工程系 / 材料科學與工程系
    name_en         varchar(100) unique not null                                            -- 系所英文簡稱 ex: CS department / ECE department / MSE department ( for agent use )
);


-----------------
-- 學生
-----------------
create table students (
    student_id      integer generated always as identity primary key,
    user_id         integer unique not null references users (user_id) on delete cascade,   -- 對應登入帳號 ( 刪除帳號時一併刪除 )
    student_number  char(9) unique not null check (student_number ~ '^B[0-9]{8}$'),         -- 學號 ex: B11502001 ( undergraduate student only )
    name            varchar(100) not null,                                                  -- 姓名
    email           varchar(255) unique not null,                                           -- 選課確認信使用

    entry_year      smallint generated always as
                    (substring(student_number from 2 for 3)::smallint) stored,              -- 入學年度 ex: 115
    dept_code       char(2) generated always as
                    (substring(student_number from 5 for 2)) stored,                        -- 學號第五、六碼 ex: 15 / 02 / 04
    class_no        smallint generated always as
                    (substring(student_number from 7 for 1)::smallint) stored,              -- 班級 ex: 0 / 1 / 2
    seat_no         smallint generated always as
                    (substring(student_number from 8 for 2)::smallint) stored               -- 座號 ex: 01 ~ 99 ( 分班取餘數用 )
);


-----------------
-- 教師
-----------------
create table instructors (
    instructor_id   integer generated always as identity primary key,
    user_id         integer unique not null references users (user_id) on delete cascade,   -- 對應登入帳號 ( 刪除帳號時一併刪除 )
    name            varchar(100) not null,                                                  -- 姓名 ex: 王祥 ( 對應 excel 授課教師 )
    email           varchar(255) unique not null,                                           -- 教師信箱
    dept_id         varchar(10) not null references departments (dept_id)                   -- 教師所屬系所
);


-----------------
-- 課程時段
-----------------
create table periods (
    period_code     varchar(2) primary key,                                                 -- 課程時段代碼 ex: '1'-'10', 'A'-'D'
    sort_order      smallint not null unique,                                               -- 排序用
    start_time      time not null,                                                          -- 上課時間
    end_time        time not null,                                                          -- 下課時間
    check (start_time < end_time)
);



-----------------
-- 課程
-- 同一門課的不同班 ( ex: 物理(上) 的 006 / 008 / 010 班 ) 共用一筆
-----------------
create table courses (
    course_id       integer generated always as identity primary key,
    course_code     varchar(20) unique not null,                                            -- 課程代碼 ( excel 課程代碼前六碼 ) ex: ET163A
    title           varchar(100) not null,                                                  -- 課名 ex: 物理(上)
    title_en        varchar(150) not null,                                                  -- 英文課名 ex: Physics (I)
    credit          smallint not null check (credit between 0 and 18),                      -- 學分數 ex: 0 ~ 18
    dept_id         varchar(10) not null references departments (dept_id),                  -- 開課系所 ex: cs / et / tx
    is_required     boolean not null,                                                       -- 必修: true | 選修: false
    is_full_year    boolean not null,                                                       -- 全: true | 半: false
    weekly_hours    smallint not null check (weekly_hours >= 0)                             -- 每週上課時數
);



-----------------
-- 開課班級
-- 學生實際選的是 section，不是 course
-----------------
create table sections (
    section_id      integer generated always as identity primary key,
    section_code    varchar(20) unique not null,                                            -- 完整課程代碼 ( excel 課程代碼 ) ex: ET163A006
    course_id       integer not null references courses (course_id),                        -- 對應課程
    term            varchar(20) not null check (term ~ '^[0-9]{3}[12]$'),                   -- 學期 ex: 1151, 1152
    section_no      varchar(10) not null,                                                   -- 班別 ( excel 課程代碼後三碼 ) ex: 006
    capacity        smallint check (capacity > 0),                                          -- 人數上限 ex: 70 ( 備註「限70人」; null: 不限 )
    enroll_scope    varchar(10) not null default 'open'
                    check (enroll_scope in ('open', 'dept', 'code_only', 'closed')),        -- 選課範圍: open 開放 / dept 限本系 / code_only 需授權碼 / closed 不開放電腦選課
    note            text,                                                                   -- 備註 ( 去除 html 標籤 )
    unique (course_id, term, section_no)                                                               -- 同學期同課程的班別不可重複
);



-----------------
-- 可選班級 ( 分班規則 )
-- 一班可有多列規則，學生符合其中任一列即可選
-- 同一列內的條件須全部符合; 欄位為 null 表示該條件不限
-- 一班沒有任何規則 → 不限制
-----------------
create table section_eligible_classes (
    rule_id             integer generated always as identity primary key,
    section_id          integer not null references sections (section_id) on delete cascade, -- 對應開課班級
    label               varchar(30) not null,                                               -- 顯示名稱 ( excel 可選班級 ) ex: 四電子系一單
    dept_id             varchar(10) references departments (dept_id),                       -- 限系所 ex: et ( null: 不限 )
    year_level          smallint check (year_level between 1 and 4),                        -- 限年級 ex: 1 ~ 4 ( null: 不限 ; 「三+」拆成 3、4 兩列 )
    class_no            smallint check (class_no between 0 and 2),                          -- 0: 甲, 1: 乙, 2: 丙, null: 不限
    divisor             smallint check (divisor >= 1),                                      -- 座號除數 ex: 2 / 4 ( null: 不限 )
    allowed_remainders  smallint[],                                                         -- 允許的餘數 ex: {1} 單 / {0} 雙 / {3} 除4餘3 ( null: 不限 )
    add_drop_only       boolean not null default false,                                     -- 只在加退選有效 ex: 備註「加退選開放外系大三、大四選修」的「各系三+」( 初選只開放本系 )
    check ((divisor is null) = (allowed_remainders is null))                                -- 除數與餘數須同時存在或同時為空
);



------------------
-- 班級老師
------------------
create table section_instructors (
    section_id      integer not null references sections (section_id) on delete cascade,    -- 開課班級
    instructor_id   integer not null references instructors (instructor_id),                -- 授課教師 ( 一班可有多位老師 )
    primary key (section_id, instructor_id)
);



------------------
-- 上課時段
-- excel 中課程代碼空白的列 = 上一班的其他時段 / 教室
------------------
create table schedules (
    schedule_id      integer generated always as identity primary key,
    section_id       integer not null references sections (section_id) on delete cascade,   -- 開課班級
    day_of_week      smallint not null check (day_of_week between 1 and 7),                 -- 1: M, 2: T, 3: W, 4: R, 5: F, 6: S, 7: U
    period_code      varchar(2) not null references periods (period_code),                  -- 節次 ex: '1'-'10', 'A'-'D' ( excel 的 TA 不匯入 )
    room             varchar(20),                                                           -- 教室 ex: IB-802
    unique (section_id, day_of_week, period_code)                                           -- 同一班同一時段不重複 ( 衝堂檢查用 )
);



------------------
-- 選課紀錄
------------------
create table enrollments (
    student_id      integer not null references students (student_id),                      -- 學生
    section_id      integer not null references sections (section_id),                      -- 開課班級
    grade           numeric(5, 2) check (grade between 0 and 100),                          -- 成績 ex: 0 ~ 100 ( null: 尚未評分 )
    status          varchar(20) not null default 'enrolled'
                    check (status in ('enrolled', 'dropped')),                              -- 狀態: enrolled 已選 / dropped 已退
    enrolled_at     timestamptz not null default current_timestamp,                         -- 加選時間
    dropped_at      timestamptz,                                                            -- 退選時間 ( null: 未退選 )
    primary key (student_id, section_id),
    check(                                                                                  -- 已選: 沒有退選時間 / 已退: 一定有退選時間
        (status = 'enrolled' and dropped_at is null) or
        (status = 'dropped' and dropped_at is not null)
    )
);


------------------
-- 授權碼
------------------
create table authorization_codes (
    code            varchar(16) primary key,                                                -- 授權碼
    section_id      integer not null references sections (section_id),                      -- 適用的開課班級
    issued_by       integer not null references instructors (instructor_id),                -- 發放的教師
    issued_at       timestamptz not null default current_timestamp,                         -- 發放時間
    used_by         integer references students (student_id),                               -- 使用的學生 ( null: 尚未使用 )
    used_at         timestamptz,                                                            -- 使用時間 ( null: 尚未使用 )
    check ((used_by is null) = (used_at is null))                                           -- 使用者與使用時間須同時存在或同時為空
);



-------------------
-- 選課階段
-------------------
create table term_phases (
    student_id      integer not null references students (student_id),                      -- 學生
    term            varchar(20) not null check (term ~ '^[0-9]{3}[12]$'),                   -- 學期 ex: 1151, 1152
    phase           varchar(20) not null check (phase in ('first', 'add-drop')),            -- 階段: first 初選 / add-drop 加退選
    updated_at      timestamptz not null default current_timestamp,                         -- 最後切換時間
    primary key (student_id, term)                                                          -- 每位學生每學期一個階段
);



--------------------
-- 待選清單
--------------------
create table wishlists (
    student_id      integer not null references students (student_id),                      -- 學生
    section_id      integer not null references sections (section_id),                      -- 想選的開課班級
    added_at        timestamptz not null default current_timestamp,                         -- 加入清單時間
    primary key (student_id, section_id)
);



--------------------
-- 初選志願
--------------------
create table first_round_choices (
    student_id      integer not null references students (student_id),                      -- 學生
    section_id      integer not null references sections (section_id),                      -- 志願的開課班級
    priority        smallint not null check (priority between 1 and 20),                    -- 志願序 ex: 1 ~ 20 ( 數字越小越優先 )
    result          varchar(10) not null default 'pending'
                    check (result in ('pending', 'success', 'failed')),                     -- 分發結果: pending 待分發 / success 選上 / failed 未選上
    primary key (student_id, section_id),
    unique (student_id, priority) deferrable initially deferred                             -- 志願序不可重複 ( commit 時才檢查，方便調換順序 )
);



--------------------
-- 寄信 outbox
-- 加選時在同一個交易寫入一筆待寄信件，commit 之後才由 backend/outbox.py 寄出
-- 交易 rollback 的話這筆也一起消失，所以不會寄出「沒有選成功」的確認信
--------------------
create table email_outbox (
    outbox_id       integer generated always as identity primary key,                       -- 流水號
    student_id      integer not null references students (student_id),                      -- 收件學生
    recipient       varchar(255) not null,                                                  -- 收件人 email ( 寫入當下學生的 email )
    subject         varchar(255) not null,                                                  -- 主旨
    body            text not null,                                                          -- 內文 ( 純文字 )
    status          varchar(10) not null default 'pending'
                    check (status in ('pending', 'sent', 'failed')),                        -- 狀態: pending 待寄 / sent 已寄 / failed 失敗 ( 不自動重寄 )
    attempts        smallint not null default 0,                                            -- 嘗試寄送次數
    last_error      text,                                                                   -- 最後一次錯誤訊息
    message_id      varchar(255),                                                           -- Gmail 回傳的信件 id
    created_at      timestamptz not null default current_timestamp,                         -- 建立時間
    sent_at         timestamptz,                                                            -- 寄出時間
    check ((status = 'sent') = (sent_at is not null))                                       -- 已寄才有寄出時間
);



--------------------
-- 分班規則檢查
-- 用法: select is_eligible(學生 id, 開課班級 id);          加退選 ( 所有規則都算 )
--       select is_eligible(學生 id, 開課班級 id, true);    初選 ( 不算 add_drop_only 的規則 )
-- agent 與網頁都呼叫這個函式，確保兩邊規則一致
--------------------
create function is_eligible(p_student_id integer, p_section_id integer, p_first_round boolean default false)
returns boolean
language sql stable
as $$
    select
        not exists (                                                                        -- 沒有任何規則 → 不限制
            select 1 from section_eligible_classes where section_id = p_section_id
        )
        or exists (                                                                         -- 符合任一列規則即可
            select 1
            from section_eligible_classes r
            join sections sec        on sec.section_id = r.section_id
            join students s          on s.student_id   = p_student_id
            left join departments d  on d.dept_id      = r.dept_id
            where r.section_id = p_section_id
              and (r.dept_id    is null or d.dept_code = s.dept_code)                       -- 系所
              and (r.year_level is null or r.year_level =
                   substring(sec.term from 1 for 3)::smallint - s.entry_year + 1)           -- 年級 = 學年 - 入學年 + 1
              and (r.class_no   is null or r.class_no = s.class_no)                         -- 甲乙丙班
              and (r.divisor    is null or s.seat_no % r.divisor = any (r.allowed_remainders)) -- 座號餘數
              and not (p_first_round and r.add_drop_only)                                   -- 初選時，只在加退選有效的規則不算
        );
$$;



--------------------
-- 索引
--------------------
create index on enrollments (section_id);                                                   -- 查修課名單、班級人數
create index on schedules (section_id);                                                     -- 衝堂檢查
create index on section_eligible_classes (section_id);                                      -- 分班規則檢查
create index on section_instructors (instructor_id);                                        -- 查教師授課班級
create index on sections (term);                                                            -- 查某學期開課
create index on authorization_codes (section_id);                                           -- 查某班的授權碼
create index on first_round_choices (section_id);                                           -- 初選分發
create index on email_outbox (outbox_id) where status = 'pending';                         -- 找待寄信件



--------------------
-- 固定資料
-- 只用資工 電子 材料 三系的課程來做範例
--------------------
insert into departments (dept_id, dept_code, class_name, name, name_en) values
    ('cs', '15', '資工系', '資訊工程系', 'CS Department'),
    ('et', '02', '電子系', '電子工程系', 'ECE Department'),
    ('tx', '04', '材料系', '材料科學與工程系', 'MSE Department');

insert into periods (period_code, sort_order, start_time, end_time) values
    ('1',  1,  '08:10', '09:00'), ('2',  2,  '09:10', '10:00'),
    ('3',  3,  '10:20', '11:10'), ('4',  4,  '11:20', '12:10'),
    ('5',  5,  '12:20', '13:10'), ('6',  6,  '13:20', '14:10'),
    ('7',  7,  '14:20', '15:10'), ('8',  8,  '15:30', '16:20'),
    ('9',  9,  '16:30', '17:20'), ('10', 10, '17:30', '18:20'),
    ('A',  11, '18:25', '19:15'), ('B',  12, '19:20', '20:10'),
    ('C',  13, '20:15', '21:05'), ('D',  14, '21:10', '22:00');

commit;