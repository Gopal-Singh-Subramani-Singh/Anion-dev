import http.server
import socketserver


class Handler(http.server.SimpleHTTPRequestHandler):
    def do_POST(self):
        content_len = int(self.headers.get('content-length', 0))
        post_body = self.rfile.read(content_len)
        print("BROWSER ERROR:", post_body.decode('utf-8'))
        self.send_response(200)
        self.end_headers()
with socketserver.TCPServer(("", 4444), Handler) as httpd:
    httpd.serve_forever()
