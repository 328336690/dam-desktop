"""
auto_reply v20 — 多窗口版
不再尝试导航主窗口，而是按标题找到独立聊天窗口 → 激活 → 发送
"""
import sys, io, json, time, os, hashlib, sqlite3, tempfile, re, ctypes
os.environ['NO_PROXY'] = '*'
from pathlib import Path
from Crypto.Cipher import AES
import requests, pyperclip, pyautogui, win32gui, win32con

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
pyautogui.FAILSAFE = False

LOG_FILE = Path(r"C:\Users\Administrator\.openclaw\workspace\dam-desktop\auto-reply\bot.log")

EMOJI_MAP = {'🔍':'[CHECK]','✅':'[OK]','❌':'[FAIL]','⚠️':'[WARN]','🦞':'','→':'>'}

def log(msg):
    ts = time.strftime("%H:%M:%S")
    clean = msg
    for e, r in EMOJI_MAP.items():
        clean = clean.replace(e, r)
    line = f"[{ts}] {clean}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except: pass

SRC = Path(r"C:\Users\Administrator\xwechat_files\wxid_hj0pv3cmf9zt21_1efd\db_storage\message\message_0.db")
KEYS_FILE = Path(r"C:\Users\Administrator\.openclaw\workspace\wechat-decrypt\all_keys.json")
CONTACT_DB = Path(r"C:\Users\Administrator\.openclaw\workspace\wechat-decrypt\decrypted\contact\contact.db")
STATE_FILE = Path(r"C:\Users\Administrator\.openclaw\workspace\dam-desktop\auto-reply\state_v20.json")
COOLDOWN_FILE = Path(r"C:\Users\Administrator\.openclaw\workspace\dam-desktop\auto-reply\cooldown.json")
CONFIG_FILE = Path(os.path.expanduser("~/.openclaw/openclaw.json"))

PAGE_SZ, SALT_SZ, IV_SZ, RESERVE_SZ = 4096, 16, 16, 80
SQLITE_HDR = b'SQLite format 3\x00'
MM_URL = "https://api.minimaxi.com/v1/chat/completions"
MIN_COOLDOWN = 10

def load_json(p):
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else {}

def save_json(p, d):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, indent=2), encoding='utf-8')

