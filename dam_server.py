"""DAM-3B 视觉服务 — 常驻内存 HTTP
启动后监听 5099 端口，接收截图 → 返回分析
"""
import sys, io, os
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

from http.server import HTTPServer, BaseHTTPRequestHandler
import json, base64, io as io_mod
from PIL import Image
from dam import DescribeAnythingModel, disable_torch_init

MODEL_PATH = os.path.join(os.path.dirname(__file__), 'models')
dam = None
model_loaded = False


class DAMHandler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass  # 静音

    def do_POST(self):
        try:
            length = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(length)
            data = json.loads(body)
            
            # base64 图片
            img_b64 = data.get('image', '')
            question = data.get('question', '描述这张图片的内容，用中文简短回答。')
            
            img_bytes = base64.b64decode(img_b64)
            img = Image.open(io_mod.BytesIO(img_bytes))
            mask = Image.new('L', img.size, 255)

            gen = dam.get_description(
                img, mask,
                f"<image>\n{question}",
                streaming=True, temperature=0.1, top_p=0.5, max_new_tokens=300
            )
            result = ''.join(list(gen))

            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.end_headers()
            self.wfile.write(json.dumps({'ok': True, 'result': result}, ensure_ascii=False).encode('utf-8'))
            
        except Exception as e:
            self.send_response(500)
            self.end_headers()
            self.wfile.write(json.dumps({'ok': False, 'error': str(e)}).encode())

    def do_GET(self):
        if self.path == '/health':
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'{"status":"ok","loaded":' + str(model_loaded).lower().encode() + b'}')


if __name__ == '__main__':
    print('Starting DAM-3B server...')
    disable_torch_init()
    dam = DescribeAnythingModel(
        model_path=MODEL_PATH,
        conv_mode='v1', prompt_mode='full+focal_crop'
    )
    model_loaded = True
    print(f'DAM-3B ready on http://127.0.0.1:5099')
    
    server = HTTPServer(('127.0.0.1', 5099), DAMHandler)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print('Shutting down...')
        server.shutdown()
