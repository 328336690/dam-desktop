"""
微信 UI 识别器 — DAM-3B (视觉理解) + EasyOCR (文字提取) 混合方案

用法:
    recognizer = WeChatUIRecognizer()
    state = recognizer.analyze(screenshot_path)
    # state = {
    #     'page': 'list' | 'chat' | 'login' | 'unknown',
    #     'has_red_dot': True/False,
    #     'messages': [{'side': '对方'/'自己', 'text': '...', 'y_pct': 45}],
    #     'contact_name': '千里风云'
    # }
"""
import os, json, base64, time, requests
import numpy as np
from PIL import Image

DAM_URL = 'http://127.0.0.1:5099'

# ============================================================
# 一级: DAM-3B — UI 状态分类 + 区域定位
# ============================================================
def dam_available():
    """检查 DAM 服务是否在运行"""
    try:
        r = requests.get(f'{DAM_URL}/health', timeout=2)
        return r.status_code == 200 and r.json().get('loaded')
    except:
        return False

def dam_ask(image_path, question, timeout=15):
    """向 DAM 提问"""
    with open(image_path, 'rb') as f:
        img_b64 = base64.b64encode(f.read()).decode()
    
    r = requests.post(DAM_URL, json={
        'image': img_b64,
        'question': question
    }, timeout=timeout)
    data = r.json()
    return data.get('result', '') if data.get('ok') else ''

def dam_classify_page(image_path):
    """DAM 判断当前页面类型"""
    prompt = (
        "这张截图是微信的什么界面？只回答一个词："
        "列表页（显示联系人列表）| 聊天页（显示聊天消息）| 登录页"
    )
    result = dam_ask(image_path, prompt, timeout=10).strip()
    
    if '列表' in result or '联系人' in result:
        return 'list'
    elif '聊天' in result or '消息' in result:
        return 'chat'
    elif '登录' in result:
        return 'login'
    return 'unknown'

def dam_detect_red_dot(image_path):
    """DAM 检测是否有未读红点"""
    prompt = "这个微信截图左下角的联系人列表中，有没有红色未读消息圆点？只回答：有 或 没有"
    result = dam_ask(image_path, prompt, timeout=10).strip()
    return '有' in result

def dam_count_unread(image_path):
    """DAM 估算未读消息数量"""
    prompt = "这个微信截图里有多少个联系人有未读消息（红点）？只回答数字。如果没有就回答0。"
    result = dam_ask(image_path, prompt, timeout=10).strip()
    try:
        return int(''.join(c for c in result if c.isdigit()) or '0')
    except:
        return 0

def dam_locate_messages(image_path):
    """DAM 定位聊天区消息气泡的大概位置"""
    prompt = (
        "这是微信聊天界面的截图。请描述消息气泡的位置分布："
        "从顶部开始，第几条是对方发的（灰色气泡在左边），第几条是自己发的（绿色气泡在右边）？"
        "用简短格式回答，例如：第1条对方，第2条自己，第3条对方"
    )
    return dam_ask(image_path, prompt, timeout=15)


# ============================================================
# 二级: EasyOCR — 精确文字提取
# ============================================================
_easyocr_reader = None

def get_ocr():
    global _easyocr_reader
    if _easyocr_reader is None:
        import easyocr
        _easyocr_reader = easyocr.Reader(['ch_sim', 'en'], gpu=True)
    return _easyocr_reader

def ocr_read(image_array, region=None):
    """EasyOCR 读文字，可选限定区域"""
    reader = get_ocr()
    if region:
        x1, y1, x2, y2 = region
        cropped = image_array[y1:y2, x1:x2]
        results = reader.readtext(cropped)
    else:
        results = reader.readtext(image_array)
    return [{'text': t, 'bbox': b, 'conf': float(c)} for b, t, c in results]


# ============================================================
# 三级: 像素颜色 — 兜底判断
# ============================================================
def pixel_detect_red_dot(arr, left_w):
    """像素级红点检测（兜底方案）"""
    red_pixels = []
    for y in range(int(arr.shape[0]*0.08), int(arr.shape[0]*0.88), 2):
        for x in range(10, left_w - 10, 2):
            r, g, b = arr[y, x][:3]
            r, g, b = int(r), int(g), int(b)
            if r > 180 and r > g * 1.5 and r > b * 1.5:
                red_pixels.append((x, y))
    
    # 聚类
    clusters = []
    used = set()
    for i, (x1, y1) in enumerate(red_pixels):
        if i in used: continue
        cluster = [(x1, y1)]
        used.add(i)
        for j, (x2, y2) in enumerate(red_pixels):
            if j in used: continue
            if abs(x2-x1) < 15 and abs(y2-y1) < 15:
                cluster.append((x2, y2))
                used.add(j)
        if len(cluster) > 5:
            cx = sum(p[0] for p in cluster) / len(cluster)
            cy = sum(p[1] for p in cluster) / len(cluster)
            clusters.append({'x': cx, 'y_pct': cy/arr.shape[0]*100, 'size': len(cluster)})
    
    return sorted(clusters, key=lambda c: c['y_pct'])