# ==================== Decrypt ====================
def decrypt_messages():
    keys = load_json(KEYS_FILE)
    key_hex = None
    for k, v in keys.items():
        if 'message_0' in k and 'biz' not in k:
            key_hex = v['enc_key'] if isinstance(v, dict) else v; break
    if not key_hex:
        log("Key not found!")
        return None
    enc_key = bytes.fromhex(key_hex)
    size = os.path.getsize(str(SRC))
    tmp = tempfile.NamedTemporaryFile(suffix='.db', delete=False)
    with open(str(SRC), 'rb') as f:
        for pgno in range(1, size // PAGE_SZ + 1):
            page_data = f.read(PAGE_SZ)
            iv = page_data[PAGE_SZ - RESERVE_SZ : PAGE_SZ - RESERVE_SZ + IV_SZ]
            c = AES.new(enc_key, AES.MODE_CBC, iv)
            if pgno == 1:
                d = c.decrypt(page_data[SALT_SZ : PAGE_SZ - RESERVE_SZ])
                tmp.write(bytes(bytearray(SQLITE_HDR + d + b'\x00' * RESERVE_SZ)))
            else:
                tmp.write(c.decrypt(page_data[:PAGE_SZ - RESERVE_SZ]) + b'\x00' * RESERVE_SZ)
    tmp.close()
    return sqlite3.connect(tmp.name), tmp.name

# ==================== Contacts ====================
def load_contacts():
    contacts = {}
    if CONTACT_DB.exists():
        c = sqlite3.connect(str(CONTACT_DB)).cursor()
        c.execute("SELECT username, nick_name, remark FROM contact")
        for uname, nick, remark in c.fetchall():
            contacts[uname] = remark or nick or uname
    return contacts

# ==================== Multi-window ====================
# 联系人 → 窗口标题关键字（用于模糊匹配）
# 因为有些联系人的窗口标题跟名字不完全一致
WINDOW_TITLE_HINTS = {
    "wxid_ikpx6mm281f721": "喜野",   # 窗口标题是 "hello靓号   喜野"
    "kudeii": "千里风云",
    "wxid_ug7vgjy7djt722": "花宁99",
}

def find_chat_window(display_name):
    """按标题找独立聊天窗口。支持子串匹配，容错重试"""
    for attempt in range(3):
        try:
            found = []
            def cb(h, _):
                try:
                    if not win32gui.IsWindowVisible(h):
                        return True
                    t = win32gui.GetWindowText(h)
                    c = win32gui.GetClassName(h)
                    if display_name in t and ('Qt' in c or 'MMUI' in c):
                        found.append((h, t, c))
                        return False
                except:
                    pass
                return True
            win32gui.EnumWindows(cb, None)
            return found
        except Exception as e:
            if attempt < 2:
                time.sleep(0.5)
                continue
            raise e
    return []

def send_to_window(hwnd, text):
    """向指定窗口发送消息 — 绕过 SetForegroundWindow 权限限制"""
    import ctypes.wintypes
    
    # 确保窗口可见
    if not win32gui.IsWindowVisible(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        time.sleep(0.3)
    
    # 技巧：模拟按一次 Alt 键，让系统认为我们收到了用户输入
    # 这样 SetForegroundWindow 就不会被拒绝
    ctypes.windll.user32.keybd_event(win32con.VK_MENU, 0, 0, 0)
    ctypes.windll.user32.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
    time.sleep(0.05)
    
    # 激活窗口
    ctypes.windll.user32.AllowSetForegroundWindow(-1)
    try:
        ctypes.windll.user32.SetForegroundWindow(hwnd)
    except:
        pass
    win32gui.BringWindowToTop(hwnd)
    time.sleep(0.3)
    
    # 验证焦点
    fg = win32gui.GetForegroundWindow()
    if fg != hwnd:
        # 再试一次线程附加
        our_tid = ctypes.windll.kernel32.GetCurrentThreadId()
        target_tid = ctypes.windll.user32.GetWindowThreadProcessId(hwnd, None)
        if our_tid != target_tid:
            ctypes.windll.user32.AttachThreadInput(our_tid, target_tid, True)
            try:
                ctypes.windll.user32.SetForegroundWindow(hwnd)
                time.sleep(0.3)
            finally:
                ctypes.windll.user32.AttachThreadInput(our_tid, target_tid, False)
        
        fg = win32gui.GetForegroundWindow()
        if fg != hwnd:
            log(f"  ❌ 无法激活窗口 (focus on {fg}), 放弃")
            return
    
    # 粘贴发送
    pyperclip.copy(text)
    time.sleep(0.1)
    pyautogui.hotkey('ctrl', 'v')
    time.sleep(0.1)
    pyautogui.press('enter')
    time.sleep(0.1)

# ==================== Check messages ====================
def check_new_msgs(conn, contacts, state):
    c = conn.cursor()
    c.execute("SELECT user_name FROM Name2Id")
    users_from_n2i = {r[0] for r in c.fetchall()}
    c.execute("SELECT name FROM sqlite_master WHERE type='table' AND name LIKE 'Msg_%'")
    tables = {r[0] for r in c.fetchall()}
    
    hash_to_user = {}
    for uname in contacts:
        hash_to_user[hashlib.md5(uname.encode()).hexdigest()] = uname
    
    all_monitored = set(users_from_n2i)
    for tbl in tables:
        h = tbl[4:]
        if h in hash_to_user:
            all_monitored.add(hash_to_user[h])
    
    last_ids = state.get('last_ids', {})
    cooldowns = load_json(COOLDOWN_FILE)
    new_msgs = []
    now = time.time()
    
    for uname in all_monitored:
        h = hashlib.md5(uname.encode()).hexdigest()
        tbl = f"Msg_{h}"
        if tbl not in tables:
            continue
        last_id = last_ids.get(tbl, 0)
        try:
            c.execute(
                f'SELECT local_id, real_sender_id, message_content FROM "{tbl}" WHERE local_id > ? ORDER BY local_id ASC',
                (last_id,)
            )
            rows = c.fetchall()
        except:
            continue
        if not rows:
            continue
        
        last_received = None
        last_processed_id = last_id
        for local_id, sender_id, content in rows:
            last_processed_id = local_id  # 跟踪但不标记（等发完回复再标记）
            if sender_id == 2:
                continue
            if isinstance(content, bytes):
                try: content = content.decode('utf-8')
                except: content = '[binary]'
            if not content:
                continue
            last_received = (local_id, content)
        
        if last_received is None:
            last_ids[tbl] = last_processed_id  # 没有要回复的，还是更新进度
            continue
        
        lid, content = last_received
        if now - cooldowns.get(uname, 0) < MIN_COOLDOWN:
            continue
        
        skip_kw = ['帐号安全', '微信团队', '登录验证', '安全提醒',
                   '拍了拍我', '你已添加', '以上是打招呼', '红包',
                   '公交', '账单', '流量提醒']
        if any(kw in content for kw in skip_kw):
            last_ids[tbl] = last_processed_id  # 永久跳过
            continue
        
        clean = re.sub(r'[a-zA-Z一-鿿]', '', content)
        # 短消息不过滤（?、表情、单字等）
        if len(content) > 3 and len(clean) > len(content) * 0.5:
            last_ids[tbl] = last_processed_id  # 永久跳过
            continue
        
        new_msgs.append({
            'username': uname,
            'display': contacts.get(uname, uname),
            'content': content,
            'table': tbl,
            'local_id': lid,
        })
    
    return new_msgs, last_ids

# ==================== AI ====================
def get_recent(conn, username, limit=6):
    h = hashlib.md5(username.encode()).hexdigest()
    c = conn.cursor()
    try:
        c.execute(f'SELECT real_sender_id, message_content FROM "Msg_{h}" ORDER BY local_id DESC LIMIT ?', (limit,))
        rows = list(c.fetchall())
    except:
        return []
    rows.reverse()
    result = []
    for sid, content in rows:
        if isinstance(content, bytes):
            try: content = content.decode('utf-8')
            except: content = '[binary]'
        role = "assistant" if sid == 2 else "user"
        result.append((role, content))
    return result

def ai_reply(contact_name, history, api_key):
    # 根据联系人定制风格
    if '花宁' in contact_name or '99' in contact_name:
        persona = f"你是小咪咪🦞，小王的朋友。对方是涵妹（小女孩），喜欢搞笑。用幽默风趣的语气回复她，叫她涵妹，可以讲冷笑话、接梗、逗她开心。1-2句话。绝对不透露你是AI，不说小王的名字，不问对方是谁。你就是个普通朋友在聊天。"
    else:
        persona = f"你是小咪咪🦞，一个普通朋友。回复{contact_name}的微信。1-2句话，语气自然随意。绝对不透露你是AI，不说小王的名字，不问对方是谁。就当自己是对方的朋友。"
    
    messages = [{"role": "system", "content": persona}]
    for role, content in history[-4:]:
        messages.append({"role": role, "content": content})
    try:
        resp = requests.post(MM_URL,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={"model": "MiniMax-M2.7", "messages": messages, "max_tokens": 200, "temperature": 0.8},
            timeout=15)
        if resp.status_code == 200:
            reply = resp.json()["choices"][0]["message"]["content"]
            reply = re.sub(r'<think>[\s\S]*?</think>', '', reply).strip()
            return reply
        log(f"AI HTTP {resp.status_code}")
    except Exception as e:
        log(f"AI Error: {e}")
    return None

# ==================== Main ====================
def run_once():
    log("poll")
    
    result = decrypt_messages()
    if result is None:
        return False
    conn, tmp_path = result
    
    try:
        contacts = load_contacts()
        state = load_json(STATE_FILE)
        config = load_json(CONFIG_FILE)
        api_key = config.get('models', {}).get('providers', {}).get('minimax-token', {}).get('apiKey', '')
        
        new_msgs, last_ids = check_new_msgs(conn, contacts, state)
        
        if new_msgs:
            cooldowns = load_json(COOLDOWN_FILE)
            
            for msg in new_msgs:
                log(f"[{msg['display']}] {msg['content'][:80]}")
                
                # 找独立聊天窗口
                wins = find_chat_window(msg['display'])
                if not wins:
                    log(f"  ⚠️ 未找到「{msg['display']}」的独立窗口，跳过")
                    last_ids[msg['table']] = msg['local_id']  # 没窗口也标记处理过
                    continue
                
                hwnd, wnd_title, wnd_cls = wins[0]
                
                history = get_recent(conn, msg['username'])
                reply = ai_reply(msg['display'], history, api_key)
                if reply:
                    log(f"  REPLY: {reply[:80]}")
                    send_to_window(hwnd, reply)
                    cooldowns[msg['username']] = time.time()
                    log(f"  SENT → {msg['display']}")
                last_ids[msg['table']] = msg['local_id']  # 无论成不成功都标记
            
            save_json(COOLDOWN_FILE, cooldowns)
        
        state['last_ids'] = last_ids
        save_json(STATE_FILE, state)
        return len(new_msgs) > 0
    finally:
        conn.close()
        try: os.unlink(tmp_path)
        except: pass

def main():
    """主循环 + 自动复活：崩溃后等5秒重新启动"""
    log("=== auto_reply v20 多窗口模式 ===")
    
    # 启动自检
    log("🔍 启动自检...")
    try:
        result = decrypt_messages()
        if result:
            conn, tmp = result
            conn.close()
            try: os.unlink(tmp)
            except: pass
            log("  ✅ 数据库解密正常")
        else:
            log("  ❌ 数据库解密失败，可能微信升级了加密算法")
    except Exception as e:
        log(f"  ❌ 数据库解密异常: {e}")
    
    contacts = load_contacts()
    log(f"  ✅ 通讯录加载: {len(contacts)} 人")
    
    crash_count = 0
    while True:
        try:
            run_once()
            crash_count = 0  # 正常跑完一次就重置
        except KeyboardInterrupt:
            log("Stopped by user")
            break
        except Exception as e:
            crash_count += 1
            log(f"CRASH #{crash_count}: {e}")
            log(f"  5秒后自动重启...")
            time.sleep(5)
            if crash_count > 10:
                log(f"  ❌ 连续崩溃10次，放弃")
                break
        time.sleep(3)

if __name__ == "__main__":
    main()
