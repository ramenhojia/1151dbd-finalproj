# outbox.py
# 寄出 email_outbox 裡待寄 ( pending ) 的信
#
# 為什麼要 outbox：寄信不能放在選課交易裡面
#   - 先寄信再 commit：commit 失敗的話，學生會收到「沒有選成功」的確認信
#   - 先 commit 再寄信：伺服器剛好當掉的話，信就不見了
#   所以加選時只在同一個交易寫入一筆待寄信件，commit 之後再由這裡寄出
#
# 什麼時候寄：backend/app.py 加選、退選成功後在背景呼叫 send_pending()
# 手動補寄 ( 例如 Gmail 授權好之後 )：在專案根目錄執行 python -m backend.outbox

from database.db_connection import get_connection


BATCH_SIZE = 20     # 一次最多寄幾封

# Gmail 還沒授權、token 失效：信一定沒寄出去 → 保持 pending，授權好之後還會再寄
# 其他錯誤 ( 收件人格式錯、Gmail API 錯誤 ) 可能已經寄出或一直會失敗 → 標成 failed，不自動重寄
KEEP_PENDING = {'missing_credentials', 'invalid_token', 'authorization_error'}


def send_pending(limit=BATCH_SIZE):
    # 用到才 import：沒裝 Google 套件時，選課功能照常可以用，信留在 outbox
    try:
        from gmail.gmail_service import GmailNotificationService
    except ImportError:
        return {'sent': 0, 'failed': 0, 'pending': True, 'error': 'Gmail packages are not installed.'}

    gmail = GmailNotificationService()
    sent = failed = 0

    with get_connection() as connection:
        for _ in range(limit):
            # 一封一個交易：寄完馬上 commit，中途當掉也只影響這一封
            # skip locked：同時有兩個背景工作在寄時，不會搶到同一封
            with connection.transaction():
                row = connection.execute(
                    '''
                    select outbox_id, recipient, subject, body
                    from email_outbox
                    where status = 'pending'
                    order by outbox_id
                    limit 1
                    for update skip locked
                    ''',
                ).fetchone()
                if row is None:
                    break

                result = gmail.send_email(row['recipient'], row['subject'], row['body'])

                if result['ok']:
                    connection.execute(
                        '''
                        update email_outbox
                        set status = 'sent', attempts = attempts + 1, last_error = null,
                            message_id = %s, sent_at = current_timestamp
                        where outbox_id = %s
                        ''',
                        (result['data']['message_id'], row['outbox_id']),
                    )
                    sent += 1
                    continue

                error = f"{result['code']}: {result['message']}"
                keep = result['code'] in KEEP_PENDING
                connection.execute(
                    '''
                    update email_outbox
                    set status = %s, attempts = attempts + 1, last_error = %s
                    where outbox_id = %s
                    ''',
                    ('pending' if keep else 'failed', error, row['outbox_id']),
                )

            if keep:
                # Gmail 本身不能用，後面的信也寄不出去，先停下來
                return {'sent': sent, 'failed': failed, 'pending': True, 'error': error}
            failed += 1

    return {'sent': sent, 'failed': failed, 'pending': False, 'error': None}


# python -m backend.outbox：手動寄出所有待寄的信
if __name__ == '__main__':
    print(send_pending(limit=1000))