def pixel_detect_messages(arr, left_w, ww):
    """像素级消息气泡检测（兜底方案）"""
    chat_arr = arr[:, left_w:, :]
    cp_h, cp_w = chat_arr.shape[:2]
    
    msg_rows = []
    last_side = None
    
    for y in range(int(cp_h*0.05), int(cp_h*0.85), 2):
        # 对方消息: 左半区白/灰底
        l_r, l_g, l_b = chat_arr[y, int(cp_w*0.15)][:3]
        l_r, l_g, l_b = int(l_r), int(l_g), int(l_b)
        l_is_msg = (l_r > 220 and l_g > 220 and l_b > 220 and 
                    abs(l_r - l_g) < 15 and abs(l_g - l_b) < 15)
        
        # 自己消息: 右半区绿底
        r_r, r_g, r_b = chat_arr[y, int(cp_w*0.85)][:3]
        r_r, r_g, r_b = int(r_r), int(r_g), int(r_b)
        r_is_green = (r_g > r_r + 10 and r_g > r_b + 5 and r_g > 130)
        
        if l_is_msg and not r_is_green:
            side = '对方'
        elif r_is_green and not l_is_msg:
            side = '自己'
        else:
            continue
        
        if side != last_side:
            msg_rows.append({'side': side, 'y_pct': y/cp_h*100})
            last_side = side
    
    return msg_rows


# ============================================================
# 主入口: 混合识别
# ============================================================
class WeChatUIRecognizer:
    def __init__(self):
        self.use_dam = dam_available()
        print(f"[WeChatUIRecognizer] DAM: {'available' if self.use_dam else 'unavailable, fallback to pixel'}")

    def analyze(self, image_path, window_rect=None):
        """
        综合分析微信截图
        Returns: {
            'page': 'list'|'chat'|'login'|'unknown',
            'has_red_dot': bool,
            'red_dots': [{x, y_pct, size}],
            'messages': [{side: '对方'|'自己', y_pct}],
            'method': 'dam'|'pixel'
        }
        """
        img = Image.open(image_path)
        arr = np.array(img)
        ww, wh = img.size
        left_w = int(ww * 0.35)
        
        result = {'method': 'dam' if self.use_dam else 'pixel'}
        
        # --- 页面分类 ---
        if self.use_dam:
            result['page'] = dam_classify_page(image_path)
        else:
            # 像素兜底: 检查右半区内容
            chat_area = arr[:, left_w:, :]
            non_bg = sum(1 for y in range(0, chat_area.shape[0], 5)
                        for x in range(0, chat_area.shape[1], 10)
                        if max(int(chat_area[y,x][0]), int(chat_area[y,x][1]), int(chat_area[y,x][2])) < 235)
            result['page'] = 'chat' if non_bg > 30 else 'list'
        
        # --- 红点检测 ---
        if self.use_dam and result['page'] == 'list':
            result['has_red_dot'] = dam_detect_red_dot(image_path)
        else:
            dots = pixel_detect_red_dot(arr, left_w)
            result['has_red_dot'] = len(dots) > 0
            result['red_dots'] = dots
        
        # --- 消息检测 ---
        if result['page'] == 'chat':
            result['messages'] = pixel_detect_messages(arr, left_w, ww)
            
            # DAM 补充消息定位（如果可用）
            if self.use_dam:
                dam_msg_info = dam_locate_messages(image_path)
                result['dam_msg_info'] = dam_msg_info
        
        return result


# ============================================================
# 测试
# ============================================================
if __name__ == '__main__':
    test_img = 'C:/Users/Administrator/.openclaw/workspace/wechat_ui_learning/train_03_chat.png'
    if os.path.exists(test_img):
        r = WeChatUIRecognizer()
        result = r.analyze(test_img)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"Test image not found: {test_img}")
        print("Available images:")
        base = 'C:/Users/Administrator/.openclaw/workspace/wechat_ui_learning'
        for f in os.listdir(base):
            if f.endswith('.png'):
                print(f"  {f}")
